"""Anthropic-shaped native agent endpoint backed by llmgw OpenAI tools.

The API agent speaks Anthropic Messages because its transcript uses
``tool_use`` / ``tool_result`` blocks. llmgw documents an OpenAI-compatible
``/chat/completions`` surface, including function calling. This adapter converts
requests and responses at the gateway boundary so the agent loop remains stable
with LLMGW as primary and the separately admitted AI Tunnel backup.

Thinking blocks from historical transcripts are intentionally omitted when
building the OpenAI request: llmgw does not document Anthropic thinking
signatures. Kimi assistant turns use a private provider-bound carrier instead.
Tool IDs and results stay in the shared Anthropic-shaped transcript.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast
from uuid import UUID, uuid4

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Request, Response

from yleum_gateway.core.config import get_settings
from yleum_gateway.core.errors import (
    BillingReconciliationRequiredError,
    DispatchDeadlineError,
    GatewayError,
    WalletEmptyError,
)
from yleum_gateway.core.runner_auth import (
    RunnerAuthConfigError,
    RunnerAuthError,
    RunnerClaims,
    RunnerReplayError,
    RunnerReplayUnavailableError,
    consume_runner_jti,
    validate_runner_metadata,
    verify_runner_bearer_header,
)
from yleum_gateway.providers import inflight_budget, llmgw
from yleum_gateway.providers.native_stream import (
    RECEIPT_RESERVE_SECONDS,
    StreamReceiptError,
    aitunnel_output_cap,
    collect_response,
    collected_stream_payload,
    open_aitunnel_response,
    open_timed_response,
    provider_request_deadline,
    stream_outcome_diagnostics,
    transport_diagnostics,
)
from yleum_gateway.providers.rate_limit import bounded_error_body, refusal_retry_candidate
from yleum_gateway.services import billing, file_logger, generation_attempts, text_failover
from yleum_gateway.services import provider_calls as provider_calls
from yleum_gateway.services.cache_pricing import anthropic_cache_write_factor
from yleum_gateway.services.generation_credit_guard import KIMI_PILOT_STAGES, KIMI_REPAIR_STAGE
from yleum_gateway.services.generation_identity import GenerationProviderIdentity
from yleum_gateway.services.kimi_native import (
    KIMI_LLMGW_MODEL,
    KIMI_MODEL,
    KimiNativeSession,
    assistant_text,
    restore_history,
)
from yleum_gateway.services.model_router import is_supported, native_messages_route, slug_to_omnia
from yleum_gateway.services.native_request_validation import (
    NativeRequestValidationError,
    validate_native_chat_request,
)
from yleum_gateway.services.output_budget import (
    is_openai_reasoning_model,
    output_tokens,
    uses_provider_output_default,
)
from yleum_gateway.services.output_stop import output_stop_error
from yleum_gateway.services.payload_limits import provider_payload_rejection
from yleum_gateway.services.pricing import (
    ReportedCost,
    calculate_cost_rub,
    read_reported_cost,
    resolve_request_cost,
)
from yleum_gateway.services.provider_failure_diagnostics import record_provider_failure
from yleum_gateway.services.provider_receipt_cleanup import (
    await_provider_receipt as _await_provider_receipt,
)
from yleum_gateway.services.provider_validation_diagnostics import provider_validation_scope
from yleum_gateway.services.receipt_evidence import aitunnel_request_id, receipt_evidence

log = structlog.get_logger(__name__)
router = APIRouter()

_TIMEOUT_S = 240.0
_REQUEST_ERROR_MESSAGES = {
    "invalid_request_error": "Provider rejected an invalid request",
    "request_too_large": "Provider rejected an oversized request",
}
_NATIVE_LOG_STAGES = {"build_plan", "native_agent", "verification", "source_repair"}
_NATIVE_TRANSCRIPT_REPAIR_REASONS = frozenset({
    "invalid_message_content",
    "unresolved_tool_calls", "missing_tool_result_id", "unexpected_tool_result",
    "duplicate_tool_call_id", "missing_tool_call_id", "missing_tool_call_name",
    "invalid_tool_arguments_type", "invalid_tool_arguments_json", "non_object_tool_arguments",
    "invalid_tool_calls",
})


def _request_error_type(response: httpx.Response) -> str | None:
    """Preserve bounded, explicit request-error types without provider text."""
    if response.status_code not in {400, 413, 422} or len(response.content) > 16_384:
        return None
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return None
    kinds = {
        value for field in ("type", "code")
        if isinstance(value := error.get(field), str) and value in _REQUEST_ERROR_MESSAGES
    }
    return next(iter(kinds)) if len(kinds) == 1 else None


def _err(
    status: int, err_type: str, message: str, *, details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> Response:
    error: dict[str, Any] = {"type": err_type, "message": message}
    if details is not None:
        error["details"] = details
    return Response(
        content=json.dumps({"type": "error", "error": error}),
        status_code=status,
        media_type="application/json",
        headers=headers,
    )


def _native_log_fields(scope: dict[str, Any], retry_count: int) -> dict[str, str | int | None]:
    stage = scope.get("stage")
    route = scope.get("route")
    return {
        "route": route if route in ("/v1/messages", "/v1/project-cell/messages") else None,
        **{field: str(value) if isinstance(value := scope.get(field), UUID) else None
           for field in ("project_id", "run_id", "message_id")},
        "stage": stage if isinstance(stage, str) and stage in _NATIVE_LOG_STAGES else "unknown",
        "retry_count": retry_count,
    }


def _native_request_rejected(
    message: str, *, phase: str, reason: str, scope: dict[str, Any],
    field: str | None = None, retry_count: int = 0, details: dict[str, Any] | None = None,
) -> Response:
    log.warning(
        "native_messages.request_rejected", http_status=400, error_origin="gateway",
        phase=phase, reason=reason, field=field, **_native_log_fields(scope, retry_count),
    )
    return _err(400, "invalid_request_error", message, details=details)


def _unconfirmed_provider_outcome(
    upstream_status: int | None = None, *, provider_scope: str | None = None,
    provider_call_id: UUID | None = None, transport_stage: str | None = None,
    transport_evidence: dict[str, Any] | None = None,
) -> Response:
    """Known HTTP status is diagnostic evidence, never replay permission."""
    details: dict[str, Any] = {}
    if type(upstream_status) is int and 400 <= upstream_status <= 599:
        details["upstream_http_status"] = upstream_status
    if provider_scope in {"llmgw", "aitunnel"}:
        details["provider_scope"] = provider_scope
    if isinstance(provider_call_id, UUID):
        details["provider_call_id"] = str(provider_call_id)
    if transport_stage in {"connect", "sending", "awaiting_headers", "headers", "body", "complete"}:
        details["transport_stage"] = transport_stage
    stream_outcome = stream_outcome_diagnostics(transport_evidence or {}, provider_scope=provider_scope)
    if stream_outcome:
        details.update(stream_outcome, retry_safe=False)
    if details:
        details["provider_charge_ambiguous"] = True
        if "upstream_http_status" in details:
            details["retry_safe"] = False
    return _err(
        503, "billing_unavailable", "Provider request outcome could not be confirmed",
        details=details or None,
    )


def _exhausted_provider_response() -> Response:
    error = text_failover.exhausted_error()
    return _err(error.http_status, error.code, error.message, details=error.details)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(
        str(block.get("text", ""))
        for block in content
        if isinstance(block, dict) and block.get("type") == "text" and block.get("text")
    )


def _openai_text_content(
    content: Any, *, field: str, preserve_cache_control: bool = True,
) -> str | list[dict[str, Any]]:
    """Keep Anthropic cache breakpoints while adapting text blocks.

    llmgw accepts OpenAI content arrays. LiteLLM-compatible Anthropic routes read
    ``cache_control`` from those text blocks, so flattening them to a string (the
    old behaviour) silently disabled provider prefix caching on every agent turn.
    Private reference images use validated inline bytes; remote URLs are refused.
    Tool turns are adapted separately.
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    blocks: list[dict[str, Any]] = []
    for index, block in enumerate(content):
        if isinstance(block, dict) and block.get("type") == "image":
            import base64
            import binascii

            source = block.get("source")
            if (not isinstance(source, dict) or source.get("type") != "base64"
                    or source.get("media_type") not in {"image/png", "image/jpeg", "image/webp"}
                    or not isinstance(source.get("data"), str)
                    or not 0 < len(source["data"]) <= 6_990_508):
                raise NativeRequestValidationError(
                    "invalid_reference_image_source", f"{field}[{index}].source",
                    message="invalid reference image source",
                )
            try:
                decoded = base64.b64decode(source["data"], validate=True)
            except (ValueError, binascii.Error):
                raise NativeRequestValidationError(
                    "invalid_reference_image_encoding", f"{field}[{index}].source.data",
                    message="invalid reference image encoding",
                ) from None
            if not 0 < len(decoded) <= 5 * 1024 * 1024:
                raise NativeRequestValidationError(
                    "reference_image_too_large", f"{field}[{index}].source.data",
                    message="reference image exceeds size limit",
                )
            adapted_image: dict[str, Any] = {"type": "image_url", "image_url": {
                "url": f"data:{source['media_type']};base64,{source['data']}",
            }}
            if preserve_cache_control and isinstance(block.get("cache_control"), dict):
                adapted_image["cache_control"] = dict(block["cache_control"])
            blocks.append(adapted_image)
            continue
        if not isinstance(block, dict) or block.get("type") != "text":
            continue
        text = str(block.get("text") or "")
        if not text:
            continue
        adapted: dict[str, Any] = {"type": "text", "text": text}
        if preserve_cache_control and isinstance(block.get("cache_control"), dict):
            adapted["cache_control"] = dict(block["cache_control"])
        blocks.append(adapted)
    if not blocks:
        return ""
    if any("cache_control" in block or block["type"] == "image_url" for block in blocks):
        return blocks
    return "\n".join(str(block["text"]) for block in blocks)


