"""Generate images through AITunnel and debit the wallet when a user is supplied."""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast
from uuid import UUID

import httpx
import structlog
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from yleum_gateway.core.config import get_settings
from yleum_gateway.core.errors import (
    GatewayError,
    ModelNotFoundError,
    ModelUnavailableError,
    UpstreamProviderError,
    WalletEmptyError,
)
from yleum_gateway.services import billing, file_logger

router = APIRouter(prefix="/v1", tags=["images"])
log = structlog.get_logger(__name__)

_MAX_FLUX_MODEL = "flux-3-1-image"
_MAX_GEMINI_MODEL = "gemini-nano-banana-3"

# AITunnel's 1K estimates (2026-12-13). Recraft uses its native resolution.
_MAX_IMAGE_ESTIMATES_RUB = {
    _MAX_FLUX_MODEL: Decimal("1.35"),
    "recraft-v4.1-flash-v2": Decimal("1.26"),
    _MAX_GEMINI_MODEL: Decimal("6.50"),
}
_MAX_FLUX_HIGH_ESTIMATE_RUB = Decimal("2.70")

# The legacy image resolver and IMAGE_GEN_MODEL refer to these aliases.
_IMAGE_MODELS: dict[str, str] = {
    "gpt-image-1": "gpt-image-1",
    "img-flux/flux-2-klein-4b": "flux.2-klein-4b",
    "img-flux/flux-2-pro": "flux.2-pro",
    **{model: model for model in _MAX_IMAGE_ESTIMATES_RUB},
}

# Legacy wallet tariff for the existing model aliases.
_LEGACY_PRICE_PER_IMAGE_RUB = Decimal("1.50")

# Hard timeout for one image call. Direct flux gens are ~4-6s warm; leave headroom
# for an occasional cold model-load on the provider side.
_IMAGE_TIMEOUT_SECONDS = 90.0


class ImageGenerationRequest(BaseModel):
    model: str = Field(default="gpt-image-1")
    prompt: str = Field(min_length=1, max_length=4000)
    n: int = Field(default=1, ge=1, le=4)
    size: Literal["1024x1024", "1536x1024", "1024x1536", "auto"] = "1024x1024"
    quality: Literal["low", "medium", "high", "auto"] = "low"
    aspect_ratio: Literal["16:9", "1:1"] | None = None
    background: Literal["transparent"] | None = None
    user: UUID | None = None


def _gateway_error_to_http(exc: GatewayError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        },
    )


def _create_upstream_payload(req: ImageGenerationRequest, upstream_model: str) -> dict[str, Any]:
    payload: dict[str, Any] = {"model": upstream_model, "prompt": req.prompt, "n": req.n}
    if req.model in _MAX_IMAGE_ESTIMATES_RUB:
        if req.n != 1:
            raise HTTPException(status_code=422, detail="MAX image generation requires n=1")
        if req.background is not None and req.model != _MAX_GEMINI_MODEL:
            raise HTTPException(status_code=422, detail="Only Gemini supports a transparent background")

        payload["aspect_ratio"] = req.aspect_ratio or "1:1"
        if req.model in (_MAX_FLUX_MODEL, _MAX_GEMINI_MODEL):
            payload["resolution"] = "1K"
        if req.model == _MAX_FLUX_MODEL:
            if req.quality not in ("low", "high"):
                raise HTTPException(status_code=422, detail="FLUX 3.1 quality must be low or high")
            payload["quality"] = req.quality
        if req.background is not None:
            payload["background"] = req.background
        return payload

    payload["size"] = req.size
    if req.model == "gpt-image-1":
        if req.quality != "auto":
            payload["quality"] = req.quality
    else:
        payload["response_format"] = "b64_json"
    return payload


def _estimated_image_cost(req: ImageGenerationRequest) -> Decimal:
    if req.model == _MAX_FLUX_MODEL and req.quality == "high":
        return _MAX_FLUX_HIGH_ESTIMATE_RUB
    return _MAX_IMAGE_ESTIMATES_RUB.get(req.model, _LEGACY_PRICE_PER_IMAGE_RUB)


def _reported_image_cost(
    body: dict[str, Any], metadata: dict[str, Any], headers: httpx.Headers,
) -> Decimal | None:
    usage = body.get("usage")
    # AITunnel documents usage.cost_rub. Other explicitly RUB fields are fallback receipts.
    for value in (
        usage.get("cost_rub") if isinstance(usage, dict) else None,
        headers.get("x-cost-rub"),
        headers.get("x-aitunnel-cost-rub"),
        body.get("cost_rub"),
        metadata.get("cost_rub"),
    ):
        try:
            amount = Decimal(str(value))
        except InvalidOperation:
            continue
        if amount.is_finite() and amount >= 0:
            return amount
    return None


def _image_request_id(
    body: dict[str, Any], metadata: dict[str, Any], headers: httpx.Headers,
) -> str | None:
    for value in (
        headers.get("x-request-id"), headers.get("request-id"), headers.get("x-aitunnel-request-id"),
        body.get("request_id"), body.get("provider_request_id"),
        metadata.get("request_id"), metadata.get("provider_request_id"), body.get("id"),
    ):
        if isinstance(value, str) and value.strip() and len(value) <= 512 and value.isprintable():
            return value.strip()
    return None


