from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, text

from yleum_api.core.config import get_settings
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.models.max_booking import MaxBookingSolution
from yleum_api.models.message import Message
from yleum_api.models.project import Project
from yleum_api.routers.integration_runtime import _runtime_context
from yleum_api.routers.projects import attach_first_snapshot, prepare_new_project
from yleum_api.schemas.max_booking import (
    AddBookingSlot,
    BookingAgenda,
    BookingAppointmentPublic,
    BookingDesk,
    BookingSlotPublic,
    CancelBooking,
    ChooseBookingSlot,
    InstallBookingTemplate,
    MoveBookingSlot,
)
from yleum_api.schemas.max_management import ManagementModule
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.schemas.project import ProjectCreate, ProjectPublic
from yleum_api.services import max_booking as booking
from yleum_api.services.generation_billing import admit_policy
from yleum_api.services.generation_runs import (
    GenerationDispatch,
    reserve_generation_run,
    store_generation_dispatch,
)
from yleum_api.services.max_access import require_max_studio_access
from yleum_api.services.max_booking_identity import INSTALL_MARKER, INSTALL_MODE, INSTALL_PROMPT
from yleum_api.services.project_versions import ensure_generation_version

router = APIRouter(tags=["max-booking-template"])
DESK = "/api/projects/{project_id}/max/booking"
CLIENT = "/api/runtime/projects/{project_id}/booking"


async def booking_actor(session: SessionDep, project_id: UUID, request: Request) -> str:
    actor = await _runtime_context(session, project_id, "", request)
    if not actor.same_origin:
        raise ApiError("forbidden", "Откройте онлайн-запись в MAX", 403)
    return str(actor.max_user_id)


@router.post("/api/max/templates/booking", response_model=ProjectPublic, status_code=201)
async def create_booking_project(
    payload: InstallBookingTemplate,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> Project:
    await require_max_studio_access(session, current_user)
    zone = booking.validate_time_zone(payload.time_zone)
    # Serialize retries before either process initializes a repository.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": f"booking:{current_user.id}:{payload.request_id}",
        },
    )
    found = (
        await session.execute(
            select(Project, MaxBookingSolution)
            .join(
                MaxBookingSolution,
                MaxBookingSolution.project_id == Project.id,
            )
            .where(
                Project.owner_id == current_user.id,
                MaxBookingSolution.owner_id == current_user.id,
                MaxBookingSolution.request_id == payload.request_id,
            )
        )
    ).one_or_none()
    if found is not None:
        project, record = found._t
        if record.time_zone != zone or record.initial_name != payload.name:
            raise ApiError(
                "idempotency_conflict", "Для другого приложения начните новую установку", 409
            )
        return project

    settings = get_settings()
    if not settings.use_generation_worker or not settings.use_max_finalization_coordinator:
        raise ApiError("unavailable", "Установка шаблона сейчас недоступна. Попробуйте позже", 503)
    from yleum_api.services.generation_deployment_drain import require_generation_admission

    await require_generation_admission(session)
    config = MaxProjectConfigPayload.default_for(payload.name).model_copy(
        update={
            "app_type": "booking",
            "summary": "Выбор услуги и свободного времени для визита.",
            "primary_action": "Выбрать время и подтвердить запись",
            "management_modules": [ManagementModule.catalog, ManagementModule.bookings],
        }
    )
    project, sha = await prepare_new_project(
        ProjectCreate(name=payload.name, max_config=config),
        session,
        current_user,
    )
    snapshot = await attach_first_snapshot(session, project, sha)
    session.add(
        MaxBookingSolution(
            project_id=project.id,
            owner_id=current_user.id,
            request_id=payload.request_id,
            version=1,
            time_zone=zone,
            initial_name=payload.name,
        )
    )
    run, _replayed = await reserve_generation_run(
        session,
        project_id=project.id,
        user_id=current_user.id,
        idempotency_key=INSTALL_MODE,
        prompt=INSTALL_PROMPT,
    )
    request_message = Message(project_id=project.id, role="user", content=INSTALL_PROMPT)
    reply = Message(project_id=project.id, role="assistant", content="", model_id=INSTALL_MODE)
    session.add_all((request_message, reply))
    await session.flush()
    run.user_message_id = request_message.id
    run.assistant_message_id = reply.id
    run.response_mode = "build"
    run.execution_backend = "worker"
    run.agent_state = {**run.agent_state, INSTALL_MARKER: True}
    store_generation_dispatch(
        run,
        GenerationDispatch(
            schema_version=1,
            project_id=project.id,
            user_id=current_user.id,
            user_message_id=request_message.id,
            assistant_message_id=reply.id,
            current_snapshot_id=snapshot.id,
            prompt_text=INSTALL_PROMPT,
            model_id=INSTALL_MODE,
            force_model=None,
            is_free=True,
            orchestrate=True,
            selected_elements=None,
        ),
    )
    await admit_policy(session, run.id, is_free=True)
    await ensure_generation_version(session, run, project)
    await session.commit()
    await session.refresh(project)
    return project


