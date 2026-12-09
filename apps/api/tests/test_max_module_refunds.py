import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.app_integration import AccountIntegration, ProjectIntegrationBinding
from yleum_api.models.integration_operation import IntegrationOperation
from yleum_api.models.user import User
from yleum_api.routers import projects
from yleum_api.services import module_refunds as refunds
from yleum_api.services import orchestrator_placement
from yleum_api.services.module_refund_lines import money


@pytest.fixture
async def sale(client, db_session, monkeypatch):
    owner = User(email="refund-owner@example.test")
    other = User(email="refund-other@example.test")
    db_session.add_all([owner, other])
    await db_session.commit()
    app.dependency_overrides[get_current_user] = lambda: owner
    monkeypatch.setattr(projects, "require_max_studio_access", AsyncMock())
    monkeypatch.setattr(projects, "assert_can_create_project", AsyncMock())
    monkeypatch.setattr(projects, "admit_new_project_cell", lambda _: True)
    monkeypatch.setattr(
        orchestrator_placement, "choose_orchestrator", AsyncMock(return_value="commerce")
    )
    created = await client.post(
        "/api/max/module-projects",
        json=dict(
            request_id=str(uuid4()),
            name="Салон",
            composition=dict(
                preset="beauty",
                modules=["catalog", "booking", "payments"],
                integrations=["yookassa"],
            ),
        ),
    )
    assert created.status_code == 201, created.text
    project = UUID(created.json()["id"])
    shop = AccountIntegration(
        user_id=owner.id,
        created_by_user_id=owner.id,
        provider="yookassa",
        credentials_enc="private",
        public_config={"shop_id": "123"},
    )
    db_session.add(shop)
    await db_session.flush()
    binding = ProjectIntegrationBinding(
        project_id=project,
        integration_id=shop.id,
        provider="yookassa",
        config={"test_payments_only": True},
    )
    number = str(uuid4())
    op = IntegrationOperation(
        project_id=project,
        integration_id=shop.id,
        provider="yookassa",
        max_user_id="12345678",
        kind="module-payment",
        client_key=str(uuid4()),
        status="succeeded",
        request_digest="test",
        result={"id": number, "confirmation_url": "private", "status": "pending"},
    )
    db_session.add_all([binding, op])
    await db_session.commit()
    payment = dict(
        id=number,
        metadata=dict(
            omnia_project_id=str(project), max_user_id=op.max_user_id, module_intent=op.client_key
        ),
        recipient=dict(account_id="123"),
        amount=money(120000),
        test=True,
        paid=True,
        refundable=True,
        status="succeeded",
    )
    state = dict(payment=payment, history=[], calls=[], writes=[], receipts=[], timeout=False)

    def respond(req):
        state["calls"].append(req.url.path)
        assert req.url.host == "api.yookassa.ru"
        if req.method == "POST":
            assert req.url.path == "/v3/refunds"
            body = json.loads(req.content)
            state["writes"].append((body, req.headers["Idempotence-Key"]))
            item = dict(
                id=str(uuid4()),
                status="pending",
                **{k: body[k] for k in ("description", "amount", "payment_id")},
            )
            state["history"].append(item)
            if state["timeout"]:
                raise httpx.ReadTimeout("unknown")
            return httpx.Response(200, json=item)
        if req.url.path.endswith("/refunds"):
            assert req.url.params["payment_id"] == number
            return httpx.Response(200, json={"items": state["history"]})
        if req.url.path.endswith("/receipts"):
            return httpx.Response(200, json={"items": state["receipts"]})
        assert req.url.path == "/v3/payments/" + number
        return httpx.Response(200, json=payment)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        refunds, "load_credentials", AsyncMock(return_value={"secret_key": "private"})
    )
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kw: original(transport=httpx.MockTransport(respond), **kw)
    )
    root = f"/api/max/module-projects/{project}/refunds"
    try:
        yield root, root + "/" + str(op.id), state, other
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_only_project_owner_can_read_and_dispatch(client, sale):
    root, path, state, other = sale
    listing = await client.get(root)
    assert listing.status_code == 200 and "private" not in listing.text
    assert (await client.get(root + "?number=unknown")).json()["items"] == []
    assert (await client.get(root + "/" + str(uuid4()))).status_code == 404
    app.dependency_overrides[get_current_user] = lambda: other
    for url in (root, path):
        assert (await client.get(url)).status_code == 404
    assert (await client.post(path + "/sync")).status_code == 404
    payload = dict(version="a" * 64, amount=1)
    assert (await client.post(path, json=payload)).status_code == 404
    app.dependency_overrides.pop(get_current_user)
    assert (
        await client.post(path, json=payload, headers={"Authorization": "Bearer fake-max-admin"})
    ).status_code == 401
    assert not state["calls"]


