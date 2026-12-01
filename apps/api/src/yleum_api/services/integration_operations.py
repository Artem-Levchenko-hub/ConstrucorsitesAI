"""Record external dispatch before effects; never replay an ambiguous write."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.integration_operation import IntegrationOperation


def unknown_operation() -> ApiError:
    return ApiError(
        "integration_operation_unknown",
        "Результат отправки пока не подтверждён. Проверьте заявку в CRM перед новой отправкой.",
        409,
    )


class SafePreDispatchError(ApiError):
    """The provider failed before the first possible external write."""


async def execute_once(
    session: AsyncSession,
    *,
    project_id: UUID,
    integration_id: UUID | None,
    provider: str,
    max_user_id: int,
    kind: str,
    client_key: str,
    payload: dict[str, Any],
    send: Callable[[], Awaitable[dict[str, Any]]],
    prepare: Callable[[], Awaitable[None]] | None = None,
    dispatch_result: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()
    ).hexdigest()
    values = dict(
        project_id=project_id,
        provider=provider,
        max_user_id=str(max_user_id),
        kind=kind,
        client_key=client_key,
    )

    async def replay(row: IntegrationOperation) -> dict[str, Any]:
        if row.request_digest != digest:
            raise ApiError(
                "integration_operation_conflict",
                "Этот ключ отправки уже использован для другой заявки.",
                409,
            )
        if row.status == "succeeded":
            return dict(row.result)
        if row.status == "rejected":
            raise ApiError(
                "integration_request_rejected",
                "Сервис отклонил эту заявку. Исправьте данные перед новой отправкой.",
                422,
            )
        raise unknown_operation()

    if prepare is not None:
        previous = (
            await session.scalars(select(IntegrationOperation).filter_by(**values))
        ).one_or_none()
        if previous is not None:
            return await replay(previous)
        # A read-only provider failure here leaves no dispatch receipt to poison retries.
        await prepare()
    identifier = await session.scalar(
        insert(IntegrationOperation)
        .values(
            id=uuid4(),
            integration_id=integration_id,
            **values,
            request_digest=digest,
            status="dispatching",
            result=dispatch_result() if dispatch_result is not None else {},
        )
        .on_conflict_do_nothing(constraint="uq_integration_operation_key")
        .returning(IntegrationOperation.id)
    )
    # Receipt survives a process crash or lost provider response.
    await session.commit()
    if identifier is None:
        row = (await session.scalars(select(IntegrationOperation).filter_by(**values))).one()
        return await replay(row)
    claimed = await session.get(IntegrationOperation, identifier)
    assert claimed is not None
    row = claimed
    try:
        result = await send()
    except SafePreDispatchError:
        # No provider write was possible: discard our receipt so the same key can retry.
        await session.delete(row)
        await session.commit()
        raise
    except ApiError as exc:
        row.status = "rejected" if exc.code == "integration_request_rejected" else "unknown"
        row.finished_at = datetime.now(UTC)
        await session.commit()
        if row.status == "rejected":
            raise
        raise unknown_operation() from exc
    # Unexpected failures/cancellation leave dispatching; retries fail closed.
    row.status = "succeeded"
    row.result = result
    row.finished_at = datetime.now(UTC)
    await session.commit()
    return result
