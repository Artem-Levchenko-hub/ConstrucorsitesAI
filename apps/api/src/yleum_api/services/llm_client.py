"""Async клиент к LLM Gateway (OpenAI-compatible SSE) с MOCK-режимом."""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from yleum_api.core.config import get_settings
from yleum_api.services.agent_output_budget import SOL_MODEL, is_sol_model, is_sonnet55_model
from yleum_api.services.generation.provider_identity import GenerationProviderIdentity
from yleum_api.services.generation.recovery_diagnostic import (
    diagnostic_output_budget as diagnostic_output_budget,
)
from yleum_api.services.generation.recovery_trace import provider_error_context
from yleum_api.services.generation.response_auth import record_headers

log = logging.getLogger(__name__)

_INFLIGHT_POLICY = "llmgw_inflight_budget_v1"
_FAILOVER_PRECONNECT_POLICIES = ("llmgw_failover_preconnect_v1", "aitunnel_preconnect_v1")
_GENERATION_MODELS = frozenset({
    "gemini-3.1-pro-preview-customtools", "claude-sonnet-5", "claude-sonnet-5.5",
    "~anthropic/claude-sonnet-latest",
})
_provider_wait_observer: contextvars.ContextVar[
    Callable[[str, dict[str, Any]], Awaitable[None]] | None
] = contextvars.ContextVar("provider_wait_observer", default=None)


@contextmanager
def provider_wait_events(
    observer: Callable[[str, dict[str, Any]], Awaitable[None]] | None,
) -> Iterator[None]:
    """Keep a wait in the owning transcript without leaking into later calls."""
    token = _provider_wait_observer.set(observer)
    try:
        yield
    finally:
        _provider_wait_observer.reset(token)


async def recover_generation_response(
    identity: GenerationProviderIdentity, *, kimi_native: bool = False,
) -> dict[str, object] | None:
    """Read a bound durable body; absence is never inferred from transport/404."""
    from yleum_api.services.generation.response_auth import HEADER, mint_generation_response_token

    settings = get_settings()
    try:
        if not settings.generation_response_retention_enabled:
            raise ValueError
        token = mint_generation_response_token(identity, purpose="generation_response.read")
        url = (f"{settings.llm_gateway_url.rstrip('/')}"
               f"/_internal/generation-responses/{identity.attempt_id}")
        async with asyncio.timeout(30), httpx.AsyncClient(
            timeout=httpx.Timeout(30, connect=5), follow_redirects=False,
        ) as client:
            response = await client.get(
                url,
                headers={HEADER: token},
            )
            if response.status_code == 409:
                # A complete body may outlive the gateway's accounting marker.
                # This separate purpose reads committed financial evidence only;
                # it never dispatches a model or charges to discover an outcome.
                reconciled = await client.post(url + "/reconcile", headers={
                    HEADER: mint_generation_response_token(
                        identity, purpose="generation_response.reconcile",
                    ),
                })
                if reconciled.status_code != 200:
                    raise ValueError
                result = reconciled.json()
                if (
                    not isinstance(result, dict)
                    or set(result) != {"version", "identity", "state"}
                    or type(result["version"]) is not int or result["version"] != 1
                    or result["identity"] != identity.to_wire() or result["state"] != "confirmed"
                ):
                    raise ValueError
                response = await client.get(url, headers={
                    HEADER: mint_generation_response_token(
                        identity, purpose="generation_response.read",
                    ),
                })
        if response.status_code != 200:
            raise ValueError
        value = response.json()
        if (
            not isinstance(value, dict) or type(value.get("version")) is not int
            or value["version"] != 1
            or value.get("identity") != identity.to_wire()
        ):
            raise ValueError
        if value.get("state") == "pending" and set(value) == {"version", "identity", "state"}:
            return None
        if (
            value.get("state") == "rejected"
            and set(value) == {"version", "identity", "state", "error"}
            and is_durable_native_transcript_refusal(value["error"])
        ):
            from yleum_api.services.generation.provider_attempts import (
                require_native_transcript_refusal,
            )

            await require_native_transcript_refusal(identity)
            raise NativeTranscriptRefusal()
        result = value.get("response")
        if value.get("state") != "stored" or not isinstance(result, dict):
            raise ValueError
        if result.get("format") == "json":
            status, body = result.get("status"), result.get("body")
            if type(status) is not int or not isinstance(body, dict):
                raise ValueError
            if (
                kimi_native and status == 502
                and set(value) == {"version", "identity", "state", "response"}
                and set(result) == {"format", "status", "body"}
                and set(body) == {"type", "error"} and body["type"] == "error"
                and is_kimi_unusable_output(body["error"])
            ):
                # The signed read returns stored only after matching accounting.
                raise SettledKimiOutputInvalid()
            if status >= 400:
                raise _gateway_failure(httpx.Response(status, json=body))
            return body
        if result.get("format") == "sse" and isinstance(result.get("events"), list):
            events = result["events"]
            if not events or events[-1] != "[DONE]":
                raise ValueError
            for event in events[:-1]:
                if not isinstance(event, str):
                    raise ValueError
                document = json.loads(event)
                if not isinstance(document, dict) or "error" in document:
                    raise ValueError
            return result
        raise ValueError
    except LLMError:
        raise
    except Exception:
        raise LLMError(
            "Generation response recovery is indeterminate",
            code="generation_response_indeterminate",
            provider_charge_ambiguous=True, retry_safe=False,
        ) from None


async def require_recovered_response(
    identity: GenerationProviderIdentity | None, *, kimi_native: bool = False,
) -> dict[str, object]:
    """A resumed logical call reads only its original retained response."""
    if identity is None:
        raise LLMError(
            "Generation response has no owning attempt",
            code="generation_response_indeterminate", retry_safe=False,
            provider_charge_ambiguous=True,
        )
    result = await (
        recover_generation_response(identity, kimi_native=True) if kimi_native
        else recover_generation_response(identity)
    )
    if result is None:
        raise LLMError(
            "Generation response is still pending",
            code="generation_response_pending", retry_safe=False,
            provider_charge_ambiguous=True,
        )
    return result


# Free-generation flag for the current generation, set by routers/messages.py
# before the pipeline runs. Threading a `free=` param through every generator
# (director_polish, multipass, _run_pass) would be noisy; a contextvar rides the
# same async task tree (asyncio.gather children inherit it). The gateway reads
# metadata.free to skip the wallet debit while still logging Usage.
_free_generation: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "omnia_free_generation", default=False
)


def set_free_generation(value: bool) -> None:
    """Mark the current async context as a free (non-billed) generation."""
    _free_generation.set(value)


_generation_billing_context: contextvars.ContextVar[tuple[str, str, str] | None] = (
    contextvars.ContextVar("generation_billing_context", default=None)
)


def set_generation_billing_context(run_id: Any, user_id: Any, project_id: Any) -> None:
    _generation_billing_context.set((str(run_id), str(user_id), str(project_id)))


def _billing_metadata(user_id: str | None, project_id: str | None) -> dict[str, str]:
    context = _generation_billing_context.get()
    if context is None or project_id != context[2] or (user_id and user_id != context[1]):
        return {}
    return {"run_id": context[0], "user_id": context[1]}


