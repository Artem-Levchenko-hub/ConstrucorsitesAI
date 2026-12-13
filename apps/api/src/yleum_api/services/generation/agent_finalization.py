from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, NamedTuple, TypedDict
from uuid import UUID

from yleum_api.core.config import get_settings
from yleum_api.services import agent_builder
from yleum_api.services import repo as repo_svc
from yleum_api.services.agent_output_budget import KIMI_PILOT_MODEL, is_sol_model, is_sonnet55_model
from yleum_api.services.generation.agent_recovery import _restore_max_core
from yleum_api.services.generation.contracts import (
    AgentOperations,
    AgentPromptPlan,
    FinalizedAgentSource,
    GenerationIds,
    GenerationRuntime,
    SourceBaseline,
    uses_autonomous_max_source_repair,
    uses_single_max_source_repair,
)
from yleum_api.services.generation.recovery_contract import RecoveryContractError, RecoveryStateV3
from yleum_api.services.generation.recovery_trace import bounded_recovery_diagnostic
from yleum_api.services.generation.runtime import _restore_project_cell_source
from yleum_api.services.generation.source_error_classification import SourceFailure
from yleum_api.services.generation.source_error_classification import (
    source_check_is_repairable as source_check_is_repairable,
)
from yleum_api.services.generation.source_intent import (
    explicitly_readonly_request as explicitly_readonly_request,
)
from yleum_api.services.generation.source_intent import (
    source_change_required,
)
from yleum_api.services.generation.source_repair_context import (
    directed_repair_target,
    with_managed_source_context,
)
from yleum_api.services.max_finalization import MaxVerificationUnavailable, ProofBundle
from yleum_api.services.max_project_kit import max_sast_source_view
from yleum_api.services.project_cell_errors import raise_if_terminal_cell_error

if TYPE_CHECKING:
    from yleum_api.services.generation.recovery_execution import ExecutionDriver

_log = logging.getLogger("yleum_api.routers.messages")

_NO_SOURCE_CHANGE_FAILURE = "edit produced no source changes"
_NO_SOURCE_CHANGE_MESSAGE = (
    "Не удалось применить правку: итоговый код не изменился. "
    "Повтори запрос или уточни, что именно нужно изменить."
)
_KIMI_REPAIR_SOURCE_KINDS = {"type_error", "react_effect", "relative_import", "workspace_alias"}
_REPAIR_APPROACHES = (
    "Use the current diagnostic to apply one small source change, then verify it.",
    "Change approach. Use existing working components or interfaces and fix one failing "
    "user action with the smallest runnable change. Avoid repeating the previous proposal.",
    "Start from the current files and original requirement. Isolate the remaining failure "
    "in a small component or testable function, connect it to the product and run its check. "
    "Keep previous working behavior and data.",
)


class AdaptationActivationPending(RuntimeError):
    """Forward-only controller reconciliation owns the sealed candidate."""


class NativeSourceRepairFiltered(RuntimeError):
    """A confirmed, retained response stopped the corrective model turn."""

    def __init__(self) -> None:
        super().__init__(
            "Провайдер отфильтровал ответ при исправлении. Новая версия не опубликована."
        )


class _NativeSourceRepairSettlementPending(RuntimeError):
    """A filtered response is confirmed, but its source-repair result is unconfirmed."""


def _is_filtered_native_repair(
    continuation: ExecutionDriver | None, result: agent_builder.AgentResult,
) -> bool:
    state = getattr(continuation, "state", None)
    return (
        isinstance(state, RecoveryStateV3) and state.execution.stage == "finalization"
        and result.stop_reason == "provider_error"
        and result.continuation_reason == agent_builder.FILTERED_PROVIDER_OUTPUT
        and not result.done and not result.needs_finalization and result.proof_checkpoint is None
    )


def completed_filtered_source_repair(continuation: ExecutionDriver | None) -> bool:
    if (
        continuation is None or not isinstance(continuation.state, RecoveryStateV3)
        or continuation.state.execution.stage != "finalization"
    ):
        return False
    from yleum_api.services.generation.recovery_pipeline import (
        _result_from_data,
        pending_source_repair,
    )

    entry = pending_source_repair(continuation)
    if entry is None or entry.status != "complete" or not _is_filtered_native_repair(
        continuation, _result_from_data(entry.result),
    ):
        return False
    execution = continuation.state.execution
    if execution.substep != "checkpoint_ready" or execution.pending_effect_id is not None:
        raise RecoveryContractError("filtered source repair cursor was not settled")
    return True


def _canonical_operation_id(value: object) -> str | None:
    if isinstance(value, UUID):
        return str(value)
    if not isinstance(value, str):
        return None
    try:
        return value if str(UUID(value)) == value else None
    except ValueError:
        return None


