from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, UploadFile, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from yleum_api.core.config import (
    get_settings,
)
from yleum_api.core.db import get_engine
from yleum_api.core.demo_guest import is_demo_guest
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import rate_limit_chat_question, rate_limit_prompt
from yleum_api.core.redis import (
    publish_event,
    request_generation_cancel,
)
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.message import Message
from yleum_api.models.project import Project
from yleum_api.schemas.message import (
    ChatQuestionAnswer,
    ChatQuestionDeclined,
    ChatQuestionRequest,
    ClientErrorReport,
    FontAssetPublic,
    FontResolveRequest,
    GenerationRunPublic,
    MessagePublic,
    PromptRequest,
    PromptResponse,
    ReferenceImagePublic,
)
from yleum_api.services import (
    app_errors,
)
from yleum_api.services.generation.acceptance import PromptAcceptance
from yleum_api.services.generation.recovery_public import project_generation_public
from yleum_api.services.generation.supervisor import (
    _generation_cancel_protocol,
)
from yleum_api.services.generation_runs import (
    ACTIVE_GENERATION_STATUSES,
    apply_cancelled_generation_locked,
)
from yleum_api.services.max_owner_question_chat import submit_max_owner_question

router = APIRouter(prefix="/api/projects", tags=["messages"])


async def _ensure_owner(session: SessionDep, project_id: UUID, user_id: UUID) -> Project:
    project = await session.get(Project, project_id)
    if project is None or project.owner_id != user_id:
        raise ApiError("not_found", "project not found", status.HTTP_404_NOT_FOUND)
    return project


@router.post(
    "/{project_id}/reference-images", status_code=201, response_model=ReferenceImagePublic,
    dependencies=[Depends(rate_limit_prompt)],
)
async def upload_reference_image(
    project_id: UUID, file: UploadFile, session: SessionDep, current_user: CurrentUserDep,
) -> dict[str, object]:
    from yleum_api.services.reference_images import MAX_BYTES, create_image, public_image

    await _ensure_owner(session, project_id, current_user.id)
    try:
        raw = await file.read(MAX_BYTES + 1)
    finally:
        await file.close()
    row = await create_image(session, project_id, current_user.id, raw,
                             file.content_type or "", file.filename or "reference")
    await session.commit()
    return public_image(row)


@router.post('/{project_id}/font-assets', status_code=201, response_model=FontAssetPublic,
             dependencies=[Depends(rate_limit_prompt)])
async def upload_font_asset(project_id: UUID, file: UploadFile,
                            session: SessionDep, current_user: CurrentUserDep) -> dict[str, object]:
    from yleum_api.services.font_assets import MAX_BYTES, create_font, public_font

    await _ensure_owner(session, project_id, current_user.id)
    try:
        raw = await file.read(MAX_BYTES + 1)
    finally:
        await file.close()
    row = await create_font(session, project_id, current_user.id, raw,
                            file.filename or 'font')
    return public_font(row)


@router.post('/{project_id}/font-assets/resolve', status_code=201, response_model=FontAssetPublic,
             dependencies=[Depends(rate_limit_prompt)])
async def resolve_font_asset(
    project_id: UUID, payload: FontResolveRequest,
    session: SessionDep, current_user: CurrentUserDep,
) -> dict[str, object]:
    from yleum_api.services.font_assets import public_font, resolve_named_font

    await _ensure_owner(session, project_id, current_user.id)
    row = await resolve_named_font(session, project_id, current_user.id, payload.family_name)
    return public_font(row)


@router.get("/{project_id}/reference-images/{image_id}")
async def download_reference_image(
    project_id: UUID, image_id: UUID, session: SessionDep, current_user: CurrentUserDep,
) -> Response:
    from yleum_api.services.reference_images import image_bytes, resolve_images

    await _ensure_owner(session, project_id, current_user.id)
    row, = await resolve_images(session, project_id, current_user.id, [image_id])
    return Response(await image_bytes(row), media_type=row.mime_type, headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Content-Disposition": "inline", "Content-Security-Policy": "default-src 'none'",
    })


