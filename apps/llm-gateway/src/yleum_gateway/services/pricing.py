"""Provider receipts first; public RUB quotes and legacy tariffs are estimates.

Historical receipts are immutable. USD observations never imply an FX conversion.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, cast

import httpx

from yleum_gateway.core.errors import ModelNotFoundError
from yleum_gateway.services.kimi_native import KIMI_MODEL
from yleum_gateway.services.output_budget import ASTRA_MODEL, SOL_LATEST_MODEL, SOL_MODEL


@dataclass(frozen=True, slots=True)
class ModelPrice:
    rub_per_1k_in: Decimal
    rub_per_1k_out: Decimal
    cache_read_factor: Decimal = Decimal("0.1")


PRICE_TABLE: Mapping[str, ModelPrice] = {
    # Gemini 3.1 Pro Preview Custom Tools drives every orchestration role. Image generation
    # (routers/images.py), video, and whisper
    # transcription (routers/audio.py) bill via their own paths, not this table.
    "gemini-3.1-pro-preview-customtools": ModelPrice(Decimal("1.50"), Decimal("7.50")),
    "claude-sonnet-5": ModelPrice(Decimal("0.323"), Decimal("1.615")),
    # Verified LLMGW public quote, 2026-10-12. Fallback estimates only;
    # actual RUB receipts and validated live catalog quotes take precedence.
    "claude-sonnet-5.5": ModelPrice(Decimal("0.3498078"), Decimal("1.7490389"), Decimal("0.05")),
    "~anthropic/claude-sonnet-latest": ModelPrice(Decimal("0.3498078"), Decimal("1.7490389"), Decimal("0.05")),
    # LLMGW public quote verified 2026-11-19, RUB per million:
    # input 339.71, output 1698.53, cached input 16.99. Receipts take precedence.
    "gpt-6.2-sol": ModelPrice(
        Decimal("0.33971"), Decimal("1.69853"), Decimal("16.99") / Decimal("339.71"),
    ),
    # Public LLMGW alias quote, 2026-12-10. Catalog and receipts take precedence.
    SOL_LATEST_MODEL: ModelPrice(Decimal("0.34"), Decimal("1.70"), Decimal("0.05")),
    # LLMGW, 2026-12-16. Fallback only, per million: 1360 in, 6800 out, 68 cached.
    ASTRA_MODEL: ModelPrice(Decimal("1.36"), Decimal("6.80"), Decimal("0.05")),
}

_PER_1K = Decimal("1000")
_QUANT = Decimal("0.0001")  # 4 decimals — matches NUMERIC(12,4) in Postgres

# Read discounts belong to each model's fallback tariff; preserve old tariffs.
_CACHE_WRITE_RATE = Decimal("1.25")


@dataclass(frozen=True, slots=True)
class ReportedCost:
    cost_rub: Decimal | None = None
    cost_usd: Decimal | None = None
    rub_source: str | None = None
    usd_source: str | None = None


def _finite_cost(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() and number >= 0 else None


_RUB_SOURCES = ("header:x-llmgw-cost-rub", "header:x-cost-rub", "usage:cost_rub", "metadata:cost_rub")
_USD_SOURCES = ("usage:cost_usd", "usage:cost", "metadata:cost_usd", "header:x-cost-usd")
_AITUNNEL_TARIFF_SOURCE = "aitunnel-public-catalog-2026-10-23"
_AITUNNEL_RECEIPT_SOURCES = {
    KIMI_MODEL: "aitunnel-kimi-k3.1-pro-usage-cost-rub",
    SOL_MODEL: "aitunnel-gpt-6.2-sol-usage-cost-rub",
}
_AITUNNEL_PRICE = ModelPrice(Decimal("0.4"), Decimal("2.0"), Decimal("0.1"))

# Frozen model-specific estimate. Reported RUB still takes precedence.
_KIMI_LLMGW_QUOTE_URL = "https://llmgw.ru/models/kimi-k3.1-pro"
_KIMI_LLMGW_QUOTE_DATE = "2026-11-14"
_KIMI_LLMGW_TARIFF_SOURCE = f"llmgw-public-kimi-k3.1-pro-{_KIMI_LLMGW_QUOTE_DATE}"
_KIMI_LLMGW_PRICE = ModelPrice(
    Decimal("0.33846"), Decimal("1.69232"), Decimal("0.03385") / Decimal("0.33846"),
)


def _validate_provider_scope(provider_scope: str) -> None:
    if provider_scope not in ("llmgw", "aitunnel"):
        raise ValueError("Unknown provider scope")


def _aitunnel_receipt_rub(value: Any) -> Decimal | None:
    amount = _finite_cost(value)
    # Keep the exact receipt in provenance. Its NUMERIC(12,4) usage projection
    # must also remain positive and must fit the column after rounding.
    half_quantum = _QUANT / 2
    if amount is None or not half_quantum <= amount < Decimal("100000000") - half_quantum:
        return None
    return amount


def read_reported_cost(
    data: Mapping[str, Any], headers: Mapping[str, Any], *, provider_scope: str = "llmgw",
) -> ReportedCost:
    """Only known finite monetary scalars, with the existing native precedence."""
    _validate_provider_scope(provider_scope)
    usage = data.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    metadata = data.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    values = {
        "header:x-llmgw-cost-rub": headers.get("x-llmgw-cost-rub"),
        "header:x-cost-rub": headers.get("x-cost-rub"),
        "usage:cost_rub": usage.get("cost_rub"),
        "metadata:cost_rub": metadata.get("cost_rub"),
        "usage:cost_usd": usage.get("cost_usd"),
        "usage:cost": usage.get("cost"),
        "metadata:cost_usd": metadata.get("cost_usd"),
        "header:x-cost-usd": headers.get("x-cost-usd"),
    }

    def first(sources: tuple[str, ...]) -> tuple[Decimal | None, str | None]:
        for source in sources:
            cost = _finite_cost(values[source])
            if cost is not None:
                return cost, source
        return None, None

    # AI Tunnel's generic usage.cost is RUB, not the legacy LLMGW USD field.
    # Only explicitly denominated fields are monetary authority for this scope.
    rub, rub_source = first(_RUB_SOURCES if provider_scope == "llmgw" else ("usage:cost_rub",))
    usd, usd_source = first(_USD_SOURCES if provider_scope == "llmgw" else ("usage:cost_usd",))
    return ReportedCost(rub, usd, rub_source, usd_source)


def cost_provenance(
    model_id: str,
    calculated_rub: Decimal | None,
    reported: ReportedCost | None = None,
    *,
    tokens_in: int,
    tokens_out: int,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    estimated_tokens: bool = False,
    cache_write_factor: Decimal | None = _CACHE_WRITE_RATE,
) -> dict[str, Any]:
    """Record the selected calculation; a USD observation never implies FX."""
    reported = reported or ReportedCost()
    kimi_quote = model_id == KIMI_MODEL
    price = _KIMI_LLMGW_PRICE if kimi_quote else PRICE_TABLE[model_id]
    tariff = {
        "rub_per_1k_in": str(price.rub_per_1k_in),
        "rub_per_1k_out": str(price.rub_per_1k_out),
        "cache_read_factor": str(price.cache_read_factor),
        "cache_write_factor": str(cache_write_factor) if cache_write_factor is not None else None,
        "quantum_rub": str(_QUANT),
    }
    revision = {
        "formula": "token-cache-rub-v1",
        "prices": {k: [str(v.rub_per_1k_in), str(v.rub_per_1k_out)] for k, v in PRICE_TABLE.items()},
        "cache_read_factor": str(price.cache_read_factor),
        "cache_write_factor": str(cache_write_factor),
        "quantum_rub": str(_QUANT),
    }
    if kimi_quote:
        revision = {
            "source": _KIMI_LLMGW_QUOTE_URL, "date": _KIMI_LLMGW_QUOTE_DATE,
            "model": model_id, "tariff": tariff,
        }
    evidence = {
        "schema_version": 1,
        "basis": "provider_reported_rub" if reported.cost_rub is not None else
        "local_token_estimate" if estimated_tokens else
        "provider_catalog_estimate" if kimi_quote else "token_tariff",
        "effective_cost_rub": str(reported.cost_rub if reported.cost_rub is not None else calculated_rub),
        "calculated_cost_rub": str(calculated_rub) if calculated_rub is not None else None,
        "reported_cost_rub": str(reported.cost_rub) if reported.cost_rub is not None else None,
        "provider_cost_usd": str(reported.cost_usd) if reported.cost_usd is not None else None,
        "rub_source": reported.rub_source,
        "usd_source": reported.usd_source,
        "tariff_revision": hashlib.sha256(json.dumps(revision, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
        "tariff": tariff,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cache_read_tokens": cache_read_tokens,
        "cache_write_tokens": cache_write_tokens,
    }
    if kimi_quote and cache_write_factor is None:
        evidence.update(schema_version=2, provider_scope="llmgw", tariff_source=_KIMI_LLMGW_TARIFF_SOURCE)
    return validate_cost_provenance(evidence)


def validate_cost_provenance(
    evidence: dict[str, Any], *, cost_rub: Decimal | None = None,
) -> dict[str, Any]:
    """A closed receipt shape, without arbitrary headers, bodies or identifiers."""
    keys = {"schema_version", "basis", "effective_cost_rub", "calculated_cost_rub",
            "reported_cost_rub", "provider_cost_usd", "rub_source", "usd_source",
            "tariff_revision", "tariff", "tokens_in", "tokens_out", "cache_read_tokens", "cache_write_tokens"}
    tariff_keys = {"rub_per_1k_in", "rub_per_1k_out", "cache_read_factor", "cache_write_factor", "quantum_rub"}
    version = evidence.get("schema_version")
    if version == 2:
        keys |= {"provider_scope", "tariff_source"}
    if set(evidence) != keys or type(version) is not int or version not in {1, 2}:
        raise ValueError("Invalid cost provenance shape")
    aitunnel_receipt_only = False
    if version == 2:
        identity = (evidence["provider_scope"], evidence["tariff_source"])
        aitunnel_receipt_only = (
            identity[0] == "aitunnel" and identity[1] in _AITUNNEL_RECEIPT_SOURCES.values()
        )
        aitunnel_receipt = (
            aitunnel_receipt_only and evidence["basis"] == "provider_reported_rub"
            and evidence["rub_source"] == "usage:cost_rub"
            and evidence["usd_source"] in (None, "usage:cost_usd")
            and _aitunnel_receipt_rub(evidence["reported_cost_rub"]) is not None
            and all(evidence[key] is None for key in (
                "calculated_cost_rub", "tariff", "tariff_revision",
            ))
        )
        aitunnel = (identity == ("aitunnel", _AITUNNEL_TARIFF_SOURCE)
                    and evidence["rub_source"] in (None, "usage:cost_rub")
                    and evidence["usd_source"] in (None, "usage:cost_usd"))
        kimi = (identity == ("llmgw", _KIMI_LLMGW_TARIFF_SOURCE)
                and evidence["basis"] == "provider_reported_rub"
                and evidence["calculated_cost_rub"] is None
                and type(evidence["cache_write_tokens"]) is int and evidence["cache_write_tokens"] > 0
                and (_finite_cost(evidence["reported_cost_rub"]) or Decimal(0)) > 0)
        if not (aitunnel or kimi or aitunnel_receipt):
            raise ValueError("Invalid provider cost provenance")
    if evidence["basis"] not in {"provider_reported_rub", "token_tariff", "local_token_estimate", "provider_catalog_estimate"}:
        raise ValueError("Invalid cost provenance basis")
    if evidence["rub_source"] not in (*_RUB_SOURCES, None) or evidence["usd_source"] not in (*_USD_SOURCES, None):
        raise ValueError("Invalid cost provenance source")
    for key in ("effective_cost_rub", "calculated_cost_rub", "reported_cost_rub", "provider_cost_usd"):
        value = evidence[key]
        if value is None and (key in {"reported_cost_rub", "provider_cost_usd"}
                or (version == 2 and key == "calculated_cost_rub"
                    and evidence["basis"] == "provider_reported_rub")):
            continue
        if not isinstance(value, str) or _finite_cost(value) is None or len(value) > 80:
            raise ValueError("Invalid cost provenance amount")
    if cost_rub is not None and _finite_cost(evidence["effective_cost_rub"]) != cost_rub:
        raise ValueError("Cost provenance does not match receipt")
    if (evidence["reported_cost_rub"] is None) != (evidence["rub_source"] is None) or (evidence["provider_cost_usd"] is None) != (evidence["usd_source"] is None):
        raise ValueError("Cost provenance source missing")
    if (evidence["basis"] == "provider_reported_rub") != (evidence["reported_cost_rub"] is not None):
        raise ValueError("Cost provenance basis mismatch")
    effective = evidence["reported_cost_rub"] if evidence["basis"] == "provider_reported_rub" else evidence["calculated_cost_rub"]
    if _finite_cost(evidence["effective_cost_rub"]) != _finite_cost(effective):
        raise ValueError("Cost provenance selected amount mismatch")
    for key in ("tokens_in", "tokens_out", "cache_read_tokens", "cache_write_tokens"):
        if type(evidence[key]) is not int or evidence[key] < 0:
            raise ValueError("Invalid cost provenance tokens")
    if not aitunnel_receipt_only:
        tariff = evidence["tariff"]
        if not isinstance(tariff, dict) or set(tariff) != tariff_keys or any(
            (not isinstance(v, str) or len(v) > 80 or _finite_cost(v) is None)
            and not (version == 2 and k == "cache_write_factor" and v is None)
            for k, v in tariff.items()
        ):
            raise ValueError("Invalid cost provenance tariff")
        revision = evidence["tariff_revision"]
        if not isinstance(revision, str) or len(revision) != 64 or any(
            c not in "0123456789abcdef" for c in revision
        ):
            raise ValueError("Invalid cost provenance revision")
    # JSON roundtrip detaches mutable callers and bounds the persisted payload.
    serialized = json.dumps(evidence, sort_keys=True, separators=(",", ":"))
    if len(serialized) > 4096:
        raise ValueError("Cost provenance too large")
    return cast(dict[str, Any], json.loads(serialized))


_CATALOG_URL = "https://app.llmgw.ru/api/v1/models/models-with-pricing"
# Exact provider catalog identities, never inferred by stripping a prefix.
_CATALOG_MODEL_IDS = {
    "google/gemini-3.1-pro-preview-customtools": "gemini-3.1-pro-preview-customtools",
    "anthropic/claude-sonnet-5": "claude-sonnet-5",
    "anthropic/claude-sonnet-5.5": "claude-sonnet-5.5",
    "~anthropic/claude-sonnet-latest": "~anthropic/claude-sonnet-latest",
    "openai/gpt-6.2-sol": "gpt-6.2-sol",
    SOL_LATEST_MODEL: SOL_LATEST_MODEL,
    ASTRA_MODEL: ASTRA_MODEL,
}
_CATALOG_TTL = 15.0
_catalog_cache: tuple[float, dict[str, tuple[Decimal, Decimal, Decimal]]] | None = None
_catalog_lock: asyncio.Lock | None = None


def _parse_catalog_prices(data: Any) -> dict[str, tuple[Decimal, Decimal, Decimal]]:
    """Accept only exact, non-tiered text quotes in RUB per million tokens."""
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return {}
    quotes: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
    for item in data["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("model_name"), str):
            continue
        model = _CATALOG_MODEL_IDS.get(item["model_name"])
        if model is None or model not in PRICE_TABLE:
            continue
        price = item.get("pricing")
        if not isinstance(price, dict) or price.get("currency") != "RUB" or price.get("unit") != "1M_tokens":
            continue
        fields = ("input_rub_per_mtok", "output_rub_per_mtok", "cached_input_rub_per_mtok")
        amounts = [_finite_cost(price.get(key)) for key in fields]
        if any(v is None or v > Decimal("1000000000") or len(str(v)) > 60 or
               cast(int, v.as_tuple().exponent) < -12
               for v in amounts):
            continue
        input_rate, output_rate, cached_rate = cast(tuple[Decimal, Decimal, Decimal], tuple(amounts))
        if cached_rate > input_rate or not isinstance(price.get("rates"), list):
            continue
        expected = dict(zip(("input_text", "output_text", "cached_input"), (input_rate, output_rate, cached_rate), strict=True))
        seen: set[str] = set()
        valid = True
        for rate in price["rates"]:
            if not isinstance(rate, dict):
                valid = False
                break
            kind = rate.get("billable")
            if not isinstance(kind, str):
                valid = False
                break
            if kind not in expected:
                continue  # Non-token modalities do not enter text billing.
            if (kind in seen or rate.get("unit") != "token" or
                _finite_cost(rate.get("quantity")) != Decimal("1000000") or
                rate.get("variant") != "" or rate.get("is_from_price") is not False or
                _finite_cost(rate.get("price_rub")) != expected[kind]):
                valid = False
                break
            seen.add(kind)
        if valid and seen == set(expected):
            quotes[model] = (input_rate, output_rate, cached_rate)
    return quotes


async def _fetch_catalog_prices() -> dict[str, tuple[Decimal, Decimal, Decimal]]:
    """Public endpoint only: no API key, redirects, unbounded body or wait."""
    try:
        async with asyncio.timeout(3):
            async with httpx.AsyncClient(timeout=3, follow_redirects=False) as client:
                async with client.stream("GET", _CATALOG_URL, params={"limit": 200}) as response:
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 1024 * 1024:
                            return {}
        return _parse_catalog_prices(json.loads(body))
    except (httpx.HTTPError, TimeoutError, ValueError):
        return {}


async def _catalog_prices() -> dict[str, tuple[Decimal, Decimal, Decimal]]:
    global _catalog_cache, _catalog_lock
    if _catalog_lock is None:
        _catalog_lock = asyncio.Lock()
    async with _catalog_lock:
        if _catalog_cache is not None and time.monotonic() - _catalog_cache[0] < _CATALOG_TTL:
            return _catalog_cache[1]
        quotes = await _fetch_catalog_prices()
        _catalog_cache = (time.monotonic(), quotes)
        return quotes


async def resolve_request_cost(
    model_id: str, *, tokens_in: int, tokens_out: int,
    cache_read_tokens: int = 0, cache_write_tokens: int = 0,
    reported: ReportedCost | None = None, estimated_tokens: bool = False,
    cache_write_factor: Decimal | None = None,
    provider_scope: str = "llmgw",
) -> tuple[Decimal, dict[str, Any]]:
    """Select an actual receipt or a transparently identified immutable estimate."""
    _validate_provider_scope(provider_scope)
    if provider_scope == "aitunnel":
        return _aitunnel_request_cost(model_id, tokens_in=tokens_in, tokens_out=tokens_out,
            cache_read_tokens=cache_read_tokens, cache_write_tokens=cache_write_tokens,
            reported=reported, estimated_tokens=estimated_tokens)
    if model_id == KIMI_MODEL:
        if cache_write_tokens:
            received = _finite_cost(reported.cost_rub) if reported is not None else None
            if received is None or received <= 0 or estimated_tokens:
                raise ValueError("Kimi cache write tariff is unverified")
            return received, cost_provenance(
                model_id, None, reported, tokens_in=tokens_in, tokens_out=tokens_out,
                cache_read_tokens=cache_read_tokens, cache_write_tokens=cache_write_tokens,
                cache_write_factor=None,
            )
        local = _calculate_with_price(
            _KIMI_LLMGW_PRICE, tokens_in, tokens_out, cache_read_tokens, 0,
            cache_write_factor=Decimal(0),
        )
        evidence = cost_provenance(
            model_id, local, reported, tokens_in=tokens_in, tokens_out=tokens_out,
            cache_read_tokens=cache_read_tokens, estimated_tokens=estimated_tokens,
            cache_write_factor=Decimal(0),
        )
        return reported.cost_rub if reported and reported.cost_rub is not None else local, evidence
    # Anthropic documents 5m writes at 1.25x and 1h writes at 2x. The caller
    # selects a factor only from the cache controls actually sent upstream;
    # mixed/unknown policies do not acquire a fabricated current quote.
    known_write_factor = (
        cache_write_factor if model_id in {"claude-sonnet-5", "claude-sonnet-5.5", "~anthropic/claude-sonnet-latest"}
        and isinstance(cache_write_factor, Decimal) and cache_write_factor.is_finite()
        and cache_write_factor in {Decimal("1.25"), Decimal("2")} else None
    )
    write_factor = known_write_factor or _CACHE_WRITE_RATE
    local = calculate_cost_rub(model_id, tokens_in, tokens_out, cache_read_tokens, cache_write_tokens,
                               cache_write_factor=write_factor)
    evidence = cost_provenance(model_id, local, reported, tokens_in=tokens_in,
        tokens_out=tokens_out, cache_read_tokens=cache_read_tokens,
        cache_write_tokens=cache_write_tokens, estimated_tokens=estimated_tokens,
        cache_write_factor=write_factor)
    if reported is not None and reported.cost_rub is not None:
        return reported.cost_rub, evidence
    if estimated_tokens or (cache_write_tokens and known_write_factor is None):
        return local, evidence
    quote = (await _catalog_prices()).get(model_id)
    if quote is None:
        return local, evidence
    input_rate, output_rate, cached_rate = quote
    cached = min(cache_read_tokens, tokens_in)
    writes = min(cache_write_tokens, tokens_in - cached)
    cost = ((Decimal(tokens_in - cached - writes) * input_rate + Decimal(cached) * cached_rate +
             Decimal(writes) * input_rate * write_factor +
             Decimal(tokens_out) * output_rate) / Decimal("1000000")).quantize(_QUANT)
    tariff = {
        "rub_per_1k_in": str(input_rate / _PER_1K),
        "rub_per_1k_out": str(output_rate / _PER_1K),
        "cache_read_factor": str(cached_rate / input_rate if input_rate else Decimal(0)),
        "cache_write_factor": str(write_factor) if writes else "0",
        "quantum_rub": str(_QUANT),
    }
    evidence.update(basis="provider_catalog_estimate", effective_cost_rub=str(cost),
                    calculated_cost_rub=str(cost), tariff=tariff,
                    tariff_revision=hashlib.sha256(json.dumps({"source": _CATALOG_URL,
                        "formula": "public-rub-mtok-v2-cache-ttl", "tariff": tariff},
                        sort_keys=True, separators=(",", ":")).encode()).hexdigest())
    return cost, validate_cost_provenance(evidence, cost_rub=cost)


def _aitunnel_request_cost(
    model_id: str, *, tokens_in: int, tokens_out: int, cache_read_tokens: int,
    cache_write_tokens: int, reported: ReportedCost | None, estimated_tokens: bool,
) -> tuple[Decimal, dict[str, Any]]:
    """Use the provider receipt and keep Sonnet's established tariff fallback."""
    tariff_source = _AITUNNEL_RECEIPT_SOURCES.get(model_id)
    if tariff_source is None and model_id != "claude-sonnet-5.5":
        raise ModelNotFoundError("Unsupported AI Tunnel text model")
    if any(type(v) is not int or v < 0 for v in
           (tokens_in, tokens_out, cache_read_tokens, cache_write_tokens)):
        raise ValueError("token counts must be non-negative integers")
    reported = reported or ReportedCost()
    provider_rub = reported.cost_rub
    local = None
    tariff: dict[str, str | None] | None = None
    tariff_revision = None
    if tariff_source is not None:
        provider_rub = _aitunnel_receipt_rub(provider_rub)
        if provider_rub is None or reported.rub_source != "usage:cost_rub":
            raise ValueError(f"AI Tunnel {model_id} requires a positive usage.cost_rub receipt")
    else:
        if cache_write_tokens:
            if provider_rub is None:
                raise ValueError("AI Tunnel cache write tariff is unverified")
        else:
            local = _calculate_with_price(_AITUNNEL_PRICE, tokens_in, tokens_out,
                                          cache_read_tokens, 0, cache_write_factor=Decimal(0))
        tariff_source = _AITUNNEL_TARIFF_SOURCE
        tariff = {
            "rub_per_1k_in": str(_AITUNNEL_PRICE.rub_per_1k_in),
            "rub_per_1k_out": str(_AITUNNEL_PRICE.rub_per_1k_out),
            "cache_read_factor": str(_AITUNNEL_PRICE.cache_read_factor),
            "cache_write_factor": None,
            "quantum_rub": str(_QUANT),
        }
        revision = {"source": tariff_source, "provider_scope": "aitunnel",
                    "model": model_id, "tariff": tariff}
        tariff_revision = hashlib.sha256(json.dumps(
            revision, sort_keys=True, separators=(",", ":"),
        ).encode()).hexdigest()
    effective = provider_rub if provider_rub is not None else local
    if effective is None:
        raise ValueError("AI Tunnel cost is unavailable")
    evidence = {
        "schema_version": 2, "provider_scope": "aitunnel",
        "tariff_source": tariff_source,
        "basis": "provider_reported_rub" if provider_rub is not None else
                 "local_token_estimate" if estimated_tokens else "provider_catalog_estimate",
        "effective_cost_rub": str(effective),
        "calculated_cost_rub": str(local) if local is not None else None,
        "reported_cost_rub": str(provider_rub) if provider_rub is not None else None,
        "provider_cost_usd": str(reported.cost_usd) if reported.cost_usd is not None else None,
        "rub_source": reported.rub_source, "usd_source": reported.usd_source,
        "tariff_revision": tariff_revision, "tariff": tariff,
        "tokens_in": tokens_in, "tokens_out": tokens_out,
        "cache_read_tokens": cache_read_tokens, "cache_write_tokens": cache_write_tokens,
    }
    return effective, validate_cost_provenance(evidence, cost_rub=effective)


