import json
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request, Response

from yleum_api.core.deps import SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import rate_limit_product_metrics
from yleum_api.core.request_origin import require_web_origin
from yleum_api.schemas.product_metrics import EventBatch, Summary
from yleum_api.services import product_metrics
from yleum_api.services.product_metrics_access import require_product_metrics_admin

router = APIRouter(tags=["product-metrics"])
MAX_BODY = 8192


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


async def _batch(request: Request) -> EventBatch:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
        or request.headers.get("content-encoding", "identity") != "identity"
    ):
        raise ApiError("invalid_request", "Требуется JSON", 415)
    length = request.headers.get("content-length")
    if length is not None and (
        len(length) > 5 or not length.isascii() or not length.isdigit() or int(length) > MAX_BODY
    ):
        raise ApiError("invalid_request", "Слишком большой пакет", 413)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY:
            raise ApiError("invalid_request", "Слишком большой пакет", 413)
        body.extend(chunk)
    try:
        return EventBatch.model_validate(json.loads(body, object_pairs_hook=_unique_fields))
    except (ValueError, RecursionError):
        # A foreign text field must not be echoed inside validator errors or logged.
        raise ApiError("validation_failed", "Некорректный пакет событий", 422) from None


@router.post(
    "/api/product-metrics/events",
    status_code=204,
    dependencies=[Depends(require_web_origin), Depends(rate_limit_product_metrics)],
)
async def events(request: Request, session: SessionDep) -> Response:
    await product_metrics.ingest(session, await _batch(request))
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get(
    "/api/admin/product-metrics/summary",
    response_model=Summary,
    dependencies=[Depends(require_product_metrics_admin)],
)
async def get_summary(response: Response, session: SessionDep, days: int = 7) -> Summary:
    if days not in {1, 7, 30}:
        raise ApiError("validation_failed", "Выберите 1, 7 или 30 дней", 422)
    response.headers["Cache-Control"] = "private, no-store"
    return await product_metrics.summary(session, days=days, now=datetime.now(UTC))
