"""First-party MAX Studio integration. No browser JWT leaves Yleum."""

import hashlib
import json
import re
import secrets
import time
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import APIRouter, Cookie, Request, Response, WebSocketException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from yleum_api.core.deps import CurrentUserDep, SessionDep, extract_access_claims
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.models.account import AuthSession
from yleum_api.models.module_design_edit import ModuleDesignEdit
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.services import entitlements
from yleum_api.services import module_design_allowance as designs
from yleum_api.services.max_access import require_max_studio_access
from yleum_api.services.module_business_trial import admit_trial_unit, has_business_access
from yleum_api.services.project_inventory import visible_projects

router = APIRouter(prefix="/api/studio", tags=["studio"])
# This is the PUBLIC verification key of the production Studio service.
_VERIFY = Ed25519PublicKey.from_public_bytes(
    bytes.fromhex("1612d53395dcb37dadf1e8c7c713f5bcb0cb22191b1fd16d6ee9559ebc8aa7ce")
)
_SOURCES = ("studio", "studio_archived")
_PREFIX = "yleum:studio:v1:"


def _denied() -> ApiError:
    return ApiError("unauthorized", "Откройте конструктор из кабинета Yleum", 401)


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner: UUID
    sid: UUID
    version: int


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str = Field(pattern=r"^[a-f0-9]{16}$")
    name: str = Field(min_length=1, max_length=100)
    archived: bool


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal[
        "exchange", "session", "sync", "publish", "reserve", "finish", "release", "sale",
        "catalog", "connection", "connect"
    ]
    provider: Literal["moysklad", "iiko", "bitrix24", "yandex_metrica"] | None = None
    values: dict[str, str] | None = Field(default=None, repr=False, max_length=2)
    ticket: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    grant: Grant | None = None
    apps: list[Entry] = Field(default_factory=list, max_length=200)
    key: str | None = Field(default=None, pattern=r"^[a-f0-9]{16}$")
    request_id: UUID | None = None
    token: UUID | None = None
    receipt: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    owner: UUID | None = None


def _ticket_key(ticket: str) -> str:
    return _PREFIX + "ticket:" + hashlib.sha256(ticket.encode()).hexdigest()


@router.post("/ticket")
async def issue(
    session: SessionDep,
    current_user: CurrentUserDep,
    response: Response,
    omnia_session: Annotated[str | None, Cookie()] = None,
) -> dict[str, str]:
    await require_max_studio_access(session, current_user)
    claims = extract_access_claims(omnia_session, None)
    if claims is None or claims.user_id != current_user.id:
        raise _denied()
    grant = Grant(owner=current_user.id, sid=claims.session_id, version=claims.session_version)
    ticket = secrets.token_hex(32)
    await get_redis().set(_ticket_key(ticket), grant.model_dump_json(), ex=45)
    response.headers["Cache-Control"] = "no-store"
    return {"ticket": ticket}


async def _authenticated_command(request: Request) -> Command:
    stamp = request.headers.get("x-studio-time", "")
    nonce = request.headers.get("x-studio-nonce", "")
    signature = request.headers.get("x-studio-signature", "")
    if (
        not re.fullmatch("[0-9]{10}", stamp)
        or abs(time.time() - int(stamp)) > 60
        or not re.fullmatch("[0-9a-f]{32}", nonce)
        or not re.fullmatch("[0-9a-f]{128}", signature)
    ):
        raise _denied()
    raw = await request.body()
    try:
        _VERIFY.verify(bytes.fromhex(signature), f"studio-v1:{stamp}:{nonce}:".encode() + raw)
        command = Command.model_validate_json(raw)
    except (InvalidSignature, ValidationError) as exc:
        raise _denied() from exc
    if not await get_redis().set(_PREFIX + "seen:" + nonce, "1", nx=True, ex=130):
        raise _denied()
    return command


async def _principal(db: AsyncSession, grant: Grant) -> tuple[User, AuthSession]:
    login = await db.get(AuthSession, grant.sid)
    user = await db.get(User, grant.owner)
    if (
        not login
        or login.user_id != grant.owner
        or login.revoked_at is not None
        or login.expires_at <= datetime.now(UTC)
        or not user
        or user.status != "active"
        or user.is_anon
        or user.session_version != grant.version
    ):
        raise _denied()
    await require_max_studio_access(db, user)
    return user, login


