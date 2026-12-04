"""FastAPI application factory + lifespan.

Lifespan starts in **degraded mode** if Postgres or Redis are unreachable:
the gateway still answers `/health`, `/v1/models`, and `/v1/chat/completions`
(non-billing path with `user=null`). This makes the demo runnable without
docker-compose for the shared infra.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import structlog
from fastapi import FastAPI

from yleum_gateway.core.config import get_settings
from yleum_gateway.core.db import close_pool, init_pool
from yleum_gateway.core.http import close_http, init_http
from yleum_gateway.core.logging import configure_logging
from yleum_gateway.core.redis import close_redis, init_redis
from yleum_gateway.routers import (
    audio,
    chat,
    generation_responses,
    health,
    images,
    messages_native,
    models,
    provider_health,
    videos,
)
from yleum_gateway.services.generation_response_capture import drain_captures
from yleum_gateway.services.generation_response_cleanup import cleanup_loop


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    log = structlog.get_logger("yleum_gateway.main")

    try:
        await init_pool()
    except Exception as exc:
        log.warning("startup.postgres_unavailable", error=str(exc), mode="degraded")

    try:
        await init_redis()
    except Exception as exc:
        log.warning("startup.redis_unavailable", error=str(exc), mode="degraded")

    await init_http()  # local resource, never fails

    settings = get_settings()
    cleaner = (
        asyncio.create_task(cleanup_loop())
        # Explicit project deletions also need cleanup when routine expiry is off.
        if settings.generation_response_retention_enabled
        else None
    )
    try:
        yield
    finally:
        if cleaner is not None:
            cleaner.cancel()
            with suppress(asyncio.CancelledError):
                await cleaner
        await drain_captures()
        with suppress(Exception):
            await close_http()
        with suppress(Exception):
            await close_redis()
        with suppress(Exception):
            await close_pool()


def create_app() -> FastAPI:
    app = FastAPI(
        title="Omnia LLM Gateway",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(health.router)
    app.include_router(generation_responses.router)
    app.include_router(provider_health.router)
    app.include_router(models.router)
    app.include_router(chat.router)
    app.include_router(messages_native.router)  # native Anthropic /v1/messages (tool-use agent)
    app.include_router(images.router)
    app.include_router(videos.router)  # async text/image-to-video (Kling)
    app.include_router(audio.router)
    return app


app = create_app()
