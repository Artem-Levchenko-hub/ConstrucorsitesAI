"""Provision the dashboard once from a locally generated verifier on stdin."""

import asyncio
import re
import sys
from hmac import compare_digest

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from yleum_api.core.db import dispose_engine, get_engine
from yleum_api.models.product_metrics_access import ProductMetricsCredential

_VERIFIER = re.compile(r"\$bcrypt-sha256\$v=2,t=2b,r=12\$[./A-Za-z0-9]{22}\$[./A-Za-z0-9]{31}")


async def provision(session: AsyncSession, verifier: str) -> None:
    if not _VERIFIER.fullmatch(verifier):
        raise ValueError("Expected a version 2 bcrypt-sha256 verifier with cost 12")
    await session.execute(
        insert(ProductMetricsCredential).values(singleton=True, password_hash=verifier)
        .on_conflict_do_nothing(index_elements=["singleton"])
    )
    existing = await session.get(ProductMetricsCredential, True)
    if existing is None or not compare_digest(existing.password_hash, verifier):
        raise RuntimeError("The dashboard already has a different credential")


async def run() -> None:
    verifier = sys.stdin.buffer.read(200).decode("ascii").rstrip("\r\n")
    try:
        async with async_sessionmaker(get_engine()).begin() as session:
            await provision(session, verifier)
        print("product-metrics credential ready")
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(run())
