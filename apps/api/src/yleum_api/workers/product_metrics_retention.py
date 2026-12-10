"""Periodic bounded retention. Runs even when no events arrive or dashboard is closed."""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from yleum_api.core.config import get_settings
from yleum_api.services.product_metrics import CLEANUP_BATCH, prune

log = logging.getLogger(__name__)


async def run_product_metrics_retention() -> None:
    engine = create_async_engine(
        get_settings().database_url,
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={"command_timeout": 10.0},
    )
    sessions = async_sessionmaker(engine)
    try:
        while True:
            delay: float = 900
            try:
                async with sessions() as session:
                    deleted = await prune(session, now=datetime.now(UTC))
                if deleted == CLEANUP_BATCH:
                    delay = 1
            except Exception:
                log.exception("product_metrics_retention_failed")
                delay = 60
            await asyncio.sleep(delay)
    finally:
        await engine.dispose()