class FinalizationRollbackUnverified(RuntimeError):
    """Preserve both bounded causes without retaining a raw exception chain."""

    def __init__(self, original: Exception, rollback: Exception, *, run_id: object,
                 operation_id: object = None) -> None:
        original_detail = bounded_recovery_diagnostic(str(original), max_bytes=2000)
        rollback_detail = bounded_recovery_diagnostic(
            str(rollback) or "restored runtime verification failed", max_bytes=1500,
        )
        self.diagnostics = {
            "original_error": original_detail, "rollback_error": rollback_detail,
            "run_id": _canonical_operation_id(run_id),
            "operation_id": _canonical_operation_id(operation_id),
        }
        identity = self.diagnostics["operation_id"]
        suffix = f" (operation_id={identity})" if identity else ""
        super().__init__(f"{original_detail}; rollback_unverified: {rollback_detail}{suffix}")


class EditSourceChangeVerdict(NamedTuple):
    files: dict[str, str]
    message: str
    failure: str | None


class _FinalizationOptions(TypedDict, total=False):
    continuation: ExecutionDriver
    source_preflight: Callable[[], Awaitable[str | None]]
    max_source_repairs: int
    interrupted_source_reason: str
    autonomous_source_repair: bool
    preview_build: bool


def source_change_allows_partial_save(verdict: EditSourceChangeVerdict) -> bool:
    """Suppress the partial-save CTA after an explicit no-source-change failure."""
    return verdict.failure is None


def _is_edit_source_path(path: str) -> bool:
    """Auxiliary notes and generated metadata cannot prove a requested source edit.

    Keep source, assets, config and arbitrary existing-file deletions eligible;
    a restrictive extension allowlist would lose valid shell/backend edits.
    """
    from yleum_api.services.max_project_kit import MAX_SECURITY_LOCKED_FILES

    normalized = PurePosixPath(path.replace("\\", "/")).as_posix()
    source_path = PurePosixPath(normalized)
    documentation = source_path.suffix.lower() in {".md", ".rst"} and (
        len(source_path.parts) == 1
        or normalized.startswith(("docs/", "documentation/"))
        or source_path.stem.lower() in {"note", "notes"}
    )
    return (
        normalized not in MAX_SECURITY_LOCKED_FILES
        and not documentation
        and not normalized.lower().endswith(".tsbuildinfo")
        and source_path.name != "next-env.d.ts"
        and (not normalized.startswith(".omnia/") or normalized == ".omnia/cell.json")
    )


def _is_managed_catalog_protocol_upgrade(before: str, after: str) -> bool:
    """Recognize only the canonical legacy-to-catalog preparation migration."""
    from yleum_api.services.max_project_kit import enable_catalog_runtime_manifest

    try:
        previous = json.loads(before)
        current = json.loads(after)
        if (
            not isinstance(previous, dict)
            or previous.get("app_config_protocol") is not None
            or not isinstance(current, dict)
            or type(current.get("app_config_protocol")) is not int
            or current["app_config_protocol"] != 1
        ):
            return False
        upgraded = enable_catalog_runtime_manifest(before)
        if upgraded == before:
            return False
        # JSON encoding preserves true/1 and 1/1.0 distinctions in every field.
        return json.dumps(json.loads(upgraded), sort_keys=True, allow_nan=False) == json.dumps(
            current, sort_keys=True, allow_nan=False,
        )
    except (TypeError, ValueError, RecursionError):
        return False


def _edit_source_trees(
    baseline_files: Mapping[str, str], candidate_files: Mapping[str, str], *, catalog_runtime: bool,
) -> tuple[dict[str, str], dict[str, str]]:
    before = {p: value for p, value in baseline_files.items() if _is_edit_source_path(p)}
    after = {p: value for p, value in candidate_files.items() if _is_edit_source_path(p)}
    manifest_path = ".omnia/cell.json"
    if (
        catalog_runtime
        and manifest_path in before
        and manifest_path in after
        and _is_managed_catalog_protocol_upgrade(before[manifest_path], after[manifest_path])
    ):
        after[manifest_path] = before[manifest_path]
    return before, after


def unchanged_candidate_before_finalization(
    *, baseline_files: Mapping[str, str], workspace_files: Mapping[str, str],
    requires_source_change: bool, message: str, catalog_runtime: bool = False,
) -> EditSourceChangeVerdict | None:
    product_before, product_after = _edit_source_trees(
        baseline_files, workspace_files, catalog_runtime=catalog_runtime,
    )
    if product_after != product_before:
        return None
    return EditSourceChangeVerdict(
        {}, _NO_SOURCE_CHANGE_MESSAGE if requires_source_change else message,
        _NO_SOURCE_CHANGE_FAILURE if requires_source_change else None,
    )