def calculate_cost_rub(
    model_id: str,
    tokens_in: int,
    tokens_out: int,
    cached_tokens: int = 0,
    cache_write_tokens: int = 0,
    *, cache_write_factor: Decimal = _CACHE_WRITE_RATE,
) -> Decimal:
    """RUB cost for a request, quantized to 4 decimal places.

    ``cached_tokens`` (≤ ``tokens_in``) are the prompt tokens the provider served
    from its context cache; they bill at the model's cache-read factor.
    Default 0 → identical to the pre-cache behaviour.
    """
    if tokens_in < 0 or tokens_out < 0 or cached_tokens < 0 or cache_write_tokens < 0:
        raise ValueError("token counts must be non-negative")
    try:
        price = PRICE_TABLE[model_id]
    except KeyError as exc:
        raise ModelNotFoundError(f"Unknown model_id: {model_id}") from exc

    return _calculate_with_price(price, tokens_in, tokens_out, cached_tokens,
                                 cache_write_tokens, cache_write_factor=cache_write_factor)


def _calculate_with_price(
    price: ModelPrice, tokens_in: int, tokens_out: int, cached_tokens: int,
    cache_write_tokens: int, *, cache_write_factor: Decimal,
) -> Decimal:
    """Shared arithmetic only; choosing a provider's tariff stays explicit."""

    # A cache hit is a subset of the prompt; never let a bad upstream count make
    # cached exceed the total in (which would underbill into negatives).
    cached = min(cached_tokens, tokens_in)
    cache_write = min(cache_write_tokens, tokens_in - cached)
    fresh_in = tokens_in - cached - cache_write
    cost = (
        Decimal(fresh_in) * price.rub_per_1k_in
        + Decimal(cached) * price.rub_per_1k_in * price.cache_read_factor
        + Decimal(cache_write) * price.rub_per_1k_in * cache_write_factor
        + Decimal(tokens_out) * price.rub_per_1k_out
    ) / _PER_1K
    return cost.quantize(_QUANT)


