import hashlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest

from tests.test_integration_oauth_callback import callback
from tests.test_integration_oauth_callback import callback_boundary as callback_boundary_fixture
from yleum_api.core.errors import ApiError
from yleum_api.models.app_integration import IntegrationOAuthState
from yleum_api.models.project import Project
from yleum_api.services import studio_yookassa
from yleum_api.services.integration_oauth import OAuthResult

callback_boundary = callback_boundary_fixture


@pytest.fixture
def studio_flow(callback_boundary, monkeypatch):
    boundary = callback_boundary
    project = SimpleNamespace(
        id=boundary.record.project_id, owner_id=boundary.owner.id, source="studio",
        slug="studio-0123456789abcdef",
    )
    previous_get = boundary.session.get
    boundary.record.id = uuid4()
    boundary.record.provider = "yookassa"
    boundary.record.connection_snapshot = {"studio_shop_revision": "a" * 64}
    boundary.exchange.return_value = OAuthResult(
        public_config={"shop_id": "12345"}, secret_values={"access_token": "synthetic-only"},
        account_label="Synthetic merchant",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )

    async def lookup(model, identifier):
        if model is Project and identifier == project.id:
            return project
        if model is IntegrationOAuthState and identifier == boundary.record.id:
            return boundary.record
        return await previous_get(model, identifier)

    boundary.session.get = lookup
    cache = SimpleNamespace(set=AsyncMock(), get=AsyncMock())
    monkeypatch.setattr(studio_yookassa, "get_redis", lambda: cache)
    monkeypatch.setattr(studio_yookassa, "assert_integrations_allowed", AsyncMock())
    return boundary, project, cache


async def test_studio_start_uses_registered_provider_and_binds_state_to_project(
    studio_flow, monkeypatch,
):
    boundary, project, _ = studio_flow
    monkeypatch.setattr(
        studio_yookassa.integration_oauth,
        "authorization_url",
        lambda provider, state: f"https://yookassa.ru/oauth/v2/authorize?state={state}&provider={provider}",
    )
    response = await studio_yookassa.start(boundary.session, project, "b" * 64)
    params = parse_qs(urlsplit(response["authorization_url"]).query)
    record = boundary.session.added[0]
    assert params["provider"] == ["yookassa"]
    assert record.state_hash == hashlib.sha256(params["state"][0].encode()).hexdigest()
    assert (record.project_id, record.user_id) == (project.id, project.owner_id)
    assert record.connection_snapshot == {"studio_shop_revision": "b" * 64}


async def test_studio_callback_returns_only_attempt_and_cannot_replace_legacy_grant(studio_flow):
    boundary, project, cache = studio_flow
    outsider = await callback(boundary, user=boundary.stranger, provider="yookassa")
    assert outsider.status_code == 400
    boundary.exchange.assert_not_awaited()
    response = await callback(boundary, user=boundary.owner, provider="yookassa")
    assert response.status_code == 303
    location = urlsplit(response.headers["location"])
    assert location.path == "/max"
    assert parse_qs(location.query) == {
        "editor": ["0123456789abcdef"], "yookassa": [str(boundary.record.id)],
    }
    assert "synthetic-only" not in response.headers["location"]
    boundary.bind.assert_not_awaited()
    boundary.find_connection.assert_not_awaited()
    cache.set.assert_awaited_once()
    cache.get.return_value = cache.set.await_args.args[1]
    assert "synthetic-only" not in cache.get.return_value
    assert (await studio_yookassa.result(boundary.session, project, boundary.record.id)) == {
        "outcome": "connected",
        "shop": "12345",
        "access_token": "synthetic-only",
        "expires_at": int(boundary.exchange.return_value.expires_at.timestamp()),
        "revision": "a" * 64,
    }
    with pytest.raises(ApiError):
        await studio_yookassa.result(
            boundary.session,
            SimpleNamespace(id=uuid4(), owner_id=project.owner_id),
            boundary.record.id,
        )
    replay = await callback(boundary, user=boundary.owner, provider="yookassa")
    assert replay.status_code == 400
    boundary.exchange.assert_awaited_once()


async def test_studio_cancellation_does_not_exchange_or_save_a_grant(studio_flow):
    boundary, project, cache = studio_flow
    response = await callback(
        boundary, user=boundary.owner, provider="yookassa", error="access_denied",
    )
    assert response.status_code == 303
    boundary.exchange.assert_not_awaited()
    cache.get.return_value = cache.set.await_args.args[1]
    assert await studio_yookassa.result(boundary.session, project, boundary.record.id) == {
        "outcome": "cancelled",
    }