def aggregate_pass_usage(*usages: dict[str, Any] | None) -> dict[str, Any]:
    """Sum tokens / cost across pass usages. None entries treated as zeros."""
    return {
        "tokens_in": sum(int((u or {}).get("tokens_in", 0)) for u in usages),
        "tokens_out": sum(int((u or {}).get("tokens_out", 0)) for u in usages),
        "cost_rub": sum(float((u or {}).get("cost_rub", 0.0)) for u in usages),
        "passes": len([u for u in usages if u is not None]),
    }


class LLMError(Exception):
    """Safe nonstream failure metadata; unknown POST outcomes are never replay-safe."""

    def __init__(
        self, message: str, *, code: str | None = None, http_status: int | None = None,
        upstream_http_status: int | None = None,
        provider_charge_ambiguous: bool | None = None, retry_safe: bool = False,
        provider_refusal_category: str | None = None,
        retry_after_seconds: int | None = None,
        retry_policy: str | None = None,
        finish_reason: object = None, requested_max_tokens: object = None,
        completion_tokens: object = None,
        provider_scope: object = None, transport_stage: object = None,
        provider_call_id: object = None,
        provider_stream_context: dict[str, str | int] | None = None,
        unconfirmed_gateway_503: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status
        self.upstream_http_status = upstream_http_status
        self.provider_charge_ambiguous = provider_charge_ambiguous
        self.retry_safe = retry_safe
        self.provider_refusal_category = provider_refusal_category
        self.retry_after_seconds = retry_after_seconds
        self.retry_policy = retry_policy
        context = provider_error_context({
            "provider_scope": provider_scope, "transport_stage": transport_stage,
            "provider_call_id": provider_call_id,
        })
        self.provider_scope = context.get("provider_scope")
        self.transport_stage = context.get("transport_stage")
        self.provider_call_id = context.get("provider_call_id")
        self.provider_stream_context = provider_stream_context or {}
        self._unconfirmed_gateway_503 = unconfirmed_gateway_503
        self.finish_reason = (
            finish_reason if isinstance(finish_reason, str) and finish_reason in {
                "stop", "tool_calls", "length", "content_filter", "refusal", "pause_turn",
            } else "unknown" if finish_reason is not None else None
        )
        self.requested_max_tokens = (
            requested_max_tokens if type(requested_max_tokens) is int
            and 0 < requested_max_tokens < 2**63 else None
        )
        self.completion_tokens = (
            completion_tokens if type(completion_tokens) is int
            and 0 <= completion_tokens < 2**63 else None
        )

    @property
    def is_unconfirmed_gateway_503(self) -> bool:
        """A bare local gateway 503 can be reconciled against its original attempt."""
        return self.http_status == 503 and self._unconfirmed_gateway_503


class LLMOutputTruncated(LLMError):
    """A confirmed response ended at its ceiling; its partial content is discarded."""

    def __init__(self, *, requested_max_tokens: object, completion_tokens: object) -> None:
        super().__init__(
            "Ответ модели достиг предела вывода; неприменённое действие нужно разбить.",
            code="provider_output_truncated", http_status=200, retry_safe=False,
            finish_reason="length", requested_max_tokens=requested_max_tokens,
            completion_tokens=completion_tokens,
        )


class NativeTranscriptRefusal(LLMError):
    """An owned attempt closed at gateway validation before provider dispatch."""

    def __init__(self) -> None:
        super().__init__(
            "Локальный шлюз отклонил структуру истории запроса.",
            code="native_transcript_rejected", http_status=400,
            provider_charge_ambiguous=False,
        )


class SettledKimiOutputInvalid(LLMError):
    """The paid Kimi attempt is retained; its unusable output cannot be replayed."""

    def __init__(self) -> None:
        super().__init__(
            "PROVIDER_OUTPUT_INVALID: ответ модели не принят; автоматический повтор остановлен.",
            code="provider_output_invalid", http_status=502,
            provider_charge_ambiguous=False, retry_safe=False,
        )


def is_kimi_unusable_output(error: object) -> bool:
    return (
        isinstance(error, dict)
        and set(error) == {"type", "code", "message", "retry_safe"}
        and error["type"] == error["code"] == "provider_output_invalid"
        and error["message"] == "Provider response did not contain a usable assistant turn"
        and error["retry_safe"] is False
    )


class ProviderChainExhausted(LLMError):
    """Both route refusals are confirmed for this request. Neither may be replayed."""

    def __init__(self) -> None:
        super().__init__(
            "PROVIDERS_EXHAUSTED: LLMGW и AITunnel отклонили запрос. "
            "Автоматический повтор остановлен.",
            code="providers_exhausted", http_status=503, provider_charge_ambiguous=False,
        )


def is_provider_chain_exhausted(error: object) -> bool:
    if (
        not isinstance(error, dict) or set(error) - {"type", "code", "message", "details"}
        or error.get("type") != "model_unavailable"
        or error.get("code", "model_unavailable") != "model_unavailable"
    ):
        return False
    details = error.get("details")
    return (
        isinstance(details, dict)
        and set(details) == {"provider_failure_kind", "provider_charge_ambiguous", "retry_safe"}
        and details["provider_failure_kind"] == "providers_exhausted"
        and details["provider_charge_ambiguous"] is False and details["retry_safe"] is False
    )


def is_durable_native_transcript_refusal(error: object) -> bool:
    if (
        not isinstance(error, dict) or error.get("type") != "invalid_request_error"
        or set(error) - {"type", "details", "message"}
    ):
        return False
    details = error.get("details")
    return (
        isinstance(details, dict)
        and set(details) == {"kind", "reason", "provider_charge_ambiguous", "durable"}
        and details["kind"] == details["reason"] == "native_transcript_rejected"
        and details["provider_charge_ambiguous"] is False
        and details["durable"] is True
    )


_GATEWAY_ERROR_CODES = {
    "model_unavailable", "model_not_found", "validation_failed", "wallet_empty",
    "billing_reconciliation_required",
    "provider_output_invalid", "provider_output_filtered",
}


def rate_limit_retry_delay(details: object) -> int | None:
    """Accept only the Gateway's post-journal, closed refusal policy contract."""
    if not isinstance(details, dict) or not (
        type(details.get("upstream_http_status")) is int
        and details.get("provider_refusal_category") == "rate_limit"
        and details.get("provider_charge_ambiguous") is False
        and details.get("retry_safe") is True
    ):
        return None
    policy = details.get("retry_policy")
    if policy == _INFLIGHT_POLICY:
        if details["upstream_http_status"] != 402 or details.get("provider_scope") != "llmgw":
            return None
        # This provider promises a delay, never an immediate billing retry.
        delay = details.get("retry_after_seconds")
        return delay if type(delay) is int and 0 < delay <= 86_400 else None
    if policy != "llmgw_key_rate_limit_v1" or details["upstream_http_status"] != 429:
        return None
    delay = details.get("retry_after_seconds", 0)
    return delay if type(delay) is int and 0 <= delay <= 86_400 else None


def inflight_budget_delay(failure: LLMError) -> int | None:
    """Only a fully validated Gateway contract may enter a budget wait."""
    if failure.retry_policy != _INFLIGHT_POLICY:
        return None
    return _provider_refusal_delay(failure)


def _provider_refusal_delay(failure: LLMError) -> int | None:
    return rate_limit_retry_delay({
        "retry_policy": failure.retry_policy,
        "upstream_http_status": failure.upstream_http_status,
        "provider_scope": failure.provider_scope,
        "provider_refusal_category": failure.provider_refusal_category,
        "provider_charge_ambiguous": failure.provider_charge_ambiguous,
        "retry_safe": failure.retry_safe,
        "retry_after_seconds": failure.retry_after_seconds,
    })


async def _wait_for_provider_refusal(failure: LLMError, deadline: float) -> None:
    """Wait before a verified child, never shorten Retry-After or renew a clock."""
    from yleum_api.services.generation.recovery_reconciliation import provider_dispatch_remaining

    delay = _provider_refusal_delay(failure)
    loop = asyncio.get_running_loop()
    remaining = provider_dispatch_remaining()
    if remaining is not None:
        deadline = min(deadline, loop.time() + remaining)
    if delay is None or delay >= deadline - loop.time():
        failure.retry_safe = False
        raise failure
    observer = _provider_wait_observer.get()
    if observer is not None:
        budget = failure.retry_policy == _INFLIGHT_POLICY
        human = "Жду освобождения бюджета модели" if budget else "Жду снятия ограничения частоты"
        await observer("agent.wait", {
            "human": human,
            "tool": "provider_request",
            "detail": (
                f"Провайдер временно зарезервировал бюджет. Жду {delay} с "
                "и продолжаю тот же шаг; выполненные команды не повторяются."
                if budget else f"Провайдер ограничил частоту запросов. Продолжаю через {delay} с."
            ),
        })
    if delay:
        await asyncio.sleep(delay)
    if loop.time() >= deadline:
        failure.retry_safe = False
        raise failure


def _overload_refusal_details(error: object) -> bool:
    """Only the primary gateway's closed, committed refusal authorizes a child."""
    from uuid import UUID

    if (not isinstance(error, dict) or set(error) - {"type", "code", "message", "details"}
            or error.get("code") != "api_error" or error.get("type", "api_error") != "api_error"):
        return False
    details = error.get("details")
    required = {"provider_failure_kind", "provider_charge_ambiguous", "retry_safe",
                "retry_policy", "upstream_http_status"}
    if (not isinstance(details, dict) or not required <= set(details)
            or set(details) - required - {"provider_call_id"}):
        return False
    if "provider_call_id" in details:
        try:
            value = details["provider_call_id"]
            if not isinstance(value, str) or str(UUID(value)) != value:
                return False
        except ValueError:
            return False
    status, policy = details["upstream_http_status"], details["retry_policy"]
    if (
        details["provider_failure_kind"] != "upstream_refused"
        or details["provider_charge_ambiguous"] is not False
        or details["retry_safe"] is not True
        or type(status) is not int
        or not isinstance(policy, str)
    ):
        return False
    if policy == "llmgw_http_refused_v1":
        return 400 <= status <= 599
    return status in {
        "llmgw_overload_v1": {502},  # Retained pre-upgrade responses.
        "llmgw_unavailable_v1": {500, 502, 503, 504},
    }.get(policy, set())


def _refusal_document(raw: bytes | str) -> object:
    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("duplicate refusal field")
            value[key] = item
        return value
    try:
        return json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None


def _stream_overload_refused(raw: str) -> bool:
    if len(raw.encode("utf-8")) > 16_384:
        return False
    body = _refusal_document(raw)
    return (isinstance(body, dict) and set(body) == {"error"}
            and _overload_refusal_details(body["error"]))


def _response_overload_refused(response: httpx.Response) -> bool:
    if response.status_code != 503 or len(response.content) > 16_384 or response.history:
        return False
    body = _refusal_document(response.content)
    if not isinstance(body, dict):
        return False
    if set(body) == {"detail"}:
        body = body["detail"]
    if (not isinstance(body, dict) or set(body) - {"type", "error"}
            or body.get("type", "error") != "error"):
        return False
    return _overload_refusal_details(body.get("error"))


def _dispatch_deadline_failure(error: object) -> LLMError | None:
    """Validate the closed no-dispatch marker shared by text and native routes."""
    code = "deadline_before_dispatch"
    if (
        not isinstance(error, dict) or set(error) - {"type", "code", "message", "details"}
        or not {"type", "code"} & error.keys()
        or any(error[key] != code for key in ("type", "code") if key in error)
    ):
        return None
    details = error.get("details")
    if not isinstance(details, dict):
        return None
    context_fields = {"provider_scope", "transport_stage", "provider_call_id"}
    context = {key: details[key] for key in context_fields & details.keys()}
    required = {"provider_failure_kind", "provider_charge_ambiguous", "retry_safe"}
    if (
        set(details) - context_fields != required or provider_error_context(context) != context
        or details["provider_failure_kind"] != code
        or details["provider_charge_ambiguous"] is not False
        or details["retry_safe"] is not False
    ):
        return None
    return LLMError(
        "Время запроса истекло до отправки провайдеру; новый запрос не отправлен.",
        code=code, http_status=504, provider_charge_ambiguous=False, retry_safe=False,
        **context,
    )


def unconfirmed_stream_diagnostics(details: dict[str, Any]) -> dict[str, str | int]:
    outcome = details.get("provider_stream_outcome")
    if (
        details.get("provider_scope") != "aitunnel"
        or details.get("provider_charge_ambiguous") is not True
        or details.get("retry_safe") is not False or outcome not in ("output_limit", "error")
    ):
        return {}
    cap = details.get("provider_output_cap_tokens")
    if "provider_output_cap_tokens" in details and (
        type(cap) is not int or not 1 <= cap <= 2_000_000
    ):
        return {}
    context = {"provider_stream_outcome": outcome}
    if cap is not None:
        context["provider_output_cap_tokens"] = cap
    return context


def _gateway_failure(response: httpx.Response) -> LLMError:
    if _response_overload_refused(response):
        body = response.json()
        refusal_error = body.get("detail", body)["error"]
        return LLMError("Primary provider explicitly refused the request", code="upstream_refused",
                        http_status=503,
                        upstream_http_status=refusal_error["details"]["upstream_http_status"],
                        provider_charge_ambiguous=False, retry_safe=True)
    # Never forward provider messages, raw bodies, headers or URLs to the agent.
    error: dict[str, Any] = {}
    body = _refusal_document(response.content)
    detail = body.get("detail") if isinstance(body, dict) else None
    if (
        response.status_code == 504 and len(response.content) <= 16_384 and not response.history
        and isinstance(body, dict)
    ):
        if set(body) == {"detail"} and isinstance(detail, dict) and set(detail) == {"error"}:
            dispatch_error = detail["error"]
        elif set(body) == {"type", "error"} and body["type"] == "error":
            dispatch_error = body["error"]
        else:
            dispatch_error = None
        if (deadline_failure := _dispatch_deadline_failure(dispatch_error)) is not None:
            return deadline_failure
    if (
        response.status_code == 503 and len(response.content) <= 16_384 and not response.history
        and isinstance(body, dict) and set(body) == {"type", "error"} and body["type"] == "error"
        and is_provider_chain_exhausted(body["error"])
    ):
        return ProviderChainExhausted()
    native_rate_refusal = False
    if isinstance(detail, dict):
        candidate = detail.get("error")
        if isinstance(candidate, dict):
            error = candidate
    elif (response.status_code in {402, 429, 502} and len(response.content) <= 16_384
          and not response.history and isinstance(body, dict)
          and not set(body) - {"type", "error"} and body.get("type", "error") == "error"):
        candidate = body.get("error")
        if response.status_code == 502:
            if (details := _native_preconnect_details(candidate)) is not None:
                error = {"code": "model_unavailable", "details": details}
        elif (isinstance(candidate, dict)
                and not set(candidate) - {"type", "code", "message", "details"}
                and candidate.get("type") == "api_error"
                and candidate.get("code", "api_error") == "api_error"):
            details = candidate.get("details")
            if (
                isinstance(details, dict)
                and details.get("upstream_http_status") == response.status_code
                and rate_limit_retry_delay(details) is not None
                and (response.status_code == 402 or set(details) <= {
                    "upstream_http_status", "provider_refusal_category",
                    "provider_charge_ambiguous", "retry_safe", "retry_policy",
                    "retry_after_seconds",
                })
            ):
                # Recover the same refusal from the native envelope after restart.
                # The caller still needs the exact committed SQL parent receipt.
                error = {"code": "model_unavailable", "details": details}
                native_rate_refusal = True
    raw_code = error.get("code")
    code = raw_code if isinstance(raw_code, str) and raw_code in _GATEWAY_ERROR_CODES else None
    details = error.get("details")
    details = details if isinstance(details, dict) else {}
    context = provider_error_context(details)
    if (
        response.status_code == 504 and len(response.content) <= 16_384
        and raw_code == "response_deadline_exceeded"
        and details.get("provider_failure_kind") == "response_deadline"
        and details.get("provider_charge_ambiguous") is True
        and details.get("retry_safe") is False
        and not (type(details.get("upstream_http_status")) is int
                 and 400 <= details["upstream_http_status"] <= 599)
    ):
        return LLMError(
            "Локальный лимит ожидания ответа модели истёк; результат запроса требует сверки.",
            code="response_deadline_exceeded", http_status=504,
            provider_charge_ambiguous=True, retry_safe=False,
            provider_scope=context.get("provider_scope"),
            transport_stage=context.get("transport_stage"),
            provider_call_id=context.get("provider_call_id"),
        )
    raw_status = details.get("upstream_http_status")
    upstream = raw_status if type(raw_status) is int and 400 <= raw_status <= 599 else None
    raw_ambiguity = details.get("provider_charge_ambiguous")
    ambiguous = raw_ambiguity if type(raw_ambiguity) is bool else None
    preconnect_claim = details.get("provider_failure_kind") == "preconnect"
    stage = details.get("transport_stage")
    if preconnect_claim and stage in ("sending", "awaiting_headers", "headers", "body", "complete"):
        ambiguous = True
    category = details.get("provider_refusal_category")
    category = (
        category if isinstance(category, str) and category in {"access", "funds", "rate_limit"}
        and upstream is not None and 400 <= upstream < 500 else None
    )
    preconnect_policy = _committed_preconnect_policy({"error": error})
    requires_failover_proof = (
        details.get("provider_scope") == "aitunnel"
        or details.get("retry_policy") in _FAILOVER_PRECONNECT_POLICIES
    )
    retry_safe = (
        response.status_code == 502 and code == "model_unavailable"
        and ambiguous is False and preconnect_claim
        and details.get("retry_safe") is not False
        and "upstream_http_status" not in details
        and (not requires_failover_proof or preconnect_policy in _FAILOVER_PRECONNECT_POLICIES)
    )
    rate_delay = (
        rate_limit_retry_delay(details)
        if (response.status_code == 502 or native_rate_refusal) and code == "model_unavailable"
        and len(response.content) <= 16_384
        and not response.history
        and error.get("type", "model_unavailable") == "model_unavailable" else None
    )
    retry_safe = retry_safe or rate_delay is not None
    stream_context = (
        unconfirmed_stream_diagnostics(details)
        if response.status_code == 502 and code == "model_unavailable"
        and len(response.content) <= 16_384 and not response.history
        and details.get("provider_receipt_failure") in (
            "receipt_incomplete", "receipt_upstream_error",
        )
        else {}
    )
    output_limit = stream_context.get("provider_stream_outcome") == "output_limit"
    if output_limit:
        cap = stream_context.get("provider_output_cap_tokens")
        limit = f" ({cap} токенов)" if cap is not None else ""
        message = f"LLM-провайдер достиг предела вывода{limit}. Учёт запроса требует сверки."
    elif rate_delay is not None and upstream == 402:
        message = "Временно занят резерв бюджета LLM-провайдера."
    elif category == "funds":
        message = "Недостаточно средств у LLM-провайдера."
    elif category == "access":
        message = "LLM-провайдер отклонил доступ к запросу."
    elif category == "rate_limit":
        message = "LLM-провайдер ограничил частоту запросов."
    elif upstream == 401:
        message = "Требуется проверка доступа и средств у LLM-провайдера (HTTP 401)."
    elif upstream == 403:
        message = "LLM-провайдер запретил доступ к запросу (HTTP 403)."
    elif upstream == 402:
        message = "LLM-провайдер отклонил запрос по оплате (HTTP 402)."
    elif upstream == 429 or (upstream is None and response.status_code == 429):
        message = "LLM-провайдер вернул HTTP 429; точная причина не установлена, требуется сверка."
    elif upstream is not None:
        message = f"LLM-провайдер завершил запрос ошибкой (HTTP {upstream})."
    elif code == "wallet_empty":
        message = "Недостаточно средств на балансе Yleum для этого запроса."
    elif code == "billing_reconciliation_required":
        message = "Результат запроса к LLM-провайдеру требует сверки."
    elif (code == "model_unavailable"
          and details.get("provider_failure_kind") == "providers_exhausted"):
        message = "LLMGW и AITunnel отклонили запрос. Автоматический повтор остановлен."
    elif retry_safe:
        message = "Не удалось установить соединение с LLM-провайдером."
    else:
        message = (
            "Не получен подтверждённый результат LLM-запроса "
            f"(gateway HTTP {response.status_code})."
        )
    return LLMError(
        message, code=code, http_status=response.status_code, upstream_http_status=upstream,
        provider_charge_ambiguous=ambiguous, retry_safe=retry_safe,
        provider_refusal_category=category,
        retry_after_seconds=rate_delay,
        retry_policy=details["retry_policy"] if rate_delay is not None else preconnect_policy,
        provider_scope=context.get("provider_scope"),
        transport_stage=context.get("transport_stage"),
        provider_call_id=context.get("provider_call_id"),
        finish_reason="length" if output_limit else None,
        provider_stream_context=stream_context,
        # Explicit errors may use a code outside the public diagnostic allowlist.
        unconfirmed_gateway_503=(
            response.status_code == 503 and not response.history and not isinstance(detail, dict)
            and not (
                isinstance(body, dict) and ("code" in body or isinstance(body.get("error"), dict))
            )
        ),
    )


async def stream_chat_completion(
    messages: list[dict[str, str]],
    model: str,
    user_id: str,
    project_id: str,
    message_id: str,
) -> AsyncIterator[dict[str, Any]]:
    """Yields events:
    - {"delta": "..."} — текстовый чанк
    - {"usage": {"tokens_in", "tokens_out", "cost_rub"}} — финальная статистика
    - {"error": "..."} — ошибка (после неё — конец)
    """
    settings = get_settings()
    if settings.mock_llm:
        async for event in _mock_stream(messages):
            yield event
        return

    url = f"{settings.llm_gateway_url.rstrip('/')}/v1/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "user": user_id,
        "metadata": {
            "project_id": project_id,
            **_billing_metadata(user_id, project_id),
            "message_id": message_id,
            "free": _free_generation.get(),
        },
    }
    from yleum_api.services.generation.provider_attempts import prepare_generation_attempt
    from yleum_api.services.generation.recovery_reconciliation import begin_provider_dispatch
    deadline = asyncio.get_running_loop().time() + 300.0
    begin_provider_dispatch(
        "sse", allowance=_chat_dispatch_allowance(payload), seconds=300.0,
        preconnect_allowance=_chat_attempt_allowance(payload),
    )
    identity = await prepare_generation_attempt(payload, "/v1/chat/completions")
    try:
        async for data in _chat_stream_data(payload, url, identity, deadline):
            if data.get("error"):
                yield {"error": _stream_error_message(data["error"])}
                return
            choices = data.get("choices") or [{}]
            delta = choices[0].get("delta", {}).get("content")
            if delta:
                yield {"delta": delta}
            usage = data.get("usage")
            if usage:
                meta = data.get("metadata") or {}
                cost_rub = float(meta.get("cost_rub") or usage.get("cost_rub", 0))
                yield {
                    "usage": {
                        "tokens_in": usage.get("prompt_tokens", 0),
                        "tokens_out": usage.get("completion_tokens", 0),
                        "cost_rub": cost_rub,
                    }
                }
    except LLMError as exc:
        yield {"error": str(exc)}
    except (httpx.HTTPError, TimeoutError) as exc:
        # Transport logs must not include request bodies/headers or private URLs.
        log.warning("LLM stream transport failed: %s", type(exc).__name__)
        yield {
            "error": f"http: {exc}"
            if identity is None
            else "LLM stream outcome could not be confirmed"
        }


