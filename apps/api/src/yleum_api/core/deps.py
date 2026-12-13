from datetime import UTC, datetime
from typing import Annotated

from fastapi import Cookie, Depends, Header, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.admin import is_admin_user
from yleum_api.core.config import get_settings
from yleum_api.core.db import get_session
from yleum_api.core.demo_guest import check_guest_request, guest_identity, is_demo_guest
from yleum_api.core.errors import ApiError
from yleum_api.core.security import AccessClaims, decode_access_claims
from yleum_api.models.account import AuthSession
from yleum_api.models.user import User

SessionDep = Annotated[AsyncSession, Depends(get_session)]


def _extract_token(cookie: str | None, authorization: str | None) -> str | None:
    if cookie:
        return cookie
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def set_session_cookie(response: Response, token: str) -> None:
    """Single source of truth for the auth session cookie (R-04).

    Used by registration/login and authenticated session renewal.
    """
    settings = get_settings()
    response.set_cookie(
        key=settings.jwt_cookie_name,
        value=token,
        max_age=settings.jwt_ttl_days * 24 * 3600,
        httponly=True,
        secure=settings.jwt_cookie_secure,
        samesite="lax",
        path="/",
        domain=settings.jwt_cookie_domain,
    )


async def resolve_session_user(
    session: AsyncSession, cookie: str | None, authorization: str | None
) -> User | None:
    """Require a current account version and a live session for every transport."""
    token = _extract_token(cookie, authorization)
    if token is None:
        return None
    claims = decode_access_claims(token)
    if claims is None:
        return None
    user = await session.get(User, claims.user_id)
    if user is None or user.status != "active":
        return None
    # HTTP and the WebSocket monitor must both revoke access when the demo is disabled.
    if guest_identity(user) and not is_demo_guest(user):
        return None
    if claims.session_version != user.session_version:
        return None
    auth_session = await session.get(AuthSession, claims.session_id)
    if (
        auth_session is None
        or auth_session.user_id != user.id
        or auth_session.revoked_at is not None
        or auth_session.expires_at <= datetime.now(UTC)
    ):
        return None
    return user


def extract_access_claims(cookie: str | None, authorization: str | None) -> AccessClaims | None:
    token = _extract_token(cookie, authorization)
    return decode_access_claims(token) if token else None


async def get_current_user(
    session: SessionDep,
    omnia_session: Annotated[str | None, Cookie()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> User:
    user = await resolve_session_user(session, omnia_session, authorization)
    if user is None:
        raise ApiError("unauthorized", "missing or invalid auth", status.HTTP_401_UNAUTHORIZED)
    return user


async def get_optional_user(
    session: SessionDep,
    omnia_session: Annotated[str | None, Cookie()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> User | None:
    """Resolve the caller if a valid session is present, else None.

    A missing, malformed, or stale credential yields an anonymous caller.
    Present credentials use the same durable-session checks as protected routes.
    """
    return await resolve_session_user(session, omnia_session, authorization)


async def _scoped_user(request: Request, user: Annotated[User, Depends(get_current_user)]) -> User:
    check_guest_request(request, user)
    return user


async def _scoped_optional_user(
    request: Request, user: Annotated[User | None, Depends(get_optional_user)],
) -> User | None:
    check_guest_request(request, user)
    return user


CurrentUserDep = Annotated[User, Depends(_scoped_user)]
OptionalUserDep = Annotated[User | None, Depends(_scoped_optional_user)]


async def get_admin_user(current_user: CurrentUserDep) -> User:
    if not is_admin_user(current_user):
        raise ApiError("forbidden", "admin access required", status.HTTP_403_FORBIDDEN)
    return current_user


AdminUserDep = Annotated[User, Depends(get_admin_user)]
