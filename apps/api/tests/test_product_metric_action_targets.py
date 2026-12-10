from uuid import uuid4

import pytest
from pydantic import ValidationError

from yleum_api.schemas.product_metrics import Event


@pytest.mark.parametrize("route", ["landing", "pricing", "billing"])
def test_plan_events_are_closed_and_older_aggregate_is_accepted(route):
    for name in ("plan_free", "plan_pro", "plan_business", "choose_plan"):
        assert Event(id=uuid4(), action="click", route=route, target=name).target == name
    with pytest.raises(ValidationError):
        Event(id=uuid4(), action="click", route=route, target="plan_private_code")


def test_only_authored_landing_faq_topics_are_allowed():
    for topic in ("free", "max", "team", "payments", "change", "custom"):
        for state in ("open", "close"):
            target = f"faq_{state}_{topic}"
            assert (
                Event(id=uuid4(), action="click", route="landing", target=target).target == target
            )
            with pytest.raises(ValidationError):
                Event(id=uuid4(), action="click", route="pricing", target=target)
    with pytest.raises(ValidationError):
        Event(id=uuid4(), action="click", route="landing", target="faq_open_unknown")
