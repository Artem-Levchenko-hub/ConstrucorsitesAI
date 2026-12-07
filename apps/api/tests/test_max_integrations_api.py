from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import httpx
import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from tests.account_fixture import register_verified_account
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.project import Project
from yleum_api.routers import projects as projects_router
from yleum_api.services import max_client, orchestrator_client
from yleum_api.services import repo as repo_svc

pytestmark = pytest.mark.asyncio


async def _register_and_create(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    *,
    template: str = "max_miniapp",
    db_session: AsyncSession | None = None,
) -> str:
    monkeypatch.setattr(repo_svc, "init_repo", lambda *_args: "a" * 40)

    async def fake_publish(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(projects_router, "publish_event", fake_publish)

    # Every project is a cell now, so the MAX connection path syncs the cell's
    # public credentials instead of talking to a legacy container.
    async def fake_configure_published_cell(*_args, **_kwargs):
        return {"ok": True}

    monkeypatch.setattr(
        orchestrator_client, "configure_published_cell", fake_configure_published_cell
    )
    await register_verified_account(client, f"{template}@example.com", product="max")
    created = await client.post(
        "/api/projects",
        json={"name": "MAX loyalty", "template": "max_miniapp"},
    )
    assert created.status_code == 201
    if template != "max_miniapp":
        # Only MAX projects can be created; a site-builder row is an old one.
        assert db_session is not None
        await db_session.execute(
            update(Project)
            .where(Project.id == UUID(created.json()["id"]))
            .values(template=template, project_cell_enabled=False)
        )
        await db_session.commit()
    return str(created.json()["id"])


async def test_max_connection_activation_and_disconnect_never_expose_secrets(
    db_session: AsyncSession,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _register_and_create(client, monkeypatch)

    verified_tokens: list[str] = []

    async def fake_get_me(_token: str) -> max_client.MaxBot:
        verified_tokens.append(_token)
        return max_client.MaxBot(id="42", name="Omnia MAX", username="omnia_max_bot")

    async def fake_get_deploy(_project_id):
        return {
            "phase": "done",
            "prod_url": "https://max-project.example.com",
        }

    subscribed: list[tuple[str, str]] = []
    unsubscribed: list[str] = []

    async def fake_has_subscription(_token: str, _url: str) -> bool:
        assert _token == "rotated-max-bot-secret"
        return False

    async def fake_subscribe(_token: str, url: str, secret: str) -> None:
        assert secret
        subscribed.append((url, secret))

    async def fake_unsubscribe(_token: str, url: str) -> None:
        unsubscribed.append(url)

    monkeypatch.setattr(max_client, "get_me", fake_get_me)
    monkeypatch.setattr(max_client, "has_subscription", fake_has_subscription)
    monkeypatch.setattr(max_client, "subscribe", fake_subscribe)
    monkeypatch.setattr(max_client, "unsubscribe", fake_unsubscribe)
    monkeypatch.setattr(orchestrator_client, "get_deploy", fake_get_deploy)

    connected = await client.post(
        f"/api/projects/{project_id}/integrations/max/connect",
        json={"token": "max-bot-secret-value"},
    )
    assert connected.status_code == 200
    body = connected.json()
    assert body["connected"] is True
    assert body["status"] == "verified"
    assert body["bot_username"] == "omnia_max_bot"
    assert "token" not in body
    assert "secret" not in body

    confirmed = await client.patch(
        f"/api/projects/{project_id}/max/config/url-attached",
        json={"attached": True, "expected_bot_id": body["bot_id"]},
    )
    assert confirmed.status_code == 200
    confirmed_config = confirmed.json()
    assert confirmed_config["config"]["max_url_attached"] is True
    readiness = await client.get(f"/api/projects/{project_id}/max/readiness")
    assert readiness.status_code == 200
    assert readiness.json()["max_url_bot_id"] is None  # A manual flag is not a signed launch.

    rotated = await client.post(
        f"/api/projects/{project_id}/integrations/max/connect",
        json={"token": "rotated-max-bot-secret"},
    )
    assert rotated.status_code == 200
    assert verified_tokens == ["max-bot-secret-value", "rotated-max-bot-secret"]
    after_rotation = await client.get(f"/api/projects/{project_id}/max/config")
    assert after_rotation.status_code == 200
    assert after_rotation.json()["config_version"] == confirmed_config["config_version"]
    assert after_rotation.json()["config"]["max_url_attached"] is True

    activated = await client.post(f"/api/projects/{project_id}/integrations/max/activate")
    assert activated.status_code == 200
    active = activated.json()
    assert active["status"] == "active"
    assert active["app_url"] == "https://max-project.example.com"
    assert active["webhook_url"] == "https://max-project.example.com/api/max/webhook"
    assert active["deep_link"] == "https://max.ru/omnia_max_bot"
    assert subscribed and subscribed[0][0] == active["webhook_url"]
    assert "token" not in active
    assert "secret" not in active

    await db_session.execute(
        update(MaxIntegration).where(MaxIntegration.project_id == UUID(project_id))
        .values(launch_verified_at=datetime.now(UTC))
    )
    await db_session.commit()
    same = await client.post(f"/api/projects/{project_id}/integrations/max/activate")
    assert same.json()["launch_verified_at"]

    async def moved(_project_id):
        return {"phase": "done", "prod_url": "https://new.example.com"}

    monkeypatch.setattr(orchestrator_client, "get_deploy", moved)
    changed = await client.post(f"/api/projects/{project_id}/integrations/max/activate")
    assert changed.json()["launch_verified_at"] is None

    disconnected = await client.delete(f"/api/projects/{project_id}/integrations/max")
    assert disconnected.status_code == 204
    assert unsubscribed == [active["webhook_url"], "https://new.example.com/api/max/webhook"]
    readiness = await client.get(f"/api/projects/{project_id}/max/readiness")
    assert readiness.status_code == 200
    assert readiness.json()["max_url_bot_id"] is None
    assert {item["id"]: item["done"] for item in readiness.json()["items"]}["max_url"] is False


async def test_max_connection_rejects_non_max_project(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _register_and_create(
        client, monkeypatch, template="spa", db_session=db_session
    )
    response = await client.post(
        f"/api/projects/{project_id}/integrations/max/connect",
        json={"token": "max-bot-secret-value"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "max_project_required"


async def test_max_connection_surfaces_tls_trust_failure(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _register_and_create(client, monkeypatch)

    async def fail_tls(_token: str) -> max_client.MaxBot:
        raise max_client.MaxTlsConfigurationError(
            "TLS-сертификат MAX API не прошёл проверку доверия"
        )

    monkeypatch.setattr(max_client, "get_me", fail_tls)
    response = await client.post(
        f"/api/projects/{project_id}/integrations/max/connect",
        json={"token": "max-bot-secret-value"},
    )

    assert response.status_code == 503
    assert response.json()["error"] == {
        "code": "max_api_tls_untrusted",
        "message": "TLS-сертификат MAX API не прошёл проверку доверия",
    }


async def test_max_preview_session_rejects_foreign_project(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _register_and_create(client, monkeypatch)
    logged_out = await client.post("/api/auth/logout")
    assert logged_out.status_code == 204
    registered = await client.post(
        "/api/auth/register",
        json={"email": "preview-foreign@example.com", "password": "Fixture garden lantern 2026"},
    )
    assert registered.status_code == 201

    response = await client.post(f"/api/projects/{project_id}/max/preview-session")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_max_preview_session_rejects_non_max_project(
    client: httpx.AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_id = await _register_and_create(
        client, monkeypatch, template="spa", db_session=db_session
    )

    response = await client.post(f"/api/projects/{project_id}/max/preview-session")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "max_project_required"
