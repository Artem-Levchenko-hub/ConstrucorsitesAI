"""Track delivered module design suggestions and enforce finite plan allowances.

Mutating callers commit immediately after reserving and after recording the outcome;
no DB lock is held during the provider call. Cached suggestions belong to the
project, while lifetime consumption belongs to the account.
"""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import cast, get_args
from uuid import UUID, uuid4

from redis.exceptions import RedisError
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.models.billing import BillingAccount
from yleum_api.models.module_design_edit import ModuleDesignEdit as Edit
from yleum_api.models.module_design_edit import ModuleDesignResult
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.schemas.billing import DesignAllowancePublic, DesignEditTerms, design_edit_terms
from yleum_api.schemas.max_module_apps import ModuleDesignProgress, ModuleDesignWorkStage
from yleum_api.services.entitlements import (
    PlanContext,
    has_qa_unlimited_generations,
    load_plan_context,
)
from yleum_api.services.registration_verification import require_registration_verification

# Allows two 250s attempts and the intervening validation. A dead worker cannot
# permanently consume an allowance; its old token can never commit a late result.
_LEASE = timedelta(minutes=20)
_PROGRESS_TIMEOUT_SECONDS = 0.5


@dataclass(frozen=True)
class _Period:
    plan_code: str
    terms: DesignEditTerms
    bucket: str
    resets_at: datetime | None
    unlimited: bool = False


async def _period(
    session: AsyncSession, ctx: PlanContext, owner_id: UUID, now: datetime,
) -> _Period:
    code = ctx.plan.code if ctx.plan else "none"
    if ctx.account and str(ctx.account.id) in get_settings().module_design_qa_account_ids:
        owner = await session.get(User, owner_id)
        if owner is not None and has_qa_unlimited_generations(owner, ctx, now=now):
            return _Period(
                code,
                DesignEditTerms(limit=0, period="lifetime"),
                "qa:design:lifetime",
                None,
                unlimited=True,
            )

    terms = design_edit_terms(code)
    sub = ctx.subscription
    if sub and sub.status == "active":
        if terms.period == "lifetime":
            return _Period(code, terms, "free:lifetime", None)
        start, end = sub.current_period_start, sub.current_period_end
        if start is not None and end is not None and start <= now < end:
            return _Period(code, terms, f"{sub.id}:{start.astimezone(UTC).isoformat()}", end)
    # Missing, expired, unpaid and paused periods do not unlock provider calls.
    return _Period(code, terms.model_copy(update={"limit": 0}), "inactive", None)


async def _view(
    session: AsyncSession,
    account_id: UUID | None,
    period: _Period,
    now: datetime,
) -> DesignAllowancePublic:
    reserved = used = 0
    if account_id is not None and (period.unlimited or period.terms.limit > 0):
        used, reserved = (
            await session.execute(
                select(
                    func.count(Edit.id).filter(Edit.state == "completed"),
                    func.count(Edit.id).filter(
                        and_(
                            Edit.state == "reserved",
                            Edit.expires_at > now,
                            Edit.project_id.is_not(None),
                        )
                    ),
                ).where(Edit.billing_account_id == account_id, Edit.bucket == period.bucket)
            )
        ).one()
    return DesignAllowancePublic(
        **period.terms.model_dump(),
        plan_code=period.plan_code,
        used=used,
        reserved=reserved,
        remaining=max(0, period.terms.limit - used - reserved),
        unlimited=period.unlimited,
        resets_at=period.resets_at,
    )


async def allowance_view(session: AsyncSession, owner_id: UUID) -> DesignAllowancePublic:
    ctx = await load_plan_context(session, owner_id)
    now = datetime.now(UTC)
    period = await _period(session, ctx, owner_id, now)
    return await _view(session, ctx.account.id if ctx.account else None, period, now)


def _progress_key(token: UUID) -> str:
    return f"yleum:max:design:progress:{token}"


async def record_progress(token: UUID, stage: ModuleDesignWorkStage) -> None:
    # The lease token isolates a correction from a different attempt after lease expiry.
    try:
        await asyncio.wait_for(
            get_redis().set(_progress_key(token), stage, ex=int(_LEASE.total_seconds())),
            timeout=_PROGRESS_TIMEOUT_SECONDS,
        )
    except (RedisError, TimeoutError):
        # Progress is optional. A cache outage must never interrupt delivery.
        pass


