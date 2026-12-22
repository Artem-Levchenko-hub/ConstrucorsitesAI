"""Owner access to a modular application's active publication, never its editor database."""

import asyncio
import hashlib
import re
import secrets
from functools import lru_cache
from uuid import UUID

import httpx
import pygit2
from minio.error import MinioException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from urllib3.exceptions import HTTPError

from yleum_api.core.errors import ApiError
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.project import Project
from yleum_api.schemas.module_live_management import (
    AdminAccessPage,
    AdminAccessRevocation,
    AdminLinkConfirmation,
    AdminLinkResult,
    DesktopLogin,
    LiveManagement,
    LiveOverview,
)
from yleum_api.services import max_management as broker
from yleum_api.services import repo
from yleum_api.services.max_management_assertion import OWNER_PATH

_RPC_PATH = "src/lib/modular/live-management/rpc.ts"
_DESKTOP = "src/lib/modular/live-management/desktop.ts"
_OVERVIEW = "src/lib/modular/live-management/overview.ts"
_ADMIN_ACCESS = "src/lib/modular/live-management/admin-access.ts"
_COMPOSITION = "src/lib/modular/composition.json"
_SOURCE_FAILURES = (OSError, ValueError, RuntimeError, pygit2.GitError, MinioException, HTTPError)


def _unavailable() -> ApiError:
    return ApiError("unavailable", "Не удалось связаться с опубликованным приложением", 503)


def _changed() -> ApiError:
    return ApiError(
        "revision_conflict", "Публикация изменилась. Откройте рабочий кабинет заново.", 409
    )


async def _owned(session: AsyncSession, project_id: UUID, owner_id: UUID) -> Project:
    try:
        project = await broker._owned(session, project_id, owner_id)
    except ApiError as exc:
        if exc.code != "max_project_required":
            raise
        raise ApiError("not_found", "Модульный проект не найден", 404) from None
    if project.source != "modules":
        raise ApiError("not_found", "Модульный проект не найден", 404)
    return project


@lru_cache(maxsize=128)
def _capabilities(project_id: UUID, commit: str) -> frozenset[str]:
    sources = repo.read_files(
        project_id,
        commit,
        include={_COMPOSITION, _RPC_PATH, _ADMIN_ACCESS, _OVERVIEW, _DESKTOP}.__contains__,
    )
    if not sources.get(_COMPOSITION):
        raise ValueError("published modular source unavailable")
    features = (_RPC_PATH, _ADMIN_ACCESS, _OVERVIEW, _DESKTOP)
    return frozenset(path for path in features if sources.get(path))


async def _supports(project_id: UUID, commit: str, capability: str = _RPC_PATH) -> bool:
    try:
        async with asyncio.timeout(broker.RPC_TIMEOUT_SECONDS):
            capabilities = await asyncio.to_thread(_capabilities, project_id, commit)
            return _RPC_PATH in capabilities and capability in capabilities
    except _SOURCE_FAILURES:
        raise _unavailable() from None


async def _max_url(session: AsyncSession, project_id: UUID, owner_id: UUID) -> str | None:
    name = await session.scalar(
        select(MaxIntegration.bot_username).where(
            MaxIntegration.project_id == project_id,
            MaxIntegration.owner_id == owner_id,
            MaxIntegration.status.in_(("active", "verified")),
        )
    )
    if name and re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name):
        return f"https://max.ru/{name}?startapp"
    return None


def _count(reply: object, *, confirmed: bool = False) -> int:
    if (
        not isinstance(reply, dict)
        or set(reply) != {"available", "admin_count"}
        or reply["available"] is not True
    ):
        raise _unavailable()
    value = reply["admin_count"]
    if type(value) is not int or not (int(confirmed) <= value <= 2**31 - 1):
        raise _unavailable()
    return value


async def _target(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
) -> tuple[Project, broker._Target]:
    project = await _owned(session, project_id, owner_id)
    return project, await broker._target(project, require_idle=True, require_observed=True)


async def _operation(
    session: AsyncSession,
    project: Project,
    target: broker._Target,
    owner_id: UUID,
    payload: dict[str, object],
) -> object:
    try:
        ctx = await broker._prepare_target(
            session, project, owner_id, target, module_operations=True
        )
        return await broker._rpc(session, ctx, owner_id, payload)
    except ApiError as exc:
        if exc.code == "unauthorized":
            raise _unavailable() from None
        raise
    except (httpx.HTTPError, TimeoutError, broker._State, *_SOURCE_FAILURES):
        raise _unavailable() from None


