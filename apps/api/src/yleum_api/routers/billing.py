from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import select

from yleum_api.core.config import get_settings
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.models.billing import BillingPaymentMethod, BillingPlan, Subscription
from yleum_api.schemas.billing import (
    BillingPlanPublic,
    BillingPurchaseOfferPublic,
    BillingUsagePublic,
    DesignAllowancePublic,
    SubscriptionAction,
    SubscriptionPublic,
)
from yleum_api.services.billing_accounts import resolve_billing_account
from yleum_api.services.billing_offers import current_purchase_offer
from yleum_api.services.billing_usage import build_usage_report
from yleum_api.services.module_business_trial import used_trial_units
from yleum_api.services.module_design_allowance import allowance_view
from yleum_api.services.module_trial_limits import FREE_BUSINESS_ACTION_LIMIT

router = APIRouter(prefix="/api/billing", tags=["billing"])

LIVE_SUBSCRIPTION_STATUSES = ("trialing", "active", "past_due", "paused")


@router.get("/purchase-offer", response_model=BillingPurchaseOfferPublic | None)
async def get_purchase_offer(
    current_user: CurrentUserDep, session: SessionDep
) -> BillingPurchaseOfferPublic | None:
    account = await resolve_billing_account(session, current_user.id)
    offer = await current_purchase_offer(session, user_id=current_user.id, account_id=account.id)
    if offer is None:
        return None
    return BillingPurchaseOfferPublic(
        id=offer.id, price_rub=offer.amount_rub,
        currency="RUB", expires_at=offer.expires_at,
        reserved_payment_id=offer.reserved_payment_id,
    )


async def _active_subscription(
    session: SessionDep,
    account_id: UUID,
    *,
    for_update: bool = False,
) -> tuple[Subscription, BillingPlan]:
    statement = (
        select(Subscription, BillingPlan)
        .join(BillingPlan, BillingPlan.id == Subscription.plan_id)
        .where(
            Subscription.billing_account_id == account_id,
            Subscription.status.in_(LIVE_SUBSCRIPTION_STATUSES),
        )
    )
    if for_update:
        statement = statement.with_for_update()
    row = (await session.execute(statement)).one_or_none()
    if row is None:
        raise ApiError("not_found", "active subscription not found", 404)
    return row[0], row[1]


def _public_subscription(
    subscription: Subscription,
    plan: BillingPlan,
    *,
    can_restore: bool,
) -> SubscriptionPublic:
    return SubscriptionPublic(
        id=subscription.id,
        status=subscription.status,
        auto_renew=subscription.auto_renew,
        cancel_at_period_end=subscription.cancel_at_period_end,
        current_period_start=subscription.current_period_start,
        current_period_end=subscription.current_period_end,
        next_charge_at=subscription.next_charge_at,
        grace_period_ends_at=subscription.grace_period_ends_at,
        renewal_consent_version=subscription.renewal_consent_version,
        can_restore=can_restore,
        canceled_at=subscription.canceled_at,
        ended_at=subscription.ended_at,
        created_at=subscription.created_at,
        plan=BillingPlanPublic.model_validate(plan),
    )


def _can_restore_renewal(subscription: Subscription) -> bool:
    return (
        get_settings().yookassa_recurring_enabled
        and subscription.cancel_at_period_end
        and subscription.payment_method_id is not None
        and subscription.current_period_end is not None
        and subscription.current_period_end > datetime.now(UTC)
    )


@router.get("/plans", response_model=list[BillingPlanPublic])
async def list_plans(session: SessionDep) -> list[BillingPlan]:
    return list(
        (
            await session.execute(
                select(BillingPlan)
                .where(BillingPlan.is_active.is_(True))
                .order_by(BillingPlan.sort_order, BillingPlan.code)
            )
        ).scalars()
    )


@router.get("/business-trial")
async def get_business_trial(
    current_user: CurrentUserDep, session: SessionDep, response: Response,
) -> dict[str, int]:
    response.headers["Cache-Control"] = "private, no-store"
    used = await used_trial_units(session, current_user.id)
    return {"limit": FREE_BUSINESS_ACTION_LIMIT, "used": used,
            "remaining": max(0, FREE_BUSINESS_ACTION_LIMIT - used)}