def validate_edit_source_change(
    *,
    requires_source_change: bool,
    baseline_files: Mapping[str, str],
    candidate_files: Mapping[str, str],
    exact_tree: bool,
    message: str,
    catalog_runtime: bool = False,
) -> EditSourceChangeVerdict:
    """Reject a nonempty edit candidate without an attributable product delta.

    An empty candidate is the established explicit no-op contract. A nonempty
    candidate claims that source was written, so managed preparation alone
    cannot authorize a new version or a successful edit.
    """
    files = dict(candidate_files)
    if not requires_source_change or not files:
        return EditSourceChangeVerdict(files, message, None)
    product_before, product_after = _edit_source_trees(
        baseline_files, files, catalog_runtime=catalog_runtime,
    )
    if exact_tree:
        changed = product_after != product_before
    else:
        changed = any(
            (path in product_before if content == "" else product_before.get(path) != content)
            for path, content in product_after.items()
        )
    if changed:
        return EditSourceChangeVerdict(files, message, None)
    return EditSourceChangeVerdict({}, _NO_SOURCE_CHANGE_MESSAGE, _NO_SOURCE_CHANGE_FAILURE)


async def run_native_source_repair(
    *, task: str, prompt_text: str, baseline: Mapping[str, str],
    runtime: GenerationRuntime, ids: GenerationIds, plan: AgentPromptPlan,
    operations: AgentOperations, is_free: bool, shell_enabled: bool,
    edit_deadline: datetime | None,
    source_failure: SourceFailure | None = None,
    feedback: str = "",
    require_edit_from: Mapping[str, str] | None = None,
    catalog_runtime: bool = False,
) -> agent_builder.AgentResult:
    """Reuse the guarded editor's progress windows without accepting proof."""
    first_use_test = (
        source_failure.importer if source_failure and source_failure.first_use_stage else None
    )
    if source_failure is not None and source_failure.kind == "test_assertion":
        # An owned test is diagnostic evidence, not a reason to permit changes
        # only to that test. The normal product editor must be able to repair
        # the implementation while preserving the assertions and data guards.
        source_failure = None
    from yleum_api.services import agent_native
    from yleum_api.services.generation.agent_generation import (
        SourceCheckpointError,
        checkpoint_source_actions,
        raise_if_source_checkpoint_failed,
    )
    from yleum_api.services.generation.agent_runtime import guard_native_source_contract
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    continuation = getattr(operations, "continuation", None)
    accounting = getattr(operations, "response_recovery", None)
    model_baseline = baseline
    kimi_repair = False
    autonomous_repair = uses_autonomous_max_source_repair(runtime)
    primary_action_only = getattr(continuation, "primary_action_only", False)
    if (
        runtime.coordinator is not None
        and getattr(runtime.coordinator, "first_product_build", False)
    ):
        from yleum_api.services.max_behavior_proof import frozen_contract
        from yleum_api.services.max_finalization import primary_action_preview

        primary_action_only = primary_action_preview(
            runtime.coordinator, prompt_text,
            reviewed=await frozen_contract(runtime.coordinator) is not None,
        )

    def task_with_source() -> str:
        if first_use_test:
            # Only an endpoint in the frozen failing test may designate a companion screen.
            # The existing source-context limits still protect and bound both complete files.
            endpoints = agent_builder._called_endpoints(baseline.get(first_use_test, ""))
            context, _ = agent_builder._repair_source_context(
                "src/app/page.tsx", baseline, gap=" ".join(sorted(endpoints)) or "First use",
            )
            return task + "\n\n" + context
        return with_managed_source_context(task, baseline)

    single_repair = (
        not autonomous_repair and continuation is None and uses_single_max_source_repair(runtime)
    )
    if continuation is not None:
        from yleum_api.services.generation.recovery_contract import IncompleteResponseBudget
        from yleum_api.services.generation.recovery_pipeline import (
            _result_from_data,
            pending_source_repair,
            prepare_source_repair,
        )
        # Persist exact context once. A resumed paid request keeps its original
        # task/baseline even when a later observation is larger or different.
        cursor = continuation.state.execution
        kimi_source_proven = (
            source_failure is not None and bool(source_failure.allowed_paths)
            and source_failure.kind in _KIMI_REPAIR_SOURCE_KINDS
        )
        use_kimi = (
            kimi_source_proven
            and is_sonnet55_model(plan.model)
            and cursor.stage == "finalization" and cursor.budget.repair_calls == 1
            and str(ids.project_id) in get_settings().max_kimi_repair_project_ids.split(",")
        )
        if not use_kimi and pending_source_repair(continuation) is None:
            task = task_with_source()
        entry = await prepare_source_repair(
            continuation, task=task, baseline=dict(baseline), edit_deadline=edit_deadline,
            targeted=source_failure is not None,
            response_budget=(accounting.budget if accounting is not None
                             else IncompleteResponseBudget()),
            repair_model=KIMI_PILOT_MODEL if use_kimi else None,
        )
        if accounting is not None:
            accounting.budget = entry.response_budget
        if entry.status == "complete":
            completed = _result_from_data(entry.result)
            if completed_filtered_source_repair(continuation):
                raise NativeSourceRepairFiltered()
            return completed
        task, model_baseline, edit_deadline = entry.task, entry.baseline, entry.edit_deadline
        kimi_repair = entry.repair_model == KIMI_PILOT_MODEL
        if kimi_repair and not kimi_source_proven:
            # A cold worker may see green after an already applied write. The
            # old cursor can reconcile its receipts without getting new source authority.
            source_failure = SourceFailure()
        edit_deadline = continuation.soft_edit_deadline(edit_deadline)
        from yleum_api.services.generation.expired_native_finalization import (
            retired_finalization_plan,
            retired_repair_edit_deadline,
        )

        if (retired := retired_finalization_plan(continuation)) is not None:
            edit_deadline = retired_repair_edit_deadline(retired, edit_deadline)
        if entry.targeted and source_failure is None:
            # A historical path list is not current source-repair authority.
            source_failure = SourceFailure()
    else:
        if single_repair and getattr(runtime, "source_repair_started", False):
            raise RuntimeError("MAX source repair already used")
        task = task_with_source()
    if single_repair:
        runtime.source_repair_started = True
        _log.info("max_automatic_source_repair_started", extra={"run_id": str(ids.run_id)})
        await operations.emit("agent.step", {"action": "build", "human": "Проверяю приложение"})
    else:
        await operations.emit(
            "agent.step",
            {
                "action": "source_repair",
                "human": "Дорабатываю по замечаниям проверки",
                "detail": feedback,
                "ok": False,
                "path": "",
            },
        )
    execute = operations.execute
    guarded_write = getattr(runtime.handle, "capabilities", {}).get(
        "source_write_nofollow_v1",
    ) is True
    if source_failure is not None:
        allowed = frozenset(source_failure.allowed_paths)

        async def targeted_execute(action: agent_builder.Action) -> dict[str, object]:
            if action.name in {"write_file", "edit_file"}:
                if action.path not in allowed or (
                    action.path not in baseline and not guarded_write
                ):
                    if continuation is not None:
                        from yleum_api.services.generation.recovery_tool_receipts import (
                            is_reconciling_source_write,
                        )

                        if await is_reconciling_source_write(
                            continuation, name=action.name, args=action.args,
                        ):
                            return await operations.execute(action)
                    return {"ok": False, "detail": "Source repair path is not authorized."}
            elif kimi_repair and action.name not in {"build", "done"}:
                if action.name != "read_file" or action.path not in allowed:
                    return {"ok": False, "detail": "Source repair scope does not permit this tool."}
            elif action.name not in {"read_file", "list_dir", "grep", "build", "done"}:
                return {"ok": False, "detail": "Source repair action is not authorized."}
            return await operations.execute(action)

        execute = targeted_execute

    def completion(files: Mapping[str, str], _evidence: Mapping[str, int]) -> str | None:
        if require_edit_from is not None and unchanged_candidate_before_finalization(
            baseline_files=require_edit_from, workspace_files=files,
            requires_source_change=True, message="", catalog_runtime=catalog_runtime,
        ) is not None:
            return "Apply the requested edit to the existing product before done."
        return max_source_completion_gap(
            prompt_text, files, portable=True,
            primary_action_only=primary_action_only,
            allow_unconfirmed_preview=primary_action_only,
        )

    repair_execute, guarded_completion = await guard_native_source_contract(
        runtime, ids, execute, completion,
    )
    checkpoint = getattr(operations, "checkpoint", None)
    snapshot = getattr(operations, "snapshot_files", None) or getattr(
        runtime.handle, "snapshot_files", None,
    )

    async def repair_completion(
        written: Mapping[str, str], evidence: Mapping[str, int],
    ) -> str | None:
        # Shell and recovered tools can delete paths absent from the write log.
        # Scan the acquired runtime's complete current tree at the decision.
        files = (
            await snapshot() if runtime.handle is not None and callable(snapshot)
            else {**baseline, **written}
        )
        return guarded_completion(files, evidence)

    if checkpoint is not None and callable(snapshot):
        repair_execute = checkpoint_source_actions(
            execute=repair_execute, snapshot=snapshot, checkpoint=checkpoint,
        )
    directed_path = None
    if callable(snapshot):
        directed_path = directed_repair_target(
            model_baseline,
            importer=source_failure.importer if source_failure is not None else None,
            allowed=source_failure.allowed_paths if source_failure is not None else None,
        )
        if source_failure is not None and directed_path not in baseline and not guarded_write:
            directed_path = None
    kimi_repair_paths = source_failure.allowed_paths if kimi_repair and source_failure else ()
    try:
        if getattr(runtime, "opencode", False):
            from yleum_api.services.generation.opencode_agent import author_in_cell

            result = await author_in_cell(
                task=f"{plan.user}\n\nCorrect these final verification failures:\n{feedback}",
                ids=ids, operations=operations, execute=repair_execute, check=guarded_completion,
                free=is_free, deadline=edit_deadline, repair=True,
            )
        elif is_sol_model(plan.model):
            # Same authorized executor, checkpoint and completion check; Sol
            # keeps its text action protocol through finalization and recovery.
            result = await agent_builder.run_agent_build(
                system_prompt=plan.system, user_prompt=task,
                model=plan.model, escalate_model=plan.model,
                # The text agent supplies its complete current snapshot here;
                # native callbacks below receive only a partial write log.
                execute=repair_execute, completion_check=guarded_completion,
                user_id=str(ids.user_id), project_id=str(ids.project_id),
                emit=None if single_repair else operations.emit,
                max_steps=plan.steps, coordinator_handoff=True,
                bounded_repair=True, require_green_before_done=False,
                bounded_authoring=single_repair or autonomous_repair,
                ship_green_on_abort=False, edit_mode=True,
                max_segments=None if continuation is not None and callable(snapshot) else 1,
                snapshot_files=snapshot if callable(snapshot) else None,
                checkpoint=checkpoint,
                recovery=getattr(operations, "recovery", None),
                recovery_binding=getattr(operations, "recovery_binding", None),
                response_recovery=accounting,
                take_verified_progress=getattr(operations, "take_verified_progress", None),
                continuation=continuation, edit_deadline=edit_deadline,
            )
            raise_if_source_checkpoint_failed(result)
        else:
            result = await agent_native.run_native_build(
                continuation=continuation,
                response_recovery=getattr(operations, "response_recovery", None),
                take_verified_progress=getattr(operations, "take_verified_progress", None),
                pure_check=getattr(operations, "pure_check", None),
                model=KIMI_PILOT_MODEL if kimi_repair else plan.model,
                system=agent_native.native_system_prompt(
                    plan.stack_guide or "", plan.skills, coordinator_handoff=True,
                ),
                task=task, execute=repair_execute,
                user_id=str(ids.user_id), project_id=str(ids.project_id), run_id=str(ids.run_id),
                message_id=str(ids.assistant_message_id), free=is_free,
                emit=None if single_repair else operations.emit,
                max_steps=plan.steps,
                max_segments=(
                    None
                    if not single_repair and (continuation is not None or not autonomous_repair)
                    and runtime.coordinator is not None
                    and getattr(get_settings(), "agent_progressive_continuation", False)
                    and (not kimi_repair or bool(kimi_repair_paths))
                    else 1
                ),
                snapshot_files=snapshot if callable(snapshot) else None,
                source_repair=True,
                bounded_authoring=single_repair or autonomous_repair,
                kimi_repair=kimi_repair,
                kimi_repair_paths=kimi_repair_paths,
                directed_path=directed_path,
                allow_max_bash=shell_enabled and not kimi_repair,
                portable_cell=True, coordinator_handoff=True,
                initial_files=model_baseline,
                edit_deadline=edit_deadline, completion_check=repair_completion,
            )
    except SourceCheckpointError as exc:
        raise RuntimeError(exc.candidate.summary) from None
    if (
        not autonomous_repair and result.stop_reason == "output_limit"
        and not result.needs_finalization
    ):
        raise RuntimeError(
            "Provider response rejected (output_limit); finalization repair was not verified."
        )
    filtered = _is_filtered_native_repair(continuation, result)
    if not filtered and result.stop_reason in {"provider_error", "infra_error", "error"}:
        raise RuntimeError(result.summary)
    if single_repair and not filtered:
        assert runtime.handle is not None
        _require_blocking_sast(await runtime.handle.snapshot_files(), repairing=True)
    if continuation is not None:
        from yleum_api.services.generation.recovery_pipeline import finish_source_repair
        try:
            await finish_source_repair(
                continuation, result,
                accounting.budget if accounting is not None else entry.response_budget,
            )
        except Exception:
            if filtered:
                raise _NativeSourceRepairSettlementPending() from None
            raise
    if filtered:
        raise NativeSourceRepairFiltered()
    return result


