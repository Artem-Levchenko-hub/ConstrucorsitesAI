from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from yleum_api.core.admin import is_admin_user
from yleum_api.core.deps import AdminUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.models.admin_audit import AdminAuditEvent
from yleum_api.models.signup_offer import SignupOffer
from yleum_api.models.user import User
from yleum_api.models.wallet import Wallet
from yleum_api.schemas.admin import (
    AdminAuditEventPublic,
    AdminUserPublic,
    AdminUserUpdate,
    RegistrationDecision,
)
from yleum_api.services import signup_offers as offers
from yleum_api.services.accounts import email_proof_exists, has_verified_email

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _public_user(user: User, wallet: Wallet | None, email_proven: bool) -> AdminUserPublic:
    return AdminUserPublic(
        id=user.id,
        email=str(user.email),
        role=user.role,
        is_admin=is_admin_user(user),
        status=user.status,
        email_verified_at=user.email_verified_at,
        manual_verified_at=user.manual_verified_at,
        manual_review_eligible=email_proven,
        phone_verified=bool(user.phone_verified_at and user.phone_e164),
        created_at=user.created_at,
        last_login_at=user.last_login_at,
        wallet_balance_rub=str(wallet.balance_rub if wallet else 0),
    )


async def _user_row(
    session: SessionDep,
    user_id: UUID,
) -> tuple[User, Wallet | None]:
    row = (
        await session.execute(
            select(User, Wallet)
            .outerjoin(Wallet, Wallet.user_id == User.id)
            .where(User.id == user_id)
            .with_for_update(of=User)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None or row[0].is_anon or row[0].email is None:
        raise ApiError("not_found", "account not found", status.HTTP_404_NOT_FOUND)
    return row[0], row[1]


@router.get("/access")
async def get_admin_access(admin_user: AdminUserDep) -> dict[str, object]:
    return {
        "is_admin": True,
        "role": admin_user.role,
        "email": admin_user.email,
    }


@router.get("/users", response_model=list[AdminUserPublic])
async def list_users(
    admin_user: AdminUserDep,
    session: SessionDep,
    query: str = Query(default="", max_length=120),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[AdminUserPublic]:
    del admin_user
    statement = (
        select(User, Wallet, email_proof_exists())
        .outerjoin(Wallet, Wallet.user_id == User.id)
        .where(User.is_anon.is_(False), User.email.is_not(None))
        .order_by(User.role.desc(), User.created_at.desc())
        .limit(limit)
    )
    if query.strip():
        statement = statement.where(User.email.ilike(f"%{query.strip()}%"))
    rows = (await session.execute(statement)).all()
    return [_public_user(user, wallet, proven) for user, wallet, proven in rows]


@router.patch("/users/{user_id}", response_model=AdminUserPublic)
async def update_user(
    user_id: UUID,
    payload: AdminUserUpdate,
    admin_user: AdminUserDep,
    session: SessionDep,
) -> AdminUserPublic:
    target, wallet = await _user_row(session, user_id)
    before = {
        "role": target.role,
        "status": target.status,
        "email_verified": target.email_verified_at is not None,
    }
    now = datetime.now(UTC)

    if payload.role is not None and payload.role != target.role:
        if target.id == admin_user.id and payload.role != "admin":
            raise ApiError(
                "conflict",
                "you cannot remove your own administrator role",
                status.HTTP_409_CONFLICT,
            )
        if target.role == "admin" and payload.role != "admin":
            admin_count = (
                await session.execute(
                    select(func.count()).select_from(User).where(User.role == "admin")
                )
            ).scalar_one()
            if admin_count <= 1:
                raise ApiError(
                    "conflict",
                    "at least one persisted administrator is required",
                    status.HTTP_409_CONFLICT,
                )
        target.role = payload.role

    if payload.email_verified is not None:
        target.email_verified_at = now if payload.email_verified else None
        if not payload.email_verified:
            target.manual_verified_at = None

    if payload.status is not None and payload.status != target.status:
        if target.id == admin_user.id and payload.status != "active":
            raise ApiError(
                "conflict",
                "you cannot suspend your own account",
                status.HTTP_409_CONFLICT,
            )
        target.status = payload.status
        target.session_version += 1

    after = {
        "role": target.role,
        "status": target.status,
        "email_verified": target.email_verified_at is not None,
    }
    session.add(
        AdminAuditEvent(
            actor_user_id=admin_user.id,
            target_user_id=target.id,
            action="account.update",
            details={
                "before": before,
                "after": after,
                "note": payload.note,
            },
        )
    )
    await session.commit()
    await session.refresh(target)
    proven = await has_verified_email(session, target, trust_admin_role=False)
    return _public_user(target, wallet, proven)


@router.post("/users/{user_id}/registration-verification")
async def review_registration(
    user_id: UUID,
    payload: RegistrationDecision,
    admin_user: AdminUserDep,
    session: SessionDep,
) -> AdminUserPublic:
    """Review Studio access without assigning a phone, role, plan or signup benefit."""
    if user_id == admin_user.id:
        raise ApiError("forbidden", "Нельзя проверять свою регистрацию", 403)

    # Re-check both accounts under locks in a stable order, including concurrent
    # suspension, role changes, real SMS verification and duplicate submissions.
    previous_version = admin_user.session_version
    locked = (await session.scalars(
        select(User)
        .where(User.id.in_((admin_user.id, user_id)))
        .order_by(User.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )).all()
    accounts = {account.id: account for account in locked}
    actor, target = accounts.get(admin_user.id), accounts.get(user_id)
    if (
        actor is None or actor.is_anon or actor.status != "active" or not is_admin_user(actor)
        or actor.session_version != previous_version or not actor.phone_e164
        or not actor.phone_verified_at
    ):
        raise ApiError("forbidden", "Нужен администратор с подтверждённым телефоном", 403)
    if not target or target.is_anon or not target.email:
        raise ApiError("not_found", "Аккаунт не найден", 404)
    proven = await has_verified_email(session, target, trust_admin_role=False)
    if payload.approved:
        if target.status != "active" or target.phone_verified_at:
            raise ApiError("conflict", "Ручное подтверждение недоступно", 409)
        if not proven:
            raise ApiError("conflict", "Сначала подтвердите почту через письмо или провайдера", 409)
    if payload.approved == (target.manual_verified_at is not None):
        raise ApiError("conflict", "Статус уже изменён. Обновите список", 409)

    target.manual_verified_at = datetime.now(UTC) if payload.approved else None
    session.add(AdminAuditEvent(
        actor_user_id=actor.id,
        target_user_id=target.id,
        action="registration.approve" if payload.approved else "registration.revoke",
        details={"note": payload.note, "scope": "studio"},
    ))
    wallet = await session.scalar(select(Wallet).where(Wallet.user_id == target.id))
    result = _public_user(target, wallet, proven)
    await session.commit()
    return result


@router.get("/audit", response_model=list[AdminAuditEventPublic])
async def list_audit_events(
    admin_user: AdminUserDep,
    session: SessionDep,
    limit: int = Query(default=100, ge=1, le=500),
) -> list[AdminAuditEventPublic]:
    del admin_user
    actor = aliased(User)
    target = aliased(User)
    rows = (
        await session.execute(
            select(AdminAuditEvent, actor.email, target.email)
            .join(actor, actor.id == AdminAuditEvent.actor_user_id)
            .join(target, target.id == AdminAuditEvent.target_user_id)
            .order_by(AdminAuditEvent.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        AdminAuditEventPublic(
            id=event.id,
            actor_email=str(actor_email),
            target_email=str(target_email),
            action=event.action,
            details=event.details,
            created_at=event.created_at,
        )
        for event, actor_email, target_email in rows
    ]


@router.post("/signup-offers")
async def create_offer(
    config: offers.OfferRequest, admin: AdminUserDep, session: SessionDep, response: Response,
) -> offers.IssuedOffer:
    result = await offers.issue(session, admin.id, config)
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/signup-offers")
async def get_offers(admin: AdminUserDep, session: SessionDep) -> list[offers.OfferView]:
    rows = await session.scalars(select(SignupOffer).order_by(SignupOffer.created_at.desc()))
    return [offers.OfferView.model_validate(row) for row in rows]


@router.post("/signup-offers/{offer_id}/disable")
async def disable_offer(
    offer_id: UUID, admin: AdminUserDep, session: SessionDep,
) -> offers.OfferView:
    row = await session.get(SignupOffer, offer_id, with_for_update=True)
    if not row:
        raise ApiError("not_found", "Промокод не найден", 404)
    if not row.disabled:
        row.disabled = True
        offers.audit(session, admin.id, row, "signup_offer_disabled")
    result = offers.OfferView.model_validate(row)
    await session.commit()
    return result
