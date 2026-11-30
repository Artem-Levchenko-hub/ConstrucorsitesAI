from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Select, and_, exists, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from yleum_api.core.errors import ApiError
from yleum_api.models.max_booking import MaxBookingAppointment, MaxBookingSlot, MaxBookingSolution
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.max_staff import MaxStaffMember
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.schemas.max_booking import (
    AddBookingSlot,
    BookingAgenda,
    BookingAppointmentPublic,
    BookingDesk,
    BookingServicePublic,
    BookingSlotPublic,
    BookingSpecialist,
    BookingStatus,
    ChooseBookingSlot,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_staff_team import BOOKING_PERMISSION


def validate_time_zone(name: str) -> str:
    try:
        return ZoneInfo(name).key
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ApiError("invalid_request", "Выберите часовой пояс из списка", 422) from exc


async def solution(
    session: AsyncSession, project_id: UUID, *, locked: bool = False
) -> MaxBookingSolution:
    query = (
        select(MaxBookingSolution)
        .join(Project, Project.id == MaxBookingSolution.project_id)
        .where(
            MaxBookingSolution.project_id == project_id,
            MaxBookingSolution.owner_id == Project.owner_id,
            Project.template == "max_miniapp",
        )
    )
    if locked:
        # Staff grants use the Project lock as their write boundary.
        await session.execute(select(Project.id).where(Project.id == project_id).with_for_update())
        query = query.with_for_update(of=MaxBookingSolution)
    record = await session.scalar(query)
    if record is None:
        raise ApiError("not_found", "Онлайн-запись не найдена", 404)
    return record


async def staff_member(
    session: AsyncSession,
    record: MaxBookingSolution,
    user_id: UUID,
) -> MaxStaffMember | None:
    return (
        await session.scalars(
            select(MaxStaffMember).where(
                MaxStaffMember.project_id == record.project_id,
                MaxStaffMember.owner_id == record.owner_id,
                MaxStaffMember.user_id == user_id,
                MaxStaffMember.permissions.bitwise_and(BOOKING_PERMISSION) == BOOKING_PERMISSION,
            )
        )
    ).one_or_none()


async def desk_role(
    session: AsyncSession,
    record: MaxBookingSolution,
    user: User,
) -> Literal["owner", "specialist"]:
    if record.owner_id == user.id:
        return "owner"
    if (
        user.status == "active"
        and not user.is_anon
        and user.email_verified_at is not None
        and await staff_member(session, record, user.id) is not None
    ):
        return "specialist"
    raise ApiError("not_found", "Онлайн-запись не найдена", 404)


async def catalog(
    session: AsyncSession, record: MaxBookingSolution
) -> tuple[str, list[BookingServicePublic]]:
    config = await session.get(MaxProjectConfig, record.project_id)
    if config is None or config.owner_id != record.owner_id:
        raise ApiError("unavailable", "Каталог услуг временно недоступен", 503)
    payload = MaxProjectConfigPayload.model_validate(config.config)
    return payload.app_name, [
        BookingServicePublic(
            id=item.id, title=item.title, price=item.price, description=item.description
        )
        for item in payload.content
        if item.active and item.availability != "out_of_stock"
    ]


def slot_public(slot: MaxBookingSlot) -> BookingSlotPublic:
    return BookingSlotPublic.model_validate(slot, from_attributes=True)


def appointment_public(
    record: MaxBookingAppointment, slot: MaxBookingSlot
) -> BookingAppointmentPublic:
    return BookingAppointmentPublic(
        id=record.id,
        slot=slot_public(slot),
        service_title=record.service_title,
        status=cast(BookingStatus, record.status),
    )


def specialist_allowed(record: MaxBookingSolution) -> ColumnElement[bool]:
    # A revoked or deleted specialist's historical visits remain in the owner desk.
    return (MaxBookingSlot.staff_id == record.owner_id) | exists(
        select(MaxStaffMember.user_id).where(
            MaxStaffMember.project_id == record.project_id,
            MaxStaffMember.owner_id == record.owner_id,
            MaxStaffMember.user_id == MaxBookingSlot.staff_id,
            MaxStaffMember.permissions.bitwise_and(BOOKING_PERMISSION) == BOOKING_PERMISSION,
        )
    )


def upcoming(record: MaxBookingSolution) -> tuple[ColumnElement[bool], ...]:
    return (
        MaxBookingSlot.project_id == record.project_id,
        MaxBookingSlot.active.is_(True),
        MaxBookingSlot.starts_at > datetime.now(UTC),
        specialist_allowed(record),
    )


def appointment_query(
    record: MaxBookingSolution,
) -> Select[tuple[MaxBookingAppointment, MaxBookingSlot]]:
    return (
        select(MaxBookingAppointment, MaxBookingSlot)
        .join(
            MaxBookingSlot,
            and_(
                MaxBookingSlot.id == MaxBookingAppointment.slot_id,
                MaxBookingSlot.project_id == MaxBookingAppointment.project_id,
            ),
        )
        .where(MaxBookingAppointment.project_id == record.project_id)
    )


async def customer_agenda(
    session: AsyncSession, record: MaxBookingSolution, actor_id: str
) -> BookingAgenda:
    title, services = await catalog(session, record)
    reserved = exists(
        select(MaxBookingAppointment.id).where(
            MaxBookingAppointment.project_id == record.project_id,
            MaxBookingAppointment.slot_id == MaxBookingSlot.id,
            MaxBookingAppointment.status == "confirmed",
        )
    )
    slots = await session.scalars(
        select(MaxBookingSlot)
        .where(
            *upcoming(record),
            MaxBookingSlot.service_id.in_([service.id for service in services]),
            ~reserved,
        )
        .order_by(MaxBookingSlot.starts_at, MaxBookingSlot.id)
        .limit(200)
    )
    visits = await session.execute(
        appointment_query(record)
        .where(
            MaxBookingAppointment.actor_id == actor_id,
        )
        .order_by(MaxBookingSlot.starts_at.desc())
        .limit(100)
    )
    return BookingAgenda(
        title=title,
        time_zone=record.time_zone,
        services=services,
        slots=[slot_public(slot) for slot in slots],
        appointments=[appointment_public(visit, slot) for visit, slot in visits],
    )


async def desk_agenda(session: AsyncSession, record: MaxBookingSolution, user: User) -> BookingDesk:
    role = await desk_role(session, record, user)
    title, services = await catalog(session, record)
    staff_query = (
        select(MaxStaffMember)
        .where(
            MaxStaffMember.project_id == record.project_id,
            MaxStaffMember.owner_id == record.owner_id,
            MaxStaffMember.permissions.bitwise_and(BOOKING_PERMISSION) == BOOKING_PERMISSION,
        )
        .order_by(MaxStaffMember.name, MaxStaffMember.user_id)
    )
    slot_query = select(MaxBookingSlot).where(*upcoming(record))
    visits_query = appointment_query(record)
    specialists = []
    if role == "owner":
        specialists = [BookingSpecialist(id=user.id, name="Владелец")]
        specialists.extend(
            BookingSpecialist(id=member.user_id, name=member.name)
            for member in await session.scalars(staff_query)
        )
    else:
        slot_query = slot_query.where(MaxBookingSlot.staff_id == user.id)
        visits_query = visits_query.where(MaxBookingSlot.staff_id == user.id)
    slots = await session.scalars(
        slot_query.order_by(MaxBookingSlot.starts_at, MaxBookingSlot.id).limit(200)
    )
    visits = await session.execute(
        visits_query.order_by(MaxBookingSlot.starts_at.desc()).limit(100)
    )
    return BookingDesk(
        title=title,
        time_zone=record.time_zone,
        services=services,
        role=role,
        specialists=specialists,
        server_time=datetime.now(UTC),
        slots=[slot_public(slot) for slot in slots],
        appointments=[appointment_public(visit, slot) for visit, slot in visits],
    )


async def add_slot(
    session: AsyncSession,
    record: MaxBookingSolution,
    user: User,
    payload: AddBookingSlot,
) -> BookingSlotPublic:
    if record.owner_id != user.id:
        raise ApiError("forbidden", "Расписание изменяет владелец", 403)
    starts_at = local_slot_start(payload.local_start, record.time_zone)
    ends_at = starts_at + timedelta(minutes=payload.duration_minutes)
    now = datetime.now(UTC)
    if not now < starts_at <= now + timedelta(days=180):
        raise ApiError("invalid_request", "Выберите время в ближайшие 180 дней", 422)
    _, services = await catalog(session, record)
    if payload.service_id not in {item.id for item in services}:
        raise ApiError("invalid_request", "Выберите доступную услугу из каталога", 422)
    member = await staff_member(session, record, payload.staff_id)
    if payload.staff_id != record.owner_id and member is None:
        raise ApiError("invalid_request", "У специалиста должен быть доступ к записям", 422)
    existing = await session.scalar(
        select(MaxBookingSlot).where(
            MaxBookingSlot.project_id == record.project_id,
            MaxBookingSlot.staff_id == payload.staff_id,
            MaxBookingSlot.active.is_(True),
            MaxBookingSlot.starts_at < ends_at,
            MaxBookingSlot.ends_at > starts_at,
        )
    )
    if existing is not None:
        if (existing.service_id, existing.starts_at, existing.ends_at) == (
            payload.service_id,
            starts_at,
            ends_at,
        ):
            return slot_public(existing)
        raise ApiError("conflict", "У специалиста уже есть окно на это время", 409)
    slot = MaxBookingSlot(
        project_id=record.project_id,
        service_id=payload.service_id,
        staff_id=payload.staff_id,
        staff_name=member.name if member is not None else "Владелец",
        starts_at=starts_at,
        ends_at=ends_at,
    )
    session.add(slot)
    await session.flush()
    return slot_public(slot)


def local_slot_start(value: str, time_zone: str) -> datetime:
    try:
        local = datetime.fromisoformat(value)
        zone = ZoneInfo(time_zone)
        times = {local.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)}
        matches = [
            instant for instant in times if instant.astimezone(zone).replace(tzinfo=None) == local
        ]
        if len(matches) == 1:
            return matches[0]
    except ValueError:
        pass
    raise ApiError("invalid_request", "Выберите однозначное местное время", 422)