@router.get(DESK)
async def get_desk(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
    response: Response,
) -> BookingDesk:
    response.headers["Cache-Control"] = "private, no-store"
    return await booking.desk_agenda(
        session, await booking.solution(session, project_id), current_user
    )


@router.post(DESK + "/slots")
async def add_slot(
    project_id: UUID,
    payload: AddBookingSlot,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> BookingSlotPublic:
    record = await booking.solution(session, project_id, locked=True)
    result = await booking.add_slot(session, record, current_user, payload)
    await session.commit()
    return result


@router.post(DESK + "/appointments/{visit_id}/{target}")
async def update_appointment(
    project_id: UUID,
    visit_id: UUID,
    target: Literal["cancelled", "completed"],
    session: SessionDep,
    current_user: CurrentUserDep,
) -> BookingAppointmentPublic:
    record = await booking.solution(session, project_id, locked=True)
    result = await booking.change_status(session, record, visit_id, target, user=current_user)
    await session.commit()
    return result


@router.delete(DESK + "/slots/{slot_id}", status_code=204)
async def close_slot(
    project_id: UUID,
    slot_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> Response:
    record = await booking.solution(session, project_id, locked=True)
    await booking.close_slot(session, record, current_user, slot_id)
    await session.commit()
    return Response(status_code=204)


@router.post(CLIENT)
async def get_agenda(
    project_id: UUID,
    session: SessionDep,
    request: Request,
    response: Response,
) -> BookingAgenda:
    actor = await booking_actor(session, project_id, request)
    response.headers["Cache-Control"] = "private, no-store"
    return await booking.customer_agenda(
        session, await booking.solution(session, project_id), actor
    )


@router.post(CLIENT + "/appointments")
async def create_appointment(
    project_id: UUID,
    payload: ChooseBookingSlot,
    session: SessionDep,
    request: Request,
) -> BookingAppointmentPublic:
    actor = await booking_actor(session, project_id, request)
    record = await booking.solution(session, project_id, locked=True)
    result = await booking.reserve(session, record, actor, payload)
    await session.commit()
    return result


@router.post(CLIENT + "/appointments/move")
async def move_appointment(
    project_id: UUID,
    payload: MoveBookingSlot,
    session: SessionDep,
    request: Request,
) -> BookingAppointmentPublic:
    actor = await booking_actor(session, project_id, request)
    record = await booking.solution(session, project_id, locked=True)
    result = await booking.reserve(session, record, actor, payload, replace_id=payload.visit_id)
    await session.commit()
    return result


@router.post(CLIENT + "/appointments/cancel")
async def cancel_appointment(
    project_id: UUID,
    payload: CancelBooking,
    session: SessionDep,
    request: Request,
) -> BookingAppointmentPublic:
    actor = await booking_actor(session, project_id, request)
    record = await booking.solution(session, project_id, locked=True)
    result = await booking.change_status(
        session,
        record,
        payload.visit_id,
        "cancelled",
        actor_id=actor,
    )
    await session.commit()
    return result
