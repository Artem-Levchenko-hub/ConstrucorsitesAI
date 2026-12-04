"""Sole body cleanup owner. Unknown outcomes retain bytes and all financial rows."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from yleum_gateway.core.config import get_settings
from yleum_gateway.core.db import get_pool
from yleum_gateway.services.generation_response_ledger import CONFIRMED_TERMINAL_SQL
from yleum_gateway.services.generation_response_objects import PrivateObjects
from yleum_gateway.services.generation_response_store import ResponseIndeterminate

# Discovery and the locked claim must use the same proof and deadline. Missing
# joins alone never authorize erasure. The API records the explicit marker in
# the transaction that removes the project and its runs.
_COMMON = """
    FROM generation_provider_attempts a
    JOIN generation_responses b ON b.attempt_id=a.attempt_id
    JOIN provider_calls c ON c.id=a.provider_call_id
"""
_CONFIRMED = f"""
    b.state IN ('complete','deleting') AND NOT b.reconciliation_hold
    AND b.reconciled_at IS NOT NULL AND {CONFIRMED_TERMINAL_SQL}
"""
_LIVE = f"""
    SELECT b.attempt_id,b.bucket,b.created_at AS sort_at,
           GREATEST(r.finished_at,b.reconciled_at)
             + make_interval(secs=>$1::double precision) AS deadline
    {_COMMON}
    JOIN generation_runs r ON r.id=a.run_id
    WHERE {_CONFIRMED} AND a.project_deleted_at IS NULL
      AND r.status IN ('completed','failed','cancelled') AND r.finished_at IS NOT NULL
"""
_DELETED = f"""
    SELECT b.attempt_id,b.bucket,a.project_deleted_at AS sort_at,
           GREATEST(a.retain_until,b.retain_until,
                    GREATEST(a.updated_at,c.finished_at,b.reconciled_at)
                      + make_interval(secs=>$1::double precision)) AS deadline
    {_COMMON}
    WHERE {_CONFIRMED} AND a.project_deleted_at IS NOT NULL
      AND c.project_id=a.project_id AND c.run_id=a.run_id
      AND c.expense_owner='user' AND c.user_id=a.user_id
      AND c.finished_at IS NOT NULL AND c.receipt_hash <> ''
      AND NOT EXISTS (SELECT 1 FROM projects p WHERE p.id=a.project_id)
      AND NOT EXISTS (SELECT 1 FROM generation_runs r WHERE r.id=a.run_id)