def _stream_error_message(error: object) -> str:
    raw = (error.get("message") if isinstance(error, dict) else str(error)) or "upstream error"
    low = raw.lower()
    if any(key in low for key in ("budget", "balance", "money", "out of")):
        return "Недостаточно средств на балансе LLM-провайдера — пополни баланс и попробуй снова."
    if "rate" in low or "429" in low:
        return "Провайдер перегружен (rate-limit) — попробуй ещё раз через минуту."
    if any(key in low for key in ("unavailable", "501", "unknown main", "not available")):
        return "Модель временно недоступна у провайдера — попробуй другую модель или позже."
    return f"Ошибка LLM-провайдера: {raw[:200]}"


def _chat_uses_total_deadline(model: str, identity: GenerationProviderIdentity | None) -> bool:
    return identity is not None or is_sonnet55_model(model) or is_sol_model(model)


def _chat_remaining_seconds(
    deadline: float, *, timed_request: bool, legacy_seconds: float,
    durable_seconds: float | None = None,
) -> float:
    """SQL waits and retries spend the original clock, never a new HTTP window."""
    remaining = deadline - asyncio.get_running_loop().time() if timed_request else legacy_seconds
    if durable_seconds is not None:
        remaining = min(remaining, durable_seconds)
    if remaining <= 0:
        raise TimeoutError
    return remaining


