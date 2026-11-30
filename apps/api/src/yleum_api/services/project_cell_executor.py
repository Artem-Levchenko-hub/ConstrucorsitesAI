from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import posixpath
import re
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import PurePosixPath
from time import monotonic
from typing import TYPE_CHECKING, Any, Literal, cast
from uuid import UUID, uuid4, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from yleum_api.core.config import get_settings
from yleum_api.core.db import get_engine
from yleum_api.models.generation_recovery_effect import GenerationRecoveryEffect
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.project import Project
from yleum_api.models.project_cell import (
    ProjectCellActivityLease,
    ProjectCellOperation,
    ProjectCellWorkspace,
)
from yleum_api.models.user import User
from yleum_api.services.agent_builder import Action, Executor
from yleum_api.services.agent_tool_diagnostics import (
    missing_shell_executable,
    record_shell_diagnostics,
)
from yleum_api.services.exact_edit import validate_exact_edit
from yleum_api.services.generation.recovery_contract import (
    RecoveryState,
    RecoveryStateV2,
    RecoveryStateV3,
)
from yleum_api.services.generation_runs import (
    ACTIVE_GENERATION_STATUSES,
    PREVIOUS_CELL_ENSURE_RECONCILIATION_REQUIRED,
    PREVIOUS_CELL_RECONCILIATION_ATTEMPTS,
    promote_generation_after_admission,
)
from yleum_api.services.max_content_delivery import public_business_config
from yleum_api.services.max_data_evolution import max_migration_contract_errors
from yleum_api.services.orchestrator_client import (
    HttpProjectCellOrchestratorClient,
    OrchestratorBadRequest,
    OrchestratorReaderInventoryUnavailable,
    OrchestratorUnavailable,
    ProjectCellAgentExecResponse,
    ProjectCellAgentOperationStatus,
    ProjectCellAgentWorkspaceSnapshot,
    ProjectCellEnvironmentRecoveryProof,
    ProjectCellPreviewSession,
    ProjectCellReleaseEnvironmentBinding,
    ProjectCellResourceResponse,
    ProjectCellWorkspaceIdentity,
    RestorationAdaptationProof,
    RestorationAdaptationWorkspace,
    project_cell_agent_bootstrap,
    project_cell_agent_exec,
    project_cell_agent_identity,
    project_cell_agent_operation_status,
    project_cell_agent_snapshot,
    project_cell_agent_write_files,
    project_cell_apply_business_config,
    project_cell_apply_draft,
    project_cell_create_preview_session,
    project_cell_environment_recovery_proof,
    project_cell_prepare_environment,
    project_cell_prepare_restoration_adaptation,
    project_cell_prove_restoration_adaptation,
)
from yleum_api.services.orchestrator_client import (
    project_cell_cleanup_restoration_adaptation as project_cell_cleanup_restoration_adaptation,
)
from yleum_api.services.project_cell_capacity import (
    release_one_stale_generation_lease,
    signal_capacity_admitted,
    wait_for_capacity,
)
from yleum_api.services.project_cell_control import inspect_project_cell_control
from yleum_api.services.project_cell_errors import raise_if_terminal_cell_error
from yleum_api.services.project_cell_lifecycle import (
    execute_cell_operation,
    reader_inventory_denied,
    replay_indeterminate_cell_operation,
)
from yleum_api.services.project_cell_proofs import ProofDimension, ProofIdentity
from yleum_api.services.project_cells import (
    ProjectCellBusy,
    ProjectCellNotFound,
    ProjectCellOwnershipError,
    ProjectCellStateConflict,
    ProjectCellValidationError,
    _stored_request_payload,
    get_or_create_workspace,
    lock_workspace_operations,
    reserve_cell_operation,
    resolve_workspace_profile,
)

if TYPE_CHECKING:
    from yleum_api.services.generation.recovery_execution import ExpiredProviderAttachment


_PROJECT_CELL_PROFILE_V1 = "docker-owner-cell-resources-v1"
_PROJECT_CELL_PROFILE_V2 = "docker-owner-cell-resources-v2"
_PROJECT_CELL_BUILD_TIMEOUT_SECONDS = 600
_PROJECT_CELL_SHELL_TIMEOUT_SECONDS = 300
_PROJECT_CELL_RELEASE_RETRY_SECONDS = 30.0
_PROJECT_CELL_RELEASE_RETRY_ATTEMPTS = 31
_PROJECT_CELL_DEPENDENCY_METADATA_STRING_FIELDS = ("packageManager",)
_PROJECT_CELL_DEPENDENCY_METADATA_OBJECT_FIELDS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
    "peerDependenciesMeta",
    "dependenciesMeta",
    "overrides",
    "resolutions",
    "pnpm",
)
_PROJECT_CELL_DEPENDENCY_METADATA_FIELDS = (
    _PROJECT_CELL_DEPENDENCY_METADATA_STRING_FIELDS
    + _PROJECT_CELL_DEPENDENCY_METADATA_OBJECT_FIELDS
)


def _sort_jsonish(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _sort_jsonish(item) for key, item in sorted(value.items(), key=str)}
    if isinstance(value, list):
        return [_sort_jsonish(item) for item in value]
    return value


def _normalize_project_cell_dependency_metadata(
    package_json_text: str,
    *,
    label: str,
) -> dict[str, Any]:
    try:
        raw = json.loads(package_json_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} package.json is invalid JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError(f"{label} package.json must contain a JSON object")
    normalized: dict[str, Any] = {}
    for field in _PROJECT_CELL_DEPENDENCY_METADATA_STRING_FIELDS:
        value = raw.get(field)
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError(f"{label} package.json {field} must be a string")
        normalized[field] = value
    for field in _PROJECT_CELL_DEPENDENCY_METADATA_OBJECT_FIELDS:
        value = raw.get(field)
        if value is None:
            continue
        if not isinstance(value, dict):
            raise ValueError(f"{label} package.json {field} must be an object")
        normalized[field] = _sort_jsonish(value)
    return normalized


def _project_cell_dependency_reuse_error(
    *,
    workspace_package_json: str,
    bundled_package_json: str,
    workspace_lockfile: str | None,
    bundled_lockfile: str | None,
) -> str | None:
    workspace_metadata = _normalize_project_cell_dependency_metadata(
        workspace_package_json,
        label="workspace",
    )
    bundled_metadata = _normalize_project_cell_dependency_metadata(
        bundled_package_json,
        label="bundled image",
    )
    if workspace_metadata != bundled_metadata:
        return (
            "Project Cell build blocked: dependency metadata differs from bundled "
            "image package.json; update dependencies outside the owner-only cell path."
        )
    if (workspace_lockfile is None) != (bundled_lockfile is None):
        return (
            "Project Cell build blocked: pnpm-lock.yaml presence differs from bundled "
            "image; cannot safely reuse bundled node_modules."
        )
    if workspace_lockfile is not None and workspace_lockfile != bundled_lockfile:
        return (
            "Project Cell build blocked: pnpm-lock.yaml differs from bundled image; "
            "cannot safely reuse bundled node_modules."
        )
    return None


def _build_project_cell_build_cmd() -> str:
    dependency_fields_json = json.dumps(list(_PROJECT_CELL_DEPENDENCY_METADATA_FIELDS))
    return "\n".join(
        [
            "set -eu",
            "if [ ! -f package.json ]; then",
            "  echo 'package.json not found' >&2",
            "  exit 1",
            "fi",
            "if [ ! -f /app/package.json ]; then",
            (
                "  echo 'bundled image package.json not found; "
                "cannot validate Project Cell dependencies' >&2"
            ),
            "  exit 1",
            "fi",
            "if [ ! -e /app/node_modules ]; then",
            (
                "  echo 'bundled image node_modules not found; "
                "cannot reuse Project Cell dependencies' >&2"
            ),
            "  exit 1",
            "fi",
            "node <<'NODE'",
            "const fs = require('fs');",
            f"const fields = {dependency_fields_json};",
            "const stringFields = new Set(['packageManager']);",
            "function readText(path) {",
            "  try {",
            "    return fs.readFileSync(path, 'utf8');",
            "  } catch (error) {",
            "    if (error && error.code === 'ENOENT') return null;",
            "    throw error;",
            "  }",
            "}",
            "function parsePackage(label, text) {",
            "  if (text === null) throw new Error(`${label} package.json not found`);",
            "  let data;",
            "  try {",
            "    data = JSON.parse(text);",
            "  } catch (_error) {",
            "    throw new Error(`${label} package.json is invalid JSON`);",
            "  }",
            "  if (!data || Array.isArray(data) || typeof data !== 'object') {",
            "    throw new Error(`${label} package.json must contain a JSON object`);",
            "  }",
            "  return data;",
            "}",
            "function sortValue(value) {",
            "  if (Array.isArray(value)) return value.map(sortValue);",
            "  if (value && typeof value === 'object') {",
            "    const out = {};",
            "    for (const key of Object.keys(value).sort()) out[key] = sortValue(value[key]);",
            "    return out;",
            "  }",
            "  return value;",
            "}",
            "function normalize(label, data) {",
            "  const out = {};",
            "  for (const field of fields) {",
            "    if (!Object.prototype.hasOwnProperty.call(data, field)) continue;",
            "    const value = data[field];",
            "    if (value == null) continue;",
            "    if (stringFields.has(field)) {",
            "      if (typeof value !== 'string') {",
            "        throw new Error(`${label} package.json ${field} must be a string`);",
            "      }",
            "      out[field] = value;",
            "      continue;",
            "    }",
            "    if (Array.isArray(value) || typeof value !== 'object') {",
            "      throw new Error(`${label} package.json ${field} must be an object`);",
            "    }",
            "    out[field] = sortValue(value);",
            "  }",
            "  return out;",
            "}",
            (
                "const workspaceMetadata = normalize("
                "'workspace', parsePackage('workspace', readText('package.json')));"
            ),
            (
                "const bundledMetadata = normalize("
                "'bundled image', parsePackage('bundled image', readText('/app/package.json')));"
            ),
            "if (JSON.stringify(workspaceMetadata) !== JSON.stringify(bundledMetadata)) {",
            (
                "  throw new Error('Project Cell build blocked: dependency metadata "
                "differs from bundled image package.json; update dependencies outside "
                "the owner-only cell path.');"
            ),
            "}",
            "const workspaceLock = readText('pnpm-lock.yaml');",
            "const bundledLock = readText('/app/pnpm-lock.yaml');",
            "if ((workspaceLock === null) !== (bundledLock === null)) {",
            (
                "  throw new Error('Project Cell build blocked: pnpm-lock.yaml "
                "presence differs from bundled image; cannot safely reuse bundled "
                "node_modules.');"
            ),
            "}",
            "if (workspaceLock !== null && workspaceLock !== bundledLock) {",
            (
                "  throw new Error('Project Cell build blocked: pnpm-lock.yaml "
                "differs from bundled image; cannot safely reuse bundled "
                "node_modules.');"
            ),
            "}",
            "NODE",
            # Cells are migration-owned, just like their draft runtime. Schema
            # reconciliation would treat the migration ledger/indexes as drift.
            "node scripts/apply-migrations.mjs",
            "rm -rf -- .next/types/app .next/types/validator.ts || true",
            "if grep -q '\"typecheck\"' package.json; then",
            "  pnpm typecheck",
            "else",
            "  ./node_modules/.bin/tsc --noEmit -p ./tsconfig.json",
            "fi",
        ]
    )


_PROJECT_CELL_BUILD_CMD = _build_project_cell_build_cmd()
_MAX_READ_CHARS = 16_000
_MAX_GREP_MATCHES = 200
_MAX_GREP_CHARS = 16_000


class ProjectCellExecutorUnavailable(RuntimeError):
    """Selected owner-only Project Cell path could not be prepared safely."""


class ProjectCellCommandRole(StrEnum):
    BOOTSTRAP = "bootstrap"
    FAST_CHECK = "fast_check"
    FULL_BUILD = "full_build"
    RESTORE_RUNTIME = "restore_runtime"


@dataclass(frozen=True, slots=True)
class FullBuildStartupTransition:
    before: ProofIdentity
    after: ProofIdentity
    operation_id: UUID


FAILED_FULL_BUILD_ENVIRONMENT_TRANSITION = "[failed-full-build-environment-transition:v1]"


@dataclass(frozen=True, slots=True)
class FailedFullBuildEnvironmentTransition:
    """A failed command changed only its environment; this certifies no success."""

    before: ProofIdentity
    after: ProofIdentity
    operation_id: UUID
    exit_code: int


@dataclass(frozen=True, slots=True)
class ProjectCellCommandObservation:
    operation_id: UUID
    role: ProjectCellCommandRole | None
    ok: bool
    timed_out: bool
    redacted_detail: str
    before: ProofIdentity
    after: ProofIdentity
    invalidated_dimensions: frozenset[ProofDimension]
    full_build_startup_transition: FullBuildStartupTransition | None = None
    failed_full_build_environment_transition: FailedFullBuildEnvironmentTransition | None = None
    product_test_failed: bool = False
    product_test_deferred: bool = False


@dataclass(slots=True)
class _ShellDiagnostics:
    started_at: float
    timings: dict[str, float] = dataclass_field(default_factory=dict)
    exit_code: int | None = None
    timed_out: bool | None = None
    not_started: bool = False
    replayed_result: bool = False
    reason_code: str | None = None
    missing_executable: str | None = None

    @contextmanager
    def measure(self, phase: Literal["dispatch", "workspace_sync"]) -> Iterator[None]:
        started_at = monotonic()
        try:
            yield
        except Exception:
            if phase == "workspace_sync" and not self.not_started:
                self.reason_code = "workspace_sync_failed"
            raise
        finally:
            self.timings[phase] = self.timings.get(phase, 0) + (monotonic() - started_at)

    def observe_terminal(
        self, result: ProjectCellAgentExecResponse, *, verified_tracked: bool = False,
    ) -> None:
        self.timed_out = result.timed_out
        if result.shell_dispatch in {"rejected", "start_timeout"}:
            self.not_started = True
            self.reason_code = "timeout" if result.timed_out else "dispatch_rejected"
            return
        # Timeouts can carry synthetic statuses. The synthetic 126 belongs to
        # the legacy guard, and tracked receipts require a portable workspace.
        if result.timed_out:
            return
        if result.exit_code == 126 and not verified_tracked and result.shell_dispatch != "exited":
            return
        self.exit_code = result.exit_code
        if result.exit_code == 127:
            self.missing_executable = missing_shell_executable(result.detail)
            if self.missing_executable is not None:
                self.reason_code = "executable_not_found"

    def record(self) -> None:
        timings_ms = {phase: round(seconds * 1000) for phase, seconds in self.timings.items()}
        timings_ms["total"] = round((monotonic() - self.started_at) * 1000)
        data: dict[str, object] = {"timings_ms": timings_ms}
        data["shell_outcome"] = "not_started" if self.not_started else (
            "unknown" if self.timed_out is None else "terminal"
        )
        if self.exit_code is not None:
            data["exit_code"] = self.exit_code
        if self.timed_out is not None:
            data["timed_out"] = self.timed_out
        if self.reason_code is not None:
            data["reason_code"] = self.reason_code
        if self.missing_executable is not None:
            data["missing_executable"] = self.missing_executable
        if self.replayed_result:
            data["replayed_result"] = True
        record_shell_diagnostics(data)


def _shell_preflight_rejected(
    error: OrchestratorBadRequest, *, expected_revision: str, tracked: bool,
) -> bool:
    details = error.details
    if (
        error.status_code != 409 or error.upstream_code != "conflict"
        or details is None or details.get("effect_applied") is not False
    ):
        return False
    if details.keys() == {"effect_applied", "expected_revision", "current_revision"}:
        current_revision = details["current_revision"]
        return (
            details["expected_revision"] == expected_revision
            and isinstance(current_revision, str) and current_revision != expected_revision
            and re.fullmatch(r"[0-9a-f]{64}", current_revision) is not None
        )
    # Tracked commands can fail this same lease check after effects or during replay.
    return not tracked and details.keys() == {
        "effect_applied", "generation_run_id", "fencing_epoch",
    }


