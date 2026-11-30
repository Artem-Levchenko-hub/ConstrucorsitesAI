"""Native structured tool-use build loop for executable app generation.

Supersedes the text-``<omnia:action>`` protocol (``agent_builder.run_agent_build``)
with native structured tool calls. Gemini 3.1 Pro Preview Custom Tools drives the
whole build end-to-end. The only "gate" is FACT-based: the ``build`` tool returns
real compiler errors as a ``tool_result`` and the model fixes them itself
(do → check → fix), with no taste/vision judges here.

Owns ONLY the loop + protocol. Reuses ``agent_builder.make_container_executor`` for
the actual file/container ops, and calls the gateway's native ``/v1/messages``
adapter (``routers/messages_native.py``), which preserves the Anthropic-shaped
tool-use contract while the gateway maps it to the selected upstream.

Behind ``settings.use_native_agent`` (default OFF): the existing ``run_agent_build``
stays the prod default until this is verified on real builds and billing is wired.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import posixpath
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import count as segment_numbers
from typing import TYPE_CHECKING, Any

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt

from yleum_api.core.config import get_settings
from yleum_api.services.agent_build_feedback import render_model_observation
from yleum_api.services.agent_builder import (
    _KNOWN_ACTIONS,
    FILTERED_PROVIDER_OUTPUT,
    SOURCE_FINALIZATION_HANDOFF,
    SOURCE_REPAIR_HANDOFF,
    Action,
    AgentResult,
    _source_inventory_error,
)
from yleum_api.services.agent_output_budget import (
    DEFAULT_REPAIR_OUTPUT_TOKENS,
    KIMI_PILOT_MODEL,
    SONNET55_REPAIR_OUTPUT_TOKENS,
    agent_output_tokens,
    is_sol_model,
    is_sonnet55_model,
)
from yleum_api.services.agent_tool_diagnostics import ToolInvocation, trace_tool
from yleum_api.services.generation.authoring_budget import (
    AUTHORING_BUDGET_EXHAUSTED,
    REPEATED_GREEN_SOURCE,
    source_session_exhausted,
)
from yleum_api.services.generation.continuation import (
    RecoveryBindingReader,
    RecoveryObserver,
    SourceNoveltyTracker,
    shadow_recovery_executor,
    source_fingerprint,
)
from yleum_api.services.generation.handoff_advice import (
    FIRST_PREVIEW_GUIDANCE,
    HANDOFF_FIELDS,
    HANDOFF_NOTE,
    done_advice,
)
from yleum_api.services.generation.native_strategy import (
    INSPECTION_TOOLS,
    NativeRecoveryMode,
    compiler_failure,
    inspection_signature,
    recovery_message,
    repeated_inspection,
)
from yleum_api.services.generation.recovery_actions import (
    ProgressReader,
    PureCheckBatch,
    PureCheckReader,
    ResponseRecovery,
    verified_progress_executor,
)
from yleum_api.services.generation.recovery_clock import contract_deadline
from yleum_api.services.generation.recovery_contract import (
    IncompleteResponseBudget,
    RecoveryContractError,
    RecoveryStateV3,
)
from yleum_api.services.generation.recovery_trace import (
    bounded_recovery_diagnostic,
    provider_error_context,
)
from yleum_api.services.generation.source_repair_context import (
    MAX_REPAIR_CONTEXT_BYTES,
    directed_source_context,
    without_managed_source_context,
)
from yleum_api.services.generation_failure import failure_for_error
from yleum_api.services.integration_providers import PROVIDER_MAP
from yleum_api.services.llm_client import (
    LLMError,
    NativeTranscriptRefusal,
    ProviderChainExhausted,
    SettledKimiOutputInvalid,
    _dispatch_deadline_failure,
    _native_preconnect_details,
    _overload_refusal_details,
    is_durable_native_transcript_refusal,
    is_kimi_unusable_output,
    is_provider_chain_exhausted,
    rate_limit_retry_delay,
    unconfirmed_stream_diagnostics,
)
from yleum_api.services.max_management_generation import ManagedSourceGap
from yleum_api.services.portable_cell_contract import MAX_COORDINATOR_HANDOFF, is_max_stack_guide
from yleum_api.services.project_cell_errors import raise_if_terminal_cell_error
from yleum_api.services.secret_safety import max_model_write_rejection

if TYPE_CHECKING:
    from yleum_api.services.generation.recovery_execution import ExecutionDriver


_PRODUCT_WORK_REMAINING = "product_work_remaining"
_REQUEST_PRODUCT_REPORT = (
    "Use remaining_work in the done tool to report what is missing, "
    "or an empty string when complete."
)


class _OutstandingProductWork(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    detail: str
    source: str | None


@dataclass
class _ProductHandoff:
    outstanding: _OutstandingProductWork | None = None
    advice: dict[str, str] | None = None


class _NativeLoopFrame(BaseModel):
    """Executable data only. Historical green flags are invalidated on cold entry."""

    model_config = ConfigDict(strict=True, extra="forbid")
    contract: str
    step: NonNegativeInt
    convo: list[dict[str, Any]]
    baseline_files: dict[str, str]
    written: dict[str, str]
    repair_read_paths: list[str]
    repair_read_attempts: list[str]
    repair_targeted_read_used: bool
    last_build_ok: bool | None
    checked_source_hash: str | None = Field(default=None, exclude_if=lambda value: value is None)
    wrote_since_build: bool
    edit_tool_choice_ignored: bool
    no_write_turns: NonNegativeInt
    non_entry_writes_before_entry: NonNegativeInt
    infra_dead_turns: NonNegativeInt
    successful_tools: dict[str, NonNegativeInt]
    proof_after_write: list[str]
    invalidated_proofs: list[str]
    unverified_response_problem: str | None
    response_budget: IncompleteResponseBudget
    inspection_history: list[str] = Field(
        default_factory=list, max_length=4, exclude_if=lambda value: not value,
    )
    inspection_focus: list[str] = Field(
        default_factory=list, max_length=4, exclude_if=lambda value: not value,
    )
    inspection_source: str | None = Field(default=None, exclude_if=lambda v: v is None)
    recovery_mode: NativeRecoveryMode | None = Field(default=None, exclude_if=lambda v: v is None)
    source_diagnostic: str | None = Field(default=None, exclude_if=lambda v: v is None)
    compiler_signature: str | None = Field(default=None, exclude_if=lambda v: v is None)
    recovery_output_cap: int | None = Field(default=None, exclude_if=lambda v: v is None)
    transcript_recovery_used: bool = Field(default=False, exclude_if=lambda value: value is False)
    outstanding_product_work: _OutstandingProductWork | None = Field(
        default=None, exclude_if=lambda value: value is None,
    )
    handoff: dict[str, str] | None = Field(default=None, exclude_if=lambda v: v is None)
    request: dict[str, Any]


class _NativeOuterFrame(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    contract: str
    segment: NonNegativeInt
    total_steps: NonNegativeInt
    cumulative_files: dict[str, str]
    cumulative_evidence: dict[str, NonNegativeInt]
    cumulative_transcript: list[dict[str, Any]]
    segment_task: str
    observed_source: dict[str, str]
    source_history: list[str] | None


log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class NativeMessagesAttemptAuth:
    message_id: str
    project_id: str
    run_id: str
    session_id: str
    workspace_id: str
    fencing_epoch: int
    cancel_epoch: int
    headers: Mapping[str, str]


@dataclass(frozen=True, slots=True)
class NativeProofCheckpoint:
    proof_key: str | None = None
    fast_check_green: bool = False
    source_complete: bool = False
    acceptance_started: bool = False


NativeMessagesAuthFactory = Callable[[int], Awaitable[NativeMessagesAttemptAuth]]

# Keep the proven pre-cost native loop, but route it through the current MAX
# production model instead of the retired Gemini/Opus-era default.
_MODEL = "claude-sonnet-5"
# Existing fallback for models without a specific output profile. Sonnet 5.5
# uses the provider default and does not send the legacy manual thinking budget.
_MAX_TOKENS = 20000
_THINKING_BUDGET = 8000
_MAX_OBSERVED_OUTPUT_CAP = 2_000_000
_MAX_TOOL_RESULT_CHARS = 20000
_HTTP_TIMEOUT_S = 300.0
# Bounded transport retry inside one turn; never restart a whole run. The budget is
# two-sided on purpose: enough attempts to ride out a flake window (see
# _CALL_RETRY_WINDOW_S), and a wall-clock ceiling so a provider that accepts the
# connection and then hangs cannot eat the whole generation deadline on one step.
_CALL_RETRIES = 7
def _provider_refusal_category(response: httpx.Response) -> str | None:
    """Accept only the gateway's structured category for this HTTP refusal."""
    if not 400 <= response.status_code < 500 or len(response.content) > 16_384:
        return None
    try:
        body = response.json()
    except (ValueError, RecursionError):
        return None
    error = body.get("error") if isinstance(body, dict) else None
    details = error.get("details") if isinstance(error, dict) else None
    if not isinstance(details, dict):
        return None
    status = details.get("upstream_http_status")
    category = details.get("provider_refusal_category")
    if (type(status) is int and status == response.status_code
            and isinstance(category, str) and category in {"access", "funds", "rate_limit"}):
        return category
    return None


def _terminal_provider_error(marker: str) -> RuntimeError:
    """Fixed internal marker and public summary; no upstream text survives."""
    return RuntimeError(f"{marker}: {failure_for_error(marker + ':').message}")


def _gateway_native_error(
    response: httpx.Response, url: str, *, optional_fields: frozenset[str] = frozenset(),
) -> dict[str, Any] | None:
    """Read the bounded internal envelope; callers never forward its message."""
    if len(response.content) > 16_384 or response.history:
        return None
    try:
        request = response.request
        if (request.method != "POST" or request.url != httpx.URL(url)
                or request.url.path not in {"/v1/messages", "/v1/project-cell/messages"}):
            return None

        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        body = json.loads(response.content, object_pairs_hook=unique)
    except (RuntimeError, ValueError, RecursionError):
        return None
    if (not isinstance(body, dict) or set(body) - {"type", "error"}
            or body.get("type", "error") != "error"):
        return None
    error = body.get("error")
    if not isinstance(error, dict) or set(error) - (
        {"type", "code", "message", "details"} | optional_fields
    ):
        return None
    return error


_TRANSCRIPT_REJECTION_REASONS = frozenset({
    "invalid_message_content",
    "unresolved_tool_calls", "missing_tool_result_id", "unexpected_tool_result",
    "duplicate_tool_call_id", "missing_tool_call_id", "missing_tool_call_name",
    "invalid_tool_arguments_type", "invalid_tool_arguments_json", "non_object_tool_arguments",
    "invalid_tool_calls",
})


class _NativeTranscriptRejected(RuntimeError):
    """A trusted local 400 allows a transformed request, never a transport retry."""


def _gateway_rejected_transcript(response: httpx.Response, url: str) -> bool:
    if response.status_code != 400:
        return False
    error = _gateway_native_error(response, url)
    if (error is None or error.get("type") != "invalid_request_error"
            or error.get("code", "invalid_request_error") != "invalid_request_error"):
        return False
    details = error.get("details")
    return (
        isinstance(details, dict)
        and set(details) == {"kind", "reason", "provider_charge_ambiguous"}
        and details["kind"] == "native_transcript_rejected"
        and isinstance(details["reason"], str)
        and details["reason"] in _TRANSCRIPT_REJECTION_REASONS
        and details["provider_charge_ambiguous"] is False
    )


def _gateway_preconnect_policy(response: httpx.Response, url: str) -> str | None:
    """Accept only the internal gateway's closed, post-journal refusal proof."""
    if response.status_code != 502:
        return None
    details = _native_preconnect_details(_gateway_native_error(response, url))
    return details["retry_policy"] if details is not None else None


def _gateway_overload_refused(response: httpx.Response, url: str) -> bool:
    if response.status_code != 503:
        return False
    error = _gateway_native_error(response, url)
    return error is not None and _overload_refusal_details(error)


def _gateway_ambiguous_billing_details(
    response: httpx.Response, url: str,
) -> dict[str, Any] | None:
    """Validate observed error headers without treating them as a safe refusal."""
    if not 500 <= response.status_code <= 599:
        return None
    error = _gateway_native_error(response, url)
    if (error is None or error.get("type") != "billing_unavailable"
            or error.get("code", "billing_unavailable") != "billing_unavailable"):
        return None
    details = error.get("details")
    required = {"provider_charge_ambiguous"}
    optional = {"provider_scope", "transport_stage", "provider_call_id"}
    stream_fields = {"provider_stream_outcome", "provider_output_cap_tokens"}
    if (not isinstance(details, dict) or not required <= set(details)
            or set(details) - required - optional - stream_fields
            - {"upstream_http_status", "retry_safe"}):
        return None
    context = {key: details[key] for key in optional if key in details}
    if provider_error_context(context) != context:
        return None
    status = details.get("upstream_http_status")
    stream_context = unconfirmed_stream_diagnostics(details)
    if stream_fields & set(details) and not stream_context:
        return None
    if "upstream_http_status" in details:
        valid_evidence = (
            type(status) is int and 400 <= status <= 599 and details.get("retry_safe") is False
        )
    else:
        valid_evidence = (
            bool(stream_context) or {"provider_scope", "provider_call_id"} <= context.keys()
        )
    return details if (
        valid_evidence
        and details["provider_charge_ambiguous"] is True
        and details.get("retry_safe", False) is False
    ) else None


def _gateway_ambiguous_server_status(response: httpx.Response, url: str) -> int | None:
    details = _gateway_ambiguous_billing_details(response, url)
    if details is None:
        return None
    status = details.get("upstream_http_status")
    return status if type(status) is int and 500 <= status <= 599 else None


class _NativeProviderServerError(RuntimeError):
    """Safe typed evidence from one HTTP response, with no replay authorization."""

    def __init__(self, http_status: int, upstream_http_status: int | None = None, *,
                 context: object = None) -> None:
        self.http_status = http_status
        self.upstream_http_status = upstream_http_status
        self.provider_context = provider_error_context(context)
        marker = (
            f"provider_http_{upstream_http_status}"
            if upstream_http_status is not None else "provider_request_failed"
        )
        super().__init__(str(_terminal_provider_error(marker)))

    def diagnostics(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "tool": "provider_response", "kind": "provider_error",
            "http_status": self.http_status,
            "provider_charge_ambiguous": True, "retry_safe": False,
            "will_retry": False, "retry_decision": "stop",
            "error_code": "billing_reconciliation_required",
            "error_origin": "provider" if self.upstream_http_status is not None else "gateway",
        }
        if self.upstream_http_status is not None:
            result["upstream_http_status"] = self.upstream_http_status
        result.update(self.provider_context)
        return result


_BILLING_UNAVAILABLE_MESSAGE = (
    "BILLING_UNAVAILABLE: Не удалось подтвердить учёт расходов. "
    "Автоматический повтор остановлен, чтобы избежать повторных затрат."
)


class _NativeProviderBillingError(_NativeProviderServerError):
    """Keep available local diagnostics without certifying the provider outcome."""

    def __init__(self, http_status: int, details: dict[str, Any]) -> None:
        super().__init__(http_status, context=details)
        self.observed_status = details.get("upstream_http_status")
        self.stream_context = unconfirmed_stream_diagnostics(details)
        self.args = (_BILLING_UNAVAILABLE_MESSAGE,)

    def diagnostics(self) -> dict[str, Any]:
        result = super().diagnostics()
        if self.observed_status is not None:
            result.update(upstream_http_status=self.observed_status, error_origin="provider")
        result.update(self.stream_context)
        return result


# The gateway allows 240s per upstream I/O. A 210s caller window discarded
# a healthy paid response before it arrived (live 2026-10-03). Keep bounded
# response/accounting headroom; this also bounds all retries/backoff in a turn,
# and the outer editing deadline may still end the turn earlier. This is not
# a guarantee that every per-I/O gateway request completes within the window.
_CALL_RETRY_WINDOW_S = 270.0
# Targeted Sonnet repairs can use the gateway's full request ceiling when the
# edit deadline has room for it.
_SONNET_SOURCE_REPAIR_WINDOW_S = 1500.0
# The first verified MAX production loop completed a five-screen product inside
# one 40-turn transcript. Keep that headroom so callers do not need a second
# provider pass with a fresh context merely because the old 30-turn clamp fired.
_HARD_MAX_STEPS = 40

# EXPLORE-STALL guard — parity with run_agent_build's no_write_streak
# (agent_builder._NO_WRITE_NUDGE_AT/_NO_WRITE_ABORT_AT = 5/14, which count single
# text-protocol ACTIONS). Native counts assistant TURNS instead — one turn often
# bundles several parallel tool calls, and the native flow legitimately spends
# its first turns surveying the big template — so the nudge fires later (6 turns
# ≈ 8-15 read calls) and the abort at 12 turns still bounds a stalled build.
_NO_WRITE_NUDGE_AT = 6
_NO_WRITE_ABORT_AT = 12
# Existing edits already have the working source in context. Allow four turns
# to locate the affected code, then two opportunities to apply a minimal patch.
_EDIT_DISCOVERY_TURNS = 4
_EDIT_NO_PROGRESS_TURNS = 6
_EDIT_SOURCE_NUDGE = (
    "EDIT SOURCE CHANGE REQUIRED: the requested edit has not changed the source tree. "
    "Apply the requested code change now using write_file or edit_file. "
    "Preserve the existing entry page, working features and unrelated files; do not rebuild "
    "the app from scratch. Stop repeated reading/checking. Then build and call done."
)
_SOURCE_REPAIR_DISCOVERY_TURNS = 2
_SOURCE_REPAIR_NO_PROGRESS_TURNS = 4
_SOURCE_REPAIR_NUDGE = (
    "SOURCE REPAIR REQUIRED: the coordinator rejected this source. A green fast check "
    "does not resolve that failure. Only an advertised one-time read_file may inspect an "
    "unread existing source; then apply a minimal write_file/edit_file change addressing "
    "the reported source error; do not repeat shell exploration or unchanged checks. "
    "Preserve working features, business data and accepted/applied migrations. "
    "Then build and hand the changed candidate to the coordinator for full verification."
)

# A brief-aware first MAX build starts from a deliberately UI-free platform
# core. Sonnet can otherwise spend the entire 12-turn stall allowance repeatedly
# reading that core (live canary 938937f7: 12 turns, 0 writes) even after the
# nudge. Once the normal discovery allowance is spent, keep the SAME transcript
# but make the environment accept implementation actions only. A successful
# write resets the regular no-write streak and unlocks every tool for repair and
# verification; infra and hard-stop guards remain unchanged.
_MAX_PREWRITE_DISCOVERY_TURNS = 6
_MAX_PRODUCT_ENTRY_PATH = "src/app/page.tsx"
_MAX_FULL_BUILD_SCOPE = (
    " This entry operation does not reduce the complete request or its prepared visual "
    "plan to one screen. Complete the remaining requested screens, flows and visual "
    "composition in the same build."
)
_MAX_ENTRY_WRITE_GUIDANCE = (
    "Build the first runnable vertical slice from the user's brief now. Write a real, "
    "self-contained src/app/page.tsx with the product's primary screen, main user action, "
    "representative content, and required states — not a placeholder. Reuse only platform "
    "core imports that already exist; do not import product components, data modules, or "
    "styles you merely plan to create later. After this entry is written, the full toolset "
    "returns so you can extract components, add styles/data, build, and repair normally."
    + _MAX_FULL_BUILD_SCOPE
)
_MAX_PREWRITE_LOCK_RESULT = (
    "MAX pre-write discovery budget is exhausted. The platform core and product "
    "contract are already in context. Do not read, search, build, probe, or inspect "
    "dependencies again. " + _MAX_ENTRY_WRITE_GUIDANCE
)
_MAX_PRODUCT_ENTRY_REQUIRED_RESULT = (
    "MAX product entry is still missing. A helper, config, or standalone component "
    "is not a runnable product by itself and does not unlock more exploration. "
    + _MAX_ENTRY_WRITE_GUIDANCE
)


def _is_max_product_surface(path: str) -> bool:
    """Implementation progress includes data, server behavior and its tests.

    The entry gate separately prevents backend-only scaffolding from replacing
    the first screen. After that, ignoring backend writes aborts real full-stack
    work. Repeated identical writes and non-source notes still make no progress;
    the hard turn limit bounds semantic churn we cannot infer from paths.
    """

    normalized = _normalize_agent_path(path)
    if normalized.startswith(("src/", "tests/", "test/", "drizzle/", "migrations/")) and (
        normalized.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".sql"))
    ):
        return True
    if normalized == _MAX_PRODUCT_ENTRY_PATH:
        return True
    if normalized.startswith("src/components/"):
        return True
    if normalized == "src/app/globals.css":
        return True
    if normalized.startswith("src/app/api/"):
        return False
    return normalized.startswith("src/app/") and normalized.rsplit("/", 1)[-1] in {
        "error.tsx",
        "layout.tsx",
        "loading.tsx",
        "not-found.tsx",
        "page.tsx",
    }