async def _chat_stream_data(
    payload: dict[str, Any],
    url: str,
    identity: GenerationProviderIdentity | None,
    deadline: float,
) -> AsyncIterator[dict[str, Any]]:
    from yleum_api.services.generation.provider_attempts import (
        attach_identity,
        confirm_generation_preconnect,
        mark_generation_wire_outward,
        prepare_generation_attempt,
        reserve_generation_wire,
    )
    from yleum_api.services.generation.recovery_reconciliation import (
        provider_dispatch_remaining,
        provider_reconciliation_requested,
    )

    start_attempt = 0
    overload_used = False
    if provider_reconciliation_requested():
        try:
            retained = await require_recovered_response(identity)
        except LLMError as failure:
            start_attempt, identity, overload_used, deadline = await _resume_chat_dispatch(
                payload, identity, failure,
            )
        else:
            events = retained.get("events")
            if retained.get("format") != "sse" or not isinstance(events, list):
                raise LLMError(
                    "Stored generation response has a conflicting format",
                    code="generation_response_indeterminate", retry_safe=False,
                    provider_charge_ambiguous=True,
                )
            for event in events[:-1]:
                yield json.loads(event)
            return

    allowance = _chat_dispatch_allowance(payload) if identity is not None else 1
    if start_attempt >= allowance:
        raise LLMError("Stored provider dispatch budget is exhausted",
                       code="generation_response_indeterminate", retry_safe=False,
                       provider_charge_ambiguous=True)
    legacy_allowance = _chat_attempt_allowance(payload) if identity is not None else 1
    outward_event = False
    accepted_headers = False
    timed_request = _chat_uses_total_deadline(payload["model"], identity)
    async with asyncio.timeout_at(deadline if timed_request else None):
        for attempt in range(start_attempt, allowance):
            remaining = _chat_remaining_seconds(
                deadline, timed_request=timed_request, legacy_seconds=300.0,
            )
            wire = await reserve_generation_wire(identity, wire_attempt=attempt)
            remaining = _chat_remaining_seconds(
                deadline, timed_request=timed_request, legacy_seconds=remaining,
                durable_seconds=provider_dispatch_remaining(),
            )
            attach_identity(payload, identity)
            retry_parent = False
            refusal_failure: LLMError | None = None
            try:
                timeout = httpx.Timeout(remaining, connect=min(5.0, remaining), read=remaining)
                async with httpx.AsyncClient(timeout=timeout) as client:
                    async with client.stream(
                        "POST",
                        url,
                        json=payload,
                        headers=record_headers(identity, (
                            {"x-yleum-provider-timeout-seconds": str(remaining)}
                            if timed_request
                            else None
                        )),
                    ) as response:
                        accepted_headers = True
                        if response.status_code >= 400:
                            await response.aread()
                            http_failure = _gateway_failure(response)
                            if (_provider_refusal_delay(http_failure) is not None
                                    and identity is not None):
                                if attempt + 1 >= allowance:
                                    http_failure.retry_safe = False
                                    raise http_failure
                                refusal_failure = http_failure
                                retry_parent = True
                            elif (
                                identity is not None
                                and attempt + 1 < allowance
                                and _http_child_refusal(
                                    response, attempt, legacy_allowance, overload_used
                                )
                            ):
                                overload_used = (
                                    overload_used or _response_overload_refused(response)
                                )
                                retry_parent = True
                            else:
                                if identity is None:
                                    raise LLMError(
                                        f"gateway {response.status_code}: {response.content!r}"
                                    )
                                raise http_failure
                        else:
                            async for line in response.aiter_lines():
                                if not line.startswith("data:"):
                                    continue
                                chunk = line[5:].strip()
                                if not chunk or chunk == "[DONE]":
                                    continue
                                try:
                                    data = json.loads(chunk)
                                except json.JSONDecodeError:
                                    if not outward_event:
                                        await mark_generation_wire_outward(wire, identity)
                                    outward_event = True
                                    continue
                                if not isinstance(data, dict):
                                    if not outward_event:
                                        await mark_generation_wire_outward(wire, identity)
                                    outward_event = True
                                    continue
                                if (
                                    identity is not None
                                    and not outward_event
                                    and attempt + 1 < allowance
                                    and _stream_child_refusal(
                                        data, chunk, attempt, legacy_allowance, overload_used
                                    )
                                ):
                                    overload_used = (
                                        overload_used or _stream_overload_refused(chunk)
                                    )
                                    retry_parent = True
                                    break
                                # Role/usage events count even if the UI mapper yields no text.
                                if not outward_event:
                                    await mark_generation_wire_outward(wire, identity)
                                outward_event = True
                                yield data
                                if data.get("error"):
                                    return
                            if not retry_parent:
                                return
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if outward_event or accepted_headers:
                    raise
                await confirm_generation_preconnect(wire, identity)
                if attempt + 1 >= legacy_allowance:
                    raise
            if refusal_failure is not None:
                await _wait_for_provider_refusal(refusal_failure, deadline)
            else:
                await asyncio.sleep(0.5)
            if retry_parent:
                identity = await prepare_generation_attempt(
                    payload, "/v1/chat/completions", parent=identity
                )
                accepted_headers = False  # A verified closed parent permits a fresh attempt.