def invalidated_dimensions(
    before: ProofIdentity,
    after: ProofIdentity,
) -> frozenset[ProofDimension]:
    if (
        before.fencing_epoch != after.fencing_epoch
        or before.cell_manifest_digest != after.cell_manifest_digest
        or before.base_image_digest != after.base_image_digest
        or before.toolchain_digest != after.toolchain_digest
        or before.resource_profile_version != after.resource_profile_version
    ):
        return frozenset(ProofDimension)
    invalid: set[ProofDimension] = set()
    if before.dependency_digest != after.dependency_digest:
        invalid.update(ProofDimension)
    if before.workspace_revision != after.workspace_revision:
        invalid.update(
            {
                ProofDimension.FAST_CHECK,
                ProofDimension.FULL_BUILD,
                ProofDimension.RUNTIME,
                ProofDimension.RELEASE,
            }
        )
    if before.schema_data_digest != after.schema_data_digest:
        invalid.update({ProofDimension.BOOTSTRAP, ProofDimension.RUNTIME, ProofDimension.RELEASE})
    if before.build_config_digest != after.build_config_digest:
        invalid.update(
            {
                ProofDimension.FAST_CHECK,
                ProofDimension.FULL_BUILD,
                ProofDimension.RUNTIME,
                ProofDimension.RELEASE,
            }
        )
    return frozenset(invalid)


def restored_environment_transition_matches(
    before: ProofIdentity, after: ProofIdentity, compilation: object,
) -> bool:
    """Permit only an actual process change over the same freshly observed content."""
    if before == after:
        return True
    if not isinstance(compilation, dict):
        return False
    return _same_content_environment_transition(
        before, after, compilation.get("environment_transition"),
        protocol="restored-environment-transition/v1",
    )