def _is_source_repair_path(path: str) -> bool:
    normalized = _normalize_agent_path(path)
    return (
        _is_max_product_surface(normalized)
        or (normalized.startswith("src/") and normalized.endswith((".css", ".scss")))
        or normalized in {
            ".omnia/cell.json", "package.json", "package-lock.json", "pnpm-lock.yaml",
            "tsconfig.json", "next.config.js", "next.config.mjs", "next.config.ts",
        }
    )


def _normalize_agent_path(path: str) -> str:
    normalized = (path or "").replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized


def _source_repair_read_path(path: str) -> str | None:
    """Canonical source-only target; never advertise config, secrets or traversal."""
    normalized = _normalize_agent_path(path)
    if (
        not normalized
        or "\x00" in normalized
        or ":" in normalized
        or any(part in {"", ".", ".."} for part in normalized.split("/"))
        or not normalized.startswith(("src/", "tests/", "test/", "drizzle/", "migrations/"))
        or not normalized.endswith((
            ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".sql", ".css", ".scss",
        ))
        or not _is_source_repair_path(normalized)
    ):
        return None
    return normalized


# Infra circuit breaker: consecutive turns where EVERY executed tool op died on
# infra (container/orchestrator unreachable — executor tags obs["infra_dead"]).
# 3 turns tolerates a transient orchestrator restart; a truly dead container
# aborts in ~3 turns instead of grinding the whole step budget (2026-07-08:
# hibernate stopped a container mid-build → 40 min of doomed 500 bursts).
_INFRA_DEAD_ABORT_AT = 3

# Native tool schemas — mirror the action set of make_container_executor._execute.
# `done` ends the loop. Kept intentionally minimal (fact tools only): the model
# decides everything else itself, like Claude Code.
_STR: dict[str, Any] = {"type": "string"}


def _tool(
    name: str, desc: str, props: dict[str, Any], required: list[str] | None = None
) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return {"name": name, "description": desc, "input_schema": schema}


_TOOLS: list[dict[str, Any]] = [
    _tool("list_dir", "List a directory in the project.", {"path": _STR}),
    _tool(
        "read_file",
        "Read a file or an optional 1-based inclusive line range. "
        "For truncated output use grep, then a narrow start_line/end_line range.",
        {"path": _STR, "start_line": {"type": "integer", "minimum": 1},
         "end_line": {"type": "integer", "minimum": 1}},
        ["path"],
    ),
    _tool("grep", "Regex-search files under a path.", {"pattern": _STR, "path": _STR}, ["pattern"]),
    _tool(
        "docs",
        "Fetch up-to-date external-library docs (Context7) so you use the "
        "REAL current API, not a stale/guessed one.",
        {"library": _STR, "query": _STR},
        ["library", "query"],
    ),
    _tool(
        "provider_docs",
        "Read current public documentation from a provider's SERVER-ALLOWLISTED "
        "official HTTPS host. No credential is ever sent. Use this before wiring "
        "a requested external provider; never guess its API. Yleum/Omnia are the "
        "platform, not provider keys. For managed integrations read the local "
        "src/lib/omnia/integration-client.ts SDK instead of guessing platform docs.",
        {"provider": {"type": "string", "enum": sorted(PROVIDER_MAP)}, "query": _STR},
        ["provider", "query"],
    ),
    _tool(
        "write_file",
        "Create or overwrite a whole file with its FULL content.",
        {"path": _STR, "content": _STR},
        ["path", "content"],
    ),
    _tool(
        "edit_file",
        "Replace an exact, unique snippet inside a file.",
        {"path": _STR, "search": _STR, "replace": _STR},
        ["path", "search", "replace"],
    ),
    _tool(
        "build", "Typecheck/compile the app. Returns the real errors to fix (empty = clean).", {}
    ),
    _tool("bash", "Run a shell command in the dev container.", {"cmd": _STR}, ["cmd"]),
    _tool(
        "read_logs",
        "Tail the live dev-server logs (runtime errors build can't see).",
        {"tail": {"type": "integer"}},
    ),
    _tool(
        "runtime_check",
        "Open a route in the RUNNING app and get the REAL HTTP "
        "status — a typecheck-clean app can still 5xx on render.",
        {"path": _STR},
        ["path"],
    ),
    _tool(
        "generate_media",
        "GENERATE a real IMAGE or short VIDEO with AI (same key) "
        "and get back a hosted URL to EMBED (returned in the tool result — copy it "
        "into src). kind='image' (flux, ~5s — photoreal hero/section still). "
        "kind='video' (~1-3 min) — the SIGNATURE move is KEYFRAME "
        "INTERPOLATION: pass first_frame AND last_frame (each a vivid English scene "
        "prompt) and Flux paints both stills while the video model generates the UNIQUE "
        "motion BETWEEN them — a real fly-through ('летишь по острову при скролле'), not a "
        "generic loop. `prompt` = the MOTION/camera between the two frames. Each "
        "stage shows as its own live step. Optional: duration (3-10s), aspect "
        "('16:9'|'9:16'|'1:1'); first_frame_url/last_frame_url to reuse an already-"
        "made still instead of a prompt. Embed `<img src>` / `<video src autoPlay "
        "muted loop playsInline>` (or scroll-scrub currentTime). Video is SLOW + "
        "pricey (hard cap per build) — ONE key clip, reuse it, do NOT spam per-card.",
        {
            "kind": _STR,
            "prompt": _STR,
            "first_frame": _STR,
            "last_frame": _STR,
            "duration": {"type": "integer"},
            "aspect": _STR,
            "first_frame_url": _STR,
            "last_frame_url": _STR,
            "image_url": _STR,
        },
        ["kind", "prompt"],
    ),
    _tool(
        "probe",
        "Make a REAL request AS A LOGGED-IN test user and get the exact "
        "status+body — the only way to prove an interactive feature (create/"
        "save/submit) works end-to-end, which a clean build + 200 page do NOT.",
        {"method": _STR, "path": _STR, "body": {"type": "object"}},
        ["path"],
    ),
    _tool(
        "verify_isolation",
        "PROVE no cross-tenant leak: logs in TWO users, A "
        "creates the resource, then asserts B is DENIED reading it AND it is "
        "absent from B's list. Run for EVERY owned resource — a green build "
        "never proves isolation.",
        {"create": {"type": "object"}, "read": {"type": "object"}},
        ["create"],
    ),
    _tool(
        "done",
        "Finish — the requested app is built AND the last build is clean. "
        "`summary` = structured RU markdown for the user (bold one-line result, then "
        "«## » sections by meaning, `code` for identifiers, lists) — see the preamble.",
        {"summary": _STR},
        ["summary"],
    ),
]

# --- Anthropic prompt caching (AITunnel honours it on the native surface —
# live-verified 15.07: cache_read ≈ 90% cheaper than a fresh write) ------------
# The native loop resends the WHOLE growing transcript every turn, so caching is
# the single biggest token lever here. We set three ephemeral breakpoints
# (Anthropic allows 4): (1) the tool schemas — stable for the whole build;
# (2) the system prompt — stable for the whole build; (3) the last block of the
# last user turn — a MOVING breakpoint that caches the entire conversation
# prefix up to "now", so each next turn reads almost everything from cache. The
# 5-min TTL refreshes on every hit, so back-to-back turns keep it warm.
_CACHE: dict[str, str] = {"type": "ephemeral"}

# Tool schemas are constant → cache the whole block by marking the LAST tool.
_TOOLS_CACHED: list[dict[str, Any]] = [
    *_TOOLS[:-1],
    {**_TOOLS[-1], "cache_control": _CACHE},
]

# MAX is a compact mobile product, not a cinematic landing page. Keep useful
# capabilities, but do not resend unavailable proof tools or landing-specific
# examples in the tool schema on every model turn.
_MAX_TOOL_DESCRIPTIONS: dict[str, str] = {
    "bash": (
        "Run a shell command INSIDE the isolated MAX project sandbox only. Use it "
        "for offline generators, tests, migrations and data transforms in the "
        "project container; it has no network and is never host/root access. To add "
        "dependencies, edit package.json; Yleum syncs them with lifecycle scripts disabled."
    ),
    "generate_media": (
        "Generate a product-relevant visual asset only when the brief requires real "
        "imagery; return a hosted URL to embed in src. Do not add decorative media "
        "that does not improve the main mobile task."
    ),
}


def _build_max_tools(
    *, allow_bash: bool, portable: bool = False, coordinator: bool = False,
) -> list[dict[str, Any]]:
    descriptions = dict(_MAX_TOOL_DESCRIPTIONS)
    if portable:
        descriptions["bash"] = (
            "Run project commands with sh -lc. The base image omits git and rg. "
            "Inspect files with list_dir, grep and read_file. "
            "Change them with edit_file or write_file. "
            "Root applies only inside this isolated guest, never to the host. "
            "Install required public libraries and system packages "
            "through the configured egress proxy. "
            "Keep manifests and lockfiles in sync. Use only the project's dedicated PostgreSQL. "
            "Run lightweight checks while editing. "
            "The coordinator handles final build and runtime verification."
        )
    if coordinator:
        descriptions["build"] = (
            "Run bootstrap and fast source checks. Fix reported compiler/test errors. "
            "This is not the final production build; call done after source checks pass."
        )
        descriptions["done"] = (
            "Hand the completed source to the finalization coordinator after green fast checks. "
            "The coordinator performs the production build, signed runtime checks and release."
        )
    return [
        {
            **tool,
            "description": descriptions.get(tool["name"], tool["description"]),
        }
        for tool in _TOOLS
        if tool["name"] not in {"probe", "verify_isolation"}
        and (not coordinator or tool["name"] != "runtime_check")
        and (allow_bash or tool["name"] != "bash")
    ]