def _require_blocking_sast(files: Mapping[str, str], *, repairing: bool = False) -> None:
    settings = get_settings()
    if not (settings.use_sast_gate and settings.sast_gate_blocking):
        return
    from yleum_api.services.max_project_kit import MAX_SECURITY_LOCKED_FILES
    from yleum_api.services.sast_gate import check_sast

    if not check_sast(max_sast_source_view({
        path: content for path, content in files.items() if path not in MAX_SECURITY_LOCKED_FILES
    }, is_max=True)).safe:
        subject = "repaired source" if repairing else "source"
        raise RuntimeError(f"MAX_FINALIZATION_FAILED: {subject} failed security checks")


async def finalize_max_candidate(
    *,
    _is_edit: bool,
    _max_has_generated_snapshot: bool,
    _max_shell_enabled: bool,
    accumulated: str,
    baseline: SourceBaseline,
    files: dict[str, str],
    ids: GenerationIds,
    is_free: bool,
    prompt_text: str,
    runtime: GenerationRuntime,
    plan: AgentPromptPlan,
    operations: AgentOperations,
    catalog_runtime: bool = False,
    source_handoff: bool = False,
    interrupted_source_reason: str | None = None,
    render_core_on_rejection: Callable[[], Awaitable[dict[str, str]]] | None = None,
    verification_only: bool = False,
) -> FinalizedAgentSource:
    from yleum_api.services.generation.source_checkpoint import checkpoint_before_rollback

    continuation = getattr(operations, "continuation", None)
    if completed_filtered_source_repair(continuation):
        await checkpoint_before_rollback(operations)
        raise NativeSourceRepairFiltered()
    _max_finalization_proof: ProofBundle | None = None
    if runtime.coordinator is not None and (files or verification_only):
        from yleum_api.services.generation.expired_native_finalization import (
            retired_finalization_plan,
            retired_repair_edit_deadline,
        )
        from yleum_api.services.generation.recovery_pipeline import expired_repair_proof_only
        from yleum_api.services.max_finalization import MaxFinalizationStatus

        retired_plan = retired_finalization_plan(continuation) if continuation is not None else None
        read_only_candidate = verification_only or expired_repair_proof_only(continuation)
        provider_filtered = verification_only and not getattr(
            runtime, "opencode_verify_only", False,
        )
        assert runtime.handle is not None
        autonomous_repair = uses_autonomous_max_source_repair(runtime)
        single_repair = (
            not autonomous_repair
            and continuation is None
            and uses_single_max_source_repair(runtime)
        )
        check_edit = (
            (_is_edit or _max_has_generated_snapshot)
            and runtime.handle.prove_restoration_adaptation is None
        )
        requires_edit = check_edit and (read_only_candidate or source_change_required(prompt_text))

        async def unchanged_candidate() -> EditSourceChangeVerdict | None:
            assert runtime.handle is not None
            return unchanged_candidate_before_finalization(
                baseline_files=baseline.files,
                workspace_files=await runtime.handle.snapshot_files(),
                requires_source_change=requires_edit,
                message=accumulated,
                catalog_runtime=catalog_runtime,
            )

        # A healthy unchanged tree cannot prove that the requested edit happened.
        # Check before spending minutes on a production build or running SQL.
        if check_edit and not read_only_candidate:
            unchanged = await unchanged_candidate()
            if unchanged is not None:
                if unchanged.failure and not autonomous_repair:
                    raise RuntimeError(unchanged.failure)
                if unchanged.failure is None:
                    return FinalizedAgentSource(None, {}, unchanged.message)

        _repair_history: list[str] = []

        async def _repair_finalization_source(
            detail: str, source_failure: SourceFailure | None = None,
        ) -> bool:
            if read_only_candidate:
                reason = (
                    "provider output filtered" if provider_filtered
                    else "read-only candidate verification"
                )
                raise RuntimeError(f"MAX_FINALIZATION_FAILED: {reason}")
            assertion_repair = bool(
                source_failure is not None and source_failure.kind == "test_assertion"
            )
            if retired_plan is not None:
                if retired_plan.repair_path is None or detail != retired_plan.feedback:
                    raise RecoveryContractError("retired repair diagnostic changed")
                source_failure = SourceFailure(
                    importer=retired_plan.repair_path, allowed_paths=(retired_plan.repair_path,),
                )
            assert runtime.handle is not None
            assert runtime.coordinator is not None
            repair_files = await runtime.handle.snapshot_files()
            if retired_plan is not None and retired_plan.catalog_gap_key is not None:
                from yleum_api.services.generation.recovery_pipeline import pending_source_repair
                from yleum_api.services.promotion_permit import workspace_revision_digest

                assert continuation is not None
                if (
                    pending_source_repair(continuation) is None
                    or continuation.state.execution.provider_effect_id is None
                ):
                    binding = continuation.state.binding
                    original = retired_plan.proof.binding
                    if (
                        binding is None
                        or (binding.workspace_id, binding.source_sha256, binding.schema_sha256)
                        != (original.workspace_id, original.source_sha256, original.schema_sha256)
                        or workspace_revision_digest(repair_files) != binding.source_sha256
                    ):
                        raise RecoveryContractError("catalog repair candidate changed before entry")
                    if binding != original:
                        refreshed = await runtime.coordinator.fast_check()
                        if (refreshed.dimension, refreshed.outcome) != ("fast_check", "green"):
                            raise RecoveryContractError(
                                "catalog repair requires a green compiler on its new lease",
                            )
            history = _repair_history
            if continuation is not None:
                from yleum_api.services.generation.recovery_pipeline import FinalizationProgress
                progress = FinalizationProgress.model_validate_json(json.dumps(
                    continuation.context["completed"]["finalization_progress"],
                ))
                history = list(progress.feedback[:-1])
            # Each repair opens a fresh transcript, so the agent cannot see what it
            # already changed or what the earlier passes were told. Hand both over.
            _changed = sorted(set(repair_files) - set(files)) + sorted(
                path for path in set(repair_files) & set(files) if repair_files[path] != files[path]
            )
            _carry = "".join(
                f"\n\nEARLIER CHECK FEEDBACK (pass {index}, already addressed or not):\n{text}"
                for index, text in enumerate(history[-3:], start=max(1, len(history) - 2))
            ) + (
                "\n\nFILES YOU ALREADY CHANGED IN THIS RUN: " + ", ".join(_changed[:40])
                if _changed
                else ""
            )
            strategy = _REPAIR_APPROACHES[min(len(history), len(_REPAIR_APPROACHES) - 1)]
            strategy = strategy + "\n" if autonomous_repair else ""
            if continuation is None:
                _repair_history.append(detail)
            edit_deadline = await runtime.coordinator.source_edit_deadline(repair=True)
            if retired_plan is not None:
                edit_deadline = retired_repair_edit_deadline(retired_plan, edit_deadline)
            catalog_instruction = (
                "Connect both the visible catalog and its selection to the live SDK items. "
                "Use useYleumCatalog and useYleumCatalogSelection(items), rendering the items "
                "and using the live SDK option selection. Preserve checkout and payment flows. "
                if retired_plan is not None and retired_plan.catalog_gap_key is not None
                else ""
            )
            assertion_instruction = (
                "Investigate the failed assertion and fix the implementation or an "
                "incorrect test assumption. Do not delete assertions, skip tests, or "
                "replace real behavior with hardcoded success. Client-only screens "
                "require a hydrated, authenticated browser; raw HTTP HTML is not "
                "evidence of their rendered content. Preserve meaningful coverage.\n"
                if assertion_repair else ""
            )
            repaired = await run_native_source_repair(
                task=(
                    f"{plan.user}\n\nFINAL SOURCE CHECK FEEDBACK:\n{detail}{_carry}\n"
                    f"{strategy}{catalog_instruction}{assertion_instruction}"
                    "Fix the existing product in this same workspace. Preserve working "
                    "features and data. Do not repeat SQL effects already completed. "
                    "Make real source changes, run build, then done."
                ),
                prompt_text=prompt_text, baseline=repair_files, runtime=runtime, ids=ids,
                plan=plan, operations=operations, is_free=is_free,
                shell_enabled=_max_shell_enabled,
                edit_deadline=edit_deadline,
                source_failure=source_failure,
                feedback=detail,
                require_edit_from=baseline.files if autonomous_repair and requires_edit else None,
                catalog_runtime=catalog_runtime,
            )
            if single_repair and not (
                repaired.done or repaired.needs_finalization or repaired.files
            ):
                raise RuntimeError("MAX_FINALIZATION_FAILED: source repair did not complete")
            if not autonomous_repair or repaired.done:
                return autonomous_repair and repaired.done
            from yleum_api.services.generation.authoring_budget import (
                AUTHORING_BUDGET_EXHAUSTED,
                REPEATED_GREEN_SOURCE,
            )

            if (
                retired_plan is not None or source_failure is None
                or source_failure.kind not in {
                    "relative_import", "workspace_alias", "type_error", "react_effect",
                }
                or not repaired.needs_finalization
                or repaired.stop_reason != agent_builder.SOURCE_FINALIZATION_HANDOFF
                or repaired.continuation_reason not in {
                    AUTHORING_BUDGET_EXHAUSTED, REPEATED_GREEN_SOURCE,
                }
            ):
                return False
            current = await runtime.handle.snapshot_files()
            # This authoring transfer authorizes another deterministic check,
            # without claiming that compilation/runtime verification passed.
            return any(
                path in source_failure.allowed_paths and _is_edit_source_path(path)
                and content != repair_files.get(path) and current.get(path) == content
                for path, content in repaired.files.items()
            )

        try:
            options: _FinalizationOptions = {}
            if continuation is not None:
                options["continuation"] = continuation
            if autonomous_repair:
                options["autonomous_source_repair"] = True
                if (
                    not read_only_candidate and retired_plan is None
                    and getattr(runtime.handle, "run_preview_build", None) is not None
                ):
                    options["preview_build"] = True
            if read_only_candidate:
                options["max_source_repairs"] = 0
            elif retired_plan is not None:
                options["max_source_repairs"] = retired_plan.maximum_repairs
            elif single_repair:
                options["max_source_repairs"] = int(
                    not getattr(runtime, "source_repair_started", False)
                )
            if (
                runtime.handle.prove_restoration_adaptation is None
                or source_handoff or autonomous_repair
            ):
                from yleum_api.services.generation.agent_runtime import migration_feedback

                async def source_preflight() -> str | None:
                    if autonomous_repair:
                        assert runtime.handle is not None
                        _require_blocking_sast(await runtime.handle.snapshot_files())
                    gap = await migration_feedback(runtime, ids)
                    if gap is None and requires_edit and await unchanged_candidate() is not None:
                        return "Apply the requested edit to the source before release."
                    return gap

                options["source_preflight"] = source_preflight
                if interrupted_source_reason is not None:
                    options["interrupted_source_reason"] = interrupted_source_reason
            _finalization = await runtime.coordinator.finalize_with_repair(
                prompt=prompt_text,
                repair=_repair_finalization_source,
                repair_source=_repair_finalization_source,
                **options,
            )
            if _finalization.status is MaxFinalizationStatus.ACTIVATING:
                raise AdaptationActivationPending(_finalization.redacted_detail)
            if _finalization.status is MaxFinalizationStatus.CANCELLED:
                raise asyncio.CancelledError
            if _finalization.status is not MaxFinalizationStatus.COMPLETE:
                cause = "Провайдер отфильтровал ответ. " if provider_filtered else ""
                raise RuntimeError(
                    "MAX_FINALIZATION_FAILED: " + cause + _finalization.redacted_detail
                )
        except AdaptationActivationPending:
            raise
        except MaxVerificationUnavailable:
            # A missing verdict is not a rejected candidate. Leave the working
            # tree and its DB bound to the run, and checkpoint it for recovery.
            await checkpoint_before_rollback(operations)
            if continuation is not None:
                await continuation.wait()
            raise
        except _NativeSourceRepairSettlementPending:
            assert continuation is not None
            # A commit acknowledgement can be lost. Resume from the actual
            # cursor, including a committed result whose response was lost.
            await continuation.wait()
            raise AssertionError("committed wait must leave the invocation") from None
        except Exception as exc:
            from yleum_api.services.max_finalization import (
                AdaptationActivationRecoveryRequired,
            )

            if isinstance(exc, AdaptationActivationRecoveryRequired):
                raise AdaptationActivationPending(str(exc)) from exc
            await checkpoint_before_rollback(operations)
            raise_if_terminal_cell_error(exc)
            if read_only_candidate or isinstance(exc, NativeSourceRepairFiltered):
                # The rejected source remains private. This controller phase
                # has no journal authority to restore a physical workspace.
                raise
            from yleum_api.services.restorations import adaptation_activation_holds_generation_lease

            if await adaptation_activation_holds_generation_lease(
                runtime.coordinator.session_factory,
                ids.run_id,
            ):
                raise AdaptationActivationPending(
                    "sealed restoration adaptation activation requires recovery"
                ) from exc
            rollback_operation_id = None
            try:
                if baseline.sha and _max_has_generated_snapshot:
                    _published_source = await asyncio.to_thread(
                        repo_svc.read_files,
                        ids.project_id,
                        baseline.sha,
                    )
                    await _restore_project_cell_source(
                        runtime.handle,
                        _published_source,
                    )
                elif not _max_has_generated_snapshot and render_core_on_rejection is not None:
                    # Keep the checkpoint private and remove the rejected run's
                    # page and tests from the reusable workspace before a new prompt.
                    restored = await _restore_max_core(
                        handle=runtime.handle,
                        touched_files=await runtime.handle.export_files(),
                        render_core=render_core_on_rejection,
                        trusted_files=runtime.migration_baseline or baseline.files,
                        probe_build=operations.probe_build,
                        source_only=True,
                    )
                    rollback_operation_id = restored.get("operation_id")
                    if restored.get("ok") is not True:
                        raise RuntimeError(str(
                            restored.get("detail") or restored.get("error")
                            or "MAX core restore did not pass runtime verification"
                        ))
            except Exception as _repair_rollback_exc:
                if source_handoff or single_repair or autonomous_repair:
                    raise_if_terminal_cell_error(_repair_rollback_exc)
                    failure = FinalizationRollbackUnverified(
                        exc, _repair_rollback_exc, run_id=getattr(ids, "run_id", None),
                        operation_id=(
                            rollback_operation_id
                            or getattr(_repair_rollback_exc, "_rollback_operation_id", None)
                            or getattr(_repair_rollback_exc, "operation_id", None)
                        ),
                    )
                    _log.warning("MAX finalization rollback unverified", extra=failure.diagnostics)
                    emit = getattr(operations, "emit", None)
                    if callable(emit):
                        try:
                            await emit("agent.step", {
                                "action": "rollback", "human": "Восстановление не подтверждено",
                                "path": "", "detail": str(failure), "ok": False,
                                "recovery_trace": {
                                    "stage": "reconciling", "error_origin": "runtime",
                                    "retry_decision": "stop",
                                    **{key: value for key, value in failure.diagnostics.items()
                                       if key in {"run_id", "operation_id"} and value is not None},
                                },
                            })
                        except Exception as diagnostic_exc:
                            _log.warning("Rollback diagnostic publication failed: %s",
                                         type(diagnostic_exc).__name__)
                    raise failure from RuntimeError(failure.diagnostics["rollback_error"])
                _log.warning("MAX repair source restore failed", exc_info=_repair_rollback_exc)
            raise
        if _finalization.status is MaxFinalizationStatus.COMPLETE:
            _max_finalization_proof = _finalization.proof
            files = await runtime.handle.snapshot_files()
            accumulated = (
                "Готово — правка применена. Сборка и запуск превью проверены."
                if _is_edit
                else "Готово — приложение собрано. Запуск превью проверен."
            )

    return FinalizedAgentSource(_max_finalization_proof, files, accumulated)
