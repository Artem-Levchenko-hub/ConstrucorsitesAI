"""Read-only dashboard access, independent from Yleum user and infrastructure sessions."""

import re
from hashlib import sha256
from hmac import compare_digest
from secrets import token_urlsafe

from fastapi import Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.deps import SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import clear_login_account_limit, rate_limit_login_account
from yleum_api.core.redis import get_redis
from yleum_api.core.security import verify_password
from yleum_api.models.product_metrics_access import ProductMetricsCredential

COOKIE = "__Host-yleum_product_metrics"
TTL_SECONDS = 8 * 60 * 60
_ACCOUNT = "product-metrics:dashboard"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _session_key(request: Request) -> str | None:
    value = request.cookies.get(COOKIE, "")
    return _key(value) if _TOKEN.fullmatch(value) else None


def _key(value: str) -> str:
    return "yleum:product-metrics:session:" + sha256(value.encode("ascii")).hexdigest()


def _unavailable() -> ApiError:
    return ApiError("unavailable", "Доска метрик временно недоступна.", 503)


def _unauthorized() -> ApiError:
    return ApiError("unauthorized", "Для просмотра метрик нужен пароль доски.", 401)


async def _credential(db: AsyncSession) -> str | None:
    row = await db.get(ProductMetricsCredential, True)
    return row.password_hash if row is not None else None


def _fingerprint(password_hash: str) -> str:
    return sha256(password_hash.encode("ascii")).hexdigest()


async def require_product_metrics_admin(request: Request, session: SessionDep) -> None:
    key = _session_key(request)
    if key is None:
        raise _unauthorized()
    try:
        stored = await get_redis().get(key)
    except RedisError as exc:
        raise _unavailable() from exc
    encoded = await _credential(session) if stored else None
    if not encoded or not compare_digest(stored, _fingerprint(encoded)):
        raise _unauthorized()


async def create_dashboard_session(db: AsyncSession, password: str) -> str:
    await rate_limit_login_account(_ACCOUNT)
    encoded = await _credential(db)
    if not encoded:
        raise _unavailable()
    try:
        valid = await verify_password(password, encoded)
    except ValueError as exc:
        raise _unavailable() from exc
    if not valid:
        raise _unauthorized()
    token = token_urlsafe(32)
    try:
        await get_redis().set(_key(token), _fingerprint(encoded), ex=TTL_SECONDS)
    except RedisError as exc:
        raise _unavailable() from exc
    clear_login_account_limit(_ACCOUNT)
    return token


async def close_dashboard_session(request: Request) -> None:
    key = _session_key(request)
    if key:
        try:
            await get_redis().delete(key)
        except RedisError as exc:
            raise _unavailable() from exc
