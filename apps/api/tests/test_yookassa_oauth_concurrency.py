"""PostgreSQL proof for shared YooKassa grants and project shops, using synthetic HTTP only."""

import asyncio
import json
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from yleum_api.core.crypto import decrypt_strong, encrypt_strong
from yleum_api.core.errors import ApiError
from yleum_api.models.app_integration import (
    AccountIntegration,
    IntegrationOAuthState,
    ProjectIntegrationBinding,
)
from yleum_api.models.integration_operation import IntegrationOperation
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.routers import app_integrations, integration_runtime
from yleum_api.services import integration_oauth

_CLIENT = httpx.AsyncClient


@pytest.fixture
def oauth(monkeypatch):
    monkeypatch.setattr(app_integrations, "require_existing_max_account_access", lambda _: None)
    monkeypatch.setattr(app_integrations, "assert_integrations_allowed", AsyncMock())
    monkeypatch.setattr(
        integration_oauth, "credentials",
        lambda _: integration_oauth.OAuthCredentials("synthetic-client", "synthetic-secret"),
    )

    def install(handler):
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: _CLIENT(
            **kwargs, transport=httpx.MockTransport(handler),
        ))

    return install


async def _account(session, *, source="native"):
    owner = User(email="yookassa-concurrency@example.test")
    session.add(owner)
    await session.flush()
    projects = [Project(
        owner_id=owner.id, name=f"Synthetic {index}", slug=f"yoo-concurrency-{index}",
        template="max_miniapp", source=source,
    ) for index in (1, 2)]
    session.add_all(projects)
    await session.commit()
    return owner, projects


async def _start(session, owner, project, *, project_live=False):
    started = await app_integrations.start_integration_oauth(
        project.id, "yookassa", session, owner, project_live=project_live,
    )
    return parse_qs(urlparse(started.authorization_url).query)["state"][0]


async def _callback(session, owner, state):
    return await app_integrations.integration_oauth_callback(
        "yookassa", session, owner, state=state, code="synthetic-code", error=None, referer=None,
    )


@pytest.mark.parametrize("same_state", [True, False])
async def test_concurrent_initial_callbacks_exchange_only_the_current_grant(
    db_session, test_engine, oauth, same_state,
):
    owner, projects = await _account(db_session)
    first_state = await _start(db_session, owner, projects[0])
    second_state = first_state if same_state else await _start(db_session, owner, projects[1])
    entered, release = asyncio.Event(), asyncio.Event()
    exchanges = []

    async def provider(request):
        if request.method == "GET":
            return httpx.Response(200, json={"account_id": "123"})
        exchanges.append(request)
        entered.set()
        await release.wait()
        return httpx.Response(200, json={"access_token": "synthetic-access", "expires_in": 3600})

    oauth(provider)
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as first, factory() as second:
        # Both sessions preload the state so SELECT's populate_existing matters.
        first_states = (await first.scalars(select(IntegrationOAuthState))).all()
        second_states = (await second.scalars(select(IntegrationOAuthState))).all()
        assert first_states and second_states
        first_task = asyncio.create_task(_callback(first, owner, first_state))
        await asyncio.wait_for(entered.wait(), 5)
        second_task = asyncio.create_task(_callback(second, owner, second_state))
        try:
            await asyncio.sleep(0.1)
        finally:
            release.set()
        outcomes = await asyncio.wait_for(asyncio.gather(
            first_task, second_task, return_exceptions=True,
        ), 10)
    assert outcomes[0].headers["location"].endswith("oauth=connected")
    if same_state:
        assert isinstance(outcomes[1], ApiError)
        assert outcomes[1].code == "integration_oauth_state_invalid"
    else:
        assert outcomes[1].headers["location"].endswith("oauth=conflict")
    assert len(exchanges) == 1
    connection = (await db_session.execute(select(AccountIntegration))).scalar_one()
    bindings = (await db_session.execute(select(ProjectIntegrationBinding))).scalars().all()
    assert connection.public_config == {"shop_id": "123"}
    assert connection.grant_revision == 1
    assert len(bindings) == 1
    assert bindings[0].project_id == projects[0].id


@pytest.mark.parametrize("shop", ["123", "456"])
async def test_reconnect_preserves_merchant_for_every_bound_app(db_session, oauth, shop):
    owner, projects = await _account(db_session)
    ciphertext = encrypt_strong(json.dumps({"access_token": "synthetic-old"}))
    connection = AccountIntegration(
        user_id=owner.id, created_by_user_id=owner.id, provider="yookassa", auth_mode="oauth",
        public_config={"shop_id": "123"}, credentials_enc=ciphertext,
        verified_at=datetime.now(UTC), grant_revision=3,
    )
    db_session.add(connection)
    await db_session.flush()
    for project in projects:
        await app_integrations._bind(db_session, project.id, connection)
    await db_session.commit()
    raw = await _start(db_session, owner, projects[1])
    oauth(lambda request: httpx.Response(200, json=(
        {"access_token": "synthetic-new", "expires_in": 3600}
        if request.method == "POST" else {"account_id": shop}
    )))
    outcome = await _callback(db_session, owner, raw)
    await db_session.refresh(connection)
    bindings = (await db_session.execute(select(ProjectIntegrationBinding))).scalars().all()
    assert connection.public_config == {"shop_id": "123"}
    assert {binding.project_id for binding in bindings} == {project.id for project in projects}
    assert all(binding.integration_id == connection.id for binding in bindings)
    if shop == "123":
        assert outcome.headers["location"].endswith("oauth=connected")
        assert connection.grant_revision == 4
        assert connection.credentials_enc != ciphertext
    else:
        assert outcome.headers["location"].endswith("oauth=conflict")
        assert connection.grant_revision == 3
        assert connection.credentials_enc == ciphertext


