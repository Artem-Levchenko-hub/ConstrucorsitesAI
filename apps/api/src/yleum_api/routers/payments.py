from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Request, status
from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from yleum_api.core.admin import is_admin_user
from yleum_api.core.config import get_settings
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import _client_ip
from yleum_api.models.account import Payment
from yleum_api.models.billing import BillingPlan, Subscription
from yleum_api.models.user import User
from yleum_api.schemas.payments import (
    PaymentConfigPublic,
    PaymentCreate,
    PaymentPackagePublic,
    PaymentPublic,
    PaymentTestCheckoutCreate,
    SubscriptionCheckoutCreate,
    SubscriptionCheckoutLookup,
    SubscriptionCheckoutPublic,
)
from yleum_api.services import yookassa
from yleum_api.services.billing_accounts import resolve_billing_account
from yleum_api.services.billing_offers import prepare_offer_checkout, reserve_offer_payment
from yleum_api.services.payment_state import (
    OPEN_PAYMENT_STATUSES,
)
from yleum_api.services.payment_state import (
    apply_provider_state as _apply_provider_state,
)
from yleum_api.services.payment_state import (
    cancel_pending_subscription as _cancel_pending_subscription,
)
from yleum_api.services.payment_submission import (
    SubscriptionPaymentMethodUnavailable,
    bind_provider_payment,
    has_submission,
    prepare_submission,
    release_initial_dispatch,
    require_manual_review,
    send_saved_payment,
)
from yleum_api.services.registration_verification import require_registration_verification
from yleum_api.services.subscription_lifecycle import provider_status as _provider_status

router = APIRouter(prefix="/api/payments", tags=["payments"])

@dataclass(frozen=True)
class EditPackage:
    price_rub: Decimal
    edit_units: int
    edits_only: bool
    title: str
    version: int = 2


PACKAGES: dict[str, EditPackage] = {
    "start": EditPackage(Decimal("490.00"), 5, True, "Стартовый пакет Yleum", version=3),
    "business": EditPackage(Decimal("1490.00"), 15, False, "Бизнес-пакет Yleum"),
    "pro": EditPackage(Decimal("3990.00"), 40, False, "Профессиональный пакет Yleum"),
}


def _configured() -> bool:
    settings = get_settings()
    return bool(
        yookassa.configured() and settings.legal_operator_name and settings.legal_operator_inn
    )


def _is_admin(user: User) -> bool:
    return is_admin_user(user)


def webhook_object_id(body: object) -> str:
    """The payment a notification is about.

    Payment events carry the payment itself; a refund event carries the refund,
    whose `payment_id` names the payment we track. Anything else is empty and
    the caller answers 400.
    """
    if not isinstance(body, dict):
        return ""
    obj = body.get("object")
    if not isinstance(obj, dict):
        return ""
    event = str(body.get("event") or "")
    key = "payment_id" if event.startswith("refund.") else "id"
    return str(obj.get(key) or "")


async def _send_to_provider(
    *,
    session: SessionDep,
    payment: Payment,
    current_user: User,
    title: str,
    return_path: str,
    save_payment_method: bool = False,
) -> Payment:
    assert current_user.email is not None
    settings = get_settings()
    purpose = payment.purpose
    account_id = payment.billing_account_id
    key = payment.idempotency_key
    try:
        await session.flush()
        prepare_submission(
            payment,
            customer_email=str(current_user.email),
            title=title,
            return_url=f"{settings.web_base_url.rstrip('/')}{return_path}?payment={payment.id}",
            save_payment_method=save_payment_method,
        )
        # The order and its exact request are one durable transaction: there
        # must be no committed provider-less row without replay parameters.
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        if purpose == "subscription_initial":
            competing_keys = (
                await session.execute(
                    select(Payment.idempotency_key).where(
                        or_(
                            Payment.idempotency_key == key,
                            and_(
                                Payment.billing_account_id == account_id,
                                Payment.purpose == purpose,
                                Payment.status.in_(OPEN_PAYMENT_STATUSES),
                            ),
                        )
                    )
                )
            ).scalars().all()
            raise ApiError(
                "subscription_checkout_in_progress",
                "Оплата другого тарифа уже ожидает завершения",
                status.HTTP_409_CONFLICT,
                details={"subscription_checkout_not_created": True}
                if competing_keys and key not in competing_keys else None,
            ) from exc
        raise ApiError("conflict", "idempotency key conflict", status.HTTP_409_CONFLICT) from exc
    return await _resume_checkout(
        session=session, payment=payment, initial_dispatch=purpose == "subscription_initial"
    )