@dataclass(frozen=True, slots=True)
class _ModelMeta:
    display_name: str
    provider: str
    context_window: int
    recommended_for: tuple[str, ...]


_MODEL_META: Mapping[str, _ModelMeta] = {
    "gemini-3.1-pro-preview-customtools": _ModelMeta(
        "Gemini 3.1 Pro Preview Custom Tools",
        "google",
        1_048_576,
        ("agentic", "coding", "multimodal"),
    ),
    "claude-sonnet-5": _ModelMeta(
        "Claude Sonnet 5",
        "anthropic",
        1_000_000,
        ("agentic", "coding", "tool-use", "multimodal"),
    ),
    "claude-sonnet-5.5": _ModelMeta(
        "Claude Sonnet 5.5", "anthropic", 1_000_000,
        ("agentic", "coding", "tool-use", "multimodal"),
    ),
    "~anthropic/claude-sonnet-latest": _ModelMeta(
        "Claude Sonnet Latest", "anthropic", 1_000_000,
        ("agentic", "coding", "tool-use", "multimodal"),
    ),
    "gpt-6.2-sol": _ModelMeta(
        "GPT-6.2 Sol", "openai", 1_050_000,
        ("agentic", "coding", "multimodal"),
    ),
    SOL_LATEST_MODEL: _ModelMeta(
        "GPT Sol Latest", "openai", 1_050_000, ("coding", "multimodal"),
    ),
    ASTRA_MODEL: _ModelMeta(
        "GPT-6.3 Astra", "openai", 1_050_000, ("coding", "multimodal"),
    ),
}


def list_models() -> list[dict[str, object]]:
    """Return public model catalog matching the contract Model type."""
    out: list[dict[str, object]] = []
    for model_id, price in PRICE_TABLE.items():
        meta = _MODEL_META[model_id]
        out.append(
            {
                "id": model_id,
                "display_name": meta.display_name,
                "provider": meta.provider,
                "price_rub_per_1k_in": float(price.rub_per_1k_in),
                "price_rub_per_1k_out": float(price.rub_per_1k_out),
                "context_window": meta.context_window,
                "recommended_for": list(meta.recommended_for),
            }
        )
    return out
