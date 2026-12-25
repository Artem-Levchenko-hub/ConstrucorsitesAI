"""A code binds only at signup. Proof of phone consumes it in the same transaction."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.admin_audit import AdminAuditEvent
from yleum_api.models.billing import (
    BUSINESS_PLAN_ID,
    FREE_PLAN_ID,
    PRO_PLAN_ID,
    BillingAccount,
    BillingPlan,
    Subscription,
)
from yleum_api.models.signup_offer import SignupClaim, SignupOffer


class OfferRequest(BaseModel):
    plan: Literal["pro", "business"] = "business"
    days: int = Field(default=30, ge=1, le=366)
    capacity: int = Field(default=1, ge=1, le=10000)
    valid_days: int = Field(default=30, ge=1, le=366)


class OfferView(BaseModel, from_attributes=True):
    id: UUID
    suffix: str
    plan: str
    days: int
    capacity: int
    uses: int
    expires_at: datetime
    disabled: bool


class IssuedOffer(BaseModel):
    offer: OfferView
    code: str


def digest(code: str) -> str:
    return hashlib.sha256(code.strip().upper().replace("-", "").encode()).hexdigest()


def available(row: SignupOffer, now: datetime) -> bool:
    return not row.disabled and row.uses < row.capacity and row.expires_at > now


def audit(db: AsyncSession, admin: UUID, row: SignupOffer, action: str) -> None:
    db.add(
        AdminAuditEvent(
            actor_user_id=admin,
            target_user_id=admin,
            action=action,
            details=OfferView.model_validate(row).model_dump(mode="json"),
        )
    )


async def issue(db: AsyncSession, admin: UUID, config: OfferRequest) -> IssuedOffer:
    code = "-".join(secrets.token_hex(3).upper() for _ in range(4))
    row = SignupOffer(
        digest=digest(code),
        suffix=code[-4:],
        plan=config.plan,
        days=config.days,
        capacity=config.capacity,
        expires_at=datetime.now(UTC) + timedelta(days=config.valid_days),
    )
    db.add(row)
    await db.flush()
    audit(db, admin, row, "signup_offer_issued")
    return IssuedOffer(offer=OfferView.model_validate(row), code=code)


async def attach(db: AsyncSession, user_id: UUID, code: str) -> None:
    row = await db.scalar(select(SignupOffer).where(SignupOffer.digest == digest(code)))
    if not row or not available(row, datetime.now(UTC)):
        raise ApiError("promo_unavailable", "Проверьте промокод или уберите его.")
    db.add(SignupClaim(user_id=user_id, offer_id=row.id))


async def activate(db: AsyncSession, user_id: UUID) -> bool | None:
    # Caller holds the verified user's row lock. Lock the shared code before
    # consuming the final use, including when two distinct phones race.
    claim = await db.get(SignupClaim, user_id)
    if not claim or claim.subscription_id:
        return None
    row = await db.get(SignupOffer, claim.offer_id, with_for_update=True, populate_existing=True)
    now = datetime.now(UTC)
    if not row or not available(row, now):
        return False
    plan_id = BUSINESS_PLAN_ID if row.plan == "business" else PRO_PLAN_ID
    plan = await db.get(BillingPlan, plan_id)
    if not plan or not plan.is_active:
        return False
    account = await db.scalar(
        select(BillingAccount)
        .where(BillingAccount.personal_user_id == user_id, BillingAccount.scope == "personal")
        .with_for_update()
    )
    if not account:
        return False
    active = (
        await db.scalars(
            select(Subscription)
            .where(
                Subscription.billing_account_id == account.id,
                Subscription.status.in_(
                    ("active", "trialing", "paused", "past_due", "pending_payment")
                ),
            )
            .with_for_update()
        )
    ).all()
    if len(active) != 1:
        return False
    old = active[0]
    if (
        old.status != "active"
        or old.plan_id != FREE_PLAN_ID
        or old.user_id != user_id
        or old.auto_renew
        or old.payment_method_id
        or old.next_charge_at
    ):
        return False
    old.status = "expired"
    old.ended_at = now
    await db.flush()
    benefit = Subscription(
        user_id=user_id,
        billing_account_id=account.id,
        plan_id=plan_id,
        status="active",
        current_period_start=now,
        current_period_end=now + timedelta(days=row.days),
        auto_renew=False,
    )
    db.add(benefit)
    await db.flush()
    claim.subscription_id = benefit.id
    row.uses += 1
    return True