def _same_content_environment_transition(
    before: ProofIdentity, after: ProofIdentity, transition: object, *, protocol: str,
) -> bool:
    if (
        type(transition) is not dict
        or set(transition) != {
            "protocol", "version", "content_digest", "before_incarnation", "after_incarnation",
        }
        or transition.get("protocol") != protocol
        or type(transition.get("version")) is not int or transition["version"] != 1
        or any(type(transition.get(key)) is not str
               or re.fullmatch(r"[0-9a-f]{64}", transition[key]) is None
               for key in ("content_digest", "before_incarnation", "after_incarnation"))
        or replace(before, base_image_digest=after.base_image_digest,
                   toolchain_digest=after.toolchain_digest) != after
    ):
        return False
    for identity, key in ((before, "before_incarnation"), (after, "after_incarnation")):
        digest = hashlib.sha256(json.dumps({
            "protocol": "project-machine-environment-incarnation/v1",
            "content_digest": transition["content_digest"],
            "startup_incarnation": transition[key],
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if identity.base_image_digest != digest or identity.toolchain_digest != digest:
            return False
    return True


def full_build_startup_transition(
    before: ProofIdentity, after: ProofIdentity, compilation: object, migration: object, *,
    project_id: UUID, owner_id: UUID, operation_id: UUID,
    ok: bool, timed_out: bool, exit_code: int | None,
) -> FullBuildStartupTransition | None:
    """Authorize only an exact same-content FULL_BUILD controller restart.

    The caller supplies authenticated terminal command evidence. This does not
    normalize the new process into the old identity or carry any green proof.
    """
    if (ok is not True or timed_out is not False or type(exit_code) is not int or exit_code != 0
            or before == after or type(compilation) is not dict or type(migration) is not dict):
        return None
    transition = compilation.get("full_build_startup_transition")
    core_keys = {"protocol", "version", "content_digest", "before_incarnation", "after_incarnation"}
    binding = {
        "workspace_id": str(before.workspace_id), "project_id": str(project_id),
        "owner_id": str(owner_id), "generation_run_id": str(before.generation_run_id),
        "fencing_epoch": before.fencing_epoch, "operation_id": str(operation_id),
        "source_revision": before.workspace_revision,
        "manifest_digest": before.cell_manifest_digest,
    }
    if (type(transition) is not dict
            or set(transition) != core_keys | set(binding) | {
                "role", "compilation_sha256", "migration_sha256",
            }
            or transition.get("role") != "full_build"
            or type(transition.get("fencing_epoch")) is not int
            or any(transition.get(key) != value for key, value in binding.items())
            or not _same_content_environment_transition(
                before, after, {key: transition[key] for key in core_keys},
                protocol="full-build-startup-transition/v1",
            )
            or compilation.get("collector_version") != "next-fixed-data-v1"
            or type(compilation.get("fencing_epoch")) is not int
            or type(migration.get("fencing_epoch")) is not int
            or any(compilation.get(key) != value for key, value in binding.items()
                   if key != "owner_id")
            or not valid_project_migration_receipt(
                migration, workspace_id=before.workspace_id,
                generation_run_id=before.generation_run_id, fencing_epoch=before.fencing_epoch,
                source_revision=before.workspace_revision, adaptation=False,
            )):
        return None

    def digest(value: dict[str, Any]) -> str:
        return hashlib.sha256(json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
        ).encode()).hexdigest()

    try:
        compiled = {key: value for key, value in compilation.items()
                    if key != "full_build_startup_transition"}
        if (transition["compilation_sha256"] != digest(compiled)
                or transition["migration_sha256"] != digest(migration)):
            return None
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return None
    return FullBuildStartupTransition(before, after, operation_id)


def _full_build_response_identities(
    response: ProjectCellAgentExecResponse, identity: ProofIdentity,
) -> tuple[ProofIdentity, ProofIdentity] | None:
    """Decode a retained command without normalizing its BEFORE into AFTER."""
    if (response.operation_id is None or response.before_identity is None
            or response.after_identity is None
            or response.workspace_revision != identity.workspace_revision):
        return None

    def convert(raw: ProjectCellWorkspaceIdentity) -> ProofIdentity:
        return replace(
            identity, workspace_revision=raw.workspace_revision,
            dependency_digest=raw.dependency_digest, schema_data_digest=raw.schema_data_digest,
            cell_manifest_digest=raw.cell_manifest_digest, base_image_digest=raw.environment_digest,
            toolchain_digest=raw.environment_digest, build_config_digest=raw.build_config_digest,
        )

    try:
        before, after = convert(response.before_identity), convert(response.after_identity)
    except (TypeError, ValueError):
        return None
    if after != identity:
        return None
    return before, after


def full_build_response_transition(
    response: ProjectCellAgentExecResponse, identity: ProofIdentity, *,
    project_id: UUID, owner_id: UUID,
) -> FullBuildStartupTransition | None:
    """Reload a retained authenticated success against an exact current AFTER."""
    identities = _full_build_response_identities(response, identity)
    if identities is None:
        return None
    before, after = identities
    assert response.operation_id is not None
    return full_build_startup_transition(
        before, after, response.compiled_asset_receipt, response.project_migration_receipt,
        project_id=project_id, owner_id=owner_id, operation_id=response.operation_id,
        ok=response.ok, timed_out=response.timed_out, exit_code=response.exit_code,
    )


def failed_full_build_environment_transition(
    before: ProofIdentity, after: ProofIdentity, *, operation_id: UUID,
    ok: bool, timed_out: bool, exit_code: int | None,
) -> FailedFullBuildEnvironmentTransition | None:
    """Scope a terminal failure to unchanged source, never to a green build.

    The caller must authenticate the owned FULL_BUILD response. The coordinator
    still verifies current AFTER files and a repairable diagnostic before using
    this transition. No compilation, migration or startup success is asserted.
    """
    if (ok is not False or timed_out is not False or type(exit_code) is not int
            or exit_code == 0 or before == after
            or before.base_image_digest != before.toolchain_digest
            or after.base_image_digest != after.toolchain_digest
            or replace(before, base_image_digest=after.base_image_digest,
                       toolchain_digest=after.toolchain_digest) != after):
        return None
    return FailedFullBuildEnvironmentTransition(before, after, operation_id, exit_code)


def failed_full_build_response_transition(
    response: ProjectCellAgentExecResponse, identity: ProofIdentity, *,
    project_id: UUID, owner_id: UUID,
) -> FailedFullBuildEnvironmentTransition | None:
    """Decode only an owned failed response; callers retain its original lease."""
    identities = _full_build_response_identities(response, identity)
    if identities is None:
        return None
    assert response.operation_id is not None
    receipt = response.command_receipt
    if receipt is not None and (
        receipt.workspace_id != identity.workspace_id or receipt.project_id != project_id
        or receipt.owner_id != owner_id or receipt.generation_run_id != identity.generation_run_id
        or receipt.operation_id != response.operation_id
        or receipt.dispatch_fencing_epoch != identity.fencing_epoch
    ):
        return None
    return failed_full_build_environment_transition(
        *identities, operation_id=response.operation_id,
        ok=response.ok, timed_out=response.timed_out, exit_code=response.exit_code,
    )


def valid_project_migration_receipt(
    receipt: object, *, workspace_id: UUID, generation_run_id: UUID, fencing_epoch: int,
    source_revision: str, adaptation: bool,
) -> bool:
    if not isinstance(receipt, dict):
        return False
    expected = {
        "contract": "project-migrations-v1",
        "mode": "verify_only" if adaptation else "apply",
        "workspace_id": str(workspace_id), "generation_run_id": str(generation_run_id),
        "fencing_epoch": fencing_epoch, "source_revision": source_revision,
    }
    return (
        all(receipt.get(key) == value for key, value in expected.items())
        and type(receipt.get("migration_count")) is int
        and 0 <= receipt["migration_count"] <= 256
        and all(
            isinstance(receipt.get(key), str)
            and re.fullmatch(r"[0-9a-f]{64}", receipt[key]) is not None
            for key in ("source_digest", "database_identity", "catalog_digest")
        )
    )


def valid_platform_bootstrap_receipt(
    receipt: object, *, before: ProofIdentity, after: ProofIdentity,
    operation_id: UUID, source: str,
) -> bool:
    """Only the bound controller proof can certify pre-model platform DDL."""
    from yleum_api.services.project_cell_proofs import MAX_BOOTSTRAP_CONTRACT_VERSION

    if not valid_project_migration_receipt(
        receipt, workspace_id=before.workspace_id,
        generation_run_id=before.generation_run_id, fencing_epoch=before.fencing_epoch,
        source_revision=before.workspace_revision, adaptation=False,
    ) or not isinstance(receipt, dict):
        return False
    core = receipt.get("platform_core_bootstrap")
    expected = {
        "contract": MAX_BOOTSTRAP_CONTRACT_VERSION,
        "migration_path": "drizzle/0003_owner_management.sql",
        "migration_sha256": hashlib.sha256(source.encode()).hexdigest(),
        "operation_id": str(operation_id),
        "schema_data_digest": after.schema_data_digest,
    }
    return (
        type(receipt.get("fencing_epoch")) is int
        and receipt["migration_count"] >= 1
        and type(core) is dict and core == expected
        and replace(before, base_image_digest=after.base_image_digest,
                    toolchain_digest=after.toolchain_digest) == after
    )


def _requires_platform_bootstrap_receipt(files: dict[str, str]) -> bool:
    if "drizzle/0003_owner_management.sql" not in files:
        return False
    try:
        manifest = json.loads(files.get(".omnia/cell.json", ""))
    except (TypeError, ValueError):
        return False  # The controller rejects a malformed portable manifest before execution.
    return (
        isinstance(manifest, dict) and type(manifest.get("app_config_protocol")) is int
        and manifest["app_config_protocol"] == 1
    )


def portable_selected(capabilities: dict[str, object], files: dict[str, str]) -> bool:
    # Capability comes from the selected trusted provider; a source file alone
    # must never weaken legacy checks or advertise unavailable execution.
    return capabilities.get("portable_machine") is True and ".omnia/cell.json" in files


def _portable_build_role(files: dict[str, str]) -> str:
    """Route the old build action to the manifest's current build contract.

    The controller still validates the complete manifest and executes its tasks;
    legacy manifests retain their mandatory build/test validation there.
    """
    try:
        manifest = json.loads(files.get(".omnia/cell.json", ""))
    except (ValueError, TypeError):
        raise ValueError("Invalid portable machine manifest") from None
    tasks = manifest.get("tasks", []) if isinstance(manifest, dict) else None
    if not isinstance(tasks, list) or any(not isinstance(task, dict) for task in tasks):
        raise ValueError("Invalid portable machine manifest")
    return "full_build" if any(task.get("role") == "full_build" for task in tasks) else "build"


def adaptation_execution_capability_gap(capabilities: dict[str, object]) -> str | None:
    """Reject adaptive agent execution until the controller proves isolation.

    This gate runs immediately after the trusted bootstrap snapshot and before an
    executor handle reaches the model. A prompt or a later promotion gate cannot
    protect live data from commands already executed by the adaptive agent.
    """

    if (
        capabilities.get("restoration_adaptation_database_copy_v1") is not True
        or capabilities.get("database_admin") != "isolated_copy"
    ):
        return "изолированная копия базы данных не подтверждена"
    return None


def _adaptation_binding(value: object, generation_run_id: UUID) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ProjectCellExecutorUnavailable("Сохранённая адаптация повреждена.")
    required = {
        "operation_id",
        "adaptation_run_id",
        "source_snapshot_id",
        "base_draft_snapshot_id",
        "source_commit_sha",
        "sha256",
    }
    if not required.issubset(value):
        raise ProjectCellExecutorUnavailable("Сохранённая адаптация неполна.")
    if value.get("adaptation_run_id") != str(generation_run_id):
        raise ProjectCellExecutorUnavailable("Сохранённая адаптация привязана к другому запуску.")
    try:
        return {
            "operation_id": UUID(str(value["operation_id"])),
            "source_snapshot_id": UUID(str(value["source_snapshot_id"])),
            "base_draft_snapshot_id": UUID(str(value["base_draft_snapshot_id"])),
            "source_commit_sha": str(value["source_commit_sha"]),
            "adaptation_bundle_digest": str(value["sha256"]),
        }
    except (TypeError, ValueError, AttributeError) as exc:
        raise ProjectCellExecutorUnavailable("Сохранённая адаптация повреждена.") from exc


@dataclass(frozen=True, slots=True)
class ProjectCellExecutorHandle:
    execute: Executor
    sync_preview: Callable[[], Awaitable[ProjectCellPreviewSyncResult]]
    snapshot_files: Callable[[], Awaitable[dict[str, str]]]
    stage_patch: Callable[[dict[str, str], tuple[str, ...]], Awaitable[None]]
    stage_files: Callable[[dict[str, str]], Awaitable[None]]
    apply_external_files: Callable[[dict[str, str]], Awaitable[None]]
    export_files: Callable[[], Awaitable[dict[str, str]]]
    workspace_id: UUID
    create_preview_session: Callable[[], Awaitable[ProjectCellPreviewSession]]
    release: Callable[[], Awaitable[None]]
    refresh_snapshot_files: Callable[[], Awaitable[dict[str, str]]] | None = None
    applied_migration_paths: Callable[[], Awaitable[frozenset[str]]] | None = None
    current_identity: Callable[[], Awaitable[ProofIdentity]] | None = None
    prepare_environment: Callable[[str, str], Awaitable[ProofIdentity]] | None = None
    run_role: (
        Callable[[ProjectCellCommandRole, UUID], Awaitable[ProjectCellCommandObservation]] | None
    ) = None
    replay_role_response: (
        Callable[
            [ProjectCellCommandRole, ProjectCellAgentExecResponse, ProofIdentity],
            Awaitable[ProjectCellCommandObservation],
        ]
        | None
    ) = None
    runtime_probe: Callable[[str], Awaitable[Any]] | None = None
    operation_status: Callable[[UUID], Awaitable[ProjectCellAgentOperationStatus]] | None = None
    capabilities: dict[str, object] = dataclass_field(default_factory=dict)
    is_portable: Callable[[], bool] = lambda: False
    control_workspace_id: UUID | None = None
    control_fencing_epoch: int | None = None
    restoration_adaptation_workspace: RestorationAdaptationWorkspace | None = None
    prove_restoration_adaptation: (
        Callable[[ProofIdentity, str, int], Awaitable[RestorationAdaptationProof]] | None
    ) = None
    release_for_completion: Callable[[], Awaitable[None]] | None = None
    seed_business_config: Callable[[int, dict[str, Any]], Awaitable[None]] | None = None
    resolve_full_build_operation: (
        Callable[[str, str], Awaitable[tuple[UUID, UUID] | None]] | None
    ) = None
    prove_environment_recovery: (
        Callable[[UUID], Awaitable[ProjectCellEnvironmentRecoveryProof | None]] | None
    ) = None
    # Inspect the existing fenced runtime without syncing files, waking or building.
    existing_preview_session: Callable[[], Awaitable[ProjectCellPreviewSession]] | None = None
    run_preview_build: Callable[[UUID], Awaitable[ProjectCellCommandObservation]] | None = None


# Оркестратор отвечает этой фразой из трёх мест (routers/workspace.py), с кодом
# 409 или 503. Различать по тексту хрупко, и лучше было бы отдельным кодом
# ответа — но это правка на двух сторонах с жёстким порядком выкатки (см.
# c39ebf21). Пока признак опознаётся здесь, в одном месте, и закреплён тестом с
# обеих сторон: если оркестратор изменит фразу, тест упадёт, а не тихо вернёт
# ложную тревогу владельцу.
_DRAFT_RUNTIME_ABSENT = "draft runtime is not running"


def draft_runtime_absent(exc: OrchestratorBadRequest) -> bool:
    """Отказ означает «среды нет», а не «не удалось её починить».

    Фраза доходит в двух видах: как есть и с приставкой транспорта
    «Orchestrator rejected request: ». Сравнение целиком пропускало второй вид —
    и пропускало ровно там, где это важнее всего: на проде 25.09 предупреждение
    «среда может показывать небезопасный черновик» снова появилось при
    остановленной среде, потому что до платформы фраза дошла с приставкой.
    """
    message = exc.message.strip()
    return exc.status_code in (409, 503) and (
        message == _DRAFT_RUNTIME_ABSENT or message.endswith(": " + _DRAFT_RUNTIME_ABSENT)
    )


@dataclass(frozen=True, slots=True)
class ProjectCellPreviewSyncResult:
    generated_files: dict[str, str]
    failure: str | None
    # Живой среды не было вовсе: откатывать нечего, и пугать владельца нечем.
    runtime_absent: bool = False


async def _active_agent_build_command(
    session: AsyncSession, run: GenerationRun,
    state: RecoveryState | None, workspace: ProjectCellWorkspace,
) -> bool:
    from yleum_api.services.generation_deadline import is_restoration_adaptation
    from yleum_api.services.project_cell_agent_release_command import (
        AGENT_DEADLINE_BUILD_TOOL_KEY,
        agent_build_command_cursor,
    )

    if (
        not isinstance(state, RecoveryStateV3) or not agent_build_command_cursor(state)
        or is_restoration_adaptation(run) or run.status != "running"
        or run.execution_backend != "worker" or run.response_mode not in {"build", "edit"}
    ):
        return False
    cursor, binding = state.execution, state.binding
    assert binding is not None and cursor.pending_effect_id is not None
    if (
        cursor.physical_state not in {"active", "release_pending"}
        or cursor.control_workspace_id != workspace.id
        or binding.workspace_id != str(workspace.id)
        or cursor.control_fencing_epoch != workspace.fencing_epoch
        or binding.fencing_epoch != workspace.fencing_epoch
    ):
        return False
    activity, effect = ProjectCellActivityLease, GenerationRecoveryEffect
    return await session.scalar(
        select(activity.operation_id)
        .join(effect, effect.operation_id == activity.operation_id)
        .where(
            activity.workspace_id == workspace.id, activity.generation_run_id == run.id,
            activity.fencing_epoch == workspace.fencing_epoch, activity.state == "active",
            activity.kind == "command", activity.phase == "fast_check",
            effect.effect_id.in_(
                uuid5(cursor.pending_effect_id, f"physical:{ordinal}") for ordinal in (0, 1)
            ),
            effect.run_id == run.id, effect.project_id == run.project_id,
            effect.user_id == run.user_id,
            effect.logical_step_seq == cursor.logical_step_seq, effect.kind == "tool",
            effect.tool_call_id == AGENT_DEADLINE_BUILD_TOOL_KEY,
            effect.state.in_(("inflight", "confirmed")),
        )
    ) is not None


async def _release_generation_lease(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    generation_run_id: UUID,
    profile_version: str,
    expected_fencing_epoch: int | None = None,
    adaptation_stopping: bool = False,
    completion_ready: bool = False,
) -> None:
    from yleum_api.services.generation.completion_release import (
        GenerationReleasePending,
        retain_completion_release,
    )
    from yleum_api.services.generation.recovery_contract import decode_recovery
    from yleum_api.services.generation.recovery_execution import recovery_state

    async def locked_run(session: AsyncSession) -> GenerationRun:
        await lock_workspace_operations(session, workspace_id)
        hint = await session.get(GenerationRun, generation_run_id)
        if hint is None:
            raise ProjectCellExecutorUnavailable("Generation disappeared during release")
        project = await session.get(Project, hint.project_id, with_for_update=True)
        run = await session.get(
            GenerationRun, generation_run_id, with_for_update=True, populate_existing=True,
        )
        if run is None or project is None or project.owner_id != run.user_id:
            raise ProjectCellExecutorUnavailable("Generation release ownership changed")
        return run

    def retain_release(run: GenerationRun, operation_id: UUID, fence: int, phase: str) -> None:
        state = recovery_state(run)
        if not isinstance(state, RecoveryStateV2):
            return
        raw = state.model_dump(mode="json")
        raw["execution"].update(
            physical_state=phase, release_operation_id=str(operation_id),
            control_workspace_id=str(workspace_id), control_fencing_epoch=fence,
        )
        raw["state_revision"] += 1
        updated = decode_recovery(raw)
        assert updated is not None
        run.agent_state = {**run.agent_state, "recovery_v1": updated.model_dump(mode="json")}

    async with session_factory() as session:
        run = await locked_run(session)
        state = recovery_state(run)
        workspace = await session.get(ProjectCellWorkspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise ProjectCellExecutorUnavailable("Project Cell workspace disappeared")
        if expected_fencing_epoch is not None and workspace.fencing_epoch != expected_fencing_epoch:
            raise ProjectCellExecutorUnavailable("Adaptation control lease changed before release")
        if expected_fencing_epoch is not None:
            valid_stop = adaptation_stopping and run.status in {
                "cancel_requested", "cancelled", "failed",
            }
            valid_yield = not adaptation_stopping and run.status == "running" and (
                isinstance(state, RecoveryStateV2)
                and state.phase in {"waiting_dependency", "reconciling", "needs_input"}
            )
            if not isinstance(state, RecoveryStateV2) or not (valid_stop or valid_yield):
                raise ProjectCellExecutorUnavailable("Adaptation yield/stop changed before release")
        if expected_fencing_epoch is not None:
            if await session.scalar(select(ProjectCellActivityLease.operation_id).where(
                ProjectCellActivityLease.workspace_id == workspace_id,
                ProjectCellActivityLease.state == "active",
            ).limit(1)) is not None:
                raise ProjectCellExecutorUnavailable("Adaptation activity changed before release")
        if workspace.generation_run_id is None:
            return  # Absence never manufactures a release receipt for recovery.
        if workspace.generation_run_id != generation_run_id:
            raise ProjectCellExecutorUnavailable("Project Cell generation lease changed")
        key = f"generation:{generation_run_id}:release:{profile_version}"
        request: dict[str, object] = {}
        if isinstance(state, RecoveryStateV2):
            key += f":cycle:{state.execution.lease_cycle_seq}"
            if state.execution.physical_state == "release_pending":
                previous = await session.get(
                    ProjectCellOperation, state.execution.release_operation_id,
                )
                if (previous is None or previous.workspace_id != workspace_id
                        or previous.generation_run_id != run.id or previous.kind != "release"
                        or previous.idempotency_key != key):
                    raise ProjectCellExecutorUnavailable("Generation release intent changed")
                request = _stored_request_payload(previous)
            elif (isinstance(state, RecoveryStateV3) and state.environment_rebind_supported
                    and run.status == "running" and state.phase != "needs_input"
                    and expected_fencing_epoch is None and not completion_ready
                    and "restoration_adaptation" not in run.agent_state):
                binding = state.binding
                if (binding is None or binding.workspace_id != str(workspace_id)
                        or binding.fencing_epoch != workspace.fencing_epoch
                        or state.execution.physical_state != "active"):
                    raise ProjectCellExecutorUnavailable("Generation release binding changed")
                request = {"require_environment_proof": ProjectCellReleaseEnvironmentBinding(
                    source_sha256=binding.source_sha256,
                    environment_sha256=binding.environment_sha256,
                ).model_dump(mode="json")}
        operation, _ = await reserve_cell_operation(
            session, workspace_id=workspace_id, generation_run_id=generation_run_id,
            kind="release", idempotency_key=key, request=request,
        )
        defer_command_release = (
            not completion_ready and expected_fencing_epoch is None
            and not request and operation.status == "pending"
            and await _active_agent_build_command(session, run, state, workspace)
        )
        retain_release(run, operation.id, workspace.fencing_epoch, "release_pending")
        completion_handoff = completion_ready and await retain_completion_release(
            session, run=run, workspace=workspace, operation=operation,
            profile_version=profile_version,
        )
        await session.commit()
    if defer_command_release:
        # The tracked command still owns this fence. Maintenance reads its
        # receipt before dispatching the existing release intent.
        raise ProjectCellExecutorUnavailable("Project Cell release awaits its tracked command")
    client = HttpProjectCellOrchestratorClient()
    deadline = monotonic() + _PROJECT_CELL_RELEASE_RETRY_SECONDS
    outcome = await execute_cell_operation(session_factory, operation.id, client)
    for _attempt in range(_PROJECT_CELL_RELEASE_RETRY_ATTEMPTS - 1):
        if not reader_inventory_denied(outcome) or monotonic() + 1 >= deadline:
            break
        await asyncio.sleep(1)
        if monotonic() >= deadline:
            break
        # A reader denial can occur after checkpoint/halt. Only the existing
        # durable operation's identity, digest and fence authorize its replay.
        outcome = await replay_indeterminate_cell_operation(
            session_factory, operation.id, client,
        )
    response = outcome.response
    if (outcome.status != "completed" or response is None
        or response.workspace_id != workspace_id or response.fencing_epoch is None
        or response.state != "resources_ready"):
        if completion_handoff and outcome.status in {
            "pending", "running", "waiting_capacity", "indeterminate",
        }:
            raise GenerationReleasePending("generation release awaits its durable receipt")
        raise ProjectCellExecutorUnavailable(f"Project Cell release failed: {outcome.status}")
    async with session_factory() as session:
        run = await locked_run(session)
        workspace = await session.get(ProjectCellWorkspace, workspace_id, with_for_update=True)
        if workspace is None:
            raise ProjectCellExecutorUnavailable("Project Cell workspace disappeared")
        if (workspace.generation_run_id != generation_run_id
            or workspace.fencing_epoch != response.fencing_epoch):
            raise ProjectCellExecutorUnavailable(
                "Project Cell generation lease changed during release confirmation"
            )
        workspace.generation_run_id = None
        workspace.updated_at = datetime.now(UTC)
        retain_release(run, operation.id, response.fencing_epoch, "released")
        await session.commit()


async def _wait_for_previous_cell_reconciliation(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    project_id: UUID,
    user_id: UUID,
    run_id: UUID,
    workspace_id: UUID,
    previous_run_id: UUID,
    emit: Callable[[dict[str, object]], Awaitable[None]] | None,
) -> None:
    """Wait for an already dispatched dependency, without taking over its effect.

    Admission stays pending: the supervisor owns this prequeue execution. Each
    observation releases its transaction before waiting, allowing the old
    dispatcher to finish. Unknown/terminal effects still use the fenced reclaimer.
    """
    deadline: datetime | None = None
    last_emitted_at: float | None = None
    while True:
        async with session_factory() as session:
            project = await session.get(Project, project_id)
            run = await session.get(GenerationRun, run_id)
            workspace = await session.get(ProjectCellWorkspace, workspace_id)
            if (
                project is None
                or run is None
                or workspace is None
                or project.owner_id != user_id
                or run.user_id != user_id
                or run.project_id != project_id
                or workspace.owner_id != user_id
                or workspace.project_id != project_id
                or workspace.generation_run_id not in {None, previous_run_id}
            ):
                raise ProjectCellOwnershipError("Project Cell admission ownership changed")
            if run.status == "cancel_requested" or run.status not in ACTIVE_GENERATION_STATUSES:
                raise ProjectCellStateConflict("Generation is no longer active")
            if deadline is None:
                deadline = run.created_at + timedelta(
                    seconds=get_settings().project_cell_capacity_wait_seconds
                )
            running_operation = await session.scalar(
                select(ProjectCellOperation.id)
                .where(
                    ProjectCellOperation.workspace_id == workspace_id,
                    ProjectCellOperation.generation_run_id == previous_run_id,
                    ProjectCellOperation.kind.in_(("ensure", "reconcile")),
                    ProjectCellOperation.status == "running",
                )
                .limit(1)
            )
        remaining = (deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise TimeoutError("Project Cell capacity queue deadline exceeded")
        if running_operation is None:
            return
        # Bound even slow progress delivery by the original admission deadline.
        async with asyncio.timeout(remaining):
            now = monotonic()
            if emit is not None and (last_emitted_at is None or now - last_emitted_at >= 15):
                await emit({
                    "action": "Подготовка среды",
                    "detail": "Ожидаю завершения предыдущей операции подготовки среды",
                    "status": "running",
                    "capacity_reason": "previous_cell_reconciliation_running",
                })
                last_emitted_at = now
            await asyncio.sleep(min(1.0, remaining))


CellAdmissionCallback = Callable[[UUID], Awaitable[RecoveryStateV2 | None]]


def _ready_ensure_resources(
    response: ProjectCellResourceResponse | None, workspace_id: UUID,
) -> bool:
    return (
        response is not None and response.workspace_id == workspace_id
        and response.state == "resources_ready"
        and response.provider_ref is not None and response.fencing_epoch is not None
        and response.has_workspace and response.has_agent_home
        and response.has_postgres and response.has_redis
    )


def _ensure_key(run_id: UUID, profile: str, *, cycle: int | None = None) -> str:
    key = f"generation:{run_id}:ensure:{profile}"
    return key if cycle is None else f"{key}:cycle:{cycle}"


async def verified_completed_attachment_ensure(
    session: AsyncSession,
    run: GenerationRun,
    state: RecoveryStateV2,
    *,
    workspace: ProjectCellWorkspace,
    expected_cycle: int,
) -> ProjectCellOperation | None:
    """Read an exact completed ensure under caller-held workspace/run locks.

    The caller independently verifies the persisted attachment scope and live
    worker claim. This function never reserves, retries, or dispatches an ensure.
    """
    from yleum_api.services.generation.recovery_execution import _owned_release_receipt

    execution, binding, identity = state.execution, state.binding, state.identity
    fence = workspace.fencing_epoch
    if (
        not isinstance(state, RecoveryStateV3)
        or expected_cycle <= 0 or execution.lease_cycle_seq not in {
            expected_cycle - 1, expected_cycle,
        }
        or execution.physical_state != "released" or execution.release_operation_id is None
        or execution.control_workspace_id != workspace.id or fence <= 1
        or execution.control_fencing_epoch not in (fence - 2, fence - 1)
        or binding is None or binding.workspace_id != str(workspace.id)
        or binding.fencing_epoch >= fence - 1
        or identity.run_id != run.id or identity.project_id != run.project_id
        or identity.user_id != run.user_id or identity.prompt_hash != run.prompt_hash
    ):
        return None
    release = await session.get(
        ProjectCellOperation, execution.release_operation_id, populate_existing=True,
    )
    if not _owned_release_receipt(
        release, run_id=run.id, workspace_id=workspace.id, fence=fence - 1,
    ):
        return None
    return await _read_completed_attachment_ensure(
        session, run, workspace, expected_cycle=expected_cycle,
    )


async def verified_completed_retired_compiler_ensure(
    session: AsyncSession,
    run: GenerationRun,
    state: RecoveryStateV3,
    *,
    workspace: ProjectCellWorkspace,
    attachment: ExpiredProviderAttachment,
) -> ProjectCellOperation | None:
    """Validate the retired compiler cursor and read its already activated ensure."""
    from yleum_api.services.generation import recovery_execution

    cursor, binding = state.execution, state.binding
    cycle = attachment.lease_cycle_seq + 1
    fence = attachment.release_fencing_epoch + 1
    if (
        binding is None or binding.workspace_id != str(workspace.id)
        or binding.source_sha256 != attachment.binding.source_sha256
        or binding.schema_sha256 != attachment.binding.schema_sha256
        or cursor.physical_state != "active" or cursor.control_workspace_id != workspace.id
        or (binding.fencing_epoch, cursor.control_fencing_epoch, workspace.fencing_epoch)
        != (fence, fence, fence)
        or cursor.lease_cycle_seq != cycle
        or workspace.state != "ready" or workspace.ready_at is None
    ):
        return None
    validate = getattr(recovery_execution, "validate_retired_active_attachment", None)
    if validate is None or not await validate(session, run, state, attachment):
        return None
    return await _read_completed_attachment_ensure(
        session, run, workspace, expected_cycle=cycle,
    )


async def _read_completed_attachment_ensure(
    session: AsyncSession,
    run: GenerationRun,
    workspace: ProjectCellWorkspace,
    *,
    expected_cycle: int,
) -> ProjectCellOperation | None:
    if (
        workspace.generation_run_id != run.id or workspace.deleted_at is not None
        or workspace.state in {"deleting", "deleted"}
        or workspace.project_id != run.project_id or workspace.owner_id != run.user_id
    ):
        return None
    fence = workspace.fencing_epoch
    profiles = {
        _ensure_key(run.id, profile, cycle=expected_cycle): profile
        for profile in (_PROJECT_CELL_PROFILE_V1, _PROJECT_CELL_PROFILE_V2)
    }
    matches = (await session.scalars(
        select(ProjectCellOperation).where(
            ProjectCellOperation.workspace_id == workspace.id,
            ProjectCellOperation.idempotency_key.in_(profiles),
        ).execution_options(populate_existing=True)
    )).all()
    if len(matches) != 1:
        return None
    operation = matches[0]
    if (
        operation.generation_run_id != run.id or operation.execution_run_id != run.id
        or operation.kind != "ensure" or operation.status != "completed"
        or operation.fencing_epoch != fence or operation.attempt_count != 1
        or operation.started_at is None or operation.finished_at is None
        or operation.error is not None or operation.capacity_reason is not None
        or operation.next_attempt_at is not None or type(operation.result_payload) is not dict
    ):
        return None
    profile = profiles[operation.idempotency_key]
    if (workspace.provider_metadata or {}).get("profile_version", profile) != profile:
        return None
    try:
        if _stored_request_payload(operation) != {"profile_version": profile}:
            return None
        response = ProjectCellResourceResponse.from_json(operation.result_payload)
    except (OrchestratorUnavailable, ProjectCellValidationError, ValueError):
        return None
    if not _ready_ensure_resources(response, workspace.id) or response.fencing_epoch != fence:
        return None
    observation = response.lease_observation
    if observation is not None and (
        observation.workspace_id != workspace.id or observation.project_id != run.project_id
        or observation.owner_id != run.user_id or observation.operation_id != operation.id
        or observation.request_digest != operation.request_digest
        or observation.fencing_epoch != fence or observation.active_generation_run_id != run.id
        or observation.active_generation_fencing_epoch != fence or observation.quiescent
    ):
        return None
    unresolved = await session.scalar(
        select(ProjectCellOperation.id).where(
            ProjectCellOperation.workspace_id == workspace.id,
            ProjectCellOperation.status.in_(("pending", "waiting_capacity", "running",
                                             "indeterminate")),
        ).limit(1)
    )
    return operation if unresolved is None else None


async def _verify_retired_attachment_environment(
    workspace_id: UUID, state: RecoveryStateV3, attachment: ExpiredProviderAttachment,
) -> None:
    """Observe the authenticated E10 release and E11 incarnation without starting it."""
    owner, binding = state.identity, state.binding
    assert binding is not None
    try:
        proof = await project_cell_environment_recovery_proof(
            workspace_id, generation_run_id=owner.run_id, fencing_epoch=binding.fencing_epoch,
            release_operation_id=attachment.release_operation_id,
        )
    except (OrchestratorBadRequest, OrchestratorUnavailable) as exc:
        raise ProjectCellExecutorUnavailable("Retired compiler environment is unproved") from exc
    if (
        proof is None or proof.workspace_id != workspace_id or proof.project_id != owner.project_id
        or proof.owner_id != owner.user_id or proof.generation_run_id != owner.run_id
        or proof.release_operation_id != attachment.release_operation_id
        or proof.previous_fencing_epoch != attachment.binding.fencing_epoch
        or proof.release_fencing_epoch != attachment.release_fencing_epoch
        or proof.fencing_epoch != binding.fencing_epoch
        or proof.source_sha256 != binding.source_sha256
        or proof.previous_environment_sha256 != attachment.binding.environment_sha256
        or proof.environment_sha256 != binding.environment_sha256
    ):
        raise ProjectCellExecutorUnavailable("Retired compiler environment is unproved")


async def _is_continuation_ensure(
    session: AsyncSession,
    run: GenerationRun,
    workspace: ProjectCellWorkspace,
    operation: ProjectCellOperation,
    state: RecoveryStateV2,
) -> bool:
    from yleum_api.services.generation.recovery_execution import (
        _owned_release_receipt,
        _require_session_owner,
    )

    execution, claim = state.execution, state.continuation_claim
    if (
        run.status != "running" or run.started_at is None or run.execution_backend != "worker"
        or state.phase != "working" or claim is None or claim.attempt_seq != state.attempt_seq
        or execution.physical_state != "released" or execution.lease_cycle_seq == 0
        or execution.release_operation_id is None or execution.control_workspace_id != workspace.id
        or workspace.generation_run_id != run.id or workspace.deleted_at is not None
        or workspace.project_id != run.project_id or workspace.owner_id != run.user_id
        or operation.status != "pending" or operation.attempt_count != 0
        or operation.fencing_epoch is not None or operation.execution_run_id is not None
    ):
        return False

    release = await session.get(ProjectCellOperation, execution.release_operation_id)
    fence = workspace.fencing_epoch
    if (
        not _owned_release_receipt(release, run_id=run.id, workspace_id=workspace.id, fence=fence)
        or execution.control_fencing_epoch not in (fence, fence - 1)
    ):
        return False
    await _require_session_owner(run.id, compatibility=False)
    return True


async def maybe_create_project_cell_executor(
    *,
    project_id: UUID,
    project_slug: str,
    project_template: str,
    user_id: UUID,
    generation_run_id: UUID,
    docs_media_execute: Executor,
    vision_context: str = "",
    agent_emit: Callable[[dict[str, object]], Awaitable[None]] | None = None,
    capacity_dispatch_token: UUID | None = None,
    on_admitted: CellAdmissionCallback | None = None,
) -> ProjectCellExecutorHandle | None:
    if project_template != "max_miniapp":
        return None

    profile_version = (
        _PROJECT_CELL_PROFILE_V2
        if get_settings().use_cell_resource_profile_v2
        else _PROJECT_CELL_PROFILE_V1
    )
    session_factory = async_sessionmaker(get_engine(), expire_on_commit=False)
    completed_attachment: ProjectCellOperation | None = None
    async with session_factory() as session:
        # Serialize workspace creation, then match recovery/release namespace order.
        await lock_workspace_operations(session, project_id)
        existing_cell_id = await session.scalar(
            select(ProjectCellWorkspace.id).where(ProjectCellWorkspace.project_id == project_id)
        )
        if existing_cell_id is not None:
            await lock_workspace_operations(session, existing_cell_id)
        project = await session.get(Project, project_id, with_for_update=True)
        user = await session.get(User, user_id)
        run = await session.scalar(
            select(GenerationRun)
            .where(GenerationRun.id == generation_run_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if run is not None:
            await session.refresh(run)
        if project is None or user is None or run is None:
            return None
        # Read the durable server-verified marker again on every worker attempt.
        # A browser flag or instruction in prompt prose never grants this path.
        from yleum_api.services.generation import recovery_execution

        saved_state = run.agent_state or {}
        restoration_adaptation = "restoration_adaptation" in saved_state
        recovery = None
        attachment = None
        retired_compiler = False
        if "expired_provider_attachment_v1" in saved_state:
            recovery = recovery_execution.recovery_state(run)
            # The one-shot scheduler and executor independently check the same
            # persisted claim. Never fall through on an unrecognized marker.
            loader = getattr(recovery_execution, "load_expired_provider_attachment", None)
            attachment = loader(run) if loader is not None else None
            if (
                attachment is None or not isinstance(recovery, RecoveryStateV3)
                or restoration_adaptation
                or existing_cell_id is None or not project_slug
                or project.owner_id != user_id or run.user_id != user_id
                or run.project_id != project_id
                or run.status != "running" or run.started_at is None
                or run.execution_backend != "worker" or on_admitted is not None
            ):
                raise ProjectCellExecutorUnavailable("Expired provider attachment scope changed")
            await recovery_execution._require_session_owner(run.id, compatibility=False)
            ordinary_plan = await recovery_execution.retired_attachment_ordinary_handoff(
                session, run, recovery, attachment,
            )
            if ordinary_plan is not None:
                # The prior attachment remains audit evidence. Reacquire and
                # reconcile the current finalized release through ordinary MAX.
                attachment = None
            else:
                retired_compiler = recovery.execution.physical_state == "active"
                if not retired_compiler and not attachment.matches_claim(recovery):
                    raise ProjectCellExecutorUnavailable(
                        "Expired provider attachment scope changed",
                    )
        saved_catalog_protocol = saved_state.get("max_catalog_runtime_protocol")
        if saved_catalog_protocol is not None and (
            type(saved_catalog_protocol) is not int or saved_catalog_protocol != 1
        ):
            raise ProjectCellExecutorUnavailable("Unsupported saved MAX catalog protocol")
        if not project_slug:
            if restoration_adaptation:
                raise ProjectCellExecutorUnavailable("Адаптация требует среду Project Cell.")
            return None
        readiness = await inspect_project_cell_control(
            user,
            project_id,
            project_cell_enabled=project.project_cell_enabled is True,
            has_workspace=existing_cell_id is not None,
        )
        if not readiness.selected:
            if attachment is not None:
                raise ProjectCellExecutorUnavailable("Expired provider attachment lost its cell")
            if restoration_adaptation:
                raise ProjectCellExecutorUnavailable("Адаптация доступна только в Project Cell.")
            if existing_cell_id is not None or project.project_cell_enabled is True:
                raise ProjectCellExecutorUnavailable(
                    "Project already belongs to a Project Cell; legacy execution is disabled"
                )
            return None
        if not readiness.ready:
            raise ProjectCellExecutorUnavailable(
                f"Project Cell selected but not ready: {readiness.reason}"
            )
        try:
            workspace, _ = await get_or_create_workspace(
                session,
                project=project,
                user=user,
                run=run,
            )
            if attachment is not None:
                assert isinstance(recovery, RecoveryStateV3)
                if (
                    workspace.generation_run_id not in {None, run.id}
                    or workspace.id != recovery.execution.control_workspace_id
                ):
                    raise ProjectCellExecutorUnavailable(
                        "Expired provider attachment lease changed"
                    )
            if workspace.generation_run_id not in {None, run.id}:
                previous_run = await session.get(GenerationRun, workspace.generation_run_id)
                if previous_run is None or previous_run.status in ACTIVE_GENERATION_STATUSES:
                    raise ProjectCellBusy("Project Cell still belongs to an active generation")
                prior_ensure_effect = await session.scalar(
                    select(ProjectCellOperation.id)
                    .where(
                        ProjectCellOperation.workspace_id == workspace.id,
                        ProjectCellOperation.kind == "ensure",
                        ProjectCellOperation.status.not_in(("failed", "cancelled")),
                    )
                    .limit(1)
                )
                if prior_ensure_effect is not None:
                    # Preserve the old terminal run's identity until its resources
                    # are reconciled and the physical lease is released.
                    await session.commit()
                    # Recovery may need capacity before it can release the old
                    # lease. Reclaim another idle cell just as admission does;
                    # otherwise all retries fail before reaching that queue.
                    for attempt in range(PREVIOUS_CELL_RECONCILIATION_ATTEMPTS):
                        await _wait_for_previous_cell_reconciliation(
                            session_factory,
                            project_id=project_id,
                            user_id=user_id,
                            run_id=generation_run_id,
                            workspace_id=workspace.id,
                            previous_run_id=previous_run.id,
                            emit=agent_emit,
                        )
                        if await release_one_stale_generation_lease(
                            session_factory,
                            requesting_run_id=run.id,
                            client=HttpProjectCellOrchestratorClient(),
                            workspace_id=workspace.id,
                            reclaim_for_repair=attempt < PREVIOUS_CELL_RECONCILIATION_ATTEMPTS - 1,
                        ):
                            break
                    await lock_workspace_operations(session, project_id)
                    await lock_workspace_operations(session, workspace.id)
                    project = await session.get(
                        Project, project_id, with_for_update=True, populate_existing=True
                    )
                    run = await session.get(
                        GenerationRun,
                        generation_run_id,
                        with_for_update=True,
                        populate_existing=True,
                    )
                    if (
                        project is None
                        or run is None
                        or project.owner_id != user_id
                        or run.user_id != user_id
                        or run.project_id != project_id
                    ):
                        raise ProjectCellOwnershipError("Project Cell admission ownership changed")
                    await session.refresh(workspace)
                    if workspace.generation_run_id is not None:
                        remaining_effect = await session.scalar(
                            select(ProjectCellOperation.id)
                            .where(
                                ProjectCellOperation.workspace_id == workspace.id,
                                ProjectCellOperation.generation_run_id == previous_run.id,
                                ProjectCellOperation.kind == "ensure",
                                ProjectCellOperation.status.not_in(("failed", "cancelled")),
                            )
                            .limit(1)
                        )
                        if remaining_effect is not None:
                            raise ProjectCellStateConflict(
                                PREVIOUS_CELL_ENSURE_RECONCILIATION_REQUIRED
                            )
                    await session.refresh(run)
            if run.status == "cancel_requested" or run.status not in ACTIVE_GENERATION_STATUSES:
                raise ProjectCellStateConflict("Generation is no longer active")
            if (
                attachment is not None and (
                    retired_compiler or workspace.fencing_epoch != attachment.release_fencing_epoch
                )
            ):
                assert isinstance(recovery, RecoveryStateV3)
                if retired_compiler:
                    completed_attachment = await verified_completed_retired_compiler_ensure(
                        session, run, recovery, workspace=workspace, attachment=attachment,
                    )
                else:
                    completed_attachment = await verified_completed_attachment_ensure(
                        session, run, recovery, workspace=workspace,
                        expected_cycle=attachment.lease_cycle_seq + 1,
                    )
                if completed_attachment is None:
                    raise ProjectCellExecutorUnavailable(
                        "Expired provider attachment lacks a completed owned ensure"
                    )
                profile_version = cast(str, _stored_request_payload(
                    completed_attachment,
                )["profile_version"])
            else:
                workspace.generation_run_id = run.id
                profile_version = await resolve_workspace_profile(
                    session, workspace, profile_version,
                )
                # Prior-generation cleanup may have refreshed the durable state.
                recovery = recovery_execution.recovery_state(run)
                cycle = recovery.execution.lease_cycle_seq if isinstance(
                    recovery, RecoveryStateV2,
                ) else None
                operation, _ = await reserve_cell_operation(
                    session,
                    workspace_id=workspace.id,
                    generation_run_id=run.id,
                    kind="ensure",
                    idempotency_key=_ensure_key(run.id, profile_version, cycle=cycle),
                    request={"profile_version": profile_version},
                )
                continuation_ensure = (
                    operation
                    if isinstance(recovery, RecoveryStateV2) and not restoration_adaptation
                    and await _is_continuation_ensure(session, run, workspace, operation, recovery)
                    else None
                )
                if attachment is not None and continuation_ensure is None:
                    raise ProjectCellExecutorUnavailable(
                        "Expired provider attachment is not an unopened lease cycle"
                    )
            await session.commit()
        except (
            ProjectCellBusy,
            ProjectCellNotFound,
            ProjectCellOwnershipError,
            ProjectCellStateConflict,
            ProjectCellValidationError,
        ) as exc:
            raise ProjectCellExecutorUnavailable(str(exc)) from exc
        workspace_id = workspace.id

    async def _discard_progress(_payload: dict[str, object]) -> None:
        return None

    response: ProjectCellResourceResponse | None
    if completed_attachment is not None:
        assert attachment is not None and completed_attachment.fencing_epoch is not None
        assert completed_attachment.result_payload is not None
        response = ProjectCellResourceResponse.from_json(completed_attachment.result_payload)
        admitted_operation_id = completed_attachment.id
    else:
        outcome = await wait_for_capacity(
            session_factory,
            run_id=generation_run_id,
            operation_id=operation.id,
            client=HttpProjectCellOrchestratorClient(),
            emit=agent_emit or _discard_progress,
            dispatch_token=capacity_dispatch_token,
            continuation_ensure=continuation_ensure,
            initial_attempt=lambda: execute_cell_operation(
                session_factory,
                operation.id,
                HttpProjectCellOrchestratorClient(),
            ),
        )
        response = outcome.response
        if (
            outcome.status != "completed" or outcome.kind != "ensure"
            or not _ready_ensure_resources(response, workspace_id)
        ):
            resource_state = response.state if response is not None else "no_response"
            raise ProjectCellExecutorUnavailable(
                f"Project Cell ensure failed: operation={outcome.status}, "
                f"resources={resource_state}"
            )
        admitted_operation_id = outcome.operation_id
    assert response is not None and response.fencing_epoch is not None
    attachment_snapshot: ProjectCellAgentWorkspaceSnapshot | None = None
    if attachment is not None:
        # Verify the live physical lease before promotion or opening the handle.
        # GET never seeds the tree, starts a guest, or repeats an ensure.
        attachment_snapshot = await project_cell_agent_snapshot(
            workspace_id,
            generation_run_id=generation_run_id,
            fencing_epoch=response.fencing_epoch,
        )
        if (
            attachment_snapshot.generation_run_id != generation_run_id
            or attachment_snapshot.fencing_epoch != response.fencing_epoch
            or attachment_snapshot.seeded_from_project
            or attachment_snapshot.workspace_revision != attachment.binding.source_sha256
        ):
            raise ProjectCellExecutorUnavailable("Expired provider attachment source changed")
        if retired_compiler:
            assert isinstance(recovery, RecoveryStateV3)
            await _verify_retired_attachment_environment(workspace_id, recovery, attachment)
        await recovery_execution._require_session_owner(generation_run_id, compatibility=False)
    admission = await promote_generation_after_admission(
        session_factory,
        run_id=generation_run_id,
        dispatch_token=capacity_dispatch_token,
    )
    if admission != "admitted":
        if admission == "cancelled":
            if retired_compiler:
                # The durable compiler may own an in-flight role. Its owner
                # reconciles that role before any physical release.
                raise ProjectCellExecutorUnavailable("generation cancelled during admission")
            release_task = asyncio.create_task(
                _release_generation_lease(
                    session_factory=session_factory,
                    workspace_id=workspace_id,
                    generation_run_id=generation_run_id,
                    profile_version=profile_version,
                )
            )
            try:
                await asyncio.shield(release_task)
            except asyncio.CancelledError:
                await release_task
                raise
            raise ProjectCellExecutorUnavailable("generation cancelled during admission")
        raise ProjectCellExecutorUnavailable(f"Project Cell admission ownership lost: {admission}")
    # Resource readiness is proven by ensure, not by the later agent bootstrap.
    # Persist it now so a failed bootstrap remains reclaimable.
    await _mark_workspace_ready(
        session_factory=session_factory,
        workspace_id=workspace_id,
        generation_run_id=generation_run_id,
        provider_ref=response.provider_ref,
        fencing_epoch=response.fencing_epoch,
        verify_existing=retired_compiler,
    )
    admitted_state = None
    if on_admitted is not None:
        from yleum_api.services.generation.recovery_execution import _require_session_owner

        try:
            admitted_state = await on_admitted(admitted_operation_id)
            if admitted_state is None:
                raise ProjectCellExecutorUnavailable("Admitted cell lacks its executable entry")
        except BaseException:
            # The executor has not opened the runtime or an adaptation candidate.
            # Release only while this worker still owns the session lock.
            try:
                await _require_session_owner(generation_run_id, compatibility=False)
                await _release_generation_lease(
                    session_factory=session_factory, workspace_id=workspace_id,
                    generation_run_id=generation_run_id, profile_version=profile_version,
                )
            except Exception:
                logging.getLogger(__name__).exception("Initial Project Cell lease release failed")
            raise
    signal_capacity_admitted(generation_run_id)
    adaptation_workspace: RestorationAdaptationWorkspace | None = None
    agent_workspace_id = workspace_id
    from yleum_api.services.generation.recovery_execution import recovery_state

    durable_adaptation = restoration_adaptation and (
        admitted_state is not None or isinstance(recovery_state(run), RecoveryStateV2)
    )

    async def _abort_adaptation_setup() -> None:
        if durable_adaptation:
            # An uncertain prepare/restore may still own a physical writer. Only
            # its durable hold protocol can authorize release or destruction.
            return
        cleanup_error: BaseException | None = None
        if adaptation_workspace is not None:
            try:
                await project_cell_cleanup_restoration_adaptation(adaptation_workspace)
            except BaseException as exc:
                cleanup_error = exc
        try:
            await _release_generation_lease(
                session_factory=session_factory,
                workspace_id=workspace_id,
                generation_run_id=generation_run_id,
                profile_version=profile_version,
            )
        finally:
            if cleanup_error is not None:
                raise cleanup_error

    control_fencing_epoch = response.fencing_epoch
    try:
        from yleum_api.schemas.project import orchestrator_template
        from yleum_api.services.max_managed_generation import load_saved_business_config

        if (
            attachment_snapshot is None
            and orchestrator_template(project.template) == "max-miniapp-nextjs"
        ):
            config, version = await load_saved_business_config(
                session_factory, project_id=project_id, owner_id=user_id,
                default_name=project.name,
            )
            assert config is not None
            # Bootstrap may start SSR/readiness before a handle exists. Seed
            # under the real admitted lease before it can read the new file.
            await project_cell_apply_business_config(
                workspace_id, project_id=project_id, owner_id=user_id,
                version=version,
                config=public_business_config(config, project_id),
                generation_run_id=generation_run_id,
                fencing_epoch=response.fencing_epoch,
            )
        source_snapshot = attachment_snapshot
        if source_snapshot is None:
            source_snapshot = await project_cell_agent_bootstrap(
                workspace_id,
                generation_run_id=generation_run_id,
                fencing_epoch=response.fencing_epoch,
            )
        if (
            source_snapshot.generation_run_id != generation_run_id
            or source_snapshot.fencing_epoch != response.fencing_epoch
        ):
            raise ProjectCellExecutorUnavailable("Project Cell active lease does not match the run")
        snapshot = source_snapshot
        if restoration_adaptation:
            if not portable_selected(source_snapshot.capabilities, source_snapshot.files):
                raise ProjectCellExecutorUnavailable(
                    "Переносимая среда проекта не подтверждена. Агент адаптации не запущен."
                )
            binding = _adaptation_binding(
                (run.agent_state or {}).get("restoration_adaptation"),
                generation_run_id,
            )
            prepare_arguments: dict[str, Any] = dict(
                operation_id=cast(UUID, binding["operation_id"]),
                project_id=project_id,
                owner_id=user_id,
                generation_run_id=generation_run_id,
                fencing_epoch=response.fencing_epoch,
                source_workspace_revision=source_snapshot.workspace_revision,
                source_snapshot_id=cast(UUID, binding["source_snapshot_id"]),
                base_draft_snapshot_id=cast(UUID, binding["base_draft_snapshot_id"]),
                source_commit_sha=cast(str, binding["source_commit_sha"]),
                adaptation_bundle_digest=cast(str, binding["adaptation_bundle_digest"]),
            )
            if durable_adaptation:
                from yleum_api.services.generation.recovery_adaptation import (
                    Prepare,
                    prepare_or_resume,
                )

                adaptation_workspace = await prepare_or_resume(
                    session_factory,
                    Prepare.model_validate({"workspace_id": workspace_id, **prepare_arguments}),
                    project_cell_prepare_restoration_adaptation,
                )
            else:
                adaptation_workspace = await project_cell_prepare_restoration_adaptation(
                    workspace_id, **prepare_arguments,
                )
            agent_workspace_id = adaptation_workspace.candidate_workspace_id
            snapshot = await project_cell_agent_bootstrap(
                agent_workspace_id,
                generation_run_id=generation_run_id,
                fencing_epoch=adaptation_workspace.candidate_fencing_epoch,
            )
            if (
                snapshot.generation_run_id != generation_run_id
                or snapshot.fencing_epoch != adaptation_workspace.candidate_fencing_epoch
            ):
                raise ProjectCellExecutorUnavailable(
                    "Project Cell adaptation lease does not match the run"
                )
    except (OrchestratorUnavailable, OrchestratorBadRequest) as exc:
        if restoration_adaptation:
            await asyncio.shield(_abort_adaptation_setup())
        raise ProjectCellExecutorUnavailable(exc.message) from exc
    except BaseException:
        if restoration_adaptation:
            await asyncio.shield(_abort_adaptation_setup())
        raise
    workspace_files = {_normalize_path(path): content for path, content in snapshot.files.items()}
    leased_run_id = generation_run_id
    fencing_epoch = (
        adaptation_workspace.candidate_fencing_epoch
        if adaptation_workspace is not None
        else response.fencing_epoch
    )
    workspace_revision = snapshot.workspace_revision
    baseline_files = dict(workspace_files)
    synced_files = dict(workspace_files)
    dirty = False
    runtime_log_tail = ""
    preview_synced = False
    catalog_runtime_required = saved_catalog_protocol == 1
    capabilities = dict(
        adaptation_workspace.capabilities
        if adaptation_workspace is not None
        else snapshot.capabilities
    )
    try:
        if restoration_adaptation and not portable_selected(capabilities, workspace_files):
            raise ProjectCellExecutorUnavailable(
                "Переносимая среда проекта не подтверждена. Агент адаптации не запущен."
            )
        if restoration_adaptation:
            adaptation_gap = adaptation_execution_capability_gap(capabilities)
            if adaptation_gap is not None:
                raise ProjectCellExecutorUnavailable(
                    f"Адаптация остановлена до запуска агента: {adaptation_gap}."
                )
    except BaseException:
        if restoration_adaptation:
            await asyncio.shield(_abort_adaptation_setup())
        raise
    last_identity: ProofIdentity | None = None
    adaptation_proof_ready = False

    def _is_portable() -> bool:
        return portable_selected(capabilities, workspace_files)

    def _proof_identity(
        identity: ProjectCellWorkspaceIdentity, *, dispatch_fence: int | None = None,
    ) -> ProofIdentity:
        return ProofIdentity(
            workspace_id=agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch if dispatch_fence is None else dispatch_fence,
            workspace_revision=identity.workspace_revision,
            dependency_digest=identity.dependency_digest,
            schema_data_digest=identity.schema_data_digest,
            cell_manifest_digest=identity.cell_manifest_digest,
            base_image_digest=identity.environment_digest,
            toolchain_digest=identity.environment_digest,
            resource_profile_version=profile_version,
            build_config_digest=identity.build_config_digest,
        )

    async def _prove_restoration_adaptation(
        identity: ProofIdentity,
        artifact_digest: str,
        proof_attempt: int,
    ) -> RestorationAdaptationProof:
        nonlocal adaptation_proof_ready
        if adaptation_workspace is None:
            raise ProjectCellExecutorUnavailable("restoration adaptation is unavailable")
        if (
            identity.workspace_id != agent_workspace_id
            or identity.generation_run_id != leased_run_id
            or identity.fencing_epoch != fencing_epoch
            or identity.workspace_revision != workspace_revision
        ):
            raise ProjectCellExecutorUnavailable(
                "restoration adaptation proof identity changed before verification"
            )
        proof = await project_cell_prove_restoration_adaptation(
            adaptation_workspace,
            candidate_workspace_revision=identity.workspace_revision,
            candidate_proof_key=identity.proof_key,
            candidate_artifact_digest=artifact_digest,
            proof_attempt=proof_attempt,
        )
        if proof.state == "proof_ready":
            capabilities.update(proof.capabilities)
            adaptation_proof_ready = True
        return proof

    def _command_observation(
        result: Any,
        role: ProjectCellCommandRole | None,
    ) -> ProjectCellCommandObservation:
        if (
            result.operation_id is None
            or result.before_identity is None
            or result.after_identity is None
        ):
            raise ProjectCellExecutorUnavailable(
                "Project Cell orchestrator omitted identity-aware command evidence"
            )
        receipt = getattr(result, "command_receipt", None)
        dispatch_fence = receipt.dispatch_fencing_epoch if receipt is not None else fencing_epoch
        before = _proof_identity(result.before_identity, dispatch_fence=dispatch_fence)
        after = _proof_identity(result.after_identity, dispatch_fence=dispatch_fence)
        migration_ok = (
            role not in {ProjectCellCommandRole.FULL_BUILD, ProjectCellCommandRole.RESTORE_RUNTIME}
            or not result.ok
            or valid_project_migration_receipt(
                getattr(result, "project_migration_receipt", None),
                workspace_id=agent_workspace_id, generation_run_id=leased_run_id,
                fencing_epoch=dispatch_fence, source_revision=before.workspace_revision,
                adaptation=restoration_adaptation,
            )
        )
        compilation_ok = (
            role is not ProjectCellCommandRole.RESTORE_RUNTIME
            or not result.ok
            or (
                restored_environment_transition_matches(
                    before, after, result.compiled_asset_receipt,
                )
                and isinstance(result.compiled_asset_receipt, dict)
                and result.compiled_asset_receipt.get("collector_version")
                == "next-restored-runtime-v1"
                and result.compiled_asset_receipt.get("workspace_id") == str(agent_workspace_id)
                and result.compiled_asset_receipt.get("project_id") == str(project_id)
                and result.compiled_asset_receipt.get("generation_run_id") == str(leased_run_id)
                and result.compiled_asset_receipt.get("fencing_epoch") == dispatch_fence
                and result.compiled_asset_receipt.get("operation_id") == str(result.operation_id)
                and result.compiled_asset_receipt.get("source_revision")
                == before.workspace_revision
                and result.compiled_asset_receipt.get("manifest_digest")
                == before.cell_manifest_digest
            )
        )
        bootstrap_ok = (
            role is not ProjectCellCommandRole.BOOTSTRAP
            or not result.ok or restoration_adaptation
            or not _requires_platform_bootstrap_receipt(workspace_files)
            or valid_platform_bootstrap_receipt(
                getattr(result, "project_migration_receipt", None),
                before=before, after=after, operation_id=result.operation_id,
                source=workspace_files["drizzle/0003_owner_management.sql"],
            )
        )
        compilation = getattr(result, "compiled_asset_receipt", None)
        ok = result.ok and migration_ok and compilation_ok and bootstrap_ok
        return ProjectCellCommandObservation(
            operation_id=result.operation_id,
            role=role,
            ok=ok,
            timed_out=result.timed_out,
            redacted_detail=(
                "Platform bootstrap migration receipt is missing or stale; model launch rejected"
                if not bootstrap_ok
                else
                "Restored compilation receipt is missing or stale; rollback rejected"
                if not compilation_ok
                else result.detail
                if migration_ok
                else "Project database migration receipt is missing or stale; build rejected"
            ),
            before=before,
            after=after,
            invalidated_dimensions=invalidated_dimensions(before, after),
            full_build_startup_transition=(
                full_build_startup_transition(
                    before, after, result.compiled_asset_receipt,
                    getattr(result, "project_migration_receipt", None),
                    project_id=project_id, owner_id=user_id, operation_id=result.operation_id,
                    ok=result.ok, timed_out=result.timed_out, exit_code=result.exit_code,
                ) if role is ProjectCellCommandRole.FULL_BUILD else None
            ),
            failed_full_build_environment_transition=(
                failed_full_build_environment_transition(
                    before, after, operation_id=result.operation_id,
                    ok=result.ok, timed_out=result.timed_out, exit_code=result.exit_code,
                ) if role is ProjectCellCommandRole.FULL_BUILD else None
            ),
            product_test_failed=(
                role is ProjectCellCommandRole.FULL_BUILD and ok and not result.timed_out
                and isinstance(compilation, dict) and compilation.get("product_test_failed") is True
            ),
            product_test_deferred=(
                role is ProjectCellCommandRole.FULL_BUILD and ok and not result.timed_out
                and (
                    getattr(result, "product_test_deferred", False) is True
                    or (isinstance(compilation, dict)
                        and compilation.get("product_test_deferred") is True)
                )
            ),
        )

    async def _current_identity() -> ProofIdentity:
        nonlocal last_identity
        if not _is_portable():
            raise ProjectCellExecutorUnavailable("portable Project Cell identity is unavailable")
        identity = await project_cell_agent_identity(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
        )
        last_identity = _proof_identity(identity)
        return last_identity

    async def _prepare_environment(expected_revision: str, manifest_digest: str) -> ProofIdentity:
        if (restoration_adaptation or not _is_portable()
                or expected_revision != workspace_revision):
            raise OrchestratorUnavailable("Owned startup source context is unavailable")
        prepare_fence = fencing_epoch
        try:
            identity = await project_cell_prepare_environment(
                agent_workspace_id, project_id=project_id, owner_id=user_id,
                generation_run_id=leased_run_id, fencing_epoch=prepare_fence,
                expected_revision=expected_revision, manifest_digest=manifest_digest,
            )
        except (OrchestratorBadRequest, OrchestratorUnavailable) as error:
            raise OrchestratorUnavailable("Owned environment startup requires recovery") from error
        if prepare_fence != fencing_epoch or expected_revision != workspace_revision:
            raise OrchestratorUnavailable("Owned startup source context changed during preparation")
        return _proof_identity(identity, dispatch_fence=prepare_fence)

    async def _prove_environment_recovery(
        release_operation_id: UUID,
    ) -> ProjectCellEnvironmentRecoveryProof | None:
        if not _is_portable():
            raise ProjectCellExecutorUnavailable("Generation recovery requires a portable cell")
        return await project_cell_environment_recovery_proof(
            agent_workspace_id, generation_run_id=leased_run_id, fencing_epoch=fencing_epoch,
            release_operation_id=release_operation_id,
        )

    async def _run_role(
        role: ProjectCellCommandRole,
        operation_id: UUID,
        *, activity_owned: bool = True, preview_build: bool = False,
    ) -> ProjectCellCommandObservation:
        _require_catalog_contract()
        timeout = {
            ProjectCellCommandRole.BOOTSTRAP: 900,
            ProjectCellCommandRole.FAST_CHECK: 480,
            ProjectCellCommandRole.FULL_BUILD: 900,
            ProjectCellCommandRole.RESTORE_RUNTIME: 900,
        }[role]
        result, _ = await _execute_command(
            "omnia:full_build:preview" if preview_build else f"omnia:{role.value}",
            timeout_seconds=timeout,
            task_role=role.value,
            operation_id=operation_id,
            activity_operation_id=operation_id if activity_owned else None,
        )
        return await _accept_role_response(role, result)

    async def _run_preview_build(operation_id: UUID) -> ProjectCellCommandObservation:
        return await _run_role(ProjectCellCommandRole.FULL_BUILD, operation_id, preview_build=True)

    async def _accept_role_response(
        role: ProjectCellCommandRole,
        result: ProjectCellAgentExecResponse,
    ) -> ProjectCellCommandObservation:
        _require_catalog_contract()
        nonlocal dirty, last_identity, preview_synced, synced_files, workspace_revision
        observation = _command_observation(result, role)
        workspace_revision = result.workspace_revision
        last_identity = observation.after
        if observation.invalidated_dimensions:
            preview_synced = False
        await _refresh_workspace_from_cell()
        if (
            role in {ProjectCellCommandRole.FULL_BUILD, ProjectCellCommandRole.RESTORE_RUNTIME}
            and observation.ok
        ):
            synced_files = dict(workspace_files)
            dirty = False
            preview_synced = True
        return observation

    async def _replay_role_response(
        role: ProjectCellCommandRole,
        response: ProjectCellAgentExecResponse,
        expected: ProofIdentity,
    ) -> ProjectCellCommandObservation:
        observation = _command_observation(response, role)
        if observation.before != expected:
            raise ProjectCellExecutorUnavailable("command replay proof identity mismatch")
        # Validate the retained result before updating any local revision or
        # refreshing workspace files; replay never sends another command.
        return await _accept_role_response(role, response)

    async def _operation_status(operation_id: UUID) -> ProjectCellAgentOperationStatus:
        return await project_cell_agent_operation_status(agent_workspace_id, operation_id)

    async def _resolve_full_build_operation(
        proof_key: str, build_ref: str,
    ) -> tuple[UUID, UUID] | None:
        """Resolve an actual GREEN compiler command, never derive an AFTER alias."""
        from yleum_api.models.project_cell import (
            ProjectCellActivityLease,
            ProjectCellProof,
            ProjectCellProofResult,
        )
        from yleum_api.services.project_cell_proofs import proof_identity_from_model

        current = await _current_identity()
        if current.proof_key != proof_key:
            return None
        async with session_factory() as session:
            rows = (await session.execute(
                select(ProjectCellProofResult, ProjectCellProof, ProjectCellActivityLease)
                .join(ProjectCellProof, ProjectCellProofResult.proof_id == ProjectCellProof.id)
                .join(ProjectCellActivityLease,
                      ProjectCellActivityLease.operation_id == ProjectCellProofResult.operation_id)
                .join(ProjectCellWorkspace,
                      ProjectCellWorkspace.id == ProjectCellProof.workspace_id)
                .join(Project, Project.id == ProjectCellWorkspace.project_id)
                .join(GenerationRun, GenerationRun.id == ProjectCellProof.generation_run_id)
                .where(
                    ProjectCellProof.workspace_id == agent_workspace_id,
                    ProjectCellProof.generation_run_id == leased_run_id,
                    ProjectCellProof.fencing_epoch == fencing_epoch,
                    ProjectCellProof.proof_key == proof_key,
                    ProjectCellProofResult.dimension == ProofDimension.FULL_BUILD.value,
                    ProjectCellProofResult.outcome == "green",
                    ProjectCellProofResult.artifact_ref == build_ref,
                    ProjectCellWorkspace.project_id == project_id,
                    ProjectCellWorkspace.owner_id == user_id,
                    ProjectCellWorkspace.generation_run_id == leased_run_id,
                    ProjectCellWorkspace.fencing_epoch == fencing_epoch,
                    ProjectCellWorkspace.deleted_at.is_(None),
                    ProjectCellWorkspace.state == "ready",
                    Project.owner_id == user_id, GenerationRun.project_id == project_id,
                    GenerationRun.user_id == user_id, GenerationRun.status == "running",
                ).limit(2),
            )).all()
        if len(rows) != 1:
            return None
        result, proof, lease = rows[0]
        if (proof_identity_from_model(proof) != current
                or result.workspace_id != agent_workspace_id
                or result.dimension_key != current.dimension_key(ProofDimension.FULL_BUILD)
                or lease.workspace_id != agent_workspace_id
                or lease.generation_run_id != leased_run_id
                or lease.fencing_epoch != fencing_epoch or lease.kind != "command"
                or lease.phase != "final_build" or lease.state != "completed"
                or lease.finished_at is None
                or result.detail_digest != hashlib.sha256(
                    result.redacted_detail.encode()).hexdigest()):
            return None
        if lease.proof_key != current.proof_key:
            status = await _operation_status(result.operation_id)
            response = status.terminal_response
            transition = (
                full_build_response_transition(response, current, project_id=project_id,
                                               owner_id=user_id)
                if status.operation_id == result.operation_id and status.state == "completed"
                and response is not None and response.operation_id == result.operation_id else None
            )
            if transition is None or transition.before.proof_key != lease.proof_key:
                return None
        return result.operation_id, user_id

    async def _runtime_probe(proof_key: str) -> Any:
        from yleum_api.services.max_management_generation import management_probe_resources
        from yleum_api.services.max_runtime_probe import MaxRuntimeProbe, probe_max_cell_runtime
        from yleum_api.services.max_runtime_routes import resolve_max_business_probe_path

        try:
            preview = await project_cell_create_preview_session(
                agent_workspace_id,
                generation_run_id=leased_run_id,
                fencing_epoch=fencing_epoch,
            )
        except OrchestratorUnavailable:
            return MaxRuntimeProbe(
                False, "signed preview session unavailable", failure_kind="dependency",
            )
        files = await _snapshot_files()
        return await probe_max_cell_runtime(
            preview,
            portable_project_id=project_id,
            expected_epoch=fencing_epoch,
            proof_key=proof_key,
            business_path=resolve_max_business_probe_path(files),
            management_resources=management_probe_resources(files),
        )

    from yleum_api.services.generation import recovery_tool_receipts as tool_receipts

    active_write_action: Action | None = None

    def _write_action_digest(action: Action) -> str:
        return tool_receipts.digest({"name": action.name, "args": action.args})

    async def _source_post_state(
        operation: tool_receipts.SourceWriteOperation, receipt: Any,
    ) -> tuple[str, dict[str, str]]:
        from yleum_api.services import orchestrator_client

        await _refresh_workspace_from_cell()
        # Recheck the actual incarnation after the physical read, including the
        # first POST acknowledgement. Source equality alone is never a receipt.
        current = await orchestrator_client.project_cell_agent_write_operation(
            agent_workspace_id, operation_id=operation.operation_id,
            generation_run_id=leased_run_id,
        )
        if current.state != "terminal" or current.receipt != receipt:
            raise ProjectCellExecutorUnavailable("source write current receipt changed")
        return workspace_revision, dict(workspace_files)

    async def _recover_source_write(
        operation: tool_receipts.SourceWriteOperation,
    ) -> dict[str, Any] | None:
        from yleum_api.services import orchestrator_client

        if operation.binding.workspace_id != agent_workspace_id:
            raise ProjectCellExecutorUnavailable("source write workspace changed")
        status = await orchestrator_client.project_cell_agent_write_operation(
            agent_workspace_id, operation_id=operation.operation_id,
            generation_run_id=leased_run_id,
        )
        if status.state != "terminal" or status.operation_id != operation.operation_id:
            raise ProjectCellExecutorUnavailable("source write outcome remains unknown")
        return await tool_receipts.accept_source_write(
            session_factory, operation, status.receipt,
            lambda: _source_post_state(operation, status.receipt),
        )

    async def _execute_command(
        cmd: str, *, timeout_seconds: int, task_role: str | None = None,
        operation_id: UUID | None = None,
        activity_operation_id: UUID | None = None,
        shell: _ShellDiagnostics | None = None,
    ) -> tuple[ProjectCellAgentExecResponse, dict[str, str]]:
        from yleum_api.services import orchestrator_client
        from yleum_api.services.generation.recovery_reconciliation import _TOOL_EFFECT

        operation = await tool_receipts.prepare_command(
            session_factory, run_id=leased_run_id, project_id=project_id, user_id=user_id,
            workspace_id=agent_workspace_id, fencing_epoch=fencing_epoch,
            revision=workspace_revision, cmd=cmd, timeout_seconds=timeout_seconds,
            task_role=task_role, before_files=workspace_files,
            activity_operation_id=activity_operation_id,
            activity_proof_key=(
                (await _current_identity()).proof_key
                if activity_operation_id is not None and _is_portable()
                and _TOOL_EFFECT.get() is not None
                else None
            ),
        )
        if operation is not None and not _is_portable():
            raise ProjectCellExecutorUnavailable("Durable commands require portable receipts")
        tracked_id = operation.operation_id if operation is not None else operation_id
        if operation is not None and operation.existing:
            status = await orchestrator_client.project_cell_agent_command_operation(
                agent_workspace_id, operation_id=operation.operation_id,
                generation_run_id=leased_run_id, fencing_epoch=fencing_epoch,
            )
            if status.state != "terminal" or status.terminal_response is None:
                raise ProjectCellExecutorUnavailable("command outcome remains unknown")
            result, receipt = status.terminal_response, status.receipt
        else:
            expected_revision = workspace_revision
            with shell.measure("dispatch") if shell is not None else nullcontext():
                try:
                    result = await project_cell_agent_exec(
                        agent_workspace_id, cmd, generation_run_id=leased_run_id,
                        fencing_epoch=fencing_epoch, expected_revision=expected_revision,
                        timeout_seconds=timeout_seconds, task_role=task_role,
                        operation_id=tracked_id,
                        **({"track_receipt": True} if operation is not None else {}),
                    )
                except OrchestratorBadRequest as exc:
                    if shell is not None and _shell_preflight_rejected(
                        exc, expected_revision=expected_revision, tracked=operation is not None,
                    ):
                        shell.not_started = True
                        shell.reason_code = "context_mismatch"
                    raise
            receipt = result.command_receipt
        if operation is None:
            if shell is not None:
                shell.observe_terminal(result)
            return result, {}

        async def current_source() -> tuple[str, dict[str, str]]:
            # Reconciliation reaches this callback after validating the bound receipt.
            if shell is not None:
                shell.observe_terminal(result, verified_tracked=True)
            with shell.measure("workspace_sync") if shell is not None else nullcontext():
                await _refresh_workspace_from_cell()
            physical = await project_cell_agent_identity(
                agent_workspace_id, generation_run_id=leased_run_id, fencing_epoch=fencing_epoch,
            )
            current = await orchestrator_client.project_cell_agent_command_operation(
                agent_workspace_id, operation_id=operation.operation_id,
                generation_run_id=leased_run_id, fencing_epoch=fencing_epoch,
            )
            if (
                current.state != "terminal"
                or current.receipt != receipt
                or current.terminal_response is None
                or current.terminal_response.command_wire_json() != result.command_wire_json()
            ):
                raise ProjectCellExecutorUnavailable("command current receipt changed")
            if physical != result.after_identity:
                raise ProjectCellExecutorUnavailable("command current physical identity changed")
            return workspace_revision, dict(workspace_files)

        changed = await tool_receipts.accept_command(
            session_factory, operation, receipt, result, current_source,
        )
        if shell is not None and operation.existing:
            shell.replayed_result = True
        return replace(result, command_receipt=receipt), changed

    async def _persist_files(
        *,
        writes: dict[str, str] | None = None,
        deletes: tuple[str, ...] = (),
    ) -> None:
        nonlocal workspace_revision
        normalized_writes = _normalize_files(writes or {})
        normalized_deletes = _normalize_delete_paths(deletes)
        if set(normalized_writes).intersection(normalized_deletes):
            raise ValueError("the same path cannot be written and deleted")
        if not normalized_writes and not normalized_deletes:
            return
        observation = None
        if active_write_action is not None:
            path = _normalize_path(active_write_action.path)
            content = normalized_writes[path]
            observation = {
                "ok": True, "content": content,
                "detail": (f"wrote {path} ({len(content)} bytes)"
                           if active_write_action.name == "write_file" else f"patched {path}"),
                "content_change": _content_change_receipt(path, workspace_files.get(path), content),
            }
        operation = await tool_receipts.prepare_source_write(
            session_factory, run_id=leased_run_id, project_id=project_id, user_id=user_id,
            input_digest=(_write_action_digest(active_write_action) if active_write_action else
                          tool_receipts.digest({
                              "files": normalized_writes, "deletes": sorted(normalized_deletes),
                          })),
            workspace_id=agent_workspace_id, fencing_epoch=fencing_epoch,
            revision=workspace_revision, files=normalized_writes, deletes=normalized_deletes,
            observation=observation, before_files=workspace_files,
        )
        if operation is not None and operation.existing:
            await _recover_source_write(operation)
            return
        operation_id = operation.operation_id if operation is not None else None
        response = await project_cell_agent_write_files(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
            expected_revision=workspace_revision,
            files=normalized_writes,
            deletes=normalized_deletes,
            **({"operation_id": operation_id} if operation_id is not None else {}),
        )
        if operation is not None:
            await tool_receipts.accept_source_write(
                session_factory, operation, response.receipt,
                lambda: _source_post_state(operation, response.receipt),
            )
        workspace_revision = response.workspace_revision

    async def _stage_patch(writes: dict[str, str], deletes: tuple[str, ...] = ()) -> None:
        nonlocal dirty
        normalized_writes = _normalize_files(writes)
        normalized_deletes = _normalize_delete_paths(deletes)
        if set(normalized_writes).intersection(normalized_deletes):
            raise ValueError("the same path cannot be written and deleted")
        await _persist_files(writes=normalized_writes, deletes=normalized_deletes)
        _apply_to_local_state(workspace_files, writes=normalized_writes, deletes=normalized_deletes)
        dirty = bool(_diff_files(synced_files, workspace_files))

    async def _apply_external_files(files: dict[str, str]) -> None:
        nonlocal synced_files, dirty, preview_synced
        await _stage_files(files)
        synced_files = dict(workspace_files)
        dirty = False
        preview_synced = False

    async def _stage_files(files: dict[str, str]) -> None:
        normalized = _normalize_files(files)
        writes, deletes = _split_external_files(normalized)
        await _stage_patch(writes, deletes)

    async def _refresh_workspace_from_cell() -> dict[str, str]:
        nonlocal dirty, fencing_epoch, workspace_revision
        refreshed = await project_cell_agent_snapshot(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
        )
        if refreshed.generation_run_id != leased_run_id:
            raise ProjectCellExecutorUnavailable("Project Cell active lease changed mid-run")
        if refreshed.fencing_epoch != fencing_epoch:
            raise ProjectCellExecutorUnavailable("Project Cell fencing epoch changed mid-run")
        normalized = _normalize_files(refreshed.files)
        changed = _diff_files(workspace_files, normalized)
        workspace_files.clear()
        workspace_files.update(normalized)
        fencing_epoch = refreshed.fencing_epoch
        workspace_revision = refreshed.workspace_revision
        dirty = bool(_diff_files(synced_files, workspace_files))
        return changed

    async def _export_files() -> dict[str, str]:
        return _diff_files(baseline_files, workspace_files)

    async def _applied_migration_paths() -> frozenset[str]:
        if not _is_portable():
            return frozenset()
        snapshot = await project_cell_agent_snapshot(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
            include_applied_migrations=True,
        )
        if snapshot.workspace_revision != workspace_revision or snapshot.applied_migrations is None:
            raise ProjectCellExecutorUnavailable(
                "rollback migration inventory does not own the current source",
            )
        return frozenset(snapshot.applied_migrations)

    async def _snapshot_files() -> dict[str, str]:
        return dict(workspace_files)

    async def _refresh_snapshot_files() -> dict[str, str]:
        # Capture provenance requires a physical read under the same fenced lease.
        await _refresh_workspace_from_cell()
        return dict(workspace_files)

    async def _release(*, completion_ready: bool = False) -> None:
        cleanup_error: BaseException | None = None
        retain_activation_lease = False
        if adaptation_workspace is not None:
            from yleum_api.services.restorations import (
                adaptation_activation_holds_generation_lease,
            )

            retain_activation_lease = await adaptation_activation_holds_generation_lease(
                session_factory, leased_run_id
            )
            if durable_adaptation and not retain_activation_lease:
                from yleum_api.services.generation.recovery_adaptation import release_candidate

                if response.fencing_epoch is None:
                    raise ProjectCellExecutorUnavailable("Adaptation control fence is unavailable")

                async def release_control(fence: int, stopping: bool) -> None:
                    await _release_generation_lease(
                        session_factory=session_factory, workspace_id=workspace_id,
                        generation_run_id=leased_run_id, profile_version=profile_version,
                        expected_fencing_epoch=fence,
                        adaptation_stopping=stopping,
                    )

                await release_candidate(
                    session_factory, adaptation_workspace, response.fencing_epoch,
                    release_control, project_cell_cleanup_restoration_adaptation,
                )
                return
            if not adaptation_proof_ready and not retain_activation_lease:
                try:
                    await project_cell_cleanup_restoration_adaptation(adaptation_workspace)
                except BaseException as exc:
                    cleanup_error = exc
        try:
            if not retain_activation_lease:
                await _release_generation_lease(
                    session_factory=session_factory,
                    workspace_id=workspace_id,
                    generation_run_id=leased_run_id,
                    profile_version=profile_version,
                    completion_ready=completion_ready and adaptation_workspace is None,
                )
        finally:
            if cleanup_error is not None:
                raise cleanup_error

    async def _sync_preview() -> ProjectCellPreviewSyncResult:
        nonlocal synced_files, dirty, workspace_revision, runtime_log_tail, preview_synced
        # A healthy, already-synced draft must survive read-only checks. Applying
        # even an empty patch recreates the container and cold-compiles every route.
        if not dirty and preview_synced:
            try:
                await project_cell_create_preview_session(
                    agent_workspace_id,
                    generation_run_id=leased_run_id,
                    fencing_epoch=fencing_epoch,
                )
            except OrchestratorBadRequest as exc:
                # A stopped draft needs the normal fenced apply/recovery path.
                if not draft_runtime_absent(exc):
                    raise
            else:
                return ProjectCellPreviewSyncResult(generated_files={}, failure=None)
        if _is_portable() and get_settings().use_max_finalization_coordinator:
            if dirty:
                return ProjectCellPreviewSyncResult(
                    generated_files={},
                    failure=None,
                )
            try:
                await project_cell_create_preview_session(
                    agent_workspace_id,
                    generation_run_id=leased_run_id,
                    fencing_epoch=fencing_epoch,
                )
            except OrchestratorBadRequest as exc:
                return ProjectCellPreviewSyncResult(
                    generated_files={},
                    failure=f"preview reconciliation failed: {exc.message}",
                    runtime_absent=draft_runtime_absent(exc),
                )
            preview_synced = True
            return ProjectCellPreviewSyncResult(generated_files={}, failure=None)
        preview_synced = False
        diff = _diff_files(synced_files, workspace_files)
        draft = await project_cell_apply_draft(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
            expected_revision=workspace_revision,
            files={path: value for path, value in diff.items() if path in workspace_files},
            deletes=tuple(path for path in diff if path not in workspace_files),
        )
        workspace_revision = draft.workspace_revision
        runtime_log_tail = draft.runtime_log_tail
        # Install/migration steps may generate files even on failure.
        generated_files = await _refresh_workspace_from_cell()
        failure = _sync_failure_detail(
            {
                "package_exit_code": draft.package_exit_code,
                "package_stderr_tail": draft.package_stderr_tail,
                "migration_exit_code": draft.migration_exit_code,
                "migration_stderr_tail": draft.migration_stderr_tail,
            }
        )
        if failure is not None:
            return ProjectCellPreviewSyncResult(
                generated_files=generated_files,
                failure=failure,
            )
        synced_files = dict(workspace_files)
        dirty = False
        preview_synced = True
        return ProjectCellPreviewSyncResult(
            generated_files=generated_files,
            failure=None,
        )

    async def _existing_preview_session() -> ProjectCellPreviewSession:
        return await project_cell_create_preview_session(
            agent_workspace_id,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
        )

    async def _create_preview_session() -> ProjectCellPreviewSession:
        sync = await _sync_preview()
        if sync.failure:
            raise ProjectCellExecutorUnavailable(sync.failure)
        return await _existing_preview_session()

    async def _execute_action(action: Action) -> dict[str, Any]:
        nonlocal dirty, workspace_revision
        shell = _ShellDiagnostics(monotonic()) if action.name == "bash" else None
        try:
            if action.name == "list_dir":
                return {
                    "ok": True,
                    "detail": _list_dir(workspace_files, action.path or "."),
                }
            if action.name == "read_file":
                return _read_file(workspace_files, action.path, action.args)
            if action.name == "grep":
                pattern = str(action.args.get("pattern", ""))
                path = str(action.path or "src")
                return {"ok": True, "detail": _grep(workspace_files, pattern=pattern, path=path)}
            if action.name == "write_file":
                content = action.args.get("content")
                if not isinstance(content, str) or not action.path:
                    return {"ok": False, "error": "write_file needs path + content"}
                path = _normalize_path(action.path)
                previous = workspace_files.get(path)
                await _persist_files(writes={path: content})
                _apply_to_local_state(workspace_files, writes={path: content})
                dirty = True
                return {
                    "ok": True,
                    "content": content,
                    "detail": f"wrote {path} ({len(content)} bytes)",
                    "content_change": _content_change_receipt(path, previous, content),
                }
            if action.name == "edit_file":
                search = action.args.get("search")
                replace = action.args.get("replace")
                if not action.path or not isinstance(search, str) or replace is None:
                    return {
                        "ok": False, "error": "edit_file needs path, search, replace",
                        "environment_mutated": False,
                    }
                path = _normalize_path(action.path)
                current = workspace_files.get(path)
                if current is None:
                    return {
                        "ok": False, "error": f"not found: {path}",
                        "environment_mutated": False,
                    }
                edit_error = validate_exact_edit(current, search)
                if edit_error is not None:
                    return {"ok": False, "error": edit_error, "environment_mutated": False}
                new_content = current.replace(search, str(replace), 1)
                await _persist_files(writes={path: new_content})
                _apply_to_local_state(workspace_files, writes={path: new_content})
                dirty = True
                return {
                    "ok": True,
                    "content": new_content,
                    "detail": f"patched {path}",
                    "content_change": _content_change_receipt(path, current, new_content),
                }
            if action.name == "build":
                _require_catalog_contract()
                # Сборка применяет миграции к ЖИВОЙ базе ячейки, поэтому договор
                # миграций проверяется здесь, до отправки команды, а не после
                # работы агента. Иначе недопустимая миграция успевает примениться,
                # запуск падает позже, версия не публикуется — и остаётся
                # незаверсионированный след в схеме, который находят последним.
                _contract = max_migration_contract_errors(
                    baseline_files,
                    workspace_files,
                    # This receipt is created only after the controller has
                    # established the isolated candidate and verified its lease.
                    preserve_current_database=adaptation_workspace is not None,
                )
                if _contract:
                    return {
                        "ok": False,
                        # Имена файлов и правило — да; содержимое миграций — нет.
                        "detail": "MAX migration contract: " + "; ".join(_contract[:5]),
                        "environment_mutated": False,
                    }
                portable = _is_portable()
                if portable and get_settings().use_max_finalization_coordinator:
                    observation = await _run_role(
                        ProjectCellCommandRole.FAST_CHECK, uuid4(), activity_owned=False,
                    )
                    return {
                        "ok": observation.ok,
                        "deferred_to": "max_finalization",
                        "detail": observation.redacted_detail
                        or ("ok" if observation.ok else "non-zero exit"),
                        "environment_mutated": bool(observation.invalidated_dimensions),
                        "invalidated_dimensions": sorted(
                            item.value for item in observation.invalidated_dimensions
                        ),
                    }
                result, _ = await _execute_command(
                    "omnia:build" if portable else _PROJECT_CELL_BUILD_CMD,
                    timeout_seconds=_PROJECT_CELL_BUILD_TIMEOUT_SECONDS,
                    task_role=_portable_build_role(workspace_files) if portable else None,
                    operation_id=uuid4() if portable else None,
                )
                workspace_revision = result.workspace_revision
                await _refresh_workspace_from_cell()
                detail = result.detail
                return {
                    "ok": result.ok,
                    "detail": detail or ("ok" if result.ok else "non-zero exit"),
                }
            if shell is not None:
                cmd = str(action.args.get("cmd") or "").strip()
                if not cmd:
                    shell.not_started = True
                    shell.reason_code = "invalid_tool_arguments"
                    return {"ok": False, "error": "bash needs a non-empty cmd string"}
                result, recovered_changes = await _execute_command(
                    cmd,
                    timeout_seconds=_PROJECT_CELL_SHELL_TIMEOUT_SECONDS,
                    operation_id=uuid4() if _is_portable() else None,
                    shell=shell,
                )
                workspace_revision = result.workspace_revision
                with shell.measure("workspace_sync"):
                    changed_files = await _refresh_workspace_from_cell()
                changed_files.update(recovered_changes)
                detail = result.detail or "(no output)"
                if result.timed_out:
                    detail += "\n\nCommand timed out; partial workspace changes were synced back."
                response: dict[str, Any] = {
                    "ok": result.ok,
                    "detail": detail,
                }
                if _is_portable() and result.before_identity and result.after_identity:
                    observation = _command_observation(result, None)
                    response["environment_mutated"] = bool(observation.invalidated_dimensions)
                    response["invalidated_dimensions"] = sorted(
                        item.value for item in observation.invalidated_dimensions
                    )
                    response["mutation"] = {
                        "source_changed": (
                            observation.before.workspace_revision
                            != observation.after.workspace_revision
                        ),
                        "dependency_changed": (
                            observation.before.dependency_digest
                            != observation.after.dependency_digest
                        ),
                        "schema_data_changed": (
                            observation.before.schema_data_digest
                            != observation.after.schema_data_digest
                        ),
                        "manifest_changed": (
                            observation.before.cell_manifest_digest
                            != observation.after.cell_manifest_digest
                        ),
                        "environment_changed": (
                            observation.before.toolchain_digest
                            != observation.after.toolchain_digest
                        ),
                        "build_config_changed": (
                            observation.before.build_config_digest
                            != observation.after.build_config_digest
                        ),
                    }
                if changed_files:
                    response["files"] = changed_files
                return response
            if action.name in {
                "read_logs",
                "runtime_check",
                "probe",
                "verify_isolation",
            }:
                if _is_portable() and get_settings().use_max_finalization_coordinator and dirty:
                    record_shell_diagnostics({
                        "shell_outcome": "not_started", "reason_code": "verification_deferred",
                    })
                    return {
                        "ok": False,
                        "error": "runtime proof is reserved until the green full build",
                        "deferred_to": "max_finalization",
                    }
                sync_result = await _sync_preview()
                if sync_result.failure is not None:
                    return {
                        "ok": False,
                        "error": sync_result.failure,
                        **(
                            {"files": sync_result.generated_files}
                            if sync_result.generated_files
                            else {}
                        ),
                    }
                if action.name == "read_logs":
                    runtime_result: dict[str, Any] = {
                        "ok": True,
                        "detail": runtime_log_tail.strip() or "(no logs yet)",
                    }
                elif action.name == "verify_isolation":
                    runtime_result = {
                        "ok": False,
                        "error": "Cell MAX isolation requires two signed tenant identities; "
                        "legacy email-auth isolation is not applicable.",
                    }
                else:
                    preview = await project_cell_create_preview_session(
                        agent_workspace_id,
                        generation_run_id=leased_run_id,
                        fencing_epoch=fencing_epoch,
                    )
                    if action.name == "runtime_check":
                        from yleum_api.services.max_management_generation import (
                            management_probe_resources,
                        )
                        from yleum_api.services.max_runtime_probe import probe_max_cell_runtime
                        from yleum_api.services.max_runtime_routes import (
                            resolve_max_business_probe_path,
                            resolve_max_runtime_probe_paths,
                        )

                        runtime_path = str(action.args.get("path") or "/")
                        fallback_paths: tuple[str, ...] = ()
                        proof_kwargs: dict[str, Any] = {}
                        if _is_portable():
                            runtime_path, fallback_paths = resolve_max_runtime_probe_paths(
                                workspace_files,
                                requested_path=runtime_path,
                            )
                            proof_kwargs = {
                                "portable_project_id": project_id,
                                "expected_epoch": fencing_epoch,
                            }
                            if fallback_paths:
                                proof_kwargs["fallback_paths"] = fallback_paths
                        proof = await probe_max_cell_runtime(
                            preview,
                            path=runtime_path,
                            business_path=resolve_max_business_probe_path(workspace_files),
                            management_resources=management_probe_resources(workspace_files),
                            **proof_kwargs,
                        )
                        runtime_result = {"ok": proof.ok, "detail": proof.detail}
                    else:
                        from yleum_api.services import agent_probe

                        runtime_result = await agent_probe.run_probe(
                            project_id,
                            method=str(action.args.get("method") or "GET"),
                            path=action.path or "/",
                            body=action.args.get("body"),
                            cell_preview=preview,
                        )
                if sync_result.generated_files:
                    merged = dict(runtime_result.get("files") or {})
                    merged.update(sync_result.generated_files)
                    runtime_result["files"] = merged
                return runtime_result
            if action.name in {"docs", "provider_docs", "generate_media"}:
                return await docs_media_execute(action)
            return {"ok": False, "error": f"unknown cell action {action.name}"}
        except Exception as exc:
            if (shell is not None and not shell.not_started
                    and isinstance(exc, OrchestratorReaderInventoryUnavailable)):
                shell.reason_code = "reader_unavailable"
            return _action_failure(exc)
        finally:
            if shell is not None:
                shell.record()

    def _action_failure(exc: Exception) -> dict[str, Any]:
        raise_if_terminal_cell_error(exc)
        if isinstance(exc, OrchestratorUnavailable):
            return {"ok": False, "error": f"infra: {exc.message}", "infra_dead": True}
        if isinstance(exc, OrchestratorBadRequest):
            infra_dead = "container_not_running" in str(exc.details or "")
            return {
                "ok": False, "error": f"{'infra: ' if infra_dead else ''}{exc.message}",
                **({"infra_dead": True} if infra_dead else {}),
            }
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    async def _execute(action: Action) -> dict[str, Any]:
        nonlocal preview_synced, active_write_action, dirty
        try:
            if action.name in {"write_file", "edit_file"}:
                active_write_action = action
                previous = await tool_receipts.load_source_write(
                    session_factory, run_id=leased_run_id, project_id=project_id, user_id=user_id,
                    input_digest=_write_action_digest(action),
                )
                if previous is not None:
                    result = await _recover_source_write(previous)
                    if result is None:
                        raise ProjectCellExecutorUnavailable("source write observation is missing")
                    dirty, preview_synced = True, False
                    return result
            result = await _execute_action(action)
            if result.get("environment_mutated") is True:
                preview_synced = False
            return result
        except Exception as exc:
            return _action_failure(exc)
        finally:
            active_write_action = None

    async def _seed_business_config(version: int, config: dict[str, Any]) -> None:
        nonlocal catalog_runtime_required
        # The already-admitted generation lease is the authority. The payload
        # comes from the platform DB, not an agent tool or generated source.
        await project_cell_apply_business_config(
            agent_workspace_id,
            project_id=project_id,
            owner_id=user_id,
            version=version,
            config=config,
            generation_run_id=leased_run_id,
            fencing_epoch=fencing_epoch,
        )
        await _mark_catalog_runtime_required(
            session_factory=session_factory, workspace_id=workspace_id,
            generation_run_id=leased_run_id, project_id=project_id, user_id=user_id,
            fencing_epoch=control_fencing_epoch,
        )
        catalog_runtime_required = True

    def _require_catalog_contract() -> None:
        if not catalog_runtime_required:
            return
        try:
            manifest = json.loads(workspace_files.get(".omnia/cell.json", ""))
        except (TypeError, ValueError):
            manifest = None
        protocol = manifest.get("app_config_protocol") if isinstance(manifest, dict) else None
        if type(protocol) is not int or protocol != 1:
            raise ProjectCellExecutorUnavailable(
                'Owner catalog requires "app_config_protocol": 1 in .omnia/cell.json'
            )

    if catalog_runtime_required:
        # A saved prepared_entry skips StackPrompt on cold continuation. Restore
        # current metadata and the durable guard before any recovered role runs.
        config, version = await load_saved_business_config(
            session_factory, project_id=project_id, owner_id=user_id, default_name=project.name,
        )
        assert config is not None
        await _seed_business_config(
            version, public_business_config(config, project_id),
        )

    return ProjectCellExecutorHandle(
        execute=_execute,
        sync_preview=_sync_preview,
        snapshot_files=_snapshot_files,
        refresh_snapshot_files=_refresh_snapshot_files,
        applied_migration_paths=_applied_migration_paths,
        stage_patch=_stage_patch,
        stage_files=_stage_files,
        apply_external_files=_apply_external_files,
        export_files=_export_files,
        workspace_id=agent_workspace_id,
        create_preview_session=_create_preview_session,
        existing_preview_session=_existing_preview_session if not restoration_adaptation else None,
        release=_release,
        seed_business_config=_seed_business_config,
        release_for_completion=(
            (lambda: _release(completion_ready=True)) if not restoration_adaptation else None
        ),
        current_identity=_current_identity,
        prepare_environment=_prepare_environment if not restoration_adaptation else None,
        prove_environment_recovery=(
            _prove_environment_recovery if not restoration_adaptation else None
        ),
        run_role=_run_role,
        run_preview_build=_run_preview_build,
        replay_role_response=_replay_role_response,
        runtime_probe=_runtime_probe,
        operation_status=_operation_status,
        resolve_full_build_operation=(
            _resolve_full_build_operation if not restoration_adaptation else None
        ),
        capabilities=capabilities,
        is_portable=_is_portable,
        control_workspace_id=workspace_id,
        control_fencing_epoch=response.fencing_epoch,
        restoration_adaptation_workspace=adaptation_workspace,
        prove_restoration_adaptation=(
            _prove_restoration_adaptation if adaptation_workspace is not None else None
        ),
    )


async def _mark_catalog_runtime_required(
    *, session_factory: async_sessionmaker[AsyncSession], workspace_id: UUID,
    generation_run_id: UUID, project_id: UUID, user_id: UUID, fencing_epoch: int,
) -> None:
    """Persist server-owned generation policy independently of cached prompts/source."""
    async with session_factory() as session:
        workspace = await session.get(ProjectCellWorkspace, workspace_id, with_for_update=True)
        run = await session.get(GenerationRun, generation_run_id, with_for_update=True)
        if (
            workspace is None or run is None
            or workspace.project_id != project_id or workspace.owner_id != user_id
            or workspace.generation_run_id != generation_run_id
            or workspace.fencing_epoch != fencing_epoch
            or run.project_id != project_id or run.user_id != user_id
            or run.status not in {"pending", "queued_for_capacity", "running"}
        ):
            raise ProjectCellExecutorUnavailable("MAX catalog generation lease changed")
        run.agent_state = {**(run.agent_state or {}), "max_catalog_runtime_protocol": 1}
        await session.commit()


async def _mark_workspace_ready(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    workspace_id: UUID,
    generation_run_id: UUID,
    provider_ref: str | None,
    fencing_epoch: int,
    verify_existing: bool = False,
) -> None:
    async with session_factory() as session:
        workspace = await session.scalar(
            select(ProjectCellWorkspace)
            .where(ProjectCellWorkspace.id == workspace_id)
            .with_for_update()
        )
        if workspace is None:
            raise ProjectCellExecutorUnavailable("Project Cell workspace disappeared")
        run = await session.scalar(
            select(GenerationRun)
            .where(GenerationRun.id == generation_run_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if (
            workspace.generation_run_id != generation_run_id
            or workspace.fencing_epoch != fencing_epoch
            or run is None
            or run.status not in {"pending", "queued_for_capacity", "running"}
        ):
            raise ProjectCellExecutorUnavailable("Project Cell lease changed before activation")
        if verify_existing:
            if (
                workspace.state != "ready" or workspace.provider_ref != provider_ref
                or workspace.deleted_at is not None or workspace.ready_at is None
            ):
                raise ProjectCellExecutorUnavailable("Retired compiler lease activation changed")
            return
        workspace.state = "ready"
        workspace.provider_ref = provider_ref
        workspace.ready_at = datetime.now(UTC)
        workspace.last_error = None
        await session.commit()


def _apply_to_local_state(
    state: dict[str, str],
    *,
    writes: dict[str, str],
    deletes: tuple[str, ...] = (),
) -> None:
    for path, content in writes.items():
        state[path] = content
    for path in deletes:
        state.pop(path, None)


def _normalize_files(files: dict[str, str]) -> dict[str, str]:
    return {_normalize_path(path): content for path, content in files.items()}


def _normalize_delete_paths(paths: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(sorted({_normalize_path(path) for path in paths}))


def _split_external_files(files: dict[str, str]) -> tuple[dict[str, str], tuple[str, ...]]:
    writes: dict[str, str] = {}
    deletes: list[str] = []
    for path, content in files.items():
        if content == "":
            deletes.append(path)
            continue
        writes[path] = content
    return writes, tuple(sorted(set(deletes)))


def _content_change_receipt(path: str, before: str | None, after: str) -> dict[str, str | None]:
    """Full-content witness emitted only after persistence succeeds; no-op hashes match."""
    return {
        "path": path,
        "before_sha256": (
            hashlib.sha256(before.encode()).hexdigest() if before is not None else None
        ),
        "after_sha256": hashlib.sha256(after.encode()).hexdigest(),
    }


def _normalize_path(path: str) -> str:
    candidate = PurePosixPath(str(path).replace("\\", "/"))
    normalized = posixpath.normpath(candidate.as_posix()).lstrip("/")
    normalized_path = PurePosixPath(normalized)
    if (
        normalized in {"", "."}
        or candidate.is_absolute()
        or normalized_path.is_absolute()
        or ".." in normalized_path.parts
    ):
        raise ValueError(f"unsafe path: {path!r}")
    return normalized_path.as_posix()


def _read_file(files: dict[str, str], path: str, args: dict[str, Any]) -> dict[str, Any]:
    path = _normalize_path(path)
    content = files.get(path)
    if content is None:
        return {"ok": False, "error": f"not found: {path}"}
    if "start_line" not in args and "end_line" not in args:
        return {"ok": True, "content": _truncate(content, _MAX_READ_CHARS)}
    lines = content.splitlines(keepends=True)
    start = args.get("start_line", 1)
    end = args.get("end_line", len(lines))
    if type(start) is not int or start < 1:
        raise ValueError("read_file range: start_line must be a positive integer")
    if "end_line" in args and (type(end) is not int or end < start):
        raise ValueError("read_file range: end_line must be an integer >= start_line")
    if start > max(len(lines), 1):
        raise ValueError("read_file range: start_line exceeds file length")
    end = min(end, len(lines))
    selected = "".join(lines[start - 1:end])
    return {
        "ok": True,
        "content": _truncate(selected, _MAX_READ_CHARS),
        "read_range": {
            "start_line": start, "end_line": end, "total_lines": len(lines),
            "truncated": len(selected) > _MAX_READ_CHARS,
        },
    }


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + f"\n…[truncated {len(value) - limit} chars]"


def _list_dir(files: dict[str, str], path: str) -> str:
    prefix = _normalize_dir_prefix(path)
    entries: set[str] = set()
    for file_path in files:
        if prefix:
            if not file_path.startswith(prefix):
                continue
            remainder = file_path[len(prefix) :]
        else:
            remainder = file_path
        if not remainder:
            continue
        head, _sep, tail = remainder.partition("/")
        if not head:
            continue
        entries.add(f"{head}/" if tail else head)
    return "\n".join(sorted(entries)) or "(empty)"


def _grep(files: dict[str, str], *, pattern: str, path: str) -> str:
    prefix = _normalize_dir_prefix(path)
    exact_file = prefix.removesuffix("/")
    file_only = exact_file in files
    if not pattern:
        return "(empty pattern)"
    try:
        matcher = re.compile(pattern)
    except re.error:
        matcher = re.compile(re.escape(pattern))
    lines: list[str] = []
    total_chars = 0
    for file_path, content in sorted(files.items()):
        if file_only and file_path != exact_file:
            continue
        if not file_only and prefix and not file_path.startswith(prefix):
            continue
        for line_no, line in enumerate(content.splitlines(), start=1):
            if matcher.search(line) is None:
                continue
            entry = f"{file_path}:{line_no}:{line}"
            lines.append(entry)
            total_chars += len(entry) + 1
            if len(lines) >= _MAX_GREP_MATCHES or total_chars >= _MAX_GREP_CHARS:
                return "\n".join(lines)
    return "\n".join(lines) if lines else "(no matches)"


def _normalize_dir_prefix(path: str) -> str:
    if path in {"", "."}:
        return ""
    normalized = _normalize_path(path)
    return normalized.rstrip("/") + "/"


def _diff_files(before: dict[str, str], after: dict[str, str]) -> dict[str, str]:
    changed = {path: content for path, content in after.items() if before.get(path) != content}
    for path in before.keys() - after.keys():
        changed[path] = ""
    return changed


def _sync_failure_detail(hot: dict[str, Any]) -> str | None:
    failures = [
        (
            name,
            hot.get(name),
            hot.get(name.replace("_exit_code", "_stderr_tail"), ""),
        )
        for name in ("package_exit_code", "migration_exit_code")
        if hot.get(name) not in (None, "0", 0, "n/a")
    ]
    if not failures:
        return None
    detail = "; ".join(f"{name}={code}: {stderr}" for name, code, stderr in failures)
    return f"runtime apply failed during Project Cell sync: {detail}"
