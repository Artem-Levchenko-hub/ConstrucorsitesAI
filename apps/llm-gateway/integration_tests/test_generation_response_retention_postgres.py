"""Real isolated PostgreSQL reservations and body lifecycle; never provider calls."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import test_billing_settlement_postgres as fixture_source
from test_generation_attempts_postgres import intent

database_url = fixture_source.database_url
pool = fixture_source.pool
MIGRATION_PATH = (
    Path(__file__).resolve().parents[2] / "api/migrations/versions/0087_generation_responses.py"
)


async def test_body_lifecycle_is_separate_from_financial_attempt(pool):
    identity = await intent(pool)
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM generation_response_budgets") == 0
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM generation_responses WHERE attempt_id=$1", identity.attempt_id
            )
            == 0
        )
        assert (
            await conn.fetchval(
                "SELECT phase FROM generation_provider_attempts WHERE attempt_id=$1",
                identity.attempt_id,
            )
            == "reserved"
        )


@pytest.mark.parametrize("mode", ["unit-identity", "unit-signed", "unit-wrong-purpose", "unit-wrong-identity", "retained"])
async def test_durable_local_transcript_rejection_does_not_authorize_a_new_dispatch(
    pool, monkeypatch, mode,
):
    from dataclasses import replace
    from unittest.mock import AsyncMock

    import httpx
    from fastapi import FastAPI

    from yleum_gateway.core import db
    from yleum_gateway.core import generation_response_auth as auth
    from yleum_gateway.core.config import reset_settings_cache
    from yleum_gateway.routers import generation_responses, messages_native
    from yleum_gateway.services import generation_attempts, generation_response_capture
    from yleum_gateway.services.generation_identity import request_digest

    route = "/v1/messages"
    authenticated = mode == "retained"
    durable = mode in {"retained", "unit-signed"}
    body = {
        "model": "claude-sonnet-5.5",
        "messages": [{"role": "assistant", "content": [
            {"type": "tool_use", "id": "read-one", "name": "read_file", "input": {}},
        ]}],
    }
    identity = replace(await intent(pool), request_sha256=request_digest(route, body))
    body["metadata"] = {
        "run_id": str(identity.run_id), "project_id": str(identity.project_id),
        "generation_provider_identity": identity.to_wire(),
    }
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_provider_attempts SET request_sha256=$2 WHERE attempt_id=$1",
            identity.attempt_id, identity.request_sha256,
        )
    monkeypatch.setenv("GENERATION_PROVIDER_ATTEMPTS_ENABLED", "true")
    monkeypatch.setenv("GENERATION_RESPONSE_RETENTION_ENABLED", str(authenticated).lower())
    monkeypatch.setenv("GENERATION_RESPONSE_SIGNING_SECRET", "synthetic-native-refusal-secret-over-32-bytes")
    monkeypatch.setattr(messages_native, "native_messages_route", lambda: ("synthetic", "https://provider.test/v1"))
    monkeypatch.setattr(db, "get_pool", lambda: pool)
    monkeypatch.setattr(generation_attempts, "get_pool", lambda: pool)
    preflight = AsyncMock(side_effect=AssertionError("local rejection reached provider admission"))
    monkeypatch.setattr(generation_response_capture, "preflight_response_store", preflight)
    reset_settings_cache()
    try:
        app = FastAPI()
        app.include_router(messages_native.router)
        app.include_router(generation_responses.router)
        base = "http://gateway.test"
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=base) as client:
            if authenticated:
                unsigned = await client.post(route, json=body)
                assert unsigned.status_code == 403
            record = {auth.HEADER: auth.mint_generation_response_token(
                identity, purpose="generation_response.record",
            )} if authenticated else {}
            if mode.startswith("unit-") and mode != "unit-identity":
                signer = replace(identity, request_sha256="c" * 64) if mode == "unit-wrong-identity" else identity
                record["x-generation-transcript-authorization"] = auth.mint_generation_response_token(
                    signer, purpose="generation_response.record" if mode == "unit-wrong-purpose"
                    else "generation_attempt.refusal",
                )
            refused = await client.post(route, json=body, headers=record)
            repeated = await client.post(route, json=body, headers=record)
            read = {auth.HEADER: auth.mint_generation_response_token(
                identity, purpose="generation_response.read",
            )}
            read_path = f"/_internal/generation-responses/{identity.attempt_id}"
            retained = await client.get(read_path, headers=read)
            if authenticated:
                wrong_digest = replace(identity, request_sha256="c" * 64)
                mismatched = await client.get(read_path, headers={
                    auth.HEADER: auth.mint_generation_response_token(
                        wrong_digest, purpose="generation_response.read",
                    ),
                })
                assert mismatched.status_code == 409
            transformed = await client.post(route, json={
                **body, "messages": [{"role": "user", "content": "new valid context"}],
            }, headers=record)
        assert refused.status_code == 400
        assert repeated.status_code == 400 and repeated.json() == refused.json()
        details = {
            "kind": "native_transcript_rejected",
            "reason": "native_transcript_rejected" if durable else "unresolved_tool_calls",
            "provider_charge_ambiguous": False, **({"durable": True} if durable else {}),
        }
        assert refused.json()["error"]["details"] == details
        if authenticated:
            assert retained.status_code == 200
            assert retained.json() == {
                "version": 1, "identity": identity.to_wire(), "state": "rejected",
                "error": {"type": "invalid_request_error", "details": details},
            }
        else:
            assert retained.status_code == 503
        if durable:
            assert (await generation_attempts.reserve_generation_attempt(identity)).action == "pending"
        assert transformed.status_code == 409
        preflight.assert_not_awaited()
    finally:
        reset_settings_cache()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT phase,provider_call_id,terminal_reason FROM generation_provider_attempts WHERE attempt_id=$1",
            identity.attempt_id,
        )
        assert tuple(row.values()) == (
            ("closed", None, "native_transcript_rejected") if durable else ("reserved", None, None)
        )
        assert await conn.fetchval("SELECT count(*) FROM provider_calls WHERE run_id=$1", identity.run_id) == 0
        assert await conn.fetchval(
            "SELECT count(*) FROM generation_responses WHERE attempt_id=$1", identity.attempt_id,
        ) == 0


async def test_concurrent_initial_reservations_never_overspend(pool, monkeypatch):
    from yleum_gateway.services import generation_response_ledger as service

    monkeypatch.setattr(service, "get_pool", lambda: pool)
    identities = [await intent(pool) for _ in range(4)]
    capacity = service.CapacitySnapshot(
        "synthetic-private",
        2_200_000,
        10_000_000,
        uuid4(),
        uuid4(),
        expires_at=int(datetime.now(UTC).timestamp()) + 15,
    )

    async def admit(identity):
        try:
            return await service.admit_response(identity, capacity)
        except service.ResponseIndeterminate:
            return None

    admitted = await asyncio.gather(*(admit(item) for item in identities))
    assert sum(value is not None for value in admitted) == 2
    async with pool.acquire() as conn:
        allocated = await conn.fetchval(
            "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1",
            capacity.bucket,
        )
        assert 0 < allocated <= capacity.quota_bytes
        assert await conn.fetchval("SELECT count(*) FROM provider_calls") == 0


async def test_snapshot_before_other_writer_ack_does_not_regrant_physical_space(pool, monkeypatch):
    from yleum_gateway.services import generation_response_ledger as ledger

    monkeypatch.setattr(ledger, "get_pool", lambda: pool)
    first, second = await intent(pool), await intent(pool)
    # Both snapshots precede the first writer's materialization. The second
    # snapshot cannot deduct an ACK that happened after its measurement.
    snapshot = ledger.CapacitySnapshot(
        "snapshot-" + uuid4().hex,
        10_000_000,
        1_500_000,
        uuid4(),
        uuid4(),
        expires_at=int(datetime.now(UTC).timestamp()) + 15,
    )
    writer = await ledger.admit_response(first, snapshot)
    part = {
        "kind": "chunks",
        "index": 0,
        "key": "synthetic/ack",
        "sha256": "a" * 64,
        "bytes": 900_000,
    }
    await writer.reserve(part)
    await writer.acknowledge(part)
    with pytest.raises(ledger.ResponseIndeterminate, match="capacity unavailable"):
        await ledger.admit_response(second, snapshot)
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM generation_responses WHERE attempt_id=$1", second.attempt_id
            )
            == 0
        )
        assert await conn.fetchval("SELECT count(*) FROM provider_calls") == 0


async def test_capacity_expiry_while_pool_waits_never_grants_admission(pool, monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    import httpx

    from yleum_gateway.core import generation_response_auth as auth
    from yleum_gateway.services import generation_response_capture as capture
    from yleum_gateway.services import generation_response_ledger as ledger

    identity, nonce, epoch = await intent(pool), uuid4(), uuid4()
    clock = [datetime.now(UTC)]
    secret = "synthetic-capacity-secret-over-32-bytes"
    values = {
        "version": 1,
        "bucket": "expired-snapshot",
        "epoch": str(epoch),
        "quota_bytes": 10000000,
        "free_bytes": 10000000,
        "measured_at": int(clock[0].timestamp()),
    }
    token = auth.sign_capacity_snapshot(values, identity, str(nonce), secret=secret)

    class Clock:
        @staticmethod
        def now(tz):
            return clock[0]

    class WaitingPool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn:
                clock[0] += timedelta(seconds=16)
                yield conn

    monkeypatch.setattr(auth, "datetime", Clock)
    monkeypatch.setattr(auth, "_capacity_secret", lambda value=None: secret)
    monkeypatch.setattr(ledger, "_now", lambda: clock[0].timestamp(), raising=False)
    monkeypatch.setattr(ledger, "get_pool", WaitingPool)
    monkeypatch.setattr(capture, "uuid4", lambda: nonce)
    monkeypatch.setattr(capture, "validate_current_identity", AsyncMock())
    monkeypatch.setattr(capture, "PrivateObjects", lambda: SimpleNamespace(preflight=AsyncMock()))
    monkeypatch.setattr(
        capture,
        "get_settings",
        lambda: SimpleNamespace(
            generation_response_capacity_url="http://capacity.test",
            generation_response_s3_bucket=values["bucket"],
            generation_response_storage_epoch=str(epoch),
            generation_response_storage_budget_bytes=10000000,
            generation_response_capacity_min_free_bytes=0,
        ),
    )
    actual_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: actual_client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json={"assertion": token})
            ),
            **kwargs,
        ),
    )
    with pytest.raises(ledger.ResponseIndeterminate):
        await capture.preflight_response_store(identity)
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM generation_responses WHERE attempt_id=$1", identity.attempt_id
            )
            == 0
        )
        assert await conn.fetchval("SELECT count(*) FROM provider_calls") == 0


@pytest.mark.parametrize("committed", [False, True])
async def test_unknown_storage_admission_commit_never_grants_dispatch(pool, monkeypatch, committed):
    from contextlib import asynccontextmanager

    from yleum_gateway.services import generation_response_ledger as ledger

    identity = await intent(pool)

    class Connection:
        def __init__(self, actual):
            self.actual = actual

        def __getattr__(self, name):
            return getattr(self.actual, name)

        @asynccontextmanager
        async def transaction(self):
            async with self.actual.transaction():
                yield
                if not committed:
                    raise OSError("synthetic unknown commit")
            raise OSError("synthetic lost committed acknowledgement")

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            async with pool.acquire() as conn:
                yield Connection(conn)

    monkeypatch.setattr(ledger, "get_pool", lambda: Pool())
    capacity = ledger.CapacitySnapshot(
        "unknown-" + uuid4().hex,
        10000000,
        10000000,
        uuid4(),
        uuid4(),
        expires_at=int(datetime.now(UTC).timestamp()) + 15,
    )
    permissions = []
    with pytest.raises(ledger.ResponseIndeterminate):
        permissions.append(await ledger.admit_response(identity, capacity))
    assert permissions == []
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT count(*) FROM generation_responses WHERE attempt_id=$1", identity.attempt_id
        ) == int(committed)
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM provider_calls WHERE run_id=$1", identity.run_id
            )
            == 0
        )
        if committed:
            assert (
                await conn.fetchval(
                    "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1",
                    capacity.bucket,
                )
                > 0
            )


class Objects:
    def __init__(self):
        self.data = {}
        self.reads = 0

    async def put(self, key, data):
        self.data[key] = data

    async def get(self, key):
        self.reads += 1
        return self.data[key]

    async def delete(self, key):
        self.data.pop(key, None)


async def stored(pool, monkeypatch, *, reason="completed"):
    from yleum_gateway.core import db
    from yleum_gateway.services import generation_attempts as attempts
    from yleum_gateway.services import generation_response_ledger as ledger
    from yleum_gateway.services.generation_response_store import ChunkWriter

    monkeypatch.setattr(db, "get_pool", lambda: pool)
    monkeypatch.setattr(attempts, "get_pool", lambda: pool)
    monkeypatch.setattr(ledger, "get_pool", lambda: pool)
    identity = await intent(pool)
    writer = await ledger.admit_response(
        identity,
        ledger.CapacitySnapshot(
            "owned-" + str(uuid4()),
            10000000,
            10000000,
            uuid4(),
            uuid4(),
            expires_at=int(datetime.now(UTC).timestamp()) + 15,
        ),
    )
    call = await attempts.dispatch(
        identity,
        route="/v1/messages",
        model="claude-sonnet-5.5",
        user_id=identity.user_id,
        run_id=identity.run_id,
        project_id=identity.project_id,
    )
    # Synthetic settled journal receipt: this fixture tests body locks/lifecycle,
    # not monetary reconciliation (covered by the joint settlement suites).
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE provider_calls SET status=$3,finished_at=now(),receipt_hash=$2 WHERE id=$1",
            call,
            "c" * 64,
            "completed" if reason == "completed" else "failed",
        )
        await conn.execute(
            "UPDATE generation_provider_attempts SET phase='closed',terminal_reason=$2 WHERE attempt_id=$1",
            identity.attempt_id,
            reason,
        )
    objects = Objects()

    async def body():
        yield b"owned response bytes"

    await ChunkWriter(identity.attempt_id, objects, writer, chunk_bytes=4).store(
        body(), finish_reason="stop", route="/v1/messages"
    )
    await writer.reconciled()
    return identity, writer, objects, call


@pytest.mark.parametrize("reason", ["preconnect", "rate_limit_refused"])
async def test_confirmed_zero_charge_terminal_body_is_retained_without_new_post(
    pool, monkeypatch, reason
):
    from yleum_gateway.services.generation_response_store import load_generation_response

    identity, _, objects, _ = await stored(pool, monkeypatch, reason=reason)
    assert await load_generation_response(identity, objects=objects) == b"owned response bytes"


async def test_read_integrity_and_foreign_owner_fail_before_object_load(pool, monkeypatch):
    from yleum_gateway.services.generation_response_store import (
        ResponseIndeterminate,
        load_generation_response,
    )

    identity, _, objects, _ = await stored(pool, monkeypatch)
    assert await load_generation_response(identity, objects=objects) == b"owned response bytes"
    key = next(key for key in objects.data if "/chunks/" in key)
    objects.data[key] = b"corrupt"
    with pytest.raises(ResponseIndeterminate):
        await load_generation_response(identity, objects=objects)
    before = objects.reads
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_runs SET status='cancelled' WHERE id=$1", identity.run_id
        )
    with pytest.raises(ResponseIndeterminate):
        await load_generation_response(identity, objects=objects)
    assert objects.reads == before


@pytest.mark.parametrize(
    "field",
    [
        "attempt_id",
        "run_id",
        "project_id",
        "user_id",
        "prompt_hash",
        "request_sha256",
        "owner_transfer",
    ],
)
async def test_current_identity_changes_deny_before_object_read(pool, monkeypatch, field):
    from dataclasses import replace

    from yleum_gateway.services.generation_response_store import (
        ResponseIndeterminate,
        load_generation_response,
    )

    identity, _, objects, _ = await stored(pool, monkeypatch)
    before = objects.reads
    if field == "owner_transfer":
        other = await intent(pool)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE projects SET owner_id=$2 WHERE id=$1", identity.project_id, other.user_id
            )
        changed = identity
    else:
        changed = replace(
            identity,
            **{field: "f" * 64 if field.endswith("hash") or field == "request_sha256" else uuid4()},
        )
    with pytest.raises(ResponseIndeterminate):
        await load_generation_response(changed, objects=objects)
    assert objects.reads == before


async def test_completed_financial_receipt_without_body_is_not_recoverable(pool, monkeypatch):
    from yleum_gateway.services.generation_response_store import (
        ResponseIndeterminate,
        load_generation_response,
    )

    identity, _, objects, call = await stored(pool, monkeypatch)
    async with pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM generation_response_chunks WHERE attempt_id=$1", identity.attempt_id
        )
        await conn.execute(
            "DELETE FROM generation_responses WHERE attempt_id=$1", identity.attempt_id
        )
        assert await conn.fetchval(
            "SELECT receipt_hash IS NOT NULL FROM provider_calls WHERE id=$1", call
        )
    before = objects.reads
    with pytest.raises(ResponseIndeterminate):
        await load_generation_response(identity, objects=objects)
    assert objects.reads == before


async def test_cleanup_holds_and_terminal_ttl_preserve_all_financial_evidence(pool, monkeypatch):
    from yleum_gateway.services import generation_response_cleanup as cleanup

    identity, writer, objects, call = await stored(pool, monkeypatch)
    monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
    monkeypatch.setattr(
        cleanup,
        "get_settings",
        lambda: SimpleNamespace(
            generation_response_cleanup_enabled=True,
            generation_response_retention_enabled=True,
            generation_response_retention_seconds=604800,
        ),
    )
    now = datetime.now(UTC)
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 0
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_runs SET status='completed',finished_at=$2 WHERE id=$1",
            identity.run_id,
            now - timedelta(days=8),
        )
        await conn.execute(
            "UPDATE generation_responses SET reconciled_at=$2,reconciliation_hold=true WHERE attempt_id=$1",
            identity.attempt_id,
            now - timedelta(days=8),
        )
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 0
    assert objects.data
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_responses SET reconciliation_hold=false WHERE attempt_id=$1",
            identity.attempt_id,
        )
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 1
    assert not objects.data
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM generation_response_chunks WHERE attempt_id=$1",
                identity.attempt_id,
            )
            == 0
        )
        assert (
            await conn.fetchval("SELECT status FROM provider_calls WHERE id=$1", call)
            == "completed"
        )
        assert (
            await conn.fetchval(
                "SELECT phase FROM generation_provider_attempts WHERE attempt_id=$1",
                identity.attempt_id,
            )
            == "closed"
        )
        assert (
            await conn.fetchval(
                "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1",
                writer.bucket,
            )
            == 0
        )


@pytest.fixture
async def deleted_project_body(pool, monkeypatch):
    """A reconciled paid response with real journal, usage and chunk records."""
    from test_generation_response_reconciliation_postgres import finished

    from yleum_gateway.core import db
    from yleum_gateway.services import billing
    from yleum_gateway.services import generation_response_cleanup as cleanup
    from yleum_gateway.services import generation_response_ledger as ledger
    from yleum_gateway.services.generation_response_store import ChunkWriter

    monkeypatch.setattr(db, "get_pool", lambda: pool)
    monkeypatch.setattr(ledger, "get_pool", lambda: pool)
    monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
    settings = SimpleNamespace(
        generation_response_cleanup_enabled=False,
        generation_response_retention_enabled=True,
        generation_response_retention_seconds=604800,
    )
    monkeypatch.setattr(cleanup, "get_settings", lambda: settings)
    bucket = "deleted-" + uuid4().hex
    objects = Objects()

    async def admit(identity):
        nonlocal writer
        writer = await ledger.admit_response(
            identity,
            ledger.CapacitySnapshot(
                bucket, 10_000_000, 10_000_000, uuid4(), uuid4(),
                int(datetime.now(UTC).timestamp()) + 15,
            ),
        )

    async def body():
        yield b"private response"

    writer = None
    identity, call, charge = await finished(pool, monkeypatch, before=admit)
    await billing.charge(**charge)
    await ChunkWriter(identity.attempt_id, objects, writer, chunk_bytes=4).store(
        body(), finish_reason="stop", route="/v1/messages"
    )
    await writer.reconciled()
    try:
        yield SimpleNamespace(
            identity=identity, call=call, settings=settings, objects=objects, bucket=bucket,
            sweep=cleanup.delete_expired_generation_responses,
        )
    finally:
        # Tests share the database. A simulated future sweep must never pick up
        # a retained body belonging to another test's private object store.
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE generation_responses SET reconciliation_hold=true "
                "WHERE attempt_id=$1 AND state='complete'", identity.attempt_id,
            )


async def _retire_project(conn, identity, *, keep_project=False):
    # Mirror the API's durable intent, ledger detachment and FK cascades.
    async with conn.transaction():
        await conn.execute(
            "UPDATE generation_provider_attempts SET project_deleted_at=now() WHERE attempt_id=$1",
            identity.attempt_id,
        )
        await conn.execute(
            "UPDATE usage SET project_id=NULL,run_id=NULL,message_id=NULL WHERE project_id=$1",
            identity.project_id,
        )
        if keep_project:
            await conn.execute("DELETE FROM generation_runs WHERE id=$1", identity.run_id)
        else:
            await conn.execute("DELETE FROM projects WHERE id=$1", identity.project_id)


async def _financial_evidence(conn, call):
    row = await conn.fetchrow(
        "SELECT to_jsonb(c),to_jsonb(u),to_jsonb(s),to_jsonb(a) FROM provider_calls c "
        "JOIN usage u ON u.id=c.usage_id JOIN usage_settlements s ON s.usage_id=u.id "
        "JOIN generation_provider_attempts a ON a.provider_call_id=c.id WHERE c.id=$1", call,
    )
    assert row is not None
    return tuple(row)


async def test_deleted_project_reclaims_only_expired_private_bytes_after_retry(
    pool, deleted_project_body,
):
    case = deleted_project_body
    attempt = case.identity.attempt_id
    async with pool.acquire() as conn:
        await _retire_project(conn, case.identity)
        evidence = await _financial_evidence(conn, case.call)
        allocated = await conn.fetchval(
            "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1", case.bucket,
        )
        assert allocated > 0
    now = datetime.now(UTC)
    assert await case.sweep(now, objects=case.objects) == 0
    expired = now + timedelta(days=8)
    original = case.objects.delete

    async def lose_ack(key):
        await original(key)
        raise OSError("lost object deletion acknowledgement")

    case.objects.delete = lose_ack
    assert await case.sweep(expired, objects=case.objects) == 0
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT state FROM generation_responses WHERE attempt_id=$1", attempt,
        ) == "deleting"
        assert await conn.fetchval(
            "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1", case.bucket,
        ) == allocated
    case.objects.delete = original
    assert await case.sweep(expired, objects=case.objects) == 1
    assert await case.sweep(expired, objects=case.objects) == 0
    assert not case.objects.data
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT state FROM generation_responses WHERE attempt_id=$1", attempt,
        ) == "deleted"
        assert await conn.fetchval(
            "SELECT count(*) FROM generation_response_chunks WHERE attempt_id=$1", attempt,
        ) == 0
        assert await conn.fetchval(
            "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1", case.bucket,
        ) == 0
        assert await _financial_evidence(conn, case.call) == evidence


@pytest.mark.parametrize("blocker", [
    "live", "project_exists", "unmarked", "retention_disabled", "hold", "unreconciled",
    "attempt_deadline", "body_deadline", "recent_attempt", "recent_reconciliation",
    "recent_receipt", "wrong_project", "wrong_run", "wrong_user", "missing_receipt", "ambiguous",
])
async def test_deleted_project_requires_expiry_and_matching_financial_proof(
    pool, deleted_project_body, blocker,
):
    case = deleted_project_body
    now = datetime.now(UTC) + timedelta(days=8)
    attempt = case.identity.attempt_id
    case.settings.generation_response_retention_enabled = blocker != "retention_disabled"
    async with pool.acquire() as conn:
        if blocker == "live":
            await conn.execute(
                "UPDATE generation_runs SET status='completed',finished_at=now() WHERE id=$1",
                case.identity.run_id,
            )
        else:
            await _retire_project(conn, case.identity, keep_project=blocker == "project_exists")
        changes = {
            "unmarked": ("generation_provider_attempts", "project_deleted_at=NULL"),
            "hold": ("generation_responses", "reconciliation_hold=true"),
            "unreconciled": ("generation_responses", "reconciled_at=NULL"),
            "attempt_deadline": ("generation_provider_attempts", "retain_until=now()+interval '9 days'"),
            "body_deadline": ("generation_responses", "retain_until=now()+interval '9 days'"),
            "recent_attempt": ("generation_provider_attempts", "updated_at=now()+interval '2 days'"),
            "recent_reconciliation": ("generation_responses", "reconciled_at=now()+interval '2 days'"),
            "recent_receipt": ("provider_calls", "finished_at=now()+interval '2 days'"),
            "wrong_project": ("provider_calls", "project_id=NULL"),
            "wrong_run": ("provider_calls", "run_id=NULL"),
            "wrong_user": ("provider_calls", "user_id=gen_random_uuid()"),
            "missing_receipt": ("provider_calls", "receipt_hash=NULL"),
            "ambiguous": ("provider_calls", "status='ambiguous'"),
        }
        if blocker in changes:
            table, patch = changes[blocker]
            column, value = ("id", case.call) if table == "provider_calls" else ("attempt_id", attempt)
            assert await conn.execute(
                f"UPDATE {table} SET {patch} WHERE {column}=$1", value,
            ) == "UPDATE 1"
    original = dict(case.objects.data)
    assert original
    assert await case.sweep(now, objects=case.objects) == 0
    assert case.objects.data == original
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT state FROM generation_responses WHERE attempt_id=$1", attempt,
        ) == "complete"


async def test_cleanup_recent_bodies_do_not_starve_due_body(pool, monkeypatch):
    from yleum_gateway.services import generation_response_cleanup as cleanup

    identity, writer, objects, _ = await stored(pool, monkeypatch)
    monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
    monkeypatch.setattr(
        cleanup,
        "get_settings",
        lambda: SimpleNamespace(
            generation_response_cleanup_enabled=True,
            generation_response_retention_enabled=True,
            generation_response_retention_seconds=604800,
        ),
    )
    now = datetime.now(UTC)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_runs SET status='completed',finished_at=$2 WHERE id=$1",
            identity.run_id,
            now - timedelta(days=8),
        )
        await conn.execute(
            "UPDATE generation_responses SET reconciled_at=$2 WHERE attempt_id=$1",
            identity.attempt_id,
            now - timedelta(days=8),
        )
        # Recent bodies sharing a finished task sort before the due body. They
        # have no owned journal, so neither lifetime nor accounting permits GC.
        for _ in range(50):
            other = uuid4()
            await conn.execute(
                "INSERT INTO generation_provider_attempts(attempt_id,run_id,project_id,user_id,dispatch_token,prompt_hash,request_sha256) "
                "SELECT $2,run_id,project_id,user_id,$2,prompt_hash,request_sha256 FROM generation_provider_attempts WHERE attempt_id=$1",
                identity.attempt_id,
                other,
            )
            await conn.execute(
                "INSERT INTO generation_responses(attempt_id,bucket,writer_token,state,allocated_bytes,manifest_key,manifest_sha256,response_sha256,reconciliation_hold,reconciled_at,created_at) "
                "VALUES($1,$2,$1,'complete',0,'synthetic','synthetic','synthetic',false,$3,$4)",
                other,
                writer.bucket,
                now,
                now - timedelta(days=9),
            )
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 1
    assert not objects.data


async def test_read_hold_prevents_cleanup_without_holding_global_budget(pool, monkeypatch):
    from yleum_gateway.services import generation_response_cleanup as cleanup
    from yleum_gateway.services import generation_response_ledger as service
    from yleum_gateway.services.generation_response_store import load_generation_response

    identity, writer, objects, _ = await stored(pool, monkeypatch)
    now = datetime.now(UTC)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_responses SET reconciled_at=$2 WHERE attempt_id=$1",
            identity.attempt_id,
            now - timedelta(days=8),
        )
        epoch = await conn.fetchval(
            "SELECT storage_epoch FROM generation_response_budgets WHERE bucket=$1", writer.bucket
        )
    entered, release = asyncio.Event(), asyncio.Event()
    original_get = objects.get

    async def slow(key):
        entered.set()
        await release.wait()
        return await original_get(key)

    objects.get = slow
    reader = asyncio.create_task(load_generation_response(identity, objects=objects))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE generation_runs SET status='completed',finished_at=$2 WHERE id=$1",
                identity.run_id,
                now - timedelta(days=8),
            )
        monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
        monkeypatch.setattr(
            cleanup,
            "get_settings",
            lambda: SimpleNamespace(
                generation_response_cleanup_enabled=True,
                generation_response_retention_enabled=True,
                generation_response_retention_seconds=604800,
            ),
        )
        assert (
            await asyncio.wait_for(
                cleanup.delete_expired_generation_responses(now, objects=objects), 2
            )
            == 0
        )
        other = await intent(pool)
        await asyncio.wait_for(
            service.admit_response(
                other,
                service.CapacitySnapshot(
                    writer.bucket,
                    10000000,
                    10000000,
                    epoch,
                    uuid4(),
                    expires_at=int(datetime.now(UTC).timestamp()) + 15,
                ),
            ),
            2,
        )
    finally:
        release.set()
        assert await asyncio.wait_for(reader, 3) == b"owned response bytes"
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 1


async def test_duplicate_admission_cannot_hold_global_budget_behind_slow_reader(pool, monkeypatch):
    from yleum_gateway.services import generation_response_ledger as ledger
    from yleum_gateway.services.generation_response_store import load_generation_response

    identity, writer, objects, _ = await stored(pool, monkeypatch)
    other = await intent(pool)
    async with pool.acquire() as conn:
        epoch = await conn.fetchval(
            "SELECT storage_epoch FROM generation_response_budgets WHERE bucket=$1", writer.bucket
        )
    capacity = ledger.CapacitySnapshot(
        writer.bucket,
        10000000,
        10000000,
        epoch,
        uuid4(),
        expires_at=int(datetime.now(UTC).timestamp()) + 15,
    )
    reading, release, duplicate_entered = asyncio.Event(), asyncio.Event(), asyncio.Event()
    actual_get, actual_owned = objects.get, ledger._owned

    async def slow(key):
        reading.set()
        await release.wait()
        return await actual_get(key)

    async def observed_owned(conn, attempt_id, **kwargs):
        if attempt_id == identity.attempt_id:
            duplicate_entered.set()
        return await actual_owned(conn, attempt_id, **kwargs)

    objects.get = slow
    reader = asyncio.create_task(load_generation_response(identity, objects=objects))
    duplicate = None
    try:
        await asyncio.wait_for(reading.wait(), 3)
        monkeypatch.setattr(ledger, "_owned", observed_owned)
        duplicate = asyncio.create_task(ledger.admit_response(identity, capacity))
        await asyncio.wait_for(duplicate_entered.wait(), 3)
        await asyncio.wait_for(ledger.admit_response(other, capacity), 1)
        with pytest.raises(ledger.ResponseIndeterminate):
            await asyncio.wait_for(asyncio.shield(duplicate), 1)
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM provider_calls WHERE run_id=$1", identity.run_id
                )
                == 1
            )
    finally:
        release.set()
        await asyncio.wait_for(reader, 3)
        if duplicate is not None:
            await asyncio.gather(duplicate, return_exceptions=True)


async def test_unknown_delete_keeps_allocations_and_same_namespace_retry_is_safe(pool, monkeypatch):
    from yleum_gateway.services import generation_response_cleanup as cleanup

    identity, writer, objects, call = await stored(pool, monkeypatch)
    now = datetime.now(UTC)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_runs SET status='completed',finished_at=$2 WHERE id=$1",
            identity.run_id,
            now - timedelta(days=8),
        )
        await conn.execute(
            "UPDATE generation_responses SET reconciled_at=$2 WHERE attempt_id=$1",
            identity.attempt_id,
            now - timedelta(days=8),
        )
        allocated = await conn.fetchval(
            "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1", writer.bucket
        )
    monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
    monkeypatch.setattr(
        cleanup,
        "get_settings",
        lambda: SimpleNamespace(
            generation_response_cleanup_enabled=True,
            generation_response_retention_enabled=True,
            generation_response_retention_seconds=604800,
        ),
    )
    original_delete = objects.delete

    async def uncertain(key):
        await original_delete(key)
        raise OSError("synthetic lost deletion acknowledgement")

    objects.delete = uncertain
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 0
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT allocated_bytes FROM generation_response_budgets WHERE bucket=$1",
                writer.bucket,
            )
            == allocated
        )
        assert (
            await conn.fetchval(
                "SELECT state FROM generation_responses WHERE attempt_id=$1", identity.attempt_id
            )
            == "deleting"
        )
        assert await conn.fetchval("SELECT count(*) FROM provider_calls WHERE id=$1", call) == 1
    objects.delete = original_delete
    assert await cleanup.delete_expired_generation_responses(now, objects=objects) == 1
    assert not objects.data


async def test_stale_writer_and_ambiguous_receipt_never_release_hold(pool, monkeypatch):
    from yleum_gateway.services.generation_response_ledger import ResponseLedger
    from yleum_gateway.services.generation_response_store import ResponseIndeterminate

    identity, writer, _, _ = await stored(pool, monkeypatch)
    stale = ResponseLedger(identity.attempt_id, writer.bucket, uuid4())
    with pytest.raises(ResponseIndeterminate):
        await stale.reconciled()
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_responses SET reconciliation_hold=true WHERE attempt_id=$1",
            identity.attempt_id,
        )
        await conn.execute(
            "UPDATE generation_provider_attempts SET phase='indeterminate',terminal_reason=NULL WHERE attempt_id=$1",
            identity.attempt_id,
        )
    with pytest.raises(ResponseIndeterminate):
        await writer.reconciled()
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT reconciliation_hold FROM generation_responses WHERE attempt_id=$1",
            identity.attempt_id,
        )


@pytest.mark.parametrize("mode", ["empty", "populated", "concurrent"])
async def test_body_downgrade_preserves_committed_and_inflight_storage_evidence(
    pool, database_url, mode
):
    import importlib.util

    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    identity = await intent(pool)
    spec = importlib.util.spec_from_file_location("migration_task8", MIGRATION_PATH)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    schema = "task8_downgrade_" + uuid4().hex
    engine = create_async_engine(database_url.replace("postgresql://", "postgresql+asyncpg://", 1))
    pending = None

    def apply(conn, operation):
        migration.op = Operations(MigrationContext.configure(conn))
        getattr(migration, operation)()

    async def insert(conn):
        await conn.execute(
            text(
                f'INSERT INTO "{schema}".generation_responses(attempt_id,bucket,writer_token,allocated_bytes) '
                "VALUES(:id,'private',:token,10)"
            ),
            {"id": identity.attempt_id, "token": uuid4()},
        )

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.execute(text(f'SET LOCAL search_path TO "{schema}",public'))
            await conn.run_sync(apply, "upgrade")
            await conn.execute(
                text(
                    "INSERT INTO generation_response_budgets(bucket,storage_epoch,quota_bytes,observation_nonce) VALUES('private',:id,1000,:id)"
                ),
                {"id": uuid4()},
            )
            if mode == "populated":
                await insert(conn)
        async with engine.connect() as writer, engine.connect() as reader:
            if mode == "concurrent":
                await writer.begin()
                await insert(writer)
            await reader.begin()
            await reader.execute(text(f'SET LOCAL search_path TO "{schema}",public'))
            pid = await reader.scalar(text("SELECT pg_backend_pid()"))
            pending = asyncio.create_task(reader.run_sync(apply, "downgrade"))
            if mode == "concurrent":
                async with engine.connect() as observer:
                    for _ in range(100):
                        blocked = await observer.scalar(
                            text(
                                "SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:id"
                            ),
                            {"id": pid},
                        )
                        await observer.commit()
                        if blocked:
                            break
                        await asyncio.sleep(0.02)
                    else:
                        pytest.fail("downgrade did not wait for actual in-flight storage INSERT")
                await writer.commit()
            if mode == "empty":
                await pending
                await reader.commit()
            else:
                with pytest.raises(RuntimeError, match="evidence prevents downgrade"):
                    await asyncio.wait_for(pending, 5)
                await reader.rollback()
        async with engine.begin() as conn:
            exists = await conn.scalar(
                text("SELECT to_regclass(:name)"), {"name": schema + ".generation_responses"}
            )
            if mode == "empty":
                assert exists is None
            else:
                assert exists is not None
                assert (
                    await conn.scalar(text(f'SELECT count(*) FROM "{schema}".generation_responses'))
                    == 1
                )
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await engine.dispose()


@pytest.mark.parametrize("edge", ["chat", "collected", "native", "sse"])
@pytest.mark.parametrize("failure", [None, "capacity", "storage", "billing"])
async def test_actual_routes_retention_financial_chain_and_one_physical_post(
    pool, monkeypatch, edge, failure
):
    import json
    from dataclasses import replace

    import httpx
    from fastapi import FastAPI

    from yleum_gateway.core import db
    from yleum_gateway.core.config import reset_settings_cache
    from yleum_gateway.core.generation_response_auth import HEADER, mint_generation_response_token
    from yleum_gateway.routers import chat, messages_native
    from yleum_gateway.services import file_logger
    from yleum_gateway.services import (
        generation_attempts as attempts,
    )
    from yleum_gateway.services import (
        generation_response_capture as capture,
    )
    from yleum_gateway.services import generation_response_ledger as ledger
    from yleum_gateway.services.generation_identity import request_digest
    from yleum_gateway.services.generation_response_store import (
        ResponseIndeterminate,
        load_generation_response,
    )

    for module in (db, attempts, ledger):
        monkeypatch.setattr(module, "get_pool", lambda: pool)
    monkeypatch.setenv("GENERATION_PROVIDER_ATTEMPTS_ENABLED", "true")
    monkeypatch.setenv("GENERATION_RESPONSE_RETENTION_ENABLED", "true")
    monkeypatch.setenv("GENERATION_RESPONSE_SIGNING_SECRET", "synthetic-response-purpose-secret-32")
    monkeypatch.setenv("LLMGW_API_KEY", "synthetic-no-provider")
    reset_settings_cache()
    monkeypatch.setattr(file_logger, "log_request", lambda _: None)
    if failure == "billing":
        from unittest.mock import AsyncMock

        monkeypatch.setattr(
            chat.billing,
            "charge",
            AsyncMock(side_effect=RuntimeError("synthetic wallet commit unknown")),
        )
    if failure == "preconnect_unconfirmed":
        from unittest.mock import AsyncMock

        monkeypatch.setattr(messages_native, "_finish_provider_call", AsyncMock(return_value=False))
    route = "/v1/messages" if edge == "native" else "/v1/chat/completions"
    body = {
        "model": "claude-sonnet-5.5",
        "messages": [{"role": "user", "content": "synthetic"}],
        "stream": edge == "sse",
    }
    if edge == "chat":
        body["max_tokens"] = 32
    identity = await intent(pool)
    identity = replace(identity, request_sha256=request_digest(route, body))
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE generation_provider_attempts SET request_sha256=$2 WHERE attempt_id=$1",
            identity.attempt_id,
            identity.request_sha256,
        )
    body["user"] = str(identity.user_id)
    body["metadata"] = {
        "run_id": str(identity.run_id),
        "project_id": str(identity.project_id),
        "user_id": str(identity.user_id),
        "free": True,
        "generation_provider_identity": identity.to_wire(),
    }
    objects = Objects()
    original_put = objects.put

    async def put(key, data):
        if failure == "storage":
            raise OSError("synthetic lost storage")
        await original_put(key, data)

    objects.put = put

    async def preflight(bound):
        assert bound == identity
        if failure == "capacity":
            raise ResponseIndeterminate("synthetic missing capacity authority")
        return objects, await ledger.admit_response(
            bound,
            ledger.CapacitySnapshot(
                "route-" + uuid4().hex,
                10000000,
                10000000,
                uuid4(),
                uuid4(),
                expires_at=int(datetime.now(UTC).timestamp()) + 15,
            ),
        )

    monkeypatch.setattr(capture, "preflight_response_store", preflight)
    posts, observations = [], []
    loop = asyncio.get_running_loop()
    tool = {
        "id": "call_synthetic_exact",
        "type": "function",
        "function": {
            "name": "write_file",
            "arguments": '{"path":"src/example.ts","content":"synthetic retained tool bytes"}',
        },
    }

    async def committed():
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT a.phase,b.state,b.allocated_bytes FROM generation_provider_attempts a JOIN generation_responses b USING(attempt_id) WHERE a.attempt_id=$1",
                identity.attempt_id,
            )
            observations.append(tuple(row.values()))

    def result(request):
        payload = json.loads(request.content)
        posts.append(payload)
        if failure in {"preconnect", "preconnect_unconfirmed"}:
            raise httpx.ConnectError("synthetic before provider acceptance", request=request)
        response = {
            "id": "synthetic-" + str(identity.attempt_id),
            "model": "claude-sonnet-5.5",
            "choices": [
                {
                    "finish_reason": "tool_calls",
                    "message": {"role": "assistant", "content": "retained", "tool_calls": [tool]},
                }
            ],
            "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
        }
        headers = {"x-llmgw-request-id": response["id"], "x-llmgw-cost-rub": "0"}
        if payload.get("stream"):
            response["choices"] = [
                {
                    "delta": {
                        "content": "retained",
                        "tool_calls": [{"index": 0, **tool}],
                        "native_blocks": [
                            {"type": "image", "source": {"type": "base64", "data": "c3ludGhldGlj"}}
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ]
            return httpx.Response(
                200,
                headers=headers,
                content="data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n",
            )
        return httpx.Response(200, headers=headers, json=response)

    def reply(request):
        asyncio.run_coroutine_threadsafe(committed(), loop).result(timeout=3)
        return result(request)

    async def async_reply(request):
        await committed()
        return result(request)

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kw: httpx.MockTransport(reply))
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", lambda **kw: httpx.MockTransport(async_reply))
    app = FastAPI()
    app.include_router(chat.router)
    app.include_router(messages_native.router)
    headers = {
        HEADER: mint_generation_response_token(identity, purpose="generation_response.record")
    }
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app)) as client:
        first = await client.post("http://gateway.test" + route, json=body, headers=headers)
        second = await client.post("http://gateway.test" + route, json=body, headers=headers)
    await capture.drain_captures()
    assert second.status_code in {409, 503}, second.text
    if failure == "capacity":
        assert posts == [] and first.status_code in {409, 503}
    else:
        assert len(posts) == 1 and observations[0][0:2] == ("dispatching", "uploading")
        assert observations[0][2] > 0
        if failure in {"storage", "billing", "preconnect_unconfirmed"}:
            assert first.status_code == 503 or (edge == "sse" and "[DONE]" not in first.text)
            with pytest.raises(ResponseIndeterminate):
                await load_generation_response(identity, objects=objects)
            if failure == "billing":
                assert b"retained" in b"".join(
                    value for key, value in objects.data.items() if "/chunks/" in key
                )
                async with pool.acquire() as conn:
                    body_row = await conn.fetchrow(
                        "SELECT state,reconciliation_hold FROM generation_responses WHERE attempt_id=$1",
                        identity.attempt_id,
                    )
                    assert tuple(body_row.values()) == ("complete", True)
                    await conn.execute(
                        "UPDATE generation_runs SET status='completed',finished_at=now()-interval '8 days' WHERE id=$1",
                        identity.run_id,
                    )
                    await conn.execute(
                        "UPDATE generation_responses SET reconciled_at=now()-interval '8 days' WHERE attempt_id=$1",
                        identity.attempt_id,
                    )
                from yleum_gateway.services import generation_response_cleanup as cleanup

                monkeypatch.setattr(cleanup, "get_pool", lambda: pool)
                monkeypatch.setattr(
                    cleanup,
                    "get_settings",
                    lambda: SimpleNamespace(
                        generation_response_cleanup_enabled=True,
                        generation_response_retention_enabled=True,
                        generation_response_retention_seconds=604800,
                    ),
                )
                assert (
                    await cleanup.delete_expired_generation_responses(
                        datetime.now(UTC), objects=objects
                    )
                    == 0
                )
                assert objects.data
        elif failure == "preconnect":
            assert first.status_code == 502, first.text
            saved = await load_generation_response(identity, objects=objects)
            assert json.loads(saved)["body"]["error"]["details"]["retry_safe"] is True
            async with pool.acquire() as conn:
                assert await conn.fetchval(
                    "SELECT reconciliation_hold FROM generation_responses WHERE attempt_id=$1",
                    identity.attempt_id,
                ) is False
        else:
            assert first.status_code == 200, first.text
            # Task9 restart recovery cannot rely on the vanished capture's
            # in-process marker. The same financial commit must link its usage.
            async with pool.acquire() as conn:
                linked = await conn.fetchrow(
                    "SELECT c.usage_id,s.status FROM generation_provider_attempts a "
                    "JOIN provider_calls c ON c.id=a.provider_call_id "
                    "LEFT JOIN usage_settlements s ON s.usage_id=c.usage_id "
                    "WHERE a.attempt_id=$1", identity.attempt_id,
                )
                assert linked['usage_id'] is not None
                assert linked['status'] == 'deferred'
            saved = await load_generation_response(identity, objects=objects)
            assert saved
            envelope = json.loads(saved.splitlines()[0])
            if edge == "sse":
                raw_event = json.loads(json.loads(saved.splitlines()[1]))
                assert raw_event["choices"][0]["delta"]["tool_calls"] == [{"index": 0, **tool}]
                assert (
                    raw_event["choices"][0]["delta"]["native_blocks"][0]["source"]["data"]
                    == "c3ludGhldGlj"
                )
            elif edge == "native":
                item = next(
                    block for block in envelope["body"]["content"] if block["type"] == "tool_use"
                )
                assert item["id"] == tool["id"] and item["name"] == tool["function"]["name"]
                assert item["input"] == json.loads(tool["function"]["arguments"])
            else:
                assert envelope["body"]["choices"][0]["message"]["tool_calls"] == [tool]
            if edge == "sse":
                assert "[DONE]" in first.text
        async with pool.acquire() as conn:
            assert (
                await conn.fetchval(
                    "SELECT count(*) FROM provider_calls WHERE run_id=$1", identity.run_id
                )
                == 1
            )
            assert (
                await conn.fetchval(
                    "SELECT balance_rub FROM wallets WHERE user_id=$1", identity.user_id
                )
                == 100
            )
    reset_settings_cache()


@pytest.mark.parametrize("confirmed", [True, False])
async def test_native_preconnect_releases_body_hold_only_after_committed_receipt(
    pool, monkeypatch, confirmed
):
    await test_actual_routes_retention_financial_chain_and_one_physical_post(
        pool, monkeypatch, "native", "preconnect" if confirmed else "preconnect_unconfirmed"
    )


@pytest.mark.parametrize("contender", ["provider", "receiver"])
@pytest.mark.parametrize("first", ["reject", "contender"])
async def test_native_refusal_serializes_with_provider_and_receiver_admission(
    pool, monkeypatch, contender, first,
):
    from yleum_gateway.services import generation_attempts as attempts
    from yleum_gateway.services import generation_response_ledger as ledger

    identity = await intent(pool)
    monkeypatch.setattr(attempts, "get_pool", lambda: pool)
    monkeypatch.setattr(ledger, "get_pool", lambda: pool)
    admission = await attempts.reserve_generation_attempt(identity)
    assert admission.dispatch_token is not None
    locked, contender_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = attempts._owned

    async def gate(*args, **kwargs):
        task = asyncio.current_task()
        assert task is not None
        if task.get_name() != first:
            contender_started.set()
        row = await original(*args, **kwargs)
        if task.get_name() == first:
            locked.set()
            await release.wait()
        return row

    async def reject():
        await attempts.close_native_transcript_rejection(identity)

    async def admit():
        if contender == "provider":
            return await attempts.mark_attempt_dispatching(
                identity.attempt_id, dispatch_token=admission.dispatch_token,
                route="/v1/messages", model="claude-sonnet-5.5", user_id=identity.user_id,
                project_id=identity.project_id, run_id=identity.run_id,
            )
        return await ledger.admit_response(identity, ledger.CapacitySnapshot(
            "refusal-race-" + uuid4().hex, 2_200_000, 10_000_000, uuid4(), uuid4(),
            expires_at=int(datetime.now(UTC).timestamp()) + 15,
        ))

    monkeypatch.setattr(attempts, "_owned", gate)
    monkeypatch.setattr(ledger, "_owned", gate)
    calls = {"reject": reject, "contender": admit}
    second = "contender" if first == "reject" else "reject"
    async with asyncio.timeout(5):
        first_call = asyncio.create_task(calls[first](), name=first)
        await locked.wait()
        second_call = asyncio.create_task(calls[second](), name=second)
        await contender_started.wait()
        release.set()
        winner, loser = await asyncio.gather(first_call, second_call, return_exceptions=True)
    assert not isinstance(winner, BaseException)
    assert isinstance(loser, (attempts.AttemptConflict, ledger.ResponseIndeterminate))
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT phase,terminal_reason,provider_call_id FROM generation_provider_attempts WHERE attempt_id=$1",
            identity.attempt_id,
        )
        receipt_exists = await conn.fetchval(
            "SELECT EXISTS(SELECT 1 FROM generation_responses WHERE attempt_id=$1)", identity.attempt_id,
        )
        if first == "reject":
            assert tuple(row.values()) == ("closed", "native_transcript_rejected", None)
            assert not receipt_exists
        elif contender == "receiver":
            assert tuple(row.values()) == ("reserved", None, None)
            assert receipt_exists
        else:
            assert tuple(row.values()) == ("dispatching", None, winner)
            assert not receipt_exists


async def test_native_refusal_constraint_rejects_other_null_call_and_paid_refusal_states(pool, monkeypatch):
    import asyncpg

    from yleum_gateway.services import generation_attempts as attempts

    identity = await intent(pool)
    async with pool.acquire() as conn:
        for change in (
            "phase='closed', terminal_reason=NULL",
            "phase='closed', terminal_reason='preconnect'",
            "phase='closed', terminal_reason='native_transcript_rejected', response_sha256='invalid'",
            "terminal_reason='native_transcript_rejected'",
        ):
            with pytest.raises(asyncpg.CheckViolationError):
                await conn.execute(
                    f"UPDATE generation_provider_attempts SET {change} WHERE attempt_id=$1",
                    identity.attempt_id,
                )
    monkeypatch.setattr(attempts, "get_pool", lambda: pool)
    admission = await attempts.reserve_generation_attempt(identity)
    assert admission.dispatch_token is not None
    await attempts.mark_attempt_dispatching(
        identity.attempt_id, dispatch_token=admission.dispatch_token,
        route="/v1/messages", model="claude-sonnet-5.5", user_id=identity.user_id,
        project_id=identity.project_id, run_id=identity.run_id,
    )
    async with pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE generation_provider_attempts SET phase='closed', terminal_reason='native_transcript_rejected' "
                "WHERE attempt_id=$1", identity.attempt_id,
            )