@router.post("/images/generations")
async def images_generations(req: ImageGenerationRequest) -> dict[str, Any]:
    if req.model not in _IMAGE_MODELS:
        raise _gateway_error_to_http(
            ModelNotFoundError(f"Unknown image model: {req.model}")
        )

    max_model = req.model in _MAX_IMAGE_ESTIMATES_RUB
    payload = _create_upstream_payload(req, _IMAGE_MODELS[req.model])
    settings = get_settings()
    if settings.aitunnel_api_key is None:
        raise _gateway_error_to_http(
            ModelUnavailableError("aitunnel_api_key not configured for image generation")
        )
    api_key = settings.aitunnel_api_key.get_secret_value()
    base_url = settings.aitunnel_base_url.rstrip("/")

    unit_estimate = _estimated_image_cost(req)
    if req.user is not None:
        try:
            await billing.precheck_balance(req.user, unit_estimate * req.n)
        except WalletEmptyError as exc:
            raise _gateway_error_to_http(exc) from exc
        except Exception:
            log.warning("images.precheck_failed", model=req.model)

    url = f"{base_url}/images/generations"
    headers = {"Authorization": f"Bearer {api_key}"}

    # aitunnel is hit through a SYNC httpx.Client on a worker thread with
    # trust_env=False + an explicit no-op mounts transport. Two failure modes
    # otherwise (same hardening as the chat provider): (1) the container
    # HTTPS_PROXY (Gemini geo-bypass) tunnels this endpoint, and (2)
    # httpx.AsyncClient inside the uvicorn loop intermittently hangs the TLS
    # handshake. A sync client on a fresh thread connects fast; a direct gen is
    # ~4-6s. Retry transient transport faults with a fresh client, and use a tight
    # connect timeout so a stalled handshake fails in ~15s and re-tries instead of
    # burning the ceiling.
    # Once a MAX request is sent, a lost response can hide a completed paid image.
    transient_errors: tuple[type[httpx.RequestError], ...] = (httpx.ConnectError, httpx.ConnectTimeout)
    if not max_model:
        transient_errors = (*transient_errors, httpx.ReadTimeout, httpx.RemoteProtocolError)

    def _post_once() -> httpx.Response:
        with httpx.Client(
            timeout=httpx.Timeout(_IMAGE_TIMEOUT_SECONDS, connect=15.0),
            trust_env=False,
            mounts={"all://": httpx.HTTPTransport()},
        ) as client:
            return client.post(url, json=payload, headers=headers)

    def _aitunnel_post() -> httpx.Response:
        for _ in range(2):
            try:
                return _post_once()
            except transient_errors:
                time.sleep(0.6)
        return _post_once()

    try:
        resp = await asyncio.to_thread(_aitunnel_post)
        # flux/nano rate-limit ~1 req/sec → 429. The api resolver serialises, but
        # retry once after a beat so a burst (or a co-tenant) doesn't lose a tile.
        if resp.status_code == 429:
            await asyncio.sleep(1.5)
            resp = await asyncio.to_thread(_aitunnel_post)
    except httpx.TimeoutException:
        raise _gateway_error_to_http(
            UpstreamProviderError("Image generation timed out")
        ) from None
    except httpx.RequestError:
        raise _gateway_error_to_http(
            UpstreamProviderError("Image generation transport error")
        ) from None

    if resp.status_code in (401, 403):
        raise _gateway_error_to_http(
            ModelUnavailableError(
                f"Image provider auth failure ({resp.status_code})"
            )
        )
    if resp.status_code == 429:
        raise _gateway_error_to_http(
            ModelUnavailableError("Image provider rate limited")
        )
    if resp.status_code >= 400:
        raise _gateway_error_to_http(
            UpstreamProviderError(f"Image provider returned HTTP {resp.status_code}")
        )

    try:
        decoded = resp.json(parse_float=Decimal)
    except (InvalidOperation, ValueError):
        raise _gateway_error_to_http(
            UpstreamProviderError("Image provider returned non-JSON")
        ) from None
    if not isinstance(decoded, dict):
        raise _gateway_error_to_http(UpstreamProviderError("Image provider returned invalid JSON"))

    body = cast(dict[str, Any], decoded)
    data = body.get("data")
    actual_n = len(data) if isinstance(data, list) else 0
    cost_rub = unit_estimate * actual_n
    raw_metadata = body.get("metadata")
    metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
    cost_source = None
    if max_model:
        if (
            not isinstance(data, list) or actual_n != 1 or not isinstance(data[0], dict)
            or not isinstance(data[0].get("b64_json"), str) or not data[0]["b64_json"]
        ):
            raise _gateway_error_to_http(UpstreamProviderError("Image provider returned no base64 image"))

        reported_cost = _reported_image_cost(body, metadata, resp.headers)
        if reported_cost is not None:
            cost_rub = reported_cost
        cost_source = "provider" if reported_cost is not None else "estimate"
        request_id = _image_request_id(body, metadata, resp.headers)
        metadata = {"cost_source": cost_source}
        if request_id is not None:
            metadata["request_id"] = request_id
        body = {"data": data}

    if req.user is not None and actual_n > 0:
        try:
            await billing.charge(
                user_id=req.user,
                project_id=None,
                message_id=None,
                model_id=req.model,
                tokens_in=0,
                tokens_out=0,
                cost_rub=cost_rub,
                description=f"Image gen ({actual_n}x {req.model})",
            )
        except WalletEmptyError as exc:
            raise _gateway_error_to_http(exc) from exc
        except Exception:
            log.warning("images.charge_failed", model=req.model)

    metadata.update(actual_model_used=req.model, cost_rub=str(cost_rub), images_returned=actual_n)
    body["metadata"] = metadata

    try:
        file_logger.log_request(
            {
                "user_id": req.user,
                "project_id": None,
                "message_id": None,
                "model": req.model,
                "tokens_in": 0,
                "tokens_out": actual_n,
                "cost_rub": cost_rub,
                **({"cost_source": cost_source} if cost_source is not None else {}),
                "cache_hit": False,
                "fallback_used": False,
                "stream": False,
            }
        )
    except Exception:
        log.warning("images.file_log_failed", model=req.model)

    return body