async def status(session: AsyncSession, project_id: UUID, owner_id: UUID) -> LiveManagement:
    try:
        project, target = await _target(session, project_id, owner_id)
        links = LiveManagement(
            state="requires_update",
            publication_id=target.publication_id,
            public_url=target.url.removesuffix(OWNER_PATH),
            max_url=await _max_url(session, project_id, owner_id),
        )
        if not await _supports(project_id, target.commit_sha):
            # Owner and active release may have changed during the source read.
            if (await _target(session, project_id, owner_id))[1] != target:
                return LiveManagement(state="unavailable")
            return links
        outcome = await _operation(
            session, project, target, owner_id, {"op": "module-admin-link-status"}
        )
        return links.model_copy(update={
            "state": "ready", "admin_count": _count(outcome),
            "desktop_available": await _supports(project_id, target.commit_sha, _DESKTOP),
        })
    except broker._State as exc:
        await _owned(session, project_id, owner_id)
        return LiveManagement(
            state="not_published" if exc.state == "not_published" else "unavailable"
        )
    except ApiError as exc:
        if exc.status_code == 404:
            raise
        return LiveManagement(state="unavailable")


async def _pinned_operation(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    publication_id: UUID,
    capability: str,
    payload: dict[str, object],
) -> object:
    try:
        project, target = await _target(session, project_id, owner_id)
    except broker._State:
        raise _changed() from None
    if target.publication_id != publication_id:
        raise _changed()
    if not await _supports(project_id, target.commit_sha, capability):
        raise ApiError("unsupported", "Обновите опубликованное приложение", 409)
    return await _operation(session, project, target, owner_id, payload)


async def desktop_login(
    session: AsyncSession, project_id: UUID, owner_id: UUID, request: DesktopLogin,
) -> dict[str, str]:
    ticket = secrets.token_hex(32)
    try:
        result = await _pinned_operation(
            session, project_id, owner_id, request.publication_id, _DESKTOP,
            {
                "op": "module-desktop-login",
                "code_hash": hashlib.sha256(request.code.get_secret_value().encode()).hexdigest(),
                "ticket_hash": hashlib.sha256(ticket.encode()).hexdigest(),
            },
        )
    except ApiError as exc:
        if exc.code == "invalid_request":
            message = "Проверьте права администратора и получите новый код."
            raise ApiError("conflict", message, 409) from None
        raise
    if not isinstance(result, dict) or set(result) != {"desktop"} or result["desktop"] is not True:
        raise _unavailable()
    return {"ticket": ticket}


async def confirm(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    request: AdminLinkConfirmation,
) -> AdminLinkResult:
    try:
        result = await _pinned_operation(
            session,
            project_id,
            owner_id,
            request.publication_id,
            _RPC_PATH,
            {
                "op": "module-admin-link-confirm",
                "code": request.code.get_secret_value(),
                "operation_id": str(request.operation_id),
            },
        )
    except ApiError as exc:
        if exc.code == "invalid_request":
            raise ApiError(
                "conflict", "Код недействителен. Получите новый код в профиле MAX.", 409
            ) from None
        if exc.code == "revision_conflict":
            raise ApiError(
                "revision_conflict", "Публикация или роль изменились. Обновите кабинет.", 409
            ) from None
        raise
    return AdminLinkResult(
        publication_id=request.publication_id, admin_count=_count(result, confirmed=True)
    )


async def overview(
    session: AsyncSession, project_id: UUID, owner_id: UUID, publication_id: UUID,
) -> LiveOverview:
    result = await _pinned_operation(
        session, project_id, owner_id, publication_id, _OVERVIEW, {"op": "module-owner-overview"}
    )
    try:
        return LiveOverview.model_validate(result)
    except ValidationError:
        raise _unavailable() from None


async def administrators(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    publication_id: UUID,
    cursor: str | None,
) -> AdminAccessPage:
    result = await _pinned_operation(
        session,
        project_id,
        owner_id,
        publication_id,
        _ADMIN_ACCESS,
        {"op": "module-admin-access-list", "cursor": cursor},
    )
    if not isinstance(result, dict) or set(result) != {"admins", "next_cursor"}:
        raise _unavailable()
    if not isinstance(result["admins"], list) or len(result["admins"]) > 25:
        raise _unavailable()
    try:
        page = AdminAccessPage.model_validate({"publication_id": publication_id, **result})
    except ValidationError:
        # A reply from the application can contain personal data outside the contract.
        raise _unavailable() from None
    refs = {item.reference for item in page.admins}
    if (
        len(refs) != len(page.admins)
        or cursor in refs
        or (
            page.next_cursor is not None
            and (len(page.admins) != 25 or page.next_cursor != page.admins[-1].reference)
        )
    ):
        raise _unavailable()
    return page


async def revoke(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    request: AdminAccessRevocation,
) -> AdminLinkResult:
    try:
        result = await _pinned_operation(
            session,
            project_id,
            owner_id,
            request.publication_id,
            _ADMIN_ACCESS,
            {
                "op": "module-admin-access-revoke",
                "reference": request.reference,
                "operation_id": str(request.operation_id),
            },
        )
    except ApiError as exc:
        if exc.code == "revision_conflict":
            raise ApiError(
                "revision_conflict", "Публикация или назначение изменилось. Обновите список.", 409
            ) from None
        raise
    return AdminLinkResult(publication_id=request.publication_id, admin_count=_count(result))
