import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from yleum_api.core.errors import ApiError
from yleum_api.models.billing import BUSINESS_PLAN_ID, Subscription
from yleum_api.models.signup_offer import SignupOffer
from yleum_api.services import phone_verification as phone
from yleum_api.services import signup_offers as offers
from yleum_api.services.accounts import create_account


async def signup(db, name):
    return await create_account(
        db, email=f"{name}@example.org", password_hash="x", email_verified_at=None, consent=None
    )


async def test_two_phones_cannot_both_claim_last_use(test_engine, monkeypatch):
    codes = {}

    async def send(number, code):
        codes[number] = code
        return "mock"

    settings = phone.get_settings()
    monkeypatch.setattr(settings, "phone_verification_enabled", True)
    monkeypatch.setattr(phone, "sms_delivery_configured", lambda *args: True)
    monkeypatch.setattr(phone, "send_verification_sms", send)
    sessions = async_sessionmaker(test_engine, expire_on_commit=False)
    async with sessions() as db:
        admin = await signup(db, "admin")
        result = await offers.issue(db, admin.id, offers.OfferRequest())
        users = [await signup(db, f"test{i}") for i in range(2)]
        for user in users:
            await offers.attach(db, user.id, result.code.lower())
        await db.commit()
        assert (await db.get(SignupOffer, result.offer.id)).uses == 0

    async def prove(i, user):
        number = f"+7999222333{i}"
        async with sessions() as db:
            await phone.request_phone_code(db, user, number, ip_address=f"client{i}")
            return await phone.verify_phone_code(db, user, codes[number])

    outcomes = await asyncio.gather(*(prove(i, user) for i, user in enumerate(users)))
    assert sorted(outcomes) == [False, True]
    async with sessions() as db:
        sub = (
            await db.scalars(select(Subscription).where(Subscription.plan_id == BUSINESS_PLAN_ID))
        ).one()
        assert sub.current_period_end - sub.current_period_start == timedelta(days=30)
        assert not (sub.next_charge_at or sub.auto_renew or sub.payment_method_id)
        assert await offers.activate(db, sub.user_id) is None
        with pytest.raises(ApiError):
            await offers.attach(db, admin.id, result.code)
        assert (await db.get(SignupOffer, result.offer.id)).uses == 1


async def test_revocation_before_proof(db_session):
    user = await signup(db_session, "user")
    result = await offers.issue(db_session, user.id, offers.OfferRequest(plan="pro"))
    with pytest.raises(ApiError):
        await offers.attach(db_session, user.id, "invalid")
    await offers.attach(db_session, user.id, result.code)
    await db_session.flush()
    row = await db_session.get(SignupOffer, result.offer.id)
    row.disabled = True
    await db_session.flush()
    assert await offers.activate(db_session, user.id) is False
    assert row.uses == 0