def _http_child_refusal(
    response: httpx.Response, attempt: int, legacy_allowance: int, overload_used: bool,
) -> bool:
    return (
        _allow_preconnect_child(_response_preconnect_policy(response), attempt, legacy_allowance)
        or (_response_overload_refused(response) and not overload_used)
    )


def _stream_child_refusal(
    data: dict[str, Any], raw: str, attempt: int, legacy_allowance: int, overload_used: bool,
) -> bool:
    if set(data) != {"error"} or len(raw.encode("utf-8")) > 16_384:
        return False
    policy = _committed_preconnect_policy(_refusal_document(raw))
    return (_allow_preconnect_child(policy, attempt, legacy_allowance)
            or (_stream_overload_refused(raw) and not overload_used))


def _allow_preconnect_child(policy: str | None, attempt: int, legacy_allowance: int) -> bool:
    # An explicitly authorized alternate also works for the default-output collector.
    return policy is not None and (
        attempt + 1 < legacy_allowance or (policy in _FAILOVER_PRECONNECT_POLICIES and attempt == 0)
    )


def _chat_dispatch_allowance(payload: dict[str, Any]) -> int:
    # Extra slots require committed refusals; ordinary transport retries retain
    # their old cap. Saved V3 plans never gain a new allowance after a rollout.
    from yleum_api.services.generation.recovery_reconciliation import (
        provider_dispatch_wire_allowance,
    )
    allowance = _chat_attempt_allowance(payload)
    model = payload.get("model")
    if model in {"claude-sonnet-5.5", SOL_MODEL}:
        allowance += 1
    if model in _GENERATION_MODELS or model == SOL_MODEL:
        allowance += 2
    saved = provider_dispatch_wire_allowance()
    return min(allowance, saved) if saved is not None else allowance