@router.post(
    "/{project_id}/client-error",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def report_client_error(
    project_id: UUID,
    payload: ClientErrorReport,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> Response:
    """Surface an uncaught JS error from the live preview as a chat card.

    The inspector (inside the previewed page) forwards uncaught exceptions /
    unhandled rejections to the workspace shell, which posts them here. We attach
    the card to the latest *finalised* assistant message so it persists across a
    reload, deduping repeats (the same broken page re-fires on every load).

    Fail-soft + conservative (R-10): gated by ``use_error_cards``; no assistant
    message yet → nothing to attach to → 204; a duplicate → 204. Owner-scoped via
    ``_ensure_owner`` (404 for a foreign/unknown project). The public ``/p/<slug>``
    has no workspace parent, so it never reaches this endpoint.
    """
    await _ensure_owner(session, project_id, current_user.id)
    if not get_settings().use_error_cards:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    res = await session.execute(
        select(Message)
        .where(Message.project_id == project_id)
        .where(Message.role == "assistant")
        .where(Message.chat_question.is_(False))
        .where(Message.tokens_out.is_not(None))
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    msg = res.scalar_one_or_none()
    if msg is None:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    title, file = app_errors.client_card_signature(payload.message, payload.source, payload.line)
    if app_errors.has_client_card(msg.content or "", title, file):
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    detail = app_errors.client_card_detail(
        payload.message, payload.stack, payload.route, payload.crumbs
    )

    factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    await app_errors.publish(
        factory,
        project_id,
        msg.id,
        category="client",
        title=title,
        detail=detail,
        file=file,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{project_id}/chat/question",
    response_model=ChatQuestionAnswer | ChatQuestionDeclined,
)
async def post_chat_question(
    project_id: UUID,
    payload: ChatQuestionRequest,
    session: SessionDep,
    current_user: CurrentUserDep,
    request: Request,
) -> ChatQuestionAnswer | ChatQuestionDeclined:
    project = await _ensure_owner(session, project_id, current_user.id)
    if project.source == "modules":
        raise ApiError("conflict", "Этот проект настраивается во вкладке «Сборка из модулей»", 409)
    # Guest edits go directly to the demo's Sol run, never to the separate paid advisor.
    if is_demo_guest(current_user):
        return ChatQuestionDeclined()
    return await submit_max_owner_question(
        session, project, current_user.id, payload, lambda: rate_limit_chat_question(request),
    )


@router.post(
    "/{project_id}/prompt",
    response_model=PromptResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit_prompt)],
)
async def post_prompt(
    project_id: UUID,
    payload: PromptRequest,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> PromptResponse:
    project = await _ensure_owner(session, project_id, current_user.id)
    if project.source == "modules":
        raise ApiError("conflict", "Этот проект настраивается во вкладке «Сборка из модулей»", 409)
    if is_demo_guest(current_user):
        from yleum_api.services.generation.source_intent import readonly_source_request

        # The public guest path is exclusively Sol authoring. Do not dispatch
        # paid discovery or a separate read-only analysis of the starter tree.
        if readonly_source_request(payload.prompt):
            raise ApiError("unsupported", "Опишите, что создать или изменить в приложении.", 422)
        payload = payload.model_copy(update={"skip_clarify": True})
    return await PromptAcceptance(
        project_id=project_id,
        payload=payload,
        session=session,
        current_user=current_user,
        project=project,
    ).accept()


@router.get(
    "/{project_id}/generation",
    response_model=GenerationRunPublic | None,
)
async def get_latest_generation(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> GenerationRunPublic | None:
    """Restore owner-only durable state from one coherent publication snapshot."""
    await _ensure_owner(session, project_id, current_user.id)
    return await project_generation_public(session, project_id=project_id, user_id=current_user.id)


@router.post(
    "/{project_id}/generation/cancel",
    response_model=GenerationRunPublic,
    status_code=status.HTTP_202_ACCEPTED,
)
async def cancel_active_generation(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
    run_id: UUID | None = None,
) -> GenerationRunPublic:
    """Cancel the acknowledged run, or the current run for an older client."""

    await _ensure_owner(session, project_id, current_user.id)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:project_id))"),
        {"project_id": str(project_id)},
    )
    run = (
        await session.execute(
            select(GenerationRun)
            .where(
                GenerationRun.project_id == project_id,
                GenerationRun.user_id == current_user.id,
                GenerationRun.status.in_(ACTIVE_GENERATION_STATUSES),
            )
            .order_by(GenerationRun.created_at.desc())
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    if run is None or (run_id is not None and run.id != run_id):
        raise ApiError(
            "conflict",
            "no active generation",
            status.HTTP_409_CONFLICT,
        )
    cancel_protocol = _generation_cancel_protocol(run.status)
    if cancel_protocol == "terminal_without_signal":
        await apply_cancelled_generation_locked(session, run)
        await session.commit()
        await session.refresh(run)
        try:
            await publish_event(
                project_id,
                "generation.cancelled",
                {
                    "run_id": str(run.id),
                    "message_id": (
                        str(run.assistant_message_id) if run.assistant_message_id else None
                    ),
                },
            )
        except Exception:
            pass
        return await _cancel_projection(session, project_id, current_user.id, run.id)
    if cancel_protocol == "signal_running":
        # Publish the process-independent signal before committing the status:
        # if Redis is unavailable, the request fails and the DB does not get
        # stuck forever in an unfulfillable cancel_requested state.
        await request_generation_cancel(run.id)
        run.status = "cancel_requested"
        await session.commit()
        await session.refresh(run)
    try:
        await publish_event(
            project_id,
            "generation.cancel_requested",
            {
                "run_id": str(run.id),
                "message_id": (str(run.assistant_message_id) if run.assistant_message_id else None),
            },
        )
    except Exception:
        pass
    return await _cancel_projection(session, project_id, current_user.id, run.id)


async def _cancel_projection(
    session: SessionDep, project_id: UUID, user_id: UUID, run_id: UUID,
) -> GenerationRunPublic:
    value = await project_generation_public(
        session, project_id=project_id, user_id=user_id, run_id=run_id,
    )
    if value is None:
        raise ApiError("not_found", "generation not found", status.HTTP_404_NOT_FOUND)
    return value


@router.get("/{project_id}/messages", response_model=list[MessagePublic])
async def list_messages(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    include_generation_context: bool = False,
) -> Sequence[MessagePublic]:
    project = await _ensure_owner(session, project_id, current_user.id)
    history = select(Message).where(Message.project_id == project_id).order_by(
        Message.created_at.desc(), Message.id.desc(),
    )
    rows = list(await session.scalars(history.limit(limit)))
    if (include_generation_context and project.template == "max_miniapp"
            and len(rows) == limit and any(row.chat_question for row in rows)):
        # An owner may ask many questions while a run is working or paused.
        # Keep its last real turns in reach of resume/retry after a reload.
        for role in {"user", "assistant"} - {row.role for row in rows if not row.chat_question}:
            previous = await session.scalar(history.where(
                Message.chat_question.is_(False), Message.role == role,
            ).limit(1))
            if previous is not None:
                rows.append(previous)
    rows.sort(key=lambda row: (row.created_at, row.id))
    assistant_ids = [row.id for row in rows if row.role == "assistant" and not row.chat_question]
    runs_by_message: dict[UUID, GenerationRun] = {}
    if assistant_ids:
        run_rows = await session.execute(
            select(GenerationRun)
            .where(GenerationRun.assistant_message_id.in_(assistant_ids))
            .order_by(GenerationRun.created_at.desc())
        )
        # A message should have exactly one run, but newest-wins keeps history
        # deterministic for any legacy duplicate produced before single-flight.
        for generation_run in run_rows.scalars():
            if generation_run.assistant_message_id is not None:
                runs_by_message.setdefault(generation_run.assistant_message_id, generation_run)

    payload: list[MessagePublic] = []
    from yleum_api.services.generation.outcome import compact_snapshot_outcome
    from yleum_api.services.generation_failure import (
        public_generation_failure,
        public_message_content,
    )

    for row in rows:
        message_run = runs_by_message.get(row.id)
        failure = public_generation_failure(message_run)
        content = (
            row.content if row.chat_question
            else public_message_content(row.role, row.content, has_failure=failure is not None)
        )
        if (
            row.snapshot_id is not None
            and message_run is not None
            and message_run.status == "completed"
        ):
            content = compact_snapshot_outcome(content)
        payload.append(
            MessagePublic.model_validate(row).model_copy(
                update={
                    "content": content,
                    "generation_started_at": (
                        message_run.started_at if message_run is not None else None
                    ),
                    "generation_finished_at": (
                        message_run.finished_at if message_run is not None else None
                    ),
                    "generation_status": (message_run.status if message_run is not None else None),
                    "generation_failure": failure,
                }
            )
        )
    return payload
