"""Apply a verified provider payment state to our ledger — one place for the
webhook, the manual reconcile endpoint and the background reconciliation.

A wallet top-up credits the wallet exactly once (`external_ref` guards the
ledger); a subscription payment is handed to `subscription_lifecycle`, which
activates or renews the plan in the same transaction. Nothing here commits:
the caller owns the transaction boundary.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.models.account import Payment
from yleum_api.models.billing import Subscription
from yleum_api.models.wallet import Wallet
from yleum_api.models.wallet_charge import WalletCharge
from yleum_api.services import yookassa
from yleum_api.services.billing_offers import consume_payment_offer
from yleum_api.services.payment_submission import (
    PaymentSubmissionNeedsReview,
    bind_provider_payment,
    has_submission,
    release_initial_dispatch,
    require_manual_review,
    send_saved_payment,
    verify_provider_payment,
)
from yleum_api.services.subscription_lifecycle import (
    apply_subscription_provider_state,
    provider_status,
)

log = structlog.get_logger(__name__)

OPEN_PAYMENT_STATUSES: tuple[str, ...] = ("pending", "waiting_for_capture")
# Only orders a person started in the cabinet are swept here; renewal charges
# stay with the subscription lifecycle, which owns their retry schedule.
RECONCILED_PURPOSES: tuple[str, ...] = ("wallet_topup", "subscription_initial", "payment_test")
_RECONCILE_BATCH = 50


async def cancel_pending_subscription(session: AsyncSession, payment: Payment) -> None:
    """A failed or cancelled first payment closes the plan that waited for it."""
    if payment.purpose != "subscription_initial" or payment.subscription_id is None:
        return
    subscription = await session.get(Subscription, payment.subscription_id)
    if subscription is None or subscription.status != "pending_payment":
        return
    now = datetime.now(UTC)
    subscription.status = "canceled"
    subscription.canceled_at = now
    subscription.ended_at = now


async def apply_provider_state(
    session: AsyncSession,
    payment: Payment,
    provider: dict[str, Any],
) -> str:
    """Move `payment` to the state the provider reports; returns that state."""
    verify_provider_payment(payment, provider)
    if payment.status in {"succeeded", "refunded"}:
        return payment.status
    if payment.purpose in {"subscription_initial", "subscription_renewal"}:
        state = await apply_subscription_provider_state(session, payment, provider)
        if state in {"cancelled", "failed"}:
            await cancel_pending_subscription(session, payment)
        return state
    state = provider_status(provider.get("status"))
    payment.provider_payload = provider
    if state == "succeeded" and payment.status != "succeeded":
        # Status and the granted entitlement share the caller's transaction.
        # A failed grant must roll back both; never commit a partial payment.
        payment.status = "succeeded"
        payment.paid_at = datetime.now(UTC)
        if payment.purpose == "payment_test":
            from yleum_api.services.subscription_email import enqueue_payment_test_email

            await consume_payment_offer(session, payment=payment, now=payment.paid_at)
            await enqueue_payment_test_email(session, payment)
        elif payment.purpose == "wallet_topup" and payment.edit_units > 0:
            from yleum_api.services.generation_credits import grant_payment_units

            await grant_payment_units(session, payment)
        elif payment.purpose == "wallet_topup":
            wallet = (
                await session.execute(
                    select(Wallet)
                    .where(Wallet.billing_account_id == payment.billing_account_id)
                    .with_for_update()
                )
            ).scalar_one()
            wallet.balance_rub += payment.credit_rub
            session.add(
                WalletCharge(
                    billing_account_id=payment.billing_account_id,
                    user_id=payment.user_id,
                    entry_type="payment",
                    amount_rub=payment.credit_rub,
                    balance_after_rub=wallet.balance_rub,
                    external_ref=f"payment:{payment.id}",
                    description=f"Пополнение через ЮKassa ({payment.package_code})",
                )
            )
    elif state == "cancelled" and payment.status not in {"succeeded", "refunded"}:
        payment.status = "cancelled"
        payment.cancelled_at = datetime.now(UTC)
        await cancel_pending_subscription(session, payment)
    elif state == "waiting_for_capture":
        payment.status = "waiting_for_capture"
    elif state == "failed" and payment.status not in {"succeeded", "refunded"}:
        payment.status = "failed"
        await cancel_pending_subscription(session, payment)
    return state


def stale_payment_cutoffs(now: datetime) -> tuple[datetime, datetime]:
    """(re-read payments created before, abandon provider-less payments created before)."""
    settings = get_settings()
    return (
        now - timedelta(minutes=settings.billing_payment_reconcile_after_minutes),
        now - timedelta(hours=settings.billing_payment_abandon_after_hours),
    )


async def reconcile_pending_payments(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> int:
    """Close the gap a lost webhook leaves: re-read every order that stayed open
    too long and apply whatever the provider says. Returns how many changed.

    Rows are taken with `SKIP LOCKED`, so a second worker (or the webhook
    itself) never fights over the same payment. A provider outage stops the
    sweep for this cycle rather than half-applying a batch.
    """
    current = now or datetime.now(UTC)
    reread_before, _ = stale_payment_cutoffs(current)
    payment_ids = list(
        (
            await session.execute(
                select(Payment.id)
                .where(
                    Payment.status.in_(OPEN_PAYMENT_STATUSES),
                    Payment.purpose.in_(RECONCILED_PURPOSES),
                    Payment.created_at <= reread_before,
                    Payment.provider_payload["_recovery_review"].as_boolean().is_not(True),
                )
                .order_by(Payment.created_at)
                .limit(_RECONCILE_BATCH)
            )
        ).scalars()
    )
    changed = 0
    for payment_id in payment_ids:
        payment = (
            await session.execute(
                select(Payment).where(
                    Payment.id == payment_id, Payment.status.in_(OPEN_PAYMENT_STATUSES),
                ).with_for_update(skip_locked=True).execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if payment is None:
            continue
        try:
            if payment.provider_payment_id:
                provider = await yookassa.get_payment(payment.provider_payment_id)
            elif release_initial_dispatch(payment):
                # An original POST may have reached the provider before its caller stopped.
                await session.commit()
                continue
            elif has_submission(payment):
                provider = await send_saved_payment(payment, now=current)
            else:
                # Legacy ambiguous orders also must not be called failed merely
                # because we lost their response. Keep them for verified recovery.
                require_manual_review(payment)
                await session.commit()
                continue
        except PaymentSubmissionNeedsReview:
            log.error("payments.reconcile_needs_review", payment_id=str(payment.id))
            require_manual_review(payment)
            await session.commit()
            continue
        except yookassa.YooKassaUnavailable as exc:
            if exc.definitive:
                # A rejected replay does not disprove an earlier accepted POST.
                # Keep the order open, but do not starve unrelated recovery work.
                require_manual_review(payment)
                await session.commit()
                continue
            log.warning("payments.reconcile_provider_unavailable", payment_id=str(payment.id))
            await session.rollback()
            break
        metadata = provider.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("payment_id") != str(payment.id):
            log.error("payments.reconcile_metadata_mismatch", payment_id=str(payment.id))
            await session.rollback()
            break
        before = payment.status
        try:
            await apply_provider_state(session, payment, provider)
            bind_provider_payment(payment, provider)
        except ApiError as exc:
            log.error("payments.reconcile_rejected", payment_id=str(payment.id), reason=exc.message)
            await session.rollback()
            break
        await session.commit()
        if payment.status != before:
            changed += 1
            log.info(
                "payments.reconciled",
                payment_id=str(payment.id),
                purpose=payment.purpose,
                status=payment.status,
            )
    return changed


__all__ = [
    "OPEN_PAYMENT_STATUSES",
    "RECONCILED_PURPOSES",
    "apply_provider_state",
    "cancel_pending_subscription",
    "reconcile_pending_payments",
    "stale_payment_cutoffs",
]