@router.get("/design-allowance", response_model=DesignAllowancePublic)
async def get_design_allowance(
    current_user: CurrentUserDep, session: SessionDep, response: Response,
) -> DesignAllowancePublic:
    response.headers["Cache-Control"] = "private, no-store"
    return await allowance_view(session, current_user.id)


@router.get("/usage", response_model=BillingUsagePublic)
async def get_usage(
    current_user: CurrentUserDep,
    session: SessionDep,
    period_start: Annotated[datetime | None, Query(alias="from")] = None,
    period_end: Annotated[datetime | None, Query(alias="to")] = None,
) -> BillingUsagePublic:
    """The account's spend journal: builds, app AI answers, publications, wallet
    movements and every plan entitlement next to its current use.

    Without `from`/`to` the window is the paid subscription period, or the
    current calendar month (UTC) on Free.
    """
    return await build_usage_report(
        session,
        current_user,
        period_start=period_start,
        period_end=period_end,
    )


@router.get("/subscription", response_model=SubscriptionPublic)
async def get_subscription(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> SubscriptionPublic:
    account = await resolve_billing_account(session, current_user.id)
    subscription, plan = await _active_subscription(session, account.id)
    return _public_subscription(subscription, plan, can_restore=_can_restore_renewal(subscription))


@router.patch("/subscription", response_model=SubscriptionPublic)
async def manage_subscription(
    payload: SubscriptionAction,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> SubscriptionPublic:
    account = await resolve_billing_account(session, current_user.id)
    subscription, plan = await _active_subscription(
        session,
        account.id,
        for_update=True,
    )
    if plan.price_rub <= 0 or subscription.current_period_end is None:
        raise ApiError(
            "subscription_management_unavailable",
            "Бесплатный тариф не требует управления продлением",
            status.HTTP_409_CONFLICT,
        )
    now = datetime.now(UTC)
    if payload.action == "cancel":
        subscription.auto_renew = False
        subscription.cancel_at_period_end = True
        subscription.next_charge_at = None
        subscription.canceled_at = subscription.canceled_at or now
    else:
        if subscription.current_period_end <= now:
            raise ApiError(
                "subscription_management_unavailable",
                "Период подписки уже завершён",
                status.HTTP_409_CONFLICT,
            )
        settings = get_settings()
        if not settings.yookassa_recurring_enabled:
            raise ApiError(
                "subscription_auto_renew_unavailable",
                "Автопродление пока недоступно. Оплатите подписку на месяц вручную.",
                status.HTTP_409_CONFLICT,
            )
        if payload.consent_version != settings.legal_document_version:
            raise ApiError(
                "subscription_consent_required",
                "Подтвердите актуальные условия автопродления",
                status.HTTP_409_CONFLICT,
            )
        method = (
            await session.execute(
                select(BillingPaymentMethod)
                .where(
                    BillingPaymentMethod.id == subscription.payment_method_id,
                    BillingPaymentMethod.billing_account_id == account.id,
                    BillingPaymentMethod.status == "active",
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if method is None:
            raise ApiError(
                "subscription_management_unavailable",
                "Сохранённый способ оплаты недоступен",
                status.HTTP_409_CONFLICT,
            )
        method.consent_version = settings.legal_document_version
        method.consented_at = now
        subscription.auto_renew = True
        subscription.cancel_at_period_end = False
        subscription.next_charge_at = subscription.current_period_end
        subscription.renewal_consent_version = settings.legal_document_version
        subscription.renewal_consented_at = now
        subscription.canceled_at = None
    await session.commit()
    await session.refresh(subscription)
    return _public_subscription(subscription, plan, can_restore=_can_restore_renewal(subscription))


@router.get("/credits")
async def generation_credits(current_user: CurrentUserDep, session: SessionDep) -> dict[str,Any]:
    from yleum_api.services.generation_credits import credits_view

    result = await credits_view(session, current_user.id)
    await session.commit()
    return result
