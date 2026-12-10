import importlib.util
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import func, insert, select, text, update
from starlette.datastructures import Headers

from yleum_api.core.config import get_settings
from yleum_api.core.request_origin import request_origin_matches
from yleum_api.main import app
from yleum_api.models.oauth_login import UserIdentity
from yleum_api.models.product_metrics import (
    ProductMetricEpoch,
    ProductMetricEvent,
    ProductRegistrationDay,
)
from yleum_api.models.user import User
from yleum_api.services import oauth_login
from yleum_api.services import product_metrics as metrics
from yleum_api.services.product_metrics_access import require_product_metrics_admin

POST = "/api/product-metrics/events"
GET = "/api/admin/product-metrics/summary"
MIGRATION = (
    Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0119_product_metrics.py"
)


def event(route="landing", target="page", *, id=None):
    return {
        "id": id or str(uuid4()),
        "route": route,
        "action": "view" if target == "page" else "click",
        "target": target,
    }


def batch(*entries, session=None):
    return {"consent": True, "session_id": session or str(uuid4()), "events": list(entries)}


def _migration():
    spec = importlib.util.spec_from_file_location("metrics_revision", MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest_asyncio.fixture
async def installed(test_engine):
    def install(conn):
        # conftest builds ORM metadata for every test; exercise the real migration instead.
        for model in (ProductMetricEvent, ProductRegistrationDay, ProductMetricEpoch):
            model.__table__.drop(conn)
        conn.execute(text("DROP FUNCTION IF EXISTS product_metric_account_registered()"))
        with Operations.context(MigrationContext.configure(conn)):
            _migration().upgrade()

    async with test_engine.begin() as conn:
        await conn.run_sync(install)


@pytest.fixture
def dashboard_session():
    app.dependency_overrides[require_product_metrics_admin] = lambda: None
    yield
    app.dependency_overrides.pop(require_product_metrics_admin, None)


async def test_ingestion_rejects_foreign_missing_and_repeated_origins(client, db_session):
    uri = get_settings().web_base_url.rstrip("/")
    for origins in [[], ["null"], ["https://unrelated.invalid"], [uri, uri]]:
        request = client.build_request("POST", POST, json=batch(event()))
        del request.headers["origin"]
        request.headers = httpx.Headers(
            [*request.headers.multi_items(), *(("Origin", origin) for origin in origins)]
        )
        assert (await client.send(request)).status_code == 403
    assert await db_session.scalar(select(func.count()).select_from(ProductMetricEvent)) == 0


def test_origin_is_the_single_constructor_even_with_another_configured_cors_host(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "cors_origins", "https://trusted-other.example.test")
    site = "https://CONSTRUCTOR.example.test:443/"
    assert request_origin_matches(Headers({"Origin": "https://constructor.example.test"}), site)
    assert not request_origin_matches(Headers({"Origin": settings.cors_origins}), site)
    assert not request_origin_matches(Headers({"Origin": "null"}), "*")


async def test_rejects_ineligible_data_without_echo_or_partial_acceptance(client, db_session):
    private = "private-user-value-that-must-never-be-stored"
    good = batch(event(), event("register"))
    invalid = [{**good, "consent": v} for v in [False, 1, None, "true"]]
    invalid += [
        {k: v for k, v in good.items() if k != "consent"},
        {**good, "url": private},
        {**good, "session_id": private},
        {**good, "events": []},
        {**good, "events": [good["events"][0]] * 2},
        batch(*(event() for _ in range(21))),
    ]
    for key, value in [
        ("route", "published_miniapp"),
        ("action", "registered"),
        ("target", private),
        ("url", private),
        ("id", private),
        ("target", "create_project"),
        ("action", "click"),
    ]:
        data = deepcopy(good)
        data["events"][1][key] = value
        invalid.append(data)
    for payload in invalid:
        response = await client.post(POST, json=payload)
        assert response.status_code == 422, (payload, response.text)
        assert private not in response.text
    assert await db_session.scalar(select(func.count()).select_from(ProductMetricEvent)) == 0


async def test_limits_content_type_streamed_bytes_and_ip_before_ingestion(client, db_session):
    assert (await client.post(POST, content="{}")).status_code == 415

    async def stream():
        yield b" " * 8000
        yield b" " * 193

    result = await client.post(POST, content=stream(), headers={"Content-Type": "application/json"})
    assert result.status_code == 413
    valid = json.dumps(batch(event()))
    response = await client.post(
        POST,
        content=valid.replace('"consent": true', '"consent": false, "consent": true'),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    for _ in range(90):
        result = await client.post(POST, json={"consent": False})
    assert result.status_code == 429
    assert await db_session.scalar(select(func.count()).select_from(ProductMetricEvent)) == 0


async def test_real_dashboard_dependency_rejects_anonymous_and_ordinary_session(client):
    assert (await client.get(GET)).status_code == 401
    response = await client.post(
        "/api/auth/register",
        json={
            "email": "actor@example.com",
            "password": "Fixture garden lantern 2026",
        },
    )
    assert response.status_code == 201
    assert (await client.get(GET)).status_code == 401


async def test_report_idempotency_two_ordered_funnels_and_no_raw_ids(
    client,
    db_session,
    installed,
    dashboard_session,
):
    first = batch(
        event(),
        event("register"),
        event("register", "submit_signup"),
        event("builder"),
        event("builder", "create_project"),
        event("project", "open_preview"),
        event("publish", "publish_project"),
    )
    wrong_order = batch(
        event("register", "submit_signup"),
        event("register"),
        event(),
        event("builder", "create_project"),
        event("project", "open_preview"),
        event("builder"),
    )
    split = batch(event("register", "submit_signup"), event("publish", "publish_project"))
    for payload in [first, first, wrong_order, split]:
        assert (await client.post(POST, json=payload)).status_code == 204
    for days in (1, 7, 30):
        response = await client.get(GET, params={"days": days})
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
        report = response.json()
        assert not any(v in response.text for v in (first["session_id"], first["events"][0]["id"]))
        assert len(report["daily"]) == report["days"] == days
        assert report["totals"] == {"sessions": 3, "views": 6, "clicks": 9, "registrations": 0}
        assert [x["sessions"] for x in report["funnel"]] == [2, 1, 1]
        assert [x["sessions"] for x in report["builder_funnel"]] == [2, 1, 1, 1]
        assert sum(x["views"] for x in report["pages"]) == report["totals"]["views"]
        assert sum(x["clicks"] for x in report["actions"]) == report["totals"]["clicks"]
    assert (await client.get(GET, params={"days": 0})).status_code == 422
    assert (await client.get(GET, params={"days": 31})).status_code == 422


async def test_server_registrations_survive_deletion_skip_guests_existing_and_rollback(
    client,
    db_session,
    installed,
    dashboard_session,
):
    email_payload = {"email": "new-signup@example.com", "password": "Fixture garden lantern 2026"}
    assert (await client.post("/api/auth/register", json=email_payload)).status_code == 201
    assert (await client.post("/api/auth/register", json=email_payload)).status_code == 409
    assert (await client.post("/api/auth/login", json=email_payload)).status_code == 200
    for provider in ("vk", "yandex"):
        # Same two writes as OAuth completion; the identity is visible to the deferred trigger.
        u = User(email=f"new-{provider}@example.com", email_verified_at=datetime.now(UTC))
        db_session.add(u)
        await db_session.flush()
        db_session.add(UserIdentity(user_id=u.id, provider=provider, provider_user_id="opaque"))
        await db_session.commit()
        await db_session.delete(u)
        await db_session.commit()
    guest = User(is_anon=True)
    db_session.add(guest)
    await db_session.commit()
    guest.email = "upgraded@example.com"
    guest.password_hash = "fixture"
    guest.is_anon = False
    await db_session.commit()
    await db_session.execute(update(User).where(User.id == guest.id).values(is_anon=False))
    provisional = User(is_anon=True)
    db_session.add(provisional)
    await db_session.commit()
    provisional.is_anon = False
    provisional.email = "unusable@example.com"
    await db_session.commit()
    never_committed = User(email="gone@example.com", password_hash="fixture")
    db_session.add(never_committed)
    await db_session.flush()
    await db_session.delete(never_committed)
    await db_session.commit()
    db_session.add(User(email="uncommitted@example.com", password_hash="fixture"))
    await db_session.flush()
    await db_session.rollback()
    response = await client.get(GET)
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["totals"] == {"sessions": 0, "views": 0, "clicks": 0, "registrations": 4}
    assert {s["source"]: s["registrations"] for s in report["registration_sources"]} == {
        "email": 1,
        "vk": 1,
        "yandex": 1,
        "guest_upgrade": 1,
    }


async def test_pruning_obeys_utc_and_batch_and_never_touches_current_records(db_session, installed):
    now = datetime(2026, 12, 9, 23, 55, tzinfo=UTC)
    session_id = uuid4()
    days_old = [31, 31, 31, 29, 0]
    await db_session.execute(
        insert(ProductMetricEvent),
        [
            {
                "event_id": uuid4(),
                "session_id": session_id,
                "route": "pricing",
                "action": "view",
                "target": "page",
                "received_at": now - timedelta(days=d, seconds=1),
            }
            for d in days_old
        ],
    )
    for d in (31, 0):
        db_session.add(
            ProductRegistrationDay(day=(now - timedelta(days=d)).date(), source="email", count=19)
        )
    await db_session.commit()
    assert await metrics.prune(db_session, now=now, limit=2) == 2
    assert await metrics.prune(db_session, now=now, limit=2) == 1
    assert await metrics.prune(db_session, now=now, limit=2) == 0
    report = await metrics.summary(db_session, days=30, now=now)
    assert report.totals.sessions == 1
    assert sum(d.sessions for d in report.daily) == 2
    assert report.totals.views == 2
    assert report.totals.registrations == 19
    assert report.daily[0].views == report.daily[-1].views == 1


@pytest.mark.parametrize("provider", ["vk", "yandex"])
async def test_oauth_only_counts_committed_new_signup(
    provider,
    client,
    installed,
    dashboard_session,
    monkeypatch,
):
    settings = get_settings()
    monkeypatch.setattr(settings, "vk_id_client_id", "local-fixture")
    monkeypatch.setattr(settings, "yandex_id_client_id", "local-fixture")
    monkeypatch.setattr(settings, "yandex_id_client_secret", SecretStr("local-fixture"))

    async def identity(name, **kwargs):
        return oauth_login.ProviderIdentity(name, "local-id", "oauth@example.com")

    monkeypatch.setattr(oauth_login, "fetch_identity", identity)

    async def provider_return():
        start = await client.get(f"/api/auth/oauth/{provider}/start")
        state = parse_qs(urlsplit(start.json()["authorization_url"]).query)["state"][0]
        result = await client.get(
            f"/api/auth/oauth/{provider}/callback",
            params={"state": state, "code": "fixture", "device_id": "qa"},
        )
        assert result.status_code == 303, result.text
        return parse_qs(urlsplit(result.headers["location"]).query)

    callback = await provider_return()
    assert (await client.get(GET)).json()["totals"]["registrations"] == 0
    complete = {
        "ticket": callback["ticket"][0],
        "terms_accepted": True,
        "privacy_accepted": True,
        "personal_data_accepted": True,
        "document_version": settings.legal_document_version,
    }
    result = await client.post("/api/auth/oauth/complete", json=complete)
    assert result.status_code == 201, result.text
    assert (await client.post("/api/auth/oauth/complete", json=complete)).status_code == 400
    assert "ticket" not in await provider_return()
    report = (await client.get(GET)).json()
    assert report["totals"]["registrations"] == 1
    assert (
        next(
            item["registrations"]
            for item in report["registration_sources"]
            if item["source"] == provider
        )
        == 1
    )


async def test_migration_round_trip_preserves_accounts(test_engine, installed):
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO users (id,email,password_hash) "
                "VALUES (:id,'fixture@example.com','unused')"
            ),
            {"id": uuid4()},
        )

    def downgrade(conn):
        with Operations.context(MigrationContext.configure(conn)):
            _migration().downgrade()
        assert conn.scalar(text("SELECT count(*) FROM users")) == 1
        assert conn.scalar(text("SELECT to_regclass('product_metric_events')")) is None
        assert (
            conn.scalar(text("SELECT to_regprocedure('product_metric_account_registered()')"))
            is None
        )

    async with test_engine.begin() as conn:
        await conn.run_sync(downgrade)