def _chat_attempt_allowance(payload: dict[str, Any]) -> int:
    # Mirror only known existing llmgw adapter branches. Unknown models cannot
    # acquire a retry allowance by claiming an arbitrary metadata value.
    model = payload.get("model")
    if model not in _GENERATION_MODELS:
        return 1
    if (
        not payload.get("stream")
        and model == "claude-sonnet-5.5"
        and (payload.get("max_tokens") is None)
    ):
        return 1  # collect_response never had the sync adapter's second attempt.
    return 2


def _committed_preconnect_policy(data: object) -> str | None:
    if not isinstance(data, dict):
        return None
    error = data.get("error")
    if not isinstance(error, dict) or error.get("code") != "model_unavailable":
        return None
    details = error.get("details")
    if not isinstance(details, dict) or not (
        details.get("provider_failure_kind") == "preconnect"
        and details.get("provider_charge_ambiguous") is False
        and details.get("retry_safe") is True
        and "upstream_http_status" not in details
        and details.get("transport_stage") in (None, "connect")
    ):
        return None
    policy = details.get("retry_policy")
    if not isinstance(policy, str):
        return None
    if policy == "llmgw_preconnect_v1":
        return policy if details.get("provider_scope") in (None, "llmgw") else None
    if policy not in _FAILOVER_PRECONNECT_POLICIES:
        return None
    scope = "aitunnel" if policy == "aitunnel_preconnect_v1" else "llmgw"
    if details.get("provider_scope") != scope or details.get("transport_stage") != "connect":
        return None
    if details.get("provider_transport_stage", "connect") != "connect":
        return None
    receipt = {"provider_request_id", "provider_cost_rub", "provider_cost_usd"}
    expected = {
        "provider_failure_kind", "provider_charge_ambiguous", "retry_safe", "retry_policy",
        "provider_scope", "transport_stage", "provider_transport_stage", "provider_call_id",
    }
    if set(details) - expected - receipt or any(details.get(key) is not None for key in receipt):
        return None
    return policy


def _native_preconnect_details(error: object) -> dict[str, Any] | None:
    if (not isinstance(error, dict) or set(error) - {"type", "code", "message", "details"}
            or error.get("type") != "api_error" or error.get("code", "api_error") != "api_error"):
        return None
    details = error.get("details")
    if not isinstance(details, dict):
        return None
    expected = {"provider_failure_kind", "provider_charge_ambiguous", "retry_safe", "retry_policy"}
    policy = _committed_preconnect_policy({
        "error": {"code": "model_unavailable", "details": details},
    })
    if policy in _FAILOVER_PRECONNECT_POLICIES:
        expected.update(("provider_scope", "transport_stage"))
    return details if policy is not None and set(details) == expected else None


def _response_preconnect_policy(response: httpx.Response) -> str | None:
    if response.status_code != 502 or len(response.content) > 16_384 or response.history:
        return None
    body = _refusal_document(response.content)
    return _committed_preconnect_policy(body.get("detail")) if isinstance(body, dict) else None


async def _resume_chat_dispatch(
    payload: dict[str, Any],
    identity: GenerationProviderIdentity | None,
    failure: LLMError,
) -> tuple[int, GenerationProviderIdentity | None, bool, float]:
    from yleum_api.services.generation.provider_attempts import (
        prepare_generation_attempt,
        resume_generation_wire,
    )
    from yleum_api.services.generation.recovery_reconciliation import provider_dispatch_remaining

    refusal_delay = _provider_refusal_delay(failure)
    committed_refusal = (
        failure.retry_safe is True and failure.provider_charge_ambiguous is False
        and (
            (failure.code == "model_unavailable" and failure.upstream_http_status is None)
            or failure.code == "upstream_refused"
        )
    )
    resumed = await resume_generation_wire(
        identity,
        allow_provider_refusal=committed_refusal or refusal_delay is not None,
        allow_reserved_child=failure.code == "generation_response_pending",
    )
    if resumed is None:
        raise failure
    start_attempt = resumed.wire_attempt
    reserved_child = resumed.mode == "reserved_child"
    failover_preconnect = (
        resumed.mode == "new_child" and start_attempt == 1
        and failure.retry_policy in _FAILOVER_PRECONNECT_POLICIES
    )
    if (
        not reserved_child and not failover_preconnect
        and failure.code != "upstream_refused" and refusal_delay is None
        and start_attempt >= _chat_attempt_allowance(payload)
    ):
        raise failure
    remaining = provider_dispatch_remaining()
    if remaining is None or remaining <= (0 if reserved_child else 0.5):
        raise failure
    deadline = asyncio.get_running_loop().time() + remaining
    # Live retry commits its child after the applicable backoff has passed.
    if refusal_delay is not None:
        await _wait_for_provider_refusal(failure, deadline)
    elif not reserved_child:
        await asyncio.sleep(0.5)
    if resumed.mode == "new_child":
        identity = await prepare_generation_attempt(
            payload, "/v1/chat/completions", parent=identity,
        )
    overload_used = resumed.overload_used or failure.code == "upstream_refused"
    return start_attempt, identity, overload_used, deadline


