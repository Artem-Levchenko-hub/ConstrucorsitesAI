"""Check the real billing journal and transaction locks without calling an AI provider."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.account_fixture import register_verified_account
from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.models.billing import (
    BUSINESS_PLAN_V3_ID,
    FREE_PLAN_ID,
    PRO_PLAN_V1_ID,
    BillingPlan,
    Subscription,
)
from yleum_api.models.module_design_edit import ModuleDesignEdit as Edit
from yleum_api.models.module_design_edit import ModuleDesignResult
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.services import module_design_allowance as quota

pytestmark = pytest.mark.asyncio
_FP = "a" * 64


async def seed(client: httpx.AsyncClient, session: AsyncSession) -> tuple[UUID, UUID]:
    email = "design-owner@example.com"
    await register_verified_account(client, email)
    owner = await session.scalar(select(User.id).where(User.email == email))
    assert owner
    project = Project(owner_id=owner, name="Cafe", slug="design-test", template="max_miniapp")
    session.add(project)
    await session.commit()
    return owner, project.id


async def test_design_progress_is_scoped_to_the_owner_request(client, db_session, monkeypatch):
    owner, project = await seed(client, db_session)
    request_id = uuid4()
    url = f"/api/max/module-projects/{project}/design-progress/{request_id}"
    gateway = AsyncMock()
    gateway.get.return_value = "retrying"
    monkeypatch.setattr(quota, "get_redis", lambda: gateway)

    assert (await client.get(url)).json() == {"stage": None}
    token = await quota.reserve(db_session, owner, project, request_id, _FP)
    assert isinstance(token, UUID)
    await db_session.commit()
    await quota.record_progress(token, "retrying")
    assert (await client.get(url)).json() == {"stage": "retrying"}
    assert (await quota.progress_view(db_session, uuid4(), project, request_id)).stage is None
    assert (await quota.progress_view(db_session, owner, uuid4(), request_id)).stage is None
    assert gateway.get.await_count == 1

    await quota.finish(db_session, token, "{}")
    await db_session.commit()
    for _ in range(2):
        response = await client.get(url)
        assert response.headers["cache-control"] == "no-store"
        assert response.json() == {"stage": "ready", "result_json": "{}"}
    assert (await quota.progress_view(db_session, uuid4(), project, request_id)).result_json is None
    assert (await quota.allowance_view(db_session, owner)).used == 1


async def test_free_spends_once_across_projects_even_after_delete(client, db_session):
    owner, project = await seed(client, db_session)
    key = uuid4()
    token = await quota.reserve(db_session, owner, project, key, _FP)
    assert isinstance(token, UUID)
    view = await quota.allowance_view(db_session, owner)
    assert (view.limit, view.used, view.reserved, view.remaining) == (1, 0, 1, 0)
    with pytest.raises(ApiError, match="уже готовится"):
        await quota.reserve(db_session, owner, project, key, _FP)
    await quota.finish(db_session, token, '{"proposal":1}')
    await db_session.commit()
    assert await quota.reserve(db_session, owner, project, key, _FP) == '{"proposal":1}'
    with pytest.raises(ApiError) as changed:
        await quota.reserve(db_session, owner, project, key, "b" * 64)
    assert changed.value.code == "idempotency_conflict"
    project_b = Project(owner_id=owner, name="Other", slug="design-other", template="max_miniapp")
    db_session.add(project_b)
    await db_session.execute(delete(Project).where(Project.id == project))
    await db_session.commit()
    assert await db_session.scalar(select(ModuleDesignResult.edit_id)) is None
    with pytest.raises(ApiError) as empty:
        await quota.reserve(db_session, owner, project_b.id, uuid4(), _FP)
    assert empty.value.code == "design_allowance_exhausted"
    response = await client.get("/api/billing/design-allowance")
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert response.json() == {
        "plan_code": "free",
        "limit": 1,
        "period": "lifetime",
        "used": 1,
        "reserved": 0,
        "remaining": 0,
        "unlimited": False,
        "resets_at": None,
    }


async def test_failure_expiry_and_stale_token_are_free(client, db_session):
    owner, project = await seed(client, db_session)
    key = uuid4()
    first = await quota.reserve(db_session, owner, project, key, _FP)
    assert isinstance(first, UUID)
    await quota.release(db_session, first)
    again = await quota.reserve(db_session, owner, project, key, _FP)
    assert isinstance(again, UUID) and again != first
    await db_session.execute(
        update(Edit)
        .where(Edit.token == again)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 1
    third = await quota.reserve(db_session, owner, project, key, _FP)
    assert isinstance(third, UUID) and third != again
    await quota.release(db_session, again)
    with pytest.raises(ApiError):
        await quota.finish(db_session, again, "{}")
    await quota.finish(db_session, third, '{"ok":true}')
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).used == 1


async def test_concurrent_new_requests_cannot_overbook_last_edit(client, db_session, test_engine):
    owner, project = await seed(client, db_session)
    factory = async_sessionmaker(test_engine, expire_on_commit=False)

    async def attempt():
        async with factory() as conn:
            try:
                token = await quota.reserve(conn, owner, project, uuid4(), _FP)
                await conn.commit()
                return token
            except ApiError as exc:
                return exc.code

    results = await asyncio.gather(attempt(), attempt(), attempt())
    assert sum(isinstance(item, UUID) for item in results) == 1
    assert results.count("design_allowance_exhausted") == 2


async def test_historical_paid_contract_and_renewal_use_own_paid_period(client, db_session):
    owner, project = await seed(client, db_session)
    sub = (
        await db_session.execute(select(Subscription).where(Subscription.user_id == owner))
    ).scalar_one()
    now = datetime.now(UTC)
    sub.plan_id = PRO_PLAN_V1_ID
    sub.current_period_start, sub.current_period_end = (
        now - timedelta(days=4),
        now + timedelta(days=26),
    )
    await db_session.commit()
    response = await client.get("/api/billing/design-allowance")
    assert response.status_code == 200
    assert response.json()["limit"] == 10 and response.json()["period"] == "subscription"
    token = await quota.reserve(db_session, owner, project, uuid4(), _FP)
    assert isinstance(token, UUID)
    await quota.finish(db_session, token, "{}")
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 9
    sub.current_period_start, sub.current_period_end = now, now + timedelta(days=30)
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 10
    sub.plan_id = BUSINESS_PLAN_V3_ID
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 50
    sub.status = "paused"
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 0
    sub.status = "active"
    sub.current_period_start, sub.current_period_end = (
        now - timedelta(days=31),
        now - timedelta(days=1),
    )
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 0
    sub.plan_id = FREE_PLAN_ID
    sub.current_period_start = sub.current_period_end = None
    await db_session.commit()
    assert (await quota.allowance_view(db_session, owner)).remaining == 1


async def test_unverified_free_cannot_reserve_and_plans_match_public_api(client, db_session):
    owner, project = await seed(client, db_session)
    user = await db_session.get(User, owner)
    user.email_verified_at = None
    await db_session.commit()
    with pytest.raises(ApiError) as missing:
        await quota.reserve(db_session, owner, project, uuid4(), _FP)
    assert missing.value.code in {"email_verification_required", "phone_verification_required"}
    assert (await quota.allowance_view(db_session, owner)).remaining == 1
    plans = (await client.get("/api/billing/plans")).json()
    assert [
        (p["code"], p["design_edits"]["limit"], p["design_edits"]["period"]) for p in plans
    ] == [
        ("free", 1, "lifetime"),
        ("pro", 10, "subscription"),
        ("business", 50, "subscription"),
    ]


async def test_internal_qa_design_edit_requires_configured_account(client, db_session, monkeypatch):
    owner, project = await seed(client, db_session)
    user = await db_session.get(User, owner)
    user.role = "admin"
    sub = await db_session.scalar(select(Subscription).where(Subscription.user_id == owner))
    qa = BillingPlan(
        id=uuid4(), code="qa_internal", version=1, name="Internal QA", price_rub=0,
        billing_interval="month", included_credit_rub=0,
        entitlements={"qa_unlimited_generations": True}, sort_order=999, is_active=False,
    )
    db_session.add(qa)
    await db_session.flush()
    sub.plan_id = qa.id
    sub.current_period_start = sub.current_period_end = None
    await db_session.commit()

    get_settings.cache_clear()
    with monkeypatch.context() as config:
        try:
            other = uuid4()
            account = sub.billing_account_id
            for scope, allowed in (
                ("", False),
                (f"{other},{account}0", False),
                (str(account), True),
                (f"{account},{other}", True),
                (f"{other}, {account}", True),
            ):
                config.setenv("MODULE_DESIGN_QA_ACCOUNT_ID", scope)
                get_settings.cache_clear()
                assert (await quota.allowance_view(db_session, owner)).unlimited is allowed

            response = await client.get("/api/billing/design-allowance")
            assert response.status_code == 200
            assert response.json()["unlimited"] is True

            sub.status = "paused"
            await db_session.commit()
            assert not (await quota.allowance_view(db_session, owner)).unlimited
            sub.status = "active"
            await db_session.commit()

            key = uuid4()
            token = await quota.reserve(db_session, owner, project, key, _FP)
            assert isinstance(token, UUID)
            await quota.release(db_session, token)
            assert (await quota.allowance_view(db_session, owner)).reserved == 0
            token = await quota.reserve(db_session, owner, project, key, _FP)
            assert isinstance(token, UUID)
            await quota.finish(db_session, token, '{"qa":true}')
            await db_session.commit()

            assert await quota.reserve(db_session, owner, project, key, _FP) == '{"qa":true}'
            next_token = await quota.reserve(db_session, owner, project, uuid4(), _FP)
            assert isinstance(next_token, UUID)
            during = await quota.allowance_view(db_session, owner)
            assert during.unlimited and (during.used, during.reserved) == (1, 1)
            await quota.finish(db_session, next_token, '{"qa":true,"next":true}')
            await db_session.commit()
            after = await quota.allowance_view(db_session, owner)
            assert after.unlimited and (after.used, after.reserved) == (2, 0)
        finally:
            get_settings.cache_clear()
