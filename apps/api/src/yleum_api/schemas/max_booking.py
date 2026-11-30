from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

BookingStatus = Literal["confirmed", "cancelled", "completed"]
ServiceId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class BookingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InstallBookingTemplate(BookingInput):
    name: str = Field(min_length=2, max_length=100)
    time_zone: str = Field(default="Europe/Moscow", min_length=3, max_length=64)
    request_id: UUID

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class AddBookingSlot(BookingInput):
    service_id: ServiceId
    staff_id: UUID
    local_start: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")]
    duration_minutes: Annotated[int, Field(strict=True, ge=15, le=480)]


class ChooseBookingSlot(BookingInput):
    slot_id: UUID
    request_id: UUID


class MoveBookingSlot(ChooseBookingSlot):
    visit_id: UUID


class CancelBooking(BookingInput):
    visit_id: UUID


class BookingSlotPublic(BaseModel):
    id: UUID
    service_id: str
    staff_name: str
    starts_at: datetime
    ends_at: datetime


class BookingAppointmentPublic(BaseModel):
    id: UUID
    slot: BookingSlotPublic
    service_title: str
    status: BookingStatus


class BookingServicePublic(BaseModel):
    id: str
    title: str
    description: str
    price: str


class BookingAgenda(BaseModel):
    title: str
    time_zone: str
    services: list[BookingServicePublic]
    slots: list[BookingSlotPublic]
    appointments: list[BookingAppointmentPublic]


class BookingSpecialist(BaseModel):
    id: UUID
    name: str


class BookingDesk(BookingAgenda):
    role: Literal["owner", "specialist"]
    specialists: list[BookingSpecialist]
    server_time: datetime
