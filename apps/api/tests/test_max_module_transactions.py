from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from yleum_api.core.errors import ApiError
from yleum_api.routers import integration_runtime
from yleum_api.routers.integration_runtime import (
    ModulePaymentClaim,
    ModuleTransactionRequest,
    RuntimeContext,
    _validate_module_payment,
)
from yleum_api.schemas.integration_runtime import RuntimePaymentRequest
from yleum_api.services.integration_operations import SafePreDispatchError
from yleum_api.services.max_module_payment_receipts import ModuleReceiptLine, prepayment_receipt


@pytest.mark.asyncio
async def test_estimate_checkout_uses_full_approved_amount_and_service_receipt(monkeypatch):
    context = RuntimeContext(uuid4(), 301, same_origin=True)
    project = SimpleNamespace(owner_id=uuid4())
    target = SimpleNamespace(target=SimpleNamespace(url="https://app.example.com/"))
    connection = SimpleNamespace(id=uuid4(), public_config={"shop_mode": "live"})
    intent, subject = uuid4(), uuid4()
    claim = ModulePaymentClaim(
        id=intent, amount="264050", state="pending", customer_id="301",
        lines=[ModuleReceiptLine(name="Выездная съёмка", quantity=1, unit_minor="264050")],
    )
    session = SimpleNamespace(scalar=AsyncMock(return_value={"receipt_vat_code": 1}))
    monkeypatch.setattr(
        integration_runtime, "get_settings",
        lambda: SimpleNamespace(jwt_secret=SecretStr("test-fiscal-details-key")),
    )
    for name, result in [
        ("_runtime_context", context),
        ("_module_target", (project, target)),
        ("_connections", {"yookassa": connection}),
    ]:
        monkeypatch.setattr(integration_runtime, name, AsyncMock(return_value=result))
    rpc = AsyncMock(return_value=claim.model_dump())
    monkeypatch.setattr(integration_runtime.max_management, "_rpc", rpc)

    async def execute_once(_session, *, send, client_key, **_kwargs):
        assert client_key == str(intent)
        return await send()

    monkeypatch.setattr(integration_runtime.integration_operations, "execute_once", execute_once)
    provider = AsyncMock(return_value={
        "id": str(uuid4()), "status": "pending", "paid": False, "test": False,
        "amount": {"currency": "RUB", "value": "2640.50"},
        "confirmation": {"confirmation_url": "https://yoomoney.ru/checkout/example"},
        "metadata": {
            "omnia_project_id": str(context.project_id), "max_user_id": "301",
            "module_intent": str(intent),
        },
    })
    monkeypatch.setattr(integration_runtime, "_create_yookassa_payment", provider)
    payment = await integration_runtime.module_transaction(
        context.project_id, ModuleTransactionRequest(
            kind="estimate", subject=subject, action="payment-start",
            receipt_email="receipt@example.com",
        ), session, object(),
    )
    assert payment["confirmation_url"] == "https://yoomoney.ru/checkout/example"
    assert provider.await_args.kwargs == {"test_only": False}
    request = provider.await_args.args[3]
    assert str(request.amount) == "2640.5"
    assert request.description == "Оплата сметы в MAX"
    assert str(request.return_url) == (
        f"https://app.example.com/?section=payments&kind=estimate&subject={subject}#payments-title"
    )
    assert request.receipt["items"] == [{
        "description": "Выездная съёмка", "quantity": "1",
        "amount": {"value": "2640.50", "currency": "RUB"}, "vat_code": 1,
        "payment_mode": "full_prepayment", "payment_subject": "service",
    }]
    assert rpc.await_args.args[3] == {
        "op": "module-payment-reserve", "actor": "301", "kind": "estimate", "subject": str(subject),
    }


@pytest.mark.parametrize(
    "change",
    [None, "project", "user", "intent", "amount", "currency", "paid"],
)
def test_module_payment_must_match_the_owned_project_quote(change):
    context = RuntimeContext(uuid4(), 301, same_origin=True)
    claim = ModulePaymentClaim(id=uuid4(), amount="129025", state="pending")
    identifiers = {
        "omnia_project_id": str(context.project_id),
        "max_user_id": str(context.max_user_id),
        "module_intent": str(claim.id),
    }
    payment = {
        "id": str(uuid4()),
        "status": "succeeded",
        "paid": True,
        "amount": {"currency": "RUB", "value": "1290.25"},
        "metadata": identifiers,
    }
    if change is None:
        assert _validate_module_payment(payment, context, claim).status == "succeeded"
        return
    if change in {"project", "user", "intent"}:
        name = {"project": "omnia_project_id", "user": "max_user_id", "intent": "module_intent"}
        identifiers[name[change]] = str(uuid4())
    elif change == "paid":
        payment["paid"] = False
    else:
        payment["amount"]["value" if change == "amount" else "currency"] = "0.01"
    with pytest.raises(ApiError) as error:
        _validate_module_payment(payment, context, claim)
    assert error.value.code == "integration_response_invalid"