@pytest.mark.parametrize(
    "change",
    [
        {"test": False},
        {"recipient": {"account_id": "999"}},
        {"metadata": {}},
        {"paid": False},
        {"refundable": False},
        {"amount": {"currency": "USD", "value": "1.00"}},
    ],
)
async def test_fresh_shop_and_settlement_check(client, sale, change):
    _, path, state, _ = sale
    version = (await client.get(path)).json()["version"]
    state["payment"].update(change)
    assert (await client.post(path, json=dict(version=version, amount=120000))).status_code == 409
    assert not state["writes"]


async def test_partial_then_remaining_no_duplicate(client, sale):
    _, path, state, _ = sale
    original = (await client.get(path)).json()
    payload = dict(version=original["version"], amount=10000)
    assert (await client.post(path, json={**payload, "amount": 120001})).status_code == 409
    assert (await client.post(path, json={**payload, "role": "admin"})).status_code == 422
    sent = await client.post(path, json=payload)
    assert sent.json()["status"] == "pending"
    assert (await client.post(path, json=payload)).status_code == 409
    state["history"][0]["status"] = "succeeded"
    assert (await client.get(path)).json()["blocked"]
    state["payment"]["refunded_amount"] = money(10000)
    updated = (await client.get(path)).json()
    assert updated["returned"] == 10000 and not updated["blocked"]
    assert (await client.post(path, json=payload)).status_code == 409
    assert (
        await client.post(path, json=dict(version=updated["version"], amount=110000))
    ).status_code == 200
    assert len(state["writes"]) == 2 and state["writes"][0][1] != state["writes"][1][1]


async def test_lost_reply_blocks_until_matched(client, sale):
    _, path, state, _ = sale
    state["timeout"] = True
    payload = dict(version=(await client.get(path)).json()["version"], amount=120000)
    assert (await client.post(path, json=payload)).status_code == 409
    pending = state["history"].pop()
    assert (await client.get(path)).json()["blocked"]
    assert (await client.post(path, json=payload)).status_code == 409
    state["history"].append(pending)
    assert (await client.get(path)).json()["blocked"]
    pending["status"] = "canceled"
    assert not (await client.get(path)).json()["blocked"]
    assert len(state["writes"]) == 1


async def test_fiscal_items_and_email_are_not_persisted(client, sale, db_session):
    _, path, state, _ = sale
    payment = state["payment"]
    payment["receipt_registration"] = "succeeded"
    item = dict(
        description="Услуга",
        quantity="2.000",
        amount=money(60000),
        vat_code=1,
        payment_subject="service",
        payment_mode="full_prepayment",
    )
    state["receipts"] = [
        dict(payment_id=payment["id"], type="payment", status="succeeded", items=[item])
    ]
    current = (await client.get(path)).json()
    assert current["lines"][0]["count"] == 2
    payload = dict(version=current["version"], amount=60000)
    assert (await client.post(path, json={**payload, "automatic_receipt": True})).status_code == 409
    email = "buyer@example.org"
    payload.update(email=email, quantities=[2])
    assert (await client.post(path, json=payload)).status_code == 409
    payload.update(quantities=[1])
    response = await client.post(path, json=payload)
    assert response.status_code == 200 and email not in response.text
    assert state["writes"][0][0]["receipt"] == dict(
        customer=dict(email=email), items=[dict(item, quantity="1")]
    )
    audit = await db_session.scalar(
        select(IntegrationOperation).where(
            IntegrationOperation.kind == "module-refund",
            IntegrationOperation.result["id"].astext == response.json()["id"],
        )
    )
    assert audit and email not in str(audit.result)


