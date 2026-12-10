"""Product-level metrics are deliberately unrelated to identities and project records."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, Identity, Index, String, func
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class ProductMetricEvent(Base):
    __tablename__ = "product_metric_events"
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), unique=True)
    session_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    route: Mapped[str] = mapped_column(String(24))
    action: Mapped[str] = mapped_column(String(8))
    target: Mapped[str] = mapped_column(String(32))
    __table_args__ = (
        Index("ix_product_metric_received", "received_at"),
        CheckConstraint("action IN ('view','click')", name="action"),
    )


class ProductRegistrationDay(Base):
    __tablename__ = "product_registration_days"
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(String(16), primary_key=True)
    count: Mapped[int] = mapped_column(BigInteger)
    __table_args__ = (
        CheckConstraint("source IN ('email','vk','yandex','guest_upgrade')", name="source"),
        CheckConstraint("count > 0", name="positive"),
    )


class ProductMetricEpoch(Base):
    __tablename__ = "product_metric_epoch"
    singleton: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (CheckConstraint("singleton = 1", name="singleton"),)