def _openai_messages(
    body: dict[str, Any], *, kimi: KimiNativeSession | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    restore_history(kimi, "system", body.get("system"), [], "system")
    # Kimi has provider-managed prefix caching. Claude breakpoints are only for
    # the compatible Anthropic routes and are not part of Kimi's request shape.
    preserve_cache_control = kimi is None
    system = _openai_text_content(
        body.get("system"), field="system", preserve_cache_control=preserve_cache_control,
    )
    if system:
        out.append({"role": "system", "content": system})

    raw_messages = body.get("messages")
    if not isinstance(raw_messages, list):
        raise NativeRequestValidationError(
            "invalid_message_list", "messages", message="messages must be an array",
        )

    for index, message in enumerate(raw_messages):
        field = f"messages[{index}]"
        if not isinstance(message, dict):
            raise NativeRequestValidationError(
                "invalid_message", field, message="each message must be an object",
            )
        role = message.get("role")
        content = message.get("content", "")

        if role == "assistant":
            if kimi is None:
                text = _openai_text_content(content, field=f"{field}.content") or None
            else:
                text = assistant_text(content, f"{field}.content")
            tool_calls: list[dict[str, Any]] = []
            if isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    tool_calls.append(
                        {
                            "id": str(block.get("id") or f"call_{uuid4().hex}"),
                            "type": "function",
                            "function": {
                                "name": str(block.get("name") or ""),
                                "arguments": json.dumps(
                                    block.get("input") or {}, ensure_ascii=False
                                ),
                            },
                        }
                    )
            item: dict[str, Any] = {
                "role": "assistant",
                "content": text,
            }
            if tool_calls:
                item["tool_calls"] = tool_calls
            item.update(restore_history(
                kimi, role, content, tool_calls, f"{field}.content",
                text=text if isinstance(text, str) else None,
            ))
            out.append(item)
            continue

        restore_history(kimi, role, content, [], f"{field}.content")
        if role != "user":
            raise NativeRequestValidationError(
                "unsupported_message_role", f"{field}.role", message=f"unsupported role: {role}",
            )

        if isinstance(content, str):
            out.append({"role": "user", "content": content})
            continue
        if not isinstance(content, list):
            raise NativeRequestValidationError(
                "invalid_message_content", f"{field}.content",
                message="message content must be text or an array",
            )

        text = _openai_text_content(
            content, field=f"{field}.content", preserve_cache_control=preserve_cache_control,
        )
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            result_content = _text(block.get("content")) or str(block.get("content") or "")
            if block.get("is_error") is True:
                # OpenAI tool messages have no is_error field. Keep its meaning
                # explicit in content, rather than silently treating failure as success.
                result_content = f"TOOL_ERROR: {result_content}"
            tool_result: dict[str, Any] = {
                "role": "tool",
                "tool_call_id": str(block.get("tool_use_id") or ""),
                "content": result_content,
            }
            # The native loop puts its moving prefix breakpoint on the last
            # tool_result. LiteLLM understands cache_control at message level,
            # so carry it across instead of silently dropping the main cache.
            if preserve_cache_control and isinstance(block.get("cache_control"), dict):
                tool_result["cache_control"] = dict(block["cache_control"])
            out.append(tool_result)
        # Resolve every preceding assistant tool call before adding feedback.
        # Native turns append loop/repair guidance after tool_result blocks;
        # putting that user message first breaks the OpenAI tool-call sequence.
        if text:
            out.append({"role": "user", "content": text})
    return out


def _openai_tools(raw: Any, *, preserve_cache_control: bool = True) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    tools: list[dict[str, Any]] = []
    for tool in raw:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        function: dict[str, Any] = {
            "name": str(tool["name"]),
            "description": str(tool.get("description") or ""),
            "parameters": tool.get("input_schema")
            if isinstance(tool.get("input_schema"), dict)
            else {"type": "object", "properties": {}},
        }
        item: dict[str, Any] = {"type": "function", "function": function}
        # LiteLLM reads tool cache_control beside `type`/`function`, matching
        # the OpenAI extension it converts to Anthropic's cached tool block.
        if preserve_cache_control and isinstance(tool.get("cache_control"), dict):
            item["cache_control"] = dict(tool["cache_control"])
        tools.append(item)
    return tools


def _openai_tool_choice(raw: Any) -> Any:
    if not isinstance(raw, dict):
        return "auto"
    choice_type = raw.get("type")
    if choice_type == "any":
        return "required"
    if choice_type == "tool" and raw.get("name"):
        return {
            "type": "function",
            "function": {"name": str(raw["name"])},
        }
    return "auto"


class _InvalidUsageReceipt(ValueError):
    """A paid response has no trustworthy token totals for settlement."""


def _receipt_token_count(value: object) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            value = int(value)
        except ValueError as exc:
            raise _InvalidUsageReceipt("Invalid provider token receipt") from exc
    if type(value) is not int or value < 0:
        raise _InvalidUsageReceipt("Invalid provider token receipt")
    return value


def _matching_cache_token_count(*aliases: object) -> int:
    counts = {_receipt_token_count(value) for value in aliases if value is not None}
    if len(counts) > 1:
        raise _InvalidUsageReceipt("Conflicting Kimi cache token counters")
    return next(iter(counts), 0)


def _native_usage(raw: Any, *, strict_cache: bool = False) -> dict[str, int]:
    if not isinstance(raw, dict):
        raise _InvalidUsageReceipt("Missing provider token receipt")
    usage = dict(raw)
    tokens_in = _receipt_token_count(usage.get("prompt_tokens"))
    tokens_out = _receipt_token_count(usage.get("completion_tokens"))
    if strict_cache:
        details = usage.get("prompt_tokens_details")
        if details is None:
            details = {}
        if not isinstance(details, dict):
            raise _InvalidUsageReceipt("Invalid Kimi cache token receipt")
        cached = _matching_cache_token_count(
            details.get("cached_tokens"), usage.get("prompt_cache_hit_tokens"),
            usage.get("cache_read_input_tokens"),
        )
        written = _matching_cache_token_count(
            details.get("cache_write_tokens"), details.get("cache_creation_tokens"),
            usage.get("cache_creation_input_tokens"),
        )
        # Kimi's unknown cache-write tariff must never be masked by clamping.
        if cached + written > tokens_in:
            raise _InvalidUsageReceipt("Kimi cache tokens exceed input tokens")
        return {
            "input_tokens": tokens_in,
            "output_tokens": tokens_out,
            "cache_read_input_tokens": cached,
            "cache_creation_input_tokens": written,
        }
    usage.update(prompt_tokens=tokens_in, completion_tokens=tokens_out)
    normalized, _ = llmgw.normalize_usage(usage, 0, 0)
    return {
        "input_tokens": normalized["prompt_tokens"],
        "output_tokens": normalized["completion_tokens"],
        "cache_read_input_tokens": normalized["prompt_cache_hit_tokens"],
        "cache_creation_input_tokens": normalized["cache_creation_input_tokens"],
    }


def _standard_response_content(message: dict[str, Any]) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    text = message.get("content")
    if isinstance(text, str) and text:
        content.append({"type": "text", "text": text})

    tool_calls = message.get("tool_calls") or []
    if isinstance(tool_calls, list):
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            function = call.get("function") or {}
            if not isinstance(function, dict):
                continue
            arguments = function.get("arguments")
            try:
                tool_input = json.loads(arguments) if isinstance(arguments, str) else arguments
            except ValueError:
                tool_input = None
            content.append(
                {
                    "type": "tool_use",
                    "id": str(call.get("id") or f"call_{uuid4().hex}"),
                    "name": str(function.get("name") or ""),
                    "input": tool_input if isinstance(tool_input, dict) else {},
                    **({"input_error": "invalid_tool_arguments"}
                       if not isinstance(tool_input, dict) else {}),
                }
            )
    return content


def _anthropic_response(
    data: dict[str, Any], omnia_model: str, *, kimi: KimiNativeSession | None = None,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    if kimi is not None:
        content = kimi.response_content(data, expected_model=omnia_model)
        choice = data["choices"][0]
        tool_calls = choice["finish_reason"] == "tool_calls"
    else:
        try:
            choice = (data.get("choices") or [])[0]
            message = choice.get("message") or {}
        except (IndexError, AttributeError) as exc:
            raise ValueError("llmgw returned no completion choice") from exc
        content = _standard_response_content(message)
        tool_calls = message.get("tool_calls")

    finish_reason = choice.get("finish_reason")
    if output_stop_error(finish_reason) is not None:
        stop_reason = None
    elif finish_reason == "length":
        stop_reason = "max_tokens"
    elif tool_calls or finish_reason == "tool_calls":
        stop_reason = "tool_use"
    else:
        stop_reason = "end_turn"

    if usage is None:
        usage = _native_usage(data.get("usage"), strict_cache=kimi is not None)
    return {
        "id": data.get("id") or f"msg_{uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": omnia_model,
        "content": content,
        "stop_reason": stop_reason,
        "provider_finish_reason": finish_reason if isinstance(finish_reason, str) else None,
        "stop_sequence": None,
        "usage": usage,
    }


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return result if result.is_finite() and result >= 0 else None


def _non_negative_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _estimate_native_cost(model: str, payload: dict[str, Any]) -> Decimal:
    """Conservative enough to stop before the wallet floor, without reserving
    the entire output ceiling on every tool turn."""
    image_count = 0
    messages = []
    for message in payload.get("messages") or []:
        content = message.get("content")
        if isinstance(content, list):
            clean = []
            for block in content:
                if isinstance(block, dict) and block.get("type") == "image_url":
                    image_count += 1
                    clean.append({"type": "image_url"})
                else:
                    clean.append(block)
            message = {**message, "content": clean}
        messages.append(message)
    serialized = json.dumps(
        {"messages": messages, "tools": payload.get("tools")},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    # Wallet precheck only: use Claude's documented high-resolution ceiling,
    # never tokenize base64. Settlement still uses actual provider usage.
    # https://platform.claude.com/docs/en/build-with-claude/vision
    from yleum_gateway.services.token_counter import IMAGE_TOKEN_ESTIMATE

    estimated_input = max(1, len(serialized) // 4) + image_count * IMAGE_TOKEN_ESTIMATE
    requested_output = _non_negative_int(payload.get("max_tokens"))
    if uses_provider_output_default(model, payload.get("max_tokens")):
        # Estimate only: retain the prior 128k-request wallet check without
        # sending that ceiling or treating the provider's null catalog as a max.
        requested_output = 128000
    estimated_output = max(256, min(requested_output, max(256, estimated_input // 4)))
    try:
        return calculate_cost_rub(model, estimated_input, estimated_output)
    except Exception:
        return Decimal("0")


def _reported_cost(
    data: dict[str, Any], response: httpx.Response
) -> tuple[Decimal | None, Decimal | None]:
    """Read a provider-reported charge when the upstream exposes one.

    llmgw deployments have used both response metadata and headers over time.
    The documented balance-audit header takes precedence over legacy shapes.
    We accept the known shapes and otherwise fall back to token pricing with
    cache-read/cache-write counters. No message content is inspected or logged.
    """
    raw_usage = data.get("usage")
    raw_metadata = data.get("metadata")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    metadata: dict[str, Any] = raw_metadata if isinstance(raw_metadata, dict) else {}
    rub = next(
        (
            item
            for item in (
                _decimal(response.headers.get("x-llmgw-cost-rub")),
                _decimal(response.headers.get("x-cost-rub")),
                _decimal(usage.get("cost_rub")),
                _decimal(metadata.get("cost_rub")),
            )
            if item is not None
        ),
        None,
    )
    usd = next(
        (
            item
            for item in (
                _decimal(usage.get("cost_usd")),
                _decimal(usage.get("cost")),
                _decimal(metadata.get("cost_usd")),
                _decimal(response.headers.get("x-cost-usd")),
            )
            if item is not None
        ),
        None,
    )
    return rub, usd


def _post_llmgw(
    url: str, payload: dict[str, Any], headers: dict[str, str], *,
    evidence: dict[str, Any] | None = None,
    provider_scope: str = "llmgw",
) -> httpx.Response:
    from yleum_gateway.services.generation_response_capture import verify_dispatch_capacity

    with httpx.Client(
        timeout=httpx.Timeout(_TIMEOUT_S, connect=30.0),
        trust_env=False,
        mounts={"all://": httpx.HTTPTransport()},
    ) as client:
        verify_dispatch_capacity()
        # Legacy requests need the same header evidence even without a durable
        # identity or an enabled backup. Carry it on a failed read as well as in
        # the caller's optional dict; never attach body text or raw headers.
        observed = evidence if evidence is not None else {}
        observed["transport_stage"] = "connect"
        try:
            with client.stream("POST", url, json=payload, headers=headers) as response:
                observed["transport_stage"] = "headers"
                observed["upstream_http_status"] = response.status_code
                observed.update(receipt_evidence({}, response.headers, provider_scope=provider_scope))
                observed["transport_stage"] = "body"
                response.read()
                return response
        except httpx.HTTPError as exc:
            exc._native_transport_evidence = observed  # type: ignore[attr-defined]
            raise


async def _finish_provider_call(
    call_id: UUID, *, identity: GenerationProviderIdentity | None = None,
    reason: Literal["preconnect", "rate_limit_refused", "upstream_refused"] | None = None, **receipt: Any,
) -> bool:
    try:
        await _await_provider_receipt(generation_attempts.finish(identity, call_id, reason=reason, **receipt))
    except Exception as exc:
        log.warning("native_messages.provider_receipt_failed", error_type=type(exc).__name__)
        return False
    return True


def _known_response_evidence(upstream: httpx.Response, provider_scope: str = "llmgw") -> dict[str, Any]:
    try:
        data = bounded_error_body(upstream) if upstream.status_code >= 400 else upstream.json()
    except (ValueError, UnicodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    reported = read_reported_cost(data, upstream.headers, **text_failover.scope_options(provider_scope))
    raw_id = (data.get("id") or upstream.headers.get("x-llmgw-request-id")
              or upstream.headers.get("x-request-id"))
    request_id = raw_id if (
        isinstance(raw_id, str) and raw_id.strip() and len(raw_id) <= 512
        and all(ord(char) >= 32 for char in raw_id)
    ) else None
    return {"provider_request_id": request_id, "provider_cost_rub": reported.cost_rub,
            "provider_cost_usd": reported.cost_usd}


async def _settle_native_cost(
    call_id: UUID, actual_model: str, payload: dict[str, Any],
    receipt: dict[str, Any], reported: ReportedCost,
    identity: GenerationProviderIdentity | None = None,
    provider_scope: str = "llmgw",
    *,
    require_positive: bool = False,
) -> tuple[Decimal, dict[str, Any]] | None:
    try:
        cost_rub, provenance = await resolve_request_cost(
            actual_model, tokens_in=receipt["tokens_in"], tokens_out=receipt["tokens_out"],
            cache_read_tokens=receipt["cache_read_tokens"],
            cache_write_tokens=receipt["cache_write_tokens"], reported=reported,
            cache_write_factor=anthropic_cache_write_factor(actual_model, payload),
            **text_failover.scope_options(provider_scope),
        )
        if require_positive and cost_rub <= 0:
            raise ValueError("Positive Kimi provider cost could not be confirmed")
        calculated_cost_rub = (Decimal(provenance["calculated_cost_rub"])
                               if provenance["calculated_cost_rub"] is not None else None)
    except Exception as exc:
        await _finish_provider_call(call_id, identity=identity, status="ambiguous", **receipt,
                                    error_type=type(exc).__name__)
        return None
    if not await _finish_provider_call(
        call_id, identity=identity, **receipt, calculated_cost_rub=calculated_cost_rub, cost_provenance=provenance,
    ):
        return None
    return cost_rub, provenance


async def _dispatch_native_provider(
    *, identity: GenerationProviderIdentity | None, model: str, payload: dict[str, Any],
    primary_route: tuple[str, str], dispatch_options: dict[str, Any], retry_count: int,
    provider_deadline: float, timed_primary: bool = False,
    kimi: KimiNativeSession | None = None,
) -> tuple[UUID, httpx.Response, str] | Response:
    """Commit each upstream attempt independently before its network dispatch."""
    from yleum_gateway.services.generation_response_capture import confirm_response_accounting

    run_id, project_id = dispatch_options["run_id"], dispatch_options["project_id"]
    route = dispatch_options.get("route")
    try:
        provider_scope = kimi.provider_scope if kimi else await text_failover.select_scope(
            identity, model, run_id=run_id, project_id=project_id, user_id=dispatch_options.get("user_id"),
            cell_route=route if route == "/v1/project-cell/messages" else None, deadline=provider_deadline,
        )
    except DispatchDeadlineError as exc:
        return _err(exc.http_status, exc.code, exc.message, details=exc.details)
    stage = dispatch_options["stage"]
    # A Kimi history carrier is tied to one gateway. Only a fresh transcript
    # can start with the other provider after its original refusal is closed.
    kimi_failover = (
        kimi is not None and stage == KIMI_REPAIR_STAGE
        and not any(message["role"] == "assistant" for message in payload["messages"])
    )
    backup_enabled = (
        text_failover.enabled(model) if kimi is None
        else kimi_failover and text_failover.enabled(text_failover.MODEL)
    )
    generation_retries = backup_enabled and run_id is not None and project_id is not None
    sonnet_repair = stage == "source_repair" and model == text_failover.MODEL
    long_response = sonnet_repair or (kimi is not None and stage == KIMI_REPAIR_STAGE)
    timed_generation = sonnet_repair or kimi is not None or generation_retries or (timed_primary and backup_enabled)
    loop = asyncio.get_running_loop()
    attempts: dict[str, int] = {}
    primary_retry_at: float | None = None

    async def exhausted_after_refusal(call_id: UUID) -> bool:
        return (
            backup_enabled and identity is not None
            and route in ("/v1/messages", "/v1/project-cell/messages")
            and await text_failover.confirmed_chain_exhausted(
                identity, call_id, route=route, user_id=dispatch_options.get("user_id"),
                **({"model": model} if kimi_failover else {}),
            )
        )

    while True:
        timed_deadline = (
            provider_deadline
            if provider_scope == "aitunnel" or attempts or timed_generation
            else None
        )
        if timed_deadline is not None and loop.time() >= timed_deadline:
            error = DispatchDeadlineError()
            return _err(error.http_status, error.code, error.message, details=error.details)
        api_key, api_base = primary_route if provider_scope == "llmgw" else text_failover.credentials(provider_scope)
        wire_model = kimi.wire_model if kimi else llmgw.native_slug(model) if provider_scope == "llmgw" else model
        payload = {**payload, "model": wire_model}
        collect_repair = kimi is None and provider_scope == "aitunnel" and stage == "source_repair"
        rejection = provider_payload_rejection(collected_stream_payload(payload) if collect_repair else payload)
        if rejection is not None:
            return _native_request_rejected(
                "Provider request exceeds size limit", phase="payload_validation", reason=rejection,
                field="payload", scope=dispatch_options, retry_count=retry_count,
            )
        headers = {"Authorization": f"Bearer {api_key}", "content-type": "application/json", "accept": "application/json"}
        try:
            provider_call_id = await generation_attempts.dispatch(
                identity, **dispatch_options, **text_failover.scope_options(provider_scope),
            )
        except Exception as exc:
            log.warning("native_messages.provider_admission_failed", error_type=type(exc).__name__)
            return _err(503, "billing_unavailable", "Provider accounting is temporarily unavailable")
        attempts[provider_scope] = attempts.get(provider_scope, 0) + 1

        transport_evidence: dict[str, Any] = {}
        post_options: dict[str, Any] = text_failover.scope_options(provider_scope)
        if identity is not None or backup_enabled:
            post_options["evidence"] = transport_evidence
        url = f"{api_base.rstrip('/')}/chat/completions"
        try:
            if timed_deadline is None:
                upstream = await asyncio.to_thread(_post_llmgw, url, payload, headers, **post_options)
            elif collect_repair:
                remaining = timed_deadline - loop.time()
                if remaining <= 0:
                    raise DispatchDeadlineError()
                upstream = await collect_response(
                    url, payload, headers, budget_seconds=remaining, evidence=transport_evidence,
                    provider_scope=provider_scope, deadline=timed_deadline,
                )
            elif provider_scope == "aitunnel":
                async with open_aitunnel_response(
                    url, payload, headers, deadline=timed_deadline, evidence=transport_evidence,
                ) as upstream:
                    await upstream.aread()
            else:
                async with open_timed_response(
                    url, payload, headers, deadline=timed_deadline, evidence=transport_evidence,
                    provider_scope=provider_scope, **({"read_until_deadline": True} if long_response else {}),
                ) as upstream:
                    await upstream.aread()
        except (httpx.HTTPError, TimeoutError, DispatchDeadlineError, StreamReceiptError) as exc:
            partial = getattr(exc, "_native_transport_evidence", None)
            if isinstance(partial, dict):
                transport_evidence.update(partial)
            observed_status = transport_evidence.get("upstream_http_status")
            observed_status = (
                observed_status if type(observed_status) is int
                and 100 <= observed_status <= 599 else None
            )
            transport_stage = transport_evidence.get("transport_stage")
            transport_stage = (
                transport_stage if isinstance(transport_stage, str)
                and transport_stage in {"connect", "sending", "awaiting_headers", "headers", "body"} else "unknown"
            )
            log.warning(
                "native_messages.transport_error",
                error_type=type(exc).__name__,
                provider_scope=provider_scope,
                provider_call_id=str(provider_call_id),
                upstream_http_status=observed_status,
                transport_stage=transport_stage,
                **_native_log_fields(dispatch_options, retry_count),
                **transport_diagnostics(transport_evidence),
            )
            safe_to_retry = (
                isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
                and observed_status is None
                and (
                    transport_stage == "connect"
                    or (transport_stage == "unknown" and provider_scope == "llmgw" and timed_deadline is None)
                )
            )
            expired_before_dispatch = isinstance(exc, DispatchDeadlineError)
            recorded = await _finish_provider_call(
                provider_call_id, identity=identity,
                status="failed" if safe_to_retry or expired_before_dispatch else "ambiguous",
                reason="preconnect" if safe_to_retry else None,
                error_type=exc.reason.value if isinstance(exc, StreamReceiptError) else type(exc).__name__,
                **receipt_evidence(transport_evidence, **text_failover.scope_options(provider_scope)),
            )
            if isinstance(exc, DispatchDeadlineError) and recorded:
                return _err(exc.http_status, exc.code, exc.message, details=exc.details)
            if safe_to_retry and recorded:
                # These failures occur before the request reaches the provider.
                # Publish permission only after the failed attempt receipt commits.
                if provider_scope == "aitunnel" and backup_enabled and not kimi_failover:
                    delay = await text_failover.retry_after_backup_preconnect(
                        identity, provider_call_id, primary_retry_at, model=model,
                    )
                    if delay is not None:
                        confirm_response_accounting()
                        refusal = text_failover.primary_rate_limit_error(delay)
                        return _err(429, "api_error", refusal.message, details=refusal.details,
                                    headers={"retry-after": str(delay)})
                if identity is None and backup_enabled:
                    next_scope = text_failover.next_retry_scope(
                        model, provider_scope, "preconnect", attempts, generation_retries=generation_retries,
                    )
                    if next_scope is None:
                        return _exhausted_provider_response()
                    provider_scope = next_scope
                    continue

                confirm_response_accounting()
                if await exhausted_after_refusal(provider_call_id):
                    return _exhausted_provider_response()
                proof_details = {
                    "provider_failure_kind": "preconnect", "provider_charge_ambiguous": False,
                }
                if identity is not None or not backup_enabled:
                    proof_details.update(text_failover.preconnect_proof(
                        provider_scope, model, transport_stage, kimi_repair=kimi_failover,
                    ))
                return _err(502, "api_error", "Provider connection could not be established", details=proof_details)
            # Once a request may have been accepted, replay risks a second paid call.
            # Deployed API callers already stop on this terminal billing error.
            return _unconfirmed_provider_outcome(
                observed_status, provider_scope=provider_scope,
                provider_call_id=provider_call_id, transport_stage=transport_stage,
                transport_evidence=transport_evidence,
            )

        if upstream.status_code >= 400:
            with provider_validation_scope(
                project_id=project_id, run_id=run_id, call_id=provider_call_id,
            ):
                record_provider_failure(upstream, credential=api_key, provider_scope=provider_scope)
        known_evidence = _known_response_evidence(upstream, provider_scope)
        if upstream.status_code >= 400:
            inflight = inflight_budget.retry_candidate(upstream, provider_scope=provider_scope)
            rate_limit = refusal_retry_candidate(upstream) if provider_scope == "llmgw" else None
            retry_after = text_failover.primary_retry_after(rate_limit)
            cooldown = {"retry_after_seconds": retry_after} if retry_after is not None else {}
            category = "rate_limit" if inflight is not None else llmgw._refusal_category(upstream)
            overload = None
            if provider_scope == "llmgw" and inflight is None:
                if kimi_failover:
                    overload = text_failover.primary_refusal_candidate(upstream, model, kimi_repair=True)
                elif kimi is None:
                    overload = text_failover.primary_refusal_candidate(upstream, model)
            if overload is not None:
                failure_type = (
                    provider_calls.LLMGW_BALANCE_REFUSED
                    if text_failover.primary_balance_refused(upstream, category) else "HTTPStatusError"
                )
                recorded = await _finish_provider_call(
                    provider_call_id, identity=identity, status="failed", reason="upstream_refused",
                    error_type=failure_type, **known_evidence, **cooldown,
                )
                if not recorded:
                    return _unconfirmed_provider_outcome(
                        upstream.status_code, provider_scope=provider_scope,
                        provider_call_id=provider_call_id, transport_stage="complete",
                    )
                if identity is None and backup_enabled:
                    if retry_after is not None:
                        primary_retry_at = loop.time() + retry_after
                    next_scope = text_failover.next_retry_scope(
                        model, provider_scope, "upstream_refused", attempts,
                        generation_retries=generation_retries,
                        refusal=overload,
                        defer_primary=(
                            failure_type == provider_calls.LLMGW_BALANCE_REFUSED
                            or "retry-after" in upstream.headers
                        ),
                    )
                    if next_scope is None:
                        return _exhausted_provider_response()
                    provider_scope = next_scope
                    continue
                confirm_response_accounting()
                if await exhausted_after_refusal(provider_call_id):
                    return _exhausted_provider_response()
                return Response(status_code=503, media_type="application/json", content=json.dumps({
                    "type": "error", "error": {
                        "type": "api_error", "code": "api_error",
                        "message": "Primary provider refused the request", "details": overload,
                    },
                }), headers={"retry-after": str(retry_after)} if retry_after is not None else None)
            retry_candidate = inflight or rate_limit
            ambiguous = (
                upstream.status_code >= 500 or (upstream.status_code == 429 and retry_candidate is None)
                or (provider_scope == "aitunnel" and upstream.status_code == 408)
            )
            recorded = await _finish_provider_call(
                provider_call_id, identity=identity, status="ambiguous" if ambiguous else "failed",
                reason="rate_limit_refused" if retry_candidate is not None else None,
                error_type="HTTPStatusError", **known_evidence, **cooldown,
            )
            if upstream.status_code >= 500 or not recorded or (
                provider_scope == "aitunnel" and upstream.status_code == 408
            ):
                # A failed journal commit does not erase the locally observed HTTP
                # status, and cannot turn an ambiguous outcome into a safe retry.
                return _unconfirmed_provider_outcome(
                    upstream.status_code, provider_scope=provider_scope,
                    provider_call_id=provider_call_id, transport_stage="complete",
                )
            if identity is None and len(attempts) == 2 and retry_candidate is not None and not ambiguous:
                return _exhausted_provider_response()
            if not ambiguous and retry_candidate is not None:
                confirm_response_accounting()
                if await exhausted_after_refusal(provider_call_id):
                    return _exhausted_provider_response()
            details: dict[str, Any] = {
                "upstream_http_status": upstream.status_code,
                "provider_charge_ambiguous": ambiguous,
            }
            err_type = "api_error"
            if retry_candidate is not None:
                details.update(retry_candidate)
            message = "Provider rejected the request"
            if category is not None:
                details["provider_refusal_category"] = category
                message = {
                    "access": "Provider denied access to the request",
                    "funds": "Provider reported insufficient funds",
                    "rate_limit": "Provider rate limit exceeded",
                }[category]
            else:
                request_error = _request_error_type(upstream)
                if request_error is not None:
                    err_type = request_error
                    message = _REQUEST_ERROR_MESSAGES[request_error]
            return _err(upstream.status_code, err_type, message, details=details,
                        headers={"retry-after": str(retry_after)} if retry_after is not None else None)
        return provider_call_id, upstream, provider_scope


async def _kimi_repair_messages(
    body: dict[str, Any], primary: KimiNativeSession,
) -> tuple[KimiNativeSession, list[dict[str, Any]]]:
    try:
        messages = _openai_messages(body, kimi=primary)
    except NativeRequestValidationError as exc:
        if exc.reason != "invalid_kimi_reasoning" or not text_failover.enabled(text_failover.MODEL):
            raise
        backup = replace(primary, provider_scope="aitunnel")
        return backup, _openai_messages(body, kimi=backup)
    if any(message["role"] == "assistant" for message in messages):
        return primary, messages
    scope = await text_failover.select_kimi_repair_scope(primary.identity)
    return replace(primary, provider_scope=scope), messages


async def _native_messages_execute(
    request: Request,
    *,
    runner_claims: RunnerClaims | None = None,
    retained_identity: GenerationProviderIdentity | None = None,
) -> Response:
    route_path = "/v1/project-cell/messages" if runner_claims is not None else "/v1/messages"
    dispatch_options: dict[str, Any] = {
        "route": route_path,
        "project_id": runner_claims.project_id if runner_claims is not None else None,
        "run_id": runner_claims.run_id if runner_claims is not None else None,
    }
    provider_deadline = provider_request_deadline(
        request.headers.get("x-yleum-provider-timeout-seconds"),
        asyncio.get_running_loop().time(), reserve=RECEIPT_RESERVE_SECONDS,
    )
    try:
        body = await request.json()
    except Exception:
        return _native_request_rejected(
            "body is not valid JSON", phase="request_validation", reason="invalid_json",
            field="body", scope=dispatch_options,
        )
    if not isinstance(body, dict):
        return _native_request_rejected(
            "body must be an object", phase="request_validation", reason="invalid_request_body",
            field="body", scope=dispatch_options,
        )

    raw_metadata = body.get("metadata")
    try:
        identity = generation_attempts.parse_attempt(await request.body(), route_path)
    except generation_attempts.AttemptConflict as exc:
        return _err(exc.http_status, exc.code, exc.message)

    try:
        metadata = (
            validate_runner_metadata(raw_metadata, runner_claims)
            if runner_claims is not None
            else raw_metadata
            if isinstance(raw_metadata, dict)
            else {}
        )
    except RunnerAuthError as exc:
        return _err(401, "authentication_error", str(exc))
    if runner_claims is not None:
        try:
            await consume_runner_jti(runner_claims)
        except RunnerReplayError as exc:
            return _err(401, "authentication_error", str(exc))
        except RunnerReplayUnavailableError as exc:
            return _err(503, "api_error", str(exc))

    model = str(body.get("model") or "")
    if model == "anthropic/claude-sonnet-5.5":
        model = "claude-sonnet-5.5"
    elif model == KIMI_LLMGW_MODEL:
        model = KIMI_MODEL

    if is_openai_reasoning_model(model):
        return _err(
            400, "validation_failed",
            "This model is supported only by /v1/chat/completions; native Messages is unavailable",
        )

    user_id = (
        None if runner_claims is not None else _uuid(body.get("user") or metadata.get("user_id"))
    )
    project_id = (
        runner_claims.project_id if runner_claims is not None else _uuid(metadata.get("project_id"))
    )
    raw_message_id = metadata.get("message_id")
    message_id = _uuid(raw_message_id)
    run_id = runner_claims.run_id if runner_claims is not None else _uuid(metadata.get("run_id"))
    stage = str(metadata.get("stage") or "native_agent")[:80]
    retry_count = _non_negative_int(metadata.get("retry_count"))
    free = True if runner_claims is not None else bool(metadata.get("free", False))
    dispatch_options.update(
        model=model, user_id=user_id, project_id=project_id, run_id=run_id,
        message_id=message_id, stage=stage, free=free,
    )

    if not model:
        return _native_request_rejected(
            "model is required", phase="request_validation", reason="missing_model",
            field="model", scope=dispatch_options, retry_count=retry_count,
        )
    kimi: KimiNativeSession | None = None
    kimi_repair = model == KIMI_MODEL and stage == KIMI_REPAIR_STAGE
    if model == KIMI_MODEL:
        settings = get_settings()
        secret = settings.generation_response_signing_secret
        projects = settings.max_kimi_repair_project_ids if kimi_repair else settings.max_kimi_pilot_project_ids
        if (
            retained_identity is None or identity != retained_identity
            or retained_identity.project_id not in projects
            or user_id != retained_identity.user_id or runner_claims is not None or secret is None
            or type(metadata.get("free", False)) is not bool
            or (kimi_repair and (message_id is None or project_id != retained_identity.project_id
                                 or run_id != retained_identity.run_id))
            or (not kimi_repair and stage not in KIMI_PILOT_STAGES)
            or (raw_message_id is not None and message_id is None)
        ):
            return _err(409, "model_unavailable", "Kimi requires an approved retained native generation")
        try:
            kimi = KimiNativeSession(
                identity=retained_identity, route=route_path, provider_scope="llmgw",
                secret=secret.get_secret_value(),
            )
        except ValueError:
            return _err(503, "model_unavailable", "Kimi history authentication is unavailable")

    primary_route = native_messages_route()
    if primary_route is None:
        return _native_request_rejected(
            "LLMGW_API_KEY is not configured for the native agent",
            phase="provider_configuration", reason="native_provider_not_configured",
            scope=dispatch_options, retry_count=retry_count,
        )

    try:
        if kimi_repair:
            assert kimi is not None
            kimi, messages = await _kimi_repair_messages(body, kimi)
        else:
            messages = _openai_messages(body, kimi=kimi)
    except GatewayError as exc:
        return _err(exc.http_status, exc.code, exc.message, details=exc.details)
    except ValueError as exc:
        reason, field = (
            (exc.reason, exc.field) if isinstance(exc, NativeRequestValidationError)
            else ("message_conversion_failed", "messages")
        )
        return _native_request_rejected(
            str(exc), phase="message_conversion", reason=reason,
            field=field, scope=dispatch_options, retry_count=retry_count,
        )

    requested_budget = body.get("max_tokens")
    budget = output_tokens(
        model, int(requested_budget or 8192) if requested_budget is not None else None,
        fallback=8192,
    )
    payload: dict[str, Any] = {
        "model": kimi.wire_model if kimi else llmgw.native_slug(model),
        "messages": messages,
        **({"max_tokens": budget} if budget is not None else {}),
        "stream": False,
    }
    tools = _openai_tools(body.get("tools"), preserve_cache_control=kimi is None)
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = _openai_tool_choice(body.get("tool_choice"))
    if isinstance(body.get("temperature"), (int, float)):
        payload["temperature"] = body["temperature"]

    try:
        validate_native_chat_request(payload)
    except NativeRequestValidationError as exc:
        # Invalid converted transcripts must fail before admission or a paid POST.
        details: dict[str, Any] | None = None
        if exc.reason in _NATIVE_TRANSCRIPT_REPAIR_REASONS:
            from yleum_gateway.services.generation_response_capture import (
                record_native_transcript_rejection,
            )

            details = await record_native_transcript_rejection(identity, route_path, request) or {
                "kind": generation_attempts.NATIVE_TRANSCRIPT_REJECTED,
                "reason": exc.reason, "provider_charge_ambiguous": False,
            }
        return _native_request_rejected(
            "Invalid native provider request", phase="transcript_validation", reason=exc.reason,
            field=exc.field, scope=dispatch_options, retry_count=retry_count, details=details,
        )

    # Fail closed before the provider call. A native build must never keep
    # spending after the user's wallet floor or when accounting is unavailable.
    if user_id is not None:
        try:
            if kimi is not None:
                if not await billing.precheck_kimi_pilot(
                    kimi.identity, stage, KIMI_MODEL, requested_free=free, message_id=message_id,
                ):
                    return _err(409, "model_unavailable", "Kimi requires an approved generation billing policy")
            else:
                unit_covered = run_id is not None and await billing.precheck_generation_units(
                    user_id, project_id, run_id, stage, identity,
                )
                if unit_covered and free:
                    raise BillingReconciliationRequiredError("Unit policy cannot claim free billing")
                if not free and not unit_covered:
                    await billing.precheck_balance(user_id, _estimate_native_cost(model, payload))
        except WalletEmptyError as exc:
            return _err(402, "wallet_empty", exc.message)
        except Exception:
            log.exception("native_messages.precheck_failed", user_id=str(user_id))
            return _err(503, "billing_unavailable", "usage accounting is temporarily unavailable")

    provider_result = await _dispatch_native_provider(
        identity=identity, model=model, payload=payload, primary_route=primary_route,
        timed_primary=identity is not None or request.headers.get("x-yleum-provider-timeout-seconds") is not None,
        retry_count=retry_count, provider_deadline=provider_deadline, dispatch_options=dispatch_options,
        **({"kimi": kimi} if kimi is not None else {}),
    )
    if isinstance(provider_result, Response):
        return provider_result
    provider_call_id, upstream, provider_scope = provider_result
    known_evidence = _known_response_evidence(upstream, provider_scope)

    try:
        upstream_data = upstream.json()
        if not isinstance(upstream_data, dict):
            raise ValueError("upstream response must be an object")
        reported_model = upstream_data.get("model")
        actual_model = model if kimi else slug_to_omnia(reported_model) if isinstance(reported_model, str) else None
        model_mismatch = (
            reported_model != kimi.wire_model if kimi else bool(reported_model) and (
                actual_model is None or is_openai_reasoning_model(actual_model) or not is_supported(actual_model)
                or (provider_scope == "aitunnel" and actual_model != model)
            )
        )
        if model_mismatch:
            if not await _finish_provider_call(
                provider_call_id, identity=identity, status="ambiguous", error_type="ValidationFailedError",
                **known_evidence,
            ):
                return _err(503, "billing_unavailable", "Provider accounting is temporarily unavailable")
            return _err(
                409,
                "model_route_mismatch",
                "upstream model identity cannot be accounted for safely",
            )
        actual_model = actual_model or model
        fallback_used = actual_model != model or provider_scope == "aitunnel"
        if kimi is None:
            adapted = _anthropic_response(upstream_data, actual_model)
            usage = adapted["usage"]
        else:
            if provider_scope == "aitunnel":
                request_id = aitunnel_request_id({"x-request-id": upstream_data.get("id")})
                header_id = upstream.headers.get("x-request-id")
                if (
                    request_id is None
                    or known_evidence["provider_request_id"] != request_id
                    or (header_id is not None and header_id != request_id)
                ):
                    known_evidence["provider_request_id"] = None
                    raise _InvalidUsageReceipt("AI Tunnel completion identity is unconfirmed")
                if upstream.headers.get("x-aitunnel-cost-pending", "").strip().lower() == "true":
                    raise _InvalidUsageReceipt("AI Tunnel usage has not settled")
            usage = _native_usage(upstream_data.get("usage"), strict_cache=True)
            if usage["input_tokens"] + usage["output_tokens"] <= 0:
                raise _InvalidUsageReceipt("Missing positive Kimi token usage")
            try:
                adapted = _anthropic_response(upstream_data, actual_model, kimi=kimi, usage=usage)
            except ValueError as exc:
                # Exact Kimi identity and usage are known. Do not expose a
                # partial tool or reasoning carrier, but settle the cost.
                log.warning("native_messages.kimi_unusable_response", error_type=type(exc).__name__)
                adapted = None
    except _InvalidUsageReceipt:
        await _finish_provider_call(
            provider_call_id, identity=identity, status="ambiguous", error_type="ValidationFailedError", **known_evidence,
        )
        # The API already treats this code as non-replayable: the provider may
        # have charged, so neither a guessed zero debit nor a retry is safe.
        return _err(503, "billing_unavailable", "Provider token usage could not be confirmed")
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        await _finish_provider_call(
            provider_call_id, identity=identity, status="ambiguous", error_type=type(exc).__name__, **known_evidence,
        )
        log.warning("native_messages.malformed_response", error_type=type(exc).__name__)
        # A successful but unreadable provider response may already be charged.
        return _err(503, "billing_unavailable", "Provider response could not be confirmed")
    from yleum_gateway.services.generation_response_capture import (
        confirm_response_accounting,
        remember_json_response,
    )

    if adapted is not None:
        remember_json_response(adapted)
    tokens_in = int(usage.get("input_tokens") or 0)
    tokens_out = int(usage.get("output_tokens") or 0)
    cache_read = int(usage.get("cache_read_input_tokens") or 0)
    cache_write = int(usage.get("cache_creation_input_tokens") or 0)
    reported = read_reported_cost(upstream_data, upstream.headers, **text_failover.scope_options(provider_scope))
    provider_cost_usd = reported.cost_usd
    provider_request_id = known_evidence["provider_request_id"]
    settled = await _await_provider_receipt(_settle_native_cost(
        provider_call_id, actual_model, payload, {
            **known_evidence, "actual_model": actual_model,
            "tokens_in": tokens_in, "tokens_out": tokens_out,
            "cache_read_tokens": cache_read, "cache_write_tokens": cache_write,
        }, reported, identity, provider_scope,
        **({"require_positive": True} if adapted is None else {}),
    ))
    if settled is None:
        return _err(503, "billing_unavailable", "Provider accounting is temporarily unavailable")
    cost_rub, provenance = settled

    if user_id is not None:
        try:
            await billing.charge(
                provider_binding=(billing.ProviderUsageBinding(identity, provider_call_id)
                                  if identity is not None else None),
                user_id=user_id,
                project_id=project_id,
                message_id=message_id,
                run_id=run_id,
                model_id=actual_model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                cost_rub=cost_rub,
                description=f"Native agent · {stage}",
                free=free,
                stage=stage,
                cache_read_tokens=cache_read,
                cache_write_tokens=cache_write,
                retry_count=retry_count,
                provider_request_id=provider_request_id,
                provider_cost_usd=provider_cost_usd,
                cost_provenance=provenance,
                **text_failover.scope_options(provider_scope),
            )
        except WalletEmptyError as exc:
            log.warning(
                "native_messages.wallet_exhausted_after_call",
                user_id=str(user_id),
                project_id=str(project_id) if project_id else None,
                run_id=str(run_id) if run_id else None,
                cost_rub=str(cost_rub),
            )
            return _err(402, "wallet_empty", exc.message)
        except BillingReconciliationRequiredError as exc:
            # Keep the terminal billing type understood by deployed callers,
            # with a specific machine-readable reason for reconciliation.
            return Response(
                status_code=exc.http_status,
                media_type="application/json",
                content=json.dumps({"type": "error", "error": {
                    "type": "billing_unavailable", "code": exc.code,
                    "message": "Completed provider receipt requires explicit billing reconciliation",
                }}),
            )
        except Exception:
            # The provider already completed this single call, but no subsequent
            # call may run while its accounting is unknown.
            log.exception(
                "native_messages.charge_failed",
                user_id=str(user_id),
                project_id=str(project_id) if project_id else None,
                run_id=str(run_id) if run_id else None,
            )
            return _err(503, "billing_unavailable", "usage accounting is temporarily unavailable")

    confirm_response_accounting()
    if adapted is None:
        # Keep the same bounded error for live and authenticated cold reads.
        return Response(status_code=502, media_type="application/json", content=json.dumps({
            "type": "error", "error": {
                "type": "provider_output_invalid", "code": "provider_output_invalid",
                "message": "Provider response did not contain a usable assistant turn", "retry_safe": False,
            },
        }))
    # Deny output only after the actual receipt and wallet have been settled.
    output_error = output_stop_error(adapted["provider_finish_reason"])
    if output_error is not None:
        return Response(status_code=502, media_type="application/json", content=json.dumps({
            "type": "error", "error": {
                "type": output_error.code, "code": output_error.code,
                "message": output_error.message, "retry_safe": False,
            },
        }))

    adapted["metadata"] = {
        "provider_scope": provider_scope,
        "requested_model": model,
        "actual_model": actual_model,
        "model_identity_confirmed": bool(reported_model),
        "fallback_used": fallback_used,
        "cost_rub": str(cost_rub),
        "cost_provenance": provenance,
        "provider_cost_usd": str(provider_cost_usd) if provider_cost_usd is not None else None,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "message_id": (
            runner_claims.jti
            if runner_claims is not None
            else str(message_id)
            if message_id is not None
            else None
        ),
        "retry_count": retry_count,
        "run_id": str(run_id) if run_id else None,
        "session_id": str(runner_claims.session_id) if runner_claims is not None else None,
        "stage": stage,
        "workspace_id": str(runner_claims.workspace_id) if runner_claims is not None else None,
        "fencing_epoch": runner_claims.fencing_epoch if runner_claims is not None else None,
        "cancel_epoch": runner_claims.cancel_epoch if runner_claims is not None else None,
        "jti": runner_claims.jti if runner_claims is not None else None,
    }
    cap = aitunnel_output_cap(upstream, budget, provider_scope=provider_scope)
    if cap is not None:
        adapted["metadata"]["provider_output_cap_tokens"] = cap
    try:
        file_logger.log_request(
            {
                "user_id": user_id,
                "project_id": project_id,
                "message_id": message_id,
                "run_id": run_id,
                "model": actual_model,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost_rub": cost_rub,
                "cache_hit": cache_read > 0,
                "cache_read_tokens": cache_read,
                "cache_write_tokens": cache_write,
                "retry_count": retry_count,
                "stage": stage,
                "provider_request_id": provider_request_id,
                "fallback_used": fallback_used,
                "stream": False,
                "provider_finish_reason": adapted.get("provider_finish_reason"),
                "invalid_tool_argument_count": sum(
                    bool(block.get("input_error")) for block in adapted["content"]
                    if isinstance(block, dict)
                ),
            }
        )
    except Exception:
        log.exception("native_messages.file_log_failed")

    return Response(
        content=json.dumps(adapted, ensure_ascii=False),
        status_code=200,
        media_type="application/json",
    )


@router.post("/v1/messages")
async def native_messages(request: Request) -> Response:
    return await _native_messages_impl(request)


async def _native_messages_impl(
    request: Request, *, runner_claims: RunnerClaims | None = None,
) -> Response:
    from yleum_gateway.services.generation_response_capture import authenticate_record, run_retained

    route = "/v1/project-cell/messages" if runner_claims is not None else "/v1/messages"
    try:
        identity = await authenticate_record(request, route)
        if identity is not None:
            return cast(Response, await run_retained(
                identity, route,
                lambda: _native_messages_execute(
                    request, runner_claims=runner_claims, retained_identity=identity,
                ),
            ))
        return await _native_messages_execute(request, runner_claims=runner_claims)
    except generation_attempts.AttemptConflict:
        return _err(409, "generation_attempt_unconfirmed", "Generation request binding is unconfirmed")
    except GatewayError as exc:
        return _err(exc.http_status, exc.code, exc.message, details=exc.details)
    except HTTPException as exc:
        if exc.status_code >= 500 or exc.status_code == 409:
            return _err(503, "billing_unavailable", "Generation response outcome is unconfirmed")
        raise


@router.post("/v1/project-cell/messages")
async def project_cell_native_messages(request: Request) -> Response:
    try:
        runner_claims = verify_runner_bearer_header(request.headers.get("authorization"))
    except RunnerAuthConfigError as exc:
        return _err(503, "api_error", str(exc))
    except RunnerAuthError as exc:
        return _err(401, "authentication_error", str(exc))
    return await _native_messages_impl(request, runner_claims=runner_claims)