def test_module_receipt_uses_saved_items_and_merchant_vat():
    lines = [
        ModuleReceiptLine(name="Кофе", quantity=2, unit_minor="18990"),
        ModuleReceiptLine(name="Круассан", quantity=1, unit_minor="12970"),
        ModuleReceiptLine(name="Подарок", quantity=1, unit_minor="0"),
    ]
    receipt = prepayment_receipt(
        email="receipt@example.com", lines=lines, amount_minor="50950", vat_code=11,
        is_service=False,
    )
    assert receipt["customer"] == {"email": "receipt@example.com"}
    rendered = [
        (item["description"], item["quantity"], item["amount"]) for item in receipt["items"]
    ]
    assert rendered == [
        ("Кофе", "2", {"value": "189.90", "currency": "RUB"}),
        ("Круассан", "1", {"value": "129.70", "currency": "RUB"}),
    ]
    assert {item["payment_mode"] for item in receipt["items"]} == {"full_prepayment"}
    assert {item["vat_code"] for item in receipt["items"]} == {11}
    with pytest.raises(ApiError, match="сверить позиции"):
        prepayment_receipt(
            email="receipt@example.com", lines=lines, amount_minor="50951", vat_code=11,
            is_service=False,
        )


def test_booking_receipt_and_email_contract():
    receipt = prepayment_receipt(
        email="receipt@example.com",
        lines=[ModuleReceiptLine(name="Бронь", quantity=1, unit_minor="29900")],
        amount_minor="29900", vat_code=1, is_service=True,
    )
    assert receipt["items"][0]["payment_subject"] == "service"
    fields = {"kind": "booking", "subject": uuid4(), "receipt_email": "receipt@example.com"}
    assert ModuleTransactionRequest(action="payment-start", **fields).receipt_email
    with pytest.raises(ValueError, match="only accepted"):
        ModuleTransactionRequest(action="payment-status", **fields)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", [None, "live"])
async def test_module_sandbox_guard_refuses_before_creating_a_payment(monkeypatch, mode):
    async def secrets(*_args):
        return {"access_token": "fixture-oauth"}

    probes = []

    async def verify(shop_id, access_token):
        probes.append((shop_id, access_token))
        return {"shop_mode": mode}

    def forbid_post(*_args, **_kwargs):
        pytest.fail("the sandbox guard must run before the payment HTTP client")

    monkeypatch.setattr(integration_runtime, "_secrets", secrets)
    monkeypatch.setattr(
        integration_runtime.integration_providers, "verify_yookassa_oauth_shop", verify,
    )
    monkeypatch.setattr(integration_runtime.httpx, "AsyncClient", forbid_post)
    payload = RuntimePaymentRequest(
        amount=1, description="Тест", return_url="https://cafe.example.com/",
        idempotency_key=str(uuid4()),
    )
    with pytest.raises(SafePreDispatchError) as error:
        await integration_runtime._create_yookassa_payment(
            None, SimpleNamespace(public_config={"shop_id": "test-shop"}),
            RuntimeContext(uuid4(), 301, same_origin=True), payload, test_only=True,
        )
    assert error.value.code == "integration_configuration_required"
    assert probes == [("test-shop", "fixture-oauth")]