async def test_two_confirmations_with_same_observation_only_dispatch_once(
    client, sale, monkeypatch
):
    _, path, state, _ = sale
    current = (await client.get(path)).json()
    # Both tabs finished reading provider history before either insert committed.
    monkeypatch.setattr(refunds, "inspect_payment", AsyncMock(return_value=current))
    payload = dict(version=current["version"], amount=10000)
    assert (await client.post(path, json=payload)).status_code == 200
    assert (await client.post(path, json={**payload, "amount": 20000})).status_code == 409
    await client.post(path, json=payload)
    assert len(state["writes"]) == 1


async def test_full_automatic_receipt_only_when_explicit_and_unadjusted(client, sale):
    _, path, state, _ = sale
    state["payment"]["receipt_registration"] = "succeeded"
    current = (await client.get(path)).json()
    payload = dict(version=current["version"], amount=120000)
    assert (await client.post(path, json=payload)).status_code == 409
    assert (await client.post(path, json=dict(payload, automatic_receipt=True))).status_code == 200
    assert "receipt" not in state["writes"][0][0]


async def test_purchase_lookup_never_leaks_redirect(client, sale, db_session):
    root, path, state, _ = sale
    payment = state["payment"]
    op = await db_session.get(IntegrationOperation, UUID(path.split("/")[-1]))
    subject = str(uuid4())
    op.result = {
        **op.result,
        "purchase": dict(kind="booking", subject=subject, amount=120000, fiscal=True),
    }
    await db_session.commit()
    listing = await client.get(root + "?number=" + subject)
    assert (
        listing.json()["items"][0]["purchase"]["subject"] == subject
        and "private" not in listing.text
    )
    short = await client.get(root + "?number=" + subject[:8].upper())
    assert short.json()["items"] == listing.json()["items"]
    assert (await client.get(path)).json()["blocked"]
    payment["amount"] = money(1)
    assert (await client.get(path)).status_code == 409


async def test_disconnected_shop_offers_setup_but_preserves_history(client, sale, db_session):
    root, path, state, _ = sale
    assert (await client.get(root)).json()["connected"] is True
    op = await db_session.get(IntegrationOperation, UUID(path.split("/")[-1]))
    shop = await db_session.get(AccountIntegration, op.integration_id)
    shop.status = "error"
    await db_session.commit()
    data = (await client.get(root)).json()
    assert data["connected"] is False and len(data["items"]) == 1
    assert (await client.get(path)).status_code == 409
    assert not state["calls"]


async def test_sync_confirmed_returns_without_new_provider_writes(client, sale, monkeypatch):
    _, path, state, _ = sale
    prepare = AsyncMock(return_value=object())
    rpc = AsyncMock(return_value={"count": 1})
    monkeypatch.setattr(refunds.max_management, "_prepare", prepare)
    monkeypatch.setattr(refunds.max_management, "_rpc", rpc)
    initial = (await client.get(path)).json()
    response = await client.post(path, json={"version": initial["version"], "amount": 10000})
    assert response.status_code == 200
    assert (await client.post(path + "/sync")).status_code >= 400
    rpc.assert_not_called()
    state["history"][0].update(status="succeeded", created_at="2026-12-01T04:05:06Z")
    state["payment"]["refunded_amount"] = money(10000)
    for _ in range(2):
        result = await client.post(path + "/sync")
        assert result.status_code == 200, result.text
        assert result.json()["count"] == 1
    assert len(state["writes"]) == 1
    assert rpc.await_count == 2
    payload = rpc.await_args.args[-1]
    assert payload["op"] == "module-refund-sync"
    assert payload["intent"] == state["payment"]["metadata"]["module_intent"]
    assert payload["refunds"] == [
        {
            "id": state["history"][0]["id"],
            "amount": 10000,
            "created": "2026-12-01T04:05:06+00:00",
        }
    ]


