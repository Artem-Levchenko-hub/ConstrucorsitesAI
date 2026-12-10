from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

import pytest

from yleum_gateway.core.errors import BillingReconciliationRequiredError, UpstreamProviderError
from yleum_gateway.services import provider_calls


class Context:
    def __init__(self, value, rollback=False):
        self.value, self.rollback = value, rollback

    async def __aenter__(self):
        self.snapshot = deepcopy(self.value.rows) if self.rollback else None
        return self.value

    async def __aexit__(self, typ, *_):
        if typ and self.rollback:
            self.value.rows = self.snapshot


class Connection:
    def __init__(self):
        self.rows = {}
        self.writes = []

    def transaction(self):
        return Context(self, True)

    async def execute(self, sql, *args):
        self.writes.append((sql, args))
        if sql.startswith("INSERT INTO provider_calls"):
            keys = (
                "id",
                "route",
                "requested_model",
                "expense_owner",
                "user_id",
                "project_id",
                "run_id",
                "message_id",
                "stage",
                "free",
                "provider_organization_id",
                "provider_scope",
            )
            self.rows[args[0]] = dict(zip(keys, args, strict=True)) | {
                "status": "started",
                "receipt_hash": None,
                "provider_request_id": None,
                "usage_id": None,
            }
        elif sql.startswith("UPDATE provider_calls SET status='ambiguous'"):
            self.rows[args[0]].update(status="ambiguous", error_type="duplicate_provider_receipt")
        elif sql.startswith("UPDATE provider_calls SET status=$2"):
            keys = (
                "id",
                "status",
                "actual_model",
                "provider_request_id",
                "tokens_in",
                "tokens_out",
                "cache_read_tokens",
                "cache_write_tokens",
                "calculated_cost_rub",
                "provider_cost_rub",
                "provider_cost_usd",
                "cost_provenance",
                "error_type",
                "usage_id",
                "receipt_hash",
                "retry_after_seconds",
            )
            self.rows[args[0]].update(dict(zip(keys, args, strict=True)))
        elif sql.startswith("UPDATE provider_calls SET usage_id"):
            self.rows[args[0]]["usage_id"] = args[1]
        return "UPDATE 1"

    async def fetchrow(self, sql, *args):
        if "WHERE id=$1" in sql:
            return self.rows.get(args[0])
        return next(
            (
                r
                for r in self.rows.values()
                if r["provider_request_id"] == args[0] and r["id"] != args[1]
                and r["provider_scope"] == args[2]
            ),
            None,
        )


class Pool:
    def __init__(self, connection):
        self.connection = connection

    def acquire(self):
        return Context(self.connection)


@pytest.fixture
def connection(monkeypatch):
    conn = Connection()
    monkeypatch.setattr(provider_calls, "get_pool", lambda: Pool(conn))
    return conn


async def start(**kwargs):
    return await provider_calls.start_call(route="/v1/messages", model="claude-sonnet-5", **kwargs)


async def finish(call_id, **kwargs):
    values = {
        "actual_model": "claude-sonnet-5",
        "provider_request_id": "provider-1",
        "tokens_in": 5,
        "tokens_out": 2,
        "calculated_cost_rub": Decimal(".5"),
    }
    values.update(kwargs)
    await provider_calls.finish_call(call_id, **values)


async def test_committed_primary_cooldown_is_immutable_and_legacy_rows_still_replay(connection):
    call_id = await start()
    fields = {"status": "failed", "error_type": "HTTPStatusError", "retry_after_seconds": 30}
    await provider_calls.finish_call(call_id, **fields)
    await provider_calls.finish_call(call_id, **fields)
    assert connection.rows[call_id]["retry_after_seconds"] == 30
    assert connection.rows[call_id]["provider_cost_rub"] is None
    with pytest.raises(BillingReconciliationRequiredError):
        await provider_calls.finish_call(call_id, **{**fields, "retry_after_seconds": 1})
    assert connection.rows[call_id]["retry_after_seconds"] == 30

    historical_id = await start()
    await provider_calls.finish_call(historical_id, status="failed", error_type="HTTPStatusError")
    connection.rows[historical_id].pop("retry_after_seconds")
    await provider_calls.finish_call(historical_id, status="failed", error_type="HTTPStatusError")