def _stored_chat_response(value: dict[str, Any], url: str) -> httpx.Response:
    if not isinstance(value.get("choices"), list):
        raise LLMError(
            "Stored generation response has a conflicting format",
            code="generation_response_indeterminate", retry_safe=False,
            provider_charge_ambiguous=True,
        )
    return httpx.Response(200, json=value, request=httpx.Request("GET", url))


async def _wait_for_captured_chat_response(
    identity: GenerationProviderIdentity, url: str, *, deadline: float,
) -> httpx.Response:
    """Read/reconcile this exact attempt within its existing clock; never dispatch."""
    try:
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        async with asyncio.timeout_at(deadline):
            while True:
                try:
                    value = await require_recovered_response(identity)
                except LLMError as error:
                    if error.code != "generation_response_pending":
                        raise
                    await asyncio.sleep(2)
                else:
                    return _stored_chat_response(value, url)
    except TimeoutError:
        raise LLMError(
            "Generation response is still pending",
            code="generation_response_pending", retry_safe=False,
            provider_charge_ambiguous=True,
        ) from None


async def _wait_for_demo_retry(
    attempt: int, deadline: float, *, failure: LLMError | httpx.ConnectError | httpx.ConnectTimeout,
    retry_after: str = "0",
) -> None:
    from yleum_api.services.generation.provider_attempts import DEMO_RETRY_DELAYS

    loop = asyncio.get_running_loop()
    delay = max(DEMO_RETRY_DELAYS[attempt], int(retry_after)) if (
        0 < len(retry_after) <= 5 and retry_after.isascii() and retry_after.isdecimal()
    ) else None
    if isinstance(failure, LLMError):
        failure.retry_safe = False  # Do not expose this internal retry to an outer author.
    if delay is None or delay >= deadline - loop.time():
        raise failure
    observer = _provider_wait_observer.get()
    if observer is not None:
        await observer("agent.wait", {
            "human": "Жду восстановления связи с моделью", "tool": "provider_request",
            "detail": f"Повторю текущий запрос через {delay} с. Выполненные команды сохранены.",
        })
    if delay >= deadline - loop.time():
        raise failure
    await asyncio.sleep(delay)


async def _chat_post(payload: dict[str, Any], url: str, budget: float) -> httpx.Response:
    from yleum_api.services.generation.provider_attempts import (
        DEMO_RETRY_DELAYS,
        attach_identity,
        confirm_generation_preconnect,
        demo_tool_turn,
        prepare_generation_attempt,
        reserve_generation_wire,
    )

    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget
    from yleum_api.services.generation.recovery_reconciliation import (
        begin_provider_dispatch,
        provider_dispatch_remaining,
    )
    begin_provider_dispatch(
        "chat", allowance=_chat_dispatch_allowance(payload), seconds=budget,
        preconnect_allowance=_chat_attempt_allowance(payload),
    )
    identity = await prepare_generation_attempt(payload, "/v1/chat/completions")
    from yleum_api.services.generation.recovery_reconciliation import (
        has_provider_effect_context,
        provider_reconciliation_requested,
    )

    start_attempt = 0
    overload_used = False
    if provider_reconciliation_requested():
        try:
            retained = await require_recovered_response(identity)
        except LLMError as failure:
            start_attempt, identity, overload_used, deadline = await _resume_chat_dispatch(
                payload, identity, failure,
            )
        else:
            return _stored_chat_response(retained, url)
    # QA Sol capture deliberately does not enter full executable recovery: that
    # contract has separate product-acceptance obligations. A lost or unconfirmed
    # local response can still be read from the already-owned attempt.
    capture_only_sol = (
        identity is not None and is_sol_model(payload["model"])
        and not has_provider_effect_context()
    )
    demo = capture_only_sol and demo_tool_turn(payload)
    allowance = _chat_dispatch_allowance(payload) if identity is not None else 1
    if demo:
        allowance = min(allowance, len(DEMO_RETRY_DELAYS) + 1)
    last_refusal: LLMError | httpx.ConnectError | httpx.ConnectTimeout | None = None
    if start_attempt >= allowance:
        raise LLMError("Stored provider dispatch budget is exhausted",
                       code="generation_response_indeterminate", retry_safe=False,
                       provider_charge_ambiguous=True)
    legacy_allowance = _chat_attempt_allowance(payload) if identity is not None else 1
    accepted_headers = False
    timed_request = _chat_uses_total_deadline(payload["model"], identity)
    try:
        # Use the same wall clock through SQL, both providers and any backoff.
        async with asyncio.timeout_at(deadline if timed_request else None):
            for attempt in range(start_attempt, allowance):
                remaining = _chat_remaining_seconds(
                    deadline, timed_request=timed_request, legacy_seconds=budget,
                )
                wire = await reserve_generation_wire(identity, wire_attempt=attempt)
                remaining = _chat_remaining_seconds(
                    deadline, timed_request=timed_request, legacy_seconds=remaining,
                    durable_seconds=provider_dispatch_remaining(),
                )
                attach_identity(payload, identity)
                timeout = httpx.Timeout(remaining, connect=min(5.0, remaining), read=remaining)
                try:
                    async with httpx.AsyncClient(timeout=timeout) as client:
                        headers = (
                            {"x-yleum-provider-timeout-seconds": str(remaining)}
                            if timed_request else None
                        )
                        headers = record_headers(identity, headers)
                        last_refusal = None
                        if not timed_request:
                            response = await client.post(url, json=payload, headers=headers)
                        else:
                            # Receiving headers proves this is no longer connection
                            # establishment. A body fault must stay ambiguous for the
                            # outer agent as well as this bounded transport cycle.
                            async with client.stream(
                                "POST", url, json=payload, headers=headers
                            ) as response:
                                accepted_headers = True
                                await response.aread()
                except (httpx.ConnectError, httpx.ConnectTimeout) as connect_failure:
                    if accepted_headers:
                        raise
                    await confirm_generation_preconnect(wire, identity)
                    if demo and attempt + 1 < allowance:
                        last_refusal = connect_failure
                        await _wait_for_demo_retry(attempt, deadline, failure=connect_failure)
                        continue  # No gateway connection: reuse this exact identity.
                    if attempt + 1 >= legacy_allowance:
                        raise
                    await asyncio.sleep(0.5)
                    continue  # API-to-gateway transport: SAME committed identity.
                if response.status_code < 400:
                    return response
                http_failure = _gateway_failure(response)
                if _provider_refusal_delay(http_failure) is not None and identity is not None:
                    if attempt + 1 >= allowance:
                        http_failure.retry_safe = False
                        raise http_failure
                    await _wait_for_provider_refusal(http_failure, deadline)
                    # Only SQL can grant this child after the refused receipt
                    # commits. Keep the same payload, run, model and agent step.
                    identity = await prepare_generation_attempt(
                        payload, "/v1/chat/completions", parent=identity,
                    )
                    accepted_headers = False
                    continue
                if demo:
                    retry = _response_preconnect_policy(response) is not None or (
                        _response_overload_refused(response)
                        and http_failure.upstream_http_status in {500, 502, 503, 504}
                    )
                else:
                    retry = _http_child_refusal(response, attempt, legacy_allowance, overload_used)
                if identity is not None and attempt + 1 < allowance and retry:
                    overload_used = overload_used or _response_overload_refused(response)
                    if demo:
                        last_refusal = http_failure
                        await _wait_for_demo_retry(
                            attempt, deadline, failure=http_failure,
                            retry_after=response.headers.get("retry-after", "0"),
                        )
                    else:
                        await asyncio.sleep(0.5)
                    identity = await prepare_generation_attempt(
                        payload,
                        "/v1/chat/completions",
                        parent=identity,
                    )  # SQL independently verifies the linked committed receipt.
                    accepted_headers = False
                    continue
                if identity is not None:
                    http_failure.retry_safe = False
                raise http_failure
    except (LLMError, httpx.HTTPError, TimeoutError) as exc:
        # An expired wait, event write or SQL reservation precedes the next POST.
        if isinstance(exc, TimeoutError) and last_refusal is not None:
            if isinstance(last_refusal, LLMError):
                raise last_refusal from None
            exc = last_refusal
        preconnect = (
            isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)) and not accepted_headers
        )
        if (
            capture_only_sol and identity is not None and not preconnect and loop.time() < deadline
            and (not isinstance(exc, LLMError) or exc.is_unconfirmed_gateway_503)
        ):
            return await _wait_for_captured_chat_response(identity, url, deadline=deadline)
        if isinstance(exc, LLMError):
            raise
        raise LLMError(
            "Не удалось установить соединение с LLM-сервисом."
            if preconnect
            else "Не получен подтверждённый ответ LLM-сервиса; исход запроса требует сверки.",
            code="preconnect" if preconnect else "transport",
            provider_charge_ambiguous=not preconnect,
            retry_safe=preconnect,
        ) from None
    raise AssertionError("chat attempt cycle exhausted without a result")