def project_id(key: str) -> UUID:
    # Use a dedicated namespace for index entries. Native project IDs are UUID4.
    return UUID(
        hex="73747564" + uuid5(NAMESPACE_URL, "https://studio.dev.yleum.ru/a/" + key).hex[8:]
    )


async def guard_native_routes(request: HTTPConnection) -> None:
    """An index entry must never open the native editor or its deletion pipeline."""
    for value in request.path_params.values():
        if isinstance(value, (str, UUID)):
            try:
                identifier = UUID(str(value))
            except ValueError:
                continue
            if identifier.version == 5 and identifier.hex.startswith("73747564"):
                if request.scope["type"] == "websocket":
                    raise WebSocketException(code=1008)
                raise ApiError("not_found", "Проект доступен в новом конструкторе", 404)


async def _project(db: AsyncSession, owner: UUID, key: str | None) -> Project:
    row = await db.get(Project, project_id(key)) if key else None
    if (
        not row
        or row.source != "studio"
        or row.owner_id != owner
        or row.slug != "studio-" + str(key)
    ):
        raise ApiError("not_found", "Приложение недоступно", 404)
    return row


async def _sync(db: AsyncSession, owner: UUID, apps: list[Entry]) -> None:
    """Studio submits its own complete inventory under its single writer lock.

    Missing entries are archived, never deleted. This also repairs a lost
    acknowledgement of an earlier write without allocating a second slot.
    """
    await db.execute(select(User.id).where(User.id == owner).with_for_update())
    existing = {
        p.id: p
        for p in (
            await db.scalars(
                select(Project).where(Project.owner_id == owner, Project.source.in_(_SOURCES))
            )
        ).all()
    }
    incoming = {project_id(app.key): app for app in apps}
    if len(incoming) != len(apps):
        raise ApiError("conflict", "Повтор проекта в списке", 409)
    for pid, prior in existing.items():
        item = incoming.get(pid)
        if item is None or item.archived:
            prior.source = "studio_archived"
    await db.flush()
    for pid, item in incoming.items():
        row = existing.get(pid)
        if not item.archived and (not row or row.source == "studio_archived"):
            await entitlements.assert_can_create_project(db, owner)
        if not row:
            if await db.get(Project, pid):
                raise ApiError("conflict", "Идентификатор проекта занят", 409)
            row = Project(
                id=pid,
                owner_id=owner,
                slug="studio-" + item.key,
                template="max_miniapp",
                image_gen_enabled=False,
            )
            db.add(row)
        row.name = item.name
        row.source = "studio_archived" if item.archived else "studio"
        await db.flush()


async def _view(db: AsyncSession, user: User, login: AuthSession) -> dict[str, Any]:
    ctx = await entitlements.load_plan_context(db, user.id)
    if not ctx.plan or not ctx.subscription:
        raise ApiError("billing_account_not_found", "Тариф временно недоступен", 409)
    end = ctx.subscription.current_period_end
    paid = has_business_access(ctx, datetime.now(UTC))
    code = ctx.plan.code if paid else "free"
    allowance = await designs.allowance_view(db, user.id)
    projects = (
        await db.scalars(
            visible_projects(user.id)
            .where(
                Project.template == "max_miniapp",
                Project.source.not_in(_SOURCES),
            )
            .order_by(Project.updated_at.desc())
        )
    ).all()
    return dict(
        owner=user.id.hex,
        email=user.email,
        expires=int(login.expires_at.timestamp()),
        plan=code,
        planName=ctx.plan.name if paid else "Free",
        until=int(end.timestamp()) if end else None,
        projects=entitlements.entitlement_limit(ctx.plan, "max_projects"),
        projectsUsed=await entitlements.count_projects(db, user.id),
        slots=entitlements.entitlement_limit(ctx.plan, "static_publish_slots"),
        designs=allowance.model_dump(mode="json"),
        native=[dict(id=str(p.id), name=p.name, modules=p.source == "modules") for p in projects],
    )