@pytest.mark.parametrize("fields", [
    {"retry_after_seconds": True}, {"retry_after_seconds": -1}, {"retry_after_seconds": 86_401},
    {"status": "ambiguous"}, {"provider_cost_rub": Decimal(0)}, {"tokens_out": 0},
])
async def test_unproven_or_cost_bearing_journal_row_cannot_store_cooldown(connection, fields):
    call_id = await start()
    with pytest.raises(BillingReconciliationRequiredError):
        await provider_calls.finish_call(call_id, **{"status": "failed", "retry_after_seconds": 30, **fields})
    assert connection.rows[call_id]["status"] == "started"


async def test_same_server_id_in_distinct_providers_is_not_duplicate(connection, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(provider_calls, "get_settings", lambda: SimpleNamespace(
        llmgw_organization_id="primary-org", aitunnel_text_organization_id="backup-org"))
    first = await start()
    second = await start(provider_scope="aitunnel")
    await finish(first)
    await finish(second)
    assert connection.rows[first]["provider_scope"] == "llmgw"
    assert connection.rows[first]["provider_organization_id"] == "primary-org"
    assert connection.rows[second]["provider_scope"] == "aitunnel"
    assert connection.rows[second]["provider_organization_id"] == "backup-org"
    assert connection.rows[first]["status"] == connection.rows[second]["status"] == "completed"
    duplicate = await start(provider_scope="aitunnel")
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(duplicate)
    assert connection.rows[duplicate]["status"] == "ambiguous"


@pytest.mark.parametrize("scope", ["unknown", "", None, [], "LLMGW"])
async def test_invalid_scope_fails_before_inserting_a_call(connection, scope):
    with pytest.raises(BillingReconciliationRequiredError):
        await start(provider_scope=scope)
    assert not connection.writes


async def test_foreign_provenance_cannot_be_attached_to_provider_call(connection):
    from yleum_gateway.services import pricing

    _, proof = await pricing.resolve_request_cost("claude-sonnet-5.5", tokens_in=1,
        tokens_out=1, provider_scope="aitunnel")
    call = await start()
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(call, cost_provenance=proof)
    assert connection.rows[call]["status"] == "started"
    backup = await start(provider_scope="aitunnel")
    legacy = pricing.cost_provenance("claude-sonnet-5.5", Decimal("0.1"),
                                    tokens_in=1, tokens_out=1)
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(backup, cost_provenance=legacy)
    assert connection.rows[backup]["status"] == "started"


@pytest.mark.parametrize("reason", list(provider_calls.ReceiptFailure))
async def test_bounded_receipt_reasons_survive_journal_without_invented_expense(connection, reason):
    call_id = await start()
    error = UpstreamProviderError("safe message", details={
        "provider_receipt_failure": reason.value, "provider_charge_ambiguous": True,
    })
    failure_type = provider_calls.classify_failure(error)
    await provider_calls.finish_call(call_id, status="ambiguous", error_type=failure_type,
                                    provider_request_id="receipt-reason-id")
    row = connection.rows[call_id]
    assert row["error_type"] == reason.value and row["status"] == "ambiguous"
    assert row["tokens_in"] is None and row["tokens_out"] is None
    assert all(row[key] is None for key in (
        "calculated_cost_rub", "provider_cost_rub", "provider_cost_usd", "usage_id",
    ))


@pytest.mark.parametrize("reason", ["private-provider-message", {}, [], None, 1])
def test_failure_classifier_never_promotes_free_form_provider_details(reason):
    error = UpstreamProviderError("private-provider-message", details={
        "provider_receipt_failure": reason,
    })
    assert provider_calls.classify_failure(error) == "UpstreamProviderError"


async def test_new_receipt_reason_does_not_rewrite_historical_unknown(connection):
    call_id = await start()
    original = {"status": "ambiguous", "error_type": "unknown",
                "provider_request_id": "historical-receipt-id"}
    await provider_calls.finish_call(call_id, **original)
    before = deepcopy(connection.rows[call_id])
    await provider_calls.finish_call(call_id, **original)
    with pytest.raises(BillingReconciliationRequiredError):
        await provider_calls.finish_call(call_id, **{
            **original, "error_type": provider_calls.ReceiptFailure.MISSING_COMPLETION.value,
        })
    assert connection.rows[call_id] == before


@pytest.mark.parametrize("route", ["/v1/messages", "/v1/chat/completions", "/v1/project-cell/messages"])
@pytest.mark.parametrize("status", ["completed", "failed", "ambiguous"])
async def test_exact_latest_alias_is_preserved_across_writer_boundaries(connection, route, status):
    model = "~anthropic/claude-sonnet-latest"
    call_id = await provider_calls.start_call(route=route, model=model)
    assert connection.rows[call_id]["requested_model"] == model
    assert connection.rows[call_id]["status"] == "started"
    await finish(call_id, actual_model=model, status=status)
    receipt = deepcopy(connection.rows[call_id])
    assert receipt["actual_model"] == model
    assert receipt["status"] == status
    await finish(call_id, actual_model=model, status=status)
    assert connection.rows[call_id] == receipt
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(call_id, actual_model="claude-sonnet-5.5", status=status)
    assert connection.rows[call_id] == receipt


@pytest.mark.parametrize("model", [
    "~anthropic/claude-sonnet-other", "~anthropic/claude-sonnet-latest/extra",
    "~~anthropic/claude-sonnet-latest", "anthropic/~anthropic/claude-sonnet-latest",
    "~Anthropic/claude-sonnet-latest", "~anthropic/claude-sonnet-latest\n",
])
async def test_latest_exception_does_not_expand_unsafe_model_names(connection, model):
    with pytest.raises(BillingReconciliationRequiredError) as admission:
        await provider_calls.start_call(route="/v1/messages", model=model)
    assert admission.value.details["provider_charge_ambiguous"] is False
    assert connection.rows == {} and connection.writes == []
    call_id = await start()
    before = deepcopy(connection.rows)
    with pytest.raises(BillingReconciliationRequiredError) as receipt:
        await finish(call_id, actual_model=model)
    assert receipt.value.details["provider_charge_ambiguous"] is True
    assert connection.rows == before


@pytest.mark.parametrize("status", ["completed", "failed", "ambiguous"])
async def test_latest_response_can_close_previously_admitted_call(connection, status):
    call_id = await start()
    await finish(call_id, actual_model="~anthropic/claude-sonnet-latest", status=status)
    assert connection.rows[call_id]["actual_model"] == "~anthropic/claude-sonnet-latest"
    assert connection.rows[call_id]["status"] == status


async def test_latest_admission_database_failure_remains_closed(monkeypatch):
    attempts = []

    def unavailable():
        attempts.append(True)
        raise RuntimeError("private database detail")

    monkeypatch.setattr(provider_calls, "get_pool", unavailable)
    with pytest.raises(BillingReconciliationRequiredError) as raised:
        await provider_calls.start_call(route="/v1/messages", model="~anthropic/claude-sonnet-latest")
    assert raised.value.details["provider_charge_ambiguous"] is False
    assert "private" not in str(raised.value)
    assert len(attempts) == 1


async def test_admission_records_configured_provider_organization(connection, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(
        provider_calls,
        "get_settings",
        lambda: SimpleNamespace(llmgw_organization_id="qa-provider-organization"),
    )
    call_id = await start()
    assert connection.rows[call_id]["provider_organization_id"] == "qa-provider-organization"


def test_empty_compose_organization_does_not_block_existing_deployments():
    from yleum_gateway.core.config import Settings

    assert Settings(llmgw_organization_id="", _env_file=None).llmgw_organization_id is None


async def test_platform_receipt_zero_and_unknown_cost_stay_distinct(connection):
    call_id = await start(stage="arbitrary unsafe stage", free=True)
    assert connection.rows[call_id]["expense_owner"] == "platform"
    assert connection.rows[call_id]["stage"] == "unknown"
    assert connection.rows[call_id]["status"] == "started"
    await finish(call_id, provider_cost_rub=Decimal(0))
    row = connection.rows[call_id]
    assert row["status"] == "completed"
    assert row["provider_cost_rub"] == 0 and row["provider_cost_usd"] is None
    assert all(
        "wallet" not in sql and "INSERT INTO usage" not in sql for sql, _ in connection.writes
    )


@pytest.mark.parametrize("stage", ["prompt_preparation", "module_design"])
async def test_included_inference_retains_stage_and_owner_attribution(connection, stage):
    owner, project = uuid4(), uuid4()
    call_id = await start(stage=stage, free=True, user_id=owner, project_id=project)
    row = connection.rows[call_id]
    assert row["stage"] == stage
    assert row["user_id"] == owner and row["project_id"] == project
    assert row["free"] is True
    assert row["run_id"] is None and row["message_id"] is None


async def test_user_attribution_does_not_charge_and_replay_is_idempotent(connection):
    user, run = uuid4(), uuid4()
    call_id = await start(user_id=user, run_id=run)
    await finish(call_id)
    before = deepcopy(connection.rows)
    await finish(call_id)
    assert connection.rows == before
    assert connection.rows[call_id]["user_id"] == user
    assert connection.rows[call_id]["expense_owner"] == "user"
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(call_id, calculated_cost_rub=Decimal(".7"))
    assert connection.rows == before


async def test_duplicate_provider_receipt_blocks_before_customer_billing(connection):
    first, second = await start(), await start()
    await finish(first)
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(second)
    assert connection.rows[first]["status"] == "completed"
    assert connection.rows[second]["status"] == "ambiguous"
    assert connection.rows[second]["provider_request_id"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("tokens_in", True),
        ("tokens_out", -1),
        ("cache_read_tokens", 1.5),
        ("provider_cost_rub", Decimal("NaN")),
        ("provider_cost_usd", Decimal("-1")),
        ("calculated_cost_rub", True),
        ("cost_provenance", {"prompt": "must not be stored"}),
    ],
)
async def test_invalid_receipt_never_writes_unsafe_data(connection, field, value):
    call_id = await start()
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(call_id, **{field: value})
    assert connection.rows[call_id]["status"] == "started"


async def test_missing_receipt_and_unknown_attempt_are_nonreplayable(connection):
    call_id = await start()
    with pytest.raises(BillingReconciliationRequiredError):
        await provider_calls.finish_call(call_id)
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(uuid4())
    await provider_calls.finish_call(call_id, status="ambiguous", error_type="ReadTimeout")
    assert connection.rows[call_id]["provider_cost_rub"] is None


async def test_database_failure_is_safe_and_start_fails_closed(monkeypatch):
    def unavailable():
        raise RuntimeError("private database connection detail")

    monkeypatch.setattr(provider_calls, "get_pool", unavailable)
    with pytest.raises(BillingReconciliationRequiredError) as raised:
        await start()
    assert "private" not in str(raised.value)
    with pytest.raises(BillingReconciliationRequiredError) as raised:
        await finish(uuid4())
    assert raised.value.details["provider_charge_ambiguous"] is True


async def test_usage_link_can_be_added_but_never_rebound(connection):
    call_id = await start(user_id=uuid4())
    await finish(call_id)
    usage = uuid4()
    await finish(call_id, usage_id=usage)
    assert connection.rows[call_id]["usage_id"] == usage
    with pytest.raises(BillingReconciliationRequiredError):
        await finish(call_id, usage_id=uuid4())
    assert connection.rows[call_id]["usage_id"] == usage


async def test_zero_cost_completed_call_without_provider_id_is_recorded(connection):
    call_id = await start()
    await finish(call_id, provider_request_id=None, calculated_cost_rub=Decimal(0))
    assert connection.rows[call_id]["status"] == "completed"
    assert connection.rows[call_id]["calculated_cost_rub"] == 0


async def test_database_error_after_start_preserves_started_attempt(connection, monkeypatch):
    call_id = await start()

    async def failure(*args):
        raise RuntimeError("private database error")

    monkeypatch.setattr(connection, "execute", failure)
    with pytest.raises(BillingReconciliationRequiredError) as raised:
        await finish(call_id)
    assert "private" not in str(raised.value)
    assert connection.rows[call_id]["status"] == "started"