@pytest.mark.asyncio
async def test_module_sandbox_payment_includes_receipt_and_reports_registration(monkeypatch):
    async def secrets(*_args):
        return {"access_token": "fixture-oauth"}

    async def verify(*_args):
        return {"shop_mode": "test"}

    context = RuntimeContext(uuid4(), 301, same_origin=True)
    claim = ModulePaymentClaim(id=uuid4(), amount="40000", state="pending")
    receipt = prepayment_receipt(
        email="receipt@example.com",
        lines=[ModuleReceiptLine(name="Кофе", quantity=2, unit_minor="20000")],
        amount_minor=claim.amount, vat_code=1, is_service=False,
    )
    request = RuntimePaymentRequest(
        amount=400, description="Тест", return_url="https://cafe.example.com/",
        idempotency_key=str(claim.id), metadata={"module_intent": str(claim.id)}, receipt=receipt,
    )

    class Client:
        def __init__(self, *, timeout):
            assert timeout == 15

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            pass

        async def post(self, url, *, json, headers):
            assert url == "https://api.yookassa.ru/v3/payments"
            assert headers["Authorization"] == "Bearer fixture-oauth"
            assert json["receipt"] == receipt
            return httpx.Response(200, json={
                "id": str(uuid4()), "status": "succeeded", "paid": True, "test": True,
                "receipt_registration": "succeeded",
                "amount": json["amount"], "metadata": json["metadata"],
            })

    monkeypatch.setattr(integration_runtime, "_secrets", secrets)
    monkeypatch.setattr(
        integration_runtime.integration_providers, "verify_yookassa_oauth_shop", verify,
    )
    monkeypatch.setattr(integration_runtime.httpx, "AsyncClient", Client)
    result = await integration_runtime._create_yookassa_payment(
        None, SimpleNamespace(public_config={"shop_id": "test-shop"}),
        context, request, test_only=True,
    )
    state = _validate_module_payment(result, context, claim)
    assert state.test is True
    assert state.receipt_registration == "succeeded"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "actor_id"), [("order", 301), ("estimate", 301), ("estimate", 401)],
)
@pytest.mark.parametrize(("status", "confirmation"), [
    ("pending", "fresh"), ("pending", "omitted"), ("pending", "withdrawn"),
    ("waiting_for_capture", "fresh"), ("succeeded", "fresh"), ("canceled", "fresh"),
])
async def test_module_status_reads_existing_payment(
    monkeypatch, status, confirmation, kind, actor_id,
):
    context = RuntimeContext(uuid4(), actor_id, same_origin=True)
    buyer = "301"
    claim = ModulePaymentClaim(
        id=uuid4(), amount="40000", state="pending",
        customer_id=buyer if kind == "estimate" else None,
    )
    provider_id = str(uuid4())
    checkout = "https://yoomoney.ru/checkout/current"
    original = "https://yoomoney.ru/checkout/original"
    connection = SimpleNamespace(id=uuid4(), public_config={"shop_mode": "test"})
    owner = uuid4()
    target = object()
    saved = SimpleNamespace(result={
        "id": provider_id, "status": "pending", "confirmation_url": original,
    })
    session = SimpleNamespace(
        scalar=AsyncMock(return_value={"test_payments_only": False, "receipt_vat_code": 1}),
        scalars=AsyncMock(return_value=SimpleNamespace(one_or_none=Mock(return_value=saved))),
    )
    monkeypatch.setattr(integration_runtime, "_runtime_context", AsyncMock(return_value=context))
    monkeypatch.setattr(integration_runtime, "_module_target", AsyncMock(
        return_value=(SimpleNamespace(owner_id=owner), target),
    ))
    monkeypatch.setattr(integration_runtime, "_connections", AsyncMock(
        return_value={"yookassa": connection},
    ))
    dispatch = AsyncMock()
    monkeypatch.setattr(integration_runtime.integration_operations, "execute_once", dispatch)
    rpc = AsyncMock(return_value=claim.model_dump())
    monkeypatch.setattr(integration_runtime.max_management, "_rpc", rpc)
    provider_result = {
        "id": provider_id, "status": status, "paid": status == "succeeded", "test": True,
        "receipt_registration": "pending",
        "amount": {"currency": "RUB", "value": "400.00"},
        "metadata": {"omnia_project_id": str(context.project_id), "max_user_id": buyer,
                     "module_intent": str(claim.id)},
    }
    if confirmation != "omitted":
        provider_result["confirmation"] = (
            {"confirmation_url": checkout} if confirmation == "fresh" else None
        )
    read_payment = AsyncMock(return_value=provider_result)
    monkeypatch.setattr(integration_runtime, "_read_yookassa_payment", read_payment)
    subject = uuid4()
    result = await integration_runtime.module_transaction(
        context.project_id, ModuleTransactionRequest(
            kind=kind, subject=subject, action="payment-status",
        ), session, object(),
    )
    expected_url = {"fresh": checkout, "omitted": original}.get(confirmation)
    is_buyer = str(actor_id) == buyer
    assert result == {
        "status": status, "receipt_registration": "pending" if is_buyer else None,
        "confirmation_url": expected_url if status == "pending" and is_buyer else None,
    }
    dispatch.assert_not_awaited()
    assert read_payment.await_args.args[3].payment_id == provider_id
    assert str(read_payment.await_args.args[2].max_user_id) == buyer
    payment_lookup = session.scalars.await_args.args[0].compile().params
    assert {context.project_id, connection.id, buyer, str(claim.id)} <= set(payment_lookup.values())
    request = rpc.await_args_list[0].args[3]
    assert request == {"op": "module-payment-current", "actor": str(actor_id), "kind": kind,
                       "subject": str(subject)}
    assert rpc.await_count == (2 if status in {"succeeded", "canceled"} else 1)