async def close_slot(
    session: AsyncSession, record: MaxBookingSolution, user: User, slot_id: UUID
) -> None:
    if record.owner_id != user.id:
        raise ApiError("forbidden", "Расписание изменяет владелец", 403)
    slot = await session.scalar(
        select(MaxBookingSlot).where(
            MaxBookingSlot.project_id == record.project_id,
            MaxBookingSlot.id == slot_id,
        )
    )
    if slot is None:
        raise ApiError("not_found", "Окно не найдено", 404)
    if await confirmed_visit(session, record, slot_id) is not None:
        raise ApiError("conflict", "Сначала отмените запись клиента", 409)
    slot.active = False


async def confirmed_visit(
    session: AsyncSession, record: MaxBookingSolution, slot_id: UUID
) -> UUID | None:
    return (
        await session.scalars(
            select(MaxBookingAppointment.id).where(
                MaxBookingAppointment.project_id == record.project_id,
                MaxBookingAppointment.slot_id == slot_id,
                MaxBookingAppointment.status == "confirmed",
            )
        )
    ).one_or_none()


async def reserve(
    session: AsyncSession,
    record: MaxBookingSolution,
    actor_id: str,
    payload: ChooseBookingSlot,
    *,
    replace_id: UUID | None = None,
) -> BookingAppointmentPublic:
    # The solution lock is held by the caller for all writes. Guarded intervals
    # and idempotency remain consistent across API replicas and timeouts.
    query = appointment_query(record).where(MaxBookingAppointment.actor_id == actor_id)
    existing = (
        await session.execute(
            query.where(
                MaxBookingAppointment.request_id == payload.request_id,
            )
        )
    ).one_or_none()
    if existing is not None:
        visit, slot = existing
        if slot.id != payload.slot_id or visit.replaces_id != replace_id:
            raise ApiError("conflict", "Этот запрос уже использован для другого времени", 409)
        return appointment_public(visit, slot)
    slot = await session.scalar(
        select(MaxBookingSlot).where(*upcoming(record), MaxBookingSlot.id == payload.slot_id)
    )
    if slot is None:
        raise ApiError("conflict", "Это время уже недоступно. Выберите другое", 409)
    _, services = await catalog(session, record)
    service = next((item for item in services if item.id == slot.service_id), None)
    busy = await confirmed_visit(session, record, slot.id)
    if service is None or busy is not None:
        raise ApiError("conflict", "Это время уже недоступно. Выберите другое", 409)
    if replace_id is not None:
        former = (
            await session.execute(query.where(MaxBookingAppointment.id == replace_id))
        ).one_or_none()
        if former is None:
            raise ApiError("not_found", "Запись не найдена", 404)
        old, source_slot = former
        if (
            old.status != "confirmed"
            or source_slot.starts_at <= datetime.now(UTC)
            or source_slot.service_id != slot.service_id
        ):
            raise ApiError("conflict", "Эту запись уже нельзя перенести", 409)
        old.status = "cancelled"
    visit = MaxBookingAppointment(
        project_id=record.project_id,
        slot_id=slot.id,
        actor_id=actor_id,
        request_id=payload.request_id,
        service_title=service.title,
        status="confirmed",
        replaces_id=replace_id,
    )
    session.add(visit)
    await session.flush()
    return appointment_public(visit, slot)


async def change_status(
    session: AsyncSession,
    record: MaxBookingSolution,
    visit_id: UUID,
    target: Literal["cancelled", "completed"],
    *,
    actor_id: str | None = None,
    user: User | None = None,
) -> BookingAppointmentPublic:
    query = appointment_query(record).where(MaxBookingAppointment.id == visit_id)
    if user is not None:
        if await desk_role(session, record, user) == "specialist":
            query = query.where(MaxBookingSlot.staff_id == user.id)
    elif actor_id is not None and target == "cancelled":
        query = query.where(MaxBookingAppointment.actor_id == actor_id)
    else:
        raise ApiError("forbidden", "Действие недоступно", 403)
    row = (await session.execute(query)).one_or_none()
    if row is None:
        raise ApiError("not_found", "Запись не найдена", 404)
    visit, slot = row
    if visit.status != target:
        now = datetime.now(UTC)
        if (
            visit.status != "confirmed"
            or (target == "completed" and slot.starts_at > now)
            or (actor_id is not None and slot.starts_at <= now)
        ):
            raise ApiError("conflict", "Действие для этой записи недоступно", 409)
        visit.status = target
    return appointment_public(visit, slot)
