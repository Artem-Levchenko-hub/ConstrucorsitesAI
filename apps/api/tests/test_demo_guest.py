"""A real guest cookie reaches MAX authoring without a provider or an owner login."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from tests.test_free_chat_allowance import no_providers
from tests.test_max_account import _stub_project_creation
from yleum_api.core.config import get_settings
from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.account import LegalAcceptance
from yleum_api.models.billing import FREE_PLAN_ID, BillingPlan
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.services import project_cell_control
from yleum_api.services.entitlements import has_private_unlimited_generations, load_plan_context

GUEST = "/api/auth/demo-guest"


@pytest.fixture
async def demo(db_session, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "max_demo_opencode", True)
    monkeypatch.setattr(settings, "project_cell_general_availability_enabled", True)
    monkeypatch.setattr(settings, "phone_verification_enabled", True)
    monkeypatch.setattr(settings, "jwt_cookie_secure", False)
    free = await db_session.get(BillingPlan, FREE_PLAN_ID)
    plan = BillingPlan(
        id=uuid4(), code="free", version=9001, name="Demo", price_rub=0,
        included_credit_rub=0, is_active=False,
        entitlements={**free.entitlements, "demo_unlimited_generations": True},
    )
    db_session.add(plan)
    await db_session.commit()
    _stub_project_creation(monkeypatch)
    return plan


async def test_guest_disabled_outside_demo_and_requires_first_party_origin(
    client, db_session, monkeypatch,
):
    monkeypatch.setattr(get_settings(), "max_demo_opencode", False)
    assert (await client.post(GUEST)).status_code == 404
    monkeypatch.setattr(get_settings(), "max_demo_opencode", True)
    assert (await client.post(GUEST, headers={"Origin": "https://invalid.test"})).status_code == 403
    assert (await client.post(GUEST)).status_code == 503
    from tests.test_max_account import MAX_REGISTRATION

    assert (await client.post("/api/auth/register", json=MAX_REGISTRATION)).status_code == 404
    assert not await db_session.scalar(select(func.count()).select_from(User))


async def test_existing_session_never_switched_to_guest(client, demo, monkeypatch):
    from tests.test_max_account import MAX_REGISTRATION

    monkeypatch.setattr(get_settings(), "max_demo_opencode", False)
    account = await client.post("/api/auth/register", json={
        key: MAX_REGISTRATION[key] for key in ("email", "password")
    })
    assert account.status_code == 201
    monkeypatch.setattr(get_settings(), "max_demo_opencode", True)
    response = await client.post(GUEST)
    assert response.json()["id"] == account.json()["id"]
    assert "set-cookie" not in response.headers
    assert (await client.get("/api/auth/me")).json()["is_anon"] is False
    assert (await client.post("/api/projects", json={"name": "Locked"})).status_code == 403


async def test_guest_can_create_edit_and_reopen_only_own_projects(
    client, db_session, monkeypatch, demo,
):
    started = await client.post(GUEST)
    assert started.status_code == 200, started.text
    assert "httponly" in started.headers["set-cookie"].lower()
    guest_id = started.json()["id"]
    assert (await client.post(GUEST)).json()["id"] == guest_id
    user = await db_session.get(User, UUID(guest_id))
    assert user.is_anon and user.role == "user" and user.email is user.password_hash is None
    assert user.phone_e164 is user.phone_verified_at is user.email_verified_at is None
    assert user.wallet.balance_rub == 0
    assert not await db_session.scalar(select(func.count()).select_from(LegalAcceptance))
    assert has_private_unlimited_generations(user, await load_plan_context(db_session, user.id))
    profile = (await client.get("/api/auth/me")).json()
    assert profile["user_chat_messages_limit"] is None
    assert not profile["can_choose_generation_engine"]
    assert (await client.get("/api/max/account/access")).json()["can_create_project"]
    jobs = no_providers(
        monkeypatch, user, max_demo_opencode=True, use_progressive_discovery=True,
        use_clarify_interview=True, use_async_onboarding=True, use_batch_discovery=True,
    )
    del app.dependency_overrides[get_current_user]  # every request must use the actual session

    async def capability(project_id):
        return {"provider": "docker_owner_canary", "project_id": str(project_id),
                "enabled": True, "ready": True, "state": "ready", "detail": ""}

    monkeypatch.setattr(project_cell_control, "get_project_cell_capabilities", capability)
    for index in range(2):
        created = await client.post("/api/projects", json={"name": f"Дневник {index}"})
        assert created.status_code == 201, created.text
        project_id = created.json()["id"]
        project = await db_session.get(Project, UUID(project_id))
        assert project.owner_id == user.id and project.project_cell_enabled
        base = f"/api/projects/{project_id}"
        assert (await client.get(base)).status_code == 200
        kit = await client.post(base + "/max/sync-kit")
        assert kit.status_code == 200, kit.text
        analysis = {"prompt": "Как работает каталог?", "idempotency_key": f"check-{project_id}"}
        question = await client.post(base + "/chat/question", json=analysis)
        assert question.status_code == 200 and question.json()["answered"] is False
        denied = await client.post(base + "/prompt", json={**analysis, "skip_clarify": True})
        assert denied.status_code == 422 and len(jobs) == index
        payload = {"prompt": "Сделай дневник бега", "generation_engine": "sol",
                   "skip_clarify": bool(index), "idempotency_key": f"max-starter-{project_id}"}
        accepted = await client.post(base + "/prompt", json=payload)
        assert accepted.status_code == 202, accepted.text
        replay = await client.post(base + "/prompt", json=payload)
        assert replay.json()["run_id"] == accepted.json()["run_id"]
        assert len(jobs) == index + 1 and jobs[-1]["is_free"]
    assert (await client.post(base + "/deploy", json={})).status_code == 403
    assert (await client.post("/api/auth/phone/request", json={})).status_code == 403
    assert len((await client.get("/api/projects")).json()) == 2
    client.cookies.clear()
    other = await client.post(GUEST)
    assert other.json()["id"] != guest_id
    assert (await client.get("/api/projects")).json() == []
    assert (await client.get(base)).status_code in {403, 404}
    assert (await client.post(base + "/prompt", json=payload)).status_code in {403, 404}
    assert (await client.post(base + "/max/preview-session")).status_code in {403, 404}
    assert (await client.post(base + "/max/sync-kit")).status_code in {403, 404}
    assert len(jobs) == 2
    monkeypatch.setattr(get_settings(), "max_demo_opencode", False)
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_existing_anonymous_users_are_not_demo_guests(client, db_session, demo, monkeypatch):
    guest_id = (await client.post(GUEST)).json()["id"]
    user = await db_session.get(User, UUID(guest_id))
    user.signup_source = None
    await db_session.commit()
    monkeypatch.setattr(get_settings(), "max_demo_opencode", False)
    assert (await client.get("/api/auth/me")).status_code == 200
    assert (await client.post("/api/projects", json={"name": "Legacy"})).status_code == 403
