from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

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
        is_booking=False,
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
            is_booking=False,
        )


def test_booking_receipt_and_email_contract():
    receipt = prepayment_receipt(
        email="receipt@example.com",
        lines=[ModuleReceiptLine(name="Бронь", quantity=1, unit_minor="29900")],
        amount_minor="29900", vat_code=1, is_booking=True,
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
        amount_minor=claim.amount, vat_code=1, is_booking=False,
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
