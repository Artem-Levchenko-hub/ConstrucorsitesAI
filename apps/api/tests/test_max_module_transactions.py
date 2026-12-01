from uuid import uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.routers.integration_runtime import (
    ModulePaymentClaim,
    RuntimeContext,
    _validate_module_payment,
)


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
