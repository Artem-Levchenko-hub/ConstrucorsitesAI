"""Account-level Integration Hub, OAuth and per-project capability bindings."""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import Select, or_, select

from yleum_api.core.config import get_settings
from yleum_api.core.crypto import encrypt_strong
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.models.app_integration import (
    AccountIntegration,
    IntegrationOAuthState,
    ProjectIntegrationBinding,
)
from yleum_api.models.integration_operation import IntegrationOperation
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.max_staff_checkout import MaxStaffPaymentAttempt
from yleum_api.models.project import Project
from yleum_api.schemas.app_integration import (
    AppIntegrationPublic,
    IntegrationCatalogPublic,
    IntegrationConnectRequest,
    IntegrationFieldPublic,
    IntegrationOAuthStartPublic,
    IntegrationPackApplyPublic,
    IntegrationPackPublic,
    IntegrationProviderPublic,
    ModulePaymentReceiptSettings,
    NutritionAIKeyUpdate,
    PlatformAIState,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import integration_oauth, integration_providers, studio_yookassa
from yleum_api.services.entitlements import assert_integrations_allowed
from yleum_api.services.integration_credentials import load_credentials, lock_account_provider
from yleum_api.services.max_access import require_existing_max_account_access
from yleum_api.services.runtime_nutrition_ai import verify_nutrition_key

router = APIRouter(tags=["app-integrations"])


async def _owned_max_project(
    session: SessionDep, project_id: UUID, owner_id: UUID, *, for_update: bool = False,
) -> Project:
    if for_update:
        project = await session.get(
            Project, project_id, with_for_update=True, populate_existing=True,
        )
    else:
        project = await session.get(Project, project_id)
    if project is None or project.owner_id != owner_id:
        raise ApiError("not_found", "project not found", status.HTTP_404_NOT_FOUND)
    if project.template != "max_miniapp":
        raise ApiError(
            "max_project_required",
            "Каталог интеграций пока доступен только для MAX Mini App",
            status.HTTP_409_CONFLICT,
        )
    return project


def _visible_connections(
    user_id: UUID, project_id: UUID | None,
) -> Select[tuple[AccountIntegration]]:
    scope = AccountIntegration.scope_project_id
    return select(AccountIntegration).where(
        AccountIntegration.user_id == user_id,
        scope.is_(None) if project_id is None else or_(scope.is_(None), scope == project_id),
    )


async def _project_connections(
    session: SessionDep, user_id: UUID, project_id: UUID,
) -> list[AccountIntegration]:
    # Prefer the private shop even on a temporary provider error. Falling back
    # to an unrelated shared merchant would silently redirect a payment.
    rows = await session.execute(_visible_connections(user_id, project_id).order_by(
        AccountIntegration.scope_project_id.is_not(None), AccountIntegration.created_at,
    ))
    return list({item.provider: item for item in rows.scalars()}.values())


async def _account_connection(
    session: SessionDep, user_id: UUID, provider: str, *,
    project_id: UUID | None = None, for_update: bool = False,
) -> AccountIntegration | None:
    query = _visible_connections(user_id, project_id).where(
        AccountIntegration.provider == provider,
    ).order_by(AccountIntegration.scope_project_id.is_(None)).limit(1)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    return (await session.execute(query)).scalar_one_or_none()


def _connection_snapshot(connection: AccountIntegration | None) -> dict[str, object]:
    return {
        "version": 1,
        "connection_id": str(connection.id) if connection is not None else None,
        "grant_revision": connection.grant_revision if connection is not None else None,
    }


def _connection_snapshot_matches(snapshot: object, connection: AccountIntegration | None) -> bool:
    return (
        isinstance(snapshot, dict)
        and type(snapshot.get("version")) is int
        and (connection is None or type(snapshot.get("grant_revision")) is int)
        and snapshot == _connection_snapshot(connection)
    )


def _same_yookassa_shop(
    connection: AccountIntegration | None, public_config: Mapping[str, object],
) -> bool:
    if connection is None:
        return True
    existing = (
        connection.public_config.get("shop_id")
        if isinstance(connection.public_config, dict) else None
    )
    selected = public_config.get("shop_id")
    return (
        isinstance(existing, str) and bool(existing.strip())
        and isinstance(selected, str) and existing.strip() == selected.strip()
    )


async def _binding(
    session: SessionDep, project_id: UUID, provider: str, *, for_update: bool = False,
) -> ProjectIntegrationBinding | None:
    query = select(ProjectIntegrationBinding).where(
        ProjectIntegrationBinding.project_id == project_id,
        ProjectIntegrationBinding.provider == provider,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    return (await session.execute(query)).scalar_one_or_none()


async def _test_shop_binding(
    session: SessionDep, project: Project, connection: AccountIntegration | None,
) -> ProjectIntegrationBinding | None:
    if (
        project.source != "modules" or connection is None or connection.scope_project_id is not None
        or connection.auth_mode != "oauth" or connection.status != "active"
        or connection.public_config.get("shop_mode") != "test"
        or not _same_yookassa_shop(connection, connection.public_config)
    ):
        return None
    binding = await _binding(session, project.id, "yookassa", for_update=True)
    if (
        binding is None or not binding.enabled or binding.integration_id != connection.id
        or binding.status != "ready"
    ):
        return None
    return binding


async def _has_payment_history(session: SessionDep, project_id: UUID) -> bool:
    # The binding is locked through commit. A concurrent first checkout must
    # either register its old destination first or observe the new binding.
    return bool(await session.scalar(select(or_(
        select(IntegrationOperation.id).where(
            IntegrationOperation.project_id == project_id,
            IntegrationOperation.provider == "yookassa",
        ).exists(),
        select(MaxStaffPaymentAttempt.id).where(
            MaxStaffPaymentAttempt.project_id == project_id,
        ).exists(),
    ))))


async def _bind(
    session: SessionDep,
    project_id: UUID,
    connection: AccountIntegration,
    *,
    config: dict[str, object] | None = None,
) -> ProjectIntegrationBinding:
    if connection.scope_project_id is not None and connection.scope_project_id != project_id:
        raise ApiError("integration_operation_conflict", "Магазин другого приложения.", 409)
    binding = await _binding(session, project_id, connection.provider)
    if binding is None:
        binding = ProjectIntegrationBinding(
            project_id=project_id,
            integration_id=connection.id,
            provider=connection.provider,
        )
        session.add(binding)
    binding.integration_id = connection.id
    binding.enabled = True
    binding.status = "ready"
    binding.last_error = None
    defaults: dict[str, dict[str, object]] = {
        "yookassa": {
            "currency": "RUB",
            "capture": True,
            "operations": ["create_payment", "payment_status"],
        },
        "bitrix24": {
            "entity": "lead",
            "field_map": {
                "name": "NAME",
                "phone": "PHONE",
                "email": "EMAIL",
                "comment": "COMMENTS",
            },
        },
        "amocrm": {
            "entity": "lead",
            "field_map": {
                "name": "name",
                "phone": "PHONE",
                "email": "EMAIL",
            },
        },
        "yandex_metrica": {
            "counter_id": connection.public_config.get("counter_id"),
            "auto_pageviews": True,
        },
    }
    if config is not None:
        binding.config = config
    elif not binding.config:
        binding.config = defaults.get(connection.provider, {})
    binding.last_tested_at = connection.last_checked_at
    return binding


def _oauth_available(provider_key: str) -> bool:
    try:
        integration_oauth.new_authorization_client_key(provider_key)
    except integration_providers.IntegrationProviderError:
        return False
    return True


def _provider_public(
    provider: integration_providers.IntegrationProvider,
    *, enabled: bool = False,
) -> IntegrationProviderPublic:
    oauth_available = provider.oauth_supported and _oauth_available(provider.key)
    manual_available = provider.available and bool(provider.fields)
    return IntegrationProviderPublic(
        key=provider.key,
        name=provider.name,
        category=provider.category,
        description=provider.description,
        capabilities=list(provider.capabilities),
        fields=[
            IntegrationFieldPublic(
                key=field.key,
                label=field.label,
                placeholder=field.placeholder,
                help=field.help,
                secret=field.secret,
                required=field.required,
            )
            for field in provider.fields
        ],
        available=provider.platform or manual_available or oauth_available,
        enabled=enabled,
        recommended=provider.recommended,
        requirement=provider.requirement,
        docs_url=provider.docs_url,
        oauth_supported=provider.oauth_supported,
        oauth_available=oauth_available,
        connection_mode=(
            "platform"
            if provider.platform
            else "oauth"
            if oauth_available
            else "credentials"
            if manual_available
            else "partner"
        ),
    )


def _connection_public(
    connection: AccountIntegration,
    binding: ProjectIntegrationBinding | None,
) -> AppIntegrationPublic:
    if binding is not None and binding.integration_id != connection.id:
        binding = None
    provider = integration_providers.get_provider(connection.provider)
    configured_fields = (
        ["oauth"]
        if connection.auth_mode == "oauth"
        else [field.key for field in provider.fields if field.secret]
    )
    public_config = dict(connection.public_config or {})
    if connection.provider == "yookassa" and (
        connection.auth_mode != "oauth" or public_config.get("shop_mode") not in ("test", "live")
    ):
        public_config.pop("shop_mode", None)
    return AppIntegrationPublic(
        id=str(connection.id),
        provider=connection.provider,
        status=connection.status,
        auth_mode=connection.auth_mode,
        account_scoped=connection.scope_project_id is None,
        bound_to_project=bool(binding and binding.enabled),
        binding_status=binding.status if binding else None,
        binding_config=dict(binding.config or {}) if binding else {},
        account_label=connection.account_label,
        public_config=public_config,
        capabilities=list(provider.capabilities),
        configured_fields=configured_fields,
        last_error=(
            binding.last_error
            if binding and binding.last_error
            else connection.last_error
        ),
        verified_at=connection.verified_at,
        last_checked_at=connection.last_checked_at,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def _map_provider_error(exc: integration_providers.IntegrationProviderError) -> ApiError:
    if isinstance(exc, integration_providers.IntegrationCredentialsInvalid):
        return ApiError(
            "integration_credentials_invalid",
            str(exc),
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    if isinstance(exc, integration_providers.IntegrationProviderUnavailable):
        return ApiError(
            "integration_provider_unavailable",
            str(exc),
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return ApiError(
        "integration_connection_failed",
        str(exc),
        status.HTTP_400_BAD_REQUEST,
    )


async def _recommended_pack(
    session: SessionDep,
    project: Project,
    connections: list[AccountIntegration],
    bindings: dict[str, ProjectIntegrationBinding],
) -> IntegrationPackPublic:
    record = await session.get(MaxProjectConfig, project.id)
    config = (
        MaxProjectConfigPayload.model_validate(record.config)
        if record
        else MaxProjectConfigPayload(
            app_name=project.name,
            app_type="custom",
            summary="Мини-приложение для пользователей MAX",
        )
    )
    corpus = " ".join([config.summary, *config.features]).lower()
    if any(word in corpus for word in ("ресторан", "кафе", "кофе", "еда", "меню")):
        key, title, description, providers = (
            "restaurant",
            "Ресторан под ключ",
            "Оплата, меню и заказы, CRM и аналитика.",
            ["yookassa", "iiko", "bitrix24", "yandex_metrica"],
        )
    elif config.app_type == "booking":
        key, title, description, providers = (
            "booking",
            "Онлайн-запись под ключ",
            "Оплата, запись клиентов, CRM и аналитика.",
            ["yookassa", "yclients", "bitrix24", "yandex_metrica"],
        )
    elif config.app_type == "catalog" or any(
        word in corpus for word in ("магазин", "товар", "каталог", "доставка")
    ):
        key, title, description, providers = (
            "commerce",
            "Магазин под ключ",
            "Оплата, товары и остатки, доставка, CRM и аналитика.",
            ["yookassa", "moysklad", "cdek", "bitrix24", "yandex_metrica"],
        )
    else:
        key, title, description, providers = (
            "growth",
            "Запуск и рост",
            "Оплата, заявки и измерение результата.",
            ["yookassa", "bitrix24", "yandex_metrica"],
        )
    connected = {item.provider: item for item in connections if item.status == "active"}
    return IntegrationPackPublic(
        key=key,
        title=title,
        description=description,
        provider_keys=providers,
        bound_count=sum(
            1
            for provider in providers
            if provider in bindings and bindings[provider].enabled
        ),
        reusable_count=sum(
            1
            for provider in providers
            if provider in connected
            and not (provider in bindings and bindings[provider].enabled)
        ),
    )


@router.get(
    "/api/projects/{project_id}/app-integrations",
    response_model=IntegrationCatalogPublic,
)
async def get_integration_catalog(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> IntegrationCatalogPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    connections = await _project_connections(session, current_user.id, project_id)
    bindings = {
        item.provider: item
        for item in (
            await session.execute(
                select(ProjectIntegrationBinding).where(
                    ProjectIntegrationBinding.project_id == project_id
                )
            )
        ).scalars()
    }
    return IntegrationCatalogPublic(
        providers=[
            _provider_public(provider, enabled=provider.platform and project.runtime_ai_enabled)
            for provider in integration_providers.PROVIDERS if provider.key != "aitunnel"
        ],
        connections=[
            _connection_public(connection, bindings.get(connection.provider))
            for connection in connections if connection.provider != "aitunnel"
        ],
        recommended_pack=await _recommended_pack(
            session, project, connections, bindings
        ),
        nutrition_ai_enabled=bool(project.runtime_nutrition_ai_key_enc),
        aitunnel_ai_enabled=bool(
            project.runtime_aitunnel_ai_enabled and project.runtime_nutrition_ai_key_enc
        ),
    )


@router.put("/api/projects/{project_id}/platform-ai", response_model=PlatformAIState)
async def set_platform_ai(
    project_id: UUID, payload: PlatformAIState,
    session: SessionDep, current_user: CurrentUserDep,
) -> PlatformAIState:
    project = await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    project.runtime_ai_enabled = payload.enabled
    await session.commit()
    return PlatformAIState(enabled=project.runtime_ai_enabled)


@router.put("/api/projects/{project_id}/nutrition-ai", response_model=PlatformAIState)
async def set_nutrition_ai(
    project_id: UUID, payload: NutritionAIKeyUpdate,
    session: SessionDep, current_user: CurrentUserDep,
) -> PlatformAIState:
    owner_id = current_user.id
    project = await _owned_max_project(
        session, project_id, owner_id, for_update=payload.api_key is None,
    )
    require_existing_max_account_access(current_user)
    encrypted_key = None
    if payload.api_key is not None:
        await assert_integrations_allowed(session, owner_id)
        key = payload.api_key.get_secret_value().strip()
        await session.rollback()
        await verify_nutrition_key(key)
        project = await _owned_max_project(session, project_id, owner_id, for_update=True)
        encrypted_key = encrypt_strong(key)
    project.runtime_nutrition_ai_key_enc = encrypted_key
    project.runtime_aitunnel_ai_enabled = encrypted_key is not None and payload.allow_app_ai
    await session.commit()
    return PlatformAIState(enabled=encrypted_key is not None)


@router.put("/api/projects/{project_id}/aitunnel-ai", response_model=PlatformAIState)
async def set_aitunnel_ai(
    project_id: UUID, payload: PlatformAIState,
    session: SessionDep, current_user: CurrentUserDep,
) -> PlatformAIState:
    project = await _owned_max_project(session, project_id, current_user.id, for_update=True)
    require_existing_max_account_access(current_user)
    if payload.enabled:
        if not project.runtime_nutrition_ai_key_enc:
            raise ApiError(
                "ai_integration_required", "Сначала сохраните ключ AITunnel этого проекта.",
                status.HTTP_409_CONFLICT,
            )
        await assert_integrations_allowed(session, current_user.id)
    project.runtime_aitunnel_ai_enabled = payload.enabled
    await session.commit()
    return PlatformAIState(enabled=project.runtime_aitunnel_ai_enabled)


@router.put(
    "/api/projects/{project_id}/app-integrations/{provider_key}",
    response_model=AppIntegrationPublic,
)
async def connect_integration(
    project_id: UUID,
    provider_key: str,
    payload: IntegrationConnectRequest,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AppIntegrationPublic:
    await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    # Plan flag `integrations` (402 `subscription_entitlement_required`).
    await assert_integrations_allowed(session, current_user.id)
    await lock_account_provider(session, current_user.id, provider_key)
    try:
        provider = integration_providers.get_provider(provider_key)
        if not provider.available or not provider.fields:
            raise integration_providers.IntegrationProviderError(
                provider.requirement or "Интеграция доступна только через OAuth"
            )
        public_values, secret_values = integration_providers.split_values(
            provider, payload.values
        )
        account_label = await integration_providers.verify_provider(
            provider_key, public_values, secret_values
        )
    except integration_providers.IntegrationProviderError as exc:
        raise _map_provider_error(exc) from exc

    now = datetime.now(UTC)
    connection = await _account_connection(
        session, current_user.id, provider_key, project_id=project_id, for_update=True,
    )
    if provider_key == "yookassa" and not _same_yookassa_shop(connection, public_values):
        raise ApiError(
            "integration_operation_conflict",
            "Для повторного подключения выберите тот же магазин. Магазин не изменён.",
            status.HTTP_409_CONFLICT,
        )
    if connection is None:
        connection = AccountIntegration(
            user_id=current_user.id,
            created_by_user_id=current_user.id,
            provider=provider_key,
            credentials_enc="",
        )
        session.add(connection)
        await session.flush()
    connection.auth_mode = "credentials"
    connection.oauth_client_key = None
    connection.grant_revision += 1
    connection.credentials_enc = encrypt_strong(
        json.dumps(secret_values, ensure_ascii=False, sort_keys=True)
    )
    connection.public_config = public_values
    connection.capabilities = list(provider.capabilities)
    connection.account_label = account_label[:240]
    connection.status = "active"
    connection.last_error = None
    connection.verified_at = now
    connection.last_checked_at = now
    connection.token_expires_at = None
    binding = await _bind(session, project_id, connection)
    await session.commit()
    await session.refresh(connection)
    await session.refresh(binding)
    return _connection_public(connection, binding)


@router.post(
    "/api/projects/{project_id}/app-integrations/{provider_key}/bind",
    response_model=AppIntegrationPublic,
)
async def bind_existing_integration(
    project_id: UUID,
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AppIntegrationPublic:
    await _owned_max_project(session, project_id, current_user.id)
    if provider_key in {"aitunnel", "llmgw"}:
        raise ApiError(
            "ai_integration_required", "Включите встроенный ИИ в настройках приложения",
            status.HTTP_409_CONFLICT,
        )
    require_existing_max_account_access(current_user)
    await assert_integrations_allowed(session, current_user.id)
    await lock_account_provider(session, current_user.id, provider_key)
    connection = await _account_connection(
        session, current_user.id, provider_key, project_id=project_id,
    )
    if connection is None:
        raise ApiError(
            "integration_not_found",
            "Сначала подключите сервис в аккаунте",
            status.HTTP_404_NOT_FOUND,
        )
    binding = await _bind(session, project_id, connection)
    await session.commit()
    await session.refresh(binding)
    return _connection_public(connection, binding)


@router.put(
    "/api/projects/{project_id}/app-integrations/yookassa/receipt-settings",
    response_model=AppIntegrationPublic,
)
async def save_module_payment_receipt_settings(
    project_id: UUID,
    payload: ModulePaymentReceiptSettings,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AppIntegrationPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    if project.source != "modules":
        raise ApiError("not_found", "Настройки чеков недоступны", 404)
    require_existing_max_account_access(current_user)
    await assert_integrations_allowed(session, current_user.id)
    await lock_account_provider(session, current_user.id, "yookassa")
    connection = await _account_connection(
        session, current_user.id, "yookassa", project_id=project_id,
    )
    binding = await _binding(session, project_id, "yookassa")
    if (
        connection is None or connection.status != "active"
        or binding is None or not binding.enabled or binding.integration_id != connection.id
        or binding.status != "ready"
    ):
        raise ApiError("payment_integration_required", "Сначала подключите магазин ЮKassa.", 409)
    test_shop = (
        connection.auth_mode == "oauth" and connection.public_config.get("shop_mode") == "test"
    )
    if payload.test_payments_only and not test_shop:
        raise ApiError(
            "integration_configuration_required", "Сначала проверьте тестовый магазин.", 409
        )
    binding.config = binding.config | payload.model_dump() | {"test_payments_only": test_shop}
    await session.commit()
    await session.refresh(binding)
    return _connection_public(connection, binding)


@router.post(
    "/api/projects/{project_id}/app-integrations/pack/apply",
    response_model=IntegrationPackApplyPublic,
)
async def apply_recommended_pack(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> IntegrationPackApplyPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    await assert_integrations_allowed(session, current_user.id)
    await lock_account_provider(session, current_user.id, "yookassa")
    connections = await _project_connections(session, current_user.id, project_id)
    current_bindings = {
        item.provider: item
        for item in (
            await session.execute(
                select(ProjectIntegrationBinding).where(
                    ProjectIntegrationBinding.project_id == project_id
                )
            )
        ).scalars()
    }
    pack = await _recommended_pack(session, project, connections, current_bindings)
    by_provider = {item.provider: item for item in connections if item.status == "active"}
    bound: list[str] = []
    remaining: list[str] = []
    for provider_key in pack.provider_keys:
        connection = by_provider.get(provider_key)
        if connection is None:
            remaining.append(provider_key)
            continue
        await _bind(session, project_id, connection)
        bound.append(provider_key)
    await session.commit()
    return IntegrationPackApplyPublic(
        bound_provider_keys=bound,
        remaining_provider_keys=remaining,
    )


@router.post(
    "/api/projects/{project_id}/app-integrations/{provider_key}/verify",
    response_model=AppIntegrationPublic,
)
async def verify_integration(
    project_id: UUID,
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AppIntegrationPublic:
    await _owned_max_project(session, project_id, current_user.id)
    if provider_key in {"aitunnel", "llmgw"}:
        raise ApiError(
            "ai_integration_required", "Включите встроенный ИИ в настройках приложения",
            status.HTTP_409_CONFLICT,
        )
    require_existing_max_account_access(current_user)
    connection = await _account_connection(
        session, current_user.id, provider_key, project_id=project_id,
    )
    if connection is None:
        raise ApiError(
            "integration_not_found",
            "Сначала подключите интеграцию",
            status.HTTP_404_NOT_FOUND,
        )
    is_yookassa = provider_key == "yookassa"
    binding = None if is_yookassa else await _binding(session, project_id, provider_key)
    secret_values = await load_credentials(session, connection)
    # The credential loader refreshes the ORM row under its lock, then commits.
    # Pin the grant actually used for the provider request before it can finish late.
    grant_snapshot = _connection_snapshot(connection) if is_yookassa else None
    public_config = dict(connection.public_config or {})
    verification_error: integration_providers.IntegrationCredentialsInvalid | None = None
    shop_mode: str | None = None
    account_label = ""
    try:
        if is_yookassa and connection.auth_mode == "oauth":
            shop = await integration_providers.verify_yookassa_oauth_shop(
                public_config.get("shop_id"), secret_values.get("access_token"),
            )
            account_label = f"Магазин {shop['shop_id']}"
            shop_mode = shop.get("shop_mode")
        else:
            account_label = await integration_providers.verify_provider(
                provider_key, public_config, secret_values,
            )
    except integration_providers.IntegrationProviderUnavailable as exc:
        raise ApiError(
            "integration_provider_unavailable",
            "Сервис временно недоступен. Повторите проверку позже.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    except integration_providers.IntegrationCredentialsInvalid as exc:
        verification_error = exc
    except integration_providers.IntegrationProviderError as exc:
        raise _map_provider_error(exc) from exc

    if is_yookassa:
        await lock_account_provider(session, current_user.id, provider_key)
        current = await _account_connection(
            session, current_user.id, provider_key, project_id=project_id, for_update=True,
        )
        if current is None or not _connection_snapshot_matches(grant_snapshot, current):
            raise ApiError(
                "integration_operation_conflict",
                "Подключение ЮKassa изменилось. Повторите проверку.",
                status.HTTP_409_CONFLICT,
            )
        connection = current
        binding = await _binding(session, project_id, provider_key)
        if binding is not None and binding.integration_id != connection.id:
            raise ApiError(
                "integration_operation_conflict",
                "Привязка ЮKassa изменилась. Повторите проверку.",
                status.HTTP_409_CONFLICT,
            )

    now = datetime.now(UTC)
    if verification_error is not None:
        # Provider adapters use safe local messages; also remove exact credential
        # values before persisting or exposing any future adapter's error text.
        message = str(verification_error)
        for value in secret_values.values():
            if value:
                message = message.replace(value, "[REDACTED]")
        connection.status = "error"
        connection.last_error = message[:500]
        connection.last_checked_at = now
        if binding:
            binding.status = "error"
            binding.last_error = connection.last_error
        await session.commit()
        raise ApiError(
            "integration_credentials_invalid", message,
            status.HTTP_422_UNPROCESSABLE_CONTENT,
        ) from verification_error

    if is_yookassa:
        verified_config = dict(connection.public_config or {})
        verified_config.pop("shop_mode", None)
        if shop_mode is not None:
            verified_config["shop_mode"] = shop_mode
        connection.public_config = verified_config
    connection.status = "active"
    connection.account_label = account_label[:240]
    connection.last_error = None
    connection.verified_at = now
    connection.last_checked_at = now
    if binding:
        binding.status = "ready"
        binding.last_error = None
        binding.last_tested_at = now
    await session.commit()
    await session.refresh(connection)
    return _connection_public(connection, binding)


@router.delete(
    "/api/projects/{project_id}/app-integrations/{provider_key}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def unbind_integration(
    project_id: UUID,
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> Response:
    await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    await lock_account_provider(session, current_user.id, provider_key)
    binding = await _binding(session, project_id, provider_key)
    if binding is not None:
        await session.delete(binding)
        await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/api/projects/{project_id}/app-integrations/{provider_key}/connection",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_account_integration(
    project_id: UUID,
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
    connection_id: UUID | None = None,
) -> Response:
    """Require a pinned target for private shops so a retry cannot delete the shared grant."""
    await _owned_max_project(session, project_id, current_user.id)
    require_existing_max_account_access(current_user)
    await lock_account_provider(session, current_user.id, provider_key)
    connection = await _account_connection(
        session, current_user.id, provider_key, project_id=project_id, for_update=True,
    )
    if connection is None or (connection_id is not None and connection.id != connection_id):
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    if connection.scope_project_id is not None and connection_id is None:
        raise ApiError(
            "integration_operation_conflict", "Укажите подключение этого приложения.", 409,
        )
    if connection.scope_project_id is not None and await _has_payment_history(session, project_id):
        raise ApiError(
            "integration_operation_conflict",
            "Магазин нужен для проверки платежей и возвратов. Удалить его нельзя.",
            409,
        )
    await session.delete(connection)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/api/projects/{project_id}/app-integrations/{provider_key}/oauth/start",
    response_model=IntegrationOAuthStartPublic,
)
async def start_integration_oauth(
    project_id: UUID,
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
    project_live: bool = False,
) -> IntegrationOAuthStartPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    if project_live and provider_key != "yookassa":
        raise ApiError("validation_failed", "Выберите ЮKassa.", 422)
    require_existing_max_account_access(current_user)
    await assert_integrations_allowed(session, current_user.id)
    provider = integration_providers.get_provider(provider_key)
    if not provider.oauth_supported or not _oauth_available(provider_key):
        raise ApiError(
            "integration_oauth_unavailable",
            "OAuth-подключение этого сервиса пока не настроено",
            status.HTTP_409_CONFLICT,
        )
    client_key = integration_oauth.new_authorization_client_key(provider_key)
    snapshot = None
    if provider_key in {"amocrm", "yookassa"}:
        await lock_account_provider(session, current_user.id, provider_key)
        connection = await _account_connection(
            session, current_user.id, provider_key, project_id=project_id, for_update=True,
        )
        if provider_key == "amocrm" and connection is not None:
            raise ApiError(
                "account_connection_replacement_requires_confirmation",
                "Подключение amoCRM общее для всех ваших проектов. "
                "Повторная авторизация требует отдельного подтверждения замены.",
                status.HTTP_409_CONFLICT,
            )
        snapshot = _connection_snapshot(connection)
        if project_live:
            binding = await _test_shop_binding(session, project, connection)
            if binding is None:
                raise ApiError(
                    "integration_operation_conflict", "Проверьте тестовый магазин приложения.", 409,
                )
            if await _has_payment_history(session, project_id):
                raise ApiError(
                    "integration_operation_conflict",
                    "В приложении уже были платежи. Для смены магазина обратитесь в поддержку.",
                    409,
                )
            snapshot = {"project_live": True, "binding": str(binding.id), "previous": snapshot}
    raw_state = secrets.token_urlsafe(40)
    try:
        url = integration_oauth.authorization_url(provider_key, raw_state, client_key=client_key)
    except integration_providers.IntegrationProviderError as exc:
        raise _map_provider_error(exc) from exc
    state = IntegrationOAuthState(
        state_hash=hashlib.sha256(raw_state.encode()).hexdigest(),
        user_id=current_user.id,
        project_id=project_id,
        provider=provider_key,
        oauth_client_key=client_key,
        connection_snapshot=snapshot,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    session.add(state)
    await session.commit()
    return IntegrationOAuthStartPublic(authorization_url=url)


def _oauth_redirect(project_id: UUID, outcome: str) -> RedirectResponse:
    base = get_settings().web_base_url.rstrip("/")
    return RedirectResponse(
        f"{base}/max/{project_id}/integrations?oauth={outcome}",
        status_code=status.HTTP_303_SEE_OTHER,
    )


@router.get("/api/integrations/oauth/{provider_key}/callback")
async def integration_oauth_callback(
    provider_key: str,
    session: SessionDep,
    current_user: CurrentUserDep,
    state: str = Query(min_length=20, max_length=256),
    code: str | None = Query(default=None, max_length=4096),
    error: str | None = Query(default=None, max_length=256),
    referer: str | None = Query(default=None, max_length=512),
) -> RedirectResponse:
    await lock_account_provider(session, current_user.id, provider_key)
    state_hash = hashlib.sha256(state.encode()).hexdigest()
    record = (
        await session.execute(
            select(IntegrationOAuthState)
            .where(IntegrationOAuthState.state_hash == state_hash)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if (
        record is None
        or record.provider != provider_key
        or record.user_id != current_user.id
        or record.used_at is not None
        or record.expires_at <= now
    ):
        raise ApiError(
            "integration_oauth_state_invalid",
            "Ссылка авторизации устарела. Начните подключение ещё раз.",
            status.HTTP_400_BAD_REQUEST,
        )
    record.used_at = now
    if studio_yookassa.is_studio_oauth(record):
        return await studio_yookassa.finish(session, record, None if error else code)
    if error or not code:
        await session.commit()
        return _oauth_redirect(record.project_id, "cancelled")
    connection = None
    snapshot = record.connection_snapshot
    project_live = (
        provider_key == "yookassa" and isinstance(snapshot, dict)
        and snapshot.get("project_live") is True
    )
    if provider_key in {"amocrm", "yookassa"}:
        project = await _owned_max_project(
            session, record.project_id, current_user.id, for_update=project_live,
        )
        connection = await _account_connection(
            session, record.user_id, provider_key, project_id=record.project_id, for_update=True,
        )
        # The project-only opt-in lives in our single-use state, never in callback parameters.
        if project_live and snapshot is not None:
            binding = await _test_shop_binding(session, project, connection)
            if binding is None or snapshot.get("binding") != str(binding.id):
                await session.commit()
                return _oauth_redirect(record.project_id, "conflict")
            if await _has_payment_history(session, record.project_id):
                await session.commit()
                return _oauth_redirect(record.project_id, "payment_history")
            snapshot = snapshot.get("previous")
        if (
            not _connection_snapshot_matches(snapshot, connection)
            or (provider_key == "amocrm" and connection is not None)
        ):
            await session.commit()
            return _oauth_redirect(record.project_id, "conflict")
    try:
        result = await integration_oauth.exchange_code(
            provider_key, code, referer=referer, client_key=record.oauth_client_key,
        )
    except integration_providers.IntegrationProviderError:
        await session.commit()
        return _oauth_redirect(record.project_id, "error")

    if project_live:
        if (
            result.public_config.get("shop_mode") != "live"
            or not str(result.public_config.get("shop_id") or "").strip()
            or _same_yookassa_shop(connection, result.public_config)
        ):
            await session.commit()
            return _oauth_redirect(record.project_id, "live_required")
        # Create a distinct encrypted grant. Never rotate or delete the shared test shop.
        connection = None
    elif provider_key == "yookassa" and not _same_yookassa_shop(connection, result.public_config):
        await session.commit()
        return _oauth_redirect(record.project_id, "conflict")

    provider = integration_providers.get_provider(provider_key)
    if provider_key not in {"amocrm", "yookassa"}:
        connection = await _account_connection(
            session, record.user_id, provider_key, project_id=record.project_id,
        )
    if connection is None:
        connection = AccountIntegration(
            user_id=record.user_id,
            created_by_user_id=record.user_id,
            provider=provider_key,
            scope_project_id=record.project_id if project_live else None,
            credentials_enc="",
        )
        session.add(connection)
        await session.flush()
    connection.auth_mode = "oauth"
    connection.oauth_client_key = (
        record.oauth_client_key or "amocrm-legacy-v1" if provider_key == "amocrm" else None
    )
    connection.grant_revision += 1
    connection.credentials_enc = encrypt_strong(
        json.dumps(result.secret_values, ensure_ascii=False, sort_keys=True)
    )
    connection.public_config = result.public_config
    connection.capabilities = list(provider.capabilities)
    connection.account_label = result.account_label[:240]
    connection.status = "active"
    connection.last_error = None
    connection.verified_at = now
    connection.last_checked_at = now
    connection.token_expires_at = result.expires_at
    bound = await _bind(session, record.project_id, connection)
    if project_live:
        bound.config = bound.config | {"test_payments_only": False}
    await session.commit()
    return _oauth_redirect(record.project_id, "connected")