@pytest.mark.parametrize(
    ("status", "paid", "allowed"),
    [
        ("pending", False, False),
        ("waiting_for_capture", True, False),
        ("succeeded", False, False),
        ("canceled", True, False),
        ("canceled", False, True),
        ("succeeded", True, True),
    ],
)
async def test_sync_original_payment_requires_final_shop_state(
    client, sale, monkeypatch, status, paid, allowed
):
    root, path, state, _ = sale
    payment = state["payment"]
    payment.update(status=status, paid=paid)
    intent = payment["metadata"]["module_intent"]
    assert (await client.get(root + "?number=" + intent)).json()["items"][0]["number"] == payment[
        "id"
    ]
    rpc = AsyncMock(return_value={"count": 0})
    monkeypatch.setattr(refunds.max_management, "_prepare", AsyncMock(return_value=object()))
    monkeypatch.setattr(refunds.max_management, "_rpc", rpc)
    assert (await client.get(path)).json()["can_sync"] is allowed
    result = await client.post(path + "/sync")
    assert result.status_code == (200 if allowed else 409), result.text
    if allowed:
        payload = rpc.await_args.args[-1]
        assert payload["intent"] == intent
        assert payload["settlement"] == {"state": status, "captured": None, "purchase": None}
        assert payload["refunds"] == []
    else:
        rpc.assert_not_called()
    assert not state["writes"]


async def test_legacy_publication_refuses_unsupported_sync_without_payment_retry(
    client, sale, monkeypatch
):
    _, path, state, _ = sale
    rpc = AsyncMock(side_effect=refunds.invalid())
    monkeypatch.setattr(refunds.max_management, "_prepare", AsyncMock(return_value=object()))
    monkeypatch.setattr(refunds.max_management, "_rpc", rpc)
    result = await client.post(path + "/sync")
    assert result.status_code == 409
    rpc.assert_awaited_once()
    assert not state["writes"]


@pytest.mark.parametrize("paid", [True, None])
def test_unconfirmed_cancellation_cannot_release_an_online_payment(paid):
    from yleum_api.core.errors import ApiError
    from yleum_api.routers import integration_runtime as runtime

    context = runtime.RuntimeContext(uuid4(), 301, same_origin=True)
    claim = runtime.ModulePaymentClaim(id=uuid4(), amount="500", state="pending")
    payment = dict(
        id=str(uuid4()),
        status="canceled",
        paid=paid,
        amount=money(500),
        metadata=dict(
            omnia_project_id=str(context.project_id), max_user_id="301", module_intent=str(claim.id)
        ),
    )
    with pytest.raises(ApiError):
        runtime._validate_module_payment(payment, context, claim)


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy", [True, False])
async def test_reserve_keeps_legacy_shape_and_rejects_changed_quote_before_charge(
    monkeypatch, legacy
):
    from types import SimpleNamespace

    from yleum_api.core.errors import ApiError
    from yleum_api.routers import integration_runtime as runtime

    context = runtime.RuntimeContext(uuid4(), 301, same_origin=True)
    subject = uuid4()
    quote = {} if legacy else {"expected_amount": "12000", "pending_intent": None}
    payload = runtime.ModuleTransactionRequest(
        action="payment-start", kind="order", subject=subject, **quote
    )
    owner = uuid4()
    target = object()
    monkeypatch.setattr(runtime, "_runtime_context", AsyncMock(return_value=context))
    monkeypatch.setattr(
        runtime, "_module_target", AsyncMock(return_value=(SimpleNamespace(owner_id=owner), target))
    )
    monkeypatch.setattr(
        runtime,
        "_connections",
        AsyncMock(return_value={"yookassa": SimpleNamespace(id=uuid4(), public_config={})}),
    )
    rpc = AsyncMock(return_value={"id": str(uuid4()), "state": "succeeded", "amount": "13000"})
    dispatch = AsyncMock()
    monkeypatch.setattr(runtime.max_management, "_rpc", rpc)
    monkeypatch.setattr(runtime.integration_operations, "execute_once", dispatch)
    session = SimpleNamespace(scalar=AsyncMock(return_value={}))
    call = runtime.module_transaction(context.project_id, payload, session, None)
    if legacy:
        assert await call == {"status": "succeeded"}
    else:
        with pytest.raises(ApiError) as error:
            await call
        assert error.value.code == "conflict"
    assert rpc.await_args.args[-1] == {
        "op": "module-payment-reserve",
        "actor": "301",
        "kind": "order",
        "subject": str(subject),
        **quote,
    }
    dispatch.assert_not_awaited()