async def _shared_test_shop(session):
    owner, projects = await _account(session, source="modules")
    shared = AccountIntegration(
        user_id=owner.id, created_by_user_id=owner.id, provider="yookassa", auth_mode="oauth",
        public_config={"shop_id": "123", "shop_mode": "test"},
        credentials_enc=encrypt_strong(json.dumps({"access_token": "synthetic-test"})),
        verified_at=datetime.now(UTC), grant_revision=3,
    )
    session.add(shared)
    await session.flush()
    bindings = []
    for vat_code, project in enumerate(projects, start=2):
        binding = await app_integrations._bind(session, project.id, shared)
        binding.config = binding.config | {"receipt_vat_code": vat_code, "test_payments_only": True}
        bindings.append(binding)
    await session.commit()
    return owner, projects, shared, bindings


@pytest.mark.parametrize("profile,expected", [
    pytest.param({"account_id": "456", "test": False}, "connected", id="live"),
    pytest.param({"account_id": "456", "test": True}, "live_required", id="test"),
    pytest.param({"account_id": "456"}, "live_required", id="unknown"),
    pytest.param({"account_id": "123", "test": False}, "live_required", id="same-shop"),
])
async def test_project_live_oauth_moves_only_the_selected_binding(
    db_session, oauth, profile, expected,
):
    owner, projects, shared, bindings = await _shared_test_shop(db_session)
    selected, sibling = projects
    selected_binding, sibling_binding = bindings
    old_ciphertext = shared.credentials_enc
    selected_config = dict(selected_binding.config)
    sibling_config = dict(sibling_binding.config)
    state = await _start(db_session, owner, selected, project_live=True)
    oauth(lambda request: httpx.Response(200, json=(
        {"access_token": "synthetic-live", "expires_in": 3600}
        if request.method == "POST" else profile
    )))

    response = await _callback(db_session, owner, state)

    assert response.headers["location"].endswith(
        f"/max/{selected.id}/integrations?oauth={expected}",
    )
    await db_session.refresh(shared)
    await db_session.refresh(selected_binding)
    await db_session.refresh(sibling_binding)
    assert shared.scope_project_id is None
    assert shared.public_config == {"shop_id": "123", "shop_mode": "test"}
    assert shared.grant_revision == 3
    assert shared.credentials_enc == old_ciphertext
    assert sibling_binding.integration_id == shared.id
    assert sibling_binding.config == sibling_config
    assert await app_integrations._project_connections(db_session, owner.id, sibling.id) == [shared]
    assert await app_integrations._account_connection(
        db_session, owner.id, "yookassa", project_id=sibling.id,
    ) == shared
    private = (await db_session.scalars(select(AccountIntegration).where(
        AccountIntegration.scope_project_id == selected.id,
    ))).one_or_none()
    if expected == "connected":
        assert private is not None
        assert private.public_config == {"shop_id": "456", "shop_mode": "live"}
        assert private.auth_mode == "oauth"
        assert private.status == "active"
        credentials = json.loads(decrypt_strong(private.credentials_enc))
        assert credentials["access_token"] == "synthetic-live"
        assert selected_binding.integration_id == private.id
        assert selected_binding.config == selected_config | {"test_payments_only": False}
        assert not app_integrations._connection_public(private, selected_binding).account_scoped
        old = app_integrations._connection_public(shared, selected_binding)
        assert old.account_scoped and not old.bound_to_project and not old.binding_config
        assert await app_integrations._account_connection(
            db_session, owner.id, "yookassa",
        ) == shared
        selected_connection = private
    else:
        assert private is None
        assert selected_binding.integration_id == shared.id
        assert selected_binding.config == selected_config
        selected_connection = shared
    assert await app_integrations._project_connections(
        db_session, owner.id, selected.id,
    ) == [selected_connection]
    assert await app_integrations._account_connection(
        db_session, owner.id, "yookassa", project_id=selected.id,
    ) == selected_connection


