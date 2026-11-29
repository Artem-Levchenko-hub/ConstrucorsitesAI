"""Single proof-carrying finalization owner for portable MAX generations."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, TypedDict, cast
from uuid import UUID, uuid4, uuid5

if TYPE_CHECKING:
    from yleum_api.services.generation.recovery_execution import ExecutionDriver

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as DatabasePoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from yleum_api.core.config import get_settings
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.project import Project
from yleum_api.models.project_cell import (
    ProjectCellActivityLease,
    ProjectCellCandidate,
    ProjectCellProof,
    ProjectCellProofResult,
    ProjectCellWorkspace,
)
from yleum_api.models.snapshot import Snapshot
from yleum_api.services import repo
from yleum_api.services.agent_progress import bounded_redacted_diagnostic
from yleum_api.services.functional_gate import Check, FunctionalVerdict, summarize
from yleum_api.services.generation.continuation import SourceNoveltyTracker, source_fingerprint
from yleum_api.services.generation.meal_acceptance_receipts import (
    MealDriver,
    require_meal_observation,
)
from yleum_api.services.generation.notes_acceptance_receipts import require_notes_observation
from yleum_api.services.generation.recovery_acceptance import require_coordinator_acceptance
from yleum_api.services.generation.recovery_actions import recovery_binding
from yleum_api.services.generation.recovery_contract import RecoveryContractError, RecoveryStateV3
from yleum_api.services.generation.recovery_requirements import load_compiler_witness
from yleum_api.services.generation.source_error_classification import (
    SourceFailure,
    classify_source_failure,
    has_truncated_test_assertion,
    source_check_is_repairable,
)
from yleum_api.services.generation_deadline import (
    MIN_PROVIDER_WINDOW_SECONDS,
    MIN_SOURCE_REPAIR_SECONDS,
    generation_deadline,
    is_restoration_adaptation,
    note_proof_sealed,
    note_proof_settled,
    note_repair_stage_started,
    source_edit_deadline,
)
from yleum_api.services.generation_metrics import (
    GenerationPhase,
    increment_generation_counter,
    log_finalization_outcome,
    record_phase_finished,
    record_phase_started,
    record_terminal_reason,
)
from yleum_api.services.generation_runs import terminalize_generation_run_locked
from yleum_api.services.max_behavior_proof import (
    BehaviorProofError,
    ControllerBehaviorDriver,
    freeze_for_finalization,
    require_candidate_behavior,
    require_saved_candidate_behavior,
)
from yleum_api.services.max_generation_contract import (
    _is_product_source,
    is_api_only_request,
    max_source_completion_gap,
)
from yleum_api.services.max_project_kit import MAX_SECURITY_LOCKED_FILES
from yleum_api.services.max_runtime_probe import MaxRuntimeProbe
from yleum_api.services.notes_acceptance_browser import NotesDriver
from yleum_api.services.orchestrator_client import (
    OrchestratorMachineInventoryUnavailable,
    OrchestratorUnavailable,
    ProjectCellAgentOperationStatus,
    ProjectCellWorkspaceIdentity,
    RestorationAdaptationProof,
    RestorationAdaptationWorkspace,
)
from yleum_api.services.project_cell_activity import (
    ActivityKind,
    ActivityStart,
    ActivityState,
    ProjectCellActivityConflict,
    finish_activity,
    heartbeat_activity,
    reconcile_activity,
    run_with_activity_lease,
    start_activity,
)
from yleum_api.services.project_cell_candidates import prepare_candidate, promote_candidate
from yleum_api.services.project_cell_errors import (
    PROTECTED_ENVIRONMENT_RECOVERY_REQUIRED,
    ProjectCellInfrastructureError,
)
from yleum_api.services.project_cell_executor import (
    FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION,
    FailedFullBuildEnvironmentTransition,
    FullBuildStartupTransition,
    ProjectCellCommandObservation,
    ProjectCellCommandRole,
    ProjectCellExecutorHandle,
    ProjectCellExecutorUnavailable,
    _full_build_response_identities,
    failed_full_build_environment_transition,
)
from yleum_api.services.project_cell_proofs import (
    ProjectCellProofConflict,
    ProofDimension,
    ProofIdentity,
    ProofOutcome,
    create_proof_identity,
    failure_detail_excerpt,
    find_proof_result,
    record_proof_result,
)
from yleum_api.services.promotion_permit import (
    MAX_FULL_BUILD_CONTRACT_VERSION,
    PromotionPermit,
    PromotionPermitError,
    canonical_files_digest,
    issue_promotion_permit,
    release_receipt_digest,
    release_receipt_matches,
    release_receipt_ref,
    require_promotion_permit,
    workspace_revision_digest,
)
from yleum_api.services.restoration_adaptation import restoration_probe_source_gap
from yleum_api.services.versioning_capabilities import capability_gap

_MAX_DETAIL_BYTES = 4096
# A repair is one model turn plus a build; starting it with less time only burns the rest.
_MAX_AUTONOMOUS_REPAIRS = 5
_MAX_REPAIR_STRATEGIES_WITHOUT_PROGRESS = 3
# How often the watchdog looks again while a sealed hand-off runs under its own ceiling.
_SEALED_RECHECK_SECONDS = 15.0
_FULL_BUILD_DETAIL_PREFIX = f"[build-contract:{MAX_FULL_BUILD_CONTRACT_VERSION}]"
_PRODUCT_TEST_FAILURE_MARKER = "[source-repair:product-test]"
_PRODUCT_TEST_REPAIR_INSTRUCTION = (
    "Product test failed after compilation. Verify the actual primary action and repair its "
    "implementation or the test assumption. Keep meaningful assertions."
)
_FAST_CHECK_DEPENDENCY = "[fast-check-dependency]"
_RUNTIME_SOURCE_FAILURE = "[runtime-source-failure]\n"
_VERIFICATION_RETRY_DELAYS = (0.0, 1.0, 3.0)
_REPAIR_SETTLEMENT_SECONDS = 5.0
_RELEASE_DEPENDENCY_CHECKS = frozenset({
    "signed_preview_session", "security gate executed", "transport_security",
    "signed preview transport unavailable",
})


def _product_source_fingerprint(files: Mapping[str, str]) -> str:
    return source_fingerprint({
        path: source for path, source in files.items()
        if path not in MAX_SECURITY_LOCKED_FILES
        and (_is_product_source(path) or path == "src/app/globals.css")
    })


def _completed_repair_fingerprint(
    files: Mapping[str, str], interrupted_product: str, completed: bool,
) -> str | None:
    if completed and _product_source_fingerprint(files) != interrupted_product:
        return source_fingerprint(files)
    return None
_FULL_BUILD_STARTUP_TRANSITION = "[full-build-startup-transition:v1]"
_FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION = FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION


class _SourceCheckOptions(TypedDict, total=False):
    source_preflight: Callable[[], Awaitable[str | None]]
    interrupted_source_reason: str
    preview_build: bool
    accept_failed_product_test: bool


async def _discard_event(
    _event_type: str,
    _payload: Mapping[str, object],
) -> None:
    return None


class MaxFinalizationConflict(RuntimeError):
    """The durable checkpoint no longer belongs to the active fenced identity."""


class MaxVerificationUnavailable(ProjectCellInfrastructureError):
    """A check could not produce a verdict for the current candidate."""

    def __init__(
        self, phase: GenerationPhase, detail: str, *, operation_id: UUID | None = None,
    ) -> None:
        self.phase = phase
        self.detail = bounded_redacted_diagnostic(detail, max_bytes=1024)
        super().__init__("MAX_VERIFICATION_UNAVAILABLE", operation_id)

    def __str__(self) -> str:
        return f"{self.code}: {self.phase.value}: {self.detail}"


class AdaptationBaselineUnavailable(RuntimeError):
    """A recognised adaptation lost the draft it must be compared with (AV06.1).

    Without that baseline no capability can be proven preserved, so the run
    fails instead of passing on "no differences found"."""


class AdaptationActivationRecoveryRequired(RuntimeError):
    """A sealed adaptation proof owns the candidate until forward recovery."""


class MaxFinalizationStatus(StrEnum):
    NEEDS_EDIT = "needs_edit"
    ACTIVATING = "activating"
    COMPLETE = "complete"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class MaxFinalizationCheckpoint:
    generation_run_id: UUID
    workspace_id: UUID
    proof_key: str
    phase: GenerationPhase
    operation_id: UUID | None
    candidate_id: UUID | None
    acceptance_id: str

    def to_json(self) -> dict[str, object]:
        return {
            "generation_run_id": str(self.generation_run_id),
            "workspace_id": str(self.workspace_id),
            "proof_key": self.proof_key,
            "phase": self.phase.value,
            "operation_id": str(self.operation_id) if self.operation_id else None,
            "candidate_id": str(self.candidate_id) if self.candidate_id else None,
            "acceptance_id": self.acceptance_id,
        }


@dataclass(frozen=True, slots=True)
class ProofBundle:
    identity: ProjectCellProof
    bootstrap: ProjectCellProofResult | None = None
    fast_check: ProjectCellProofResult | None = None
    full_build: ProjectCellProofResult | None = None
    runtime: ProjectCellProofResult | None = None
    release: ProjectCellProofResult | None = None
    permit: PromotionPermit | None = None

    def release_checks(self, *, require_max_data: bool) -> list[Check]:
        checks = [
            _result_check("typecheck", self.full_build),
            _result_check("runtime", self.runtime),
        ]
        if self.release is not None:
            checks.append(_result_check("release", self.release))
        return checks


@dataclass(frozen=True, slots=True)
class MaxFinalizationOutcome:
    status: MaxFinalizationStatus
    checkpoint: MaxFinalizationCheckpoint
    proof: ProofBundle
    redacted_detail: str


def _source_result_signature(result: ProjectCellProofResult) -> tuple[object, ...]:
    return (
        result.id, result.proof_id, result.workspace_id, result.dimension,
        result.dimension_key, result.operation_id, result.outcome, result.artifact_ref,
        result.detail_digest, result.redacted_detail,
    )


@dataclass(frozen=True, slots=True)
class _TransientSourceReceipt:
    result: ProjectCellProofResult
    observation: ProjectCellCommandObservation
    signature: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class _LocalActivityStatus:
    state: str
    phase: str
    heartbeat_at: datetime
    log_bytes: int = 0
    terminal_response: None = None


def _result_check(name: str, result: ProjectCellProofResult | None) -> Check:
    return Check(
        name,
        result is not None and result.outcome == ProofOutcome.GREEN.value,
        result.redacted_detail[:240] if result is not None else "proof missing",
    )


def _artifact_digest(result: ProjectCellProofResult) -> str:
    ref = result.artifact_ref or ""
    digest = ref.rsplit("/", 1)[-1]
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise MaxFinalizationConflict("proof artifact is not content-addressed")
    return digest


def _content_digest(label: str, *parts: str) -> str:
    payload = "\0".join((label, *parts)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _confirmed_build_source_error(
    observation: ProjectCellCommandObservation, identity: ProofIdentity,
    files: Mapping[str, str] | None = None,
) -> bool:
    """Classify only a finished compiler rejection of the verified frozen files."""
    finished = (
        not observation.ok and not observation.timed_out
        and observation.role is ProjectCellCommandRole.FULL_BUILD
        and observation.before == identity and observation.after == identity
    )
    return bool(classify_source_failure(
        observation.redacted_detail, files=files or {}, command_finished=finished,
        frozen_source_sha256=identity.workspace_revision,
    ).allowed_paths)


def _repairable_build_failure(failure: SourceFailure) -> bool:
    return bool(failure.allowed_paths) or failure.kind == "test_assertion"


def _versioned_build_detail(
    detail: str, *, source_repair: bool = False, product_test_failed: bool = False,
) -> str:
    # Always prepend the decision: raw command text cannot forge this first line.
    decision = "confirmed" if source_repair else "unconfirmed"
    prefix = (
        _FULL_BUILD_DETAIL_PREFIX + "\n" + _PRODUCT_TEST_FAILURE_MARKER if product_test_failed
        else _FULL_BUILD_DETAIL_PREFIX + f"\n[source-repair:{decision}]"
    )
    return prefix + ("\n" + detail if detail else "")


def preview_product_test_failed(result: ProjectCellProofResult | None) -> bool:
    return (
        result is not None and result.outcome == ProofOutcome.GREEN.value
        and result.redacted_detail.startswith("[build-contract:")
        and result.redacted_detail.split("\n", 2)[1:2] == [_PRODUCT_TEST_FAILURE_MARKER]
    )


def _current_build_result(result: ProjectCellProofResult, artifact_digest: str) -> bool:
    if not result.redacted_detail.startswith(_FULL_BUILD_DETAIL_PREFIX):
        return False
    if result.outcome == ProofOutcome.RED.value:
        return True
    return result.artifact_ref == f"build/sha256/{artifact_digest}"


def _adaptation_proof_capability_gap(
    bundle: object,
    capabilities: Mapping[str, object],
) -> str | None:
    from yleum_api.services.restoration_adaptation import has_current_adaptation_contract

    if not has_current_adaptation_contract(bundle):
        return "adaptation_proof_unavailable: immutable preservation contract"
    if capabilities.get("restoration_adaptation_database_copy_v1") is not True:
        return "adaptation_proof_unavailable: isolated database copy"
    if capabilities.get("restoration_adaptation_proof_v1") is not True:
        return "adaptation_proof_unavailable: schema, CRUD, reload and owner isolation"
    return None


def primary_action_preview(
    coordinator: MaxFinalizationCoordinator | None, prompt: str, *, reviewed: bool,
) -> bool:
    if coordinator is None or reviewed or is_api_only_request(prompt):
        return False
    first_build = getattr(coordinator, "first_product_build", None)
    continuation = getattr(coordinator, "continuation", None)
    if first_build is False or continuation is None:
        return bool(first_build)
    # A recovery driver also knows which runs require whole-request evidence.
    return bool(getattr(continuation, "primary_action_only", False))


class MaxFinalizationCoordinator:
    """Own every deterministic step after the edit loop for one generation."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        generation_run_id: UUID,
        project_id: UUID,
        project_slug: str,
        executor: ProjectCellExecutorHandle,
        emit: Callable[[str, Mapping[str, object]], Awaitable[None]] | None = None,
        behavior_driver: ControllerBehaviorDriver | NotesDriver | MealDriver | None = None,
        continuation: ExecutionDriver | None = None,
    ) -> None:
        if executor.current_identity is None or executor.run_role is None:
            raise ValueError("identity-aware Project Cell executor is required")
        if executor.runtime_probe is None:
            raise ValueError("Project Cell runtime proof is required")
        if executor.operation_status is None:
            raise ValueError("Project Cell operation status is required")
        self.session_factory = session_factory
        self.generation_run_id = generation_run_id
        self.project_id = project_id
        self.project_slug = project_slug
        self.executor = executor
        self.behavior_driver = behavior_driver
        self.continuation = continuation
        self.first_product_build: bool | None = None
        self.emit = emit or _discard_event
        self.checkpoint_verification_candidate: (
            Callable[[dict[str, str], str], Awaitable[None]] | None
        ) = None
        self._last_files: dict[str, str] | None = None
        self._last_prompt: str | None = None
        self._transient_source_receipts: dict[UUID, _TransientSourceReceipt] = {}

    async def _adaptation_capability_gap(self, files: Mapping[str, str]) -> str | None:
        """AV06: an adaptation run must keep every route the draft had before it.

        Ordinary generations (no adaptation bundle) are never gated. A recognised
        adaptation whose baseline is missing, foreign or unreadable raises
        :class:`AdaptationBaselineUnavailable` (FV030/FV031)."""
        async with self.session_factory() as session:
            run = await session.get(GenerationRun, self.generation_run_id)
            state = run.agent_state if run is not None else None
            bundle = state.get("restoration_adaptation") if isinstance(state, dict) else None
            if not isinstance(bundle, dict):
                return None
            proof_gap = _adaptation_proof_capability_gap(bundle, self.executor.capabilities)
            if (
                proof_gap
                == "adaptation_proof_unavailable: schema, CRUD, reload and owner isolation"
                and self.executor.prove_restoration_adaptation is not None
            ):
                # The immutable preservation proof is produced only after the
                # candidate build/runtime/release evidence is frozen.
                proof_gap = None
            if proof_gap is not None:
                raise AdaptationBaselineUnavailable(proof_gap)
            raw_id = bundle.get("base_draft_snapshot_id")
            try:
                snapshot_id = UUID(str(raw_id))
            except (TypeError, ValueError) as exc:
                raise AdaptationBaselineUnavailable(
                    "baseline_unavailable: adaptation has no base draft snapshot"
                ) from exc
            snapshot = await session.get(Snapshot, snapshot_id)
        if snapshot is None:
            raise AdaptationBaselineUnavailable("baseline_unavailable: base draft snapshot is gone")
        if snapshot.project_id != self.project_id:
            raise AdaptationBaselineUnavailable(
                "baseline_unavailable: base draft snapshot belongs to another project"
            )
        try:
            before = await asyncio.to_thread(repo.read_files, self.project_id, snapshot.commit_sha)
        except Exception as exc:
            raise AdaptationBaselineUnavailable(
                "baseline_unavailable: base draft source cannot be read"
            ) from exc
        if not before:
            raise AdaptationBaselineUnavailable("baseline_unavailable: base draft source is empty")
        return capability_gap(before, files)

    async def _raise_persisted_infrastructure_failure(self) -> None:
        # A restart or edited source cannot make a protected controller failure
        # repairable by the model. Only a new generation after operator recovery
        # can attempt this infrastructure again.
        async with self.session_factory() as session:
            operation_id = await session.scalar(
                select(ProjectCellActivityLease.operation_id)
                .where(
                    ProjectCellActivityLease.workspace_id == self.executor.workspace_id,
                    ProjectCellActivityLease.generation_run_id == self.generation_run_id,
                    ProjectCellActivityLease.state == ActivityState.FAILED.value,
                    ProjectCellActivityLease.redacted_diagnostic
                    == PROTECTED_ENVIRONMENT_RECOVERY_REQUIRED,
                )
                .order_by(ProjectCellActivityLease.started_at)
                .limit(1)
            )
        if operation_id is not None:
            raise ProjectCellInfrastructureError(
                PROTECTED_ENVIRONMENT_RECOVERY_REQUIRED, operation_id
            )

    async def source_edit_deadline(self, *, repair: bool = False) -> datetime | None:
        continuation: ExecutionDriver | None = getattr(self, "continuation", None)
        if continuation is not None and isinstance(continuation.state, RecoveryStateV3):
            return continuation.soft_edit_deadline(None)
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            if repair and run.status == "cancel_requested":
                raise asyncio.CancelledError
            deadline = generation_deadline(run).at
        return source_edit_deadline(
            deadline, started_at=run.started_at or run.created_at,
            reserve_seconds=180 if repair else 300,
        ) if deadline is not None else None

    async def _reconcile_tool_commands(self) -> None:
        from yleum_api.services.generation import recovery_tool_receipts
        from yleum_api.services.generation.recovery_reconciliation import _TOOL_EFFECT

        driver = getattr(self, "continuation", None)
        cursor = _TOOL_EFFECT.get()
        if driver is None or cursor is None or not cursor.reconcile_only:
            return
        try:
            consumed = False
            while True:
                target = await recovery_tool_receipts.command_role_target(
                    self.session_factory, run_id=self.generation_run_id, project_id=self.project_id,
                    user_id=driver.state.identity.user_id, allow_missing=consumed,
                )
                if target is None:
                    break
                operation_id, role = target
                run_role = self.executor.run_role
                assert run_role is not None
                # Consume each original receipt before any new current-fence check.
                # These historical observations never enter the proof ledger.
                await run_role(ProjectCellCommandRole(role), operation_id)
                consumed = True
            cursor.reconcile_only = False
        except Exception:
            await driver.wait()

    async def fast_check(self) -> ProjectCellProofResult:
        await self._reconcile_tool_commands()
        await self._raise_persisted_infrastructure_failure()
        if self.executor.prove_restoration_adaptation is not None:
            return await self._adaptation_fast_check()
        bootstrap, identity, proof = await self._normal_bootstrap()
        if bootstrap.outcome != ProofOutcome.GREEN.value:
            return bootstrap
        result = await self._find(proof, ProofDimension.FAST_CHECK)
        if result is not None and not self._fast_check_unavailable(result):
            await self._counter("proof_hit")
            return result
        return await self._run_fast_check(proof, identity, result)

    async def _run_fast_check(
        self, proof: ProjectCellProof, identity: ProofIdentity,
        result: ProjectCellProofResult | None,
    ) -> ProjectCellProofResult:
        for delay in (0, 1):
            if delay:
                await asyncio.sleep(delay)
            result = await self._run_role_result(
                proof=proof,
                identity=identity,
                dimension=ProofDimension.FAST_CHECK,
                role=ProjectCellCommandRole.FAST_CHECK,
                phase=GenerationPhase.FAST_CHECK,
                retry_after=result.operation_id if result is not None else None,
            )
            if not self._fast_check_unavailable(result):
                return result
        assert result is not None
        raise MaxVerificationUnavailable(GenerationPhase.FAST_CHECK, result.redacted_detail)

    @staticmethod
    def _fast_check_unavailable(result: ProjectCellProofResult) -> bool:
        return (
            result.outcome == ProofOutcome.RED.value
            and result.redacted_detail.startswith(_FAST_CHECK_DEPENDENCY)
        )

    async def retired_fast_check(self) -> ProjectCellProofResult:
        """Complete only the exact compiler role saved after retiring a native frame."""
        from yleum_api.services.generation.recovery_pipeline import pending_retired_compiler_role
        from yleum_api.services.generation.recovery_reconciliation import tool_effect_scope

        driver = self.continuation
        if driver is None or self.executor.prove_restoration_adaptation is not None:
            raise MaxFinalizationConflict("retired compiler needs an ordinary owned continuation")
        owned = await pending_retired_compiler_role(driver)
        if owned is None:
            return await self.fast_check()
        await self._raise_persisted_infrastructure_failure()
        pending, effect = owned
        role = ProjectCellCommandRole(pending.role)
        bootstrap = role is ProjectCellCommandRole.BOOTSTRAP
        dimension = ProofDimension.BOOTSTRAP if bootstrap else ProofDimension.FAST_CHECK
        phase = GenerationPhase.PREPARE if bootstrap else GenerationPhase.FAST_CHECK
        binding = driver.state.binding
        with tool_effect_scope(effect):
            if effect.reconcile_only:
                run_role = self.executor.run_role
                assert run_role is not None
                observation = await run_role(role, pending.operation_id)
            else:
                current = await self._identity()
                if recovery_binding(current) != binding:
                    raise MaxFinalizationConflict("retired compiler workspace changed")
                if self._role_operation_id(current, role) != pending.operation_id:
                    raise MaxFinalizationConflict("retired compiler operation changed")
                observation = await self._execute_role_activity(
                    identity=current, dimension=dimension, role=role, phase=phase,
                    operation_id=pending.operation_id,
                )
        identity = observation.before
        if (
            observation.role is not role or observation.operation_id != pending.operation_id
            or self._role_operation_id(identity, role) != pending.operation_id
            or recovery_binding(identity) != binding
            or recovery_binding(observation.after) != binding
            or await self._identity() != observation.after
            or (not bootstrap and observation.after != identity)
        ):
            raise MaxFinalizationConflict("retired compiler observation changed")
        proof = await self._proof(identity)
        if bootstrap:
            result, _, _ = await self._record_bootstrap_observation(
                proof, identity, observation, retained_compiler=True,
            )
            return await self.fast_check() if result.outcome == ProofOutcome.GREEN.value else result
        result, _, _ = await self._record_role_observation(
            proof=proof, identity=identity, dimension=dimension, observation=observation,
            retained_compiler=True,
        )
        return result

    async def ensure_bootstrap(self) -> ProjectCellProofResult | None:
        """Check the current platform proof without compiling unfinished product code."""
        await self._reconcile_tool_commands()
        await self._raise_persisted_infrastructure_failure()
        if self.executor.prove_restoration_adaptation is not None:
            # A historical database is owned by the explicit adaptation protocol.
            return None
        bootstrap, _identity, _proof = await self._normal_bootstrap()
        return bootstrap

    async def _normal_bootstrap(
        self,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        identity = await self._normal_fast_check_identity()
        proof = await self._proof(identity)
        bootstrap = await self._find(proof, ProofDimension.BOOTSTRAP)
        if bootstrap is None:
            bootstrap, identity, proof = await self._run_bootstrap(proof, identity)
        else:
            await self._counter("proof_hit")
        return bootstrap, identity, proof

    async def finalize(
        self,
        *,
        files: Mapping[str, str],
        prompt: str,
        source_preflight: Callable[[], Awaitable[str | None]] | None = None,
        interrupted_source_reason: str | None = None,
        preview_build: bool = False,
        accept_failed_product_test: bool = False,
    ) -> MaxFinalizationOutcome:
        await self._raise_persisted_infrastructure_failure()
        try:
            behavior_contract = await freeze_for_finalization(self, prompt)
            if (
                self.executor.prove_restoration_adaptation is not None
                and behavior_contract is not None
            ):
                raise BehaviorProofError("BEHAVIOR_ADAPTATION_ADAPTER_UNSUPPORTED")
        except BehaviorProofError as error:
            identity = await self._identity()
            proof = await self._proof(identity)
            return await self._outcome(
                MaxFinalizationStatus.FAILED,
                self._checkpoint(identity, GenerationPhase.RUNTIME_PROBE),
                ProofBundle(identity=proof),
                error.code,
            )
        if self.executor.prove_restoration_adaptation is not None:
            return await self._finalize_adaptation(files=files, prompt=prompt)
        preview_build = (
            preview_build and behavior_contract is None and not is_api_only_request(prompt)
        )
        self._last_files = dict(files)
        self._last_prompt = prompt
        identity = await self._identity()
        if workspace_revision_digest(files) != identity.workspace_revision:
            raise MaxFinalizationConflict("source files do not match the active workspace revision")
        proof = await self._proof(identity)
        checkpoint = self._checkpoint(identity, GenerationPhase.PREPARE)
        primary_action_only = primary_action_preview(
            self, prompt, reviewed=behavior_contract is not None,
        )
        source_gap = max_source_completion_gap(
            prompt, files, portable=True, primary_action_only=primary_action_only,
            allow_unconfirmed_preview=preview_build and primary_action_only,
        )
        if source_gap is None:
            try:
                source_gap = await self._adaptation_capability_gap(files)
            except AdaptationBaselineUnavailable as exc:
                # Not repairable by the model: no baseline, no proof, no promotion.
                outcome = await self._outcome(
                    MaxFinalizationStatus.FAILED,
                    self._checkpoint(identity, GenerationPhase.EDIT),
                    ProofBundle(identity=proof),
                    str(exc),
                )
                await self._log_terminal(outcome)
                return outcome
        if source_gap is None and source_preflight is not None:
            source_gap = await source_preflight()
        if source_gap is not None:
            return await self._outcome(
                MaxFinalizationStatus.NEEDS_EDIT,
                self._checkpoint(identity, GenerationPhase.EDIT),
                ProofBundle(identity=proof),
                source_gap,
            )
        preview_diagnostic = (
            max_source_completion_gap(prompt, files, portable=True, primary_action_only=True)
            if preview_build and primary_action_only else None
        )

        if source_preflight is not None:
            # FULL_BUILD may commit SQL before compiling. Require a non-mutating
            # green compiler/test receipt for the current candidate, after each repair.
            check = await self.fast_check()
            identity = await self._identity()
            if workspace_revision_digest(files) != identity.workspace_revision:
                raise MaxFinalizationConflict("source changed during finalization preflight")
            proof = await self._proof(identity)
            if check.proof_id != proof.id:
                raise MaxFinalizationConflict("finalization preflight receipt is stale")
            checkpoint = self._checkpoint(identity, GenerationPhase.PREPARE)
            if check.outcome != ProofOutcome.GREEN.value:
                bundle = ProofBundle(identity=proof, fast_check=check)
                is_source_check = check.dimension == ProofDimension.FAST_CHECK.value
                failure = await self.source_failure(check) if is_source_check else None
                if failure is not None and source_check_is_repairable(
                    check.dimension, check.outcome, check.redacted_detail, failure,
                ):
                    return await self._outcome(
                        MaxFinalizationStatus.NEEDS_EDIT,
                        self._checkpoint(identity, GenerationPhase.FAST_CHECK, check.operation_id),
                        bundle, check.redacted_detail,
                    )
                return await self._failed(
                    identity, proof,
                    GenerationPhase.FAST_CHECK if is_source_check else GenerationPhase.PREPARE,
                    check, check.redacted_detail,
                    bundle=bundle,
                )
            if check.dimension != ProofDimension.FAST_CHECK.value:
                raise MaxFinalizationConflict("finalization preflight did not verify source")
            # A first app can earn its verdict from the full build and first-use
            # test even when the coding turn ended before its final message.
            if interrupted_source_reason and not primary_action_only:
                return await self._outcome(
                    MaxFinalizationStatus.NEEDS_EDIT,
                    self._checkpoint(identity, GenerationPhase.EDIT),
                    ProofBundle(identity=proof),
                    f"The previous turn stopped before completing the request "
                    f"({interrupted_source_reason}). Inspect this draft and finish the "
                    "requested work. A clean compile alone is not completion.",
                )

        await self._phase_started(GenerationPhase.PREPARE, checkpoint)
        bootstrap = await self._find(proof, ProofDimension.BOOTSTRAP)
        if bootstrap is None:
            bootstrap, identity, proof = await self._run_bootstrap(proof, identity)
        else:
            await self._counter("proof_hit")
        if bootstrap.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.PREPARE,
                bootstrap,
                bootstrap.redacted_detail,
            )
        await self._phase_finished(GenerationPhase.PREPARE)

        build = await self._find(proof, ProofDimension.FULL_BUILD)
        refresh_dependents = False
        if build is not None:
            current_files = await self._verified_workspace_files(identity)
            current_digest = canonical_files_digest(current_files)
            if not _current_build_result(build, current_digest) or (
                preview_diagnostic is not None and build.outcome == ProofOutcome.GREEN.value
                and not preview_product_test_failed(build)
            ):
                build = None
                refresh_dependents = True
            else:
                self._last_files = current_files
        if build is None:
            before_build = identity
            build, identity, proof = await self._run_full_build_result(
                proof, identity, preview_build=preview_build, preview_diagnostic=preview_diagnostic,
            )
            refresh_dependents = refresh_dependents or identity != before_build
        else:
            await self._counter("proof_hit")
        failed_rebind = build.redacted_detail.startswith(_versioned_build_detail(
            _FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION, source_repair=True,
        ))
        bundle = ProofBundle(
            identity=proof, bootstrap=None if failed_rebind else bootstrap, full_build=build,
        )
        if build.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.FINAL_BUILD,
                build,
                build.redacted_detail,
                bundle=bundle,
            )

        product_test_failed = preview_product_test_failed(build)
        transition_prefix = _versioned_build_detail(
            _FULL_BUILD_STARTUP_TRANSITION, product_test_failed=product_test_failed,
        )
        if build.redacted_detail.startswith(transition_prefix):
            bootstrap, rejected = await self._revalidate_full_build_startup(proof, identity, build)
            bundle = ProofBundle(identity=proof, bootstrap=bootstrap, full_build=build)
            if rejected is not None:
                return await self._failed(
                    identity, proof,
                    GenerationPhase.PREPARE if rejected.dimension == ProofDimension.BOOTSTRAP.value
                    else GenerationPhase.FAST_CHECK,
                    rejected, rejected.redacted_detail, bundle=bundle,
                )

        build_digest = _artifact_digest(build)
        runtime = None
        if not refresh_dependents:
            runtime = await self._find(
                proof,
                ProofDimension.RUNTIME,
                artifact_digest=build_digest,
            )
        if runtime is None:
            if (
                self.checkpoint_verification_candidate is not None
                and self._last_files is not None
                and build.proof_id == proof.id
                and canonical_files_digest(self._last_files) == build_digest
            ):
                await self.checkpoint_verification_candidate(self._last_files, identity.proof_key)
            runtime = await self._run_runtime(
                proof,
                identity,
                build_digest,
                refresh_incompatible=refresh_dependents,
            )
        else:
            await self._counter("proof_hit")
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
        )
        if runtime.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.RUNTIME_PROBE,
                runtime,
                runtime.redacted_detail,
                bundle=bundle,
            )
        if product_test_failed and not (preview_build and accept_failed_product_test):
            return await self._outcome(
                MaxFinalizationStatus.NEEDS_EDIT if preview_build else MaxFinalizationStatus.FAILED,
                self._checkpoint(identity, GenerationPhase.FINAL_BUILD, build.operation_id),
                bundle,
                _PRODUCT_TEST_REPAIR_INSTRUCTION + "\n" + build.redacted_detail,
            )

        release = None
        if not refresh_dependents:
            release = await self._find(
                proof,
                ProofDimension.RELEASE,
                artifact_digest=build_digest,
            )
        if release is not None and not release_receipt_matches(
            release,
            build_digest,
            proof.proof_key,
        ):
            release = None
        if release is None:
            release = await self._record_release(bundle, build_digest)
        else:
            await self._counter("proof_hit")
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
            release=release,
        )
        if release.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.RUNTIME_PROBE,
                release,
                release.redacted_detail,
                bundle=bundle,
            )

        final_files = await self._verified_workspace_files(identity)
        if canonical_files_digest(final_files) != build_digest:
            raise MaxFinalizationConflict("built artifact changed after release proof")
        self._last_files = final_files
        permit = issue_promotion_permit(bundle)
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
            release=release,
            permit=permit,
        )
        try:
            candidate = await self._prepare_and_promote(identity, build, release, permit)
        except BehaviorProofError as error:
            return await self._outcome(
                (
                    MaxFinalizationStatus.NEEDS_EDIT
                    if error.status == "NEEDS_CHANGES"
                    else MaxFinalizationStatus.FAILED
                ),
                self._checkpoint(identity, GenerationPhase.RUNTIME_PROBE),
                replace(bundle, permit=None),
                error.code,
            )
        complete = self._checkpoint(
            identity,
            GenerationPhase.COMPLETE,
            candidate_id=candidate.id,
        )
        await self._phase_started(GenerationPhase.COMPLETE, complete)
        await self._phase_finished(GenerationPhase.COMPLETE)
        outcome = await self._outcome(
            MaxFinalizationStatus.COMPLETE,
            complete,
            bundle,
            "final proof accepted",
        )
        await self._log_terminal(outcome)
        return outcome

    async def finalize_with_repair(
        self,
        *,
        prompt: str,
        repair: Callable[[str], Awaitable[bool | None]],
        repair_source: Callable[[str, SourceFailure], Awaitable[bool | None]] | None = None,
        continuation: ExecutionDriver | None = None,
        source_preflight: Callable[[], Awaitable[str | None]] | None = None,
        max_source_repairs: int | None = None,
        interrupted_source_reason: str | None = None,
        autonomous_source_repair: bool = False,
        preview_build: bool = False,
    ) -> MaxFinalizationOutcome:
        """Verify the current draft and give a source failure a bounded change of strategy."""
        if continuation is not None and not autonomous_source_repair and (
            source_preflight is not None or max_source_repairs is not None
        ):
            raise MaxFinalizationConflict("durable execution has its own verification protocol")
        if autonomous_source_repair:
            max_source_repairs = (
                _MAX_AUTONOMOUS_REPAIRS if max_source_repairs is None else max_source_repairs
            )
        if continuation is not None:
            await continuation.account_work()
        await self._raise_persisted_infrastructure_failure()
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            # The agent's own turn is over: an adaptation's checks and repairs no
            # longer compete with it for one limit.
            note_repair_stage_started(run)
            await session.commit()
        files = await self.executor.snapshot_files()
        progress = SourceNoveltyTracker(files)
        durable = None
        repairs = 0
        no_progress_passes = 0
        product_test_repaired = False
        interrupted_product = (
            _product_source_fingerprint(files) if interrupted_source_reason is not None else None
        )
        completed_repair = None
        if continuation is not None:
            from yleum_api.services.generation.expired_native_finalization import (
                retired_finalization_plan,
            )
            from yleum_api.services.generation.recovery_pipeline import (
                FinalizationProgress,
                _result_from_data,
                pending_source_repair,
                save_finalization_progress,
            )

            raw = continuation.context["completed"].get("finalization_progress")
            durable = (
                FinalizationProgress.model_validate_json(json.dumps(raw))
                if raw is not None
                else FinalizationProgress(source_history=progress.source_history())
            )
            progress = SourceNoveltyTracker.from_source_history(durable.source_history)
            repairs = len(durable.feedback) - int(durable.pending_detail is not None)
            no_progress_passes = durable.no_progress_passes
            interrupted_product = durable.interrupted_product_sha256 or interrupted_product
            completed_repair = durable.completed_repair_sha256
            if durable.no_progress:
                raise MaxFinalizationConflict("source repair made no new progress")
            if durable.pending_detail is not None:
                pending = pending_source_repair(continuation)
                repair_completed = False
                if pending is None or pending.status != "complete":
                    retained_repair = (
                        pending is not None and retired_finalization_plan(continuation) is not None
                        and continuation.restore_frame("native") is not None
                    )
                    fresh_failure = None
                    # The native reader owns any open provider/tool cursor.
                    # A fresh compiler must not change that cursor before replay.
                    if durable.pending_fast_check and not retained_repair:
                        current_check = await self.fast_check()
                        if current_check.dimension != ProofDimension.FAST_CHECK.value:
                            raise MaxFinalizationConflict(
                                "pending repair prerequisite is not confirmed",
                            )
                        if durable.pending_targeted:
                            fresh_failure = SourceFailure()
                            if current_check.outcome == ProofOutcome.RED.value:
                                current_failure = await self.source_failure(current_check)
                                if current_failure is not None:
                                    fresh_failure = current_failure
                        elif (
                            current_check.outcome == ProofOutcome.RED.value
                            and not source_check_is_repairable(
                                current_check.dimension, current_check.outcome,
                                current_check.redacted_detail,
                            )
                        ):
                            # A changed diagnostic must not give a retained broad
                            # tool response authority to write on a new failure.
                            fresh_failure = SourceFailure()
                        await self._grant_initial_repair_window(
                            continuation, current_check,
                            managed_source_gap=durable.pending_detail if source_preflight else None,
                        )
                    elif not retained_repair:
                        fresh_failure = await self.revalidate_pending_repair(
                            targeted=durable.pending_targeted,
                            preview_build=preview_build and durable.pending_detail.startswith(
                                _PRODUCT_TEST_REPAIR_INSTRUCTION + "\n",
                            ),
                        )
                    repair_completed = await self._invoke_source_repair(
                        detail=durable.pending_detail,
                        repair=repair,
                        repair_source=repair_source,
                        failure=fresh_failure,
                        repair_started=pending is not None,
                    )
                elif autonomous_source_repair:
                    repair_completed = _result_from_data(pending.result).done
                files = await self.executor.snapshot_files()
                if autonomous_source_repair and interrupted_product is not None:
                    completed_repair = _completed_repair_fingerprint(
                        files, interrupted_product, repair_completed,
                    )
                # Serialized proof credit is deliberately absent. Historical
                # green receipts cannot buy another repair after a restart.
                novel = progress.observe(files)
                repairs += 1
                no_progress_passes = 0 if novel else no_progress_passes + 1
                durable = durable.model_copy(
                    update={
                        "source_history": progress.source_history(),
                        "pending_detail": None,
                        "pending_targeted": False,
                        "pending_fast_check": False,
                        "no_progress_passes": no_progress_passes,
                        "interrupted_product_sha256": interrupted_product,
                        "completed_repair_sha256": completed_repair,
                        "no_progress": not novel and not autonomous_source_repair,
                    }
                )
                await save_finalization_progress(continuation, durable, consume_repair=True)
                if durable.no_progress:
                    raise MaxFinalizationConflict("source repair made no new progress")
            product_test_repaired = any(
                detail.startswith(_PRODUCT_TEST_REPAIR_INSTRUCTION + "\n")
                for detail in durable.feedback
            )
        options: _SourceCheckOptions = {}
        if source_preflight is not None:
            options["source_preflight"] = source_preflight
        if preview_build:
            options["preview_build"] = True
        outcome: MaxFinalizationOutcome | None = None
        while True:
            if preview_build and product_test_repaired:
                options["accept_failed_product_test"] = True
            if interrupted_source_reason is not None:
                if not autonomous_source_repair or completed_repair != source_fingerprint(files):
                    if source_preflight is not None:
                        options["interrupted_source_reason"] = interrupted_source_reason
                else:
                    options.pop("interrupted_source_reason", None)
            if outcome is None:
                outcome = await self.finalize(files=files, prompt=prompt, **options)
            if not autonomous_source_repair:
                interrupted_source_reason = None
                options.pop("interrupted_source_reason", None)
            if outcome.status is not MaxFinalizationStatus.NEEDS_EDIT:
                if continuation is not None:
                    await continuation.account_work()
                return outcome
            failed_product_test = preview_build and outcome.redacted_detail.startswith(
                _PRODUCT_TEST_REPAIR_INSTRUCTION + "\n",
            )
            if failed_product_test:
                deadline = await self.source_edit_deadline(repair=True)
                minimum = (
                    MIN_PROVIDER_WINDOW_SECONDS
                    if continuation is not None and isinstance(continuation.state, RecoveryStateV3)
                    else MIN_SOURCE_REPAIR_SECONDS
                )
                if (max_source_repairs is not None and repairs >= max_source_repairs) or (
                    deadline is not None
                    and (deadline - datetime.now(UTC)).total_seconds() < minimum
                ) or no_progress_passes >= _MAX_REPAIR_STRATEGIES_WITHOUT_PROGRESS:
                    options["accept_failed_product_test"] = True
                    outcome = None
                    continue
            if max_source_repairs is not None and repairs >= max_source_repairs:
                return outcome
            if no_progress_passes >= _MAX_REPAIR_STRATEGIES_WITHOUT_PROGRESS:
                return outcome
            # Existing proof hits are baseline evidence, not progress from this repair.
            progress.observe(files, verified_receipts=await self._repair_progress_receipts(files))
            targeted = repair_source is not None and outcome.redacted_detail.startswith(
                _FULL_BUILD_DETAIL_PREFIX + "\n[source-repair:confirmed]\n"
            )
            failure = None
            if targeted:
                receipt = outcome.proof.full_build
                if receipt is None:
                    return outcome
                failure = await self.source_failure(receipt)
                if failure is None or not _repairable_build_failure(failure):
                    return outcome
            elif source_preflight is not None and (check := outcome.proof.fast_check) is not None:
                failure = await self.source_failure(check)
                if failure is None:
                    return outcome
                targeted = bool(failure.allowed_paths)
                if targeted and repair_source is None:
                    return outcome
                if not targeted:
                    failure = None
            if continuation is not None:
                assert durable is not None
                durable = durable.model_copy(
                    update={
                        "source_history": progress.source_history(),
                        "feedback": (*durable.feedback, outcome.redacted_detail),
                        "pending_detail": outcome.redacted_detail,
                        "pending_targeted": targeted,
                        "pending_fast_check": autonomous_source_repair and (
                            source_preflight is not None
                            and outcome.proof.full_build is None
                        ),
                        "interrupted_product_sha256": interrupted_product,
                    }
                )
                await save_finalization_progress(continuation, durable)
                await self._grant_initial_repair_window(
                    continuation, outcome.proof.full_build or outcome.proof.fast_check,
                    managed_source_gap=outcome.redacted_detail if source_preflight else None,
                )
            repair_completed = await self._invoke_source_repair(
                detail=outcome.redacted_detail,
                repair=repair,
                repair_source=repair_source,
                failure=failure,
            )
            repairs += 1
            if failed_product_test:
                product_test_repaired = True
            updated = await self.executor.snapshot_files()
            previous_completion = completed_repair
            if autonomous_source_repair and interrupted_product is not None:
                completed_repair = _completed_repair_fingerprint(
                    updated, interrupted_product, repair_completed,
                )
            # A one-shot repair must actually change the draft. A new receipt
            # for identical source cannot turn an incomplete turn into success.
            verified = (
                await self._repair_progress_receipts(updated)
                if max_source_repairs is None else frozenset()
            )
            novel = progress.observe(updated, verified_receipts=verified)
            no_progress_passes = 0 if novel else no_progress_passes + 1
            if continuation is not None:
                assert durable is not None
                durable = durable.model_copy(
                    update={
                        "source_history": progress.source_history(),
                        "pending_detail": None,
                        "pending_targeted": False,
                        "pending_fast_check": False,
                        "no_progress_passes": no_progress_passes,
                        "completed_repair_sha256": completed_repair,
                        "no_progress": not novel and not autonomous_source_repair,
                    }
                )
                await save_finalization_progress(continuation, durable, consume_repair=True)
            if not novel and not autonomous_source_repair:
                return outcome
            if (
                failed_product_test or updated != files or novel
                or completed_repair != previous_completion
            ):
                # A cached result describes only the current source, not an ABA
                # candidate or a tree that was edited during a repair.
                outcome = None
            files = updated

    async def _grant_initial_repair_window(
        self, continuation: ExecutionDriver | None, receipt: ProjectCellProofResult | None,
        *, managed_source_gap: str | None = None,
    ) -> None:
        from yleum_api.services.generation.recovery_clock import grant_window

        if continuation is None or not isinstance(continuation.state, RecoveryStateV3):
            return
        receipt_id = (
            receipt.id
            if receipt is not None and receipt.outcome == ProofOutcome.RED.value
            else None
        )
        if receipt_id is None and managed_source_gap is None:
            return
        await continuation.account_work()
        if await grant_window(
            continuation,
            repair_receipt_id=receipt_id,
            managed_source_gap=managed_source_gap if receipt_id is None else None,
        ):
            await continuation.wait()

    async def _invoke_source_repair(
        self,
        *,
        detail: str,
        repair: Callable[[str], Awaitable[bool | None]],
        repair_source: Callable[[str, SourceFailure], Awaitable[bool | None]] | None,
        failure: SourceFailure | None,
        repair_started: bool = False,
    ) -> bool:
        continuation: ExecutionDriver | None = getattr(self, "continuation", None)
        from yleum_api.services.generation.expired_native_finalization import (
            retired_finalization_plan,
            retired_repair_edit_deadline,
        )

        retired = retired_finalization_plan(continuation) if continuation is not None else None
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            if run.status == "cancel_requested":
                raise asyncio.CancelledError
            deadline = generation_deadline(run).at
            minimum = (
                MIN_PROVIDER_WINDOW_SECONDS
                if continuation is not None and isinstance(continuation.state, RecoveryStateV3)
                and not repair_started
                and not is_restoration_adaptation(run)
                else MIN_SOURCE_REPAIR_SECONDS
            )
        if deadline is None:
            raise MaxFinalizationConflict(
                "sealed restoration adaptation cannot enter a source repair"
            )
        repair_end = source_edit_deadline(
            deadline,
            started_at=run.started_at or run.created_at,
            reserve_seconds=180,
        )
        if continuation is not None:
            repair_end = continuation.soft_edit_deadline(repair_end) or repair_end
        repair_end = retired_repair_edit_deadline(retired, repair_end) or repair_end
        remaining = (repair_end - datetime.now(UTC)).total_seconds()
        if retired is not None and repair_started and continuation is not None:
            if continuation.restore_frame("native") is not None:
                # An expired editing window still permits the original retained
                # GET and receipt reconciliation. The runner retains its edit cutoff.
                remaining = max(remaining, minimum)
        if remaining < minimum:
            if continuation is not None and retired is None:
                await continuation.soft_boundary(exhausted=True)
            raise TimeoutError("generation deadline exceeded before source repair")
        repair_window = asyncio.timeout(remaining)
        try:
            async with repair_window:
                if failure is not None:
                    if repair_source is None:
                        raise MaxFinalizationConflict("fresh source repair guard is unavailable")
                    return await repair_source(detail, failure) is True
                return await repair(detail) is True
        except TimeoutError as exc:
            # A timeout inside the repair can also leave a controller command in flight.
            await self._settle_timed_out_source_repair()
            if not repair_window.expired():
                raise
            if continuation is not None and retired is None:
                await continuation.soft_boundary(exhausted=True)
            raise TimeoutError("generation deadline exceeded during source repair") from exc

    async def _settle_timed_out_source_repair(self) -> None:
        """A cancelled HTTP await does not stop the controller's compiler.

        Consume only its existing terminal observation before allowing rollback.
        An unknown or still-running writer preserves the draft and its lease;
        this path never executes a command or grants a green compiler proof.
        """
        def owned_workspace(
            workspace: ProjectCellWorkspace | None, run: GenerationRun, *, fence: int | None = None,
        ) -> ProjectCellWorkspace:
            if (
                workspace is None or workspace.project_id != self.project_id
                or workspace.owner_id != run.user_id or workspace.generation_run_id != run.id
                or workspace.deleted_at is not None
                or (fence is not None and workspace.fencing_epoch != fence)
            ):
                raise MaxFinalizationConflict("repair settlement workspace changed")
            return workspace

        phase = GenerationPhase.FAST_CHECK
        operation_id: UUID | None = None
        try:
            async with asyncio.timeout(_REPAIR_SETTLEMENT_SECONDS):
                async with self.session_factory() as session:
                    run = await self._locked_run(session)
                    workspace = owned_workspace(
                        await session.get(ProjectCellWorkspace, self.executor.workspace_id), run,
                    )
                    fence = workspace.fencing_epoch
                    leases = (await session.scalars(select(ProjectCellActivityLease).where(
                        ProjectCellActivityLease.workspace_id == workspace.id,
                        ProjectCellActivityLease.kind == ActivityKind.COMMAND.value,
                        ProjectCellActivityLease.state == ActivityState.ACTIVE.value,
                    ))).all()
                    pending: list[ActivityStart] = []
                    for activity in leases:
                        if (
                            activity.generation_run_id != run.id or activity.fencing_epoch != fence
                            or activity.proof_key is None
                        ):
                            raise MaxFinalizationConflict("repair settlement activity changed")
                        pending.append(ActivityStart(
                            operation_id=activity.operation_id, workspace_id=activity.workspace_id,
                            generation_run_id=activity.generation_run_id, kind=ActivityKind.COMMAND,
                            fencing_epoch=activity.fencing_epoch, deadline_at=activity.deadline_at,
                            proof_key=activity.proof_key, phase=activity.phase,
                        ))
                for lease in pending:
                    operation_id = lease.operation_id
                    poll = self.executor.operation_status
                    assert poll is not None
                    status = await poll(lease.operation_id)
                    response = status.terminal_response
                    if (
                        status.operation_id != lease.operation_id
                        or status.state not in {"completed", "failed", "timed_out", "cancelled"}
                        or response is None or response.operation_id != lease.operation_id
                    ):
                        raise MaxFinalizationConflict("repair command outcome remains pending")
                    identity = await self._identity()
                    expected = ProjectCellWorkspaceIdentity(
                        workspace_revision=identity.workspace_revision,
                        dependency_digest=identity.dependency_digest,
                        schema_data_digest=identity.schema_data_digest,
                        cell_manifest_digest=identity.cell_manifest_digest,
                        environment_digest=identity.base_image_digest,
                        build_config_digest=identity.build_config_digest,
                    )
                    if (
                        identity.fencing_epoch != lease.fencing_epoch
                        or identity.proof_key != lease.proof_key
                        or response.before_identity != expected
                        or response.after_identity != expected
                    ):
                        raise MaxFinalizationConflict("repair command source identity changed")
                    async with self.session_factory() as session:
                        run = await self._locked_run(session)
                        owned_workspace(
                            await session.get(ProjectCellWorkspace, lease.workspace_id),
                            run, fence=fence,
                        )

                    async def observed_status(
                        _operation_id: UUID, observed: ProjectCellAgentOperationStatus = status,
                    ) -> ProjectCellAgentOperationStatus:
                        return observed

                    await reconcile_activity(
                        session_factory=self.session_factory, workspace_id=lease.workspace_id,
                        operation_id=lease.operation_id, poll_status=observed_status,
                        expected_lease=lease,
                    )
        except Exception as exc:
            raise MaxVerificationUnavailable(
                phase, "source repair stopped; existing command settlement remains unconfirmed",
                operation_id=operation_id,
            ) from exc

    async def revalidate_pending_repair(
        self, *, targeted: bool, preview_build: bool = False,
    ) -> SourceFailure | None:
        """Obtain current compiler authority without acceptance or promotion."""
        bootstrap = await self.fast_check()
        if bootstrap.dimension == ProofDimension.BOOTSTRAP.value and bootstrap.outcome != "green":
            raise MaxFinalizationConflict("pending repair prerequisite is not confirmed")
        identity = await self._identity()
        if self.executor.prove_restoration_adaptation is not None:
            proof = self._transient_proof(identity)
            result, identity, proof = await self._adaptation_role_result(
                identity=identity,
                proof=proof,
                dimension=ProofDimension.FULL_BUILD,
                role=ProjectCellCommandRole.FULL_BUILD,
            )
        else:
            proof = await self._proof(identity)
            found = await self._find(proof, ProofDimension.FULL_BUILD)
            if found is None and preview_build:
                found, identity, proof = await self._run_full_build_result(
                    proof, identity, preview_build=True,
                )
            elif found is None:
                found = await self._run_role_result(
                    proof=proof,
                    identity=identity,
                    dimension=ProofDimension.FULL_BUILD,
                    role=ProjectCellCommandRole.FULL_BUILD,
                    phase=GenerationPhase.FINAL_BUILD,
                )
            result = found
        if result.outcome == ProofOutcome.GREEN.value:
            if preview_build and not targeted and preview_product_test_failed(result):
                return None
            return SourceFailure()  # Consume retained answer, but grant no source edits.
        failure = await self.source_failure(result)
        if failure is None:
            raise MaxFinalizationConflict("pending repair compiler authority is unavailable")
        await self._grant_initial_repair_window(self.continuation, result)
        if targeted:
            return failure
        outcome = await self._failed(
            identity, proof, GenerationPhase.FINAL_BUILD, result, result.redacted_detail
        )
        return None if outcome.status is MaxFinalizationStatus.NEEDS_EDIT else SourceFailure()

    async def _repair_progress_receipts(self, files: Mapping[str, str]) -> frozenset[str]:
        """Count each verified gate once per source, never diagnostic/operation churn."""
        identity = await self._identity()
        if workspace_revision_digest(files) != identity.workspace_revision:
            return frozenset()
        async with self.session_factory() as session:
            proof = await session.scalar(select(ProjectCellProof).where(
                ProjectCellProof.workspace_id == identity.workspace_id,
                ProjectCellProof.generation_run_id == identity.generation_run_id,
                ProjectCellProof.proof_key == identity.proof_key,
            ))
        if proof is None:
            return frozenset()
        receipts = set()
        loaded_results = {}
        for dimension in (ProofDimension.BOOTSTRAP, ProofDimension.FAST_CHECK):
            result = await self._find(proof, dimension)
            loaded_results[dimension] = result
            if result is not None and result.outcome == ProofOutcome.GREEN.value:
                receipts.add(dimension.value)
        bundle = await self._load_bundle(proof, loaded_results=loaded_results)
        build = bundle.full_build
        if build is None or not _current_build_result(build, canonical_files_digest(files)):
            return frozenset(receipts)
        if build.outcome != ProofOutcome.GREEN.value:
            return frozenset(receipts)
        receipts.add(ProofDimension.FULL_BUILD.value)
        for dimension, result in ((ProofDimension.RUNTIME, bundle.runtime),
                                  (ProofDimension.RELEASE, bundle.release)):
            if result is not None and result.outcome == ProofOutcome.GREEN.value:
                receipts.add(dimension.value)
        return frozenset(receipts)

    @staticmethod
    def _transient_proof(identity: ProofIdentity) -> ProjectCellProof:
        return ProjectCellProof(
            id=uuid5(
                identity.generation_run_id,
                f"adaptation-proof:{identity.workspace_id}:{identity.proof_key}",
            ),
            workspace_id=identity.workspace_id,
            generation_run_id=identity.generation_run_id,
            fencing_epoch=identity.fencing_epoch,
            proof_key=identity.proof_key,
            workspace_revision=identity.workspace_revision,
            dependency_digest=identity.dependency_digest,
            schema_data_digest=identity.schema_data_digest,
            cell_manifest_digest=identity.cell_manifest_digest,
            base_image_digest=identity.base_image_digest,
            toolchain_digest=identity.toolchain_digest,
            resource_profile_version=identity.resource_profile_version,
            build_config_digest=identity.build_config_digest,
        )

    @staticmethod
    def _transient_result(
        *,
        identity: ProofIdentity,
        proof: ProjectCellProof,
        dimension: ProofDimension,
        outcome: ProofOutcome,
        operation_id: UUID,
        detail: str,
        artifact_ref: str | None = None,
        artifact_digest: str | None = None,
    ) -> ProjectCellProofResult:
        detail_text = bounded_redacted_diagnostic(detail, max_bytes=_MAX_DETAIL_BYTES)
        return ProjectCellProofResult(
            id=uuid5(
                operation_id,
                f"adaptation-result:{dimension.value}:{identity.proof_key}",
            ),
            proof_id=proof.id,
            workspace_id=identity.workspace_id,
            dimension=dimension.value,
            dimension_key=identity.dimension_key(
                dimension,
                artifact_digest=(
                    artifact_digest
                    if dimension in {ProofDimension.RUNTIME, ProofDimension.RELEASE}
                    else None
                ),
            ),
            outcome=outcome.value,
            operation_id=operation_id,
            artifact_ref=artifact_ref,
            detail_digest=hashlib.sha256(detail_text.encode("utf-8")).hexdigest(),
            redacted_detail=detail_text,
        )

    async def _adaptation_role_result(
        self,
        *,
        identity: ProofIdentity,
        proof: ProjectCellProof,
        dimension: ProofDimension,
        role: ProjectCellCommandRole,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        run_role = self.executor.run_role
        assert run_role is not None
        operation_id = uuid5(
            self.generation_run_id,
            "adaptation-command:"
            f"{identity.workspace_id}:{identity.fencing_epoch}:{identity.proof_key}:"
            f"{role.value}:{MAX_FULL_BUILD_CONTRACT_VERSION}",
        )
        observation = await run_role(role, operation_id)
        if observation.before != identity:
            raise MaxFinalizationConflict("candidate command started from another proof identity")
        final_identity = observation.after
        final_proof = (
            proof
            if final_identity.proof_key == identity.proof_key
            else self._transient_proof(final_identity)
        )
        changed_frozen_identity = (
            dimension is not ProofDimension.BOOTSTRAP and final_identity != identity
        )
        outcome = (
            ProofOutcome.GREEN
            if observation.ok and not changed_frozen_identity
            else ProofOutcome.RED
        )
        detail = observation.redacted_detail
        if changed_frozen_identity:
            detail = "command changed the frozen candidate proof identity" + (
                "\n" + detail if detail else ""
            )
        artifact_ref = None
        artifact_digest = None
        if dimension is ProofDimension.FULL_BUILD:
            frozen_files = (
                await self._verified_workspace_files(identity)
                if not changed_frozen_identity and not observation.timed_out else {}
            )
            detail = _versioned_build_detail(
                detail, source_repair=_confirmed_build_source_error(
                    observation, identity, frozen_files,
                ),
            )
            if outcome is ProofOutcome.GREEN:
                artifact_files = frozen_files
                artifact_digest = canonical_files_digest(artifact_files)
                artifact_ref = f"build/sha256/{artifact_digest}"
                self._last_files = artifact_files
        result = self._transient_result(
            identity=final_identity if dimension is ProofDimension.BOOTSTRAP else identity,
            proof=final_proof if dimension is ProofDimension.BOOTSTRAP else proof,
            dimension=dimension,
            outcome=outcome,
            operation_id=operation_id,
            detail=detail,
            artifact_ref=artifact_ref,
            artifact_digest=artifact_digest,
        )
        if (
            dimension in {ProofDimension.FAST_CHECK, ProofDimension.FULL_BUILD}
            and observation.operation_id == operation_id and observation.role is role
            and not observation.ok and not observation.timed_out
            and observation.before == identity and observation.after == identity
        ):
            # Process-local authority is tied to the actual server result object.
            # Reconstructed/serialized result fields are deliberately insufficient.
            if not hasattr(self, "_transient_source_receipts"):
                self._transient_source_receipts = {}
            self._transient_source_receipts[result.id] = _TransientSourceReceipt(
                result, observation, _source_result_signature(result),
            )
        return result, final_identity, final_proof

    async def _adaptation_fast_check(self) -> ProjectCellProofResult:
        identity = await self._identity()
        proof = self._transient_proof(identity)
        bootstrap, identity, proof = await self._adaptation_role_result(
            identity=identity,
            proof=proof,
            dimension=ProofDimension.BOOTSTRAP,
            role=ProjectCellCommandRole.BOOTSTRAP,
        )
        if bootstrap.outcome != ProofOutcome.GREEN.value:
            return bootstrap
        result, _identity, _proof = await self._adaptation_role_result(
            identity=identity,
            proof=proof,
            dimension=ProofDimension.FAST_CHECK,
            role=ProjectCellCommandRole.FAST_CHECK,
        )
        return result

    async def _adaptation_runtime_result(
        self,
        *,
        identity: ProofIdentity,
        proof: ProjectCellProof,
        build_digest: str,
    ) -> ProjectCellProofResult:
        runtime_probe = self.executor.runtime_probe
        assert runtime_probe is not None
        operation_id = uuid5(
            self.generation_run_id,
            f"adaptation-runtime:{identity.proof_key}:{build_digest}",
        )
        probe = cast(MaxRuntimeProbe, await runtime_probe(identity.proof_key))
        current = await self._identity()
        unchanged = current == identity
        ok = bool(probe.ok) and unchanged
        detail = str(probe.detail)
        if not unchanged:
            detail = "runtime probe changed the frozen candidate proof identity" + (
                "\n" + detail if detail else ""
            )
        verification_digest = _content_digest(
            "runtime",
            identity.proof_key,
            build_digest,
            str(getattr(probe, "artifact_digest", "")),
        )
        return self._transient_result(
            identity=identity,
            proof=proof,
            dimension=ProofDimension.RUNTIME,
            outcome=ProofOutcome.GREEN if ok else ProofOutcome.RED,
            operation_id=operation_id,
            artifact_ref=f"verification/sha256/{verification_digest}" if ok else None,
            detail=detail,
            artifact_digest=build_digest,
        )

    async def _adaptation_release_result(
        self,
        *,
        identity: ProofIdentity,
        bundle: ProofBundle,
        build_digest: str,
    ) -> ProjectCellProofResult:
        from yleum_api.services.release_proof import run_release_proof

        operation_id = uuid5(
            self.generation_run_id,
            f"adaptation-release:{identity.proof_key}:{build_digest}",
        )
        verdict = await run_release_proof(
            self.project_id,
            self.project_slug,
            proof=bundle,
            require_max_data=True,
            project_cell_handle=self.executor,
        )
        current = await self._identity()
        unchanged = current == identity
        detail = bounded_redacted_diagnostic(verdict.summary, max_bytes=_MAX_DETAIL_BYTES)
        if not unchanged:
            detail = bounded_redacted_diagnostic(
                "release proof changed the frozen candidate proof identity\n" + detail,
                max_bytes=_MAX_DETAIL_BYTES,
            )
        digest = release_receipt_digest(
            proof_key=identity.proof_key,
            artifact_digest=build_digest,
            detail=detail,
        )
        return self._transient_result(
            identity=identity,
            proof=bundle.identity,
            dimension=ProofDimension.RELEASE,
            outcome=(
                ProofOutcome.GREEN if verdict.passed and unchanged else ProofOutcome.RED
            ),
            operation_id=operation_id,
            artifact_ref=release_receipt_ref(
                artifact_digest=build_digest,
                receipt_digest=digest,
            ),
            detail=detail,
            artifact_digest=build_digest,
        )

    async def _issue_adaptation_proof_attempt(
        self,
        *,
        identity: ProofIdentity,
        artifact_digest: str,
        files: Mapping[str, str],
    ) -> int:
        from yleum_api.services.restorations import _owned_operation, _touch

        workspace = self.executor.restoration_adaptation_workspace
        if workspace is None:
            raise MaxFinalizationConflict("restoration adaptation workspace is missing")
        exact_files = dict(files)
        if canonical_files_digest(exact_files) != artifact_digest:
            raise MaxFinalizationConflict("restoration adaptation artifact changed")
        binding = {
            "candidate_workspace_id": str(identity.workspace_id),
            "candidate_fencing_epoch": identity.fencing_epoch,
            "candidate_workspace_revision": identity.workspace_revision,
            "candidate_proof_key": identity.proof_key,
            "candidate_artifact_digest": artifact_digest,
        }
        async with self.session_factory() as session:
            run_hint = await session.get(GenerationRun, self.generation_run_id)
            hint_state = (
                run_hint.agent_state
                if run_hint is not None and isinstance(run_hint.agent_state, dict)
                else {}
            )
            raw_adaptation = hint_state.get("restoration_adaptation")
            try:
                operation_id = UUID(str(cast(dict[str, object], raw_adaptation)["operation_id"]))
            except (KeyError, TypeError, ValueError) as exc:
                raise MaxFinalizationConflict(
                    "restoration adaptation binding is invalid"
                ) from exc
            _project, operation = await _owned_operation(
                session,
                self.project_id,
                workspace.owner_id,
                operation_id,
            )
            run = await session.get(
                GenerationRun, self.generation_run_id, with_for_update=True
            )
            if (
                run is None
                or run.project_id != self.project_id
                or run.user_id != workspace.owner_id
                or run.status not in {"running", "cancel_requested"}
                or operation.selected_branch != "adaptive"
                or operation.adaptation_run_id != run.id
                or operation.workspace_id != workspace.source_workspace_id
                or workspace.operation_id != operation.id
                or workspace.project_id != run.project_id
                or workspace.generation_run_id != run.id
                or workspace.candidate_workspace_id != identity.workspace_id
                or workspace.candidate_fencing_epoch != identity.fencing_epoch
            ):
                raise MaxFinalizationConflict(
                    "restoration adaptation proof ownership changed"
                )
            root = dict(run.agent_state)
            raw_state = root.get("max_finalization")
            state = dict(raw_state) if isinstance(raw_state, dict) else {}
            raw_attempt = state.get("restoration_adaptation_proof_attempt")
            current = dict(raw_attempt) if isinstance(raw_attempt, dict) else None
            if current is not None and current.get("status") == "issued":
                if any(current.get(key) != value for key, value in binding.items()):
                    raise MaxFinalizationConflict(
                        "restoration adaptation proof attempt identity changed"
                    )
                number = current.get("number")
                if type(number) is not int or number < 1:
                    raise MaxFinalizationConflict(
                        "restoration adaptation proof attempt is invalid"
                    )
            elif current is not None:
                prior = state.get("restoration_adaptation_proof")
                if not isinstance(prior, dict) or prior.get("state") != "migration_required":
                    raise MaxFinalizationConflict(
                        "restoration adaptation proof is already terminal"
                    )
                previous = current.get("number")
                if type(previous) is not int or previous < 1:
                    raise MaxFinalizationConflict(
                        "restoration adaptation proof attempt is invalid"
                    )
                number = previous + 1
            else:
                number = 1
            proof_request = {
                "workspace": {
                    "source_workspace_id": str(workspace.source_workspace_id),
                    "candidate_workspace_id": str(workspace.candidate_workspace_id),
                    "operation_id": str(workspace.operation_id),
                    "project_id": str(workspace.project_id),
                    "owner_id": str(workspace.owner_id),
                    "generation_run_id": str(workspace.generation_run_id),
                    "candidate_fencing_epoch": workspace.candidate_fencing_epoch,
                    "source_database_digest": workspace.source_database_digest,
                    "proof_digest": workspace.proof_digest,
                    "capabilities": dict(workspace.capabilities),
                },
                **binding,
                "proof_attempt": number,
            }
            intent = {
                "proof_request": proof_request,
                "candidate_files": exact_files,
                "candidate_artifact_digest": artifact_digest,
            }
            if operation.activation_request is not None and operation.activation_request != intent:
                raise MaxFinalizationConflict(
                    "restoration adaptation proof intent changed"
                )
            state["restoration_adaptation_proof_attempt"] = {
                "number": number,
                "status": "issued",
                **binding,
            }
            root["max_finalization"] = state
            run.agent_state = root
            note_proof_sealed(run)
            operation.activation_request = intent
            operation.activation_request_digest = hashlib.sha256(
                json.dumps(intent, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            operation.state = "applying"
            operation.phase = "activation_proof_intent"
            operation.error = None
            _touch(operation)
            await session.commit()
            return number

    async def _persist_adaptation_proof(
        self,
        receipt: RestorationAdaptationProof,
        files: Mapping[str, str],
    ) -> None:
        async with self.session_factory() as session:
            await self.persist_adaptation_proof_receipt(
                session,
                generation_run_id=self.generation_run_id,
                project_id=self.project_id,
                receipt=receipt,
                files=files,
            )

    @staticmethod
    async def persist_adaptation_proof_receipt(
        session: AsyncSession,
        *,
        generation_run_id: UUID,
        project_id: UUID,
        receipt: RestorationAdaptationProof,
        files: Mapping[str, str],
    ) -> None:
        from yleum_api.services.restorations import (
            _activation_offer_request,
            _adaptation_cancel_requested,
            _owned_operation,
            _touch,
        )

        run_hint = await session.get(GenerationRun, generation_run_id)
        if run_hint is None or run_hint.project_id != project_id:
            raise MaxFinalizationConflict("generation run not found for project")
        hint_state = run_hint.agent_state if isinstance(run_hint.agent_state, dict) else {}
        raw_binding = hint_state.get("restoration_adaptation")
        if not isinstance(raw_binding, dict):
            raise MaxFinalizationConflict("restoration adaptation binding is missing")
        try:
            operation_id = UUID(str(raw_binding["operation_id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise MaxFinalizationConflict(
                "restoration adaptation binding is invalid"
            ) from exc
        _project, operation = await _owned_operation(
            session,
            run_hint.project_id,
            run_hint.user_id,
            operation_id,
        )
        run = await session.get(GenerationRun, generation_run_id, with_for_update=True)
        if run is None or run.project_id != project_id:
            raise MaxFinalizationConflict("generation run not found for project")
        durable_cancel = bool(
            not operation.activation_effects_admitted
            and (
                operation.activation_cancel_requested_at is not None
                or operation.phase in {"activation_cancel", "activation_cancelled"}
                or _adaptation_cancel_requested(run)
            )
        )
        root = dict(run.agent_state) if isinstance(run.agent_state, dict) else {}
        raw_state = root.get("max_finalization")
        state = dict(raw_state) if isinstance(raw_state, dict) else {}
        raw_attempt = state.get("restoration_adaptation_proof_attempt")
        attempt = dict(raw_attempt) if isinstance(raw_attempt, dict) else None
        issued_failed_recovery = bool(
            run.status == "failed"
            and root.get("restoration_adaptation_owner_status")
            == "sealed_proof_retained"
            and operation.selected_branch == "adaptive"
            and operation.adaptation_run_id == run.id
            and operation.state in {"applying", "reconciling"}
            and operation.phase == "activation_proof_intent"
            and isinstance(operation.activation_request, dict)
            and "proof_request" in operation.activation_request
            and attempt is not None
            and attempt.get("status") == "issued"
        )
        if (
            run.status not in {"running", "cancel_requested"}
            and not (run.status == "cancelled" and durable_cancel)
            and not issued_failed_recovery
        ):
            raise MaxFinalizationConflict("generation run is not active")
        if (
            receipt.operation_id != operation.id
            or receipt.project_id != run.project_id
            or receipt.owner_id != run.user_id
            or receipt.generation_run_id != run.id
            or receipt.source_workspace_id != operation.workspace_id
        ):
            raise MaxFinalizationConflict(
                "restoration adaptation proof ownership changed"
            )
        if (
            attempt is None
            or attempt.get("number") != receipt.proof_attempt
            or attempt.get("candidate_workspace_id")
            != str(receipt.candidate_workspace_id)
            or attempt.get("candidate_fencing_epoch")
            != receipt.candidate_fencing_epoch
            or attempt.get("candidate_workspace_revision")
            != receipt.candidate_workspace_revision
            or attempt.get("candidate_proof_key") != receipt.candidate_proof_key
            or attempt.get("candidate_artifact_digest")
            != receipt.candidate_artifact_digest
        ):
            raise MaxFinalizationConflict(
                "restoration adaptation proof receipt changed"
            )
        if attempt.get("status") == "completed":
            prior = state.get("restoration_adaptation_proof")
            if not (
                isinstance(prior, dict)
                and prior.get("proof_digest") == receipt.proof_digest
            ):
                raise MaxFinalizationConflict(
                    "restoration adaptation proof attempt was already completed"
                )
        elif attempt.get("status") != "issued":
            raise MaxFinalizationConflict(
                "restoration adaptation proof attempt is not issued"
            )
        if attempt.get("status") == "issued":
            proof_intent = operation.activation_request
            proof_request = (
                proof_intent.get("proof_request")
                if isinstance(proof_intent, dict)
                else None
            )
            if (
                not isinstance(proof_intent, dict)
                or not isinstance(proof_request, dict)
                or proof_intent.get("candidate_files") != dict(files)
                or proof_intent.get("candidate_artifact_digest")
                != receipt.candidate_artifact_digest
                or proof_request.get("proof_attempt") != receipt.proof_attempt
                or proof_request.get("candidate_workspace_id")
                != str(receipt.candidate_workspace_id)
                or proof_request.get("candidate_fencing_epoch")
                != receipt.candidate_fencing_epoch
                or proof_request.get("candidate_workspace_revision")
                != receipt.candidate_workspace_revision
                or proof_request.get("candidate_proof_key")
                != receipt.candidate_proof_key
                or proof_request.get("candidate_artifact_digest")
                != receipt.candidate_artifact_digest
            ):
                raise MaxFinalizationConflict(
                    "restoration adaptation proof intent changed"
                )
        state["restoration_adaptation_proof"] = {
            "state": receipt.state,
            "reason_code": receipt.reason_code,
            # Нарушенное правило нужно хранить рядом с кодом, а не только в
            # свободном тексте итоговой причины: код сам по себе слишком общий
            # (годность манифеста решают четырнадцать правил), и всё, что читает
            # запись доказательства — разбор, отчёт, будущий интерфейс — видело
            # бы голый код без объяснения.
            "reason_detail": receipt.reason_detail,
            "proof_digest": receipt.proof_digest,
            "proof_attempt": receipt.proof_attempt,
            "operation_id": str(receipt.operation_id),
            "source_workspace_id": str(receipt.source_workspace_id),
            "candidate_workspace_id": str(receipt.candidate_workspace_id),
            "candidate_fencing_epoch": receipt.candidate_fencing_epoch,
            "candidate_proof_key": receipt.candidate_proof_key,
            "candidate_artifact_digest": receipt.candidate_artifact_digest,
            "source_workspace_revision": receipt.source_workspace_revision,
            "candidate_workspace_revision": receipt.candidate_workspace_revision,
            "source_database_digest": receipt.source_database_digest,
            "candidate_database_digest": receipt.candidate_database_digest,
            "source_schema_digest": receipt.source_schema_digest,
            "candidate_schema_digest": receipt.candidate_schema_digest,
            "source_business_digest": receipt.source_business_digest,
            "candidate_business_digest": receipt.candidate_business_digest,
            "source_technical_digest": receipt.source_technical_digest,
            "candidate_technical_digest": receipt.candidate_technical_digest,
            "probe_contract_digest": receipt.probe_contract_digest,
            "probe_rehearsal_digest": receipt.probe_rehearsal_digest,
            "probe_rehearsal_database_digest": receipt.probe_rehearsal_database_digest,
            "candidate_source_manifest_digest": receipt.candidate_source_manifest_digest,
            "capabilities": dict(receipt.capabilities),
        }
        state["restoration_adaptation_proof_attempt"] = {
            **attempt,
            "status": "completed",
            "proof_digest": receipt.proof_digest,
        }
        root["max_finalization"] = state
        run.agent_state = root
        has_proof_intent = bool(
            isinstance(operation.activation_request, dict)
            and "proof_request" in operation.activation_request
        )
        if receipt.state == "proof_ready":
            if (
                operation.selected_branch != "adaptive"
                or operation.adaptation_run_id != run.id
                or operation.state
                not in {"adapting", "applying", "reconciling"}
            ):
                raise MaxFinalizationConflict(
                    "restoration adaptation activation ownership changed"
                )
            if durable_cancel:
                operation.activation_cancel_requested_at = (
                    operation.activation_cancel_requested_at or datetime.now(UTC)
                )
                operation.error = None
                if operation.activation_request is None or has_proof_intent:
                    operation.state = "cancelled"
                    operation.phase = "activation_cancelled"
                    operation.activation_request = None
                    operation.activation_request_digest = None
                    root["restoration_adaptation_owner_status"] = "terminal_pending"
                    run.agent_state = root
                    run.status = "cancelled"
                    run.error = None
                    run.finished_at = datetime.now(UTC)
                    operation.activation_notification_state = (
                        operation.activation_notification_state or "pending"
                    )
                else:
                    operation.state = "reconciling"
                    operation.phase = "activation_cancel"
                _touch(operation)
            else:
                request = _activation_offer_request(
                    operation=operation,
                    run=run,
                    proof=state["restoration_adaptation_proof"],
                )
                exact_files = dict(files)
                intent = {
                    "offer_request": request.model_dump(mode="json"),
                    "candidate_files": exact_files,
                    "candidate_artifact_digest": canonical_files_digest(exact_files),
                }
                if operation.activation_request is None or has_proof_intent:
                    operation.activation_request = intent
                    operation.activation_request_digest = hashlib.sha256(
                        json.dumps(
                            intent, sort_keys=True, separators=(",", ":")
                        ).encode()
                    ).hexdigest()
                    operation.state = "applying"
                    operation.phase = "activation_offer_intent"
                    operation.error = None
                    _touch(operation)
                elif operation.activation_request == intent:
                    if operation.state == "adapting":
                        operation.state = "applying"
                        operation.phase = "activation_offer_intent"
                        operation.error = None
                        _touch(operation)
                elif "offer" not in operation.activation_request:
                    raise MaxFinalizationConflict(
                        "restoration adaptation activation intent changed"
                    )
        elif has_proof_intent:
            operation.activation_request = None
            operation.activation_request_digest = None
            if issued_failed_recovery:
                operation.state = "failed"
                operation.phase = "generation"
                reason = receipt.reason_code or receipt.state
                operation.error = (
                    f"restoration adaptation proof {receipt.state}: {reason}"
                )[:2000]
                operation.activation_notification_state = "pending"
                root["restoration_adaptation_owner_status"] = "terminal_pending"
                run.agent_state = root
            else:
                operation.state = "adapting"
                operation.phase = "generation"
                operation.error = None
            _touch(operation)
        if receipt.state != "proof_ready":
            # Back to repairs: the sealed wait is not charged to their window.
            note_proof_settled(run)
        await session.commit()


    async def _finalize_adaptation(
        self,
        *,
        files: Mapping[str, str],
        prompt: str,
    ) -> MaxFinalizationOutcome:
        self._last_files = dict(files)
        self._last_prompt = prompt
        identity = await self._identity()
        if workspace_revision_digest(files) != identity.workspace_revision:
            raise MaxFinalizationConflict("source files do not match the candidate revision")
        proof = self._transient_proof(identity)
        source_gap = max_source_completion_gap(prompt, files, portable=True)
        if source_gap is None:
            source_gap = restoration_probe_source_gap(dict(files))
        if source_gap is None:
            try:
                source_gap = await self._adaptation_capability_gap(files)
            except AdaptationBaselineUnavailable as exc:
                outcome = await self._outcome(
                    MaxFinalizationStatus.FAILED,
                    self._checkpoint(identity, GenerationPhase.EDIT),
                    ProofBundle(identity=proof),
                    str(exc),
                )
                await self._log_terminal(outcome)
                return outcome
        if source_gap is not None:
            return await self._outcome(
                MaxFinalizationStatus.NEEDS_EDIT,
                self._checkpoint(identity, GenerationPhase.EDIT),
                ProofBundle(identity=proof),
                source_gap,
            )

        # Phases are recorded here as on the ordinary path: a deadline or a crash then
        # names the check that was running instead of the last edit checkpoint.
        await self._phase_started(
            GenerationPhase.PREPARE, self._checkpoint(identity, GenerationPhase.PREPARE)
        )
        bootstrap, identity, proof = await self._adaptation_role_result(
            identity=identity,
            proof=proof,
            dimension=ProofDimension.BOOTSTRAP,
            role=ProjectCellCommandRole.BOOTSTRAP,
        )
        if bootstrap.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.PREPARE,
                bootstrap,
                bootstrap.redacted_detail,
            )
        await self._phase_finished(GenerationPhase.PREPARE)
        await self._phase_started(
            GenerationPhase.FINAL_BUILD, self._checkpoint(identity, GenerationPhase.FINAL_BUILD)
        )
        build, _after, _proof = await self._adaptation_role_result(
            identity=identity,
            proof=proof,
            dimension=ProofDimension.FULL_BUILD,
            role=ProjectCellCommandRole.FULL_BUILD,
        )
        bundle = ProofBundle(identity=proof, bootstrap=bootstrap, full_build=build)
        if build.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.FINAL_BUILD,
                build,
                build.redacted_detail,
                bundle=bundle,
            )
        await self._phase_finished(GenerationPhase.FINAL_BUILD)
        build_digest = _artifact_digest(build)
        await self._phase_started(
            GenerationPhase.RUNTIME_PROBE,
            self._checkpoint(identity, GenerationPhase.RUNTIME_PROBE),
        )
        runtime = await self._adaptation_runtime_result(
            identity=identity,
            proof=proof,
            build_digest=build_digest,
        )
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
        )
        if runtime.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.RUNTIME_PROBE,
                runtime,
                runtime.redacted_detail,
                bundle=bundle,
            )
        release = await self._adaptation_release_result(
            identity=identity,
            bundle=bundle,
            build_digest=build_digest,
        )
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
            release=release,
        )
        if release.outcome != ProofOutcome.GREEN.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.RUNTIME_PROBE,
                release,
                release.redacted_detail,
                bundle=bundle,
            )
        await self._phase_finished(GenerationPhase.RUNTIME_PROBE)
        final_files = await self._verified_workspace_files(identity)
        if canonical_files_digest(final_files) != build_digest:
            raise MaxFinalizationConflict("candidate artifact changed after release proof")
        self._last_files = final_files
        await self._phase_started(
            GenerationPhase.PROMOTE, self._checkpoint(identity, GenerationPhase.PROMOTE)
        )
        prove = self.executor.prove_restoration_adaptation
        assert prove is not None
        proof_attempt = await self._issue_adaptation_proof_attempt(
            identity=identity,
            artifact_digest=build_digest,
            files=final_files,
        )
        try:
            preservation = await prove(identity, build_digest, proof_attempt)
        except Exception as exc:
            raise AdaptationActivationRecoveryRequired(
                "restoration adaptation proof request requires recovery"
            ) from exc
        try:
            await self._persist_adaptation_proof(preservation, final_files)
        except Exception as exc:
            if preservation.state == "proof_ready":
                raise AdaptationActivationRecoveryRequired(
                    "sealed restoration adaptation proof requires recovery"
                ) from exc
            raise
        await self._phase_finished(GenerationPhase.PROMOTE)
        if preservation.state == "migration_required":
            return await self._outcome(
                MaxFinalizationStatus.NEEDS_EDIT,
                self._checkpoint(identity, GenerationPhase.EDIT),
                bundle,
                _migration_required_reason(preservation),
            )
        if preservation.state == "source_changed":
            outcome = await self._outcome(
                MaxFinalizationStatus.FAILED,
                self._checkpoint(identity, GenerationPhase.PROMOTE),
                bundle,
                f"source_changed:{preservation.reason_code or 'source_changed'}",
            )
            await self._log_terminal(outcome)
            return outcome
        proof_gap = _adaptation_proof_capability_gap(
            (await self._adaptation_bundle()),
            preservation.capabilities,
        )
        if proof_gap is not None:
            outcome = await self._outcome(
                MaxFinalizationStatus.FAILED,
                self._checkpoint(identity, GenerationPhase.PROMOTE),
                bundle,
                proof_gap,
            )
            await self._log_terminal(outcome)
            return outcome
        await require_coordinator_acceptance(self, identity)
        from yleum_api.services.restorations import activate_restoration_adaptation

        try:
            activated = await activate_restoration_adaptation(
                self.session_factory,
                generation_run_id=self.generation_run_id,
                files=final_files,
            )
        except Exception as exc:
            raise AdaptationActivationRecoveryRequired(
                "sealed restoration adaptation activation requires recovery"
            ) from exc
        cancelled = False
        if not activated:
            async with self.session_factory() as session:
                terminal_run = await session.get(GenerationRun, self.generation_run_id)
                terminal_state = (
                    terminal_run.agent_state
                    if terminal_run is not None and isinstance(terminal_run.agent_state, dict)
                    else {}
                )
                terminal_activation = terminal_state.get(
                    "restoration_adaptation_activation"
                )
                cancelled = bool(
                    terminal_run is not None
                    and terminal_run.status == "cancelled"
                    and isinstance(terminal_activation, dict)
                    and terminal_activation.get("state") == "cancelled"
                )
        status = (
            MaxFinalizationStatus.COMPLETE
            if activated
            else MaxFinalizationStatus.CANCELLED
            if cancelled
            else MaxFinalizationStatus.ACTIVATING
        )
        checkpoint = self._checkpoint(
            identity,
            GenerationPhase.COMPLETE if activated else GenerationPhase.PROMOTE,
        )
        outcome = await self._outcome(
            status,
            checkpoint,
            bundle,
            (
                "adaptation activation completed"
                if activated
                else "adaptation activation cancelled"
                if cancelled
                else "adaptation activation is awaiting reconciliation"
            ),
        )
        if activated:
            await self._log_terminal(outcome)
        return outcome

    async def _adaptation_bundle(self) -> object:
        async with self.session_factory() as session:
            run = await session.get(GenerationRun, self.generation_run_id)
            state = run.agent_state if run is not None else None
            return state.get("restoration_adaptation") if isinstance(state, dict) else None

    async def resume(
        self,
        checkpoint: MaxFinalizationCheckpoint,
        *,
        files: Mapping[str, str] | None = None,
        prompt: str | None = None,
    ) -> MaxFinalizationOutcome:
        if (
            checkpoint.generation_run_id != self.generation_run_id
            or checkpoint.workspace_id != self.executor.workspace_id
        ):
            raise MaxFinalizationConflict("checkpoint belongs to another generation")
        identity = await self._identity()
        if identity.proof_key != checkpoint.proof_key:
            raise MaxFinalizationConflict("checkpoint proof identity or fence changed")
        proof = await self._proof(identity)
        build = await self._find(proof, ProofDimension.FULL_BUILD)
        current_files = await self._verified_workspace_files(identity)
        current_digest = canonical_files_digest(current_files)
        build_is_current = build is not None and _current_build_result(build, current_digest)
        if build_is_current and build is not None and build.outcome == ProofOutcome.RED.value:
            return await self._failed(
                identity,
                proof,
                GenerationPhase.FINAL_BUILD,
                build,
                build.redacted_detail,
                bundle=ProofBundle(identity=proof, full_build=build),
            )
        if checkpoint.phase is GenerationPhase.COMPLETE and checkpoint.candidate_id:
            async with self.session_factory() as session:
                candidate = await session.get(ProjectCellCandidate, checkpoint.candidate_id)
                if candidate is None or candidate.status != "accepted":
                    raise MaxFinalizationConflict("accepted candidate checkpoint is stale")
            bundle = (
                await self._load_bundle(proof) if build_is_current else ProofBundle(identity=proof)
            )
            if bundle.permit is not None:
                assert build is not None and build.artifact_ref is not None
                await require_saved_candidate_behavior(
                    self, candidate, identity, build.artifact_ref
                )
                await require_coordinator_acceptance(self, identity)
                return await self._outcome(
                    MaxFinalizationStatus.COMPLETE,
                    checkpoint,
                    bundle,
                    "final proof already accepted",
                )
        effective_files = dict(files) if files is not None else self._last_files
        effective_prompt = prompt if prompt is not None else self._last_prompt
        if effective_files is None or effective_prompt is None:
            raise MaxFinalizationConflict("resume requires source inputs for unfinished work")
        return await self.finalize(files=effective_files, prompt=effective_prompt)

    async def _normal_fast_check_identity(self) -> ProofIdentity:
        try:
            return await self._identity()
        except OrchestratorMachineInventoryUnavailable as error:
            prepare = getattr(self.executor, "prepare_environment", None)
            if prepare is None or error.reason not in {"stopped", "missing", "prepare_pending"}:
                raise
            # The controller already verified this exact startup result under
            # its workspace lock. Use it once, without caching future reads.
            identity = await prepare(error.workspace_revision, error.manifest_digest)
            if (
                not isinstance(identity, ProofIdentity)
                or identity.workspace_id != self.executor.workspace_id
                or identity.generation_run_id != self.generation_run_id
                or identity.fencing_epoch != self.executor.control_fencing_epoch
                or identity.workspace_revision != error.workspace_revision
                or identity.cell_manifest_digest != error.manifest_digest
            ):
                raise MaxFinalizationConflict("foreign prepared startup identity") from error
            return identity

    async def _identity(self) -> ProofIdentity:
        assert self.executor.current_identity is not None
        identity = await self.executor.current_identity()
        if (
            identity.workspace_id != self.executor.workspace_id
            or identity.generation_run_id != self.generation_run_id
        ):
            raise MaxFinalizationConflict("executor returned a foreign proof identity")
        return identity

    async def _verified_workspace_files(
        self,
        identity: ProofIdentity,
    ) -> dict[str, str]:
        reader = self.executor.refresh_snapshot_files or self.executor.snapshot_files
        files = dict(await reader())
        current = await self._identity()
        if current != identity:
            raise MaxFinalizationConflict("workspace identity changed while reading artifact")
        if workspace_revision_digest(files) != identity.workspace_revision:
            raise MaxFinalizationConflict("workspace files do not match the active revision")
        return files

    async def source_failure(self, result: ProjectCellProofResult) -> SourceFailure | None:
        """Reload the owned terminal receipt; text/model objects never grant write paths."""
        identity = await self._identity()
        transient = getattr(self, "_transient_source_receipts", {}).get(result.id)
        if transient is not None:
            return await self._transient_source_failure(result, transient, identity)
        try:
            async with self.session_factory() as session:
                witness = await load_compiler_witness(
                    session, run_id=self.generation_run_id, receipt_id=result.id,
                    binding=recovery_binding(identity),
                )
                run = await session.get(GenerationRun, self.generation_run_id)
                if run is None or run.project_id != self.project_id:
                    return None
                if run.status == "cancel_requested":
                    raise asyncio.CancelledError
                if run.status != "running" or witness.passed:
                    return None
                owned = await session.get(ProjectCellProofResult, witness.receipt_id)
                assert owned is not None
                detail = owned.redacted_detail
            files = await self._verified_workspace_files(identity)
            if owned.dimension == ProofDimension.FULL_BUILD.value:
                return await self._full_build_source_failure(
                    detail, identity, files, operation_id=owned.operation_id,
                )
            return classify_source_failure(
                detail, files=files, command_finished=True,
                frozen_source_sha256=identity.workspace_revision,
            )
        except RecoveryContractError:
            return None

    async def _full_build_source_failure(
        self, detail: str, identity: ProofIdentity, files: Mapping[str, str], *,
        operation_id: UUID, observation: ProjectCellCommandObservation | None = None,
    ) -> SourceFailure:
        """Reconcile a partial test frame through the same owned terminal GET."""
        failure = classify_source_failure(
            detail, files=files, command_finished=True,
            frozen_source_sha256=identity.workspace_revision,
        )
        if failure.kind != "unknown" or not has_truncated_test_assertion(detail, files):
            return failure
        handle = getattr(self, "executor", None)
        reader = getattr(handle, "operation_status", None)
        replay = getattr(handle, "replay_role_response", None)
        if reader is None or replay is None:
            return failure
        for delay in _VERIFICATION_RETRY_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            try:
                status = await reader(operation_id)
                if (not isinstance(status, ProjectCellAgentOperationStatus)
                        or status.operation_id != operation_id or status.state != "failed"):
                    return failure
                response = status.terminal_response
                if (response is None or response.operation_id != operation_id
                        or response.ok or response.timed_out
                        or type(response.exit_code) is not int or response.exit_code == 0):
                    return failure
                identities = _full_build_response_identities(response, identity)
                if identities is None:
                    return failure
                before, _after = identities
                decoded = await replay(ProjectCellCommandRole.FULL_BUILD, response, before)
                if (decoded.operation_id != operation_id
                        or decoded.role is not ProjectCellCommandRole.FULL_BUILD
                        or decoded.ok or decoded.timed_out or decoded.after != identity
                        or (decoded.before != identity
                            and decoded.failed_full_build_environment_transition is None)
                        or (observation is not None and decoded != observation)):
                    return failure
                # Replaying a retained response sends no command. Still reread the
                # source after it, so a stale tree cannot grant repair eligibility.
                current_files = await self._verified_workspace_files(identity)
                return classify_source_failure(
                    detail, files=current_files, command_finished=True,
                    frozen_source_sha256=identity.workspace_revision,
                    authenticated_task_phase=status.phase,
                )
            except ProjectCellExecutorUnavailable:
                return failure
            except OrchestratorUnavailable:
                continue
        raise MaxVerificationUnavailable(
            GenerationPhase.FINAL_BUILD, "Owned full-build diagnostic temporarily unavailable",
            operation_id=operation_id,
        )

    async def _transient_source_failure(
        self, result: ProjectCellProofResult, receipt: _TransientSourceReceipt,
        identity: ProofIdentity,
    ) -> SourceFailure | None:
        observation = receipt.observation
        adaptation = getattr(self.executor, "restoration_adaptation_workspace", None)
        control_id = getattr(self.executor, "control_workspace_id", None)
        control_epoch = getattr(self.executor, "control_fencing_epoch", None)
        if (
            receipt.result is not result or receipt.signature != _source_result_signature(result)
            or observation.before != identity or observation.after != identity
            or not isinstance(adaptation, RestorationAdaptationWorkspace)
            or adaptation.source_workspace_id != control_id
            or adaptation.candidate_workspace_id != identity.workspace_id
            or adaptation.source_workspace_id == adaptation.candidate_workspace_id
            or adaptation.candidate_fencing_epoch != identity.fencing_epoch
            or adaptation.project_id != self.project_id
            or adaptation.generation_run_id != self.generation_run_id
            or type(control_epoch) is not int or control_epoch < 1
        ):
            return None
        async with self.session_factory() as session:
            # Match the durable receipt loader's ownership checks and lock order.
            project = await session.get(
                Project, self.project_id, populate_existing=True, with_for_update=True,
            )
            run = await session.get(
                GenerationRun, self.generation_run_id,
                populate_existing=True, with_for_update=True,
            )
            if (
                project is None or run is None or run.project_id != project.id
                or project.owner_id != run.user_id
            ):
                return None
            if run.status == "cancel_requested":
                raise asyncio.CancelledError
            state = run.agent_state if isinstance(run.agent_state, dict) else {}
            binding = state.get("restoration_adaptation")
            if (
                adaptation.owner_id != run.user_id or not isinstance(binding, dict)
                or binding.get("operation_id") != str(adaptation.operation_id)
                or binding.get("adaptation_run_id") != str(run.id)
            ):
                return None
            workspace = await session.get(
                ProjectCellWorkspace, control_id,
                populate_existing=True, with_for_update=True,
            )
            if (
                run.status != "running" or workspace is None
                or workspace.project_id != run.project_id or workspace.owner_id != run.user_id
                or workspace.generation_run_id != run.id
                or workspace.fencing_epoch != control_epoch
                or workspace.state != "ready" or workspace.deleted_at is not None
            ):
                return None
        status_reader, replay = self.executor.operation_status, self.executor.replay_role_response
        if status_reader is None or replay is None or observation.role is None:
            return None
        status = await status_reader(observation.operation_id)
        if (
            not isinstance(status, ProjectCellAgentOperationStatus)
            or status.operation_id != observation.operation_id or status.state != "failed"
            or status.terminal_response is None
            or status.terminal_response.operation_id != observation.operation_id
            or status.terminal_response.ok or status.terminal_response.timed_out
        ):
            return None
        # Reuse the executor's authenticated terminal decoder; this never runs a command.
        current = await replay(observation.role, status.terminal_response, identity)
        if current != observation:
            return None
        files = await self._verified_workspace_files(identity)
        return classify_source_failure(
            result.redacted_detail, files=files, command_finished=True,
            frozen_source_sha256=identity.workspace_revision,
        )

    async def _proof(self, identity: ProofIdentity) -> ProjectCellProof:
        async with self.session_factory() as session:
            proof = await create_proof_identity(session, identity=identity)
            await session.commit()
            await session.refresh(proof)
            session.expunge(proof)
            return proof

    async def _find(
        self,
        proof: ProjectCellProof,
        dimension: ProofDimension,
        *,
        artifact_digest: str | None = None,
    ) -> ProjectCellProofResult | None:
        async with self.session_factory() as session:
            result = await find_proof_result(
                session,
                proof=proof,
                dimension=dimension,
                artifact_digest=artifact_digest,
            )
            if result is not None:
                session.expunge(result)
            return result

    async def _run_bootstrap(
        self,
        proof: ProjectCellProof,
        identity: ProofIdentity,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        observation = await self._execute_role(
            identity=identity,
            dimension=ProofDimension.BOOTSTRAP,
            role=ProjectCellCommandRole.BOOTSTRAP,
            phase=GenerationPhase.PREPARE,
        )
        return await self._record_bootstrap_observation(proof, identity, observation)

    async def _record_bootstrap_observation(
        self,
        proof: ProjectCellProof,
        identity: ProofIdentity,
        observation: ProjectCellCommandObservation,
        *,
        retained_compiler: bool = False,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        final_identity = observation.after
        final_proof = (
            proof
            if final_identity.proof_key == identity.proof_key
            else await self._proof(final_identity)
        )
        result = await self._commit_role_result(observation.operation_id, lambda: self._record(
            proof=final_proof,
            dimension=ProofDimension.BOOTSTRAP,
            outcome=ProofOutcome.GREEN if observation.ok else ProofOutcome.RED,
            operation_id=observation.operation_id,
            artifact_ref=None,
            detail=observation.redacted_detail,
            require_match=retained_compiler,
        ), preserve_cursor=retained_compiler)
        return result, final_identity, final_proof

    async def _run_role_result(
        self,
        *,
        proof: ProjectCellProof,
        identity: ProofIdentity,
        dimension: ProofDimension,
        role: ProjectCellCommandRole,
        phase: GenerationPhase,
        retry_after: UUID | None = None,
    ) -> ProjectCellProofResult:
        operation_id = uuid5(retry_after, "retry-fast-check") if retry_after else None
        observation = await self._execute_role(
            identity=identity,
            dimension=dimension,
            role=role,
            phase=phase,
            operation_id=operation_id,
        )
        result, _identity, _proof = await self._record_role_observation(
            proof=proof, identity=identity, dimension=dimension, observation=observation,
            refresh_fast_check=retry_after is not None,
        )
        return result

    async def _run_full_build_result(
        self, proof: ProjectCellProof, identity: ProofIdentity, *, preview_build: bool = False,
        preview_diagnostic: str | None = None,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        observation = await self._execute_role(
            identity=identity, dimension=ProofDimension.FULL_BUILD,
            role=ProjectCellCommandRole.FULL_BUILD, phase=GenerationPhase.FINAL_BUILD,
            preview_build=preview_build,
        )
        return await self._record_role_observation(
            proof=proof, identity=identity, dimension=ProofDimension.FULL_BUILD,
            observation=observation, allow_full_build_startup=True,
            preview_diagnostic=preview_diagnostic,
        )

    async def _record_role_observation(
        self, *, proof: ProjectCellProof, identity: ProofIdentity, dimension: ProofDimension,
        observation: ProjectCellCommandObservation, allow_full_build_startup: bool = False,
        retained_compiler: bool = False, refresh_fast_check: bool = False,
        preview_diagnostic: str | None = None,
    ) -> tuple[ProjectCellProofResult, ProofIdentity, ProjectCellProof]:
        transition = getattr(observation, "full_build_startup_transition", None)
        authorized_restart = bool(
            allow_full_build_startup and dimension is ProofDimension.FULL_BUILD
            and observation.role is ProjectCellCommandRole.FULL_BUILD
            and observation.ok and not observation.timed_out and observation.before == identity
            and isinstance(transition, FullBuildStartupTransition)
            and transition.before == identity and transition.after == observation.after
            and transition.operation_id == observation.operation_id
        )
        failed_transition = getattr(observation, "failed_full_build_environment_transition", None)
        source_failure = None
        if (
            allow_full_build_startup and dimension is ProofDimension.FULL_BUILD
            and observation.role is ProjectCellCommandRole.FULL_BUILD
            and not observation.ok and not observation.timed_out and observation.before == identity
            and isinstance(failed_transition, FailedFullBuildEnvironmentTransition)
            and failed_transition.before == identity
            and failed_transition.after == observation.after
            and failed_transition.operation_id == observation.operation_id
            and failed_full_build_environment_transition(
                observation.before, observation.after, operation_id=observation.operation_id,
                ok=observation.ok, timed_out=observation.timed_out,
                exit_code=failed_transition.exit_code,
            ) == failed_transition
        ):
            files = await self._verified_workspace_files(observation.after)
            source_failure = await self._full_build_source_failure(
                observation.redacted_detail, observation.after, files,
                operation_id=observation.operation_id, observation=observation,
            )
        failed_source_repair = source_failure is not None and _repairable_build_failure(
            source_failure,
        )
        accepted_change = authorized_restart or failed_source_repair
        if (observation.before != identity
                or (observation.after != identity and not accepted_change)):
            detail = "command changed the frozen proof identity"
            if observation.redacted_detail:
                detail += "\n" + observation.redacted_detail
            outcome = ProofOutcome.RED
        else:
            detail = observation.redacted_detail
            outcome = (
                ProofOutcome.GREEN
                if observation.ok and not observation.timed_out else ProofOutcome.RED
            )
            if dimension is ProofDimension.FAST_CHECK and observation.timed_out:
                detail = _FAST_CHECK_DEPENDENCY + "\n" + (detail or "command timed out")
        if (
            dimension is ProofDimension.FULL_BUILD and outcome is ProofOutcome.GREEN
            and preview_diagnostic is not None
        ):
            detail = "\n".join(filter(None, (preview_diagnostic, detail)))
        if authorized_restart:
            identity = observation.after
            proof = await self._proof(identity)
            detail = _FULL_BUILD_STARTUP_TRANSITION + ("\n" + detail if detail else "")
        elif failed_source_repair:
            # Preserve the failed command and its original BEFORE activity.
            # A new AFTER proof holds only RED; no old green or artifact crosses.
            identity = observation.after
            proof = await self._proof(identity)
            detail = _FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION + ("\n" + detail if detail else "")
        artifact_ref = None
        if dimension is ProofDimension.FULL_BUILD and outcome is ProofOutcome.GREEN:
            artifact_files = await self._verified_workspace_files(identity)
            digest = canonical_files_digest(artifact_files)
            self._last_files = artifact_files
            artifact_ref = f"build/sha256/{digest}"
        if dimension is ProofDimension.FULL_BUILD:
            source_repair = failed_source_repair
            if (
                not observation.ok and not observation.timed_out
                and observation.before == identity and observation.after == identity
            ):
                source_failure = await self._full_build_source_failure(
                    observation.redacted_detail, identity,
                    await self._verified_workspace_files(identity),
                    operation_id=observation.operation_id, observation=observation,
                )
                source_repair = _repairable_build_failure(source_failure)
            detail = _versioned_build_detail(
                detail, source_repair=source_repair,
                product_test_failed=(
                    outcome is ProofOutcome.GREEN and (
                        observation.product_test_failed or preview_diagnostic is not None
                    )
                ),
            )
            if source_failure is not None and source_failure.tap_evidence is not None:
                detail = failure_detail_excerpt(detail, verified_tap=source_failure.tap_evidence)
        async def store() -> ProjectCellProofResult:
            result = await self._record(
                proof=proof, dimension=dimension, outcome=outcome,
                operation_id=observation.operation_id, artifact_ref=artifact_ref, detail=detail,
                refresh_incompatible=(
                    (dimension is ProofDimension.FULL_BUILD and not authorized_restart)
                    or (dimension is ProofDimension.FAST_CHECK and refresh_fast_check)
                ),
                require_match=retained_compiler,
            )
            if authorized_restart and (
                result.proof_id != proof.id or result.operation_id != observation.operation_id
                or result.outcome != outcome.value or result.artifact_ref != artifact_ref
            ):
                raise MaxFinalizationConflict("full-build transition conflicts with retained proof")
            return result

        result = await self._commit_role_result(
            observation.operation_id, store, preserve_cursor=retained_compiler,
        )
        return result, identity, proof

    async def _revalidate_full_build_startup(
        self, proof: ProjectCellProof, identity: ProofIdentity, build: ProjectCellProofResult,
    ) -> tuple[ProjectCellProofResult, ProjectCellProofResult | None]:
        """One cheap proof pass under AFTER; never run another full-build restart.

        Persisted results allow cold continuation to resume this pass without
        replaying commands. A source/environment/artifact change fails closed.
        """
        artifact_digest = _artifact_digest(build)
        bootstrap: ProjectCellProofResult | None = None
        for dimension, role, phase in (
            (ProofDimension.BOOTSTRAP, ProjectCellCommandRole.BOOTSTRAP, GenerationPhase.PREPARE),
            (ProofDimension.FAST_CHECK, ProjectCellCommandRole.FAST_CHECK,
             GenerationPhase.FAST_CHECK),
        ):
            result = await self._find(proof, dimension)
            if dimension is ProofDimension.FAST_CHECK and (
                result is None or self._fast_check_unavailable(result)
            ):
                result = await self._run_fast_check(proof, identity, result)
            elif result is None:
                result = await self._run_role_result(
                    proof=proof, identity=identity, dimension=dimension, role=role, phase=phase,
                )
            if dimension is ProofDimension.BOOTSTRAP:
                bootstrap = result
            assert bootstrap is not None
            if result.outcome != ProofOutcome.GREEN.value:
                return bootstrap, result
            files = await self._verified_workspace_files(identity)
            if canonical_files_digest(files) != artifact_digest:
                raise MaxFinalizationConflict(
                    "artifact changed during full-build startup revalidation"
                )
        assert bootstrap is not None
        return bootstrap, None

    async def _commit_role_result(
        self, operation_id: UUID, store: Callable[[], Awaitable[ProjectCellProofResult]],
        *, preserve_cursor: bool = False,
    ) -> ProjectCellProofResult:
        driver = getattr(self, "continuation", None)
        try:
            result = await store()
            if driver is not None:
                from yleum_api.services.generation.recovery_pipeline import finish_recorded_role
                await finish_recorded_role(driver, operation_id)
            return result
        except Exception:
            if driver is not None and not preserve_cursor:
                await driver.wait()
            raise

    def _role_operation_id(self, identity: ProofIdentity, role: ProjectCellCommandRole) -> UUID:
        # Proof reuse is dimension-specific; commands carry the full fenced
        # envelope and must never alias after another identity field changes.
        from yleum_api.services.project_cell_proofs import MAX_BOOTSTRAP_CONTRACT_VERSION

        contract_version = {
            ProjectCellCommandRole.BOOTSTRAP: MAX_BOOTSTRAP_CONTRACT_VERSION,
            ProjectCellCommandRole.FULL_BUILD: MAX_FULL_BUILD_CONTRACT_VERSION,
        }.get(role, "v1")
        return uuid5(
            self.generation_run_id,
            "command:"
            f"{identity.workspace_id}:{identity.fencing_epoch}:{identity.proof_key}:"
            f"{role.value}:{contract_version}",
        )

    async def _execute_role(
        self,
        *,
        identity: ProofIdentity,
        dimension: ProofDimension,
        role: ProjectCellCommandRole,
        phase: GenerationPhase,
        operation_id: UUID | None = None,
        preview_build: bool = False,
    ) -> ProjectCellCommandObservation:
        operation_id = operation_id or self._role_operation_id(identity, role)
        if preview_build:
            operation_id = uuid5(operation_id, "preview-build-v1")
        async def invoke() -> ProjectCellCommandObservation:
            return await self._execute_role_activity(
                identity=identity, dimension=dimension, role=role, phase=phase,
                operation_id=operation_id, preview_build=preview_build,
            )

        continuation = getattr(self, "continuation", None)
        if continuation is None:
            return await invoke()
        from yleum_api.services.generation.recovery_pipeline import run_durable_role
        return await run_durable_role(
            continuation, role="full_build_preview" if preview_build else role.value,
            operation_id=operation_id, invoke=invoke,
        )

    async def _execute_role_activity(
        self, *, identity: ProofIdentity, dimension: ProofDimension,
        role: ProjectCellCommandRole, phase: GenerationPhase, operation_id: UUID,
        preview_build: bool = False,
    ) -> ProjectCellCommandObservation:
        await self._phase_started(phase, self._checkpoint(identity, phase, operation_id))
        run_role = self.executor.run_role
        operation_status = self.executor.operation_status
        assert run_role is not None
        assert operation_status is not None

        async def run_command() -> ProjectCellCommandObservation:
            try:
                if preview_build:
                    run_preview_build = self.executor.run_preview_build
                    assert run_preview_build is not None
                    return await run_preview_build(operation_id)
                return await run_role(role, operation_id)
            except Exception:
                if (continuation := getattr(self, "continuation", None)) is not None:
                    # Transfer before the legacy activity wrapper can turn an
                    # unknown physical ACK into a terminal failed activity.
                    await continuation.wait()
                raise

        replayed = False

        async def replay_command(status: object) -> ProjectCellCommandObservation:
            nonlocal replayed
            from yleum_api.services.orchestrator_client import ProjectCellAgentOperationStatus

            replay = self.executor.replay_role_response
            if not isinstance(status, ProjectCellAgentOperationStatus) or replay is None:
                raise ProjectCellInfrastructureError("activity_replay_unavailable", operation_id)
            response = status.terminal_response
            if response is None or response.operation_id != operation_id:
                raise ProjectCellInfrastructureError("activity_replay_unavailable", operation_id)
            observation = await replay(role, response, identity)
            if observation.before != identity:
                raise MaxFinalizationConflict("command replay proof identity mismatch")
            replayed = True
            return observation

        observation = await run_with_activity_lease(
            session_factory=self.session_factory,
            lease=ActivityStart(
                operation_id=operation_id,
                workspace_id=identity.workspace_id,
                generation_run_id=identity.generation_run_id,
                kind=ActivityKind.COMMAND,
                fencing_epoch=identity.fencing_epoch,
                proof_key=identity.proof_key,
                phase=phase.value,
                deadline_at=datetime.now(UTC)
                + timedelta(seconds=get_settings().max_generation_deadline_seconds),
            ),
            work=run_command,
            controller_owned=True,
            replay_terminal=replay_command,
            poll_status=operation_status,
            emit=self.emit,
            heartbeat_seconds=get_settings().project_cell_heartbeat_seconds,
            terminal_state=lambda result: (
                ActivityState.TIMED_OUT
                if result.timed_out
                else ActivityState.COMPLETED
                if result.ok
                else ActivityState.FAILED
            ),
        )
        await self._counter("command_replay" if replayed else dimension.value)
        await self._phase_finished(phase)
        return observation

    async def _run_runtime(
        self,
        proof: ProjectCellProof,
        identity: ProofIdentity,
        build_digest: str,
        *,
        refresh_incompatible: bool = False,
    ) -> ProjectCellProofResult:
        phase = GenerationPhase.RUNTIME_PROBE
        runtime_probe = self.executor.runtime_probe
        assert runtime_probe is not None

        async def run_probe() -> MaxRuntimeProbe:
            return cast(MaxRuntimeProbe, await runtime_probe(identity.proof_key))

        async def local_status(_operation_id: UUID) -> _LocalActivityStatus:
            return _LocalActivityStatus(
                state="running",
                phase=phase.value,
                heartbeat_at=datetime.now(UTC),
            )

        async def require_same_candidate() -> None:
            for delay in _VERIFICATION_RETRY_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                try:
                    current = await self._identity()
                except OrchestratorUnavailable:
                    continue
                if current != identity:
                    raise MaxFinalizationConflict("candidate changed during runtime verification")
                return
            raise MaxVerificationUnavailable(phase, "workspace identity temporarily unavailable")

        for delay in _VERIFICATION_RETRY_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            await require_same_candidate()
            # A fresh read-only activity can recover an absent proof after a
            # worker stops between finishing the previous lease and saving it.
            operation_id = uuid4()
            await self._phase_started(phase, self._checkpoint(identity, phase, operation_id))
            probe = await run_with_activity_lease(
                session_factory=self.session_factory,
                lease=ActivityStart(
                    operation_id=operation_id,
                    workspace_id=identity.workspace_id,
                    generation_run_id=identity.generation_run_id,
                    kind=ActivityKind.TOOL,
                    fencing_epoch=identity.fencing_epoch,
                    proof_key=identity.proof_key,
                    phase=phase.value,
                    deadline_at=datetime.now(UTC)
                    + timedelta(seconds=get_settings().max_generation_deadline_seconds),
                ),
                work=run_probe,
                controller_owned=False,
                poll_status=local_status,
                emit=self.emit,
                heartbeat_seconds=get_settings().project_cell_heartbeat_seconds,
                terminal_state=lambda result: (
                    ActivityState.COMPLETED if result.ok else ActivityState.FAILED
                ),
            )
            if probe.failure_kind != "dependency":
                break
        else:
            raise MaxVerificationUnavailable(phase, probe.detail)
        await require_same_candidate()
        ok = bool(probe.ok)
        detail = (
            _RUNTIME_SOURCE_FAILURE + probe.detail if probe.failure_kind == "source"
            else probe.detail
        )
        await self._counter("runtime_probe")
        await self._phase_finished(phase)
        verification_digest = _content_digest(
            "runtime",
            identity.proof_key,
            build_digest,
            str(getattr(probe, "artifact_digest", "")),
        )
        return await self._record(
            proof=proof,
            dimension=ProofDimension.RUNTIME,
            outcome=ProofOutcome.GREEN if ok else ProofOutcome.RED,
            operation_id=operation_id,
            artifact_ref=f"verification/sha256/{verification_digest}" if ok else None,
            detail=detail,
            artifact_digest=build_digest,
            refresh_incompatible=refresh_incompatible,
        )

    async def _record_release(
        self,
        bundle: ProofBundle,
        build_digest: str,
    ) -> ProjectCellProofResult:
        from yleum_api.services.release_proof import run_release_proof

        for delay in _VERIFICATION_RETRY_DELAYS:
            if delay:
                await asyncio.sleep(delay)
            verdict = await run_release_proof(
                self.project_id,
                self.project_slug,
                proof=bundle,
                require_max_data=True,
                project_cell_handle=self.executor,
            )
            failed_checks = {check.name for check in verdict.checks if not check.ok}
            if not failed_checks or not failed_checks.issubset(_RELEASE_DEPENDENCY_CHECKS):
                break
        else:
            raise MaxVerificationUnavailable(GenerationPhase.RUNTIME_PROBE, verdict.summary)
        dimension_key = bundle.identity.proof_key + build_digest
        operation_id = uuid5(self.generation_run_id, f"release:{dimension_key}")
        detail = bounded_redacted_diagnostic(verdict.summary, max_bytes=_MAX_DETAIL_BYTES)
        digest = release_receipt_digest(
            proof_key=bundle.identity.proof_key,
            artifact_digest=build_digest,
            detail=detail,
        )
        return await self._record(
            proof=bundle.identity,
            dimension=ProofDimension.RELEASE,
            outcome=ProofOutcome.GREEN if verdict.passed else ProofOutcome.RED,
            operation_id=operation_id,
            artifact_ref=release_receipt_ref(
                artifact_digest=build_digest,
                receipt_digest=digest,
            ),
            detail=detail,
            artifact_digest=build_digest,
            refresh_incompatible=True,
        )

    async def _record(
        self,
        *,
        proof: ProjectCellProof,
        dimension: ProofDimension,
        outcome: ProofOutcome,
        operation_id: UUID,
        artifact_ref: str | None,
        detail: str,
        artifact_digest: str | None = None,
        refresh_incompatible: bool = False,
        require_match: bool = False,
    ) -> ProjectCellProofResult:
        detail_text = bounded_redacted_diagnostic(detail, max_bytes=_MAX_DETAIL_BYTES)

        def needs_refresh(result: ProjectCellProofResult) -> bool:
            return (
                result.outcome != outcome.value
                or result.operation_id != operation_id
                or result.artifact_ref != artifact_ref
                or result.redacted_detail != detail_text
            )

        async with self.session_factory() as session:
            stored_result: ProjectCellProofResult | None
            try:
                stored_result = await record_proof_result(
                    session,
                    proof=proof,
                    dimension=dimension,
                    outcome=outcome,
                    operation_id=operation_id,
                    artifact_ref=artifact_ref,
                    detail=detail,
                    artifact_digest=artifact_digest,
                )
                await session.commit()
                await session.refresh(stored_result)
            except ProjectCellProofConflict:
                await session.rollback()
                stored_result = await find_proof_result(
                    session,
                    proof=proof,
                    dimension=dimension,
                    artifact_digest=artifact_digest,
                )
                if stored_result is None:
                    raise
                if require_match and needs_refresh(stored_result):
                    raise MaxFinalizationConflict(
                        "retired compiler conflicts with saved proof",
                    ) from None
                if refresh_incompatible and needs_refresh(stored_result):
                    locked = await session.scalar(
                        select(ProjectCellProofResult)
                        .where(ProjectCellProofResult.id == stored_result.id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                    if locked is None:
                        raise MaxFinalizationConflict(
                            "proof result disappeared during refresh"
                        ) from None
                    if needs_refresh(locked):
                        locked.outcome = outcome.value
                        locked.operation_id = operation_id
                        locked.artifact_ref = artifact_ref
                        locked.redacted_detail = detail_text
                        locked.detail_digest = hashlib.sha256(
                            detail_text.encode("utf-8")
                        ).hexdigest()
                        await session.commit()
                        await session.refresh(locked)
                    stored_result = locked
            session.expunge(stored_result)
            return stored_result

    async def _prepare_and_promote(
        self,
        identity: ProofIdentity,
        build: ProjectCellProofResult,
        release: ProjectCellProofResult,
        permit: PromotionPermit | None,
    ) -> ProjectCellCandidate:
        require_promotion_permit(permit, current_identity=await self._identity())
        build_ref = build.artifact_ref
        verification_ref = release.artifact_ref
        if build_ref is None or verification_ref is None:
            raise MaxFinalizationConflict("green release evidence lacks artifact refs")
        assert permit is not None
        if permit.build_ref != build_ref or permit.verification_ref != verification_ref:
            raise PromotionPermitError(
                "PROMOTION_PERMIT_STALE",
                "promotion permit does not match candidate artifact refs",
            )
        snapshot_operation = uuid5(
            self.generation_run_id,
            f"snapshot:{identity.proof_key}",
        )
        await self._phase_started(
            GenerationPhase.SNAPSHOT,
            self._checkpoint(identity, GenerationPhase.SNAPSHOT, snapshot_operation),
        )
        await self._ensure_activity(
            operation_id=snapshot_operation,
            identity=identity,
            kind=ActivityKind.SNAPSHOT,
            phase=GenerationPhase.SNAPSHOT,
            allow_completed_replay=True,
        )
        require_promotion_permit(permit, current_identity=await self._identity())
        async with self.session_factory() as session:
            candidate = await prepare_candidate(
                session,
                workspace_id=identity.workspace_id,
                generation_run_id=identity.generation_run_id,
                fencing_epoch=identity.fencing_epoch,
                source_revision=identity.workspace_revision,
                migration_digest=identity.schema_data_digest,
                database_backup_ref=(
                    "database-backup/sha256/"
                    + _content_digest("database", identity.schema_data_digest)
                ),
                build_ref=build_ref,
                verification_ref=verification_ref,
            )
            await session.commit()
            candidate_id = candidate.id
        await self._finish_activity(snapshot_operation, ActivityState.COMPLETED, "prepared")
        await self._phase_finished(GenerationPhase.SNAPSHOT)

        # Named UI behavior is observed against this actual prepared candidate.
        # Generic/API-only requests have no contract and keep their existing path.
        require_promotion_permit(permit, current_identity=await self._identity())
        await require_candidate_behavior(self, candidate, identity, build_ref)
        await require_notes_observation(self, candidate, identity, build_ref)
        await require_meal_observation(self, candidate, identity, build_ref)
        await require_coordinator_acceptance(self, identity)
        require_promotion_permit(permit, current_identity=await self._identity())

        promotion_operation = uuid5(
            self.generation_run_id,
            f"promotion:{identity.proof_key}",
        )
        await self._phase_started(
            GenerationPhase.PROMOTE,
            self._checkpoint(
                identity,
                GenerationPhase.PROMOTE,
                promotion_operation,
                candidate_id,
            ),
        )
        await self._ensure_activity(
            operation_id=promotion_operation,
            identity=identity,
            kind=ActivityKind.PROMOTION,
            phase=GenerationPhase.PROMOTE,
            allow_completed_replay=True,
        )
        require_promotion_permit(permit, current_identity=await self._identity())
        async with self.session_factory() as session:
            candidate = await promote_candidate(
                session,
                candidate_id=candidate_id,
                generation_run_id=identity.generation_run_id,
                fencing_epoch=identity.fencing_epoch,
            )
            await session.commit()
            await session.refresh(candidate)
            session.expunge(candidate)
        await self._finish_activity(promotion_operation, ActivityState.COMPLETED, "accepted")
        await self._phase_finished(GenerationPhase.PROMOTE)
        return candidate

    async def _ensure_activity(
        self,
        *,
        operation_id: UUID,
        identity: ProofIdentity,
        kind: ActivityKind,
        phase: GenerationPhase,
        allow_completed_replay: bool = False,
    ) -> None:
        now = datetime.now(UTC)
        async with self.session_factory() as session:
            existing = await session.get(ProjectCellActivityLease, operation_id)
            if existing is not None:
                if (
                    existing.workspace_id != identity.workspace_id
                    or existing.fencing_epoch != identity.fencing_epoch
                    or existing.proof_key != identity.proof_key
                ):
                    raise MaxFinalizationConflict("activity replay identity mismatch")
                if existing.state == ActivityState.ACTIVE.value:
                    await heartbeat_activity(
                        session,
                        operation_id=operation_id,
                        workspace_id=identity.workspace_id,
                        fencing_epoch=identity.fencing_epoch,
                        heartbeat_at=now,
                        phase=phase.value,
                    )
                    await session.commit()
                    return
                if allow_completed_replay and existing.state == ActivityState.COMPLETED.value:
                    return
                raise MaxFinalizationConflict("terminal activity has no proof result")
            try:
                await start_activity(
                    session,
                    operation_id=operation_id,
                    workspace_id=identity.workspace_id,
                    generation_run_id=identity.generation_run_id,
                    kind=kind,
                    fencing_epoch=identity.fencing_epoch,
                    proof_key=identity.proof_key,
                    phase=phase.value,
                    now=now,
                    deadline_at=now
                    + timedelta(seconds=get_settings().max_generation_deadline_seconds),
                )
                await session.commit()
            except ProjectCellActivityConflict:
                await session.rollback()
                raise

    async def _finish_activity(
        self,
        operation_id: UUID,
        state: ActivityState,
        detail: str,
    ) -> None:
        async with self.session_factory() as session:
            await finish_activity(
                session,
                operation_id=operation_id,
                state=state,
                finished_at=datetime.now(UTC),
                diagnostic=detail,
            )
            await session.commit()

    def _checkpoint(
        self,
        identity: ProofIdentity,
        phase: GenerationPhase,
        operation_id: UUID | None = None,
        candidate_id: UUID | None = None,
    ) -> MaxFinalizationCheckpoint:
        return MaxFinalizationCheckpoint(
            generation_run_id=self.generation_run_id,
            workspace_id=identity.workspace_id,
            proof_key=identity.proof_key,
            phase=phase,
            operation_id=operation_id,
            candidate_id=candidate_id,
            acceptance_id=_content_digest(
                "acceptance",
                str(self.generation_run_id),
                identity.proof_key,
            ),
        )

    async def _phase_started(
        self,
        phase: GenerationPhase,
        checkpoint: MaxFinalizationCheckpoint,
    ) -> None:
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            state = run.agent_state.get("max_finalization", {})
            if (
                not isinstance(state, dict)
                or state.get("current_phase") != phase.value
                or type(state.get("current_phase_started_at_ms")) is not int
            ):
                record_phase_started(run, phase)
            root = dict(run.agent_state)
            raw_finalization = root.get("max_finalization")
            finalization = dict(raw_finalization) if isinstance(raw_finalization, dict) else {}
            finalization["checkpoint"] = checkpoint.to_json()
            root["max_finalization"] = finalization
            run.agent_state = root
            await session.commit()
        await self.emit(
            "generation.phase",
            {
                "phase": phase.value,
                "proof_key": checkpoint.proof_key,
                "operation_id": (str(checkpoint.operation_id) if checkpoint.operation_id else None),
            },
        )

    async def _phase_finished(self, phase: GenerationPhase) -> None:
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            state = run.agent_state.get("max_finalization", {})
            if isinstance(state, dict) and state.get("current_phase") == phase.value:
                if isinstance(state.get("current_phase_started_at_ms"), int):
                    record_phase_finished(run, phase)
            await session.commit()

    async def _counter(self, name: str) -> None:
        async with self.session_factory() as session:
            run = await self._locked_run(session)
            increment_generation_counter(run, name)
            await session.commit()

    async def _outcome(
        self,
        status: MaxFinalizationStatus,
        checkpoint: MaxFinalizationCheckpoint,
        proof: ProofBundle,
        detail: str,
    ) -> MaxFinalizationOutcome:
        safe_detail = bounded_redacted_diagnostic(detail, max_bytes=_MAX_DETAIL_BYTES)
        async with self.session_factory() as session:
            run = await session.scalar(
                select(GenerationRun)
                .where(GenerationRun.id == self.generation_run_id)
                .with_for_update()
            )
            if run is None or run.project_id != self.project_id:
                raise MaxFinalizationConflict("generation run not found for project")
            raw_activation = (
                run.agent_state.get("restoration_adaptation_activation")
                if isinstance(run.agent_state, dict)
                else None
            )
            already_completed_activation = bool(
                status is MaxFinalizationStatus.COMPLETE
                and run.status == "completed"
                and isinstance(raw_activation, dict)
                and raw_activation.get("state") == "completed"
                and raw_activation.get("publication_consumed") is True
            )
            already_cancelled_activation = bool(
                status is MaxFinalizationStatus.CANCELLED
                and run.status == "cancelled"
                and isinstance(raw_activation, dict)
                and raw_activation.get("state") == "cancelled"
                and raw_activation.get("publication_consumed") is False
            )
            if run.status not in {"running", "cancel_requested"} and not (
                already_completed_activation or already_cancelled_activation
            ):
                raise MaxFinalizationConflict("generation run is not active")
            root = dict(run.agent_state)
            raw_state = root.get("max_finalization")
            state = dict(raw_state) if isinstance(raw_state, dict) else {}
            state["checkpoint"] = checkpoint.to_json()
            state["outcome"] = status.value
            root["max_finalization"] = state
            run.agent_state = root
            record_terminal_reason(
                run,
                (
                    None
                    if status
                    in {MaxFinalizationStatus.COMPLETE, MaxFinalizationStatus.ACTIVATING}
                    else safe_detail
                ),
            )
            await session.commit()
        return MaxFinalizationOutcome(status, checkpoint, proof, safe_detail)

    async def _failed(
        self,
        identity: ProofIdentity,
        proof: ProjectCellProof,
        phase: GenerationPhase,
        result: ProjectCellProofResult,
        detail: str,
        *,
        bundle: ProofBundle | None = None,
    ) -> MaxFinalizationOutcome:
        missing_build = (
            phase is GenerationPhase.FINAL_BUILD
            and "readiness failed:" in detail
            and "Could not find a production build" in detail
        )
        migration_source_error = phase is GenerationPhase.FINAL_BUILD and any(
            f"[project-migration-source-error:{code}]" in detail
            for code in ("42P01", "42703", "42601", "42804", "42830", "42704")
        )
        build_source_error = phase is GenerationPhase.FINAL_BUILD and detail.startswith(
            _FULL_BUILD_DETAIL_PREFIX + "\n[source-repair:confirmed]\n"
        )
        runtime_source_error = (
            phase is GenerationPhase.RUNTIME_PROBE
            and result.dimension == ProofDimension.RUNTIME.value
            and detail.startswith(_RUNTIME_SOURCE_FAILURE)
        )
        if missing_build:
            detail = (
                "Repair the test/manifest that removed the production build. "
                "Do not run next dev against the production .next directory after building. "
                "Use an isolated test distDir or test next start on a separate port, "
                "and terminate the test server. Then the coordinator will rebuild.\n" + detail
            )
        outcome = await self._outcome(
            MaxFinalizationStatus.NEEDS_EDIT
            if missing_build or migration_source_error or build_source_error or runtime_source_error
            else MaxFinalizationStatus.FAILED,
            self._checkpoint(identity, phase, result.operation_id),
            bundle or ProofBundle(identity=proof),
            detail,
        )
        await self._log_terminal(outcome)
        return outcome

    async def _load_bundle(
        self,
        proof: ProjectCellProof,
        *,
        loaded_results: Mapping[ProofDimension, ProjectCellProofResult | None] | None = None,
    ) -> ProofBundle:
        # Membership distinguishes an already checked missing receipt from one
        # that still needs loading. Reuse is local to this assembly operation.
        bootstrap = (
            loaded_results[ProofDimension.BOOTSTRAP]
            if loaded_results is not None and ProofDimension.BOOTSTRAP in loaded_results
            else await self._find(proof, ProofDimension.BOOTSTRAP)
        )
        build = await self._find(proof, ProofDimension.FULL_BUILD)
        runtime = release = None
        if build is not None and build.artifact_ref:
            digest = _artifact_digest(build)
            runtime = await self._find(proof, ProofDimension.RUNTIME, artifact_digest=digest)
            release = await self._find(proof, ProofDimension.RELEASE, artifact_digest=digest)
            if release is not None and not release_receipt_matches(
                release,
                digest,
                proof.proof_key,
            ):
                release = None
        bundle = ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
            release=release,
        )
        try:
            permit = issue_promotion_permit(bundle)
        except PromotionPermitError:
            return bundle
        return ProofBundle(
            identity=proof,
            bootstrap=bootstrap,
            full_build=build,
            runtime=runtime,
            release=release,
            permit=permit,
        )

    async def _locked_run(self, session: AsyncSession) -> GenerationRun:
        run = await session.scalar(
            select(GenerationRun)
            .where(GenerationRun.id == self.generation_run_id)
            .with_for_update()
        )
        if run is None or run.project_id != self.project_id:
            raise MaxFinalizationConflict("generation run not found for project")
        if run.status not in {"running", "cancel_requested"}:
            raise MaxFinalizationConflict("generation run is not active")
        return run

    async def _log_terminal(self, outcome: MaxFinalizationOutcome) -> None:
        async with self.session_factory() as session:
            run = await session.get(GenerationRun, self.generation_run_id)
            if run is not None:
                log_finalization_outcome(
                    run,
                    outcome=outcome.status.value,
                    proof_key=outcome.checkpoint.proof_key,
                    operation_id=outcome.checkpoint.operation_id,
                )
                await session.commit()


def proof_bundle_verdict(
    proof: ProofBundle,
    *,
    require_max_data: bool,
) -> FunctionalVerdict:
    return summarize(proof.release_checks(require_max_data=require_max_data))


_ACTIVE_RUN_STATUSES = frozenset({"pending", "queued_for_capacity", "running", "cancel_requested"})


def _migration_required_reason(preservation: RestorationAdaptationProof) -> str:
    """Причина для владельца и задание агенту на починку — с нарушенным правилом.

    Код причины сам по себе бывает слишком общим: годность манифеста проверки
    решают четырнадцать правил, и без имени нарушенного агент правит вслепую.
    Правило приходит уже проверенным по форме — строчные латинские слова.
    """
    reason = preservation.reason_code or "candidate_database_changed"
    detail = getattr(preservation, "reason_detail", None)
    return f"migration_required:{reason}" + (f" ({detail})" if detail else "")


async def generation_deadline_wait(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    generation_run_id: UUID,
    now: datetime | None = None,
) -> float | None:
    """Seconds until the watchdog has to look again; None once the run is over."""
    async with session_factory() as session:
        run = await session.get(GenerationRun, generation_run_id)
        if run is None or run.status not in _ACTIVE_RUN_STATUSES:
            return None
        from yleum_api.services.generation_deadline import soft_recovery_state
        if soft_recovery_state(run) is not None:
            return None  # Invocation-owned boundaries checkpoint; watchdog cannot fail V3 work.
        deadline = generation_deadline(run)
    assert deadline.at is not None
    wait = max(0.0, (deadline.at - (now or datetime.now(UTC))).total_seconds())
    # A rejected proof puts the run back under the much nearer editing limit, so do not
    # sleep through the whole hand-off ceiling waiting to notice.
    return min(wait, _SEALED_RECHECK_SECONDS) if deadline.stage == "proof" else wait


async def run_generation_deadline_watchdog(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    generation_run_id: UUID,
) -> None:
    """Follow the run until it ends or its deadline is written.

    The deadline moves: an adaptation opens a repair window after the agent's turn and
    is exempt while its proof or activation intent is sealed, so one sleep is not enough.
    """
    database_failure_logged = False
    while True:
        try:
            wait = await generation_deadline_wait(
                session_factory=session_factory,
                generation_run_id=generation_run_id,
            )
            if wait is None:
                return
            if wait > 0:
                database_failure_logged = False
                await asyncio.sleep(wait)
                continue
            if await watch_generation_deadline(
                session_factory=session_factory,
                generation_run_id=generation_run_id,
            ):
                return
            database_failure_logged = False
        except (DBAPIError, DatabasePoolTimeout, ConnectionError, TimeoutError) as error:
            if isinstance(error, DBAPIError):
                sqlstate = str(getattr(error.orig, "sqlstate", ""))
                if not (error.connection_invalidated or sqlstate.startswith("08") or
                        sqlstate in {"40001", "40P01", "53300", "57P01", "57P02", "57P03"}):
                    raise
            if not database_failure_logged:
                logging.getLogger(__name__).warning(
                    "Generation deadline database query unavailable; retrying",
                    extra={"error_class": type(error).__name__},
                )
                database_failure_logged = True
        # Re-read the current stage after recovery; never enforce a cached
        # editing deadline while an adaptation may have sealed its proof.
        await asyncio.sleep(1.0)


def _restoration_operation_id(run: GenerationRun) -> str | None:
    binding = run.agent_state.get("restoration_adaptation")
    if not isinstance(binding, dict) or binding.get("adaptation_run_id") != str(run.id):
        return None
    try:
        return str(UUID(str(binding["operation_id"])))
    except (KeyError, ValueError):
        return None


async def watch_generation_deadline(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    generation_run_id: UUID,
    now: datetime | None = None,
) -> bool:
    """Write one terminal state when the deadline of the run's current stage expires."""
    current = now or datetime.now(UTC)
    async with session_factory() as session:
        run = await session.scalar(
            select(GenerationRun).where(GenerationRun.id == generation_run_id).with_for_update()
        )
        if run is None or run.status not in _ACTIVE_RUN_STATUSES:
            return False
        from yleum_api.services.generation_deadline import soft_recovery_state
        if soft_recovery_state(run) is not None:
            return False
        deadline = generation_deadline(run)
        if deadline.at is None or current < deadline.at:
            return False
        raw_state = run.agent_state.get("max_finalization", {})
        state = dict(raw_state) if isinstance(raw_state, dict) else {}
        raw_checkpoint = state.get("checkpoint", {})
        checkpoint = raw_checkpoint if isinstance(raw_checkpoint, dict) else {}
        # No checkpoint yet means finalization never began: the agent is still editing.
        phase = str(checkpoint.get("phase") or state.get("current_phase") or "edit")
        proof_key = str(checkpoint.get("proof_key") or "unknown")
        cancelled = run.status == "cancel_requested"
        leases = list(
            await session.scalars(
                select(ProjectCellActivityLease)
                .where(
                    ProjectCellActivityLease.generation_run_id == generation_run_id,
                    ProjectCellActivityLease.state == ActivityState.ACTIVE.value,
                )
                .order_by(ProjectCellActivityLease.started_at)
                .with_for_update()
            )
        )
        # The command or tool that was running, when there was one; a checkpoint that
        # carries no operation must not read as a lost restoration id.
        agent_operation_id = (
            str(leases[-1].operation_id) if leases else checkpoint.get("operation_id")
        )
        terminal = {
            "reason": "cancelled" if cancelled else "deadline",
            "stage": deadline.stage,
            "phase": phase,
            "restoration_operation_id": _restoration_operation_id(run),
            "agent_operation_id": str(agent_operation_id) if agent_operation_id else None,
            "proof_key": proof_key,
        }
        diagnostic = bounded_redacted_diagnostic(
            f"generation {'cancelled' if cancelled else 'deadline exceeded'}; "
            f"stage={terminal['stage']}; phase={phase}; "
            f"restoration_operation_id={terminal['restoration_operation_id'] or 'none'}; "
            f"agent_operation_id={terminal['agent_operation_id'] or 'none'}; "
            f"proof_key={proof_key}",
            max_bytes=_MAX_DETAIL_BYTES,
        )
        terminal_activity = (
            ActivityState.CANCELLED.value if cancelled else ActivityState.TIMED_OUT.value
        )
        for lease in leases:
            lease.state = terminal_activity
            lease.finished_at = max(current, lease.heartbeat_at)
            lease.heartbeat_at = lease.finished_at
            lease.redacted_diagnostic = diagnostic
        await terminalize_generation_run_locked(
            session,
            run,
            status="cancelled" if cancelled else "failed",
            error=diagnostic,
            finished_at=current,
        )
        state["outcome"] = run.status
        state["terminal_reason"] = diagnostic
        state["terminal"] = terminal
        root = dict(run.agent_state)
        root["max_finalization"] = state
        run.agent_state = root
        await session.commit()
        return True


__all__ = [
    "MaxFinalizationCheckpoint",
    "MaxFinalizationConflict",
    "MaxFinalizationCoordinator",
    "MaxFinalizationOutcome",
    "MaxFinalizationStatus",
    "ProofBundle",
    "generation_deadline_wait",
    "proof_bundle_verdict",
    "run_generation_deadline_watchdog",
    "watch_generation_deadline",
]