async def complete_chat(
    messages: list[dict[str, Any]],
    model: str,
    *,
    user_id: str | None = None,
    project_id: str | None = None,
    stage: str | None = None,
    max_tokens: int | None = 1024,
    temperature: float | None = 0.0,
    free: bool | None = None,
    timeout_seconds: float | None = None,
) -> str:
    """Non-streaming completion → assistant text (``""`` on mock/empty).

    The acceptance gate's vision audit needs a single structured verdict, not
    a token stream — so it calls this instead of `stream_chat_completion`.
    `messages` may carry multimodal content (a `content` that is a list of
    text/image_url blocks); the gateway forwards it to a vision model.

    Mock mode returns ``""`` so callers skip cleanly (no fabricated verdicts).
    Raises `LLMError` on a gateway 4xx/5xx so the caller can fail-soft.
    """
    settings = get_settings()
    if settings.mock_llm:
        return ""

    url = f"{settings.llm_gateway_url.rstrip('/')}/v1/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "user": user_id,
        "metadata": {
            "project_id": project_id,
            **_billing_metadata(user_id, project_id),
            "free": _free_generation.get() if free is None else free,
            **({"stage": stage} if stage else {}),
        },
        **({"max_tokens": max_tokens} if max_tokens is not None else {}),
    }
    if temperature is not None:
        payload["temperature"] = temperature
    request_timeout = 90.0 if timeout_seconds is None else max(1.0, float(timeout_seconds))
    resp = await _chat_post(payload, url, request_timeout)
    effective_max_tokens = payload.get("max_tokens")
    try:
        data = resp.json()
    except ValueError:
        raise LLMError(
            "Не удалось прочитать подтверждённый результат LLM-запроса.",
            code="provider_output_invalid", http_status=resp.status_code,
            provider_charge_ambiguous=True,
            requested_max_tokens=effective_max_tokens,
        ) from None
    choices = data.get("choices") if isinstance(data, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    reason = choice.get("finish_reason") if isinstance(choice, dict) else None
    usage = data.get("usage") if isinstance(data, dict) else None
    completion_tokens = usage.get("completion_tokens") if isinstance(usage, dict) else None
    if (
        resp.status_code == 200 and reason == "length" and isinstance(choice, dict)
        and isinstance(choice.get("message"), dict)
        and not choice["message"].get("refusal") and not data.get("error")
    ):
        raise LLMOutputTruncated(
            requested_max_tokens=effective_max_tokens, completion_tokens=completion_tokens,
        )
    if not isinstance(reason, str) or reason not in {"stop", "tool_calls"}:
        raise LLMError(
            "LLM-провайдер не подтвердил завершение ответа; автоматический повтор остановлен.",
            code=(
                "provider_output_filtered"
                if reason == "content_filter" else "provider_output_invalid"
            ),
            http_status=resp.status_code, retry_safe=False,
            finish_reason=reason, requested_max_tokens=effective_max_tokens,
            completion_tokens=completion_tokens,
        )
    assert isinstance(choice, dict)
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(message, dict) or (content is not None and not isinstance(content, str)):
        raise LLMError(
            "LLM-провайдер вернул неподтверждённый формат ответа.",
            code="provider_output_invalid", http_status=resp.status_code, retry_safe=False,
            finish_reason=reason, requested_max_tokens=effective_max_tokens,
            completion_tokens=completion_tokens,
        )
    return content or ""


async def complete_prompt_brief(
    messages: list[dict[str, str]], *, user_id: str, project_id: str,
) -> str:
    """Included optional service expense, not another paid generation action.

    Output follows the model/provider default; no application token cap is sent.
    Provider limits, the configured generation window, and owning cancellation
    still apply; this call neither extends nor restarts the generation clock.
    Owner/project attribution remains; no run/message id may be inferred into
    accepted-unit billing or the coding agent's retained provider cursor. The
    caller durably claims this optional request before HTTP, never repeats an
    unknown POST, and can continue coding from the original request on failure.
    """
    from yleum_api.core.config import model_for_role

    timeout_seconds = float(get_settings().max_generation_deadline_seconds)
    token = _generation_billing_context.set(None)
    try:
        return await complete_chat(
            messages, model_for_role("prompt_prepare"), user_id=user_id,
            project_id=project_id, stage="prompt_preparation", free=True,
            max_tokens=None, temperature=0.2, timeout_seconds=timeout_seconds,
        )
    finally:
        _generation_billing_context.reset(token)


async def _mock_stream(messages: list[dict[str, str]]) -> AsyncIterator[dict[str, Any]]:
    user_text = next(
        (m["content"] for m in reversed(messages) if m.get("role") == "user"),
        "пустой запрос",
    )[:200]
    chunks = [
        f"Готово. Сгенерировал сайт по запросу: «{user_text}»\n\n",
        '<file path="index.html">',
        '\n<!DOCTYPE html><html lang="ru"><head>',
        '<meta charset="utf-8"><title>Yleum mock</title>',
        '\n<script src="https://cdn.tailwindcss.com"></script>',
        '\n</head><body class="bg-slate-50 p-12 font-sans">',
        '\n  <h1 class="text-4xl font-bold mb-4">Сайт по запросу</h1>',
        f'\n  <p class="text-slate-700 max-w-2xl">{user_text}</p>',
        "\n</body></html>\n",
        "</file>\n",
    ]
    for c in chunks:
        await asyncio.sleep(0.04)
        yield {"delta": c}
    yield {"usage": {"tokens_in": 200, "tokens_out": 350, "cost_rub": 0.5}}
