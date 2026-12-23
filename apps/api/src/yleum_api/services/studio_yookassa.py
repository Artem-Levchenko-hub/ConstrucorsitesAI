"""Authorize Studio merchants using the registered Yleum YooKassa application."""

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import RedirectResponse

from yleum_api.core.config import get_settings
from yleum_api.core.crypto import decrypt_strong, encrypt_strong
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.models.app_integration import IntegrationOAuthState
from yleum_api.models.project import Project
from yleum_api.services import integration_oauth, integration_providers
from yleum_api.services.entitlements import assert_integrations_allowed

_LIFETIME = timedelta(minutes=15)


def is_studio_oauth(record: IntegrationOAuthState) -> bool:
    return record.provider == "yookassa" and "studio_shop_revision" in (
        record.connection_snapshot or {}
    )


def _result_key(attempt: UUID) -> str:
    return f"yleum:studio:yookassa-result:{attempt}"


async def start(session: AsyncSession, project: Project, revision: str) -> dict[str, str]:
    await assert_integrations_allowed(session, project.owner_id)
    state = secrets.token_urlsafe(40)
    try:
        url = integration_oauth.authorization_url("yookassa", state)
    except integration_providers.IntegrationProviderError as exc:
        raise ApiError("integration_oauth_unavailable", str(exc), 409) from exc
    session.add(IntegrationOAuthState(
        state_hash=hashlib.sha256(state.encode()).hexdigest(),
        user_id=project.owner_id,
        project_id=project.id,
        provider="yookassa",
        connection_snapshot={"studio_shop_revision": revision},
        expires_at=datetime.now(UTC) + _LIFETIME,
    ))
    return {"authorization_url": url}


async def finish(
    session: AsyncSession, record: IntegrationOAuthState, code: str | None,
) -> RedirectResponse:
    project = await session.get(Project, record.project_id)
    if (
        project is None or project.source != "studio" or project.owner_id != record.user_id
        or re.fullmatch(r"studio-[a-f0-9]{16}", project.slug) is None
    ):
        raise ApiError("not_found", "Приложение недоступно", 404)

    revision = (record.connection_snapshot or {})["studio_shop_revision"]
    result: dict[str, Any] = {"outcome": "cancelled"}
    if code:
        try:
            grant = await integration_oauth.exchange_code("yookassa", code)
        except integration_providers.IntegrationProviderError:
            result = {"outcome": "error"}
        else:
            if grant.expires_at is None or grant.expires_at <= datetime.now(UTC):
                result = {"outcome": "error"}
            else:
                result = {
                    "outcome": "connected",
                    "shop": grant.public_config["shop_id"],
                    "access_token": grant.secret_values["access_token"],
                    "expires_at": int(grant.expires_at.timestamp()),
                    "revision": revision,
                }
    await get_redis().set(
        _result_key(record.id),
        encrypt_strong(json.dumps(result)),
        ex=int(_LIFETIME.total_seconds()),
    )
    await session.commit()
    params = urlencode({"editor": project.slug.removeprefix("studio-"), "yookassa": str(record.id)})
    return RedirectResponse(
        f"{get_settings().web_base_url.rstrip('/')}/max?{params}",
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


async def result(
    session: AsyncSession, project: Project, attempt: UUID,
) -> dict[str, Any]:
    await assert_integrations_allowed(session, project.owner_id)
    record = await session.get(IntegrationOAuthState, attempt)
    if (
        record is None or record.project_id != project.id or record.user_id != project.owner_id
        or not is_studio_oauth(record) or record.used_at is None
    ):
        raise ApiError("not_found", "Подключение не найдено. Начните заново.", 404)
    stored = await get_redis().get(_result_key(attempt))
    if stored is None:
        raise ApiError(
            "integration_oauth_state_invalid", "Время подключения истекло. Начните заново.", 409,
        )
    payload: dict[str, Any] = json.loads(decrypt_strong(stored))
    return payload