async def progress_view(
    session: AsyncSession, owner_id: UUID, project_id: UUID, request_id: UUID,
) -> ModuleDesignProgress:
    row = (await session.execute(
        select(Edit.id, Edit.state, Edit.token, Edit.expires_at)
        .join(BillingAccount, Edit.billing_account_id == BillingAccount.id)
        .join(Project, Edit.project_id == Project.id)
        .where(
            BillingAccount.personal_user_id == owner_id,
            Project.owner_id == owner_id,
            Project.id == project_id,
            Edit.request_id == request_id,
        )
    )).one_or_none()
    if row is None:
        return ModuleDesignProgress(stage=None)
    if row.state == "completed":
        result = await session.get(ModuleDesignResult, row.id)
        if result is not None and result.project_id == project_id:
            return ModuleDesignProgress(stage="ready", result_json=result.result_json)
        return ModuleDesignProgress(stage="ready")
    if row.state != "reserved" or row.expires_at is None or row.expires_at <= datetime.now(UTC):
        return ModuleDesignProgress(stage="ended")
    if row.token is not None:
        try:
            value = await asyncio.wait_for(
                get_redis().get(_progress_key(row.token)), timeout=_PROGRESS_TIMEOUT_SECONDS,
            )
            if value in get_args(ModuleDesignWorkStage):
                return ModuleDesignProgress(stage=cast(ModuleDesignWorkStage, value))
        except (RedisError, TimeoutError):
            pass
    return ModuleDesignProgress(stage="accepted")


async def reserve(
    session: AsyncSession,
    owner_id: UUID,
    project_id: UUID,
    request_id: UUID,
    fingerprint: str,
) -> UUID | str:
    """Return a fresh fencing token or the previously delivered result JSON."""
    if len(fingerprint) != 64 or any(c not in "0123456789abcdef" for c in fingerprint):
        raise ValueError("Invalid design request fingerprint")
    # FOR NO KEY UPDATE is compatible with ordinary foreign-key checks.
    account_id = await session.scalar(
        select(BillingAccount.id)
        .where(BillingAccount.personal_user_id == owner_id)
        .with_for_update(key_share=True)
    )
    if account_id is None:
        raise ApiError("billing_account_not_found", "Платёжный аккаунт не инициализирован", 409)
    if not await session.scalar(
        select(Project.id).where(Project.id == project_id, Project.owner_id == owner_id)
    ):
        raise ApiError("not_found", "Проект недоступен", 404)
    now = datetime.now(UTC)
    prior = await session.scalar(
        select(Edit)
        .where(Edit.billing_account_id == account_id, Edit.request_id == request_id)
        .execution_options(populate_existing=True)
    )
    if prior is not None:
        if prior.fingerprint != fingerprint or prior.project_id != project_id:
            raise ApiError(
                "idempotency_conflict", "Этот запрос уже использован для другой правки", 409
            )
        if prior.state == "completed":
            result = await session.get(ModuleDesignResult, prior.id)
            if result is None or result.project_id != project_id:
                raise ApiError("conflict", "Сохранённое предложение недоступно", 409)
            return result.result_json
        if prior.state == "reserved" and prior.expires_at is not None and prior.expires_at > now:
            raise ApiError("design_request_in_progress", "Эта правка уже готовится", 409)
    ctx = await load_plan_context(session, owner_id)
    period = await _period(session, ctx, owner_id, now)
    if not period.unlimited:
        allowance = await _view(session, account_id, period, now)
        if allowance.remaining == 0:
            raise ApiError(
                "design_allowance_exhausted",
                "Включённых в тариф ИИ-правок сейчас нет",
                409,
            )
    if period.terms.period == "lifetime":
        user = await session.get(User, owner_id)
        if user is None:
            raise ApiError("not_found", "Аккаунт недоступен", 404)
        await require_registration_verification(session, user)
    token = uuid4()
    if prior is None:
        prior = Edit(
            billing_account_id=account_id,
            request_id=request_id,
            fingerprint=fingerprint,
            project_id=project_id,
        )
        session.add(prior)
    prior.bucket = period.bucket
    prior.state = "reserved"
    prior.token = token
    prior.expires_at = now + _LEASE
    await session.flush()
    return token


async def _held_edit(session: AsyncSession, token: UUID) -> Edit | None:
    # Take the same account lock as admission. In particular a completion at
    # expiry cannot race admission of the last available edit for another request.
    account_id = await session.scalar(
        select(BillingAccount.id)
        .join(Edit, Edit.billing_account_id == BillingAccount.id)
        .where(Edit.token == token)
        .with_for_update(of=BillingAccount, key_share=True)
    )
    if account_id is None:
        return None
    row: Edit | None = await session.scalar(
        select(Edit)
        .where(
            Edit.billing_account_id == account_id,
            Edit.token == token,
            Edit.state == "reserved",
        )
        .execution_options(populate_existing=True)
    )
    return row


async def finish(session: AsyncSession, token: UUID, result_json: str) -> None:
    row = await _held_edit(session, token)
    now = datetime.now(UTC)
    if row is None or row.project_id is None or row.expires_at is None or row.expires_at <= now:
        raise ApiError("conflict", "Время подготовки правки истекло", 409)
    row.state = "completed"
    row.expires_at = row.token = None
    row.completed_at = now
    session.add(
        ModuleDesignResult(edit_id=row.id, project_id=row.project_id, result_json=result_json)
    )
    await session.flush()


async def release(session: AsyncSession, token: UUID) -> None:
    row = await _held_edit(session, token)
    if row is not None:
        row.state = "released"
        row.expires_at = row.token = None
        await session.flush()
