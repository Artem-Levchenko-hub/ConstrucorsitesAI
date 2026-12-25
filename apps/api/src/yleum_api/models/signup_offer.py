import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class SignupOffer(Base):
    __tablename__ = "signup_offers"
    __table_args__ = (
        CheckConstraint(
            "uses BETWEEN 0 AND capacity AND capacity BETWEEN 1 AND 10000", name="usage_range"
        ),
        CheckConstraint(
            "days BETWEEN 1 AND 366 AND plan IN ('pro', 'business')", name="plan_range"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    digest: Mapped[str] = mapped_column(Text, unique=True)
    suffix: Mapped[str] = mapped_column(Text)
    plan: Mapped[str] = mapped_column(Text)
    days: Mapped[int]
    capacity: Mapped[int]
    uses: Mapped[int] = mapped_column(default=0)
    disabled: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SignupClaim(Base):
    __tablename__ = "signup_claims"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    offer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("signup_offers.id"))
    subscription_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("subscriptions.id"))