async def _design(db: AsyncSession, app: Project, cmd: Command) -> dict[str, Any]:
    rid = cmd.request_id
    if not rid:
        raise _denied()
    if cmd.action == "reserve":
        fingerprint = hashlib.sha256(f"studio:{app.id}:{rid}".encode()).hexdigest()
        lease = await designs.reserve(db, app.owner_id, app.id, rid, fingerprint)
        if isinstance(lease, str):
            return {"completed": True}
        return {"token": str(lease)}
    row = await db.scalar(
        select(ModuleDesignEdit).where(
            ModuleDesignEdit.request_id == rid, ModuleDesignEdit.project_id == app.id
        )
    )
    if not row:
        raise _denied()
    if row.state == "completed":
        return {"completed": True}
    if not cmd.token or row.token != cmd.token:
        raise ApiError("conflict", "Время резервирования истекло", 409)
    if cmd.action == "finish":
        await designs.finish(db, cmd.token, json.dumps({"studio": str(rid)}))
    else:
        await designs.release(db, cmd.token)
    return {"ok": True}


async def _integration(
    db: AsyncSession, user: User, app: Project, cmd: Command,
) -> dict[str, Any]:
    from yleum_api.routers import app_integrations as services
    from yleum_api.routers.integration_runtime import _catalog_from_connection
    from yleum_api.schemas.app_integration import IntegrationConnectRequest
    from yleum_api.services.integration_credentials import lock_account_provider
    from yleum_api.services.integration_providers import get_provider
    from yleum_api.services.max_access import require_existing_max_account_access

    key = cmd.provider
    if not key or (cmd.action == "catalog" and key not in ("moysklad", "iiko")):
        raise _denied()
    require_existing_max_account_access(user)
    await entitlements.assert_integrations_allowed(db, user.id)
    # Existing account keys are never returned to Studio or replaced implicitly.
    if cmd.action == "connect":
        await lock_account_provider(db, user.id, key)
    connection = await services._account_connection(db, user.id, key)
    if cmd.action == "connection":
        return {
            "status": connection.status if connection else "missing",
            "fields": [
                dict(key=f.key, label=f.label, secret=f.secret, help=f.help)
                for f in get_provider(key).fields
            ],
        }
    if cmd.action == "connect":
        if connection is not None:
            raise ApiError("integration_operation_conflict", "Подключение уже существует", 409)
        try:
            payload = IntegrationConnectRequest(values=cmd.values or {})
        except ValidationError:
            raise ApiError("invalid_request", "Проверьте данные подключения", 400) from None
        await services.connect_integration(app.id, key, payload, db, user)
        return {"status": "active"}
    if connection is None or connection.status != "active":
        raise ApiError("integration_not_found", "Проверьте подключение в аккаунте Yleum", 409)
    catalog = await _catalog_from_connection(db, connection)
    return {
        "items": [
            item.model_dump(include={"id", "name", "price", "currency", "available"})
            for item in catalog.items
        ]
    }


async def dispatch(db: AsyncSession, cmd: Command) -> dict[str, Any]:
    if cmd.action == "sale":
        # A published app can receive orders while its owner is offline.
        if not cmd.owner or not cmd.receipt or not cmd.request_id:
            raise _denied()
        row = await _project(db, cmd.owner, cmd.key)
        await admit_trial_unit(db, row.id, cmd.receipt, cmd.request_id)
        return {"ok": True}
    grant = cmd.grant
    if cmd.action == "exchange":
        raw = await get_redis().getdel(_ticket_key(cmd.ticket)) if cmd.ticket else None
        if not raw:
            raise _denied()
        grant = Grant.model_validate_json(raw)
    if not grant:
        raise _denied()
    user, login = await _principal(db, grant)
    if cmd.action in {"exchange", "session"}:
        view = await _view(db, user, login)
        if cmd.action == "exchange":
            view["grant"] = grant.model_dump(mode="json")
        return view
    if cmd.action == "sync":
        await _sync(db, user.id, cmd.apps)
        return {"ok": True}
    app = await _project(db, user.id, cmd.key)
    if cmd.action in {"catalog", "connection", "connect"}:
        return await _integration(db, user, app, cmd)
    if cmd.action == "publish":
        await entitlements.assert_can_publish(db, app)
        await entitlements.record_publication(db, app, idempotency_key="studio", backend="studio")
        return {"ok": True}
    return await _design(db, app, cmd)


@router.post("/service", include_in_schema=False)
async def service(request: Request, session: SessionDep, response: Response) -> dict[str, Any]:
    command = await _authenticated_command(request)
    result = await dispatch(session, command)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return result
