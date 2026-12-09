"""Dispatch opted-in reminders through the current published MAX Project Cell."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

import structlog
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.project_cell import ProjectCellWorkspace
from yleum_api.services import max_client, max_management, orchestrator_hosts

log = structlog.get_logger(__name__)
_PROJECTS_PER_POLL = 6
_CLAIMS_PER_PROJECT = 4
_POLL_SECONDS = 20
_PROJECT_DEADLINE = 55
_MAX_USER_ID = 9223372036854775807


class _Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    kind: Literal[
        "booking", "rental", "offer", "moved", "visit_cancelled", "ready", "order_cancelled"
    ]
    customer_id: str = Field(pattern=r"^[1-9][0-9]{0,18}$")
    title: str = Field(min_length=1, max_length=120)
    event_label: str = Field(pattern=r"^[0-9]{2}\.[0-9]{2}\.[0-9]{4}( [0-9]{2}:[0-9]{2})?$")
    expires_at: AwareDatetime

    def message(self) -> str:
        title = " ".join(self.title.split())
        updates = {
            "offer": "Вам предложили другое время. Выберите удобный вариант в приложении.",
            "moved": "Запись перенесена. Новое время доступно в приложении.",
            "visit_cancelled": "Запись отменена. Другое время можно выбрать в приложении.",
            "ready": "Заказ готов к выдаче. Подробности в приложении.",
            "order_cancelled": "Заказ отменён. Подробности в приложении.",
        }
        if self.kind in updates:
            return f"№ {title} · {updates[self.kind]}"
        if self.kind == "rental":
            return f"Напоминаем о возврате «{title}» {self.event_label}. Подробности в приложении."
        return (
            f"Напоминаем о записи «{title}» {self.event_label} по местному времени. "
            "Подробности в приложении."
        )


class _ClaimResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reminder: _Claim | None
    verify: bool = False  # Already published older Cells have only claim/confirm.


async def _record_failure(
    session: AsyncSession, target: max_management._Context, owner_id: UUID,
    claim: UUID, reason: str,
) -> None:
    try:
        await max_management._rpc(session, target, owner_id, {
            "op": "module-reminder-failure", "claim": str(claim), "reason": reason,
        })
    except ApiError as exc:
        # Older publications retain their original claim and never resend it automatically.
        log.warning("max_reminders.failure_record_unavailable", code=exc.code)


async def _deliver_due(
    session: AsyncSession, owner_id: UUID, target: max_management._Context,
) -> int:
    confirmed = 0
    for _ in range(_CLAIMS_PER_PROJECT):
        attempt = uuid4()
        try:
            response = await max_management._rpc(
                session, target, owner_id, {"op": "module-reminder-claim", "claim": str(attempt)},
            )
        except ApiError as exc:
            # The add-on can be installed in a draft before it reaches production.
            if exc.code in ("invalid_request", "unsupported"):
                break
            raise

        envelope = _ClaimResponse.model_validate(response)
        claim = envelope.reminder
        if claim is None:
            break
        if claim.id != attempt:
            log.warning("max_reminders.cell_claim_mismatch")
            break
        if envelope.verify:
            # Recheck consent, latest state and the exact message just before MAX.
            # A missing or ambiguous reply leaves the claim closed to further sends.
            current = await max_management._rpc(session, target, owner_id, {
                "op": "module-reminder-check", "claim": str(claim.id),
            })
            if _ClaimResponse.model_validate(current).reminder != claim:
                await _record_failure(session, target, owner_id, claim.id, "expired")
                continue
        user_id = int(claim.customer_id)
        if claim.expires_at <= datetime.now(UTC) or user_id > _MAX_USER_ID:
            await _record_failure(session, target, owner_id, claim.id, "expired")
            continue

        # A committed Cell claim is never eligible for a second dispatch,
        # even if MAX, the process or the acknowledgement RPC times out.
        try:
            await max_client.send_status_message(target.token, user_id, claim.message())
        except max_client.MaxClientError as exc:
            reason = "unknown"
            if isinstance(exc, max_client.MaxTokenInvalid):
                reason = "token"
            elif isinstance(exc, max_client.MaxRequestRejected):
                reason = "rejected"
            await _record_failure(session, target, owner_id, claim.id, reason)
            log.warning("max_reminders.provider_unconfirmed", error_type=type(exc).__name__)
            break

        result = await max_management._rpc(session, target, owner_id, {
            "op": "module-reminder-confirm", "claim": str(claim.id),
        })
        if not isinstance(result, dict) or result.get("confirmed") is not True:
            log.warning("max_reminders.cell_confirmation_missing")
            break
        confirmed += 1
    return confirmed


async def _project_page(
    session: AsyncSession, after: UUID | None,
) -> list[tuple[UUID, UUID, UUID, str]]:
    statement = (
        select(
            MaxModuleProject.project_id, MaxModuleProject.owner_id,
            ProjectCellWorkspace.id, ProjectCellWorkspace.orchestrator,
        )
        .join(ProjectCellWorkspace, and_(
            ProjectCellWorkspace.id == MaxModuleProject.workspace_id,
            ProjectCellWorkspace.project_id == MaxModuleProject.project_id,
            ProjectCellWorkspace.owner_id == MaxModuleProject.owner_id,
        ))
        .join(MaxIntegration, and_(
            MaxIntegration.project_id == MaxModuleProject.project_id,
            MaxIntegration.owner_id == MaxModuleProject.owner_id,
        ))
        .where(
            MaxModuleProject.composition.contains({
                "modules": ["reminders"], "integrations": ["max-notifications"],
            }),
            ProjectCellWorkspace.deleted_at.is_(None),
            ProjectCellWorkspace.state.not_in(("deleting", "deleted")),
            MaxIntegration.status.in_(("verified", "active")),
        )
        .order_by(MaxModuleProject.project_id)
        .limit(_PROJECTS_PER_POLL)
    )
    if after is not None:
        statement = statement.where(MaxModuleProject.project_id > after)
    rows = (await session.execute(statement)).tuples().all()
    return [(project, owner, workspace, host) for project, owner, workspace, host in rows]


async def _advance_project(
    factory: async_sessionmaker[AsyncSession], cache: max_management._ContractCache,
    project_id: UUID, owner_id: UUID,
) -> int:
    try:
        async with asyncio.timeout(_PROJECT_DEADLINE), factory() as session:
            project = await max_management._owned(session, project_id, owner_id)
            if project.source != "modules":
                return 0
            target = await max_management._prepare(
                session, project, owner_id, module_operations=True, contract_cache=cache,
            )
            return await _deliver_due(session, owner_id, target)
    except max_management._State:
        return 0
    except Exception as exc:
        log.warning("max_reminders.project_poll_failed", error_type=type(exc).__name__)
        return 0


async def run_max_module_reminders_forever(
    *, before_tick: Callable[[], Awaitable[None]],
) -> None:
    engine = create_async_engine(
        get_settings().database_url, pool_pre_ping=True,
        pool_size=_PROJECTS_PER_POLL, max_overflow=0, pool_recycle=1800,
        connect_args={"timeout": 5.0, "command_timeout": 10.0},
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    contract_cache: max_management._ContractCache = OrderedDict()
    cursor: UUID | None = None
    try:
        while True:
            try:
                await before_tick()
                async with factory() as session:
                    page = await _project_page(session, cursor)
                    if not page and cursor is not None:
                        page = await _project_page(session, None)
                cursor = page[-1][0] if len(page) == _PROJECTS_PER_POLL else None
                for project_id, _, workspace_id, host in page:
                    orchestrator_hosts.remember_workspace_host(workspace_id, project_id, host)
                sent = await asyncio.gather(*(
                    _advance_project(factory, contract_cache, project_id, owner_id)
                    for project_id, owner_id, _, _ in page
                ))
                confirmed = sum(sent)
                if confirmed:
                    log.info("max_reminders.sent", count=confirmed)
            except Exception as exc:
                log.warning("max_reminders.poll_failed", error_type=type(exc).__name__)
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await engine.dispose()
