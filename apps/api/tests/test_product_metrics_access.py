from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from redis.exceptions import RedisError

from yleum_api.core.config import get_settings
from yleum_api.core.security import hash_password
from yleum_api.models.product_metrics_access import ProductMetricsCredential
from yleum_api.ops.product_metrics_access import provision
from yleum_api.services import product_metrics_access as access

BASE = "/api/admin/product-metrics"
PASSWORD = "local metrics fixture only"


@pytest.fixture
def store(monkeypatch):
    entries = {}

    async def put(key, value, *, ex):
        assert ex == 8 * 60 * 60
        entries[key] = value

    monkeypatch.setattr(access, "get_redis", lambda: SimpleNamespace(
        get=AsyncMock(side_effect=entries.get), set=put,
        delete=AsyncMock(side_effect=lambda key: entries.pop(key, None)),
    ))
    return entries


def origin():
    return {"Origin": get_settings().web_base_url.rstrip("/")}


async def test_provision_is_idempotent_and_refuses_replacement(db_session):
    verifier = await hash_password(PASSWORD)
    await provision(db_session, verifier)
    await provision(db_session, verifier)
    with pytest.raises(RuntimeError, match="different credential"):
        await provision(db_session, await hash_password("different fixture"))
    assert (await db_session.get(ProductMetricsCredential, True)).password_hash == verifier


@pytest.mark.parametrize("value", ["", PASSWORD, "$2b$12$" + "x" * 53])
async def test_provision_rejects_plaintext_or_legacy_format(db_session, value):
    with pytest.raises(ValueError):
        await provision(db_session, value)
    assert await db_session.get(ProductMetricsCredential, True) is None


async def test_closed_until_provisioned_and_ignores_other_sessions(client):
    assert (await client.get(BASE + "/session")).status_code == 401
    cookie = {"Cookie": "__Host-yleum_monitoring=" + "x" * 43}
    assert (await client.get(BASE + "/session", headers=cookie)).status_code == 401
    reply = await client.post(BASE + "/login", json={"password": PASSWORD}, headers=origin())
    assert reply.status_code == 503
    assert access.COOKIE not in reply.cookies


async def test_other_trusted_websites_cannot_attempt_metrics_login_or_logout(client, monkeypatch):
    elsewhere = "https://allowed-other.example.test"
    monkeypatch.setattr(get_settings(), "cors_origins", elsewhere)
    for action, payload in (("login", {"password": PASSWORD}), ("logout", {})):
        reply = await client.post(f"{BASE}/{action}", json=payload, headers={"Origin": elsewhere})
        assert reply.status_code == 403


async def test_dedicated_cookie_allows_only_metrics_and_revokes(client, db_session, store):
    await provision(db_session, await hash_password(PASSWORD))
    payload = {"password": PASSWORD}
    foreign = {"Origin": "https://other.example.test"}
    assert (await client.post(BASE + "/login", json=payload, headers=foreign)).status_code == 403
    wrong = await client.post(BASE + "/login", json={"password": "no"}, headers=origin())
    assert wrong.status_code == 401
    reply = await client.post(BASE + "/login", json=payload, headers=origin())
    assert reply.status_code == 204
    token = reply.cookies[access.COOKIE]
    cookie = {"Cookie": f"{access.COOKIE}={token}"}
    attrs = reply.headers["set-cookie"].lower()
    assert all(attr in attrs for attr in ("secure", "httponly", "samesite=strict", "path=/"))
    assert "domain=" not in attrs and token not in str(store)
    session = await client.get(BASE + "/session", headers=cookie)
    assert session.json() == {"authenticated": True}
    assert "no-store" in session.headers["cache-control"]
    assert (await client.get("/api/admin/access", headers=cookie)).status_code == 401
    assert (await client.get("/api/auth/me", headers=cookie)).status_code == 401
    assert (await client.post(BASE + "/logout", headers={**foreign, **cookie})).status_code == 403
    assert (await client.post(BASE + "/logout", headers={**origin(), **cookie})).status_code == 204
    assert not store
    assert (await client.get(BASE + "/session", headers=cookie)).status_code == 401


async def test_expired_rotated_or_unavailable_session_never_grants_access(
    client, db_session, store, monkeypatch,
):
    await provision(db_session, await hash_password(PASSWORD))
    reply = await client.post(BASE + "/login", json={"password": PASSWORD}, headers=origin())
    cookie = {"Cookie": f"{access.COOKIE}={reply.cookies[access.COOKIE]}"}
    credential = await db_session.get(ProductMetricsCredential, True)
    credential.password_hash = await hash_password("replacement fixture only")
    await db_session.flush()
    assert (await client.get(BASE + "/session", headers=cookie)).status_code == 401
    store.clear()
    assert (await client.get(BASE + "/session", headers=cookie)).status_code == 401
    monkeypatch.setattr(access, "get_redis", lambda: SimpleNamespace(
        get=AsyncMock(side_effect=RedisError()),
    ))
    assert (await client.get(BASE + "/session", headers=cookie)).status_code == 503