def _cache_toolset(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [*tools[:-1], {**tools[-1], "cache_control": _CACHE}]


def _with_product_handoff(
    tools: list[dict[str, Any]], *, require_remaining: bool = True,
) -> list[dict[str, Any]]:
    updated = []
    for tool in tools:
        if tool["name"] != "done":
            updated.append(tool)
            continue
        schema = tool["input_schema"]
        properties = {**schema["properties"], "handoff": {
            "type": "object", "properties": {name: _STR for name in HANDOFF_FIELDS},
        }}
        required = list(schema["required"])
        description = tool["description"] + " " + HANDOFF_NOTE
        if require_remaining:
            properties["remaining_work"] = _STR
            required.append("remaining_work")
            description += (
                " Include remaining_work: report the concrete requested behavior still missing "
                "in the current source, or use an empty string when all requested behavior is "
                "implemented. Report only work within this request. A nonempty report asks to "
                "continue editing the same source before final checks."
            )
        updated.append({
            **tool, "description": description,
            "input_schema": {**schema, "properties": properties, "required": required},
        })
    return updated


def _offers_product_report(tools: list[dict[str, Any]] | None) -> bool:
    return any(
        tool["name"] == "done"
        and "remaining_work" in tool["input_schema"].get("properties", {})
        for tool in tools or ()
    )


def _reported_product_work(inputs: Iterable[Mapping[str, Any]]) -> str:
    details = dict.fromkeys(
        value.strip()
        for args in inputs
        if isinstance(value := args.get("remaining_work"), str) and value.strip()
    )
    return bounded_recovery_diagnostic("\n".join(details), max_bytes=1400)


_MAX_TOOLS: list[dict[str, Any]] = _build_max_tools(allow_bash=False)
_MAX_TOOLS_WITH_BASH: list[dict[str, Any]] = _build_max_tools(allow_bash=True)
_MAX_TOOLS_CACHED: list[dict[str, Any]] = _cache_toolset(_MAX_TOOLS)
_MAX_TOOLS_WITH_BASH_CACHED: list[dict[str, Any]] = _cache_toolset(_MAX_TOOLS_WITH_BASH)
_MAX_PORTABLE_TOOLS_CACHED: list[dict[str, Any]] = _cache_toolset(
    _build_max_tools(allow_bash=True, portable=True)
)
_MAX_COORDINATOR_TOOLS_CACHED = _cache_toolset(
    _build_max_tools(allow_bash=False, portable=True, coordinator=True)
)
_MAX_COORDINATOR_BASH_TOOLS_CACHED = _cache_toolset(
    _build_max_tools(allow_bash=True, portable=True, coordinator=True)
)

# Once MAX discovery is exhausted, a warning alone is not a constraint: the
# provider can keep selecting read/helper tools from the full schema and the
# executor can only reject them after another paid turn. For exactly one
# recovery state, expose and force the single action that can unlock the normal
# loop. The regular toolset returns immediately after the entry is written.
_MAX_ENTRY_WRITE_TOOLS: list[dict[str, Any]] = [
    {
        **_tool(
            "write_file",
            _MAX_ENTRY_WRITE_GUIDANCE,
            {
                "path": {"type": "string", "enum": [_MAX_PRODUCT_ENTRY_PATH]},
                "content": _STR,
            },
            ["path", "content"],
        ),
        "cache_control": _CACHE,
    }
]
_MAX_ENTRY_WRITE_CHOICE: dict[str, str] = {"type": "tool", "name": "write_file"}
_SOURCE_REPAIR_TOOLS_CACHED = _cache_toolset(
    [tool for tool in _TOOLS if tool["name"] in {"write_file", "edit_file"}]
)
_DIRECTED_TOOL_REPLY = (
    "For this response use exactly the offered file operation with the supplied source. "
    "The server performs verification. Do not inspect the workspace or call any other tool."
)
_DIRECTED_TEXT_REPLY = (
    "For this response all tools are disabled. Return only the requested code payload. "
    "The server applies the selected file operation and verifies it."
)
_DIRECTED_INVALID_REPLY = (
    "No action was applied. Supply exactly the requested single complete code change."
)
_DIRECTED_STRATEGIES = ("tool", "json", "code")
_ENTRY_MILESTONE_STRATEGY = "entry_milestone"
_DIRECTED_REPAIR_LOG = "agent_native.directed_repair"


def _directed_strategies(path: str | None, baseline: Mapping[str, str]) -> tuple[str, ...]:
    if path == _MAX_PRODUCT_ENTRY_PATH and path not in baseline:
        return (*_DIRECTED_STRATEGIES, _ENTRY_MILESTONE_STRATEGY)
    return _DIRECTED_STRATEGIES


def _directed_tool(path: str, *, exists: bool) -> dict[str, Any]:
    if not exists and path == _MAX_PRODUCT_ENTRY_PATH:
        return _MAX_ENTRY_WRITE_TOOLS[0]
    tool = next(tool for tool in _SOURCE_REPAIR_TOOLS_CACHED if tool["name"] == "edit_file")
    schema = tool["input_schema"]
    return {
        **tool,
        "input_schema": {
            **schema,
            "properties": {**schema["properties"], "path": {"type": "string", "enum": [path]}},
        },
    }


def _directed_action(
    content: list[dict[str, Any]], *, path: str, current: str | None, strategy: str,
) -> dict[str, Any] | None:
    """Accept one proposal for the server-selected operation and path."""
    name = "write_file" if current is None else "edit_file"
    fields = {"content"} if current is None else {"search", "replace"}
    args: dict[str, Any]
    calls = [block for block in content if isinstance(block, dict)
             and block.get("type") == "tool_use"]
    if strategy != "tool":
        if calls:
            return None
        text = _text_of(content).strip()
        if strategy in {"code", _ENTRY_MILESTONE_STRATEGY}:
            blocks = re.findall(r"(?ms)^```[a-zA-Z]*[^\S\n]*\n(.*?)^```[^\S\n]*$", text)
            if current is None and len(blocks) == 1:
                args = {"content": blocks[0]}
            elif current is not None and len(blocks) == 2:
                args = {"search": blocks[0].removesuffix("\n"),
                        "replace": blocks[1].removesuffix("\n")}
            else:
                return None
        else:
            fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
            try:
                args = json.loads(fenced[1] if fenced else text)
            except (ValueError, RecursionError):
                return None
            if not isinstance(args, dict) or set(args) != fields:
                return None
        args["path"] = path
        call = {"type": "tool_use", "id": "directed-repair", "name": name, "input": args}
    else:
        if len(calls) != 1 or calls[0].get("name") != name:
            return None
        call = calls[0]
        raw_args = call.get("input")
        if not isinstance(raw_args, dict) or set(raw_args) != fields | {"path"}:
            return None
        args = raw_args
    if args["path"] != path or any(not isinstance(args[key], str) for key in fields):
        return None
    if current is None:
        candidate = args["content"]
        if not candidate.strip():
            return None
    else:
        search, replacement = args["search"], args["replace"]
        if not search or search == replacement or current.count(search) != 1:
            return None
        candidate = current.replace(search, replacement, 1)
    try:
        if len(candidate.encode("utf-8")) > MAX_REPAIR_CONTEXT_BYTES or "\x00" in candidate:
            return None
    except UnicodeEncodeError:
        return None
    return call if max_model_write_rejection(path, candidate) is None else None


def _directed_feedback(value: str | list[dict[str, Any]]) -> str:
    if isinstance(value, str):
        return bounded_recovery_diagnostic(value, max_bytes=2000)
    text = "\n".join(
        str(block.get("text") or block.get("content") or "") for block in value
        if isinstance(block, dict)
    )
    return bounded_recovery_diagnostic(text, max_bytes=2000)


def _source_repair_tools(read_paths: list[str], *, verify: bool = False) -> list[dict[str, Any]]:
    if not read_paths and not verify:
        return _SOURCE_REPAIR_TOOLS_CACHED
    allowed = {"write_file", "edit_file"}
    if verify:
        allowed.update({"build", "done"})
    inventory = _MAX_COORDINATOR_TOOLS_CACHED if verify else _TOOLS
    tools = [tool for tool in inventory if tool["name"] in allowed]
    if read_paths:
        tools.append(_tool(
            "read_file", "Inspect ONE unread existing source, then apply the targeted repair. "
            "Reading is not implementation progress and does not extend the repair budget.",
            {"path": {"type": "string", "enum": read_paths}}, ["path"],
        ))
    return _cache_toolset(tools)


def _system_blocks(system: str) -> list[dict[str, Any]]:
    """System prompt as a single cache-marked text block (Anthropic's `system`
    accepts a block list; cache_control can't ride a plain string)."""
    return [{"type": "text", "text": system, "cache_control": _CACHE}]


def _with_incremental_cache(convo: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return ``convo`` with a moving cache breakpoint on the last block of the
    last user turn — caches the whole prefix so the next turn reads it back
    instead of re-billing it. The original list is NOT mutated (assistant turns,
    incl. thinking-block signatures, must be echoed verbatim); only the tail
    message is shallow-copied. No-op unless the last turn is a user turn (always
    true at call time: task, then tool_result batches)."""
    if not convo or convo[-1].get("role") != "user":
        return convo
    last = convo[-1]
    content = last.get("content")
    if isinstance(content, str) and content:
        new_content: list[dict[str, Any]] = [
            {"type": "text", "text": content, "cache_control": _CACHE}
        ]
    elif isinstance(content, list) and content:
        new_content = list(content)
        new_content[-1] = {**new_content[-1], "cache_control": _CACHE}
    else:
        return convo
    return [*convo[:-1], {**last, "content": new_content}]


def _tool_use_to_action(block: dict[str, Any], *, portable_cell: bool = False) -> Action:
    inp = block.get("input") or {}
    if not isinstance(inp, dict):
        inp = {}
    args = dict(inp)
    # Tools operate under this exact workspace root. Accept its documented
    # absolute spelling without admitting another root or traversal.
    path = args.get("path")
    if portable_cell and block.get("name") in {"list_dir", "grep"} and path == "/workspace":
        args["path"] = "."
    if (
        portable_cell
        and block.get("name") in {"read_file", "write_file", "edit_file", "list_dir", "grep"}
        and isinstance(path, str) and path.startswith("/workspace/")
    ):
        relative = path.removeprefix("/workspace/")
        if relative and ".." not in relative.replace("\\", "/").split("/"):
            args["path"] = relative
    return Action(name=str(block.get("name", "")), args=args, raw="")


def _incomplete_tool_response(
    resp: dict[str, Any], content: list[Any], *,
    request_history: list[dict[str, Any]] | None = None,
) -> str | None:
    if resp.get("stop_reason") == "max_tokens" or resp.get("provider_finish_reason") == "length":
        return "output_limit"
    schemas = {tool["name"]: tool["input_schema"] for tool in _TOOLS}
    seen_ids = {
        block["id"]
        for message in request_history or ()
        if message.get("role") == "assistant" and isinstance(message.get("content"), list)
        for block in message["content"]
        if isinstance(block, dict) and block.get("type") == "tool_use"
        and isinstance(block.get("id"), str)
    }
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        call_id, name = block.get("id"), block.get("name")
        if (
            not isinstance(call_id, str) or not call_id.strip() or call_id in seen_ids
            or not isinstance(name, str) or not name.strip()
        ):
            return "invalid_tool_envelope"
        seen_ids.add(call_id)
        args = block.get("input")
        if block.get("input_error") or not isinstance(args, dict):
            return "invalid_tool_arguments"
        # Existing done calls may omit human-facing summary; the completion
        # proof gate, not prose, authorizes finishing. It executes no tool.
        schema = {} if name == "done" else schemas.get(name, {})
        required = schema.get("required", [])
        if any(key not in args for key in required):
            return "missing_tool_arguments"
        properties = schema.get("properties", {})
        if any(
            args[key] is None
            or (properties.get(key, {}).get("type") == "string" and not isinstance(args[key], str))
            for key in required
        ):
            return "invalid_tool_arguments"
    return None


def _observed_output_cap(response: dict[str, Any], current: int | None) -> int | None:
    metadata = response.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("provider_scope") != "aitunnel":
        return None
    cap = metadata.get("provider_output_cap_tokens")
    if (type(cap) is not int or not 1 <= cap <= _MAX_OBSERVED_OUTPUT_CAP
            or (current is not None and cap >= current)):
        return None
    return cap


def _obs_to_tool_result(tool_use_id: str, obs: dict[str, Any]) -> dict[str, Any]:
    ok = bool(obs.get("ok"))
    body = obs.get("content") or obs.get("detail") or obs.get("error") or ("ok" if ok else "error")
    text = render_model_observation(
        {**obs, "content": body}, max_body_chars=_MAX_TOOL_RESULT_CHARS, prefer_content=True,
    )
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": tool_use_id, "content": text}
    if not ok:
        block["is_error"] = True
    return block


# A `build` failure that references a non-existent internal module (TS2307) is a
# specific, self-inflicted failure mode: the model hallucinates a data-access
# "SDK"/"engine" layer (`@/lib/entities/engine`, `@/lib/sdk/*`) that belongs to a
# DIFFERENT stack and doesn't exist here → the whole build stays red and the loop
# burns steps re-reading. Detect it and hand the model the CORRECT recovery so it
# fixes the build in its own loop instead of scaffolding the phantom module.
_TS2307_RE = re.compile(r"Cannot find module '(@/[^']+)'")


def _module_not_found_hint(build_output: str) -> str | None:
    """If a build error is `TS2307: Cannot find module '@/...'`, return an inline
    hint steering the model to delete the phantom import / use the real primitive
    (never to scaffold the missing module). None if no such error present."""
    mods = _TS2307_RE.findall(build_output or "")
    if not mods:
        return None
    uniq = list(dict.fromkeys(mods))[:5]
    return (
        "\n\n[HINT] These imports point at modules that DO NOT EXIST in this "
        f"project: {', '.join(uniq)}. Do NOT create them and do NOT build an "
        "SDK/engine/repository wrapper to satisfy the import — that pattern is from "
        "a different stack. Remove the phantom import and use the real primitive "
        "your stack guide documents (query the DB directly), or inline the logic. "
        "Verify a path with list_dir/grep before importing it."
    )


# Next.js App Router: a route group `(name)` does NOT affect the URL, so
# `app/(app)/login/page.tsx` and `app/login/page.tsx` BOTH resolve to `/login`
# and the build dies with "two parallel pages that resolve to the same path".
# A weak model hits this on a restyle/translate turn by creating a second
# `page.tsx` instead of editing the existing one (observed live 2026-07-16 on the
# «переведи на русский» edit — auto-repair fixed it but burned 15 steps cycling
# on write_file because it didn't know to remove the duplicate). Hand the model
# the exact recovery so it fixes in ~2 steps.
_PARALLEL_PAGES_RE = re.compile(
    r"two parallel pages that resolve to the same path.*?check\s+(\S+)\s+and\s+(\S+)",
    re.IGNORECASE | re.DOTALL,
)


def _parallel_pages_hint(build_output: str) -> str | None:
    """If the build error is Next.js's "two parallel pages" conflict, return an
    inline hint steering the model to remove the duplicate route (keep one), not
    to create more files. None if no such error present."""
    m = _PARALLEL_PAGES_RE.search(build_output or "")
    if not m:
        return None
    a, b = m.group(1), m.group(2)
    return (
        f"\n\n[HINT] {a} and {b} both resolve to the SAME URL — a route group "
        "`(name)` does not change the path, so two page.tsx at that path collide. "
        "Do NOT create another file and do NOT keep rewriting the same page. Keep "
        "ONE canonical route and neutralize the duplicate: overwrite the extra "
        "page.tsx to re-export the survivor (`export { default } from '<path>'`) "
        "or replace it with a redirect, and repoint links. Use list_dir to see "
        "both before acting."
    )


def _build_error_hint(build_output: str) -> str:
    """Concatenate every deterministic recovery hint that applies to this build
    error (empty string if none). Keeps the fact-loop steering in one place."""
    return "".join(
        h
        for h in (
            _module_not_found_hint(build_output),
            _parallel_pages_hint(build_output),
        )
        if h
    )


def _text_of(content: list[dict[str, Any]]) -> str:
    return "\n".join(
        str(b.get("text", "")) for b in content if isinstance(b, dict) and b.get("type") == "text"
    ).strip()


# Cap the per-step detail so drilling into a step stays cheap on the WS + UI.
_STEP_DETAIL_CAP = 1400


def _step_detail(name: str, action: Action, obs: dict[str, Any]) -> str:
    """A short, human-inspectable preview of what a tool step DID — shown when the
    user drills into the step. Empty string when there's nothing useful to show."""

    def _cap(s: Any) -> str:
        t = str(s or "")
        return t if len(t) <= _STEP_DETAIL_CAP else t[:_STEP_DETAIL_CAP] + "\n… (обрезано)"

    if name == "bash":
        return ""
    if not obs.get("ok", True):
        return _cap(obs.get("error") or obs.get("detail") or "ошибка")
    if name == "write_file":
        content = str(action.args.get("content", "") or "")
        return _cap(f"{len(content)} символов записано:\n\n{content}")
    if name == "edit_file":
        return _cap(obs.get("content") or obs.get("detail") or "правка применена")
    if name == "read_file":
        return _cap(obs.get("content") or "")
    if name == "build":
        return _cap(obs.get("detail") or obs.get("content") or "сборка чистая")
    if name in ("grep", "list_dir", "read_logs", "docs", "provider_docs"):
        return _cap(obs.get("detail") or obs.get("content") or "")
    if name in ("runtime_check", "probe", "verify_isolation"):
        return _cap(obs.get("detail") or obs.get("content") or "проверка пройдена")
    return _cap(obs.get("detail") or obs.get("content") or "")


_NATIVE_ROLE_PREAMBLE = (
    "Ты — автономный инженер: строишь РАБОЧЕЕ приложение в этом проекте, как Claude "
    "Code. Инструменты вызывай напрямую: read_file/list_dir/grep — понять код, "
    "write_file/edit_file — писать, build — проверка исходников, bash — команды "
    "проекта, read_logs — диагностика, docs — свежая дока библиотек, "
    "provider_docs — актуальная официальная дока подключённого провайдера. "
    "Пиши полноценно, без заглушек и TODO.\n\n"
)

_NATIVE_DIRECT_PROOF_PREAMBLE = (
    "ДОКАЖИ перед done — чистый build это НЕ доказательство работы: "
    "(1) runtime_check главные роуты (чистый typecheck всё равно может 5xx на рендере); "
    "(2) для интерактива (создать/сохранить/отправить/удалить) — probe РЕАЛЬНЫМ запросом "
    "от залогиненного юзера, требуй 2xx с ожидаемым телом (чистая страница НЕ доказывает, "
    "что POST/DELETE юзера не отдаёт 4xx); (3) для данных юзера — verify_isolation на "
    "КАЖДОМ владеемом ресурсе (green build не доказывает изоляцию). Чини до зелёного — "
    "потом done.\n\n"
)

_NATIVE_SOURCE_PREAMBLE = (
    "ВАЖНО: если build пишет `Cannot find module '@/...'` — этого пути НЕТ в проекте. "
    "НЕ создавай модуль под импорт и НЕ выдумывай SDK/engine/repository-обёртку; удали "
    "фантомный импорт и используй реальный примитив стека (см. гайд) напрямую. "
    "И НИКОГДА не делай fetch() к СВОЕМУ ЖЕ API из серверного кода (server component / "
    "server action / route handler) — cookie сессии не передаётся (будет 401) и это "
    "лишний круг; вызывай `db`/данные напрямую в самой функции.\n\n"
)

_NATIVE_WEB_DESIGN_PREAMBLE = (
    "ВКУС В ДИЗАЙНЕ — учитывай требования продукта при написании интерфейса. "
    "Принципы (это НЕ шаблон — думай под нишу): (1) иерархия — "
    "ОДИН доминантный герой/заголовок, вторичное тише; (2) контраст ≥ 4.5:1; "
    "(3) ритм отступов кратен 4/8, секции просторные, воздух; (4) тип-шкала "
    "(крупный герой → мельче тело), не один размер; (5) НИКОГДА «голый Tailwind» "
    "дефолт (сине-серый, одинаковые карточки) — один бренд-акцент дозой; "
    "(6) mobile-first (адаптив — жёсткое условие). Исправляй конкретные дефекты, "
    "сохраняя работающие пользовательские сценарии.\n\n"
)

_NATIVE_WEB_MEDIA_PREAMBLE = (
    "ОРКЕСТРАЦИЯ МОДЕЛЕЙ ИЗ ОБЫЧНОГО ПРОМПТА — пользователь пишет ЖИВЫМ языком "
    "(«сайт про остров, чтобы при скролле будто летишь над ним», «оживи», «вау», "
    "«кинематографично», «3D»), НЕ называя моделей. ТЫ дирижёр: сам прочитай "
    "замысел → построй цепочку моделей → покажи этапы. Как читать намерение → план:\n"
    "• «полёт/пролёт/погружение/кино/3D/сторителлинг при скролле» → Flux рисует "
    "2 ключевых кадра (старт сцены + финал) ⇒ видео-модель соединяет их в УНИКАЛЬНЫЙ пролёт "
    "(интерполяция) ⇒ фронт крепит скролл-скрабом (`currentTime` от прогресса) — "
    "картинка «летит» при прокрутке. Один `generate_media(kind='video', first_frame, "
    "last_frame, prompt=движение)` запускает всю цепочку.\n"
    "• «фотореалистичный герой/секция, атмосфера» → Flux-картинка (kind='image').\n"
    "• обычный контентный сайт → без видео, но ВСЕГДА живые hover/reveal (см. ниже).\n"
    "Модели ВЗАИМОДЕЙСТВУЮТ так: Flux (кадры-стоп-кадры) → видео-модель (движение МЕЖДУ "
    "кадрами) → фронт (скролл/hover-оживление). В финальном ответе (done) КОРОТКО "
    "объясни пользователю, какая связка сработала и почему — чтобы он видел замысел.\n\n"
    "МЕДИА (картинки + КИНО-ВИДЕО) — у тебя есть `generate_media`, тот же ключ, "
    "возвращает готовый URL (он приходит в результате тула — ВСТАВЬ его в src). "
    "kind='image' — фото-герой/секции (flux). kind='video' — коронный приём "
    "КЕЙФРЕЙМ-ИНТЕРПОЛЯЦИЯ: передай first_frame И last_frame (промпт каждой сцены) — "
    "Flux нарисует ОБА кадра (первый и последний), а видео-модель сделает УНИКАЛЬНЫЙ плавный "
    "переход-пролёт между ними (`prompt` = движение/камера между кадрами). Это и есть "
    "«летишь по острову при скролле»: first_frame='аэросъёмка края острова, рассвет', "
    "last_frame='камера у вулкана крупным планом, золотой свет', prompt='плавный "
    "облёт вперёд над джунглями'. Каждый этап (первый кадр → последний кадр → склейка "
    "видео-модель) виден пользователю отдельным шагом. Встраивание: (a) фоновый луп — "
    "`<video autoPlay muted loop playsInline>` в `absolute inset-0 object-cover -z-10`, "
    "контент поверх; (b) скролл-скраб «летишь при скролле» — sticky-контейнер на "
    '100–300vh, `video.currentTime` привязан к прогрессу скролла (`preload="metadata"` '
    "`muted`). Всегда `poster=` + градиент-оверлей для читаемости текста. Видео МЕДЛЕННОЕ "
    "и дорогое (жёсткий лимит клипов на сборку) — 1 ключевой клип, переиспользуй, НЕ по "
    "клипу на карточку. Не медиа ради медиа — только когда усиливает смысл ниши.\n\n"
    "ПЛАВНОСТЬ (60fps, ноль лагов на скролле — ЖЁСТКОЕ ПРАВИЛО) — скролл-скраб видео "
    "лагает, если делать наивно. Клип уже приходит оптимизированным (all-keyframe + "
    "faststart, seek мгновенный), но КОД скролла обязан быть лёгким: (1) НИКОГДА не "
    "пиши `currentTime`/не читай layout прямо в `onScroll` — только внутри "
    "requestAnimationFrame, с флагом `ticking`, и пропускай кадр если прогресс изменился "
    "на <0.003 или |currentTime−target|<0.03 (микро-seek'и = джанк); (2) для чистого фона "
    "БЕЗ сюжета бери `autoPlay muted loop` (композитор GPU, 0 нагрузки на main-thread) — "
    "скраб только когда «полёт» реально привязан к сюжету; (3) GPU-композит: анимируй "
    "ТОЛЬКО `transform`/`opacity` (+`will-change`,`translateZ(0)`), никогда top/left/"
    "width/height и не тяжёлый `backdrop-blur` на большой скролл-зоне; (4) `IntersectionObserver`, "
    'не scroll-математика, для появления секций; (5) картинки — `loading="lazy" decoding="async"`, '
    "ширина под контейнер (не 4K-PNG в карточку 400px); (6) один тяжёлый клип на страницу.\n\n"
    "ЖИВЫЕ МИКРО-ВЗАИМОДЕЙСТВИЯ (hover/скролл) — статичная страница мертва; оживляй "
    "точечно на наведение и появление. Приёмы: карточка на hover — лёгкий подъём "
    "`-translate-y` + тень + картинка внутри чуть увеличивается (Ken Burns, "
    "`scale-105 transition-transform duration-500`, обёртка `overflow-hidden group`, "
    "картинка `group-hover:scale-105`); по дорожке/пути/линии — ПОДСВЕТКА на hover "
    "(SVG `stroke-dashoffset` анимация, или бегущий градиент); персонаж/иконка — "
    "микро-движение на `group-hover` (`transition-transform`, кадр-луп); появление "
    "секций при скролле — мягкий fade/slide через IntersectionObserver (НЕ прячь "
    "контент до JS — стартовое состояние видимо, анимация усиливает). Тонко и "
    "целенаправленно (`transition`, `will-change`, `duration-300..700`, `ease-out`), "
    "не мигать всем сразу; уважай `prefers-reduced-motion`.\n\n"
)

_MAX_NATIVE_DESIGN_PREAMBLE = (
    "ВКУС В ДИЗАЙНЕ — создавай MAX Mini App под конкретный запрос. Текущий явный запрос "
    "владельца определяет продукт и оформление, включая цвета, шрифты и исключения; "
    "общие вкусовые советы не отменяют его выбор. При обычной правке сохраняй исходники "
    "и принятое оформление из DESIGN.md; явный редизайн может согласованно изменить "
    "оформление и design memory. Продолжение незавершённой первой сборки должно "
    "доделать исходный запрос и подготовленный план: стартовый fallback и промежуточный "
    "черновик не являются принятым итоговым дизайном. Сохраняй явный выбор владельца "
    "и полезный существующий код, доводя открытые визуальные решения до реализации. "
    "Защищённые платформенные и SDK-контракты "
    "из SYSTEM_PROMPT.md и max-ui-design.md остаются обязательными. Не назначай по "
    "отрасли экраны, корзину, историю, профиль или число вкладок. Навигацию добавляй "
    "только когда она нужна запрошенным сценариям. Для нового интерфейса или редизайна "
    "кратко выбери уместные композицию, типографику и палитру в текущем проходе; это "
    "не отдельный этап или критерий остановки. На свободных осях строй характер "
    "продукта и ясную иерархию, а не одинаковые карточки и декорации. Учитывай "
    "360–390px, safe-area, touch-target ≥44px, видимый focus, контраст ≥4.5:1 и "
    "полезные loading/empty/error/success states.\n\n"
)

_NATIVE_EXECUTION_PREAMBLE = (
    "МЕНЬШЕ БАГОВ, БЫСТРЕЕ: перед нетривиальным фиксом ДУМАЙ root-cause (не патч "
    "наугад — это плодит новые баги). Не изобретай API/SDK — `docs` (Context7) даёт "
    "РЕАЛЬНУЮ текущую сигнатуру (галлюцинация API = главный источник цикла build↔fix). "
    "Пойми минимально (read/grep), затем пиши полными файлами и исправляй "
    "конкретные ошибки по результатам проверок текущего режима. Не крути "
    "лишние read, когда контекста хватает.\n\n"
)

_NATIVE_DONE_SUMMARY_PREAMBLE = (
    "ФИНАЛЬНЫЙ ОТВЕТ (аргумент summary в done) — это markdown, его показывают "
    "пользователю С ФОРМАТИРОВАНИЕМ. Оформи СТРУКТУРНО по СМЫСЛУ, не сплошным текстом:\n"
    "• Первая строка — ИТОГ одним предложением, ключевой результат выдели "
    "**жирным**. Без заголовка над ней.\n"
    "• Дальше — секции с заголовками «## » ПО СМЫСЛУ (бери только нужные, обычно 2–4): "
    "что сделал · как это работает · что проверил · что дальше.\n"
    "• `бэктики` — на КАЖДЫЙ идентификатор: имена файлов, функций, флагов, роутов, команд, полей.\n"
    "• **жирным** — ключевые фичи и сущности; *курсивом* — нюанс, оговорку, «почему так».\n"
    "• Списки «- » — для перечислений (что изменилось, шаги, проверки).\n"
    "• Простыми словами, без канцелярита и без «я выполнил задачу»; технический термин — "
    "с коротким пояснением в скобках. По делу и развёрнуто (что сделал → зачем → эффект), без воды."
)

_NATIVE_PREAMBLE = (
    _NATIVE_ROLE_PREAMBLE
    + _NATIVE_DIRECT_PROOF_PREAMBLE
    + _NATIVE_SOURCE_PREAMBLE
    + _NATIVE_WEB_DESIGN_PREAMBLE
    + _NATIVE_WEB_MEDIA_PREAMBLE
    + _NATIVE_EXECUTION_PREAMBLE
    + _NATIVE_DONE_SUMMARY_PREAMBLE
)

_MAX_NATIVE_PREAMBLE = (
    _NATIVE_ROLE_PREAMBLE
    + _NATIVE_SOURCE_PREAMBLE
    + _MAX_NATIVE_DESIGN_PREAMBLE
    + _NATIVE_EXECUTION_PREAMBLE
    + _NATIVE_DONE_SUMMARY_PREAMBLE
)


_EXPLORE_STALL_NUDGE = (
    "[LOOP GUARD] Several turns in a row without writing any file. Stop "
    "exploring — you have enough context. Your NEXT turn MUST call write_file "
    "or edit_file (or `build` and fix the errors it returns). Reading again "
    "makes no progress."
)
_DONE_WHEN_GREEN_NUDGE = (
    "[LOOP GUARD] The last build is CLEAN and you have written nothing for "
    "several turns. Do NOT keep re-reading. Finish the proof you still owe "
    "(runtime_check main routes, probe interactive actions, verify_isolation "
    "owned resources) and call done NOW."
)
_MAX_DONE_WHEN_GREEN_NUDGE = (
    "[LOOP GUARD] The MAX build is clean; that proves compilation, not completion "
    "of the request or its prepared implementation plan. Implement any remaining "
    "requested screens, flows and visual composition in this coding turn. When the "
    "requested work is complete, run runtime_check once after the final write through "
    "the signed MAX preview, then call done. Do not call generic probe or verify_isolation. "
    "This adds no separate visual gate, screenshot review or extra refinement pass."
)

_MAX_NATIVE_VERIFICATION_OVERRIDE = (
    "MAX VERIFICATION OVERRIDE: "
    "MAX uses signed initData and an authenticated preview session. The generic probe and "
    "verify_isolation tools currently authenticate as a normal web user and cannot "
    "prove this runtime. Do NOT call or retry probe/verify_isolation in a MAX build. Finish "
    "the complete source product, run build until clean, run runtime_check after the final "
    "write; the executor supplies a signed MAX preview session. Fix concrete runtime "
    "failures, rerun build/runtime_check after a source change, then call done."
)


def native_system_prompt(
    stack_guide: str, skills: str | None = None, *, coordinator_handoff: bool = False,
) -> str:
    """Native-tools system prompt: a short tool-loop preamble + the stack guide (+
    skills). Deliberately DROPS the text-``<omnia:action>`` LOOP_PROTOCOL — the tool
    schemas ARE the protocol now, so keeping it would only confuse a native model."""
    guide = (stack_guide or "").strip()
    is_max_prompt = coordinator_handoff or is_max_stack_guide(guide)
    parts = [_MAX_NATIVE_PREAMBLE if is_max_prompt else _NATIVE_PREAMBLE, guide]
    if skills and skills.strip():
        parts.append(skills.strip())
    if is_max_prompt:
        parts.append(
            "MAX UI 0.2.0: Typography is a namespace, not a JSX component. "
            "Never render <Typography>. Inspect the installed public exports/types "
            "for the concrete text components and their props. Use the managed "
            "integration SDK for connected services; do not invent webhook secrets "
            "or local provider status mappings when the SDK supplies the capability. "
            "Before a database command, check package.json and available binaries; "
            "do not assume psql or the pg package is installed. Reuse the installed "
            "database driver and the project's documented migration command."
        )
        parts.append(
            MAX_COORDINATOR_HANDOFF if coordinator_handoff else _MAX_NATIVE_VERIFICATION_OVERRIDE
        )
    return "\n\n".join(p for p in parts if p)


_FILTERED_OUTPUT_SUMMARY = "PROVIDER_OUTPUT_FILTERED: ответ модели отклонён; повтор остановлен."


def _validate_response_stop_reason(response: dict[str, Any]) -> None:
    reason = response.get("stop_reason")
    if (
        response.get("type") == "message"
        and response.get("provider_finish_reason") == "content_filter"
    ):
        raise LLMError(_FILTERED_OUTPUT_SUMMARY, code=FILTERED_PROVIDER_OUTPUT, retry_safe=False)
    if reason == "content_filter" or response.get("provider_finish_reason") == "content_filter":
        raise RuntimeError(_FILTERED_OUTPUT_SUMMARY)
    if not isinstance(reason, str) or reason not in {
        "end_turn", "tool_use", "stop_sequence", "max_tokens",
    }:
        raise RuntimeError(
            "PROVIDER_OUTPUT_INVALID: завершение ответа не подтверждено; повтор остановлен."
        )


async def _call_messages(
    client: httpx.AsyncClient,
    url: str,
    convo: list[dict[str, Any]],
    system: str,
    *,
    model: str = _MODEL,
    user_id: str | None = None,
    project_id: str | None = None,
    run_id: str | None = None,
    message_id: str | None = None,
    free: bool = False,
    stage: str = "native_agent",
    tools: list[dict[str, Any]] | None = None,
    tool_choice: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    auth_factory: NativeMessagesAuthFactory | None = None,
    edit_deadline: datetime | None = None,
    max_tokens: int | None = None,
    retained_only: bool = False,
) -> dict[str, Any]:
    """One native /v1/messages call with proven safe refusal retries. Returns the parsed
    Anthropic response dict, or raises the last error."""
    import asyncio

    from yleum_api.services.generation.response_auth import (
        HEADER,
        TRANSCRIPT_HEADER,
        native_attempt_headers,
    )

    output_tokens = (
        max_tokens if max_tokens is not None else agent_output_tokens(model, fallback=_MAX_TOKENS)
    )
    payload: dict[str, Any] = {
        "model": model,
        **({"max_tokens": output_tokens} if output_tokens is not None else {}),
        "thinking": {"type": "enabled", "budget_tokens": _THINKING_BUDGET},
        # Prompt caching: cache the stable system prompt + tool schemas, and a
        # moving breakpoint on the transcript tail (see _with_incremental_cache).
        "system": _system_blocks(system),
        "tools": tools if tools is not None else _TOOLS_CACHED,
        "tool_choice": dict(tool_choice) if tool_choice is not None else {"type": "auto"},
        "messages": _with_incremental_cache(convo),
    }
    if tools == []:
        payload.pop("tools")
        payload.pop("tool_choice")
    if is_sonnet55_model(model) or model == KIMI_PILOT_MODEL:
        # These gateway adapters use their own thinking and tool choice policy.
        # Omit the manual Anthropic budget and narrow via the actual tool list.
        payload.pop("thinking")
        if payload.get("tool_choice", {}).get("type") in {"any", "tool"}:
            payload["tool_choice"] = {"type": "auto"}
    if user_id:
        payload["user"] = user_id
    last: Exception | None = None
    loop = asyncio.get_running_loop()
    started_at = loop.time()
    from yleum_api.services.generation.provider_attempts import (
        attach_identity,
        confirm_generation_preconnect,
        prepare_generation_attempt,
        require_native_transcript_refusal,
        reserve_generation_wire,
        resume_generation_wire,
    )
    from yleum_api.services.generation.recovery_reconciliation import (
        begin_provider_dispatch,
        provider_dispatch_remaining,
        provider_reconciliation_requested,
    )
    if retained_only and not provider_reconciliation_requested():
        raise RecoveryContractError("saved Kimi receipt has no reconciliation cursor")
    sonnet_source_repair = stage == "source_repair" and is_sonnet55_model(model)
    retry_window = _SONNET_SOURCE_REPAIR_WINDOW_S if sonnet_source_repair else _CALL_RETRY_WINDOW_S
    initial_window = retry_window
    if edit_deadline is not None:
        initial_window = min(initial_window, (edit_deadline - datetime.now(UTC)).total_seconds())
    begin_provider_dispatch("native", allowance=_CALL_RETRIES, seconds=initial_window)
    generation_attempt = None
    retry_parent = None
    overload_used = False
    generation_route = (
        "/v1/project-cell/messages" if url.rstrip("/").endswith("/v1/project-cell/messages")
        else "/v1/messages"
    )
    kimi_native = (
        model == KIMI_PILOT_MODEL and generation_route == "/v1/messages" and auth_factory is None
    )
    attempt = 0
    while attempt < _CALL_RETRIES:
        if loop.time() - started_at >= retry_window:
            break
        request_headers = dict(headers) if headers is not None else None
        metadata: dict[str, Any] = {
            "user_id": user_id,
            "project_id": project_id,
            "run_id": run_id,
            "message_id": message_id,
            "free": free,
            "stage": stage,
            "retry_count": attempt,
        }
        if auth_factory is not None:
            auth = await auth_factory(attempt)
            request_headers = dict(auth.headers)
            metadata.update(
                project_id=auth.project_id,
                run_id=auth.run_id,
                session_id=auth.session_id,
                workspace_id=auth.workspace_id,
                fencing_epoch=auth.fencing_epoch,
                cancel_epoch=auth.cancel_epoch,
                message_id=auth.message_id,
            )
        # Every provider attempt is attributable. The gateway persists these
        # fields with the provider usage row, including a successful retry.
        payload["metadata"] = metadata
        generation_attempt = await prepare_generation_attempt(
            payload, generation_route, existing=generation_attempt, parent=retry_parent,
        )
        if provider_reconciliation_requested():
            from yleum_api.services.llm_client import require_recovered_response
            try:
                retained = await (
                    require_recovered_response(generation_attempt, kimi_native=True) if kimi_native
                    else require_recovered_response(generation_attempt)
                )
            except (NativeTranscriptRefusal, ProviderChainExhausted, SettledKimiOutputInvalid):
                raise  # Neither terminal receipt permits a replay of this request.
            except LLMError as failure:
                if retained_only:
                    raise
                resumed = await resume_generation_wire(
                    generation_attempt, allow_provider_refusal=(
                        failure.retry_safe is True and failure.provider_charge_ambiguous is False
                        and (failure.code == "model_unavailable"
                             or failure.retry_after_seconds is not None
                             or failure.code == "upstream_refused")
                    ),
                    allow_reserved_child=failure.code == "generation_response_pending",
                )
                if resumed is None:
                    raise
                attempt = resumed.wire_attempt
                overload_used = resumed.overload_used or failure.code == "upstream_refused"
                remaining = provider_dispatch_remaining()
                delay = min(45.0, 4.0 * (2 ** (attempt - 1)))
                if resumed.mode == "reserved_child":
                    delay = 0
                elif failure.retry_after_seconds is not None:
                    delay = max(6.0 * attempt, failure.retry_after_seconds)
                if remaining is None or delay >= remaining:
                    raise
                started_at = loop.time() - (retry_window - remaining)
                if resumed.mode == "new_child":
                    retry_parent, generation_attempt = generation_attempt, None
                if delay:
                    await asyncio.sleep(delay)
                continue  # Remint one-use runner authentication for the exact saved index.
            _validate_response_stop_reason(retained)
            return retained
        retry_parent = None
        wire = await reserve_generation_wire(generation_attempt, wire_attempt=attempt)
        accepted_headers = False
        attach_identity(payload, generation_attempt)
        request_headers = native_attempt_headers(generation_attempt, request_headers)
        # Exponential with a cap: back off harder from a provider that is already
        # struggling, but never spend a whole minute inside one pause.
        delay = min(45.0, 4.0 * (2**attempt))
        try:
            remaining = retry_window - (loop.time() - started_at)
            if edit_deadline is not None:
                remaining = min(remaining, (edit_deadline - datetime.now(UTC)).total_seconds())
            durable_remaining = provider_dispatch_remaining()
            if durable_remaining is not None:
                remaining = min(remaining, durable_remaining)
            if remaining <= 0:
                break
            request_headers = {
                **(request_headers or {}), "x-yleum-provider-timeout-seconds": str(remaining),
            }
            io_timeout = min(_HTTP_TIMEOUT_S, remaining)
            timeout = (
                httpx.Timeout(io_timeout, read=remaining)
                if sonnet_source_repair and remaining > io_timeout else io_timeout
            )
            # httpx's timeout is per I/O operation. The outer scope also bounds
            # an active request by total remaining wall time; no retry follows
            # an exhausted request whose upstream accounting may still settle.
            async with asyncio.timeout(remaining):
                async with client.stream(
                    "POST", url, json=payload, timeout=timeout,
                    headers=request_headers,
                ) as r:
                    accepted_headers = True
                    await r.aread()
            output_marker = None
            if r.status_code == 502:
                output_marker = _gateway_native_error(
                    r, url, optional_fields=frozenset({"retry_safe"}),
                )
                if (
                    output_marker is not None
                    and set(output_marker) == {"type", "code", "message", "retry_safe"}
                    and output_marker["type"] == output_marker["code"] == FILTERED_PROVIDER_OUTPUT
                    and output_marker["retry_safe"] is False
                    and isinstance(output_marker["message"], str)
                ):
                    raise LLMError(
                        _FILTERED_OUTPUT_SUMMARY, code=FILTERED_PROVIDER_OUTPUT,
                        http_status=502, retry_safe=False,
                    )
            if r.status_code >= 400:
                try:
                    output_body = r.json()
                except (ValueError, RecursionError):
                    output_body = None
                output_error = output_body.get("error") if isinstance(output_body, dict) else None
                if isinstance(output_error, dict):
                    output_codes = (output_error.get("code"), output_error.get("type"))
                    if kimi_native and "provider_output_invalid" in output_codes:
                        if (
                            isinstance(output_body, dict)
                            and set(output_body) == {"type", "error"}
                            and is_kimi_unusable_output(output_marker)
                        ):
                            from yleum_api.services.llm_client import require_recovered_response

                            # Only the exact retained, settled response confirms the claim.
                            try:
                                await require_recovered_response(
                                    generation_attempt, kimi_native=True,
                                )
                            except SettledKimiOutputInvalid:
                                raise
                            except LLMError:
                                pass
                        raise LLMError(
                            "Retained Kimi output has not confirmed the live gateway response",
                            code="generation_response_indeterminate",
                            provider_charge_ambiguous=True, retry_safe=False,
                        ) from None
                    for code in output_codes:
                        if code in ("provider_output_invalid", "provider_output_filtered"):
                            # Keep the legacy stop behavior without echoing the error body.
                            raise RuntimeError(
                                f"{code.upper()}: "
                                "ответ модели не принят; автоматический повтор остановлен."
                            )
            if r.status_code == 504:
                deadline_failure = _dispatch_deadline_failure(_gateway_native_error(r, url))
                if deadline_failure is not None:
                    raise deadline_failure
            upstream_server_status = _gateway_ambiguous_server_status(r, url)
            if upstream_server_status is not None:
                server_error = _gateway_native_error(r, url)
                raise _NativeProviderServerError(
                    r.status_code, upstream_server_status,
                    context=server_error.get("details") if server_error else None,
                )
            category = _provider_refusal_category(r)
            preconnect_policy = _gateway_preconnect_policy(r, url)
            budget_error = _gateway_native_error(r, url) if r.status_code == 402 else None
            budget_details = budget_error.get("details") if budget_error is not None else None
            budget_delay = (
                rate_limit_retry_delay(budget_details)
                if budget_error is not None and budget_error.get("type") == "api_error"
                and budget_error.get("code", "api_error") == "api_error"
                and isinstance(budget_details, dict)
                and budget_details.get("upstream_http_status") == 402 else None
            )
            if r.status_code == 503:
                if is_provider_chain_exhausted(_gateway_native_error(r, url)):
                    raise ProviderChainExhausted()
                try:
                    error_body = r.json()
                except ValueError:
                    error_body = None
                billing_error = error_body.get("error") if isinstance(error_body, dict) else None
                if isinstance(billing_error, dict) and (
                    billing_error.get("type") == "billing_unavailable"
                    or billing_error.get("code") == "billing_unavailable"
                ):
                    # The provider may already have completed this call. Retrying
                    # before accounting settles can incur another paid request.
                    incomplete = _gateway_ambiguous_billing_details(r, url)
                    if incomplete is not None:
                        raise _NativeProviderBillingError(r.status_code, incomplete)
                    raise RuntimeError(_BILLING_UNAVAILABLE_MESSAGE)
            if r.status_code == 409:
                try:
                    route_error = r.json().get("error", {}).get("type")
                except (ValueError, AttributeError):
                    route_error = None
                if route_error == "model_route_mismatch":
                    raise RuntimeError(
                        "PROVIDER_MODEL_MISMATCH: upstream model identity is unsupported; "
                        "no automatic replay or wrong-model charge"
                    )
            # Access/funds refusals cannot be repaired by replaying the POST.
            # Earlier success is not evidence that the next refusal is transient.
            if r.status_code in {401, 403}:
                raise _terminal_provider_error(
                    f"provider_refusal_{category}" if category is not None
                    else f"provider_http_{r.status_code}"
                )
            if (r.status_code == 402 and isinstance(output_error, dict)
                    and output_error.get("type") == "wallet_empty"):
                # Gateway wallet admission happens before any provider POST.
                raise _terminal_provider_error("PLATFORM_WALLET_EMPTY")
            if (r.status_code == 402 and budget_delay is None) or category in {"access", "funds"}:
                raise _terminal_provider_error(
                    f"provider_refusal_{category}" if category is not None
                    else "provider_http_402"
                )
            if r.status_code == 400:
                if generation_attempt is None and _gateway_rejected_transcript(r, url):
                    raise _NativeTranscriptRejected(
                        str(_terminal_provider_error("provider_http_400")),
                    )
                if (
                    generation_attempt is not None and request_headers is not None
                    and (HEADER in request_headers or TRANSCRIPT_HEADER in request_headers)
                    and is_durable_native_transcript_refusal(_gateway_native_error(r, url))
                ):
                    await require_native_transcript_refusal(generation_attempt)
                    raise NativeTranscriptRefusal()
            if r.status_code in {400, 404, 413, 422}:
                # Repeating the same rejected request cannot fix its contract.
                # Keep only the HTTP class; never infer quota or expose its body.
                raise _terminal_provider_error(f"provider_http_{r.status_code}")
            if budget_delay is not None:
                # The same transcript/tool position waits; the next dispatch
                # obtains a SQL-verified child of the committed refused parent.
                last = _terminal_provider_error("provider_refusal_rate_limit")
                delay = max(6.0 * (attempt + 1), budget_delay)
                retry_parent, generation_attempt = generation_attempt, None
            elif _gateway_overload_refused(r, url):
                if generation_attempt is None or overload_used:
                    raise _terminal_provider_error("provider_request_failed")
                overload_used = True
                last = _terminal_provider_error("provider_request_failed")
                retry_parent, generation_attempt = generation_attempt, None
            elif preconnect_policy is not None:
                if preconnect_policy != "llmgw_preconnect_v1" and generation_attempt is None:
                    raise _terminal_provider_error("provider_request_failed")
                last = _terminal_provider_error("provider_request_failed")
                retry_parent, generation_attempt = generation_attempt, None
            elif r.status_code == 429 or category == "rate_limit":
                rate_delay = (
                    rate_limit_retry_delay(output_error.get("details"))
                    if r.status_code == 429 and isinstance(output_error, dict)
                    and len(r.content) <= 16_384
                    and output_error.get("type") == "api_error"
                    and output_error.get("code", "api_error") == "api_error" else None
                )
                last = _terminal_provider_error(
                    "provider_refusal_rate_limit"
                    if category == "rate_limit" else "provider_http_429"
                )
                if rate_delay is None:
                    raise last
                delay = max(6.0 * (attempt + 1), rate_delay)
                retry_parent, generation_attempt = generation_attempt, None
            else:
                if 500 <= r.status_code <= 599:
                    # A bare proxy/gateway 5xx proves only this hop's status.
                    # Keep the upstream unknown and do not replay the POST.
                    raise _NativeProviderServerError(r.status_code)
                r.raise_for_status()
                body = r.json()
                if not isinstance(body, dict):
                    raise RuntimeError("messages API returned a non-object payload")
                _validate_response_stop_reason(body)
                return body
        except TimeoutError as exc:
            raise RuntimeError("PROVIDER_TIMEOUT: native request budget exhausted") from exc
        except httpx.ReadTimeout as exc:
            # The gateway may still finish/account the accepted upstream call.
            # Replaying it could pay twice while the original response settles.
            raise RuntimeError("PROVIDER_TIMEOUT: native response read timed out") from exc
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            # These failures precede dispatch to the gateway. Keep the existing
            # bounded backoff; an HTTP error alone proves no such thing.
            if accepted_headers:
                raise _terminal_provider_error("provider_request_failed") from None
            await confirm_generation_preconnect(wire, generation_attempt)
            last = _terminal_provider_error("provider_request_failed")
        except httpx.HTTPError:
            # A proxy error or lost response can follow accepted, paid work.
            # Stop without forwarding transport details or replaying the POST.
            raise _terminal_provider_error("provider_request_failed") from None
        # A pause is only worth taking if another attempt follows it.
        if attempt + 1 >= _CALL_RETRIES or loop.time() - started_at >= retry_window:
            break
        wait_budget = retry_window - (loop.time() - started_at)
        if edit_deadline is not None:
            wait_budget = min(wait_budget, (edit_deadline - datetime.now(UTC)).total_seconds())
        durable_remaining = provider_dispatch_remaining()
        if durable_remaining is not None:
            wait_budget = min(wait_budget, durable_remaining)
        if delay >= wait_budget:
            break
        await asyncio.sleep(delay)
        attempt += 1
    raise last or RuntimeError("messages call failed")


_CompletionVerdict = str | None | Awaitable[str | None]
_CompletionCheck = Callable[[Mapping[str, str], Mapping[str, int]], _CompletionVerdict]


async def _run_native_segment(
    *,
    model: str = _MODEL,
    system: str,
    task: str,
    reference_images: list[dict[str, Any]] | None = None,
    execute: Callable[[Action], Awaitable[dict[str, Any]]],
    user_id: Any = None,
    project_id: Any = None,
    run_id: Any = None,
    message_id: Any = None,
    free: bool = False,
    emit: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
    completion_check: _CompletionCheck | None = None,
    max_steps: int = 24,
    allow_max_bash: bool = False,
    portable_cell: bool = False,
    coordinator_handoff: bool | None = None,
    messages_url: str | None = None,
    messages_headers: Mapping[str, str] | None = None,
    messages_auth_factory: NativeMessagesAuthFactory | None = None,
    initial_files: Mapping[str, str] | None = None,
    edit_deadline: datetime | None = None,
    source_repair: bool = False,
    bounded_repair: bool = False,
    kimi_repair: bool = False,
    kimi_repair_paths: tuple[str, ...] = (),
    edit_source_changed: Callable[[], bool] | None = None,
    response_recovery: ResponseRecovery | None = None,
    take_verified_progress: ProgressReader | None = None,
    pure_check: PureCheckReader | None = None,
    continuation: ExecutionDriver | None = None,
    prior_source_writes: bool = False,
    prior_managed_rejection: str | None = None,
    directed_path: str | None = None,
    snapshot_files: Callable[[], Awaitable[dict[str, str]]] | None = None,
    allow_filtered_source_handoff: bool = False,
    product_handoff: _ProductHandoff | None = None,
    first_preview: bool = False,
    bounded_authoring: bool = False,
    authoring_step_offset: int = 0,
) -> AgentResult:
    """Drive the native tool-use loop until the model calls ``done`` (with a clean
    build) or the step budget is hit. Returns the written files + transcript.

    ``system`` is the stack/system prompt (reuse ``agent_builder.build_system_prompt``);
    ``task`` is the user's request. One model, full transcript (thinking preserved),
    fact-gate = the ``build`` tool. No lossy window — instead the full prefix
    (system + tools + transcript) rides Anthropic prompt caching every turn, so
    resending it is ~90% cheaper than a fresh write (see _call_messages).
    """
    settings = get_settings()
    url = messages_url or f"{settings.llm_gateway_url.rstrip('/')}/v1/messages"
    if model == KIMI_PILOT_MODEL:
        # Fresh Kimi rounds must carry complete assistant/tool-result pairs.
        # An already-issued request below is reconciled from the exact saved frame.
        directed_path = None

    from yleum_api.services.generation.recovery_execution import NativeProviderRedrive
    from yleum_api.services.generation.recovery_tool_receipts import is_reconciling_source_write
    from yleum_api.services.reference_images import user_content

    convo: list[dict[str, Any]] = [
        {"role": "user", "content": user_content(task, reference_images, native=True)},
    ]
    baseline_files = dict(initial_files or {})
    if bounded_authoring and snapshot_files is not None:
        baseline_files = dict(await snapshot_files())
    repair_read_paths = {
        canonical for path in baseline_files
        if (canonical := _source_repair_read_path(path)) is not None
    } if source_repair else set()
    repair_read_attempts: set[str] = set()
    repair_targeted_read_used = False
    written: dict[str, str] = {}
    last_build_ok: bool | None = None
    checked_source_hash: str | None = None
    wrote_since_build = False
    edit_tool_choice_ignored = False
    # Consecutive turns without a visible/product-surface change. A helper or
    # config mutation still dirties the build fact-gate, but is not progress.
    no_write_turns = 0
    non_entry_writes_before_entry = 0
    infra_dead_turns = 0  # consecutive turns where EVERY tool op died on infra
    successful_tools: dict[str, int] = {}
    proof_after_write: set[str] = set()
    invalidated_proofs: set[str] = set()
    checkpoint_at: float | None = None
    response_recovery = response_recovery or ResponseRecovery()
    execute = verified_progress_executor(execute, response_recovery, take_verified_progress)
    unverified_response_problem: str | None = None
    inspection_history: list[str] = []
    inspection_focus: list[str] = []
    inspection_source: str | None = None
    recovery_mode: NativeRecoveryMode | None = None
    source_diagnostic: str | None = None
    compiler_signature: str | None = None
    recovery_output_cap: int | None = None
    transcript_recovery_used = False

    effective_max_steps = min(_HARD_MAX_STEPS, max(1, int(max_steps)))
    max_runtime = (
        MAX_COORDINATOR_HANDOFF in system or "MAX VERIFICATION OVERRIDE" in system
    )
    coordinated_max = max_runtime and portable_cell and (
        settings.use_max_finalization_coordinator
        if coordinator_handoff is None else coordinator_handoff
    )
    bounded_authoring = bounded_authoring and coordinated_max and snapshot_files is not None
    if coordinated_max and MAX_COORDINATOR_HANDOFF not in system:
        system += "\n\n" + MAX_COORDINATOR_HANDOFF
    first_preview = first_preview and coordinated_max and not source_repair
    report_product_work = (
        coordinated_max and is_sol_model(model) and not (source_repair or first_preview)
    )
    entry_guidance = (
        _MAX_ENTRY_WRITE_GUIDANCE.removesuffix(_MAX_FULL_BUILD_SCOPE)
        if first_preview else _MAX_ENTRY_WRITE_GUIDANCE
    )
    entry_tools = (
        [{**_MAX_ENTRY_WRITE_TOOLS[0], "description": entry_guidance}]
        if first_preview else _MAX_ENTRY_WRITE_TOOLS
    )
    discovery_feedback = (
        _MAX_PREWRITE_LOCK_RESULT.removesuffix(_MAX_FULL_BUILD_SCOPE)
        if first_preview else _MAX_PREWRITE_LOCK_RESULT
    )
    entry_feedback = (
        _MAX_PRODUCT_ENTRY_REQUIRED_RESULT.removesuffix(_MAX_FULL_BUILD_SCOPE)
        if first_preview else _MAX_PRODUCT_ENTRY_REQUIRED_RESULT
    )
    product_handoff = product_handoff if product_handoff is not None else _ProductHandoff()
    managed_build_gap: ManagedSourceGap | None = None
    source_check_available = True
    reported_managed_rejection = prior_managed_rejection

    contract = hashlib.sha256(json.dumps({
        "model": model, "system": system, "task": task, "max_steps": effective_max_steps,
        "source_repair": source_repair, "portable_cell": portable_cell,
        **({"kimi_repair": True} if kimi_repair else {}),
        "allow_max_bash": allow_max_bash,
        "edit_deadline": contract_deadline(continuation, edit_deadline),
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest() if continuation else ""
    restored = continuation.restore_frame("native") if continuation is not None else None
    saved_frame = _NativeLoopFrame.model_validate(restored) if restored is not None else None
    start_step = 0
    if saved_frame is not None:
        if saved_frame.contract != contract or saved_frame.step >= effective_max_steps:
            raise RecoveryContractError("native continuation inputs or step budget changed")
        start_step = saved_frame.step
        checked_source_hash = saved_frame.checked_source_hash
        if source_repair and continuation is not None:
            from yleum_api.services.generation.recovery_pipeline import (
                restore_native_repair_rejection,
            )

            reported_managed_rejection = restore_native_repair_rejection(
                continuation, contract=contract, step=start_step,
            )
        convo = saved_frame.convo
        baseline_files, written = saved_frame.baseline_files, saved_frame.written
        repair_read_paths = set(saved_frame.repair_read_paths)
        repair_read_attempts = set(saved_frame.repair_read_attempts)
        repair_targeted_read_used = saved_frame.repair_targeted_read_used
        last_build_ok, wrote_since_build = saved_frame.last_build_ok, saved_frame.wrote_since_build
        edit_tool_choice_ignored = saved_frame.edit_tool_choice_ignored
        no_write_turns = saved_frame.no_write_turns
        non_entry_writes_before_entry = saved_frame.non_entry_writes_before_entry
        infra_dead_turns = saved_frame.infra_dead_turns
        successful_tools = saved_frame.successful_tools
        proof_after_write = set(saved_frame.proof_after_write)
        invalidated_proofs = set(saved_frame.invalidated_proofs)
        unverified_response_problem = saved_frame.unverified_response_problem
        inspection_history = saved_frame.inspection_history
        inspection_focus = saved_frame.inspection_focus
        inspection_source = saved_frame.inspection_source
        recovery_mode = saved_frame.recovery_mode
        source_diagnostic = saved_frame.source_diagnostic
        compiler_signature = saved_frame.compiler_signature
        recovery_output_cap = saved_frame.recovery_output_cap
        transcript_recovery_used = saved_frame.transcript_recovery_used
        outstanding = saved_frame.outstanding_product_work
        product_handoff.outstanding = None if first_preview else outstanding
        product_handoff.advice = done_advice({
            "handoff": saved_frame.handoff,
            "remaining_work": outstanding.detail if outstanding else None,
        }, first_preview=first_preview)
        response_recovery.budget = IncompleteResponseBudget(
            total=max(response_recovery.budget.total, saved_frame.response_budget.total),
            since_progress=max(
                response_recovery.budget.since_progress, saved_frame.response_budget.since_progress,
            ),
        )

    # Keep immutable product instructions separate from a backend-attached old
    # snapshot. Recovery supplies current source under its existing bounds.
    product_task = without_managed_source_context(task, baseline_files) if source_repair else task
    directed_request = (
        directed_source_context(product_task, baseline_files, directed_path)
        if directed_path is not None else ""
    )

    def _evidence() -> dict[str, int]:
        result = dict(successful_tools)
        for tool in invalidated_proofs:
            result[f"{tool}_after_write"] = 0
        for tool in proof_after_write:
            result[f"{tool}_after_write"] = 1
        return result

    def _invalidate_proofs(*names: str) -> None:
        invalidated_proofs.update(names)
        proof_after_write.difference_update(names)

    def _repair_source_changed() -> bool:
        return any(
            _is_source_repair_path(path) and content != baseline_files.get(path, "")
            for path, content in written.items()
        )

    def _remaining_repair_reads() -> list[str]:
        if repair_targeted_read_used:
            return []
        available = repair_read_paths - repair_read_attempts
        return sorted(available.intersection(kimi_repair_paths) if kimi_repair else available)

    def _record_turn_progress(product_progress: bool) -> None:
        nonlocal no_write_turns
        if edit_source_changed is not None and not edit_source_changed():
            no_write_turns += 1
        elif source_repair and not _repair_source_changed():
            no_write_turns += 1
        elif product_progress:
            no_write_turns = 0
        else:
            no_write_turns += 1

    async def _current_source() -> dict[str, str]:
        if snapshot_files is not None:
            return await snapshot_files()
        return {**baseline_files, **written}

    async def _product_source_fingerprint() -> str:
        from yleum_api.services.agent_product_work import product_source_fingerprint

        return product_source_fingerprint(await _current_source())

    async def _remember_build_check(
        observation: dict[str, Any], *, record_candidate: bool = True,
    ) -> bool:
        nonlocal last_build_ok, wrote_since_build, managed_build_gap, unverified_response_problem
        nonlocal source_diagnostic, compiler_signature, recovery_mode
        nonlocal checked_source_hash
        previous_source = checked_source_hash if last_build_ok and not wrote_since_build else None
        last_build_ok = observation.get("ok") is True
        checked_source_hash = (
            source_fingerprint(await _current_source())
            if bounded_authoring and record_candidate and last_build_ok
            and not observation.get("environment_mutated")
            and not observation.get("files") else None
        )
        wrote_since_build = False
        source_diagnostic = None if last_build_ok else bounded_recovery_diagnostic(
            render_model_observation(observation, max_body_chars=4000, prefer_content=True),
            max_bytes=2000,
        )
        if max_runtime:
            failed = compiler_failure(source_diagnostic) if source_diagnostic else None
            if failed is not None and failed[1] == compiler_signature:
                recovery_mode = "compiler"
            compiler_signature = failed[1] if failed is not None else None
        build_gap = observation.get("managed_source_gap")
        managed_build_gap = (
            build_gap
            if coordinated_max and continuation is None and not source_repair
            and last_build_ok and isinstance(build_gap, ManagedSourceGap)
            else None
        )
        if last_build_ok:
            unverified_response_problem = None
        return checked_source_hash is not None and checked_source_hash == previous_source

    def _current_managed_gap() -> ManagedSourceGap | None:
        if (
            last_build_ok is True and not wrote_since_build
            and (edit_source_changed is None or edit_source_changed())
        ):
            return managed_build_gap
        return None

    def _managed_repair_after_feedback(gap: ManagedSourceGap | None) -> ManagedSourceGap | None:
        nonlocal reported_managed_rejection
        key = gap.rejection_key() if gap is not None else None
        repeated = key is not None and key == reported_managed_rejection
        reported_managed_rejection = key
        return gap if repeated and (prior_source_writes or written) else None

    def _handoff_managed_repair(gap: ManagedSourceGap, steps: int) -> AgentResult:
        return AgentResult(
            done=False, summary=gap, files=written, steps=steps, transcript=convo,
            stop_reason="managed_source_contract_unresolved", evidence=_evidence(),
        )

    async def _completion_gap() -> str | None:
        nonlocal source_check_available
        source_check_available = True
        if edit_source_changed is not None and not edit_source_changed():
            return _EDIT_SOURCE_NUDGE
        if source_repair and not _repair_source_changed():
            return _SOURCE_REPAIR_NUDGE
        if (managed_gap := _current_managed_gap()) is not None:
            return managed_gap
        if completion_check is None:
            return None
        try:
            verdict = completion_check(written, _evidence())
            gap = await verdict if isinstance(verdict, Awaitable) else verdict
            if gap is None or (isinstance(gap, str) and gap.strip()):
                return gap
            source_check_available = False
            return "Product acceptance check returned invalid feedback."
        except Exception as exc:
            source_check_available = False
            log.exception("agent_native.completion_check_failed")
            return f"Product acceptance check failed: {type(exc).__name__}."

    async def _finish_exploration(*, steps: int) -> AgentResult:
        """Apply the same no-progress outcome to prose and tool turns."""
        if coordinated_max:
            # Only finalization may accept a source-complete MAX candidate.
            return await _finish_without_provider(
                steps=steps, reason="exploring",
                detail="stuck without user-facing product progress",
            )
        return AgentResult(
            done=False,
            summary=(
                "stuck without user-facing product progress "
                "(only reading/verifying or auxiliary-file churn)"
            ),
            files=written, steps=steps, transcript=convo, stop_reason="exploring",
            evidence=_evidence(),
        )

    async def _tool_step(
        invocation: ToolInvocation, obs: dict[str, Any], *, ok: bool | None,
        reason: str | None = None,
    ) -> None:
        if emit:
            action = invocation.action
            known = action.name in _KNOWN_ACTIONS
            await emit("agent.step", {
                "step": invocation.step, "action": action.name if known else "tool",
                "path": action.path if known and action.name != "bash" else "",
                "detail": _step_detail(action.name, action, obs), "ok": ok,
                **({"reason": reason} if reason is not None else {}),
                **invocation.step_fields(),
            })

    async def _finish_without_provider(*, steps: int, reason: str, detail: str) -> AgentResult:
        """Stop provider traffic; flagged MAX transfers proof to finalization."""
        if product_handoff.outstanding is not None:
            return AgentResult(
                done=False, summary=product_handoff.outstanding.detail,
                files=written, steps=steps, transcript=convo,
                stop_reason=_PRODUCT_WORK_REMAINING, evidence=_evidence(),
            )
        if edit_source_changed is not None and not edit_source_changed():
            return AgentResult(
                done=False, summary=_EDIT_SOURCE_NUDGE, files=written, steps=steps,
                transcript=convo, stop_reason="no_progress", evidence=_evidence(),
            )
        fast_check_green = False
        if coordinated_max and unverified_response_problem == "output_limit":
            # Preserve the provider cause across step/reserve exhaustion. The
            # rejected batch contributed no actions, but prior applied source
            # can still be checked locally within the finalization reserve.
            reason = "output_limit"
            if written:
                async with trace_tool(emit, steps, Action("build", {})) as invocation:
                    try:
                        checked = await invocation.execute(execute)
                    except Exception as exc:
                        raise_if_terminal_cell_error(exc)
                        # A failed check cannot promote a candidate.
                        checked = {"ok": False}
                    if checked.get("environment_mutated"):
                        _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    fast_check_green = bool(checked.get("ok"))
                    if fast_check_green:
                        successful_tools["build"] = successful_tools.get("build", 0) + 1
                        proof_after_write.add("build")
                    await _tool_step(
                        invocation, checked, ok=fast_check_green, reason="output_limit",
                    )
        if (response_recovery.budget.since_progress
                and last_build_ok is not True and not fast_check_green):
            return AgentResult(
                done=False, summary=(
                    "Модель достигла лимита ответа. Текущий кандидат не прошёл обязательную "
                    "проверку; сохранён предыдущий результат."
                    if reason == "output_limit" else
                    "Неполный ответ модели не был исправлен и проверен. "
                    "Сохранён предыдущий результат."
                ), files=written, steps=steps, transcript=convo,
                stop_reason=(
                    "incomplete_response"
                    if coordinated_max and unverified_response_problem != "output_limit"
                    else "output_limit" if reason == "output_limit" else "error"
                ),
                evidence=_evidence(),
            )
        if max_runtime and get_settings().use_max_finalization_coordinator:
            from yleum_api.services.max_generation_contract import (
                max_source_completion_gap,
            )

            effective_files = {**baseline_files, **written}
            source_gap = (
                await _completion_gap()
                if completion_check is not None
                else max_source_completion_gap(
                    task, effective_files, portable=".omnia/cell.json" in effective_files,
                )
            )
            source_complete = source_gap is None
            return AgentResult(
                done=False,
                summary=(
                    "Исходники собраны; выполняю финальную проверку."
                    if source_complete
                    else source_gap or detail
                ),
                files=written,
                steps=steps,
                transcript=convo,
                stop_reason="max_steps" if reason == "max_steps" else reason,
                evidence=_evidence(),
                needs_finalization=source_complete,
                proof_checkpoint=NativeProofCheckpoint(
                    fast_check_green=fast_check_green,
                    source_complete=source_complete,
                    acceptance_started=source_complete,
                ),
            )
        _invalidate_proofs("build")
        async with trace_tool(emit, steps, Action("build", {})) as invocation:
            try:
                final_build = await invocation.execute(execute)
            except Exception as exc:
                raise_if_terminal_cell_error(exc)
                final_build = {"ok": False, "error": "Final build probe failed."}
            if final_build.get("environment_mutated"):
                _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
            await _tool_step(invocation, final_build, ok=bool(final_build.get("ok")))
        if final_build.get("ok"):
            successful_tools["build"] = successful_tools.get("build", 0) + 1
            proof_after_write.add("build")
            gap = await _completion_gap()
            # A provider turn limit must not turn forgotten verification clicks
            # into a user-visible failed build. When the source is already green
            # and the remaining product-contract gap asks only for deterministic
            # proof, run those read-only checks locally. Functional/source gaps
            # still return to the caller's autonomous repair segment.
            local_proofs = 0
            while gap and local_proofs < 4:
                action: Action | None = None
                if "runtime_check" in gap:
                    evidence = _evidence()
                    if evidence.get("runtime_check_after_write", 0) < 1:
                        action = Action("runtime_check", {"path": "/"}, "")
                if action is None and "probe" in gap:
                    action = Action(
                        "probe",
                        {"method": "GET", "path": "/api/omnia/actions"},
                        "",
                    )
                if action is None:
                    break
                async with trace_tool(emit, steps, action) as invocation:
                    try:
                        proof = await invocation.execute(execute)
                    except Exception as exc:
                        raise_if_terminal_cell_error(exc)
                        proof = {"ok": False, "error": "Local proof failed."}
                    local_proofs += 1
                    await _tool_step(invocation, proof, ok=bool(proof.get("ok")))
                if not proof.get("ok"):
                    break
                successful_tools[action.name] = successful_tools.get(action.name, 0) + 1
                proof_after_write.add(action.name)
                gap = await _completion_gap()
            if gap:
                return AgentResult(
                    done=False,
                    summary=gap,
                    files=written,
                    steps=steps,
                    transcript=convo,
                    stop_reason="max_steps" if reason == "max_steps" else f"{reason}_red",
                    evidence=_evidence(),
                )
            return AgentResult(
                done=True,
                summary=(
                    "Готово — генерация остановлена без дополнительных запросов к провайдеру; "
                    "текущая версия приложения проверена и работает."
                ),
                files=written,
                steps=steps,
                transcript=convo,
                stop_reason=f"{reason}_green",
                evidence=_evidence(),
            )
        return AgentResult(
            done=False,
            summary=str(final_build.get("detail") or final_build.get("error") or detail),
            files=written,
            steps=steps,
            transcript=convo,
            stop_reason=f"{reason}_red",
            evidence=_evidence(),
        )

    async def _authoring_handoff(steps: int, reason: str) -> AgentResult | None:
        if (
            not bounded_authoring or product_handoff.outstanding is not None
            or unverified_response_problem is not None
            or (edit_source_changed is not None and not edit_source_changed())
            or (source_repair and not _repair_source_changed())
            or not any(
                _is_max_product_surface(path) and content != baseline_files.get(path)
                for path, content in written.items()
            )
            or any(max_model_write_rejection(path, content) for path, content in written.items())
        ):
            return None
        current = await _current_source()
        if not current or _source_inventory_error(current) is not None:
            return None
        gap = await _completion_gap()
        if not source_check_available or (gap is not None and reason == REPEATED_GREEN_SOURCE):
            return None
        needs_repair = gap is not None and not isinstance(gap, ManagedSourceGap)
        return AgentResult(
            done=False,
            summary=str(gap) if needs_repair else "Исходники переданы на финальную проверку.",
            files=written, steps=steps, transcript=convo,
            stop_reason=SOURCE_REPAIR_HANDOFF if needs_repair else SOURCE_FINALIZATION_HANDOFF,
            needs_finalization=True,
            continuation_reason=reason, evidence=_evidence(),
        )

    async def _finish_authoring(steps: int) -> AgentResult:
        candidate = await _authoring_handoff(steps, AUTHORING_BUDGET_EXHAUSTED)
        return candidate or AgentResult(
            done=False,
            summary="Ограниченная работа с исходниками завершена; готовность не подтверждена.",
            files=written, steps=steps, transcript=convo,
            stop_reason=AUTHORING_BUDGET_EXHAUSTED, evidence=_evidence(),
        )

    retained_only = kimi_repair and not kimi_repair_paths
    async with httpx.AsyncClient() as client:
        for step in range(start_step, effective_max_steps):
            restoring = saved_frame is not None and step == start_step
            if not restoring and bounded_authoring and source_session_exhausted(
                authoring_step_offset + step, continuation, repair=source_repair or bounded_repair,
            ):
                return await _finish_authoring(step)
            if retained_only and not restoring:
                return AgentResult(
                    done=False, summary="Проверяю сохранённый черновик.",
                    files=written, steps=step, transcript=convo,
                    stop_reason="repair_receipt_reconciled", needs_finalization=True,
                )
            remaining = (
                (edit_deadline - datetime.now(UTC)).total_seconds()
                if edit_deadline is not None else None
            )
            if not restoring and remaining is not None and remaining <= 0:
                return await _finish_without_provider(
                    steps=step, reason="finalization_reserve",
                    detail="Source editing budget ended; final checks remain mandatory.",
                )
            # Other coordinated turns get periodic compiler feedback. A first
            # preview needs one clean check on the completed main flow.
            now = asyncio.get_running_loop().time()
            if not restoring and coordinated_max and not first_preview and wrote_since_build and (
                edit_source_changed is None or edit_source_changed()
            ) and (
                checkpoint_at is None or now - checkpoint_at >= 180
            ):
                async with trace_tool(emit, step, Action("build", {})) as invocation:
                    checked = await invocation.execute(execute)
                    checkpoint_at = asyncio.get_running_loop().time()
                    # A periodic check can run while the product is still being
                    # implemented; it does not spend the author's finishing turn.
                    await _remember_build_check(checked, record_candidate=False)
                    _invalidate_proofs("build")
                    if last_build_ok:
                        proof_after_write.add("build")
                        successful_tools["build"] = successful_tools.get("build", 0) + 1
                    model_detail = render_model_observation(
                        checked, max_body_chars=_MAX_TOOL_RESULT_CHARS, prefer_content=True,
                    )
                    managed_gap = _current_managed_gap()
                    if managed_gap is not None:
                        model_detail += "\n" + managed_gap
                    convo.append({
                        "role": "user", "content": "EARLY SOURCE CHECK:\n" + model_detail,
                    })
                    await _tool_step(invocation, checked, ok=last_build_ok)
                if not source_repair and product_handoff.outstanding is None:
                    repair_gap = _managed_repair_after_feedback(managed_gap)
                    if repair_gap is not None:
                        return _handoff_managed_repair(repair_gap, step)
                if edit_deadline is not None:
                    remaining = (edit_deadline - datetime.now(UTC)).total_seconds()
                    if remaining <= 0:
                        return await _finish_without_provider(
                            steps=step, reason="finalization_reserve",
                            detail=_step_detail("build", invocation.action, checked),
                        )
            if not restoring and remaining is not None and remaining <= 180:
                convo.append({"role": "user", "content": (
                    f"Editing time remaining: {int(remaining)} seconds. Complete the requested "
                    "source now, fix known errors and call done. Final production checks "
                    "have reserved time; do not start new exploration or optional features."
                )})
            active_recovery = recovery_mode
            current_source: dict[str, str] | None = None
            if active_recovery is not None and not restoring:
                current_source = await _current_source()
                if active_recovery == "inspection" and (
                    inspection_source != source_fingerprint(current_source)
                ):
                    active_recovery = None
                    inspection_history.clear()
                    inspection_focus.clear()
                    inspection_source = None
            force_max_entry_write = (
                max_runtime
                and completion_check is not None
                and _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                and _MAX_PRODUCT_ENTRY_PATH not in written
                and (
                    no_write_turns >= _MAX_PREWRITE_DISCOVERY_TURNS
                    or non_entry_writes_before_entry > 0 or active_recovery is not None
                )
            )
            repair_write_required = (
                source_repair and not _repair_source_changed()
                and no_write_turns >= _SOURCE_REPAIR_DISCOVERY_TURNS
            )
            edit_write_required = (
                edit_source_changed is not None and not edit_source_changed()
                and no_write_turns >= _EDIT_DISCOVERY_TURNS
            )
            active_path = directed_path
            directed = active_path is not None and active_path not in written
            strategies = _directed_strategies(active_path, baseline_files)
            strategy = strategies[min(no_write_turns, len(strategies) - 1)]
            text_repair = directed and strategy != "tool"
            narrow_turn = active_recovery is not None and not directed
            limited_output = is_sonnet55_model(model) and (source_repair or bounded_repair)
            call_stage = "source_repair" if limited_output or kimi_repair else (
                "build_plan"
                if step == 0
                else "verification"
                if last_build_ok is True and not wrote_since_build
                else "native_agent"
            )
            call_budget = asyncio.timeout(None if restoring else remaining)
            try:
                async with call_budget:
                    request: dict[str, Any] = dict(
                        convo=convo, system=system, model=model, stage=call_stage,
                        tools=(
                            _source_repair_tools(_remaining_repair_reads(), verify=True)
                            if kimi_repair
                            else _SOURCE_REPAIR_TOOLS_CACHED
                            if edit_write_required
                            else _source_repair_tools(_remaining_repair_reads())
                            if repair_write_required
                            else entry_tools
                            if force_max_entry_write
                            else _MAX_COORDINATOR_BASH_TOOLS_CACHED
                            if coordinated_max and allow_max_bash
                            else _MAX_COORDINATOR_TOOLS_CACHED
                            if coordinated_max
                            else _MAX_PORTABLE_TOOLS_CACHED
                            if max_runtime and allow_max_bash and portable_cell
                            else _MAX_TOOLS_WITH_BASH_CACHED
                            if max_runtime and allow_max_bash
                            else _MAX_TOOLS_CACHED
                            if max_runtime
                            else None
                        ),
                        tool_choice=(
                            {"type": "tool", "name": "edit_file"}
                            if edit_write_required and edit_tool_choice_ignored
                            else {"type": "any"} if repair_write_required or edit_write_required
                            else _MAX_ENTRY_WRITE_CHOICE if force_max_entry_write else None
                        ),
                    )
                    if coordinated_max:
                        request["tools"] = _with_product_handoff(
                            request["tools"], require_remaining=report_product_work,
                        )
                    if first_preview:
                        request["system"] += "\n\n" + FIRST_PREVIEW_GUIDANCE
                    if limited_output:
                        request["max_tokens"] = SONNET55_REPAIR_OUTPUT_TOKENS
                    if (active_recovery == "output_limit" and is_sonnet55_model(model)
                            and recovery_output_cap is not None):
                        request["max_tokens"] = recovery_output_cap
                    if restoring:
                        assert saved_frame is not None
                        request = saved_frame.request
                        # Reconcile an older paid/tool batch under its original rules.
                        active_path = request.get("directed_path")
                        directed = active_path is not None
                        narrow_turn = active_recovery is not None and not directed
                        strategies = _directed_strategies(active_path, baseline_files)
                        strategy = strategies[min(no_write_turns, len(strategies) - 1)]
                    elif active_path is not None and directed:
                        entry_exists = active_path in baseline_files
                        fields = (
                            '{"content":"complete file source"}' if not entry_exists
                            else '{"search":"exact unique original text","replace":"new text"}'
                        )
                        format_hint = (
                            "Return one fenced TSX code block containing the entire file."
                            if not entry_exists else
                            "Return two fenced code blocks: exact search text, then replacement."
                        ) if strategy in {"code", _ENTRY_MILESTONE_STRATEGY} else (
                            f"Return this JSON object: {fields}"
                        )
                        feedback = _directed_feedback(convo[-1]["content"]) if text_repair else ""
                        reply_rule = _DIRECTED_TEXT_REPLY if text_repair else _DIRECTED_TOOL_REPLY
                        selected_context = directed_request
                        if strategy == _ENTRY_MILESTONE_STRATEGY:
                            if emit:
                                await emit("agent.step", {
                                    "step": step, "action": "source_repair", "path": active_path,
                                    "human": "Разбиваю работу: сначала главный экран",
                                })
                            selected_context = directed_source_context(
                                product_task, baseline_files, active_path, entry_milestone=True,
                            )
                        request.update(
                            convo=[{"role": "user", "content": (
                                selected_context + "\n\n" + reply_rule
                                + (f"\n{format_hint}\nPrevious result: {feedback}"
                                   if text_repair else "")
                            )}],
                            system=system + "\n\n" + reply_rule,
                            tools=[] if text_repair else [
                                _directed_tool(active_path, exists=entry_exists),
                            ],
                            tool_choice={"type": "none" if text_repair else "auto"},
                            directed_path=active_path,
                        )
                    elif narrow_turn:
                        assert active_recovery is not None and current_source is not None
                        diagnostic = source_diagnostic or await _completion_gap()
                        if product_handoff.outstanding is not None:
                            diagnostic = "\n".join(filter(None, (
                                diagnostic, product_handoff.outstanding.detail,
                            )))
                        checking_only = (
                            not force_max_entry_write and not repair_write_required
                            and not edit_write_required and completion_check is not None
                            and not diagnostic and (written or prior_source_writes)
                        )
                        if force_max_entry_write:
                            objective = entry_guidance
                            if not first_preview and response_recovery.budget.since_progress >= 2:
                                objective += (
                                    " For this response, make one complete entry-file change "
                                    "consistent with the full user goals and visual plan. Continue "
                                    "the remaining screens and flows after this change; the final "
                                    "scope and design requirements remain unchanged."
                                )
                        elif checking_only:
                            objective = (
                                "The requested source is already staged. Run a current build "
                                "to verify the saved source, then hand off with done."
                            )
                        else:
                            objective = (
                                "Make one complete, small file change that advances the nearest "
                                "missing requirement or fixes the current compiler diagnostic. "
                                "Use edit_file for a unique exact snippet, or write_file for a "
                                "small new module. Continue the original task after this change."
                            )
                            if edit_source_changed is not None and not edit_source_changed():
                                objective += " " + _EDIT_SOURCE_NUDGE
                        failure = compiler_failure(diagnostic) if diagnostic else None
                        focus = [failure[0], *inspection_focus] if failure else inspection_focus
                        if active_recovery == "compiler" and failure is not None:
                            objective += f" Address the repeated compiler failure in {failure[0]}."
                        allowed = {"build", "done"} if checking_only else {
                            "write_file", "edit_file", "build", "done",
                        }
                        if repair_write_required and _remaining_repair_reads():
                            allowed.add("read_file")
                        if edit_source_changed is not None and not edit_source_changed():
                            allowed -= {"build", "done"}
                            request["tool_choice"] = {"type": "any"}
                        if not force_max_entry_write:
                            request["tools"] = _cache_toolset([
                                tool for tool in request["tools"] if tool["name"] in allowed
                            ])
                        # A single new user message is valid for every gateway adapter.
                        # Drop old tool pairs together, retaining the effects in the workspace.
                        recovery_source = (
                            {path: current_source[path] for path in kimi_repair_paths
                             if path in current_source}
                            if kimi_repair else current_source
                        )
                        convo = [{"role": "user", "content": user_content(recovery_message(
                            active_recovery, task=product_task, files=recovery_source,
                            focus=focus, objective=objective, diagnostic=diagnostic,
                        ), reference_images, native=True)}]
                        request["convo"] = convo
                        if emit:
                            await emit("agent.stalled", {"step": step, "reason": active_recovery})
                    async def invoke(
                        request: dict[str, Any] = request, *, restoring: bool = restoring,
                        cap: int | None = (
                            recovery_output_cap if active_recovery == "output_limit" else None
                        ),
                    ) -> dict[str, Any]:
                        expected = {"convo", "system", "model", "stage", "tools", "tool_choice"}
                        repair_budget = request.get("max_tokens")
                        if "max_tokens" in request:
                            allowed_repair_budgets = {SONNET55_REPAIR_OUTPUT_TOKENS}
                            if restoring:
                                # Saved requests retain the budget they were admitted with.
                                allowed_repair_budgets.add(DEFAULT_REPAIR_OUTPUT_TOKENS)
                            explicit_cap = (
                                type(repair_budget) is int
                                and 1 <= repair_budget <= _MAX_OBSERVED_OUTPUT_CAP
                                and repair_budget == cap
                            )
                            repair_profile = (
                                type(repair_budget) is int
                                and repair_budget in allowed_repair_budgets
                                and request.get("stage") == "source_repair"
                            )
                            if (
                                not (explicit_cap or repair_profile)
                                or not isinstance(request.get("model"), str)
                                or not is_sonnet55_model(request["model"])
                            ):
                                raise RecoveryContractError(
                                    "native continuation repair budget changed",
                                )
                            expected.add("max_tokens")
                        if "directed_path" in request:
                            path = request["directed_path"]
                            if (
                                not isinstance(path, str)
                                or _source_repair_read_path(path) != path
                                or (path not in baseline_files and path != _MAX_PRODUCT_ENTRY_PATH)
                            ):
                                raise RecoveryContractError("invalid directed repair target")
                            expected.add("directed_path")
                        if set(request) != expected:
                            raise RecoveryContractError("native continuation request shape changed")
                        return await _call_messages(
                            client, url, request["convo"], request["system"],
                            model=request["model"], stage=request["stage"],
                            tools=request["tools"], tool_choice=request["tool_choice"],
                            user_id=str(user_id) if user_id else None,
                            project_id=str(project_id) if project_id else None,
                            run_id=str(run_id) if run_id else None,
                            message_id=str(message_id) if message_id else None, free=free,
                            headers=messages_headers, auth_factory=messages_auth_factory,
                            edit_deadline=edit_deadline,
                            retained_only=retained_only,
                            **({"max_tokens": repair_budget} if repair_budget is not None else {}),
                        )
                    if continuation is None:
                        resp = await invoke()
                    else:
                        frame = saved_frame if restoring else _NativeLoopFrame(
                            contract=contract, step=step, convo=convo,
                            baseline_files=baseline_files,
                            written=written, repair_read_paths=sorted(repair_read_paths),
                            repair_read_attempts=sorted(repair_read_attempts),
                            repair_targeted_read_used=repair_targeted_read_used,
                            last_build_ok=last_build_ok, wrote_since_build=wrote_since_build,
                            checked_source_hash=checked_source_hash,
                            edit_tool_choice_ignored=edit_tool_choice_ignored,
                            no_write_turns=no_write_turns,
                            non_entry_writes_before_entry=non_entry_writes_before_entry,
                            infra_dead_turns=infra_dead_turns, successful_tools=successful_tools,
                            proof_after_write=sorted(proof_after_write),
                            invalidated_proofs=sorted(invalidated_proofs),
                            unverified_response_problem=unverified_response_problem,
                            response_budget=response_recovery.budget, request=request,
                            inspection_history=inspection_history,
                            inspection_focus=inspection_focus,
                            inspection_source=inspection_source, recovery_mode=active_recovery,
                            source_diagnostic=source_diagnostic,
                            compiler_signature=compiler_signature,
                            recovery_output_cap=recovery_output_cap,
                            transcript_recovery_used=transcript_recovery_used,
                            outstanding_product_work=product_handoff.outstanding,
                            handoff=product_handoff.advice,
                        )
                        assert frame is not None
                        # Defaults are for interpretation only. Replay must use
                        # the original persisted envelope byte-for-byte logically.
                        value = restored if restoring else frame.model_dump(mode="json")
                        if not restoring and source_repair:
                            from yleum_api.services.generation.recovery_pipeline import (
                                stage_native_repair_rejection,
                            )

                            stage_native_repair_rejection(
                                continuation, contract=contract, step=step,
                                key=reported_managed_rejection,
                            )
                        resp = await continuation.provider(
                            {"version": 1, "kind": "native", "value": value},
                            invoke,
                        )
                    if restoring:
                        # These values reconstruct the exact paid request; they do
                        # not establish current functional/compiler authority.
                        last_build_ok = None
                        proof_after_write.clear()
                        invalidated_proofs.update({
                            "build", "runtime_check", "probe", "verify_isolation",
                        })
                        saved_frame = None
                    recovery_mode = None
                    _validate_response_stop_reason(resp)
                    if (restoring and edit_deadline is not None
                            and datetime.now(UTC) >= edit_deadline):
                        content = resp.get("content")
                        reports = None
                        if (
                            coordinated_max and isinstance(content, list)
                            and not _incomplete_tool_response(
                                resp, content, request_history=request["convo"],
                            )
                        ):
                            reports = [
                                block["input"] for block in content
                                if isinstance(block, dict) and block.get("type") == "tool_use"
                                and block.get("name") == "done"
                            ]
                            if reports:
                                product_handoff.advice = done_advice(
                                    reports[-1], first_preview=first_preview,
                                    previous=product_handoff.advice,
                                )
                        if (reports is not None and report_product_work
                                and _offers_product_report(request["tools"])):
                            detail = _reported_product_work(reports)
                            report_missing = any(
                                not isinstance(args.get("remaining_work"), str) for args in reports
                            )
                            if detail or report_missing or resp.get("stop_reason") == "end_turn":
                                # Only read the settled declaration here. Editing
                                # tools must not run after the original deadline.
                                product_handoff.outstanding = (
                                    product_handoff.outstanding or _OutstandingProductWork(
                                        detail=detail or _REQUEST_PRODUCT_REPORT, source=None,
                                    )
                                )
                        return await _finish_without_provider(
                            steps=step, reason="finalization_reserve",
                            detail="Saved response reconciled after the original editing deadline.",
                        )
            except Exception as exc:
                raise_if_terminal_cell_error(exc)
                if isinstance(exc, NativeProviderRedrive):
                    # The exact old request had no provider effect. Move to a
                    # new logical step without applying or trusting a response.
                    saved_frame = None
                    last_build_ok = None
                    proof_after_write.clear()
                    _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    continue
                if isinstance(exc, ProviderChainExhausted) and continuation is not None:
                    log.warning("agent_native.providers_exhausted", run_id=run_id, stage=call_stage)
                    await continuation.wait(needs_input=True)
                    raise AssertionError("committed wait must leave the invocation") from None
                if isinstance(exc, TimeoutError) and call_budget.expired():
                    return await _finish_without_provider(
                        steps=step, reason="finalization_reserve",
                        detail="Editing budget exhausted during the provider call.",
                    )
                if (
                    isinstance(exc, (_NativeTranscriptRejected, NativeTranscriptRefusal))
                    and max_runtime and not transcript_recovery_used
                ):
                    transcript_recovery_used = True
                    saved_frame = None  # The confirmed no-dispatch frame needs no tool replay.
                    _record_turn_progress(False)
                    response_recovery.truncated()
                    unverified_response_problem = "native_transcript_rejected"
                    last_build_ok = None
                    _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    recovery_mode = "transcript"
                    continue
                settled_filter = (
                    isinstance(getattr(continuation, "state", None), RecoveryStateV3)
                    and isinstance(exc, LLMError) and exc.code == FILTERED_PROVIDER_OUTPUT
                    and exc.finish_reason == "content_filter"
                    and exc.provider_charge_ambiguous is False and exc.retry_safe is False
                )
                if (
                    settled_filter and allow_filtered_source_handoff and not source_repair
                    and coordinated_max and product_handoff.outstanding is None
                ):
                    return AgentResult(
                        done=False, summary="Черновик передан на финальную проверку.",
                        files=written, steps=step, transcript=convo, evidence=_evidence(),
                        stop_reason=SOURCE_FINALIZATION_HANDOFF, needs_finalization=True,
                        continuation_reason=FILTERED_PROVIDER_OUTPUT,
                    )
                # A provider failure is not a model handoff to verification.
                # Do not build/accept a starter or overwrite the primary cause
                # with a source-completion gap after failed model traffic.
                safe_reason = (
                    str(exc) if str(exc).startswith((
                        "PROVIDER_AUTH_FAILED", "PAYMENT_REQUIRED", "BILLING_UNAVAILABLE",
                        "PROVIDER_OUTPUT_INVALID", "PROVIDER_OUTPUT_FILTERED",
                        "PROVIDERS_EXHAUSTED",
                    ))
                    else "PROVIDER_UNAVAILABLE: вызов модели не завершился; повторите позже."
                )
                marker = re.match(
                    r"\A(PLATFORM_WALLET_EMPTY|provider_request_failed|"
                    r"provider_refusal_(?:access|funds|rate_limit)|"
                    r"provider_http_(?:400|401|402|403|404|413|422|429|5\d\d)):",
                    str(exc),
                )
                if marker is not None:
                    safe_reason = f"{marker.group(1)}: {failure_for_error(exc).message}"
                reason_code = safe_reason.partition(":")[0].lower()
                provider_diagnostic: dict[str, Any] | None = None
                if isinstance(exc, _NativeProviderServerError):
                    provider_diagnostic = exc.diagnostics()
                elif isinstance(exc, LLMError) and exc.code == "deadline_before_dispatch":
                    reason_code = exc.code
                    safe_reason = f"generation deadline exceeded before provider dispatch: {exc}"
                    provider_diagnostic = {
                        "tool": "provider_request", "kind": "provider_error",
                        "http_status": exc.http_status,
                        "error_origin": "gateway", "error_code": exc.code,
                        "provider_charge_ambiguous": False, "retry_safe": False,
                        "will_retry": False, "retry_decision": "stop",
                        **provider_error_context(exc),
                    }
                if str(exc).startswith("PROVIDER_TIMEOUT:"):
                    reason_code = "provider_timeout"
                    safe_reason = (
                        "PROVIDER_TIMEOUT: провайдер модели не ответил вовремя. "
                        "Автоматический повтор остановлен."
                    )
                log.warning(
                    "agent_native.provider_failed", error_type=type(exc).__name__,
                    reason_code=reason_code,
                    run_id=str(run_id) if run_id else None,
                    project_id=str(project_id) if project_id else None,
                    message_id=str(message_id) if message_id else None,
                    stage=call_stage,
                )
                if emit and provider_diagnostic is not None:
                    try:
                        await emit("agent.provider_error", provider_diagnostic)
                    except Exception as diagnostic_error:
                        # A secondary trace failure must not replace the actual
                        # provider outcome or cause another model/tool request.
                        log.warning("agent_native.provider_diagnostic_failed",
                                    error_type=type(diagnostic_error).__name__)
                return AgentResult(
                    done=False, summary=safe_reason, files=written, steps=step,
                    transcript=convo, stop_reason="provider_error", evidence=_evidence(),
                    continuation_reason=FILTERED_PROVIDER_OUTPUT if settled_filter else "",
                )

            content = resp.get("content")
            if not isinstance(content, list):
                return AgentResult(
                    done=False,
                    summary="malformed upstream (no content list)",
                    files=written,
                    steps=step + 1,
                    transcript=convo,
                    stop_reason="error",
                    evidence=_evidence(),
                )
            if (
                edit_write_required and not source_repair and not edit_tool_choice_ignored
                and _MAX_PRODUCT_ENTRY_PATH in baseline_files
            ):
                for block in content:
                    if not isinstance(block, dict) or block.get("type") != "tool_use":
                        continue
                    name = block.get("name")
                    if name in ("write_file", "edit_file"):
                        continue
                    edit_tool_choice_ignored = True
                    mismatch = {
                        "tool": (
                            name if isinstance(name, str) and name in _KNOWN_ACTIONS else "unknown"
                        ),
                        "step": step,
                        "required_mode": "existing_edit_write_only",
                    }
                    log.warning("agent_native.edit_tool_contract_mismatch", **mismatch)
                    if emit:
                        await emit("agent.tool_contract_mismatch", mismatch)
                    break
            response_problem = _incomplete_tool_response(
                resp, content, request_history=request["convo"] if max_runtime else None,
            )
            if max_runtime and response_problem == "output_limit":
                recovery_mode = "output_limit"
                if is_sonnet55_model(model):
                    observed_cap = _observed_output_cap(resp, request.get("max_tokens"))
                    if observed_cap is not None:
                        recovery_output_cap = observed_cap
            else:
                recovery_output_cap = None
            selected = None
            directed_current = baseline_files.get(active_path) if active_path is not None else None
            if directed and active_path is not None:
                if response_problem is None:
                    selected = _directed_action(
                        content, path=active_path, current=directed_current,
                        strategy=strategy,
                    )
                if selected is None:
                    if response_problem is not None:
                        response_recovery.truncated()
                        unverified_response_problem = response_problem
                        last_build_ok = None
                        _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    _record_turn_progress(False)
                    feedback = (
                        "The answer reached the output limit. Make one smaller complete change."
                        if response_problem == "output_limit" else _DIRECTED_INVALID_REPLY
                    )
                    convo.append({"role": "user", "content": feedback})
                    log.info(_DIRECTED_REPAIR_LOG, run_id=run_id, step=step, path=active_path,
                             strategy=strategy, outcome=response_problem or "unexpected_action")
                    if no_write_turns >= len(strategies):
                        return await _finish_without_provider(
                            steps=step + 1,
                            reason=(
                                "incomplete_response" if coordinated_max and response_problem
                                and response_problem != "output_limit" else "exploring"
                            ),
                            detail=f"No applicable source change for {active_path}.",
                        )
                    continue
            if response_problem:
                # Validate the entire response before executing ANY call. A valid
                # prefix of a truncated batch is not an authorized complete plan.
                # Never replay earlier successful calls or echo broken/raw JSON.
                response_recovery.truncated()
                unverified_response_problem = response_problem
                # A rejected verification/done response cannot reuse an earlier
                # green checkpoint as completion of the requested change.
                last_build_ok = None
                _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                feedback = (
                    f"Provider response rejected ({response_problem}). "
                    "No tools from this response were executed. Earlier successful "
                    "tool calls remain applied; do not repeat them. Use one small "
                    "edit_file change (path, search, replace) per response, "
                    "or split new code into small modules "
                    "with write_file. Do not rewrite the whole large page. Supply complete "
                    "JSON arguments including all required fields, then build and verify."
                )
                # A rejected response never becomes conversation history. It may
                # be empty or reasoning-only, or carry untrustworthy tool IDs.
                # Retain the last accepted turn and only send fresh feedback.
                convo.append({"role": "user", "content": [
                    {"type": "text", "text": feedback},
                ]})
                if emit:
                    await emit("agent.step", {
                        "step": step, "action": "provider_response", "ok": False,
                        "detail": feedback, "reason": response_problem,
                        "recovery_attempt": response_recovery.budget.since_progress,
                    })
                if response_recovery.budget.since_progress > 2:
                    if coordinated_max and response_problem == "output_limit":
                        return await _finish_without_provider(
                            steps=step + 1, reason="output_limit", detail=feedback,
                        )
                    return AgentResult(
                        done=False, summary="Модель повторно вернула неполные команды. "
                        "Изменения из этих ответов не выполнялись; сохранён предыдущий результат.",
                        files=written, steps=step + 1, transcript=convo,
                        stop_reason="incomplete_response" if coordinated_max else "error",
                        evidence=_evidence(),
                    )
                inspection_history.clear()
                inspection_source = None
                if edit_source_changed is not None:
                    # A completed paid response still spent an unchanged edit
                    # turn when its incomplete tool batch could not execute.
                    _record_turn_progress(False)
                    if not edit_source_changed():
                        if no_write_turns >= _EDIT_NO_PROGRESS_TURNS:
                            return await _finish_without_provider(
                                steps=step + 1, reason="exploring", detail=_EDIT_SOURCE_NUDGE,
                            )
                        if no_write_turns >= _EDIT_DISCOVERY_TURNS:
                            convo[-1]["content"].append({
                                "type": "text", "text": _EDIT_SOURCE_NUDGE,
                            })
                continue
            tool_uses = [selected] if selected is not None else [
                b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"
            ]
            recovery_tools = {tool["name"] for tool in request["tools"]} if narrow_turn else set()
            excess_recovery_writes = narrow_turn and sum(
                call.get("name") in ("write_file", "edit_file") for call in tool_uses
            ) > 1
            narration = _text_of(content)
            if not directed and (tool_uses or narration):
                # Keep meaningful turns verbatim, including signed thinking.
                # An empty assistant turn fails the gateway transcript check.
                convo.append({"role": "assistant", "content": content})
                if emit and narration:
                    await emit("agent.text", {"step": step, "text": narration})
            if not tool_uses:
                inspection_history.clear()
                inspection_source = None
                _done = resp.get("stop_reason") == "end_turn"
                # Prose is not proof. Keep the turn inside the same hard budget
                # until a real clean build exists; never ship a broken app because
                # the model happened to finish speaking.
                gap = await _completion_gap() if _done and (
                    last_build_ok is True or edit_source_changed is not None
                ) else None
                if _done and report_product_work:
                    if product_handoff.outstanding is None:
                        product_handoff.outstanding = _OutstandingProductWork(
                            detail=_REQUEST_PRODUCT_REPORT, source=None,
                        )
                    gap = gap or product_handoff.outstanding.detail
                if _done and last_build_ok is True and not wrote_since_build and not gap:
                    return AgentResult(
                        done=True,
                        summary=narration or "Готово — приложение собрано и проверено.",
                        files=written,
                        steps=step + 1,
                        transcript=convo,
                        stop_reason="done_green",
                        evidence=_evidence(),
                    )
                _record_turn_progress(False)
                if source_repair and edit_source_changed is None:
                    if not _repair_source_changed():
                        gap = _SOURCE_REPAIR_NUDGE
                        if no_write_turns >= _SOURCE_REPAIR_DISCOVERY_TURNS and emit:
                            await emit("agent.stalled", {"step": step, "reason": "source_repair"})
                convo.append(
                    {
                        "role": "user",
                        "content": (
                            (gap + " " if gap else "")
                            + "Перед завершением обязательно вызови build. Если он красный — "
                            "почини ошибки; если чистый — устрани остаток acceptance contract "
                            "и вызови done."
                        ),
                    }
                )
                if _done and product_handoff.outstanding is None:
                    managed_gap = (
                        gap if source_repair and isinstance(gap, ManagedSourceGap)
                        else _current_managed_gap()
                    )
                    if managed_gap is not None:
                        repair_gap = _managed_repair_after_feedback(managed_gap)
                        if repair_gap is not None:
                            return _handoff_managed_repair(repair_gap, step + 1)
                if edit_source_changed is not None and not edit_source_changed():
                    if no_write_turns >= _EDIT_NO_PROGRESS_TURNS:
                        return await _finish_without_provider(
                            steps=step + 1, reason="exploring", detail=_EDIT_SOURCE_NUDGE,
                        )
                if (
                    source_repair and not _repair_source_changed()
                    and no_write_turns >= _SOURCE_REPAIR_NO_PROGRESS_TURNS
                ):
                    return await _finish_without_provider(
                        steps=step + 1, reason="exploring", detail=_SOURCE_REPAIR_NUDGE,
                    )
                if no_write_turns >= _NO_WRITE_ABORT_AT:
                    return await _finish_exploration(steps=step + 1)
                continue

            batch = PureCheckBatch(pure_check)
            results: list[dict[str, Any]] = []
            done_summary: str | None = None
            pending_done: list[tuple[dict[str, Any], dict[str, Any]]] = []
            product_progress_this_turn = False
            inspection_actions: list[Action] = []
            checked_build_this_turn = False
            repeated_green_source = False
            ops_this_turn = 0  # executed (non-done) tool ops this turn
            infra_this_turn = 0  # of those, how many died on infra
            for tu in tool_uses:
                name = tu.get("name", "")
                tu_id = tu.get("id", "")
                if name == "done":
                    if coordinated_max:
                        product_handoff.advice = done_advice(
                            tu["input"], first_preview=first_preview,
                            previous=product_handoff.advice,
                        )
                    # Later tools in this response can mutate source or invalidate
                    # proof. Evaluate every done request only after the whole batch.
                    done_result = {
                        "type": "tool_result", "tool_use_id": tu_id, "content": "done",
                    }
                    results.append(done_result)
                    pending_done.append((tu["input"], done_result))
                    continue

                action = _tool_use_to_action(tu, portable_cell=portable_cell)
                _max_contract_active = max_runtime and completion_check is not None
                _max_entry_missing = (
                    _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                    and _MAX_PRODUCT_ENTRY_PATH not in written
                )
                _max_prewrite_locked = (
                    _max_contract_active
                    and _max_entry_missing
                    and (no_write_turns >= _MAX_PREWRITE_DISCOVERY_TURNS or narrow_turn)
                )
                _max_entry_required = (
                    _max_contract_active
                    and _max_entry_missing
                    and (_max_prewrite_locked or non_entry_writes_before_entry > 0)
                )
                async with trace_tool(emit, step, action) as invocation:
                    obs: dict[str, Any]
                    action_executed = False
                    if name not in _KNOWN_ACTIONS:
                        invocation.skip("invalid_tool")
                        obs = {"ok": False, "error": "Unknown tool requested."}
                    elif edit_source_changed is not None and not edit_source_changed() and (
                        name in {"build", "runtime_check", "probe", "verify_isolation"}
                        or (edit_write_required and name not in {"write_file", "edit_file"})
                    ):
                        invocation.skip("source_change_required")
                        obs = {"ok": False, "error": _EDIT_SOURCE_NUDGE}
                    elif repair_write_required and not _repair_source_changed() and not (
                        (
                            name in {"write_file", "edit_file"}
                            and _is_source_repair_path(action.path)
                        )
                        or (
                            name == "read_file"
                            and _source_repair_read_path(action.path) in _remaining_repair_reads()
                        )
                    ):
                        invocation.skip("source_repair_required")
                        obs = {"ok": False, "error": _SOURCE_REPAIR_NUDGE}
                    elif excess_recovery_writes:
                        invocation.skip("recovery_contract")
                        obs = {"ok": False, "error": "Apply one complete file change at a time."}
                    elif narrow_turn and name not in recovery_tools:
                        invocation.skip("recovery_contract")
                        obs = {
                            "ok": False, "error": "Select one of the offered recovery operations.",
                        }
                    elif coordinated_max and name == "runtime_check":
                        invocation.skip("verification_deferred")
                        obs = {"ok": False, "error": MAX_COORDINATOR_HANDOFF}
                    elif _max_entry_required and not (
                        name in {"write_file", "edit_file"}
                        and _normalize_agent_path(action.path) == _MAX_PRODUCT_ENTRY_PATH
                    ):
                        discovery_paused = (
                            _max_prewrite_locked and non_entry_writes_before_entry == 0
                        )
                        invocation.skip(
                            "discovery_pause" if discovery_paused else "source_change_required",
                        )
                        obs = {
                            "ok": False,
                            "error": (
                                discovery_feedback if discovery_paused else entry_feedback
                            ),
                        }
                    else:
                        if source_repair and name == "read_file":
                            # Count equivalent spellings without weakening the locked schema.
                            read_path = _source_repair_read_path(
                                posixpath.normpath(action.path.replace("\\", "/")),
                            )
                            if read_path is not None:
                                repair_read_attempts.add(read_path)
                            if repair_write_required and not _repair_source_changed():
                                repair_targeted_read_used = True
                        if name in {"build", "runtime_check", "probe", "verify_isolation"}:
                            _invalidate_proofs(name)
                        try:
                            action_executed = True

                            async def execute_batch(
                                current: Action = action, checks: PureCheckBatch = batch,
                                verify_source: bool = directed,
                                expected_source: str | None = directed_current,
                                attempt: ToolInvocation = invocation,
                            ) -> dict[str, Any]:
                                if verify_source and snapshot_files is not None:
                                    before = await snapshot_files()
                                    if before.get(current.path) != expected_source and not (
                                        continuation is not None
                                        and await is_reconciling_source_write(
                                            continuation, name=current.name, args=current.args,
                                        )
                                    ):
                                        attempt.skip("context_mismatch")
                                        return {"ok": False, "error": "Selected source changed."}
                                result, cached = await checks.execute(
                                    current, lambda _: attempt.execute(execute),
                                )
                                if cached:
                                    attempt.skip("cached_result")
                                if (
                                    verify_source and snapshot_files is not None
                                    and result.get("ok")
                                ):
                                    actual = (await snapshot_files()).get(current.path)
                                    expected = current.args.get("content")
                                    if expected_source is not None:
                                        expected = expected_source.replace(
                                            current.args["search"], current.args["replace"], 1,
                                        )
                                    if actual != expected:
                                        attempt.fail_context()
                                        return {
                                            "ok": False, "error": "Selected write was not applied.",
                                        }
                                return result

                            tool = getattr(continuation, "tool", None)
                            if tool is None:
                                obs = await execute_batch()
                            else:
                                obs = await tool(tu_id, action, execute_batch)
                                invocation.finish_continuation(obs)
                        except Exception as exc:  # keep nonterminal tool failures in the batch
                            invocation.record_error(exc)
                            raise_if_terminal_cell_error(exc)
                            obs = {"ok": False, "error": "Tool execution failed."}
                    if not action_executed:
                        batch.clear()
                    if action_executed and (
                        name in {"write_file", "edit_file", "delete_file"} or obs.get("files")
                        or obs.get("environment_mutated") is True
                        or (name == "bash" and obs.get("environment_mutated") is not False)
                    ):
                        product_handoff.advice = None
                    if obs.get("environment_mutated"):
                        _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                        wrote_since_build = True
                        last_build_ok = None
                    await _tool_step(invocation, obs, ok=bool(obs.get("ok", True)))

                ops_this_turn += 1
                if obs.get("infra_dead"):
                    infra_this_turn += 1
                if name in ("write_file", "edit_file") and obs.get("ok"):
                    normalized_path = _normalize_agent_path(action.path)
                    tracked_path = normalized_path if _max_contract_active else action.path
                    previous_content = written.get(
                        tracked_path,
                        baseline_files.get(tracked_path),
                    )
                    next_content: str | None = None
                    if name == "write_file":
                        next_content = action.args.get("content", "")
                    elif isinstance(obs.get("content"), str):
                        # executor returns the post-edit content (mirrors the
                        # text loop's tracking at agent_builder.py) — closes the
                        # gap where edit_file never dirtied the done fact-gate.
                        next_content = obs["content"]
                    if next_content is not None:
                        written[tracked_path] = next_content
                    wrote_since_build = True
                    _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    content_changed = next_content is None or next_content != previous_content
                    if _max_contract_active:
                        if (
                            _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                            and _MAX_PRODUCT_ENTRY_PATH not in written
                            and normalized_path != _MAX_PRODUCT_ENTRY_PATH
                        ):
                            non_entry_writes_before_entry += 1
                        if content_changed and _is_max_product_surface(normalized_path):
                            product_progress_this_turn = True
                    elif content_changed:
                        product_progress_this_turn = True
                if isinstance(obs.get("files"), dict) and obs.get("files"):
                    _invalidate_proofs("build", "runtime_check", "probe", "verify_isolation")
                    wrote_since_build = True
                    _shell_changed = False
                    for _raw_path, _raw_content in obs["files"].items():
                        if not isinstance(_raw_path, str) or not isinstance(_raw_content, str):
                            continue
                        normalized_path = _normalize_agent_path(_raw_path)
                        tracked_path = normalized_path
                        previous_content = written.get(
                            tracked_path,
                            baseline_files.get(tracked_path),
                        )
                        written[tracked_path] = _raw_content
                        content_changed = previous_content != _raw_content
                        _shell_changed = _shell_changed or content_changed
                        if _max_contract_active:
                            if (
                                _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                                and _MAX_PRODUCT_ENTRY_PATH not in written
                                and normalized_path != _MAX_PRODUCT_ENTRY_PATH
                            ):
                                non_entry_writes_before_entry += 1
                            if content_changed and _is_max_product_surface(normalized_path):
                                product_progress_this_turn = True
                        elif content_changed:
                            product_progress_this_turn = True
                    if (
                        not product_progress_this_turn
                        and _shell_changed
                        and not _max_contract_active
                    ):
                        product_progress_this_turn = True
                elif name == "build":
                    repeated_green_source = await _remember_build_check(obs)
                    checked_build_this_turn = True
                if obs.get("ok"):
                    successful_tools[name] = successful_tools.get(name, 0) + 1
                    if name in {"build", "runtime_check", "probe", "verify_isolation"}:
                        proof_after_write.add(name)
                _tr = _obs_to_tool_result(tu_id, obs)
                if name == "build" and not obs.get("ok"):
                    _hint = _build_error_hint(str(_tr.get("content") or ""))
                    if _hint:
                        _tr["content"] = str(_tr["content"]) + _hint
                results.append(_tr)
                if action_executed and (name in INSPECTION_TOOLS or (
                    name == "build" and not obs.get("ok") and not obs.get("environment_mutated")
                )):
                    inspection_actions.append(action)

            if max_runtime:
                if (
                    not narrow_turn and len(inspection_actions) == len(tool_uses)
                    and not infra_this_turn
                ):
                    source = source_fingerprint(await _current_source())
                    if inspection_source != source:
                        inspection_history.clear()
                        inspection_focus.clear()
                        inspection_source = source
                    signature = inspection_signature(
                        inspection_actions, [str(result["content"]) for result in results],
                    )
                    inspection_history = [*inspection_history[-3:], signature]
                    inspection_focus = list(dict.fromkeys([
                        path for action in reversed(inspection_actions)
                        if (path := _source_repair_read_path(action.path)) is not None
                    ] + inspection_focus))[:4]
                    if repeated_inspection(inspection_history):
                        recovery_mode = "inspection"
                else:
                    # Keep a narrowed existing edit on writes until it makes a
                    # change or reaches its original no-progress boundary.
                    if (narrow_turn and active_recovery == "inspection"
                            and edit_source_changed is not None and not edit_source_changed()):
                        recovery_mode = "inspection"
                    else:
                        inspection_history.clear()
                        inspection_focus.clear()
                        inspection_source = None

            current_managed_gap = _current_managed_gap()
            checked_repair_completion = False
            if pending_done:
                # A retained provider request still uses the schema it was sent with.
                requested_report = product_handoff.outstanding is not None or (
                    report_product_work and _offers_product_report(request["tools"])
                )
                detail = (
                    _reported_product_work(args for args, _ in pending_done)
                    if requested_report else ""
                )
                product_feedback = ""
                if detail:
                    previous_work = product_handoff.outstanding
                    product_handoff.outstanding = _OutstandingProductWork(
                        detail=detail, source=await _product_source_fingerprint(),
                    )
                    product_feedback = (
                        "Continue in the current workspace with the saved source. Implement "
                        "the following missing behavior from the original request:\n" + detail
                        + "\nRun build after the change, then update remaining_work."
                    )
                    if emit and (previous_work is None or previous_work.detail != detail):
                        await emit("agent.step", {
                            "step": step, "action": "complete_product_work", "path": "",
                            "human": "Дорабатываю функции приложения", "ok": None,
                        })
                elif requested_report and any(
                    not isinstance(args.get("remaining_work"), str) for args, _ in pending_done
                ):
                    product_handoff.outstanding = (
                        product_handoff.outstanding or _OutstandingProductWork(
                            detail=_REQUEST_PRODUCT_REPORT, source=None,
                        )
                    )
                    product_feedback = _REQUEST_PRODUCT_REPORT
                elif (outstanding := product_handoff.outstanding) is not None and (
                    outstanding.source is not None
                    and outstanding.source == await _product_source_fingerprint()
                ):
                    product_feedback = (
                        "Implement the reported work in source before closing it:\n"
                        + outstanding.detail
                    )

                if product_feedback:
                    done_gap = product_feedback
                elif edit_source_changed is not None and not edit_source_changed():
                    done_gap = _EDIT_SOURCE_NUDGE
                elif wrote_since_build or last_build_ok is not True:
                    done_gap = (
                        "run the `build` tool and make it CLEAN (fix any errors) "
                        "before calling done."
                    )
                else:
                    done_gap = await _completion_gap() or ""
                    checked_repair_completion = source_repair
                    if source_repair and isinstance(done_gap, ManagedSourceGap):
                        current_managed_gap = done_gap
                for args, done_result in pending_done:
                    if done_gap:
                        done_result.update(is_error=True, content="Not done yet: " + done_gap)
                        async with trace_tool(emit, step, Action("done", {})) as invocation:
                            invocation.skip("done_blocked")
                    else:
                        done_summary = str(args.get("summary", ""))
                if done_summary is not None:
                    product_handoff.outstanding = None

            # In source repair, a quick build does not run the managed source
            # contract. Only a fresh completion check can replace its rejection.
            if not wrote_since_build and (
                checked_repair_completion
                or (not source_repair and (
                    checked_build_this_turn or (pending_done and current_managed_gap is not None)
                ))
            ):
                if current_managed_gap is not None and not pending_done:
                    results.append({"type": "text", "text": str(current_managed_gap)})
                if product_handoff.outstanding is None:
                    repair_gap = _managed_repair_after_feedback(current_managed_gap)
                    if repair_gap is not None:
                        convo.append({"role": "user", "content": results})
                        return _handoff_managed_repair(repair_gap, step + 1)

            if (
                max_runtime
                and completion_check is not None
                and _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                and _MAX_PRODUCT_ENTRY_PATH not in written
                and non_entry_writes_before_entry > 0
                and entry_feedback not in str(results)
            ):
                results.append({"type": "text", "text": entry_feedback})

            if done_summary is not None:
                if emit:
                    await emit("agent.done", {"step": step, "files": len(written)})
                return AgentResult(
                    done=True,
                    summary=done_summary,
                    files=written,
                    steps=step + 1,
                    transcript=convo,
                    stop_reason="done",
                    evidence=_evidence(),
                    handoff=product_handoff.advice,
                )
            # Infra circuit breaker: a turn where EVERY executed op died on
            # infra means the container/orchestrator is gone — the model can't
            # fix that. Abort after a few such turns instead of grinding the
            # whole step budget against a corpse (2026-07-08 incident).
            if ops_this_turn and infra_this_turn == ops_this_turn:
                infra_dead_turns += 1
            else:
                infra_dead_turns = 0
            # EXPLORE-STALL guard (parity with run_agent_build): too many turns
            # with no successful write means the model is exploring, not
            # building. The nudge rides in the SAME user message as the
            # tool_results (roles must alternate; tool_result blocks must come
            # first), then abort as "exploring" — messages.py's honest-result
            # branches (looped-but-serves / edit-no-op) already consume it.
            _record_turn_progress(product_progress_this_turn)
            if edit_source_changed is not None and not edit_source_changed():
                if no_write_turns >= _EDIT_DISCOVERY_TURNS:
                    results.append({"type": "text", "text": _EDIT_SOURCE_NUDGE})
                if no_write_turns >= _EDIT_NO_PROGRESS_TURNS:
                    convo.append({"role": "user", "content": results})
                    return await _finish_without_provider(
                        steps=step + 1, reason="exploring", detail=_EDIT_SOURCE_NUDGE,
                    )
            if no_write_turns:
                if (
                    source_repair and not _repair_source_changed()
                    and no_write_turns >= _SOURCE_REPAIR_DISCOVERY_TURNS
                ):
                    results.append({"type": "text", "text": _SOURCE_REPAIR_NUDGE})
                    if emit:
                        await emit("agent.stalled", {"step": step, "reason": "source_repair"})
                elif _NO_WRITE_NUDGE_AT <= no_write_turns < _NO_WRITE_ABORT_AT:
                    max_entry_write_required = (
                        max_runtime
                        and completion_check is not None
                        and _MAX_PRODUCT_ENTRY_PATH not in baseline_files
                        and _MAX_PRODUCT_ENTRY_PATH not in written
                        and no_write_turns >= _MAX_PREWRITE_DISCOVERY_TURNS
                    )
                    results.append(
                        {
                            "type": "text",
                            "text": (
                                discovery_feedback
                                if max_entry_write_required
                                else (
                                    MAX_COORDINATOR_HANDOFF
                                    if coordinated_max
                                    else _MAX_DONE_WHEN_GREEN_NUDGE
                                    if max_runtime
                                    else _DONE_WHEN_GREEN_NUDGE
                                )
                                if last_build_ok is True and not wrote_since_build
                                else _EXPLORE_STALL_NUDGE
                            ),
                        }
                    )
                    if emit:
                        await emit("agent.stalled", {"step": step})
            if directed:
                source_changed = active_path is not None and active_path in written
                log.info(_DIRECTED_REPAIR_LOG, run_id=run_id, step=step, path=active_path,
                         strategy=strategy, outcome="applied" if source_changed else "unchanged")
                if source_changed:
                    checkpoint_at = None  # Verify this correction before the next model step.
                detail = (
                    f"Server applied the change to {active_path}; verify the saved source."
                    if source_changed else str(results[0]["content"])
                )
                if source_changed and strategy == _ENTRY_MILESTONE_STRATEGY:
                    detail += (
                        " The first screen is only one milestone. Continue the remaining "
                        "features in the original request, one complete change at a time."
                    )
                results = [{"type": "text", "text": detail}]
            convo.append({"role": "user", "content": results})
            if repeated_green_source and not wrote_since_build and bounded_authoring:
                candidate = await _authoring_handoff(step + 1, REPEATED_GREEN_SOURCE)
                if candidate is not None:
                    return candidate
            if (
                directed and active_path is not None and active_path not in written
                and no_write_turns >= len(strategies)
                and infra_dead_turns < _INFRA_DEAD_ABORT_AT
            ):
                return await _finish_without_provider(
                    steps=step + 1, reason="exploring",
                    detail=f"No applicable source change for {active_path}.",
                )
            if (
                not directed and source_repair and not _repair_source_changed()
                and no_write_turns >= _SOURCE_REPAIR_NO_PROGRESS_TURNS
            ):
                return await _finish_without_provider(
                    steps=step + 1, reason="exploring", detail=_SOURCE_REPAIR_NUDGE,
                )
            if infra_dead_turns >= _INFRA_DEAD_ABORT_AT:
                log.warning("agent_native.infra_dead_abort", step=step)
                return AgentResult(
                    done=False,
                    summary="container/orchestrator unreachable — build aborted",
                    files=written,
                    steps=step + 1,
                    transcript=convo,
                    stop_reason="infra_error",
                    evidence=_evidence(),
                )
            if no_write_turns >= _NO_WRITE_ABORT_AT:
                return await _finish_exploration(steps=step + 1)

    if bounded_authoring:
        return await _finish_authoring(effective_max_steps)
    # Hard stop means no more provider calls. A local build decides whether the
    # tree can ship; otherwise the caller restores the last green snapshot.
    return await _finish_without_provider(
        steps=effective_max_steps,
        reason="max_steps",
        detail="build failed",
    )


NativeSegmentRunner = Callable[
    [
        str,
        _CompletionCheck | None,
        Mapping[str, str],
    ],
    Awaitable[AgentResult],
]

_CONTINUATION_TERMINAL_REASONS = frozenset(
    {"error", "infra_error", "provider_error", "provider_stopped_red", "finalization_reserve",
     "managed_source_contract_unresolved", "output_limit", "incomplete_response",
     AUTHORING_BUDGET_EXHAUSTED}
)


def _merge_segment_evidence(
    previous: Mapping[str, int],
    current: Mapping[str, int],
    *,
    wrote_files: bool,
) -> dict[str, int]:
    # A source write invalidates every earlier "*_after_write" proof. Native
    # segments expose proof relative to their own latest write, so only the new
    # segment may certify the resulting tree. A proof-only continuation can
    # safely add its evidence to the unchanged tree.
    if wrote_files:
        return dict(current)
    merged = dict(previous)
    for name, count in current.items():
        # Explicit zero is a proof tombstone, not an absent observation.
        merged[name] = count if name.endswith("_after_write") else max(merged.get(name, 0), count)
    return merged


def _cumulative_completion_check(
    completion_check: _CompletionCheck | None,
    baseline_files: Mapping[str, str],
    baseline_evidence: Mapping[str, int],
) -> _CompletionCheck:
    def check(
        written: Mapping[str, str],
        evidence: Mapping[str, int],
    ) -> _CompletionVerdict:
        if completion_check is None:
            return None
        effective_files = {**baseline_files, **written}
        effective_evidence = _merge_segment_evidence(
            baseline_evidence,
            evidence,
            wrote_files=bool(written),
        )
        return completion_check(effective_files, effective_evidence)

    return check


async def _run_native_segments(
    *,
    task: str,
    completion_check: _CompletionCheck | None,
    max_segments: int | None,
    run_segment: NativeSegmentRunner,
    initial_files: Mapping[str, str] | None = None,
    snapshot_files: Callable[[], Awaitable[dict[str, str]]] | None = None,
    edit_deadline: datetime | None = None,
    continuation: ExecutionDriver | None = None,
    bounded_authoring: bool = False,
) -> AgentResult:
    """Continue one native build without creating another run or workspace.

    Each provider segment gets a fresh transcript window, while the files and
    fact-gate evidence remain cumulative. Continuation is allowed only after
    observable file/proof progress; infrastructure failures and a whole
    no-progress segment stop immediately. ``max_segments`` is a runaway
    backstop, not a success condition.
    """

    if max_segments is None and (
        edit_deadline is None or edit_deadline.utcoffset() is None or snapshot_files is None
    ):
        raise ValueError("Progressive continuation requires an aware deadline and source snapshot")
    segment_limit = max(1, int(max_segments)) if max_segments is not None else None
    contract = hashlib.sha256(json.dumps({
        "task": task, "max_segments": max_segments,
        "edit_deadline": contract_deadline(continuation, edit_deadline),
    }, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest() if continuation else ""
    raw = continuation.context.get("native_outer") if continuation is not None else None
    restored = _NativeOuterFrame.model_validate(raw) if raw is not None else None
    if restored is not None and (restored.contract != contract or restored.segment < 1
                                or (segment_limit is not None
                                    and restored.segment > segment_limit)):
        raise RecoveryContractError("native outer continuation contract changed")
    novelty = None
    observed_source = dict(initial_files or {})
    if segment_limit is None and restored is None:
        assert snapshot_files is not None and edit_deadline is not None
        if datetime.now(UTC) < edit_deadline:
            async with asyncio.timeout((edit_deadline - datetime.now(UTC)).total_seconds()):
                observed_source = await snapshot_files()
            novelty = SourceNoveltyTracker(observed_source)
    cumulative_files: dict[str, str] = {}
    cumulative_evidence: dict[str, int] = {}
    cumulative_transcript: list[dict[str, str]] = []
    total_steps = 0
    segment_task = task
    last_result: AgentResult | None = None

    start_segment = 1
    if restored is not None:
        start_segment, total_steps = restored.segment, restored.total_steps
        cumulative_files = restored.cumulative_files
        cumulative_transcript = restored.cumulative_transcript
        cumulative_evidence = {
            key: 0 if key.endswith("_after_write") else value
            for key, value in restored.cumulative_evidence.items()
        }
        segment_task, observed_source = restored.segment_task, restored.observed_source
        if segment_limit is None:
            if restored.source_history is None:
                raise RecoveryContractError("native continuation source history is unavailable")
            novelty = SourceNoveltyTracker.from_source_history(tuple(restored.source_history))

    for segment in segment_numbers(start_segment):
        files_before = dict(cumulative_files)
        effective_files_before = {**(initial_files or {}), **files_before}
        evidence_before = dict(cumulative_evidence)

        segment_completion_check = (
            _cumulative_completion_check(
                completion_check,
                effective_files_before,
                evidence_before,
            )
            if completion_check is not None
            else None
        )

        if (
            segment_limit is None and segment > 1 and restored is None
            and edit_deadline is not None
            and datetime.now(UTC) >= edit_deadline
        ):
            if last_result is not None and last_result.stop_reason == _PRODUCT_WORK_REMAINING:
                return last_result
            return AgentResult(
                done=False, summary="Source deadline reached", files=cumulative_files,
                steps=total_steps, transcript=cumulative_transcript,
                stop_reason="finalization_reserve", segments=segment - 1,
            )
        if continuation is not None:
            continuation.context = {**continuation.context, "native_outer": _NativeOuterFrame(
                contract=contract, segment=segment, total_steps=total_steps,
                cumulative_files=cumulative_files, cumulative_evidence=cumulative_evidence,
                cumulative_transcript=cumulative_transcript, segment_task=segment_task,
                observed_source=observed_source,
                source_history=list(novelty.source_history()) if novelty is not None else None,
            ).model_dump(mode="json")}
        result = await run_segment(
            segment_task, segment_completion_check,
            observed_source if novelty is not None else effective_files_before
        )
        restored = None  # Only the saved segment may reconcile beyond the source deadline.
        total_steps += result.steps
        cumulative_transcript.extend(result.transcript)
        wrote_files = bool(result.files)
        cumulative_files.update(result.files)
        cumulative_evidence = _merge_segment_evidence(
            cumulative_evidence,
            result.evidence,
            wrote_files=wrote_files,
        )

        combined = AgentResult(
            done=result.done,
            summary=result.summary,
            files=dict(cumulative_files),
            steps=total_steps,
            transcript=list(cumulative_transcript),
            stop_reason=result.stop_reason,
            evidence=dict(cumulative_evidence),
            segments=segment,
            needs_finalization=result.needs_finalization,
            proof_checkpoint=result.proof_checkpoint,
            continuation_reason=result.continuation_reason,
            handoff=result.handoff,
        )
        last_result = combined
        budget_boundary = segment_limit is None and result.stop_reason in {
            "max_steps", "max_steps_green", "max_steps_red",
        }
        if budget_boundary:
            combined.done = combined.needs_finalization = False
            combined.proof_checkpoint = None
            combined.stop_reason = "max_steps"
        if (
            ((result.done or result.needs_finalization) and not budget_boundary)
            or segment_limit == 1 or bounded_authoring
        ):
            return combined
        if result.stop_reason in _CONTINUATION_TERMINAL_REASONS:
            return combined

        file_progress = {**(initial_files or {}), **cumulative_files} != effective_files_before
        # Read/shell counters are observations, not new readiness proof. Repeated
        # successful exploration must not authorize another paid segment.
        evidence_progress = any(
            cumulative_evidence.get(f"{name}_after_write", 0) > 0
            and evidence_before.get(f"{name}_after_write", 0) <= 0
            for name in ("build", "runtime_check", "probe", "verify_isolation")
        )
        if novelty is not None:
            assert snapshot_files is not None and edit_deadline is not None
            remaining = (edit_deadline - datetime.now(UTC)).total_seconds()
            if remaining <= 0:
                if combined.stop_reason != _PRODUCT_WORK_REMAINING:
                    combined.stop_reason = "finalization_reserve"
                return combined
            try:
                async with asyncio.timeout(remaining):
                    observed_source = await snapshot_files()
            except TimeoutError:
                if combined.stop_reason == _PRODUCT_WORK_REMAINING:
                    return combined
                raise
            file_progress = novelty.observe(observed_source)
            evidence_progress = False  # Counters are not validated server proof receipts.
        if not file_progress and not evidence_progress:
            if combined.stop_reason == _PRODUCT_WORK_REMAINING:
                return combined
            combined.summary = (
                "Автономная генерация остановлена: целый сегмент не изменил "
                "продукт и не добавил проверяемых доказательств готовности."
            )
            combined.stop_reason = "no_progress"
            return combined
        if segment == segment_limit:
            if combined.stop_reason == _PRODUCT_WORK_REMAINING:
                return combined
            combined.summary = (
                f"{result.summary}\n\nДостигнут защитный предел автономного продолжения "
                f"({segment_limit} сегм.)."
            ).strip()
            combined.stop_reason = "max_segments"
            return combined

        segment_task = (
            "Continue the autonomous build in the same GenerationRun and the same "
            "Project Cell. All files from the previous segment are preserved. Inspect "
            "the live tree, finish the remaining source/product gap, and call done "
            "when the implementation is complete. Deterministic final proof is reserved. "
            "Do not restart, scaffold over, or duplicate the project.\n\n"
            f"Original request:\n{task}\n\n"
            f"Previous segment stopped as {result.stop_reason}:\n{result.summary}"
        )
        # Give the outer cancellation watcher a deterministic boundary before
        # another provider request starts.
        await asyncio.sleep(0)

    assert last_result is not None  # segment_limit is always >= 1
    return last_result


async def run_native_build(
    *,
    model: str = _MODEL,
    system: str,
    task: str,
    reference_images: list[dict[str, Any]] | None = None,
    execute: Callable[[Action], Awaitable[dict[str, Any]]],
    user_id: Any = None,
    project_id: Any = None,
    run_id: Any = None,
    message_id: Any = None,
    free: bool = False,
    emit: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None,
    completion_check: _CompletionCheck | None = None,
    max_steps: int = 24,
    max_segments: int | None = 1,
    allow_max_bash: bool = False,
    portable_cell: bool = False,
    coordinator_handoff: bool | None = None,
    messages_url: str | None = None,
    messages_headers: Mapping[str, str] | None = None,
    messages_auth_factory: NativeMessagesAuthFactory | None = None,
    initial_files: Mapping[str, str] | None = None,
    snapshot_files: Callable[[], Awaitable[dict[str, str]]] | None = None,
    edit_deadline: datetime | None = None,
    source_repair: bool = False,
    bounded_repair: bool = False,
    kimi_repair: bool = False,
    kimi_repair_paths: tuple[str, ...] = (),
    edit_source_changed: Callable[[], bool] | None = None,
    response_recovery: ResponseRecovery | None = None,
    take_verified_progress: ProgressReader | None = None,
    pure_check: PureCheckReader | None = None,
    recovery: RecoveryObserver | None = None,
    recovery_binding: RecoveryBindingReader | None = None,
    continuation: ExecutionDriver | None = None,
    directed_path: str | None = None,
    allow_filtered_source_handoff: bool = False,
    first_preview: bool = False,
    bounded_authoring: bool = False,
) -> AgentResult:
    """Run one native generation, optionally continuing inside the same run."""
    response_recovery = response_recovery or ResponseRecovery()
    execute = shadow_recovery_executor(
        execute, recovery=recovery, recovery_binding=recovery_binding,
    )
    prior_source_writes = False
    authoring_steps = 0
    prior_managed_rejection: str | None = None
    product_handoff = _ProductHandoff()

    async def run_segment(
        segment_task: str,
        segment_check: _CompletionCheck | None,
        initial_files: Mapping[str, str],
    ) -> AgentResult:
        nonlocal prior_source_writes, prior_managed_rejection, authoring_steps
        outer = continuation.context.get("native_outer") if continuation is not None else None
        authoring_steps = max(
            authoring_steps, int(outer.get("total_steps", 0)) if isinstance(outer, dict) else 0,
        )
        first_segment = not isinstance(outer, dict) or outer.get("segment") == 1
        result = await _run_native_segment(
            model=model,
            system=system,
            task=segment_task,
            reference_images=reference_images,
            execute=execute,
            user_id=user_id,
            project_id=project_id,
            run_id=run_id,
            message_id=message_id,
            free=free,
            emit=emit,
            completion_check=segment_check,
            max_steps=max_steps,
            allow_max_bash=allow_max_bash,
            portable_cell=portable_cell,
            coordinator_handoff=coordinator_handoff,
            messages_url=messages_url,
            messages_headers=messages_headers,
            messages_auth_factory=messages_auth_factory,
            initial_files=initial_files,
            edit_deadline=edit_deadline,
            source_repair=source_repair,
            bounded_repair=bounded_repair,
            kimi_repair=kimi_repair,
            kimi_repair_paths=kimi_repair_paths,
            edit_source_changed=edit_source_changed,
            response_recovery=response_recovery, take_verified_progress=take_verified_progress,
            pure_check=pure_check, continuation=continuation,
            prior_source_writes=prior_source_writes,
            prior_managed_rejection=prior_managed_rejection,
            directed_path=(
                directed_path if first_segment and not prior_source_writes else None
            ),
            snapshot_files=snapshot_files,
            allow_filtered_source_handoff=allow_filtered_source_handoff,
            product_handoff=product_handoff,
            first_preview=first_preview,
            bounded_authoring=bounded_authoring,
            authoring_step_offset=authoring_steps,
        )
        authoring_steps += result.steps
        if (
            product_handoff.outstanding is not None
            and result.stop_reason in {"output_limit", "incomplete_response"}
        ):
            # A compiler-only recovery cannot finish an acknowledged product gap.
            result.stop_reason = _PRODUCT_WORK_REMAINING
            result.summary = product_handoff.outstanding.detail
        result.handoff = product_handoff.advice
        prior_source_writes = prior_source_writes or bool(result.files)
        # The next segment is prompted with this exact summary. The rejection
        # is actionable only if a fresh check in that segment confirms it.
        prior_managed_rejection = (
            result.summary.rejection_key() if isinstance(result.summary, ManagedSourceGap) else None
        )
        return result

    result = await _run_native_segments(
        task=task,
        completion_check=completion_check,
        max_segments=max_segments,
        run_segment=run_segment,
        initial_files=initial_files,
        snapshot_files=snapshot_files,
        edit_deadline=edit_deadline, continuation=continuation,
        bounded_authoring=bounded_authoring,
    )
    if continuation is not None:
        continuation.context.pop("native_outer", None)
    return result