async def _resume_checkout(
    *, session: SessionDep, payment: Payment, initial_dispatch: bool = False
) -> Payment:
    payment = (
        await session.execute(
            select(Payment).where(Payment.id == payment.id).with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if payment.provider_payment_id or payment.status != "pending" or not has_submission(payment):
        return payment
    if (
        payment.purpose == "subscription_initial"
        and payment.provider_payload.get("_recovery_review") is True
    ):
        return payment
    reserved = release_initial_dispatch(payment)
    if reserved and not initial_dispatch:
        await session.commit()
        return payment
    try:
        provider = await send_saved_payment(payment)
    except SubscriptionPaymentMethodUnavailable:
        require_manual_review(payment)
        await session.commit()
        return payment
    except yookassa.YooKassaUnavailable as exc:
        message = "ЮKassa временно недоступна"
        if exc.definitive:
            if reserved:
                payment.status = "failed"
                await _cancel_pending_subscription(session, payment)
                message = "ЮKassa отклонила платёж. Попробуйте оплатить подписку на месяц вручную."
            else:
                require_manual_review(payment)
        await session.commit()
        raise ApiError(
            "payment_provider_unavailable",
            message,
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    bind_provider_payment(payment, provider)
    provider_status = _provider_status(provider.get("status"))
    if provider_status == "succeeded":
        await _apply_provider_state(session, payment, provider)
    else:
        payment.status = provider_status
        payment.provider_payload = provider
    if provider_status in {"cancelled", "failed"}:
        await _cancel_pending_subscription(session, payment)
    await session.commit()
    await session.refresh(payment)
    return payment


async def _refresh_provider_payment(*, session: SessionDep, payment: Payment) -> None:
    """Verify the current provider state of a locked payment with a known ID."""
    assert payment.provider_payment_id
    try:
        provider = await yookassa.get_payment(payment.provider_payment_id)
    except yookassa.YooKassaUnavailable as exc:
        raise ApiError(
            "payment_provider_unavailable",
            "ЮKassa временно недоступна",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    await _apply_provider_state(session, payment, provider)
    await session.commit()


@router.get("/config", response_model=PaymentConfigPublic)
async def get_payment_config() -> PaymentConfigPublic:
    enabled = _configured()
    return PaymentConfigPublic(
        enabled=enabled,
        auto_renew_available=enabled and get_settings().yookassa_recurring_enabled,
        packages=[
            PaymentPackagePublic(
                code=code,
                price_rub=package.price_rub,
                credit_rub=Decimal("0.00"),
                title=package.title,
                edit_units=package.edit_units,
                edits_only=package.edits_only,
                package_version=package.version,
            )
            for code, package in PACKAGES.items()
        ],
        reason=None if enabled else "Платежи включатся после подключения магазина ЮKassa",
    )


@router.get("", response_model=list[PaymentPublic])
async def list_payments(
    current_user: CurrentUserDep,
    session: SessionDep,
) -> list[Payment]:
    account = await resolve_billing_account(session, current_user.id)
    return list(
        (
            await session.execute(
                select(Payment)
                .where(Payment.billing_account_id == account.id)
                .order_by(Payment.created_at.desc())
                .limit(100)
            )
        ).scalars()
    )


@router.post("/subscription/lookup", response_model=SubscriptionCheckoutPublic)
async def lookup_subscription_checkout(
    payload: SubscriptionCheckoutLookup,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> SubscriptionCheckoutPublic:
    account = await resolve_billing_account(session, current_user.id)
    checkout = select(Payment).where(
        Payment.billing_account_id == account.id,
        Payment.purpose == "subscription_initial",
    )
    open_status = Payment.status.in_(OPEN_PAYMENT_STATUSES)
    if payload.refresh:
        payment = (
            await session.execute(
                checkout.where(open_status, Payment.provider_payment_id.is_not(None))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        ).scalar_one_or_none()
        if payment is not None and payment.provider_payment_id:
            await _refresh_provider_payment(session=session, payment=payment)

    key = str(payload.idempotency_key) if payload.idempotency_key is not None else None
    matches = open_status if key is None else or_(open_status, Payment.idempotency_key == key)
    checkouts = (
        await session.execute(checkout.where(matches).execution_options(populate_existing=True))
    ).scalars().all()
    active = next((row for row in checkouts if row.status in OPEN_PAYMENT_STATUSES), None)
    attempt = next((row for row in checkouts if row.idempotency_key == key), None)
    return SubscriptionCheckoutPublic(
        active=PaymentPublic.model_validate(active) if active is not None else None,
        attempt=PaymentPublic.model_validate(attempt) if attempt is not None else None,
        under_review=(
            active is not None
            and not active.provider_payment_id
            and active.provider_payload.get("_recovery_review") is True
        ),
    )


@router.post("", response_model=PaymentPublic, status_code=status.HTTP_201_CREATED)
async def create_payment(
    payload: PaymentCreate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Payment:
    if not _configured():
        raise ApiError(
            "payments_unavailable",
            "Платежи ещё не подключены",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    await require_registration_verification(session, current_user)
    account = await resolve_billing_account(session, current_user.id)
    key = str(payload.idempotency_key)
    existing = (
        await session.execute(select(Payment).where(Payment.idempotency_key == key))
    ).scalar_one_or_none()
    if existing is not None:
        if (
            existing.billing_account_id != account.id
            or existing.purpose != "wallet_topup"
            or existing.package_code != payload.package_code
        ):
            raise ApiError("conflict", "idempotency key conflict", status.HTTP_409_CONFLICT)
        return await _resume_checkout(session=session, payment=existing)

    package = PACKAGES[payload.package_code]
    payment = Payment(
        billing_account_id=account.id,
        user_id=current_user.id,
        idempotency_key=key,
        purpose="wallet_topup",
        package_code=payload.package_code,
        amount_rub=package.price_rub,
        credit_rub=Decimal("0.00"),
        edit_units=package.edit_units,
        edits_only=package.edits_only,
        package_version=package.version,
        status="pending",
    )
    session.add(payment)
    return await _send_to_provider(
        session=session,
        payment=payment,
        current_user=current_user,
        title=package.title,
        return_path="/account",
    )


@router.post(
    "/subscription",
    response_model=PaymentPublic,
    status_code=status.HTTP_201_CREATED,
)
async def create_subscription_checkout(
    payload: SubscriptionCheckoutCreate,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Payment:
    if not _configured():
        raise ApiError(
            "payments_unavailable",
            "Платежи ещё не подключены",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    await require_registration_verification(session, current_user)
    settings = get_settings()
    if (
        payload.auto_renew
        and settings.yookassa_recurring_enabled
        and payload.consent_version != settings.legal_document_version
    ):
        raise ApiError(
            "subscription_consent_required",
            "Подтвердите актуальные условия автопродления",
            status.HTTP_409_CONFLICT,
        )
    account = await resolve_billing_account(session, current_user.id)
    key = str(payload.idempotency_key)
    existing = (
        await session.execute(select(Payment).where(Payment.idempotency_key == key))
    ).scalar_one_or_none()
    if existing is not None:
        if (
            existing.billing_account_id != account.id
            or existing.purpose != "subscription_initial"
            or not existing.package_code.startswith(f"subscription:{payload.plan_code}:")
        ):
            raise ApiError("conflict", "idempotency key conflict", status.HTTP_409_CONFLICT)
        return await _resume_checkout(session=session, payment=existing)

    if payload.auto_renew and not settings.yookassa_recurring_enabled:
        raise ApiError(
            "subscription_auto_renew_unavailable",
            "Автопродление пока недоступно. Оплатите подписку на месяц вручную.",
            status.HTTP_409_CONFLICT,
        )

    pending_payment = (
        await session.execute(
            select(Payment)
            .where(
                Payment.billing_account_id == account.id,
                Payment.purpose == "subscription_initial",
                Payment.status.in_(OPEN_PAYMENT_STATUSES),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if pending_payment is not None:
        raise ApiError(
            "subscription_checkout_in_progress",
            "Оплата другого тарифа уже ожидает завершения",
            status.HTTP_409_CONFLICT,
            details={"subscription_checkout_not_created": True}
            if pending_payment.idempotency_key != key else None,
        )

    plan = (
        await session.execute(
            select(BillingPlan).where(
                BillingPlan.code == payload.plan_code,
                BillingPlan.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if plan is None or plan.price_rub <= 0:
        raise ApiError(
            "subscription_plan_not_purchasable",
            "Тариф недоступен для покупки",
            status.HTTP_409_CONFLICT,
        )
    # Replays above keep the original invoice. A new order must match the
    # amount shown when the customer opened the confirmation dialog.
    if payload.expected_price_rub is not None and payload.expected_price_rub != plan.price_rub:
        raise ApiError(
            "subscription_plan_not_purchasable",
            "Цена изменилась. Обновите страницу и заново выберите тариф.",
            status.HTTP_409_CONFLICT,
        )
    current = (
        await session.execute(
            select(Subscription)
            .where(
                Subscription.billing_account_id == account.id,
                Subscription.status.in_(("trialing", "active", "past_due", "paused")),
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if current is not None and current.plan_id == plan.id and current.status == "active":
        raise ApiError(
            "subscription_already_active",
            "Этот тариф уже активен",
            status.HTTP_409_CONFLICT,
        )

    subscription = Subscription(
        billing_account_id=account.id,
        user_id=current_user.id,
        plan_id=plan.id,
        status="pending_payment",
        auto_renew=payload.auto_renew,
        renewal_consent_version=payload.consent_version if payload.auto_renew else None,
        renewal_consented_at=datetime.now(UTC) if payload.auto_renew else None,
    )
    session.add(subscription)
    await session.flush()
    payment = Payment(
        billing_account_id=account.id,
        user_id=current_user.id,
        idempotency_key=key,
        purpose="subscription_initial",
        subscription_id=subscription.id,
        package_code=f"subscription:{plan.code}:v{plan.version}",
        amount_rub=plan.price_rub,
        credit_rub=plan.included_credit_rub,
        status="pending",
    )
    session.add(payment)
    return await _send_to_provider(
        session=session,
        payment=payment,
        current_user=current_user,
        title=f"Подписка Yleum {plan.name}, 1 месяц",
        return_path="/billing/plan",
        save_payment_method=payload.auto_renew,
    )


@router.post("/test", response_model=PaymentPublic, status_code=status.HTTP_201_CREATED)
async def create_test_checkout(
    payload: PaymentTestCheckoutCreate, current_user: CurrentUserDep, session: SessionDep
) -> Payment:
    """One granted test payment; never invoke subscription or credit fulfillment."""
    if not _configured():
        raise ApiError("payments_unavailable", "Платежи ещё не подключены", 503)
    await require_registration_verification(session, current_user)
    account = await resolve_billing_account(session, current_user.id)
    key = str(payload.idempotency_key)
    offer, reserved = await prepare_offer_checkout(
        session, offer_id=payload.offer_id, user_id=current_user.id, account_id=account.id,
        idempotency_key=key,
    )
    if reserved is not None:
        # Settlement takes payment before offer. Release offer before taking
        # the payment lock; concurrent retries must never invert that order.
        await session.commit()
        return await _resume_checkout(session=session, payment=reserved)
    payment = Payment(
        billing_account_id=account.id, user_id=current_user.id, idempotency_key=key,
        purpose="payment_test", subscription_id=None, package_code="payment_test",
        amount_rub=offer.amount_rub, credit_rub=Decimal("0"), status="pending",
    )
    session.add(payment)
    await reserve_offer_payment(session, offer, payment)
    return await _send_to_provider(
        session=session, payment=payment, current_user=current_user,
        title="Проверочная оплата Yleum", return_path="/billing/plan",
    )


@router.post("/yookassa/webhook", status_code=status.HTTP_200_OK)
async def yookassa_webhook(request: Request, session: SessionDep) -> None:
    # YooKassa signs nothing: the source network filter (production only) plus
    # re-reading the payment from the API are the two checks the provider
    # documents. A rejected source gets 403 and no state change.
    if not yookassa.notification_source_allowed(_client_ip(request)):
        raise ApiError("forbidden", "notification source is not YooKassa", 403)
    body = await request.json()
    provider_id = webhook_object_id(body)
    if not provider_id:
        raise ApiError("invalid_webhook", "payment id missing", status.HTTP_400_BAD_REQUEST)
    payment = (
        await session.execute(
            select(Payment).where(Payment.provider_payment_id == provider_id).with_for_update()
        )
    ).scalar_one_or_none()
    try:
        provider = await yookassa.get_payment(provider_id)
    except yookassa.YooKassaUnavailable as exc:
        raise ApiError(
            "payment_provider_unavailable",
            "ЮKassa confirmation failed",
            status.HTTP_503_SERVICE_UNAVAILABLE,
        ) from exc
    metadata = provider.get("metadata")
    if payment is None:
        # A verified notification can arrive after provider acceptance but
        # before its lost response was persisted. Never trust posted metadata.
        local_id = metadata.get("payment_id") if isinstance(metadata, dict) else None
        try:
            local_uuid = UUID(str(local_id))
        except ValueError:
            return
        payment = (
            await session.execute(
                select(Payment).where(Payment.id == local_uuid).with_for_update()
            )
        ).scalar_one_or_none()
        if payment is None:
            return
    if not isinstance(metadata, dict) or metadata.get("payment_id") != str(payment.id):
        raise ApiError("invalid_webhook", "payment metadata mismatch", status.HTTP_400_BAD_REQUEST)
    if str(provider.get("id") or "") != provider_id:
        raise ApiError("invalid_webhook", "provider identity mismatch", status.HTTP_400_BAD_REQUEST)
    if payment.provider_payment_id and payment.provider_payment_id != provider_id:
        raise ApiError("invalid_webhook", "payment already linked", status.HTTP_400_BAD_REQUEST)
    await _apply_provider_state(session, payment, provider)
    bind_provider_payment(payment, provider)
    await session.commit()


@router.post("/{payment_id}/reconcile", response_model=PaymentPublic)
async def reconcile_payment(
    payment_id: UUID,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Payment:
    account = await resolve_billing_account(session, current_user.id)
    payment = (
        await session.execute(select(Payment).where(Payment.id == payment_id).with_for_update())
    ).scalar_one_or_none()
    if payment is None or (
        payment.billing_account_id != account.id and not _is_admin(current_user)
    ):
        raise ApiError("not_found", "payment not found", status.HTTP_404_NOT_FOUND)
    if not payment.provider_payment_id:
        return await _resume_checkout(session=session, payment=payment)
    await _refresh_provider_payment(session=session, payment=payment)
    await session.refresh(payment)
    return payment


@router.post("/{payment_id}/refund", response_model=PaymentPublic)
async def refund_payment(
    payment_id: UUID,
    current_user: CurrentUserDep,
    session: SessionDep,
) -> Payment:
    if not _is_admin(current_user):
        raise ApiError("forbidden", "admin access required", status.HTTP_403_FORBIDDEN)
    # A refund must be provider-confirmed and reconcile the subscription's
    # entitlements. Until that flow is accepted, use the merchant cabinet and
    # manual billing review; even admins cannot initiate it through this API.
    raise ApiError(
        "refund_unavailable",
        "Возвраты выполняются вручную в кабинете ЮKassa с проверкой тарифа и баланса",
        status.HTTP_409_CONFLICT,
    )