async def test_old_checkout_waits_for_live_switch_then_rejects_the_old_destination(
    db_session, test_engine, oauth,
):
    owner, (selected, sibling), shared, _ = await _shared_test_shop(db_session)
    state = await _start(db_session, owner, selected, project_live=True)
    entered, release = asyncio.Event(), asyncio.Event()

    async def provider(request):
        if request.method == "POST":
            entered.set()
            await release.wait()
            return httpx.Response(200, json={"access_token": "synthetic-live", "expires_in": 3600})
        return httpx.Response(200, json={"account_id": "456", "test": False})

    oauth(provider)
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as switch, factory() as checkout:
        task = asyncio.create_task(_callback(switch, owner, state))
        await asyncio.wait_for(entered.wait(), 5)
        old_checkout = asyncio.create_task(integration_runtime._confirm_module_shop(
            checkout, selected.id, owner.id, shared.id,
        ))
        try:
            await asyncio.sleep(0.1)
            assert not old_checkout.done()
        finally:
            release.set()
        response, rejection = await asyncio.wait_for(asyncio.gather(
            task, old_checkout, return_exceptions=True,
        ), 10)
        assert response.headers["location"].endswith("oauth=connected")
        assert isinstance(rejection, ApiError)
        assert rejection.code == "integration_operation_conflict"
        await integration_runtime._confirm_module_shop(checkout, sibling.id, owner.id, shared.id)


async def test_private_shop_deletion_pins_merchant_and_respects_payment_history(db_session, oauth):
    owner, (selected, _), shared, (_, sibling) = await _shared_test_shop(db_session)
    state = await _start(db_session, owner, selected, project_live=True)
    oauth(lambda request: httpx.Response(200, json=(
        {"access_token": "synthetic-live", "expires_in": 3600}
        if request.method == "POST" else {"account_id": "456", "test": False}
    )))
    await _callback(db_session, owner, state)
    private = (await db_session.scalars(select(AccountIntegration).where(
        AccountIntegration.scope_project_id == selected.id,
    ))).one()
    args = (selected.id, "yookassa", db_session, owner)
    with pytest.raises(ApiError, match="Укажите подключение"):
        await app_integrations.delete_account_integration(*args)
    operation = IntegrationOperation(
        project_id=selected.id, integration_id=private.id, provider="yookassa",
        max_user_id="synthetic-user", kind="module-payment", client_key="synthetic-key",
        request_digest="synthetic-digest", status="dispatching",
    )
    db_session.add(operation)
    await db_session.commit()
    with pytest.raises(ApiError, match="проверки платежей"):
        await app_integrations.delete_account_integration(*args, connection_id=private.id)
    await db_session.delete(operation)
    await db_session.commit()
    for _ in range(2):
        response = await app_integrations.delete_account_integration(
            *args, connection_id=private.id,
        )
        assert response.status_code == 204
    assert (await db_session.scalars(select(AccountIntegration))).one() == shared
    await db_session.refresh(sibling)
    assert sibling.integration_id == shared.id


@pytest.mark.parametrize("change,expected", [
    pytest.param("grant", "conflict", id="stale-grant"),
    pytest.param("disabled", "conflict", id="disabled-binding"),
    pytest.param("replaced", "conflict", id="replaced-binding"),
    pytest.param("payment", "payment_history", id="new-payment-history"),
])
async def test_project_live_oauth_rechecks_grant_binding_and_history_on_callback(
    db_session, oauth, change, expected,
):
    owner, (selected, _), shared, (binding, sibling_binding) = await _shared_test_shop(
        db_session,
    )
    state = await _start(db_session, owner, selected, project_live=True)
    if change == "grant":
        shared.grant_revision += 1
    elif change == "disabled":
        binding.enabled = False
    elif change == "replaced":
        original_id, config = binding.id, dict(binding.config)
        await db_session.delete(binding)
        await db_session.flush()
        binding = await app_integrations._bind(db_session, selected.id, shared, config=config)
        await db_session.flush()
        assert binding.id != original_id
    else:
        db_session.add(IntegrationOperation(
            project_id=selected.id, integration_id=shared.id, provider="yookassa",
            max_user_id="synthetic-user", kind="create_payment", client_key="synthetic-key",
            request_digest="synthetic-digest", status="dispatching",
        ))
    await db_session.commit()
    old_ciphertext = shared.credentials_enc
    expected_config = dict(binding.config)

    def reject_exchange(request):
        pytest.fail(f"Invalidated OAuth callback attempted {request.method} provider request")

    oauth(reject_exchange)
    response = await _callback(db_session, owner, state)

    assert response.headers["location"].endswith(
        f"/max/{selected.id}/integrations?oauth={expected}",
    )
    assert (await db_session.scalars(select(AccountIntegration))).one() == shared
    await db_session.refresh(shared)
    await db_session.refresh(binding)
    await db_session.refresh(sibling_binding)
    assert shared.credentials_enc == old_ciphertext
    assert shared.public_config == {"shop_id": "123", "shop_mode": "test"}
    assert binding.integration_id == shared.id
    assert binding.enabled is (change != "disabled")
    assert binding.config == expected_config
    assert sibling_binding.integration_id == shared.id
