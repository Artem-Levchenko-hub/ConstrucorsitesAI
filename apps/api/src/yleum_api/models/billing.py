from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Final

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base

# Catalog versions are immutable: historical paid subscriptions and payment
# snapshots retain their original rows. Only the latest versions are public.
FREE_PLAN_V1_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000001")
FREE_PLAN_V2_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000004")
PRO_PLAN_V1_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000002")
BUSINESS_PLAN_V1_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000003")
FREE_PLAN_V3_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000005")
PRO_PLAN_V2_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000006")
BUSINESS_PLAN_V2_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000007")
FREE_PLAN_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000008")
PRO_PLAN_V3_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000009")
BUSINESS_PLAN_V3_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000010")
PRO_PLAN_V4_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000011")
PRO_PLAN_V5_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000012")

PRO_PLAN_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000013")
BUSINESS_PLAN_ID: Final = uuid.UUID("00000000-0000-4000-8000-000000000014")

# Entitlement keys the platform enforces. A numeric key set to ``null`` (or
# missing) means "no limit"; a flag key missing means "allowed".
ENTITLEMENT_LIMIT_KEYS: Final[tuple[str, ...]] = (
    "max_projects",
    "static_publish_slots",
    "always_on_slots",
    "team_seats",
)
ENTITLEMENT_FLAG_KEYS: Final[tuple[str, ...]] = ("integrations",)


def _pro_allowances() -> dict[str, int | bool]:
    return {
        "custom_domains": 0,
        "initial_generations_monthly": 2,
        "edits_monthly": 25,
        "max_projects": 3,
        "static_publish_slots": 3,
        "always_on_slots": 1,
        "team_seats": 1,
        "integrations": True,
        "preview_idle_minutes": 60,
    }


def _business_allowances() -> dict[str, int | bool]:
    return {
        "custom_domains": 0,
        "initial_generations_monthly": 5,
        "edits_monthly": 50,
        "max_projects": 10,
        "static_publish_slots": 10,
        "always_on_slots": 1,
        "team_seats": 5,
        "integrations": True,
        "preview_idle_minutes": 0,
    }


