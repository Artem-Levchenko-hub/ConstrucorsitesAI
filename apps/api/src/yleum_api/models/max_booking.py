from datetime import datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class MaxBookingSolution(Base):
    __tablename__ = "max_booking_solutions"
    __table_args__ = (
        sa.UniqueConstraint("owner_id", "request_id", name="uq_booking_create_request"),
    )

    project_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("projects.id", ondelete="CASCADE"),
        primary_key=True,
    )
    owner_id: Mapped[UUID]
    request_id: Mapped[UUID]
    version: Mapped[int]
    time_zone: Mapped[str] = mapped_column(sa.Text)
    initial_name: Mapped[str] = mapped_column(sa.Text)


class MaxBookingSlot(Base):
    __tablename__ = "max_booking_slots"
    __table_args__ = (
        sa.CheckConstraint("starts_at < ends_at", name="booking_slot_interval"),
        sa.UniqueConstraint("id", "project_id", name="uq_booking_slot_identity"),
        sa.Index("ix_booking_slots_time", "project_id", "starts_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("max_booking_solutions.project_id", ondelete="CASCADE"),
    )
    service_id: Mapped[str] = mapped_column(sa.Text)
    staff_id: Mapped[UUID | None] = mapped_column(sa.ForeignKey("users.id", ondelete="SET NULL"))
    staff_name: Mapped[str] = mapped_column(sa.Text)
    starts_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(sa.DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(server_default=sa.true())


class MaxBookingAppointment(Base):
    __tablename__ = "max_booking_appointments"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["slot_id", "project_id"],
            ["max_booking_slots.id", "max_booking_slots.project_id"],
            name="fk_booking_appointment_slot",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "status IN ('confirmed', 'cancelled', 'completed')", name="booking_appointment_status"
        ),
        sa.UniqueConstraint("project_id", "actor_id", "request_id", name="uq_booking_request"),
        sa.Index("ix_booking_appointments_actor", "project_id", "actor_id", "created_at"),
        sa.Index(
            "uq_booking_active_slot",
            "slot_id",
            unique=True,
            postgresql_where=sa.text("status = 'confirmed'"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    project_id: Mapped[UUID] = mapped_column(
        sa.ForeignKey("max_booking_solutions.project_id", ondelete="CASCADE"),
    )
    slot_id: Mapped[UUID]
    actor_id: Mapped[str] = mapped_column(sa.Text)
    request_id: Mapped[UUID]
    replaces_id: Mapped[UUID | None]
    service_title: Mapped[str] = mapped_column(sa.Text)
    status: Mapped[str] = mapped_column(sa.Text)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now()
    )
