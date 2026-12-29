"""Cross-editor admission using real accounts and the shared billing journal."""

import json
import secrets
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy.ext.asyncio import AsyncSession

from tests.account_fixture import register_verified_account
from yleum_api.core.errors import ApiError
from yleum_api.models.project import Project
from yleum_api.routers import studio
from yleum_api.services import entitlements, module_design_allowance
from yleum_api.services.module_business_trial import used_trial_units

pytestmark = pytest.mark.asyncio
KEY = "abc1234567890123"
APP = {"key": KEY, "name": "Кафе", "archived": False}


Service = Callable[..., Awaitable[httpx.Response]]


class Redis:
    def __init__(self) -> None:
        self.items: dict[str, str] = {}

    async def set(self, key: str, value: str, *, ex: int, nx: bool = False) -> bool:
        assert ex in (45, 130)
        if nx and key in self.items:
            return False
        self.items[key] = value
        return True

    async def getdel(self, key: str) -> str | None:
        return self.items.pop(key, None)


@pytest.fixture
def service(client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> Service:
    store = Redis()
    secret = Ed25519PrivateKey.generate()
    monkeypatch.setattr(studio, "get_redis", lambda: store)
    monkeypatch.setattr(studio, "_VERIFY", secret.public_key())

    async def call(action: str, *, nonce: str | None = None, **data: Any) -> httpx.Response:
        body = json.dumps({"action": action, **data}).encode()
        stamp = str(int(time.time()))
        nonce = nonce or secrets.token_hex(16)
        signature = secret.sign(f"studio-v1:{stamp}:{nonce}:".encode() + body)
        return await client.post(
            "/api/studio/service",
            content=body,
            headers={
                "X-Studio-Signature": signature.hex(),
                "X-Studio-Time": stamp,
                "X-Studio-Nonce": nonce,
                "Content-Type": "application/json",
            },
        )

    return call


async def login(client: httpx.AsyncClient, service: Service) -> dict[str, Any]:
    await register_verified_account(client, "workspace@example.com", product="max")
    response = await client.post("/api/studio/ticket")
    assert response.status_code == 200, response.text
    ticket = response.json()["ticket"]
    view = await service("exchange", ticket=ticket)
    assert view.status_code == 200, view.text
    assert (await service("exchange", ticket=ticket)).status_code == 401
    assert view.json()["plan"] == "free"
    assert view.json()["manualStudioAccess"] is False
    return dict(view.json()["grant"])


async def test_manual_admission_and_revocation(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    service: Service,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from yleum_api.core.config import get_settings
    from yleum_api.models.admin_audit import AdminAuditEvent
    from yleum_api.models.user import User
    from yleum_api.services.registration_verification import require_registration_verification

    settings = get_settings()
    monkeypatch.setattr(settings, "phone_verification_enabled", False)
    target = await register_verified_account(client, "member@example.com", product="max")
    member_cookie = client.cookies.get(settings.jwt_cookie_name)
    path = f"/api/admin/users/{target.json()['id']}/registration-verification"
    decision = {"approved": True, "note": "Reviewed invitation"}
    assert (await client.post(path, json=decision)).status_code == 403
    reviewer = await register_verified_account(client, "reviewer@example.com")
    admin_cookie = client.cookies.get(settings.jwt_cookie_name)
    actor = await db_session.get(User, reviewer.json()["id"])
    member = await db_session.get(User, target.json()["id"])
    assert actor and member and member_cookie and admin_cookie
    actor.role = "admin"
    await db_session.commit()
    monkeypatch.setattr(settings, "phone_verification_enabled", True)
    assert (await client.post(path, json=decision)).status_code == 403
    actor.phone_e164 = "+79990000001"
    actor.phone_verified_at = datetime.now(UTC)
    await db_session.commit()
    own = f"/api/admin/users/{actor.id}/registration-verification"
    assert (await client.post(own, json=decision)).status_code == 403
    assert (await client.post(path, json={**decision, "note": "    "})).status_code == 422
    assert (await client.post(path, json={**decision, "role": "admin"})).status_code == 422

    proof = member.email_verified_at
    member.email_verified_at = datetime.now(UTC)
    await db_session.commit()
    assert (await client.post(path, json=decision)).status_code == 409
    listing = "/api/admin/users?query=member"
    assert not (await client.get(listing)).json()[0]["manual_review_eligible"]
    member.email_verified_at = proof
    member.status = "suspended"
    await db_session.commit()
    assert (await client.post(path, json=decision)).status_code == 409
    member.status = "active"
    await db_session.commit()
    assert (await client.get(listing)).json()[0]["manual_review_eligible"]
    approved = await client.post(path, json=decision)
    assert approved.status_code == 200, approved.text
    assert approved.json()["manual_verified_at"] and not approved.json()["phone_verified"]
    assert (await client.post(path, json=decision)).status_code == 409
    assert member.role == "user" and member.phone_e164 is None and not member.phone_verified_at
    with pytest.raises(ApiError) as denied:
        await require_registration_verification(db_session, member)
    assert denied.value.code == "phone_verification_required"

    client.cookies.clear()
    client.cookies.set(settings.jwt_cookie_name, member_cookie)
    access = (await client.get("/api/max/account/access")).json()
    assert access["manual_studio_access"] and not access["phone_verified"]
    assert not access["can_create_project"] and access["phone_verification_required"]
    ticket = (await client.post("/api/studio/ticket")).json()["ticket"]
    exchanged = (await service("exchange", ticket=ticket)).json()
    assert exchanged["manualStudioAccess"] is True
    grant = exchanged["grant"]
    assert (await service("session", grant=grant)).json()["manualStudioAccess"] is True

    client.cookies.clear()
    client.cookies.set(settings.jwt_cookie_name, admin_cookie)
    for action in ("yookassa_oauth_start", "yookassa_oauth_result"):
        blocked = await service(action, grant=grant, key="a" * 16)
        assert blocked.status_code == 403 and "phone_verification_required" in blocked.text
    revoked = await client.post(path, json={**decision, "approved": False})
    assert revoked.status_code == 200 and not revoked.json()["manual_verified_at"]
    assert (await service("session", grant=grant)).status_code == 403
    events = (await db_session.scalars(select(AdminAuditEvent))).all()
    assert {e.action for e in events} == {"registration.approve", "registration.revoke"}
    assert len(events) == 2
    for event in events:
        assert event.actor_user_id == actor.id and event.target_user_id == member.id
        assert event.details["note"] == decision["note"]


async def test_login_revoked_and_no_replay(client: httpx.AsyncClient, service: Service) -> None:
    assert (await client.post("/api/studio/ticket")).status_code == 401
    grant = await login(client, service)
    assert (
        await client.post("/api/studio/service", json={"action": "session", "grant": grant})
    ).status_code == 401
    nonce = secrets.token_hex(16)
    assert (await service("session", grant=grant, nonce=nonce)).status_code == 200
    assert (await service("session", grant=grant, nonce=nonce)).status_code == 401
    assert (await service("session", grant={**grant, "owner": str(uuid4())})).status_code == 401
    await client.post("/api/auth/logout")
    assert (await service("session", grant=grant)).status_code == 401


async def test_one_inventory(
    client: httpx.AsyncClient, service: Service, db_session: AsyncSession
) -> None:
    grant = await login(client, service)
    owner = UUID(grant["owner"])
    for _ in range(2):
        result = await service("sync", grant=grant, apps=[APP])
        assert result.status_code == 200, result.text
    rows = (await client.get("/api/projects")).json()
    assert len(rows) == 1 and rows[0]["source"] == "studio"
    assert (await client.delete("/api/projects/" + rows[0]["id"])).status_code == 404
    overview = (await service("session", grant=grant)).json()
    assert overview["native"] == []
    assert overview["projectsUsed"] == overview["projects"] == 1
    with pytest.raises(ApiError) as err:
        await entitlements.assert_can_create_project(db_session, owner)
    assert err.value.status_code == 402
    assert (await service("sync", grant=grant, apps=[{**APP, "archived": True}])).status_code == 200
    assert (await client.get("/api/projects")).json() == []
    assert (await service("session", grant=grant)).json()["projectsUsed"] == 0
    await entitlements.assert_can_create_project(db_session, owner)
    assert (await service("sync", grant=grant, apps=[APP])).status_code == 200
    assert (await client.get("/api/projects")).json()[0]["id"] == rows[0]["id"]


async def test_shared_metering(
    client: httpx.AsyncClient, service: Service, db_session: AsyncSession
) -> None:
    grant = await login(client, service)
    owner = UUID(grant["owner"])
    assert (await service("sync", grant=grant, apps=[APP])).status_code == 200
    request = dict(grant=grant, key=KEY, request_id=str(uuid4()))
    hold = await service("reserve", **request)
    assert hold.status_code == 200, hold.text
    assert (await module_design_allowance.allowance_view(db_session, owner)).reserved == 1
    for _ in range(2):
        assert (await service("finish", **request, token=hold.json()["token"])).status_code == 200
        assert (await module_design_allowance.allowance_view(db_session, owner)).remaining == 0
        assert (
            await service(
                "sale",
                owner=str(owner),
                key=KEY,
                receipt="a" * 64,
                request_id=request["request_id"],
            )
        ).status_code == 200
    assert await used_trial_units(db_session, owner) == 1
    assert (
        await service(
            "sale", owner=str(uuid4()), key=KEY, receipt="b" * 64, request_id=request["request_id"]
        )
    ).status_code == 404


async def test_publication_and_native_projects(
    client: httpx.AsyncClient, service: Service, db_session: AsyncSession
) -> None:
    grant = await login(client, service)
    owner = UUID(grant["owner"])
    assert (await service("sync", grant=grant, apps=[APP])).status_code == 200
    for _ in range(2):
        result = await service("publish", grant=grant, key=KEY)
        assert result.status_code == 200, result.text
    ctx = await entitlements.load_plan_context(db_session, owner)
    assert await entitlements.count_published_projects(db_session, ctx.account) == 1
    assert (await service("sync", grant=grant, apps=[])).status_code == 200
    db_session.add(
        Project(owner_id=owner, slug="shop", name="Shop", template="max_miniapp", source="modules")
    )
    await db_session.commit()
    overview = (await service("session", grant=grant)).json()
    assert overview["projectsUsed"] == 1
    assert overview["native"] == []
    assert (await service("sync", grant=grant, apps=[APP])).status_code == 402


async def test_studio_mirror_rejects_native_editor_socket() -> None:
    from tests.test_auth_transport_security import Socket
    from yleum_api.main import create_app

    project = Project(id=studio.project_id(KEY))
    make_socket: Callable[..., Socket] = Socket
    async with make_socket(create_app(), project, "invalid") as socket:
        assert socket.messages == [{"type": "websocket.close", "code": 1008, "reason": ""}]