DEFAULT_BILLING_PLANS: Final[tuple[dict[str, object], ...]] = (
    {
        "id": FREE_PLAN_V1_ID,
        "code": "free",
        "version": 1,
        "name": "Free",
        "price_rub": Decimal("0.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": {
            "max_projects": 1,
            "static_publish_slots": 0,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": False,
            "preview_idle_minutes": 15,
        },
        "sort_order": 0,
        "is_active": False,
    },
    {
        "id": FREE_PLAN_V2_ID,
        "code": "free",
        "version": 2,
        "name": "Free",
        "price_rub": Decimal("0.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": {
            "max_projects": None,
            "static_publish_slots": None,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": True,
            "preview_idle_minutes": 15,
        },
        "sort_order": 0,
        "is_active": False,
    },
    {
        "id": PRO_PLAN_V1_ID,
        "code": "pro",
        "version": 1,
        "name": "Pro",
        "price_rub": Decimal("1490.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("500.0000"),
        "entitlements": {
            "max_projects": 3,
            "static_publish_slots": 3,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": True,
            "preview_idle_minutes": 60,
        },
        "sort_order": 10,
        "is_active": False,
    },
    {
        "id": BUSINESS_PLAN_V1_ID,
        "code": "business",
        "version": 1,
        "name": "Business",
        "price_rub": Decimal("4990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("1500.0000"),
        "entitlements": {
            "max_projects": 10,
            "static_publish_slots": 10,
            "always_on_slots": 1,
            "team_seats": 5,
            "integrations": True,
            "preview_idle_minutes": 0,
        },
        "sort_order": 20,
        "is_active": False,
    },
    {
        "id": FREE_PLAN_V3_ID,
        "code": "free",
        "version": 3,
        "name": "Free",
        "price_rub": Decimal("0.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": {
            "custom_domains": 0,
            "generation_messages_lifetime": 1,
            "max_projects": 1,
            "static_publish_slots": 1,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": True,
            "preview_idle_minutes": 15,
        },
        "sort_order": 0,
        "is_active": False,
    },
    {
        "id": PRO_PLAN_V2_ID,
        "code": "pro",
        "version": 2,
        "name": "Pro",
        "price_rub": Decimal("2990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("500.0000"),
        "entitlements": {
            "custom_domains": 0,
            "max_projects": 3,
            "static_publish_slots": 3,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": True,
            "preview_idle_minutes": 60,
        },
        "sort_order": 10,
        "is_active": False,
    },
    {
        "id": BUSINESS_PLAN_V2_ID,
        "code": "business",
        "version": 2,
        "name": "Business",
        "price_rub": Decimal("6990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("1500.0000"),
        "entitlements": {
            "custom_domains": 0,
            "max_projects": 10,
            "static_publish_slots": 10,
            "always_on_slots": 1,
            "team_seats": 5,
            "integrations": True,
            "preview_idle_minutes": 0,
        },
        "sort_order": 20,
        "is_active": False,
    },
    {
        "id": FREE_PLAN_ID,
        "code": "free",
        "version": 4,
        "name": "Free",
        "price_rub": Decimal("0.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": {
            "custom_domains": 0,
            "initial_generations_lifetime": 1,
            "edits_lifetime": 1,
            "max_projects": 1,
            "static_publish_slots": 1,
            "always_on_slots": 0,
            "team_seats": 1,
            "integrations": True,
            "preview_idle_minutes": 15,
        },
        "sort_order": 0,
        "is_active": True,
    },
    {
        "id": PRO_PLAN_V3_ID,
        "code": "pro",
        "version": 3,
        "name": "Pro",
        "price_rub": Decimal("1.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _pro_allowances(),
        "sort_order": 10,
        "is_active": False,
    },
    {
        "id": PRO_PLAN_V4_ID,
        "code": "pro",
        "version": 4,
        "name": "Pro",
        "price_rub": Decimal("2990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _pro_allowances(),
        "sort_order": 10,
        "is_active": False,
    },
    {
        "id": PRO_PLAN_V5_ID,
        "code": "pro",
        "version": 5,
        "name": "Pro",
        "price_rub": Decimal("1.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _pro_allowances(),
        "sort_order": 10,
        "is_active": False,
    },
    {
        "id": BUSINESS_PLAN_V3_ID,
        "code": "business",
        "version": 3,
        "name": "Business",
        "price_rub": Decimal("6990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _business_allowances(),
        "sort_order": 20,
        "is_active": False,
    },
    {
        "id": PRO_PLAN_ID,
        "code": "pro",
        "version": 6,
        "name": "Pro",
        "price_rub": Decimal("999.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _pro_allowances(),
        "sort_order": 10,
        "is_active": True,
    },
    {
        "id": BUSINESS_PLAN_ID,
        "code": "business",
        "version": 4,
        "name": "Business",
        "price_rub": Decimal("3990.00"),
        "billing_interval": "month",
        "included_credit_rub": Decimal("0.0000"),
        "entitlements": _business_allowances(),
        "sort_order": 20,
        "is_active": True,
    },
)


class BillingAccount(Base):
    """Canonical owner of a wallet, ledger and subscription.

    Every account is personal: one user owns one wallet, one ledger and one
    subscription. The platform no longer collects business identities, so the
    former shared business scope is gone.
    """

    __tablename__ = "billing_accounts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    scope: Mapped[str] = mapped_column(
        Text, nullable=False, default="personal", server_default="personal"
    )
    personal_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    currency: Mapped[str] = mapped_column(
        Text, nullable=False, default="RUB", server_default="RUB"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("scope = 'personal'", name="ck_billing_accounts_scope"),
        CheckConstraint(
            "scope = 'personal' AND personal_user_id IS NOT NULL",
            name="ck_billing_accounts_owner",
        ),
        CheckConstraint("currency = 'RUB'", name="ck_billing_accounts_currency"),
        Index(
            "uq_billing_accounts_personal_user",
            "personal_user_id",
            unique=True,
            postgresql_where=text("personal_user_id IS NOT NULL"),
        ),
    )


class BillingPlan(Base):
    """Immutable commercial terms.

    A price or entitlement change creates a new ``(code, version)`` row.
    Existing subscriptions keep pointing at the revision they bought.
    """

    __tablename__ = "billing_plans"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price_rub: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    billing_interval: Mapped[str] = mapped_column(Text, nullable=False, default="month")
    included_credit_rub: Mapped[Decimal] = mapped_column(
        Numeric(12, 4), nullable=False, default=Decimal("0")
    )
    entitlements: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}"
    )
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint("price_rub >= 0", name="ck_billing_plans_price_non_negative"),
        CheckConstraint(
            "included_credit_rub >= 0",
            name="ck_billing_plans_credit_non_negative",
        ),
        CheckConstraint(
            "billing_interval IN ('month')",
            name="ck_billing_plans_interval",
        ),
        UniqueConstraint("code", "version", name="uq_billing_plans_code_version"),
        Index(
            "uq_billing_plans_active_code",
            "code",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )


class BillingPaymentMethod(Base):
    """Provider token for a payment method; raw card data never enters Yleum."""

    __tablename__ = "billing_payment_methods"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    billing_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("billing_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(
        Text, nullable=False, default="yookassa", server_default="yookassa"
    )
    provider_payment_method_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="active", server_default="active"
    )
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    last4: Mapped[str | None] = mapped_column(Text, nullable=True)
    consent_version: Mapped[str] = mapped_column(Text, nullable=False)
    consented_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'revoked', 'expired')",
            name="ck_billing_payment_methods_status",
        ),
        UniqueConstraint(
            "provider",
            "provider_payment_method_id",
            name="uq_billing_payment_methods_provider_id",
        ),
        Index(
            "ix_billing_payment_methods_account_status",
            "billing_account_id",
            "status",
        ),
        Index("ix_billing_payment_methods_user_status", "user_id", "status"),
    )


class Subscription(Base):
    """Subscription state machine.

    A paid plan starts as ``pending_payment`` and becomes live only in the same
    database transaction that applies the verified provider payment. Renewal
    remains opt-in and is implemented separately from the first purchase.
    """

    __tablename__ = "subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    billing_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("billing_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("billing_plans.id", ondelete="RESTRICT"), nullable=False
    )
    payment_method_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("billing_payment_methods.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="active", server_default="active"
    )
    auto_renew: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    current_period_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    current_period_end: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_charge_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    grace_period_ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    renewal_consent_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    renewal_consented_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    canceled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending_payment', 'trialing', 'active', 'past_due', "
            "'paused', 'canceled', 'expired')",
            name="ck_subscriptions_status",
        ),
        CheckConstraint(
            "current_period_end IS NULL OR current_period_start IS NULL "
            "OR current_period_end > current_period_start",
            name="ck_subscriptions_period_order",
        ),
        Index(
            "uq_subscriptions_account_live",
            "billing_account_id",
            unique=True,
            postgresql_where=text(
                "status IN ('trialing', 'active', 'past_due', 'paused')"
            ),
        ),
        Index("ix_subscriptions_plan_status", "plan_id", "status"),
        Index("ix_subscriptions_next_charge", "next_charge_at", "status"),
    )