"""
_PAGE_SIZE = 50


async def _claim(
    attempt_id: UUID,
    bucket: str,
    now: datetime,
    ttl: int,
    eligibility: str,
) -> bool:
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.fetchrow(
            "SELECT bucket FROM generation_response_budgets WHERE bucket=$1 FOR UPDATE", bucket
        )
        # Never hold global quota waiting on a reader doing S3 I/O.
        await conn.fetchrow(
            "SELECT attempt_id FROM generation_provider_attempts WHERE attempt_id=$1 FOR UPDATE NOWAIT",
            attempt_id,
        )
        await conn.fetchrow(
            "SELECT attempt_id FROM generation_responses WHERE attempt_id=$1 FOR UPDATE NOWAIT",
            attempt_id,
        )
        return bool(
            await conn.fetchval(
                f"""UPDATE generation_responses response
                SET state='deleting', retain_until=eligible.deadline
                FROM ({eligibility}) eligible
                WHERE response.attempt_id=eligible.attempt_id
                  AND eligible.attempt_id=$2 AND eligible.bucket=$3 AND eligible.deadline<=$4
                RETURNING true""",
                ttl,
                attempt_id,
                bucket,
                now,
            )
        )


async def _delete_claimed(attempt_id: UUID, bucket: str, objects: Any) -> bool:
    source = objects or PrivateObjects()
    if objects is None and source.bucket != bucket:
        raise ResponseIndeterminate("generation storage bucket changed")
    # Durable deleting tombstone blocks readers/new holds while S3 work
    # runs with no budget/attempt lock. Repeated exact deletes are safe.
    async with get_pool().acquire() as conn, conn.transaction():
        async for row in conn.cursor(
            "SELECT object_key,kind,chunk_index,sha256 FROM generation_response_chunks WHERE attempt_id=$1",
            attempt_id,
        ):
            expected = f"v1/{attempt_id}/{row['kind']}/{row['chunk_index']}-{row['sha256']}"
            if row["object_key"] != expected:
                raise ResponseIndeterminate("generation response deletion binding conflicts")
            await source.delete(expected)
    async with get_pool().acquire() as conn, conn.transaction():
        await conn.fetchrow(
            "SELECT bucket FROM generation_response_budgets WHERE bucket=$1 FOR UPDATE",
            bucket,
        )
        await conn.fetchrow(
            "SELECT attempt_id FROM generation_provider_attempts WHERE attempt_id=$1 FOR UPDATE",
            attempt_id,
        )
        body = await conn.fetchrow(
            "SELECT * FROM generation_responses WHERE attempt_id=$1 FOR UPDATE", attempt_id
        )
        if body["state"] == "deleted":
            return False
        if body["state"] != "deleting" or body["reconciliation_hold"]:
            raise ResponseIndeterminate("generation response deletion conflicts")
        # Chunk rows are body storage, not financial evidence. Reclaim
        # their overhead only after every object delete was confirmed.
        await conn.execute("DELETE FROM generation_response_chunks WHERE attempt_id=$1", attempt_id)
        await conn.execute(
            "UPDATE generation_response_budgets SET allocated_bytes=allocated_bytes-$2 WHERE bucket=$1",
            bucket,
            body["allocated_bytes"],
        )
        await conn.execute(
            "UPDATE generation_responses SET state='deleted',allocated_bytes=0,used_bytes=0,stored_bytes=0 WHERE attempt_id=$1",
            attempt_id,
        )
    return True


async def _sweep(
    now: datetime,
    ttl: int,
    objects: Any,
    *,
    deleted_projects: bool,
) -> int:
    eligibility = _DELETED if deleted_projects else _LIVE
    after: tuple[datetime, UUID] | None = None
    deleted = 0
    while True:
        # Page past failed or busy claims so one bad batch cannot indefinitely
        # pin unrelated deleted projects. Ordinary expiry keeps its original cap.
        seek = "AND (sort_at,attempt_id)>($3::timestamptz,$4::uuid)" if after else ""
        async with get_pool().acquire() as conn:
            candidates = await conn.fetch(
                f"""SELECT attempt_id,bucket,sort_at FROM ({eligibility}) eligible
                    WHERE deadline<=$2 {seek}
                    ORDER BY sort_at,attempt_id LIMIT {_PAGE_SIZE}""",
                ttl,
                now,
                *(after or ()),
            )
        for candidate in candidates:
            attempt_id, bucket = candidate["attempt_id"], candidate["bucket"]
            try:
                if await _claim(attempt_id, bucket, now, ttl, eligibility):
                    deleted += int(await _delete_claimed(attempt_id, bucket, objects))
            except Exception:
                # A lost acknowledgement, busy lock or storage failure keeps
                # the tombstone and reservation for the next sweep.
                continue
        if not deleted_projects or len(candidates) < _PAGE_SIZE:
            return deleted
        last = candidates[-1]
        after = last["sort_at"], last["attempt_id"]


async def delete_expired_generation_responses(now: datetime, *, objects: Any = None) -> int:
    settings = get_settings()
    if not settings.generation_response_retention_enabled:
        return 0
    ttl = settings.generation_response_retention_seconds
    if type(ttl) is not int or ttl <= 0:
        raise ResponseIndeterminate("invalid generation response retention interval")
    deleted = 0
    if settings.generation_response_cleanup_enabled:
        deleted = await _sweep(now, ttl, objects, deleted_projects=False)
    return deleted + await _sweep(now, ttl, objects, deleted_projects=True)


async def cleanup_loop() -> None:
    while True:
        with suppress(Exception):
            await delete_expired_generation_responses(datetime.now(UTC))
        await asyncio.sleep(60)
