"""POST /v1/chat/completions — orchestrates the full M0…M3 pipeline.

Order of operations (non-streaming path):
    safety filter → cache lookup → balance precheck → LLM → bill → cache store → file log

Streaming path defers billing + file logging to `services.streaming`, which
emits SSE chunks and bills based on what the wire actually delivered.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import structlog
from anyio import CancelScope
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from yleum_gateway.core.config import get_settings
from yleum_gateway.core.errors import (
    BillingReconciliationRequiredError,
    DispatchDeadlineError,
    GatewayError,
    ModelNotFoundError,
    ValidationFailedError,
    WalletEmptyError,
)
from yleum_gateway.providers import llmgw
from yleum_gateway.providers.native_stream import (
    RECEIPT_RESERVE_SECONDS,
    TRANSPORT_STAGES,
    provider_request_deadline,
    transport_diagnostics,
)
from yleum_gateway.services import (
    billing,
    cache,
    file_logger,
    generation_attempts,
    safety,
    streaming,
    text_failover,
)
from yleum_gateway.services import model_router as router_module
from yleum_gateway.services import provider_calls as provider_calls
from yleum_gateway.services.cache_pricing import anthropic_cache_write_factor
from yleum_gateway.services.generation_identity import GenerationProviderIdentity
from yleum_gateway.services.native_request_validation import (
    NativeRequestValidationError,
    validate_chat_completion_tool_calls,
    validate_native_chat_request,
)
from yleum_gateway.services.output_budget import (
    SOL_LATEST_MODEL,
    SOL_MODEL,
    is_sol_model,
    same_model_selection,
    uses_provider_output_default,
)
from yleum_gateway.services.output_stop import (
    ProviderOutputError,
    completion_finish_reason,
    output_stop_error,
)
from yleum_gateway.services.pricing import (
    calculate_cost_rub,
    read_reported_cost,
    resolve_request_cost,
)
from yleum_gateway.services.provider_receipt_cleanup import await_provider_receipt
from yleum_gateway.services.provider_validation_diagnostics import provider_validation_scope
from yleum_gateway.services.receipt_evidence import receipt_evidence
from yleum_gateway.services.token_counter import count_message_tokens, count_text_tokens

router = APIRouter(prefix="/v1", tags=["chat"])
log = structlog.get_logger(__name__)
_CHAT_ROUTE = "/v1/chat/completions"
_DEMO_TOOLS = frozenset({
    "cell_list_dir", "cell_read_file", "cell_grep",
    "cell_write_file", "cell_edit_file", "cell_build",
})


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    # `str` for plain text; `list[dict]` for multimodal content — a list of
    # OpenAI-style blocks ({"type":"text",...} / {"type":"image_url",...}).
    # Vision models receive these blocks unchanged. Null is reserved for
    # assistant messages containing function calls.
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None


class ChatMetadata(BaseModel):
    generation_provider_identity: Any = None
    run_id: UUID | None = None
    project_id: UUID | None = None
    message_id: UUID | None = None
    # First-N free generations: skip balance precheck + wallet debit. Usage is
    # still logged so we can measure the real cost of the free tier. The API
    # backend (apps/api) decides who is free and counts the quota.
    free: bool = False
    # Public mini-app calls require confirmed wallet access/debit. Legacy
    # generation requests retain their existing billing failure policy.
    require_billing: bool = False
    # Optional ledger label for the `usage.stage` column, e.g. `runtime_ai` for
    # an answer to a published app's visitor. The API's account usage report
    # groups rows by it; unknown values are stored as-is.
    stage: str | None = Field(default=None, max_length=80)


class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    user: UUID | None = None
    temperature: float | None = None
    max_tokens: int | None = None
    metadata: ChatMetadata | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None


def _gateway_error_to_http(exc: GatewayError, *, retry_after: int | None = None) -> HTTPException:
    if retry_after is None:
        retry_after = text_failover.primary_retry_after(exc.details)
    return HTTPException(
        status_code=exc.http_status,
        detail={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        },
        headers={"retry-after": str(retry_after)} if retry_after is not None else None,
    )


def _provider_error_context(
    provider_scope: str, call_id: UUID, evidence: dict[str, Any], details: dict[str, Any],
) -> dict[str, Any]:
    """Local dispatch identity and observed protocol scalars, never provider content."""
    stage = details.get("transport_stage", details.get("provider_transport_stage", evidence.get("transport_stage")))
    stage = stage if isinstance(stage, str) and stage in TRANSPORT_STAGES else "unknown"
    status = details.get("upstream_http_status", evidence.get("upstream_http_status"))
    context: dict[str, Any] = {
        "provider_scope": provider_scope, "provider_call_id": str(call_id),
        "transport_stage": stage,
    }
    if type(status) is int and 400 <= status <= 599:
        context["upstream_http_status"] = status
    return context


def _billing_unavailable() -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={"error": {
            "code": "billing_unavailable",
            "message": "Wallet billing is temporarily unavailable",
        }},
    )


def _cache_token_counts(usage: dict[str, Any], tokens_in: int) -> tuple[int, int]:
    normalized, _ = llmgw.normalize_usage({**usage, "prompt_tokens": max(0, tokens_in)}, 0, 0)
    return normalized["prompt_cache_hit_tokens"], normalized["cache_creation_input_tokens"]


def _estimate_cost(
    model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
) -> Decimal:
    """Conservative pre-flight estimate: input tokens + 25% as output guess."""
    tokens_in = count_message_tokens(model, messages)
    if tools is not None:
        history = [entry.get("tool_calls") or entry.get("tool_call_id") for entry in messages]
        tokens_in += count_text_tokens(model, json.dumps([tools, history], ensure_ascii=False))
    estimated_out = max(64, tokens_in // 4)
    try:
        return calculate_cost_rub(model, tokens_in, estimated_out)
    except Exception:
        return Decimal("0")


async def _prepare_demo_tools(
    req: ChatCompletionRequest, meta: ChatMetadata, messages: list[dict[str, Any]],
    identity: GenerationProviderIdentity | None,
) -> list[dict[str, Any]] | None:
    # Legacy Claude chat clients attach unused Anthropic tool definitions.
    # Preserve their existing text request and cache-pricing behavior.
    if req.tools is None or all(
        "type" not in tool and "function" not in tool
        and isinstance(tool.get("name"), str) and isinstance(tool.get("input_schema"), dict)
        for tool in req.tools
    ):
        if any(m.role == "tool" or m.content is None or m.tool_calls is not None
               or m.tool_call_id is not None for m in req.messages):
            raise ValidationFailedError("Tool messages require a MAX demo tool request")
        return None
    if not get_settings().max_demo_opencode:
        raise ValidationFailedError("Chat tools are disabled")
    if req.model != SOL_MODEL or req.stream or meta.stage != "agent":
        raise ValidationFailedError("Chat tools require a non-streaming MAX demo Sol turn")
    if identity is None or req.user != identity.user_id or meta.message_id is None:
        raise HTTPException(403, "MAX demo tool authentication required")
    if not req.tools or len(req.tools) > len(_DEMO_TOOLS) or req.tool_choice not in (None, "auto"):
        raise ValidationFailedError("Unsupported MAX demo tool configuration")
    if any(isinstance(m.content, list) for m in req.messages):
        raise ValidationFailedError("MAX demo tool turns accept text messages")
    try:
        validate_native_chat_request({"messages": messages, "tools": req.tools})
    except NativeRequestValidationError:
        raise ValidationFailedError("Invalid MAX demo tool transcript") from None
    functions = [tool["function"] for tool in req.tools]
    calls = [call for message in messages for call in (message.get("tool_calls") or [])]
    if (any(function["name"] not in _DEMO_TOOLS for function in functions)
            or any(call["function"]["name"] not in _DEMO_TOOLS for call in calls)):
        raise ValidationFailedError("Unsupported MAX demo tool")
    tools = [{
        "type": "function",
        "function": {key: function[key] for key in ("name", "description", "parameters") if key in function},
    } for function in functions]
    if not safety.tool_definitions_safe(tools):
        raise ValidationFailedError("MAX demo tool definitions were filtered")
    try:
        allowed = await billing.precheck_demo_opencode(
            identity, message_id=meta.message_id, requested_free=meta.free,
        )
    except Exception as exc:
        log.warning("chat.demo_opencode_admission_unavailable", error_type=type(exc).__name__)
        raise _billing_unavailable() from None
    if not allowed:
        raise HTTPException(403, "MAX demo tool generation binding conflicts")
    return tools


def _completion_output_error(
    response: dict[str, Any], tools: list[dict[str, Any]] | None,
) -> ProviderOutputError | None:
    reason = completion_finish_reason(response)
    error = output_stop_error(reason)
    if error is not None or tools is None:
        return error
    message = response["choices"][0].get("message") or {}
    calls = message.get("tool_calls")
    if reason != "tool_calls":
        return ProviderOutputError() if calls else None
    try:
        validate_chat_completion_tool_calls(
            calls, allowed_names={tool["function"]["name"] for tool in tools},
        )
    except NativeRequestValidationError:
        return ProviderOutputError()
    return None


def _remaining_provider_budget(request: Request, received_at: float, *, reserve: float) -> float:
    deadline = provider_request_deadline(
        request.headers.get("x-yleum-provider-timeout-seconds"), received_at, reserve=reserve,
    )
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise DispatchDeadlineError()
    return remaining


async def _finish_failed_provider(identity: Any, call_id: UUID, **receipt: Any) -> None:
    try:
        await generation_attempts.finish(identity, call_id, **receipt)
    except GatewayError as exc:
        raise _gateway_error_to_http(exc) from exc


async def _dispatch_chat_provider(
    req: ChatCompletionRequest, request: Request, *, identity: GenerationProviderIdentity | None,
    filtered_messages: list[dict[str, Any]], received_at: float,
    tools: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], UUID, str]:
    from yleum_gateway.services.generation_response_capture import confirm_response_accounting

    meta = req.metadata or ChatMetadata()
    loop = asyncio.get_running_loop()
    shared_deadline = provider_request_deadline(
        request.headers.get("x-yleum-provider-timeout-seconds"), received_at,
        reserve=RECEIPT_RESERVE_SECONDS,
    )
    provider_scope = "llmgw"
    if tools is None or text_failover.demo_backup_enabled(req.model):
        try:
            provider_scope = await text_failover.select_scope(
                identity, req.model, run_id=meta.run_id, project_id=meta.project_id, user_id=req.user,
                deadline=shared_deadline, demo_tools=tools is not None,
            )
        except GatewayError as exc:
            raise _gateway_error_to_http(exc) from exc
    attempts: dict[str, int] = {}
    primary_retry_at: float | None = None
    backup_enabled = tools is None and text_failover.enabled(req.model)
    generation_retries = backup_enabled and meta.run_id is not None and meta.project_id is not None
    timed_generation = tools is not None or (backup_enabled and (
        identity is not None or generation_retries
        or request.headers.get("x-yleum-provider-timeout-seconds") is not None
    ))
    while True:
        deadline = shared_deadline if provider_scope == "aitunnel" or attempts or timed_generation else None
        attempts[provider_scope] = attempts.get(provider_scope, 0) + 1
        try:
            if deadline is not None and loop.time() >= deadline:
                raise DispatchDeadlineError()
            call_id = await generation_attempts.dispatch(identity,
                route=_CHAT_ROUTE, model=req.model, user_id=req.user,
                project_id=meta.project_id, run_id=meta.run_id, message_id=meta.message_id,
                stage=meta.stage, free=meta.free, **text_failover.scope_options(provider_scope),
            )
        except GatewayError as exc:
            raise _gateway_error_to_http(exc) from exc

        transport_evidence: dict[str, Any] = {}
        try:
            completion: Callable[..., Awaitable[dict[str, Any]]] = router_module.acompletion
            completion_options: dict[str, Any] = {}
            provider_default = uses_provider_output_default(req.model, req.max_tokens)
            if deadline is not None:
                completion = llmgw.acompletion
                completion_options = {
                    **text_failover.scope_options(provider_scope),
                    "retry_preconnect": False, "provider_deadline": deadline,
                    "evidence": transport_evidence,
                }
            elif provider_default or req.model == SOL_LATEST_MODEL:
                remaining = _remaining_provider_budget(request, received_at, reserve=RECEIPT_RESERVE_SECONDS)
                completion = llmgw.acompletion
                completion_options = {"response_budget": remaining, "evidence": transport_evidence}
            else:
                completion_options = {"user": str(req.user) if req.user else None}
            if identity is not None and deadline is None:
                completion = llmgw.acompletion
                completion_options.pop("user", None)
                completion_options["retry_preconnect"] = False
                if not provider_default:
                    completion_options["timeout"] = min(240.0, _remaining_provider_budget(request, received_at, reserve=0))
            if tools is not None:
                completion_options["tools"] = tools
            with provider_validation_scope(project_id=meta.project_id, run_id=meta.run_id, call_id=call_id):
                response = await completion(
                    model=req.model,
                    messages=filtered_messages,
                    temperature=0.5 if req.temperature is None else req.temperature,
                    max_tokens=req.max_tokens,
                    **completion_options,
                )
        except BaseException as exc:
            details = exc.details if isinstance(exc, GatewayError) else {}
            retry_candidate = details.pop("_rate_limit_retry_candidate", None)
            retry_after = text_failover.primary_retry_after(retry_candidate)
            demo_delay = details.pop("_demo_retry_after", None)
            overload = details.pop("_overload_retry_candidate", None) if provider_scope == "llmgw" else None
            balance_refused = details.pop("_primary_balance_refused", False)
            retry_deferred = details.pop("_primary_retry_deferred", False)
            status = "failed" if details.get("provider_charge_ambiguous") is False else "ambiguous"
            failure_type = (
                provider_calls.LLMGW_BALANCE_REFUSED if balance_refused else provider_calls.classify_failure(exc)
            )
            reason = ("upstream_refused" if isinstance(overload, dict)
                      else "rate_limit_refused" if isinstance(retry_candidate, dict)
                      else "preconnect" if details.get("provider_failure_kind") == "preconnect" and status == "failed"
                      else None)
            context = _provider_error_context(provider_scope, call_id, transport_evidence, details)
            log.warning("chat.provider_request_failed", **context,
                        **transport_diagnostics(transport_evidence),
                        error_type=failure_type, provider_charge_ambiguous=status == "ambiguous",
                        run_id=str(meta.run_id) if meta.run_id else None,
                        project_id=str(meta.project_id) if meta.project_id else None,
                        message_id=str(meta.message_id) if meta.message_id else None)
            failed_receipt = receipt_evidence({**transport_evidence, **details}, **text_failover.scope_options(provider_scope))
            # One owner survives level cancellation and repeated Task.cancel().
            await await_provider_receipt(_finish_failed_provider(
                identity, call_id, reason=reason, status=status, error_type=failure_type, **failed_receipt,
                **({"retry_after_seconds": retry_after} if retry_after is not None else {}),
            ))
            if provider_scope == "aitunnel" and reason == "preconnect" and backup_enabled:
                delay = await text_failover.retry_after_backup_preconnect(
                    identity, call_id, primary_retry_at, model=req.model,
                )
                if delay is not None:
                    confirm_response_accounting()
                    raise _gateway_error_to_http(text_failover.primary_rate_limit_error(delay)) from exc
            if tools is None and identity is None and status == "failed":
                alternate = text_failover.next_retry_scope(
                    req.model, provider_scope, reason, attempts,
                    generation_retries=generation_retries,
                    refusal=overload if isinstance(overload, dict) else None,
                    defer_primary=balance_refused or retry_deferred,
                )
                if alternate is not None:
                    if retry_after is not None:
                        primary_retry_at = loop.time() + retry_after
                    provider_scope = alternate
                    continue
                if len(attempts) == 2 and reason is not None:
                    exhausted = text_failover.exhausted_error()
                    exhausted.details.update(context)
                    raise _gateway_error_to_http(exhausted) from exc
            if isinstance(overload, dict) and status == "failed":
                confirm_response_accounting()
                refusal = text_failover.ProviderRefusedError("Primary provider refused the request", details=overload)
                raise _gateway_error_to_http(
                    refusal, retry_after=demo_delay if tools is not None else retry_after,
                ) from exc
            if isinstance(exc, GatewayError):
                if status == "failed" and (
                    isinstance(retry_candidate, dict)
                    or details.get("provider_failure_kind") == "preconnect"
                    or isinstance(exc, DispatchDeadlineError)
                ):
                    confirm_response_accounting()
                if status == "failed" and isinstance(retry_candidate, dict):
                    exc.details.update(retry_candidate)
                if identity is not None and status == "failed" and reason == "preconnect":
                    proof = text_failover.preconnect_proof(
                        provider_scope, req.model, context["transport_stage"],
                    )
                    exc.details.update(proof)
                exc.details.setdefault("provider_charge_ambiguous", status == "ambiguous")
                # The strict, closed safe-refusal payload above is unchanged.
                # Terminal errors retain the scope of this dispatch, including
                # legacy CHAT backup errors without a durable generation identity.
                exc.details.update(context)
                raise _gateway_error_to_http(exc) from exc
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise _gateway_error_to_http(BillingReconciliationRequiredError(
                "Provider response requires reconciliation",
                details={"provider_charge_ambiguous": True, "retry_safe": False, **context},
            )) from None
        if "response_completed_ms" in transport_evidence:
            log.info("chat.provider_transport_completed",
                     **_provider_error_context(provider_scope, call_id, transport_evidence, {}),
                     **transport_diagnostics(transport_evidence))
        return response, call_id, provider_scope


async def _chat_completions_impl(
    req: ChatCompletionRequest, request: Request, *, identity: GenerationProviderIdentity | None,
    signed_identity: GenerationProviderIdentity | None,
) -> Any:
    received_at = asyncio.get_running_loop().time()
    meta = req.metadata or ChatMetadata()
    fields = {"role", "content"} if req.tools is None else None
    raw_messages = [m.model_dump(exclude_unset=True, include=fields) for m in req.messages]
    try:
        tools = await _prepare_demo_tools(req, meta, raw_messages, signed_identity)
    except GatewayError as exc:
        raise _gateway_error_to_http(exc) from exc
    filtered_messages = safety.sanitize_messages(raw_messages, include_tool_results=tools is not None)
    unit_covered = False
    if req.user is not None and meta.run_id is not None:
        unit_covered = await billing.precheck_generation_units(
            req.user, meta.project_id, meta.run_id, meta.stage, identity,
        )
    if unit_covered and meta.free:
        raise _billing_unavailable()

    if meta.require_billing:
        if req.user is None or meta.free or req.stream:
            raise HTTPException(
                status_code=422,
                detail={"error": {
                    "code": "invalid_billing_request",
                    "message": "Required billing needs a user and a paid non-streaming request",
                }},
            )
        # Cached answers cost nothing, but cannot bypass the owner's wallet
        # availability check. Do this once, before cache or provider access.
        try:
            await billing.precheck_balance(req.user, _estimate_cost(req.model, filtered_messages, tools))
        except WalletEmptyError as exc:
            raise _gateway_error_to_http(exc) from exc
        except Exception as exc:
            log.exception("required_billing.precheck_failed", user=str(req.user))
            raise _billing_unavailable() from exc

    if req.stream:
        # Pre-check balance before opening the SSE generator (cheap reject).
        # Free generations skip the floor check entirely.
        if req.user is not None and not meta.free and not unit_covered:
            try:
                await billing.precheck_balance(
                    req.user, _estimate_cost(req.model, filtered_messages)
                )
            except WalletEmptyError as exc:
                raise _gateway_error_to_http(exc) from exc
            except Exception:
                # DB unavailable — allow through; the post-stream charge will surface real failures.
                log.exception("stream.precheck_failed", user=str(req.user))

        try:
            if not llmgw.is_llmgw_model(req.model):
                raise ModelNotFoundError(f"Unknown model: {req.model}")
            shared_deadline = provider_request_deadline(
                request.headers.get("x-yleum-provider-timeout-seconds"), received_at,
                reserve=RECEIPT_RESERVE_SECONDS,
            )
            provider_scope = await text_failover.select_scope(
                identity, req.model, run_id=meta.run_id, project_id=meta.project_id, user_id=req.user,
                deadline=shared_deadline,
            )
            provider_deadline = None
            if text_failover.enabled(req.model):
                provider_deadline = shared_deadline
            elif identity is not None:
                provider_deadline = received_at + min(
                    240.0, _remaining_provider_budget(request, received_at, reserve=0),
                )
            if provider_deadline is not None and provider_deadline <= asyncio.get_running_loop().time():
                raise DispatchDeadlineError()
            provider_call_id = await generation_attempts.dispatch(identity,
                route=_CHAT_ROUTE, model=req.model, user_id=req.user,
                project_id=meta.project_id, run_id=meta.run_id, message_id=meta.message_id,
                stage=meta.stage, free=meta.free, **text_failover.scope_options(provider_scope),
            )
        except GatewayError as exc:
            raise _gateway_error_to_http(exc) from exc
        return EventSourceResponse(
            streaming.stream_completion(
                request=request,
                provider_call_id=provider_call_id,
                provider_scope=provider_scope,
                generation_identity=identity,
                provider_deadline=provider_deadline,
                model=req.model,
                messages=filtered_messages,
                user_id=req.user,
                project_id=meta.project_id,
                message_id=meta.message_id,
                run_id=meta.run_id,
                stage=meta.stage,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                free=meta.free,
            )
        )

    # ---- non-streaming path ----
    # Each new editor intent requests a new alternative. Replays of the same
    # intent already return its persisted, validated proposal at the API boundary.
    cache_key = None
    if identity is None and meta.stage != "module_design":
        cache_key = cache.make_cache_key(
            req.model,
            filtered_messages,
            user_id=str(req.user) if req.user is not None else None,
            project_id=str(meta.project_id) if meta.project_id is not None else None,
            temperature=req.temperature,
            max_tokens=req.max_tokens,
        )
    try:
        cached = await cache.get(cache_key) if cache_key is not None else None
    except Exception:
        cached = None
        log.exception("cache.get_failed", key=cache_key)

    if cached is not None and output_stop_error(completion_finish_reason(cached)) is None:
        cached.setdefault("metadata", {})
        cached["metadata"]["cache_hit"] = True
        cached["metadata"]["cost_rub"] = "0"
        # A Redis replay is a new, zero-cost request, not a second provider bill.
        for key in ("cost_provenance", "provider_request_id", "cost_usd"):
            cached["metadata"].pop(key, None)
        for key in ("cost", "cost_rub", "cost_usd"):
            (cached.get("usage") or {}).pop(key, None)
        try:
            file_logger.log_request(
                {
                    "user_id": req.user,
                    "project_id": meta.project_id,
                    "message_id": meta.message_id,
                    "model": req.model,
                    "tokens_in": cached.get("usage", {}).get("prompt_tokens", 0),
                    "tokens_out": cached.get("usage", {}).get("completion_tokens", 0),
                    "cost_rub": Decimal("0"),
                    "cache_hit": True,
                    "fallback_used": False,
                    "stream": False,
                }
            )
        except Exception:
            log.exception("cache_hit.file_log_failed")
        return cached

    # Cache miss — pre-check balance (free generations skip the floor check).
    if req.user is not None and not meta.free and not meta.require_billing and not unit_covered:
        try:
            await billing.precheck_balance(req.user, _estimate_cost(req.model, filtered_messages, tools))
        except WalletEmptyError as exc:
            raise _gateway_error_to_http(exc) from exc
        except Exception as exc:
            log.exception("precheck.db_unavailable", user=str(req.user))
            if tools is not None:
                raise _billing_unavailable() from exc

    if not llmgw.is_llmgw_model(req.model):
        raise _gateway_error_to_http(ModelNotFoundError(f"Unknown model: {req.model}"))
    response, call_id, provider_scope = await _dispatch_chat_provider(
        req, request, identity=identity, filtered_messages=filtered_messages, received_at=received_at, tools=tools,
    )

    async def settle_response() -> dict[str, Any]:
        from yleum_gateway.services.generation_response_capture import (
            confirm_response_accounting,
            remember_json_response,
        )

        output_error = _completion_output_error(response, tools)
        if tools is None or output_error is None:
            remember_json_response(response)
        known_receipt = receipt_evidence(response, **text_failover.scope_options(provider_scope))
        try:
            usage = response.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens", 0))
            tokens_out = int(usage.get("completion_tokens", 0))

            actual_model = llmgw.resolve_response_model(
                response.get("model", ""), req.model, known_receipt["provider_request_id"],
            )
            same_selection = same_model_selection(req.model, actual_model)
            if not same_selection and (is_sol_model(req.model) or is_sol_model(actual_model)):
                raise BillingReconciliationRequiredError("Provider returned a different selected model")
            if provider_scope == "aitunnel" and actual_model != req.model:
                raise BillingReconciliationRequiredError("Backup returned an unexpected model")
            fallback_used = not same_selection or provider_scope == "aitunnel"

            cache_read, cache_write = _cache_token_counts(usage, tokens_in)
            reported = read_reported_cost(response, response.pop("_provider_headers", {}), **text_failover.scope_options(provider_scope))
            response_meta = response.setdefault("metadata", {})
            provider_request_id = known_receipt["provider_request_id"]
            cost_rub, provenance = await resolve_request_cost(
                actual_model, reported=reported,
                tokens_in=tokens_in, tokens_out=tokens_out,
                cache_read_tokens=cache_read, cache_write_tokens=cache_write,
                estimated_tokens=bool(response_meta.get("estimated_tokens")),
                cache_write_factor=anthropic_cache_write_factor(actual_model, {"messages": filtered_messages}),
                **text_failover.scope_options(provider_scope),
            )

        except Exception as exc:
            try:
                await generation_attempts.finish(
                    identity, call_id, status="ambiguous", error_type=type(exc).__name__, **known_receipt,
                )
            except GatewayError as journal_error:
                raise _gateway_error_to_http(journal_error) from journal_error
            raise _gateway_error_to_http(BillingReconciliationRequiredError(
                "Provider receipt requires reconciliation",
                details={"provider_charge_ambiguous": True},
            )) from None

        try:
            await generation_attempts.finish(
                identity, call_id, status="ambiguous" if response_meta.get("estimated_tokens") else "completed",
                actual_model=actual_model, provider_request_id=provider_request_id,
                tokens_in=tokens_in, tokens_out=tokens_out,
                cache_read_tokens=cache_read, cache_write_tokens=cache_write,
                calculated_cost_rub=(Decimal(provenance["calculated_cost_rub"]) if provenance["calculated_cost_rub"] is not None else None),
                provider_cost_rub=reported.cost_rub, provider_cost_usd=reported.cost_usd,
                cost_provenance=provenance,
            )
        except GatewayError as exc:
            raise _gateway_error_to_http(exc) from exc

        # Bill (atomic): user only — service-account requests skip billing.
        if req.user is not None:
            try:
                await billing.charge(
                    provider_binding=(billing.ProviderUsageBinding(identity, call_id)
                                      if identity is not None else None),
                    user_id=req.user,
                    project_id=meta.project_id,
                    message_id=meta.message_id,
                    run_id=meta.run_id,
                    model_id=actual_model,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    cost_rub=cost_rub,
                    description=f"Completion via {actual_model}",
                    free=meta.free,
                    stage=meta.stage,
                    cache_read_tokens=cache_read,
                    cache_write_tokens=cache_write,
                    provider_request_id=str(provider_request_id or "") or None,
                    provider_cost_usd=reported.cost_usd,
                    cost_provenance=provenance,
                    **text_failover.scope_options(provider_scope),
                )
            except WalletEmptyError as exc:
                raise _gateway_error_to_http(exc) from exc
            except BillingReconciliationRequiredError as exc:
                raise _gateway_error_to_http(exc) from exc
            except Exception as exc:
                log.exception("charge_failed", user=str(req.user), model=actual_model)
                if meta.require_billing or meta.run_id is not None:
                    # Never expose or cache an answer whose wallet debit failed.
                    raise _billing_unavailable() from exc

        confirm_response_accounting()
        # Paid output may be unusable. Settlement errors remain authoritative;
        # rejected output must never reach consumers or the response cache.
        if output_error is not None:
            raise _gateway_error_to_http(output_error)

        response.setdefault("metadata", {})
        response["metadata"]["actual_model_used"] = actual_model
        response["metadata"]["fallback_used"] = fallback_used
        response["metadata"]["cost_rub"] = str(cost_rub)
        response["metadata"]["cost_provenance"] = provenance
        response["metadata"]["cache_hit"] = False

        try:
            if cache_key is not None:
                await cache.set(cache_key, response)
        except Exception:
            log.exception("cache.set_failed", key=cache_key)

        try:
            file_logger.log_request(
                {
                    "user_id": req.user,
                    "project_id": meta.project_id,
                    "message_id": meta.message_id,
                    "model": actual_model,
                    "tokens_in": tokens_in,
                    "tokens_out": tokens_out,
                    "cost_rub": cost_rub,
                    "cache_hit": False,
                    "fallback_used": fallback_used,
                    "stream": False,
                }
            )
        except Exception:
            log.exception("file_log_failed")

        return response

    # The paid response is already received. Own its settlement independently
    # of the HTTP request, then join that SAME task on disconnect: neither the
    # provider POST nor receipt/debit may be replayed after an uncertain commit.
    settlement_task = asyncio.create_task(settle_response())
    try:
        return await asyncio.shield(settlement_task)
    except asyncio.CancelledError:
        with CancelScope(shield=True):
            while True:
                try:
                    await asyncio.shield(settlement_task)
                    break
                except asyncio.CancelledError:
                    if settlement_task.cancelled():
                        raise
                    # Repeated Task.cancel must not orphan the one receipt/debit.
                except Exception as exc:
                    log.error("chat.settlement_failed_after_cancel", error_type=type(exc).__name__)
                    break
        raise


@router.post("/chat/completions")
async def chat_completions(req: ChatCompletionRequest, request: Request) -> Any:
    from yleum_gateway.services.generation_response_capture import authenticate_record, run_retained

    try:
        signed_identity = await authenticate_record(request, _CHAT_ROUTE)
        if signed_identity is not None:
            return await run_retained(
                signed_identity, _CHAT_ROUTE,
                lambda: _chat_completions_impl(req, request, identity=signed_identity, signed_identity=signed_identity),
            )
        identity = generation_attempts.parse_attempt(await request.body(), _CHAT_ROUTE)
        return await _chat_completions_impl(req, request, identity=identity, signed_identity=None)
    except GatewayError as exc:
        raise _gateway_error_to_http(exc) from exc
