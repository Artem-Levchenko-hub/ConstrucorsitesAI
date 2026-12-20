"""Admission immediately before a published modular app commits a new transaction."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.module_trial import ModuleTrialUnit, PriorModulePublication
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.services.entitlements import PlanContext, load_plan_context
from yleum_api.services.module_trial_limits import FREE_BUSINESS_ACTION_LIMIT


def has_business_access(ctx: PlanContext, now: datetime) -> bool:
    plan, sub = ctx.plan, ctx.subscription
    if plan is None or sub is None or plan.code not in {"pro", "business", "qa_internal"}:
        return False
    if sub.status == "past_due":
        return sub.grace_period_ends_at is not None and sub.grace_period_ends_at > now
    return sub.status == "active" and (
        (plan.code == "qa_internal" and sub.current_period_end is None)
        or (sub.current_period_end is not None and sub.current_period_end > now)
    )


async def used_trial_units(session: AsyncSession, user_id: UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(ModuleTrialUnit)
            .where(ModuleTrialUnit.user_id == user_id)
        )
        or 0
    )


async def admit_trial_unit(
    session: AsyncSession,
    project_id: UUID,
    receipt: str,
    attempt: UUID,
    *,
    abandon: bool = False,
) -> bool:
    """True consumes a trial unit. False permits a paid or grandfathered transaction."""
    project = await session.get(Project, project_id)
    if project is None or project.source not in {"modules", "studio"}:
        raise ApiError("not_found", "Модульное приложение не найдено", 404)
    prior = await session.get(PriorModulePublication, project_id)
    if prior and prior.draft_revision is None:
        return False
    owner = project.owner_id
    # One lock covers all projects and both kinds of activity on this account.
    await session.execute(select(User.id).where(User.id == owner).with_for_update())
    unit = await session.get(ModuleTrialUnit, (owner, project_id, receipt))
    if abandon:
        # Only the allocating transaction can undo an explicitly confirmed rollback.
        # A replay fences that token, because the peer may have already committed.
        if unit is not None and unit.rollback_token == attempt:
            await session.delete(unit)
        return False
    if unit is not None:
        if unit.rollback_token != attempt:
            unit.rollback_token = None
        return True
    if has_business_access(await load_plan_context(session, owner), datetime.now(UTC)):
        return False
    if await used_trial_units(session, owner) >= FREE_BUSINESS_ACTION_LIMIT:
        raise ApiError("module_trial_exhausted", "Приём новых заказов и записей приостановлен", 402)
    session.add(
        ModuleTrialUnit(
            user_id=owner, project_key=project_id, receipt=receipt, rollback_token=attempt
        )
    )
    await session.flush()
    return True
