"""Dark internal Project Cell workspace surface."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import time
from base64 import urlsafe_b64encode
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID, uuid5

from fastapi import APIRouter, Header, Query, Response

from yleum_orchestrator.core.cell_resources import (
    CellCapacityUnavailable,
    CellFenceRejected,
    CellIdentityConflict,
    CellIndeterminateOperation,
    CellPreviewNotMaterialized,
    CellResourceError,
    CellResourceNames,
    CellRestoreFailed,
    CellTerminalOperationFailed,
    LifecycleMutation,
    WorkspaceLockTimeout,
    WorkspaceLockUnavailable,
    identity_labels,
)
from yleum_orchestrator.core.config import get_settings
from yleum_orchestrator.core.errors import OrchestratorError
from yleum_orchestrator.core.internal_auth import verify_internal_token
from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.core.stack_registry import get_stack
from yleum_orchestrator.core.template_materialization import materialized_template
from yleum_orchestrator.core.workspace_provider import (
    ControlAction,
    WorkspaceProvider,
    WorkspaceProviderUnavailable,
    WorkspaceResourceStatus,
    WorkspaceSpec,
)
from yleum_orchestrator.routers.runtime import (
    _EXEC_DENY,
    _MAX_PREVIEW_BOOTSTRAP_PATH,
    _MAX_PREVIEW_BOOTSTRAP_TTL,
    _bounded_exec_output,
    _collect_workspace_text_files,
    _command_exposes_environment,
    _max_preview_bootstrap_signature,
    _project_workspace_dir,
    _redact_exec_output,
    _safe_app_path,
    _sandbox_name_is_secret,
    _workspace_revision,
)
from yleum_orchestrator.schemas.cell_publication import WorkspaceBusinessConfigStatusRequest
from yleum_orchestrator.schemas.workspace import (
    WorkspaceAgentBootstrapRequest,
    WorkspaceAgentBootstrapResponse,
    WorkspaceAgentCommandBinding,
    WorkspaceAgentCommandStatusResponse,
    WorkspaceAgentExecRequest,
    WorkspaceAgentExecResponse,
    WorkspaceAgentOperationStatusResponse,
    WorkspaceAgentPrepareRequest,
    WorkspaceAgentTrackedExecResponse,
    WorkspaceAgentWriteRequest,
    WorkspaceAgentWriteResponse,
    WorkspaceAgentWriteStatusResponse,
    WorkspaceCapabilityResponse,
    WorkspaceCheckpointPreviewRequest,
    WorkspaceControlRequest,
    WorkspaceDraftApplyRequest,
    WorkspaceDraftApplyResponse,
    WorkspaceDraftFilesResponse,
    WorkspaceDraftPreviewSessionRequest,
    WorkspaceDraftPreviewSessionResponse,
    WorkspaceDraftResetRequest,
    WorkspaceEnsureRequest,
    WorkspaceIdentityDigest,
    WorkspaceMealAcceptanceSessionRequest,
    WorkspaceMealAcceptanceSessionResponse,
    WorkspaceObserveRequest,
    WorkspaceOwnerBusinessConfigRequest,
    WorkspaceOwnerPreviewSessionRequest,
    WorkspaceResourceResponse,
)
from yleum_orchestrator.services import nginx_writer
from yleum_orchestrator.services.active_source_volume import source_volume_call
from yleum_orchestrator.services.cell_draft_support import (
    signed_preview_session_url,
    trusted_template_source,
)
from yleum_orchestrator.services.cell_state import CellWorkspaceState
from yleum_orchestrator.services.docker_cell_resources import (
    DockerCellResourceManager,
    DockerCommandResult,
)
from yleum_orchestrator.services.docker_owner_canary_provider import DockerOwnerCanaryProvider
from yleum_orchestrator.services.generation_reader_inventory import command_reader_dispatch_wait
from yleum_orchestrator.services.machine_environment import (
    EnvironmentIntegrityError,
    MachineEnvironmentRef,
    MachineEnvironmentStore,
)
from yleum_orchestrator.services.machine_recovery_environment import (
    RecoveryEnvironmentProof,
    RecoveryEnvironmentUnproved,
    RecoveryReleaseRefused,
    finish_proof,
    running_environment,
    verify_release,
)
from yleum_orchestrator.services.machine_startup import (
    MachineInventoryUnavailable,
    PrepareBinding,
    require_prepare_identity_clear,
    require_startup_admission,
)
from yleum_orchestrator.services.module_catalog_preview import (
    ModuleCatalogPage,
    read_module_catalog,
)
from yleum_orchestrator.services.project_machine import machine_effect, machine_remaining_seconds
from yleum_orchestrator.services.source_write_journal import require_source_writes_clear
from yleum_orchestrator.services.workspace_provider_factory import (
    build_workspace_provider,
    settings_for_workspace,
)

router = APIRouter(prefix="/internal", tags=["workspace"])

_MAX_AGENT_FILES = 5_000
_MAX_AGENT_FILE_BYTES = 2 * 1024 * 1024
_MAX_AGENT_TOTAL_BYTES = 64 * 1024 * 1024
_MAX_AGENT_EXEC_OUTPUT = 24_000
_MAX_DRAFT_LOG_TAIL = 8_000
_PROJECT_CELL_EXEC_IMAGE = get_stack("max-miniapp-nextjs").image_tag
_PROJECT_CELL_TEMPLATE_DIR = get_stack("max-miniapp-nextjs").template_dir


def _workspace_provider(workspace_id: UUID) -> WorkspaceProvider:
    try:
        settings = settings_for_workspace(get_settings(), workspace_id)
        return build_workspace_provider(settings)
    except WorkspaceProviderUnavailable as exc:
        raise OrchestratorError(
            code="docker_unavailable",
            message=str(exc),
            status_code=503,
        ) from exc


@router.get(
    "/projects/{project_id}/workspace/capabilities",
    response_model=WorkspaceCapabilityResponse,
)
async def workspace_capabilities(
    project_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceCapabilityResponse:
    verify_internal_token(x_internal_token)
    provider = build_workspace_provider(get_settings())
    status = await provider.status(project_id)
    return WorkspaceCapabilityResponse(
        project_id=status.project_id,
        provider=status.provider,
        enabled=status.enabled,
        ready=status.ready,
        state=status.state,
        detail=status.detail,
    )


@router.post("/workspaces/ensure", response_model=WorkspaceResourceResponse)
async def ensure_workspace(
    request: WorkspaceEnsureRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceResourceResponse:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(request.workspace_id)
    mutation = LifecycleMutation(
        request.operation_id,
        request.fencing_epoch,
        request.request_digest,
    )
    try:
        handle = await provider.ensure(
            WorkspaceSpec(
                workspace_id=request.workspace_id,
                project_id=request.project_id,
                owner_id=request.owner_id,
                profile_version=request.profile_version,
                generation_run_id=request.generation_run_id,
            ),
            mutation,
        )
    except CellCapacityUnavailable as exc:
        _raise_capacity_wait(exc, mutation)
    except (CellFenceRejected, CellIdentityConflict, CellIndeterminateOperation) as exc:
        _raise_pre_effect_conflict(str(exc), mutation)
    except (WorkspaceProviderUnavailable, WorkspaceLockTimeout, WorkspaceLockUnavailable) as exc:
        raise OrchestratorError(
            code="docker_unavailable",
            message=str(exc),
            status_code=503,
        ) from exc
    except (CellRestoreFailed, CellResourceError) as exc:
        raise OrchestratorError(
            code="container_failure",
            message=str(exc),
            status_code=500,
        ) from exc
    manager = _maybe_docker_resource_manager(provider)
    if manager is not None:
        await _sync_lifecycle_draft_preview(manager, request.workspace_id, mutation)
    return WorkspaceResourceResponse(
        workspace_id=handle.workspace_id,
        state="resources_ready",
        provider_ref=handle.provider_ref,
        fencing_epoch=request.fencing_epoch,
        checkpoint_ref=None,
        has_workspace=True,
        has_agent_home=True,
        has_postgres=True,
        has_redis=True,
    )


def _raise_capacity_wait(exc: CellCapacityUnavailable, mutation: LifecycleMutation) -> NoReturn:
    """Нехватка ёмкости — ожидаемое ожидание, а не сбой.

    Один ответ на всех путях намеренно: пока создание ячейки отвечало «подожди», а
    пробуждение той же ячейки — «сбой контейнера», вызывающая сторона видела на
    втором пути внутреннюю ошибку, прятала причину за хеш и повторяла молча.
    Владелец при этом смотрел на бесконечное «разворачивается».
    """
    raise OrchestratorError(
        code="capacity_wait",
        message=exc.reason,
        status_code=429,
        details={
            "operation_id": str(mutation.operation_id),
            "fencing_epoch": mutation.fencing_epoch,
            "request_digest": mutation.request_digest,
            "effect_applied": False,
            "reason": exc.reason,
            "retry_after_seconds": get_settings().cell_capacity_retry_after_seconds,
        },
    ) from exc


@router.post(
    "/workspaces/{workspace_id}/control",
    response_model=WorkspaceResourceResponse,
)
async def control_workspace(
    workspace_id: UUID,
    request: WorkspaceControlRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceResourceResponse:
    verify_internal_token(x_internal_token)
    _require_matching_workspace_id(workspace_id, request.workspace_id)
    provider = _workspace_provider(workspace_id)
    mutation = LifecycleMutation(
        request.operation_id,
        request.fencing_epoch,
        request.request_digest,
    )
    try:
        status = await provider.execute_control(
            workspace_id,
            ControlAction(
                kind=request.kind,
                checkpoint_ref=request.checkpoint_ref,
                require_environment_proof=request.require_environment_proof,
            ),
            mutation,
        )
    except RecoveryReleaseRefused as exc:
        raise OrchestratorError(
            code="conflict",
            message=str(exc),
            status_code=409,
            details={
                "reason": exc.reason,
                "operation_id": str(mutation.operation_id),
                "fencing_epoch": mutation.fencing_epoch,
                "request_digest": mutation.request_digest,
                **({"effect_applied": False} if exc.pre_effect else {}),
            },
        ) from exc
    except (
        CellFenceRejected,
        CellIdentityConflict,
        CellIndeterminateOperation,
        CellTerminalOperationFailed,
    ) as exc:
        _raise_pre_effect_conflict(str(exc), mutation)
    except (WorkspaceProviderUnavailable, WorkspaceLockTimeout, WorkspaceLockUnavailable) as exc:
        raise OrchestratorError(
            code="docker_unavailable",
            message=str(exc),
            status_code=503,
        ) from exc
    except CellCapacityUnavailable as exc:
        # Раньше этот отказ попадал в общий перехват ниже и уходил как 500.
        _raise_capacity_wait(exc, mutation)
    except (CellRestoreFailed, CellResourceError) as exc:
        raise OrchestratorError(
            code="container_failure",
            message=str(exc),
            status_code=500,
        ) from exc
    if request.kind in {"destroy", "wake"}:
        manager = _maybe_docker_resource_manager(provider)
        if manager is not None:
            await _sync_lifecycle_draft_preview(
                manager,
                workspace_id,
                mutation,
                remove=request.kind == "destroy",
            )
    return await _resource_response(status, provider=provider)


@router.post(
    "/workspaces/{workspace_id}/resources/observe",
    response_model=WorkspaceResourceResponse,
)
async def observe_workspace_resources(
    workspace_id: UUID,
    request: WorkspaceObserveRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceResourceResponse:
    verify_internal_token(x_internal_token)
    _require_matching_workspace_id(workspace_id, request.workspace_id)
    provider = _workspace_provider(workspace_id)
    mutation = LifecycleMutation(
        request.operation_id,
        request.fencing_epoch,
        request.request_digest,
    )
    try:
        status = await provider.observe_resources(workspace_id, mutation)
    except (CellFenceRejected, CellIdentityConflict, CellIndeterminateOperation) as exc:
        _raise_pre_effect_conflict(str(exc), mutation)
    except (WorkspaceProviderUnavailable, WorkspaceLockTimeout, WorkspaceLockUnavailable) as exc:
        raise OrchestratorError(
            code="docker_unavailable",
            message=str(exc),
            status_code=503,
        ) from exc
    except (CellRestoreFailed, CellResourceError) as exc:
        raise OrchestratorError(
            code="container_failure",
            message=str(exc),
            status_code=500,
        ) from exc
    return await _resource_response(status, provider=provider)


@router.get(
    "/workspaces/{workspace_id}/resources",
    response_model=WorkspaceResourceResponse,
)
async def get_workspace_resources(
    workspace_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceResourceResponse:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    try:
        status = await provider.inspect_resources(workspace_id)
    except WorkspaceProviderUnavailable as exc:
        raise OrchestratorError(
            code="docker_unavailable",
            message=str(exc),
            status_code=503,
        ) from exc
    return await _resource_response(status, provider=provider)


@router.get(
    "/workspaces/{workspace_id}/agent/snapshot",
    response_model=WorkspaceAgentBootstrapResponse,
    response_model_exclude_defaults=True,
    response_model_exclude_none=True,
)
async def snapshot_workspace_agent(
    workspace_id: UUID,
    generation_run_id: UUID,
    fencing_epoch: Annotated[int, Query(gt=0)],
    x_internal_token: Annotated[str | None, Header()] = None,
    include_applied_migrations: bool = False,
) -> WorkspaceAgentBootstrapResponse:
    """Inspect source under its current lease without reseeding an empty tree."""
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        generation_run_id, fencing_epoch = _require_generation_lease_match(
            state,
            generation_run_id=generation_run_id,
            fencing_epoch=fencing_epoch,
        )
        files = await _read_agent_workspace_files(manager, volume_name)
        workspace_revision = _workspace_revision(files)
        capabilities = (
            manager.machine_runtime.capabilities() if manager.machine_runtime else {}
        )
        applied_migrations: list[str] | None = None
        if include_applied_migrations:
            applied_migrations = []
            if _portable_active(manager, workspace_id):
                runtime = _require_portable_runtime(manager)
                applied_migrations = sorted(await runtime.protect_migration_sources(
                    state, files, resume=False,
                ))
    return WorkspaceAgentBootstrapResponse(
        files=files,
        seeded_from_project=False,
        generation_run_id=generation_run_id,
        fencing_epoch=fencing_epoch,
        workspace_revision=workspace_revision,
        capabilities=capabilities,
        applied_migrations=applied_migrations,
    )


@router.post(
    "/workspaces/{workspace_id}/agent/bootstrap",
    response_model=WorkspaceAgentBootstrapResponse,
    response_model_exclude_defaults=True,
    response_model_exclude_none=True,
)
async def bootstrap_workspace_agent(
    workspace_id: UUID,
    request: WorkspaceAgentBootstrapRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentBootstrapResponse:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        generation_run_id, fencing_epoch = _require_generation_lease_match(
            state,
            generation_run_id=request.generation_run_id,
            fencing_epoch=request.fencing_epoch,
        )
        files, seeded_from_project = await _ensure_seed_workspace_files(
            manager,
            state,
            volume_name,
        )
        workspace_revision = _workspace_revision(files)
        capabilities = (
            manager.machine_runtime.capabilities() if manager.machine_runtime else {}
        )
    return WorkspaceAgentBootstrapResponse(
        files=files,
        seeded_from_project=seeded_from_project,
        generation_run_id=generation_run_id,
        fencing_epoch=fencing_epoch,
        workspace_revision=workspace_revision,
        capabilities=capabilities,
    )


def _require_no_generation_lease(state: CellWorkspaceState) -> None:
    """Owner draft actions run only while no generation owns the workspace.

    The agent endpoints require the opposite (an active lease): a generation is
    the only writer while it runs. Saving or discarding the owner's unsaved edits
    happens between generations, so the guard is inverted, not bypassed.
    """
    if state.bundle_state != "resources_ready":
        raise OrchestratorError(
            code="conflict",
            message="workspace resources are not ready",
            status_code=409,
        )
    if state.active_generation_run_id is not None:
        raise OrchestratorError(
            code="conflict",
            message="workspace generation lease is active",
            status_code=409,
            details={"generation_run_id": str(state.active_generation_run_id)},
        )


@router.get(
    "/workspaces/{workspace_id}/draft/files",
    response_model=WorkspaceDraftFilesResponse,
)
async def read_workspace_draft_files(
    workspace_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftFilesResponse:
    """The draft exactly as the owner sees it — for «сохранить правки как версию»."""
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_no_generation_lease(state)
        files = await _read_agent_workspace_files(manager, volume_name)
    return WorkspaceDraftFilesResponse(
        files=files,
        workspace_revision=_workspace_revision(files),
    )


@router.post(
    "/workspaces/{workspace_id}/draft/reset",
    response_model=WorkspaceAgentWriteResponse,
    response_model_exclude_none=True,
)
async def reset_workspace_draft(
    workspace_id: UUID,
    request: WorkspaceDraftResetRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentWriteResponse:
    """Rewrite the draft to the files the caller supplies — «отбросить правки».

    Same patch semantics and budgets as the agent write, same stale-revision
    conflict, but guarded by the ABSENCE of a generation lease: the owner is
    the only writer between generations.
    """
    verify_internal_token(x_internal_token)
    writes = _normalize_agent_write_files(request.files)
    deletes = _normalize_agent_delete_paths(request.deletes, writes)
    _require_agent_patch_budget(writes, deletes)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_no_generation_lease(state)
        current_files = await _read_agent_workspace_files(manager, volume_name)
        current_revision = _workspace_revision(current_files)
        desired_files = _apply_agent_workspace_patch(current_files, writes, deletes)
        _require_agent_workspace_budget(desired_files)
        desired_revision = _workspace_revision(desired_files)
        if current_revision != request.expected_revision:
            if current_revision == desired_revision:
                return WorkspaceAgentWriteResponse(
                    written=0,
                    deleted=0,
                    workspace_revision=current_revision,
                )
            _raise_agent_stale_conflict(
                expected_revision=request.expected_revision,
                current_revision=current_revision,
            )
        writes_to_apply = {
            path: content.encode("utf-8")
            for path, content in writes.items()
            if current_files.get(path) != content
        }
        deletes_to_apply = tuple(
            path for path in deletes if path in current_files and path not in writes
        )
        await _prepare_portable_write(manager, state, desired_files)
        if deletes_to_apply:
            await source_volume_call(manager, volume_name, "delete_volume_paths", deletes_to_apply)
        if writes_to_apply:
            await source_volume_call(manager, volume_name, "write_volume_files", writes_to_apply)
        updated_files = await _read_agent_workspace_files(manager, volume_name)
        return WorkspaceAgentWriteResponse(
            written=len(writes_to_apply),
            deleted=len(deletes_to_apply),
            workspace_revision=_workspace_revision(updated_files),
        )


@router.post(
    "/workspaces/{workspace_id}/agent/write-files",
    response_model=WorkspaceAgentWriteResponse,
    response_model_exclude_none=True,
)
async def write_workspace_agent_files(
    workspace_id: UUID,
    request: WorkspaceAgentWriteRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentWriteResponse:
    verify_internal_token(x_internal_token)
    writes = _normalize_agent_write_files(request.files)
    deletes = _normalize_agent_delete_paths(request.deletes, writes)
    _require_agent_patch_budget(writes, deletes)
    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    try:
        async with manager.operation_lock.hold(workspace_id):
            return await _write_agent_files_locked(manager, workspace_id, request, writes, deletes)
    except (CellResourceError, ValueError) as exc:
        raise OrchestratorError(
            code="conflict", message="source operation is unresolved or conflicts", status_code=409,
        ) from exc


async def _write_agent_files_locked(
    manager: DockerCellResourceManager, workspace_id: UUID, request: WorkspaceAgentWriteRequest,
    writes: dict[str, str], deletes: tuple[str, ...],
) -> WorkspaceAgentWriteResponse:
    from yleum_orchestrator.services.source_write_journal import (
        SourceWriteJournal,
        SourceWriteRecord,
        request_digest,
        source_write_scope,
    )

    state, volume_name = await _workspace_volume_identity(manager, workspace_id, source_status=True)
    _require_generation_lease_match(
        state, generation_run_id=request.generation_run_id, fencing_epoch=request.fencing_epoch,
    )
    journal = SourceWriteJournal(manager.state_store.root, workspace_id)
    intent = None
    if request.operation_id is not None:
        assert state.project_id is not None and state.owner_id is not None
        intent = SourceWriteRecord(
            operation_id=request.operation_id, workspace_id=workspace_id,
            project_id=state.project_id, owner_id=state.owner_id,
            generation_run_id=request.generation_run_id, fencing_epoch=request.fencing_epoch,
            physical_volume=volume_name, before_revision=request.expected_revision,
            physical_volume_identity=await source_volume_call(
                manager, volume_name, "source_volume_identity",
            ),
            request_sha256=request_digest(
                workspace_id=workspace_id, generation_run_id=request.generation_run_id,
                fencing_epoch=request.fencing_epoch, expected_revision=request.expected_revision,
                files=writes, deletes=deletes,
            ),
        )
        if journal.load(request.operation_id) is not None:
            prior = journal.start(intent)  # Existing pending NEVER enters the mutator.
            assert prior.receipt is not None
            return WorkspaceAgentWriteResponse(
                written=prior.receipt.written, deleted=prior.receipt.deleted,
                workspace_revision=prior.receipt.after_revision, receipt=prior.receipt,
            )
    journal.require_clear()
    current_files = await _read_agent_workspace_files(manager, volume_name)
    current_revision = _workspace_revision(current_files)
    desired_files = _apply_agent_workspace_patch(current_files, writes, deletes)
    _require_agent_workspace_budget(desired_files)
    desired_revision = _workspace_revision(desired_files)
    if current_revision != request.expected_revision:
        if intent is None and current_revision == desired_revision:
            return WorkspaceAgentWriteResponse(
                written=0, deleted=0, workspace_revision=current_revision,
            )
        _raise_agent_stale_conflict(
            expected_revision=request.expected_revision, current_revision=current_revision,
        )
    writes_to_apply = {path: content.encode("utf-8") for path, content in writes.items()
                       if current_files.get(path) != content}
    deletes_to_apply = tuple(
        path for path in deletes if path in current_files and path not in writes
    )

    async def apply() -> str:
        await _prepare_portable_write(manager, state, desired_files)
        if deletes_to_apply:
            await source_volume_call(manager, volume_name, "delete_volume_paths", deletes_to_apply)
        if writes_to_apply:
            await source_volume_call(manager, volume_name, "write_volume_files", writes_to_apply)
        updated_files = await _read_agent_workspace_files(manager, volume_name)
        revision = _workspace_revision(updated_files)
        if intent is not None:
            current, current_volume = await _workspace_volume_identity(
                manager, workspace_id, source_status=True,
            )
            if (current.project_id, current.owner_id, current_volume) != (
                state.project_id, state.owner_id, volume_name,
            ):
                raise CellIndeterminateOperation("source physical identity changed")
            _require_generation_lease_match(
                current, generation_run_id=request.generation_run_id,
                fencing_epoch=request.fencing_epoch,
            )
            if revision != desired_revision:
                raise CellIndeterminateOperation("source mutation postcondition failed")
            if (
                await source_volume_call(manager, volume_name, "source_volume_identity")
                != intent.physical_volume_identity
            ):
                raise CellIndeterminateOperation("source volume incarnation changed")
        return revision

    receipt = None
    if intent is None:
        revision = await apply()
    else:
        journal.start(intent)  # Durably BEFORE preparation, deletion or file helpers.
        with source_write_scope(journal, intent.operation_id):
            revision = await apply()
        terminal = journal.finish(
            intent, after=revision, written=len(writes_to_apply), deleted=len(deletes_to_apply),
        )
        receipt = terminal.receipt
    return WorkspaceAgentWriteResponse(
        written=len(writes_to_apply), deleted=len(deletes_to_apply),
        workspace_revision=revision, receipt=receipt,
    )


@router.get(
    "/workspaces/{workspace_id}/agent/write-operations/{operation_id}",
    response_model=WorkspaceAgentWriteStatusResponse,
)
async def get_workspace_agent_write_operation(
    workspace_id: UUID, operation_id: UUID, generation_run_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentWriteStatusResponse:
    verify_internal_token(x_internal_token)
    from yleum_orchestrator.services.source_write_journal import SourceWriteJournal

    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    try:
        state, volume_name = await _workspace_volume_identity(
            manager, workspace_id, source_status=True,
        )
        record = SourceWriteJournal(manager.state_store.root, workspace_id).load(operation_id)
        if (record is None or record.generation_run_id != generation_run_id
                or state.active_generation_run_id not in (None, generation_run_id)
                or (record.project_id, record.owner_id, record.physical_volume)
                != (state.project_id, state.owner_id, volume_name)):
            raise CellIndeterminateOperation("source operation ownership mismatch")
        if (
            await source_volume_call(manager, volume_name, "source_volume_identity")
            != record.physical_volume_identity
        ):
            raise CellIndeterminateOperation("source operation physical incarnation changed")
        return WorkspaceAgentWriteStatusResponse(
            operation_id=operation_id,
            state="terminal" if record.receipt is not None else "pending",
            receipt=record.receipt,
        )
    except (CellResourceError, ValueError) as exc:
        raise OrchestratorError(
            code="conflict", message="source operation is unknown or conflicts", status_code=409,
        ) from exc


@router.post(
    "/workspaces/{workspace_id}/agent/exec",
    response_model=WorkspaceAgentExecResponse | WorkspaceAgentTrackedExecResponse,
)
async def exec_workspace_agent_command(
    workspace_id: UUID,
    request: WorkspaceAgentExecRequest,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentExecResponse | WorkspaceAgentTrackedExecResponse:
    verify_internal_token(x_internal_token)
    low = request.cmd.strip()
    if not low:
        raise OrchestratorError(
            code="validation_failed",
            message="empty cmd",
            status_code=400,
        )
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    from yleum_orchestrator.services.command_receipts import CommandJournal

    received_at = time.monotonic()
    try:
        async with manager.operation_lock.hold(workspace_id):
            started_at = received_at if request.task_role is None else time.monotonic()
            with command_reader_dispatch_wait(
                request.task_role,
                remaining=machine_remaining_seconds,
                deadline=started_at + request.timeout_seconds,
            ):
                if request.track_receipt:
                    return await _tracked_agent_command_locked(
                        manager, workspace_id, request, response,
                    )
                journal = CommandJournal(manager.state_store.root, workspace_id)
                if journal.load(request.operation_id):
                    raise CellIndeterminateOperation("tracked command cannot downgrade to legacy")
                return await _execute_agent_command_locked(manager, workspace_id, request, response)
    except (CellResourceError, ValueError) as exc:
        raise OrchestratorError(
            code="conflict", message="command is unresolved or conflicts", status_code=409,
        ) from exc


_SHELL_DISPATCH_HEADER = "X-Yleum-Shell-Dispatch"


def _report_shell_dispatch(
    transport: Response, task_role: str | None, result: DockerCommandResult,
) -> None:
    # Keep dispatch evidence outside the persisted response and its receipt digest.
    if task_role is None:
        if result.start_timed_out:
            transport.headers[_SHELL_DISPATCH_HEADER] = "start_timeout"
        elif not result.timed_out:
            transport.headers[_SHELL_DISPATCH_HEADER] = "exited"


async def _execute_agent_command_locked(
    manager: DockerCellResourceManager, workspace_id: UUID, request: WorkspaceAgentExecRequest,
    transport: Response,
) -> WorkspaceAgentExecResponse:
    """Existing executor; caller owns the workspace lock and optional tracked intent."""
    low = request.cmd.strip()
    state, volume_name = await _workspace_volume_identity(manager, workspace_id)
    _require_generation_lease_match(
        state,
        generation_run_id=request.generation_run_id,
        fencing_epoch=request.fencing_epoch,
    )
    current_files = await _read_agent_workspace_files(manager, volume_name)
    current_revision = _workspace_revision(current_files)
    if current_revision != request.expected_revision:
        _raise_agent_stale_conflict(
            expected_revision=request.expected_revision,
            current_revision=current_revision,
        )
    manifest = await _prepare_portable_write(manager, state, current_files)
    if manifest is not None:
        if manager.machine_runtime is None:
            raise OrchestratorError(
                code="docker_unavailable",
                message="portable machine provider is unavailable",
                status_code=503,
            )
        try:
            machine, backend = manager.machine_runtime.parts(state)
            _configure_machine_cache_identity(backend, current_files, manifest)
            request_digest = manager.machine_runtime._request_digest(manifest, request)
            await machine.ensure(
                manifest,
                LifecycleMutation(
                    request.operation_id,
                    request.fencing_epoch,
                    request_digest,
                ),
            )
            before_environment = (
                await machine_effect(backend.environment_identity)
                if request.task_role in {"full_build", "restore_runtime"} else None
            )
            before_identity = _workspace_identity_digest(
                current_files,
                manifest=manifest,
                environment_digest=(before_environment.digest if before_environment is not None
                                    else await machine_effect(backend.environment_digest)),
            )
            if request.track_receipt:
                from yleum_orchestrator.services.command_receipts import CommandJournal

                tracked = CommandJournal(manager.state_store.root, workspace_id).load(
                    request.operation_id,
                )
                if tracked is None:
                    raise CellIndeterminateOperation("command dispatch intent missing")
                await _verify_command_binding(manager, tracked.binding, request.fencing_epoch)
            result = await manager.machine_runtime.guarded_execute(state, manifest, request)
        except (CellResourceError, ValueError) as exc:
            raise OrchestratorError(
                code="container_failure", message=str(exc), status_code=409
            ) from exc
        updated_files = await _read_agent_workspace_files(manager, volume_name)
        after_environment = None
        status = await machine.request_status(
            operation_id=request.operation_id,
            fencing_epoch=request.fencing_epoch,
        )
        if status.transport_response is not None:
            return WorkspaceAgentExecResponse.model_validate(status.transport_response)
        if request.task_role == "restore_runtime" and (
            result.exit_code != 0 or result.timed_out
        ):
            # Failed restoration deliberately stops its product. Never exec
            # it to inventory packages or replace the durable failure with
            # a transport500. Mark the environment as unavailable/changed,
            # rather than certifying the earlier inventory as still current.
            environment_digest = hashlib.sha256(
                (
                    "failed-restoration-environment-unavailable:" + str(request.operation_id)
                ).encode()
            ).hexdigest()
        elif request.task_role in {"full_build", "restore_runtime"}:
            after_environment = await machine_effect(backend.environment_identity)
            environment_digest = after_environment.digest
        else:
            environment_digest = await machine_effect(backend.environment_digest)
        after_identity = _workspace_identity_digest(
            updated_files,
            manifest=manifest,
            environment_digest=environment_digest,
        )
        compiled_receipt = (
            manager.machine_runtime.compilation_receipt(state, request.operation_id)
            if request.task_role in {"full_build", "restore_runtime"}
            and result.exit_code == 0 and not result.timed_out else None
        )
        if (request.task_role == "restore_runtime" and compiled_receipt is not None
                and result.exit_code == 0 and not result.timed_out
                and before_environment is not None and after_environment is not None):
            transition = before_environment.restoration_transition(after_environment)
            if transition is not None:
                compiled_receipt = {**compiled_receipt, "environment_transition": transition}
        migration_receipt = (
            manager.machine_runtime.migration_receipt(state, request.operation_id)
            if (request.task_role in {"full_build", "restore_runtime"}
                or (request.task_role == "bootstrap" and manifest.app_config_protocol == 1))
            and result.exit_code == 0 and not result.timed_out else None
        )
        if request.task_role == "bootstrap" and isinstance(migration_receipt, dict):
            core = migration_receipt.get("platform_core_bootstrap")
            if isinstance(core, dict):
                migration_receipt = {**migration_receipt, "platform_core_bootstrap": {
                    **core, "schema_data_digest": after_identity.schema_data_digest,
                }}
        if (request.task_role == "full_build" and compiled_receipt is not None
                and migration_receipt is not None and result.exit_code == 0 and not result.timed_out
                and before_environment is not None and after_environment is not None):
            transition = before_environment.full_build_transition(
                after_environment,
                binding={
                    "workspace_id": str(workspace_id), "project_id": str(state.project_id),
                    "owner_id": str(state.owner_id),
                    "generation_run_id": str(request.generation_run_id),
                    "fencing_epoch": request.fencing_epoch,
                    "operation_id": str(request.operation_id),
                    "source_revision": before_identity.workspace_revision,
                    "manifest_digest": before_identity.cell_manifest_digest,
                },
                compilation=compiled_receipt, migration=migration_receipt,
            )
            if transition is not None:
                compiled_receipt = {**compiled_receipt, "full_build_startup_transition": transition}
        response = WorkspaceAgentExecResponse(
            ok=result.exit_code == 0 and not result.timed_out,
            exit_code=result.exit_code,
            detail=_bounded_exec_output(result.output, max_chars=_MAX_AGENT_EXEC_OUTPUT),
            timed_out=result.timed_out,
            workspace_revision=_workspace_revision(updated_files),
            operation_id=request.operation_id,
            before_identity=before_identity,
            after_identity=after_identity,
            environment_mutated=before_identity != after_identity,
            compiled_asset_receipt=compiled_receipt,
            project_migration_receipt=migration_receipt,
            product_test_deferred=result.product_test_deferred,
        )
        await machine.store_transport_response(
            operation_id=request.operation_id,
            fencing_epoch=request.fencing_epoch,
            response=response.model_dump(mode="json"),
        )
        _report_shell_dispatch(transport, request.task_role, result)
        return response
    legacy_identity = _workspace_identity_digest(
        current_files,
        manifest=None,
        environment_digest=_digest_json({"legacy_image": _PROJECT_CELL_EXEC_IMAGE}),
    )
    rejection = None
    if any(bad in low for bad in _EXEC_DENY):
        rejection = "command blocked by safety denylist"
    elif _command_exposes_environment(low):
        rejection = "command blocked: environment and secret enumeration is not allowed"
    if rejection is not None:
        if request.task_role is None:
            transport.headers[_SHELL_DISPATCH_HEADER] = "rejected"
        return WorkspaceAgentExecResponse(
            ok=False,
            exit_code=126,
            detail=rejection,
            workspace_revision=current_revision,
            operation_id=request.operation_id,
            before_identity=legacy_identity,
            after_identity=legacy_identity,
            environment_mutated=False,
        )
    exec_spec = _workspace_exec_spec(state, state_path=manager.profile.state_path)
    names = exec_spec.resource_names
    credentials = manager.credential_store.load_or_create(workspace_id)
    had_draft_runtime = await manager.inspect_draft_runtime(workspace_id) is not None
    restore_failure: CellResourceError | OrchestratorError | None = None
    try:
        if had_draft_runtime:
            await manager.docker.remove_container(names.draft_container_name())
        try:
            result = await manager.docker.run_workspace_command(
                workspace_volume_name=volume_name,
                agent_home_volume_name=names.agent_home_volume,
                labels=identity_labels(exec_spec.spec, "agent-exec"),
                image=_PROJECT_CELL_EXEC_IMAGE,
                command=low,
                internal_network_name=names.internal_network,
                egress_network_name=names.egress_network,
                environment=_workspace_agent_exec_env(
                    postgres_container=names.postgres_container,
                    redis_container=names.redis_container,
                    postgres_password=credentials.postgres_password,
                ),
                timeout_seconds=request.timeout_seconds,
            )
        finally:
            if had_draft_runtime:
                try:
                    await manager.ensure_draft_runtime(workspace_id)
                    await _publish_draft_preview(manager, workspace_id)
                except (CellResourceError, OrchestratorError) as exc:
                    restore_failure = exc
    except CellResourceError as exc:
        raise OrchestratorError(
            code="container_failure",
            message=str(exc),
            status_code=500,
        ) from exc
    updated_files = await _read_agent_workspace_files(manager, volume_name)
    detail = _bounded_exec_output(result.output, max_chars=_MAX_AGENT_EXEC_OUTPUT)
    ok = result.exit_code == 0 and result.timed_out is False
    if restore_failure is not None:
        ok = False
        restart_detail = _bounded_redacted_text(str(restore_failure))
        detail = (
            (f"{detail}\n\n" if detail else "")
            + "Command effects were saved, but the draft runtime restart failed: "
            + restart_detail
        )
    _report_shell_dispatch(transport, request.task_role, result)
    return WorkspaceAgentExecResponse(
        ok=ok,
        exit_code=result.exit_code,
        detail=detail or ("ok" if ok else "non-zero exit"),
        timed_out=result.timed_out,
        workspace_revision=_workspace_revision(updated_files),
        operation_id=request.operation_id,
        before_identity=legacy_identity,
        after_identity=_workspace_identity_digest(
            updated_files,
            manifest=None,
            environment_digest=legacy_identity.environment_digest,
        ),
        environment_mutated=_workspace_revision(updated_files) != current_revision,
    )


async def _verify_command_binding(
    manager: DockerCellResourceManager,
    binding: WorkspaceAgentCommandBinding,
    current_fence: int,
    *,
    after_revision: str | None = None,
) -> None:
    state, volume = await _workspace_volume_identity(
        manager, binding.workspace_id, source_status=True
    )
    _require_generation_lease_match(
        state,
        generation_run_id=binding.generation_run_id,
        fencing_epoch=current_fence,
    )
    if (state.project_id, state.owner_id, volume) != (
        binding.project_id,
        binding.owner_id,
        binding.physical_volume,
    ):
        raise CellIndeterminateOperation("command ownership changed")
    if (
        await source_volume_call(manager, volume, "source_volume_identity")
        != binding.physical_volume_identity
    ):
        raise CellIndeterminateOperation("command physical incarnation changed")
    if after_revision is not None:
        files = await _read_agent_workspace_files(manager, volume)
        if _workspace_revision(files) != after_revision:
            raise CellIndeterminateOperation("command source poststate changed")
    # Recheck after physical awaits; the original dispatch fence never authorizes a new cycle.
    _current, current_volume = await _workspace_volume_identity(
        manager, binding.workspace_id, source_status=True,
    )
    if current_volume != volume or await source_volume_call(
        manager, current_volume, "source_volume_identity",
    ) != binding.physical_volume_identity:
        raise CellIndeterminateOperation("command incarnation changed during proof")
    latest = manager.state_store.load(binding.workspace_id)
    if latest is None or (latest.project_id, latest.owner_id) != (
        binding.project_id,
        binding.owner_id,
    ):
        raise CellIndeterminateOperation("command owner changed during proof")
    _require_generation_lease_match(
        latest,
        generation_run_id=binding.generation_run_id,
        fencing_epoch=current_fence,
    )


async def _tracked_agent_command_locked(
    manager: DockerCellResourceManager,
    workspace_id: UUID,
    request: WorkspaceAgentExecRequest,
    transport: Response,
) -> WorkspaceAgentTrackedExecResponse:
    from yleum_orchestrator.services.cell_state import (
        _read_plain_json_file,
        _require_regular_file_path,
    )
    from yleum_orchestrator.services.command_receipts import CommandJournal, command_request_digest
    from yleum_orchestrator.services.machine_identity import machine_identity_root
    from yleum_orchestrator.services.source_write_journal import SourceWriteJournal

    state, volume = await _workspace_volume_identity(manager, workspace_id, source_status=True)
    _require_generation_lease_match(
        state,
        generation_run_id=request.generation_run_id,
        fencing_epoch=request.fencing_epoch,
    )
    journal = CommandJournal(manager.state_store.root, workspace_id)
    existing = journal.load(request.operation_id)
    digest = command_request_digest(workspace_id, request)
    if existing is not None:
        if existing.binding.request_sha256 != digest or existing.receipt is None:
            raise CellIndeterminateOperation("command already submitted or changed")
        journal.require_clear()
        await _verify_command_binding(
            manager,
            existing.binding,
            request.fencing_epoch,
            after_revision=existing.receipt.after_revision,
        )
        assert existing.response is not None
        return WorkspaceAgentTrackedExecResponse(
            **existing.response.model_dump(),
            command_receipt=existing.receipt,
        )
    SourceWriteJournal(manager.state_store.root, workspace_id).require_clear()
    files = await _read_agent_workspace_files(manager, volume)
    if _workspace_revision(files) != request.expected_revision:
        raise CellIndeterminateOperation("command source prestate changed")
    if (
        manager.machine_runtime is None
        or _machine_manifest(
            files,
            manager=manager,
            workspace_id=workspace_id,
        )
        is None
    ):
        raise CellIndeterminateOperation("tracked command requires a portable runtime manifest")
    machine_path = machine_identity_root(manager.state_store.root, workspace_id) / "machine.json"
    if _require_regular_file_path(machine_path, missing_ok=True) is not None:
        machine_state = _read_plain_json_file(machine_path)
        if str(request.operation_id) in machine_state.get("operations", {}):
            raise CellIndeterminateOperation("legacy command cannot acquire prospective authority")
    assert state.project_id is not None and state.owner_id is not None
    binding = WorkspaceAgentCommandBinding(
        operation_id=request.operation_id,
        workspace_id=workspace_id,
        project_id=state.project_id,
        owner_id=state.owner_id,
        generation_run_id=request.generation_run_id,
        dispatch_fencing_epoch=request.fencing_epoch,
        request_sha256=digest,
        physical_volume=volume,
        physical_volume_identity=await source_volume_call(
            manager, volume, "source_volume_identity"
        ),
        before_revision=request.expected_revision,
    )
    journal.start(binding)  # Strict durable intent BEFORE preparation/ensure/command effects.
    with journal.executing(binding):
        response = await _execute_agent_command_locked(manager, workspace_id, request, transport)
        await _verify_command_binding(
            manager, binding, request.fencing_epoch, after_revision=response.workspace_revision
        )
    terminal = journal.finish(binding, response)
    assert terminal.receipt is not None
    return WorkspaceAgentTrackedExecResponse(
        **response.model_dump(), command_receipt=terminal.receipt
    )


@router.get(
    "/workspaces/{workspace_id}/agent/command-operations/{operation_id}",
    response_model=WorkspaceAgentCommandStatusResponse,
)
async def get_workspace_agent_command_operation(
    workspace_id: UUID,
    operation_id: UUID,
    generation_run_id: UUID,
    fencing_epoch: int,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentCommandStatusResponse:
    verify_internal_token(x_internal_token)
    from yleum_orchestrator.services.command_receipts import CommandJournal

    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    try:
        async with manager.operation_lock.hold(workspace_id):
            state, _volume = await _workspace_volume_identity(
                manager, workspace_id, source_status=True
            )
            _require_generation_lease_match(
                state,
                generation_run_id=generation_run_id,
                fencing_epoch=fencing_epoch,
            )
            journal = CommandJournal(manager.state_store.root, workspace_id)
            record = journal.load(operation_id)
            if record is None:
                return WorkspaceAgentCommandStatusResponse(
                    operation_id=operation_id, state="unknown"
                )
            if record.binding.generation_run_id != generation_run_id:
                raise CellIndeterminateOperation("command run mismatch")
            if record.receipt is not None:
                journal.require_clear()
            await _verify_command_binding(
                manager,
                record.binding,
                fencing_epoch,
                after_revision=record.receipt.after_revision if record.receipt else None,
            )
            return WorkspaceAgentCommandStatusResponse(
                operation_id=operation_id,
                state="terminal" if record.receipt else "pending",
                receipt=record.receipt,
                terminal_response=record.response,
            )
    except (CellResourceError, ValueError) as exc:
        raise OrchestratorError(
            code="conflict",
            message="command status is unresolved or conflicts",
            status_code=409,
        ) from exc


@router.get(
    "/workspaces/{workspace_id}/agent/identity",
    response_model=WorkspaceIdentityDigest,
)
async def get_workspace_agent_identity(
    workspace_id: UUID,
    generation_run_id: UUID,
    fencing_epoch: int,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceIdentityDigest:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state,
            generation_run_id=generation_run_id,
            fencing_epoch=fencing_epoch,
        )
        files = await _read_agent_workspace_files(manager, volume_name)
        manifest = _machine_manifest(files, manager=manager, workspace_id=workspace_id)
        if manifest is None or manager.machine_runtime is None:
            raise OrchestratorError(
                code="conflict",
                message="portable machine manifest is unavailable",
                status_code=409,
            )
        _machine, backend = manager.machine_runtime.parts(state)
        try:
            require_prepare_identity_clear(
                manager.state_store.root, state, _workspace_revision(files),
                manifest.digest(), volume_name,
            )
            environment = await machine_effect(backend.environment_digest)
            await _prepare_portable_write(manager, state, files, resume_migration_sources=False)
        except MachineInventoryUnavailable as error:
            raise OrchestratorError(
                code="container_not_running",
                message="machine environment inventory is unavailable",
                status_code=409, details={
                    "reason": error.reason, "workspace_revision": _workspace_revision(files),
                    "manifest_digest": manifest.digest(),
                },
            ) from error
        return _workspace_identity_digest(
            files,
            manifest=manifest,
            environment_digest=environment,
        )


@router.get(
    "/workspaces/{workspace_id}/agent/environment/recovery-proof",
    response_model=RecoveryEnvironmentProof,
)
async def get_workspace_agent_environment_recovery_proof(
    workspace_id: UUID,
    generation_run_id: UUID,
    fencing_epoch: int,
    release_operation_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> RecoveryEnvironmentProof:
    """Read controller evidence for one completed release and its immediate successor."""
    from yleum_orchestrator.services.project_migrations import adaptation_database

    verify_internal_token(x_internal_token)
    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    async with manager.operation_lock.hold(workspace_id):
        state, volume = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state, generation_run_id=generation_run_id, fencing_epoch=fencing_epoch,
        )
        try:
            runtime = manager.machine_runtime
            if runtime is None or not runtime.exists(workspace_id):
                raise RecoveryEnvironmentUnproved("portable generation is unavailable")
            machine, backend = runtime.parts(state)
            if adaptation_database(state, machine.state()) or backend.workspace_volume != volume:
                raise RecoveryEnvironmentUnproved("ordinary generation volume is unavailable")
            volume_identity = await source_volume_call(manager, volume, "source_volume_identity")
            files = await _read_agent_workspace_files(manager, volume)
            manifest = _machine_manifest(files, manager=manager, workspace_id=workspace_id)
            if manifest is None:
                raise RecoveryEnvironmentUnproved("release manifest is unavailable")
            revision = _workspace_revision(files)
            manifest_digest = manifest.digest()
            release = verify_release(
                runtime.root, state, generation_run_id, fencing_epoch, release_operation_id,
                source=revision, manifest=manifest_digest, volume=volume,
                volume_identity=volume_identity,
            )
            require_prepare_identity_clear(
                manager.state_store.root, state, revision, manifest_digest, volume,
            )
            metadata = backend._metadata()
            reference = MachineEnvironmentRef.model_validate(metadata.get("environment_ref"))
            if (
                metadata.get("restored_image") != reference.image_id
                or metadata.get("environment_revision") != revision
                or reference.base_image != backend.base_image
                or metadata.get("restore_in_progress") or metadata.get("restore_target")
                or metadata.get("pending_image")
            ):
                raise RecoveryEnvironmentUnproved("release environment artifact changed")
            current = await machine_effect(
                running_environment, backend, fencing_epoch,
                previous_image_id=release.previous_image_id,
            )
            proof = finish_proof(runtime.root, state, release, reference, current, fencing_epoch)
            store = MachineEnvironmentStore(
                runtime.root / "artifacts", workspace_id, backend, max_bytes=backend.disk_bytes,
            )
            await machine_effect(store.validate, reference, manifest_digest=manifest_digest)
            final_volume = await source_volume_call(manager, volume, "source_volume_identity")
            final_source = _workspace_revision(await _read_agent_workspace_files(manager, volume))
            if (
                (final_volume, final_source) != (volume_identity, revision)
                or await machine_effect(backend.startup_incarnation) != current.identity.incarnation
            ):
                raise RecoveryEnvironmentUnproved("recovery identity changed during verification")
            return proof
        except (RecoveryEnvironmentUnproved, EnvironmentIntegrityError, ValueError) as error:
            raise OrchestratorError(
                code="conflict", message="generation recovery environment is unproved",
                status_code=409, details={"reason": "recovery_environment_unproved"},
            ) from error
        except (CellResourceError, OSError) as error:
            raise OrchestratorError(
                code="container_not_running", message="cycle recovery inventory is unavailable",
                status_code=409, details={"reason": "recovery_environment_unavailable"},
            ) from error


@router.post("/workspaces/{workspace_id}/agent/environment/prepare")
async def prepare_workspace_agent_environment(
    workspace_id: UUID, request: WorkspaceAgentPrepareRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Explicit lifecycle effect; GET identity never authorizes a container start."""
    verify_internal_token(x_internal_token)
    return await prepare_bound_workspace_environment(workspace_id, request)


async def prepare_bound_workspace_environment(
    workspace_id: UUID, request: WorkspaceAgentPrepareRequest,
) -> dict[str, Any]:
    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    async with manager.operation_lock.hold(workspace_id):
        state, volume = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state, generation_run_id=request.generation_run_id,
            fencing_epoch=request.fencing_epoch,
        )
        if (state.project_id, state.owner_id) != (request.project_id, request.owner_id):
            raise OrchestratorError(
                code="conflict", message="startup owner changed", status_code=409,
            )
        files = await _read_agent_workspace_files(manager, volume)
        manifest = _machine_manifest(files, manager=manager, workspace_id=workspace_id)
        if (_workspace_revision(files) != request.expected_revision or manifest is None
                or manifest.digest() != request.manifest_digest):
            raise OrchestratorError(
                code="conflict", message="startup source changed", status_code=409,
            )
        runtime = _require_portable_runtime(manager)
        try:
            admission = require_startup_admission(
                state, request.generation_run_id, request.fencing_epoch,
            )
            binding = PrepareBinding(
                workspace_id=workspace_id, project_id=request.project_id, owner_id=request.owner_id,
                generation_run_id=request.generation_run_id, fencing_epoch=request.fencing_epoch,
                admission_operation_id=admission.operation_id,
                admission_request_sha256=admission.request_digest,
                physical_volume=volume, physical_volume_identity=await source_volume_call(
                    manager, volume, "source_volume_identity",
                ),
                workspace_revision=request.expected_revision,
                manifest_digest=request.manifest_digest,
            )
            guard = WorkspaceAgentCommandBinding(
                operation_id=binding.operation_id, workspace_id=workspace_id,
                project_id=request.project_id, owner_id=request.owner_id,
                generation_run_id=request.generation_run_id,
                dispatch_fencing_epoch=request.fencing_epoch, request_sha256=binding.digest(),
                physical_volume=volume, physical_volume_identity=binding.physical_volume_identity,
                before_revision=request.expected_revision,
            )

            async def verify_current() -> None:
                await _verify_command_binding(
                    manager, guard, request.fencing_epoch, after_revision=request.expected_revision,
                )

            incarnation, environment = await runtime.prepare_environment(
                state, manifest, binding, verify_current, files=files,
            )
        except CellResourceError as error:
            raise OrchestratorError(
                code="conflict", message="startup preparation requires environment recovery",
                status_code=409, details={"reason": "recovery_required"},
            ) from error
        return {
            "operation_id": str(binding.operation_id), "binding_sha256": binding.digest(),
            "startup_incarnation": incarnation,
            "identity": _workspace_identity_digest(
                files, manifest=manifest, environment_digest=environment,
            ).model_dump(mode="json"),
        }


@router.get(
    "/workspaces/{workspace_id}/agent/operations/{operation_id}",
    response_model=WorkspaceAgentOperationStatusResponse,
)
async def get_workspace_agent_operation(
    workspace_id: UUID,
    operation_id: UUID,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceAgentOperationStatusResponse:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    # The controller replaces the journal atomically while the command holds
    # the workspace lock. Status polling must be able to observe pending work.
    state, _volume_name = await _workspace_volume_identity(
        manager, workspace_id, read_command_status=True,
    )
    if manager.machine_runtime is None:
        raise OrchestratorError(
            code="docker_unavailable",
            message="portable machine provider is unavailable",
            status_code=503,
        )
    machine, _backend = manager.machine_runtime.parts(state)
    try:
        status = await machine.inspect_request_status(operation_id=operation_id)
    except CellFenceRejected as exc:
        raise OrchestratorError(
            code="conflict",
            message=str(exc),
            status_code=409,
        ) from exc
    if status.state != "running" or status.transport_response is not None:
        # A machine result can precede the tracked command's strict receipt.
        try:
            require_source_writes_clear(manager.state_store.root, workspace_id)
        except CellIndeterminateOperation as exc:
            raise OrchestratorError(
                code="conflict",
                message="command status is awaiting journal confirmation",
                status_code=409,
            ) from exc
    return WorkspaceAgentOperationStatusResponse(
        operation_id=operation_id,
        state=status.state,
        phase=status.phase,
        started_at=status.started_at,
        deadline_at=status.deadline_at,
        heartbeat_at=status.heartbeat_at,
        log_bytes=status.log_bytes,
        terminal_response=(
            WorkspaceAgentExecResponse.model_validate(status.transport_response)
            if status.transport_response is not None
            else None
        ),
    )


@router.post(
    "/workspaces/{workspace_id}/draft/apply",
    response_model=WorkspaceDraftApplyResponse,
)
async def apply_workspace_draft(
    workspace_id: UUID,
    request: WorkspaceDraftApplyRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftApplyResponse:
    verify_internal_token(x_internal_token)
    writes = _normalize_agent_write_files(request.files)
    deletes = _normalize_agent_delete_paths(request.deletes, writes)
    _require_agent_patch_budget(writes, deletes)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state,
            generation_run_id=request.generation_run_id,
            fencing_epoch=request.fencing_epoch,
        )
        current_files, _seeded_from_project = await _ensure_seed_workspace_files(
            manager,
            state,
            volume_name,
        )
        current_revision = _workspace_revision(current_files)
        desired_files = _apply_agent_workspace_patch(current_files, writes, deletes)
        _require_agent_workspace_budget(desired_files)
        desired_revision = _workspace_revision(desired_files)
        if current_revision != request.expected_revision and desired_revision != current_revision:
            _raise_agent_stale_conflict(
                expected_revision=request.expected_revision,
                current_revision=current_revision,
            )
        manifest = await _prepare_portable_write(manager, state, desired_files)
        if current_revision == request.expected_revision:
            deletes_to_apply = tuple(
                path for path in deletes if path in current_files and path not in writes
            )
            writes_to_apply = {
                path: content.encode("utf-8")
                for path, content in writes.items()
                if current_files.get(path) != content
            }
            if deletes_to_apply:
                await source_volume_call(
                    manager, volume_name, "delete_volume_paths", deletes_to_apply,
                )
            if writes_to_apply:
                await source_volume_call(
                    manager, volume_name, "write_volume_files", writes_to_apply,
                )
        if manifest is not None:
            if manager.machine_runtime is None:
                raise OrchestratorError(
                    code="docker_unavailable",
                    message="portable machine provider is unavailable",
                    status_code=503,
                )
            try:
                result = await manager.machine_runtime.apply(state, manifest, request)
                preview_url = (
                    await _publish_draft_preview(manager, workspace_id)
                    if result.exit_code == 0
                    else _draft_preview_url(workspace_id)
                )
            except (CellResourceError, ValueError) as exc:
                raise OrchestratorError(
                    code="container_failure", message=str(exc), status_code=409
                ) from exc
            updated_files = await _read_agent_workspace_files(manager, volume_name)
            return WorkspaceDraftApplyResponse(
                state="draft_running" if result.exit_code == 0 else "draft_failed",
                workspace_revision=_workspace_revision(updated_files),
                preview_url=preview_url,
                package_exit_code=result.exit_code,
                package_stderr_tail=_bounded_redacted_text(result.output),
                migration_exit_code=result.exit_code,
            )
        exec_spec = _workspace_exec_spec(state, state_path=manager.profile.state_path)
        names = exec_spec.resource_names
        credentials = manager.credential_store.load_or_create(workspace_id)
        await manager.docker.remove_container(names.draft_container_name())
        try:
            migration = await manager.docker.run_workspace_command(
                workspace_volume_name=volume_name,
                agent_home_volume_name=names.agent_home_volume,
                labels=identity_labels(exec_spec.spec, "agent-exec"),
                image=_PROJECT_CELL_EXEC_IMAGE,
                command="node scripts/apply-migrations.mjs",
                internal_network_name=names.internal_network,
                egress_network_name=names.egress_network,
                environment=_workspace_agent_exec_env(
                    postgres_container=names.postgres_container,
                    redis_container=names.redis_container,
                    postgres_password=credentials.postgres_password,
                ),
                timeout_seconds=60,
            )
            if migration.exit_code == 0 and migration.timed_out is False:
                await manager.ensure_draft_runtime(workspace_id)
        except CellResourceError as exc:
            raise OrchestratorError(
                code="container_failure",
                message=str(exc),
                status_code=500,
            ) from exc
        migration_ok = migration.exit_code == 0 and migration.timed_out is False
        preview_url = (
            await _publish_draft_preview(manager, workspace_id)
            if migration_ok
            else _draft_preview_url(workspace_id)
        )
        updated_files = await _read_agent_workspace_files(manager, volume_name)
        runtime_log_tail = await _draft_runtime_log_tail(manager, workspace_id)
    return WorkspaceDraftApplyResponse(
        state="draft_running" if migration_ok else "draft_failed",
        workspace_revision=_workspace_revision(updated_files),
        preview_url=preview_url,
        migration_exit_code=migration.exit_code,
        migration_stderr_tail=_bounded_redacted_text(migration.output),
        runtime_log_tail=runtime_log_tail,
    )


@router.post(
    "/workspaces/{workspace_id}/draft/preview-session",
    response_model=WorkspaceDraftPreviewSessionResponse,
)
async def create_workspace_draft_preview_session(
    workspace_id: UUID,
    request: WorkspaceDraftPreviewSessionRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftPreviewSessionResponse:
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, _volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state,
            generation_run_id=request.generation_run_id,
            fencing_epoch=request.fencing_epoch,
        )
        return await _draft_preview_session(manager, state)


@router.post(
    "/workspaces/{workspace_id}/draft/meal-acceptance-session",
    response_model=WorkspaceMealAcceptanceSessionResponse,
)
async def create_workspace_meal_acceptance_session(
    workspace_id: UUID,
    request: WorkspaceMealAcceptanceSessionRequest,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceMealAcceptanceSessionResponse:
    """Mint short-lived synthetic actors for one controller-owned draft check."""
    verify_internal_token(x_internal_token)
    response.headers["Cache-Control"] = "no-store"
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, _volume_name = await _workspace_volume_identity(manager, workspace_id)
        _require_generation_lease_match(
            state,
            generation_run_id=request.generation_run_id,
            fencing_epoch=request.fencing_epoch,
        )
        if not isinstance(state.project_id, UUID):
            raise OrchestratorError(
                code="conflict", message="meal acceptance project identity is unavailable",
                status_code=409,
            )
        if not _portable_active(manager, workspace_id):
            raise OrchestratorError(
                code="conflict",
                message="meal acceptance requires a portable draft",
                status_code=409,
            )
        preview_url, secret = await _ready_portable_draft_preview(manager, state)
        expected_origin = f"https://{nginx_writer.dev_host(_draft_preview_slug(workspace_id))}"
        if (
            preview_url != expected_origin
            or not isinstance(secret, str)
            or len(secret) < 16
        ):
            raise OrchestratorError(
                code="container_failure", message="meal acceptance draft is unavailable",
                status_code=503,
            )
        return _meal_acceptance_session(
            workspace_id, state.project_id, request.fixture_id, preview_url, secret,
        )


def _meal_acceptance_session(
    workspace_id: UUID,
    project_id: UUID,
    fixture_id: UUID,
    preview_url: str,
    secret: str,
) -> WorkspaceMealAcceptanceSessionResponse:
    actor_scope = f"meal-acceptance:v1:{fixture_id}"
    buyer_id = "mealqa_" + uuid5(project_id, f"{actor_scope}:buyer").hex
    other_id = "mealqa_" + uuid5(project_id, f"{actor_scope}:other").hex
    expires_at = datetime.now(UTC) + _MAX_PREVIEW_BOOTSTRAP_TTL
    expires = int(expires_at.timestamp())

    def sign(actor_id: str) -> str:
        # Same id/expiresAt HMAC cookie as the private adaptation health probe.
        body = json.dumps({"id": actor_id, "expiresAt": expires}, separators=(",", ":"))
        encoded = urlsafe_b64encode(body.encode()).rstrip(b"=")
        signature = urlsafe_b64encode(hmac.digest(secret.encode(), encoded, "sha256"))
        return f"{encoded.decode('ascii')}.{signature.rstrip(b'=').decode('ascii')}"

    return WorkspaceMealAcceptanceSessionResponse(
        workspace_id=workspace_id,
        preview_url=preview_url,
        buyer_id=buyer_id,
        buyer_cookie=sign(buyer_id),
        other_id=other_id,
        other_cookie=sign(other_id),
        expires_at=expires_at.isoformat().replace("+00:00", "Z"),
    )


@router.post(
    "/workspaces/{workspace_id}/draft/owner-preview-session",
    response_model=WorkspaceDraftPreviewSessionResponse,
)
async def create_workspace_owner_preview_session(
    workspace_id: UUID,
    request: WorkspaceOwnerPreviewSessionRequest,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftPreviewSessionResponse:
    """View the retained app after release without reviving agent write access."""
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, _volume_name = await _workspace_volume_identity(manager, workspace_id)
        if state.project_id != request.project_id or state.owner_id != request.owner_id:
            raise OrchestratorError(
                code="conflict",
                message="workspace owner identity mismatch",
                status_code=409,
            )
        response.headers["Cache-Control"] = "no-store"
        return await _draft_preview_session(manager, state)


@router.get("/workspaces/{workspace_id}/draft/catalog", response_model=ModuleCatalogPage)
async def workspace_module_catalog(
    workspace_id: UUID,
    project_id: UUID,
    owner_id: UUID,
    response: Response,
    after: UUID | None = None,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> ModuleCatalogPage:
    verify_internal_token(x_internal_token)
    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    try:
        async with manager.operation_lock.hold(workspace_id):
            state, _ = await _workspace_volume_identity(manager, workspace_id)
            if (state.project_id, state.owner_id) != (project_id, owner_id):
                raise CellIdentityConflict("workspace owner identity mismatch")
            if not _portable_active(manager, workspace_id) or state.active_generation_run_id:
                raise CellResourceError("catalog database is unavailable")
            runtime = _require_portable_runtime(manager)
            _, backend = await asyncio.to_thread(runtime.parts, state, readonly=True)
            catalog = await asyncio.to_thread(read_module_catalog, backend, after)
    except CellIdentityConflict:
        raise OrchestratorError(
            code="conflict", message="workspace owner identity mismatch", status_code=409,
        ) from None
    except OrchestratorError:
        raise
    except Exception:
        # Docker/SQL diagnostics must not echo any project rows to the caller.
        raise OrchestratorError(
            code="container_failure", message="catalog database is unavailable", status_code=503,
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return catalog


async def _draft_preview_session(
    manager: DockerCellResourceManager,
    state: CellWorkspaceState,
) -> WorkspaceDraftPreviewSessionResponse:
    """Caller holds the operation lock and has verified viewing authority."""
    workspace_id = state.workspace_id
    exec_spec = _workspace_exec_spec(state, state_path=manager.profile.state_path)
    if _portable_active(manager, workspace_id):
        preview_url, auth_secret = await _ready_portable_draft_preview(manager, state)
    else:
        draft = await manager.inspect_draft_runtime(workspace_id)
        if draft is None or draft.state != "running":
            raise OrchestratorError(
                code="conflict",
                message="draft runtime is not running",
                status_code=409,
            )
        try:
            manager._verify_draft_container_record(draft, state)
        except CellIdentityConflict as exc:
            raise OrchestratorError(code="conflict", message=str(exc), status_code=409) from exc
        auth_secret = manager._draft_auth_secret(
            manager.credential_store.load_or_create(workspace_id).postgres_password
        )
        preview_url = _draft_preview_url(workspace_id)
    return _sign_draft_preview_session(
        workspace_id, exec_spec.spec.project_id, preview_url, auth_secret,
    )


def _sign_draft_preview_session(
    workspace_id: UUID, project_id: UUID, preview_url: str, auth_secret: str,
) -> WorkspaceDraftPreviewSessionResponse:
    if not preview_url.startswith("https://"):
        raise OrchestratorError(
            code="container_failure",
            message="draft preview requires an HTTPS development origin",
            status_code=503,
        )
    expires_at = datetime.now(UTC) + _MAX_PREVIEW_BOOTSTRAP_TTL
    expires = int(expires_at.timestamp())
    signature = _max_preview_bootstrap_signature(
        auth_secret,
        str(project_id),
        expires,
    )
    bootstrap_url = signed_preview_session_url(
        preview_url,
        _MAX_PREVIEW_BOOTSTRAP_PATH,
        expires=expires,
        signature=signature,
    )
    return WorkspaceDraftPreviewSessionResponse(
        workspace_id=workspace_id,
        state="draft_running",
        preview_url=preview_url,
        bootstrap_url=bootstrap_url,
        expires_at=expires_at.isoformat().replace("+00:00", "Z"),
    )


async def _ready_portable_draft_preview(
    manager: DockerCellResourceManager, state: CellWorkspaceState,
) -> tuple[str, str]:
    runtime = _require_portable_runtime(manager)
    preview = runtime.preview(state)
    if preview is None or preview[0] != "running":
        raise OrchestratorError(
            code="conflict", message="draft runtime is not running", status_code=409,
        )
    # An internal running container alone does not make the browser origin live.
    await _publish_draft_preview(manager, state.workspace_id)
    secret: str = runtime.secret(state.workspace_id)
    return _draft_preview_url(state.workspace_id), secret


@router.post(
    "/workspaces/{workspace_id}/draft/checkpoint-preview",
    response_model=WorkspaceDraftPreviewSessionResponse,
)
async def checkpoint_preview_session(
    workspace_id: UUID, request: WorkspaceCheckpointPreviewRequest, response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftPreviewSessionResponse:
    """Open a stopped run in its own isolated Project Cell."""
    verify_internal_token(x_internal_token)
    response.headers["Cache-Control"] = "no-store"
    from yleum_orchestrator.services.checkpoint_preview import checkpoint_session

    return await checkpoint_session(workspace_id, request)


@router.post(
    "/workspaces/{workspace_id}/draft/owner-start",
    response_model=WorkspaceDraftPreviewSessionResponse,
)
async def start_workspace_owner_preview(
    workspace_id: UUID,
    request: WorkspaceOwnerPreviewSessionRequest,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> WorkspaceDraftPreviewSessionResponse:
    """Restart only the retained draft; never seed files or acquire an agent lease."""
    verify_internal_token(x_internal_token)
    provider = _workspace_provider(workspace_id)
    manager = _require_docker_resource_manager(provider)
    async with manager.operation_lock.hold(workspace_id):
        state, _volume_name = await _workspace_volume_identity(manager, workspace_id)
        if state.project_id != request.project_id or state.owner_id != request.owner_id:
            raise OrchestratorError(
                code="conflict",
                message="workspace owner identity mismatch",
                status_code=409,
            )
        _workspace_exec_spec(state, state_path=manager.profile.state_path)
        if state.phase != "completed" or state.active_generation_run_id is not None:
            raise OrchestratorError(
                code="conflict",
                message="workspace operation is still active",
                status_code=409,
            )
        if _portable_active(manager, workspace_id):
            runtime = _require_portable_runtime(manager)
            # A previous owner-start may have finished after its HTTP caller
            # timed out. Retrying must not replace a healthy gateway/services.
            preview = runtime.preview(state)
            serving_epoch, machine_epoch = _owner_resume_epochs(runtime, state)
            detached = serving_epoch is not None and machine_epoch != serving_epoch
            if preview is None or preview[0] != "running" or detached:
                try:
                    await runtime.resume_preview(state, epoch=serving_epoch)
                except CellPreviewNotMaterialized as exc:
                    raise OrchestratorError(
                        code="conflict",
                        message=(
                            "Предпросмотр появится после первой успешной сборки. Черновик сохранён."
                        ),
                        status_code=409,
                        details={"reason": "draft_not_materialized"},
                    ) from exc
            response.headers["Cache-Control"] = "no-store"
            return await _draft_preview_session(manager, state)
        draft = await manager.inspect_draft_runtime(workspace_id)
        if draft is None:
            raise OrchestratorError(
                code="conflict",
                message="retained draft runtime is missing",
                status_code=409,
            )
        try:
            manager._verify_draft_container_record(draft, state)
            if draft.state != "running":
                await manager.docker.start_container(draft.name)
            await _publish_draft_preview(manager, workspace_id)
        except CellResourceError as exc:
            raise OrchestratorError(
                code="conflict",
                message="retained draft runtime could not start",
                status_code=409,
            ) from exc
        response.headers["Cache-Control"] = "no-store"
        return await _draft_preview_session(manager, state)


@router.put("/workspaces/{workspace_id}/owner-business-config")
async def apply_workspace_owner_business_config(
    workspace_id: UUID,
    request: WorkspaceOwnerBusinessConfigRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> dict[str, object]:
    verify_internal_token(x_internal_token)
    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    from yleum_orchestrator.services.app_business_config import app_config_envelope

    try:
        app_config_envelope(request.config, request.version)
    except ValueError:
        raise OrchestratorError(
            code="conflict",
            message="MAX configuration too large",
            status_code=413,
        ) from None
    async with manager.operation_lock.hold(workspace_id):
        state, _ = await _workspace_volume_identity(manager, workspace_id)
        if state.project_id != request.project_id or state.owner_id != request.owner_id:
            raise OrchestratorError(
                code="conflict",
                message="workspace owner identity mismatch",
                status_code=409,
            )
        if request.generation_run_id is not None and request.fencing_epoch is not None:
            if state.phase != "completed":
                raise OrchestratorError(
                    code="conflict", message="workspace operation is still active", status_code=409,
                )
            _require_generation_lease_match(
                state, generation_run_id=request.generation_run_id,
                fencing_epoch=request.fencing_epoch,
            )
            # This trusted MAX-only handoff precedes the first manifest/model turn.
            # It grants metadata persistence, never source, leases or runtime startup.
            _require_portable_runtime(manager).seed_owner_business_config(
                state, version=request.version, config=request.config,
            )
            return {"workspace_id": str(workspace_id), "version": request.version, "applied": False}
        if state.phase != "completed" or state.active_generation_run_id is not None:
            raise OrchestratorError(
                code="conflict",
                message="workspace operation is still active",
                status_code=409,
            )
        if not _portable_active(manager, workspace_id):
            raise OrchestratorError(
                code="conflict",
                message="portable runtime required",
                status_code=409,
            )
        applied = await _require_portable_runtime(manager).apply_owner_business_config(
            state,
            version=request.version,
            config=request.config,
        )
        if applied:
            await _publish_draft_preview(manager, workspace_id)
        return {"workspace_id": str(workspace_id), "version": request.version, "applied": applied}


@router.post("/workspaces/{workspace_id}/owner-business-config/status")
async def workspace_owner_business_config_status(
    workspace_id: UUID, request: WorkspaceBusinessConfigStatusRequest,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    verify_internal_token(x_internal_token)
    from yleum_orchestrator.services.app_business_config import status_projection

    manager = _require_docker_resource_manager(_workspace_provider(workspace_id))
    acquired = False
    try:
        async with asyncio.timeout(5):
            async with manager.operation_lock.hold(workspace_id):
                acquired = True
                state = manager.state_store.load(workspace_id)
                if (state is None or state.project_id != request.project_id
                        or state.owner_id != request.owner_id):
                    raise CellIdentityConflict("workspace owner identity mismatch")
                if state.phase != "completed" or state.active_generation_run_id is not None:
                    return status_projection(
                        "unknown", request.desired_config_version, reason="busy",
                    )
                return await asyncio.to_thread(
                    _require_portable_runtime(manager).owner_business_config_status,
                    state, request.desired_config_version, request.desired_config_digest,
                )
    except CellIdentityConflict:
        raise OrchestratorError(
            code="conflict", message="workspace owner identity mismatch", status_code=409,
        ) from None
    except Exception:
        return status_projection(
            "unknown", request.desired_config_version,
            reason="readback_unavailable" if acquired else "busy",
        )


async def _resource_response(
    status: WorkspaceResourceStatus,
    *,
    provider: object | None = None,
) -> WorkspaceResourceResponse:
    has_draft_runtime = False
    draft_state: Literal["running", "stopped", "failed"] | None = None
    preview_url: str | None = None
    manager = _maybe_docker_resource_manager(provider)
    if manager is not None:
        state = manager.state_store.load(status.workspace_id)
        if state is not None and state.resource_names is not None:
            draft = await manager.docker.get_container(state.resource_names.draft_container_name())
            if draft is not None:
                has_draft_runtime = True
                preview_url = _draft_preview_url(status.workspace_id)
                try:
                    manager._verify_draft_container_record(draft, state)
                    draft_state = _draft_state_name(draft.state)
                except CellIdentityConflict:
                    draft_state = "failed"
            if _portable_active(manager, status.workspace_id):
                portable = (
                    manager.machine_runtime.preview(state) if manager.machine_runtime else None
                )
                # Portable identity survives teardown in retained checkpoints;
                # only an existing gateway proves a remaining draft runtime.
                if portable is not None:
                    has_draft_runtime = True
                    draft_state = _draft_state_name(portable[0])
                    preview_url = _draft_preview_url(status.workspace_id)
    return WorkspaceResourceResponse(
        workspace_id=status.workspace_id,
        state=status.state,
        provider_ref=status.provider_ref,
        fencing_epoch=status.fencing_epoch,
        checkpoint_ref=status.checkpoint_ref,
        lease_observation=status.lease_observation,
        has_workspace=status.has_workspace,
        has_agent_home=status.has_agent_home,
        has_postgres=status.has_postgres,
        has_redis=status.has_redis,
        has_draft_runtime=has_draft_runtime,
        draft_state=draft_state,
        preview_url=preview_url,
    )


def _maybe_docker_resource_manager(provider: object | None) -> DockerCellResourceManager | None:
    if isinstance(provider, DockerOwnerCanaryProvider) and provider.resource_manager is not None:
        return provider.resource_manager
    return None


def _owner_resume_epochs(runtime: Any, state: CellWorkspaceState) -> tuple[int | None, int | None]:
    """(serving epoch the cell expects, epoch the retained machine record holds).

    A wake after a host reboot advances the cell's fencing epoch, but nothing
    re-attaches the retained machine: its record stays on the old epoch and a
    later restoration refuses the source with «serving machine epoch is
    detached» (core, 25.09.2026, every cell woken after the outage). The owner
    start resumes the machine at the serving epoch whenever the two differ.
    """
    from yleum_orchestrator.services.machine_adapter import serving_resume_epochs

    return serving_resume_epochs(runtime, state)


def _portable_active(manager: DockerCellResourceManager, workspace_id: UUID) -> bool:
    # Trusted controller state is sticky. Guest deletion of .omnia/cell.json or
    # disabling the provider must never expose the credentialed legacy executor.
    from yleum_orchestrator.services.machine_identity import is_portable_workspace

    return is_portable_workspace(manager.state_store.root, workspace_id) or bool(
        manager.machine_runtime
        and getattr(manager.machine_runtime, "exists", lambda _: False)(workspace_id)
    )


def _require_portable_runtime(manager: DockerCellResourceManager) -> Any:
    runtime = manager.machine_runtime
    if runtime is None:
        raise OrchestratorError(
            code="container_failure",
            message="portable machine provider is unavailable",
            status_code=503,
        )
    return runtime


async def _prepare_portable_write(
    manager: DockerCellResourceManager, state: CellWorkspaceState, files: dict[str, str],
    *, resume_migration_sources: bool = True,
) -> MachineManifest | None:
    """Caller holds lease/source lock. Retire credentialed HMR BEFORE guest writes."""
    from yleum_orchestrator.services.machine_identity import machine_identity_root
    from yleum_orchestrator.services.project_machine import write_controller_json
    manifest = _machine_manifest(files, manager=manager, workspace_id=state.workspace_id)
    if manifest is None:
        return None
    if _portable_active(manager, state.workspace_id):
        runtime = _require_portable_runtime(manager)
        try:
            if resume_migration_sources:
                await runtime.protect_migration_sources(state, files)
            else:
                await runtime.protect_migration_sources(state, files, resume=False)
        except MachineInventoryUnavailable:
            raise
        except CellResourceError as exc:
            raise OrchestratorError(
                code="container_failure", message=str(exc), status_code=409,
            ) from exc
    _require_portable_runtime(manager)
    draft = await manager.inspect_draft_runtime(state.workspace_id)
    if draft is not None:
        manager._verify_draft_container_record(draft, state)
    marker = machine_identity_root(manager.state_store.root, state.workspace_id) / "portable.json"
    if not marker.exists():
        write_controller_json(
            marker,
            {
                "workspace_id": str(state.workspace_id),
                "project_id": str(state.project_id),
                "kind": "portable",
            },
        )
    if draft is not None:
        await manager.docker.remove_container(draft.name)
        await nginx_writer.withdraw_preview(_draft_preview_host(state.workspace_id))
    return manifest


def _draft_preview_host(workspace_id: UUID) -> str:
    return nginx_writer.dev_host(_draft_preview_slug(workspace_id))


def _draft_preview_slug(workspace_id: UUID) -> str:
    return CellResourceNames.for_workspace(workspace_id).draft_preview_slug()


def _draft_preview_url(workspace_id: UUID) -> str:
    return nginx_writer.dev_url(_draft_preview_slug(workspace_id))


def _draft_state_name(raw_state: str) -> Literal["running", "stopped", "failed"]:
    if raw_state == "running":
        return "running"
    if raw_state in {"created", "paused", "exited", "stopped"}:
        return "stopped"
    return "failed"


def _bounded_redacted_text(text: str) -> str:
    text = re.sub(r"([?&](?:signature|token)=)[^&\s]+", r"\1[REDACTED]", text)
    return _redact_exec_output(text)[:_MAX_DRAFT_LOG_TAIL]


async def _draft_runtime_log_tail(
    manager: DockerCellResourceManager,
    workspace_id: UUID,
) -> str:
    if _portable_active(manager, workspace_id):
        runtime = _require_portable_runtime(manager)
        state = manager.state_store.load(workspace_id)
        return _bounded_redacted_text(await runtime.logs(state))
    draft = await manager.inspect_draft_runtime(workspace_id)
    if draft is None:
        return ""
    return _bounded_redacted_text(await manager.docker.read_container_logs(draft.name, tail=200))


async def _sync_lifecycle_draft_preview(
    manager: DockerCellResourceManager,
    workspace_id: UUID,
    mutation: LifecycleMutation,
    *,
    remove: bool = False,
) -> None:
    # Lifecycle providers release this lock before returning. Reacquire it and
    # recheck the operation so an older response cannot overwrite newer ingress.
    async with manager.operation_lock.hold(workspace_id):
        state = manager.state_store.load(workspace_id)
        if (
            state is None
            or state.fencing_epoch != mutation.fencing_epoch
            or state.last_operation_id != mutation.operation_id
        ):
            return
        if remove:
            await nginx_writer.unpublish(_draft_preview_host(workspace_id))
        elif _portable_active(manager, workspace_id):
            runtime = _require_portable_runtime(manager)
            preview = runtime.preview(state)
            if preview is None or preview[0] != "running":
                await nginx_writer.withdraw_preview(_draft_preview_host(workspace_id))
            else:
                await _publish_draft_preview(manager, workspace_id)
        elif await manager.inspect_draft_runtime(workspace_id) is not None:
            await _publish_draft_preview(manager, workspace_id)


async def _publish_draft_preview(
    manager: DockerCellResourceManager,
    workspace_id: UUID,
) -> str:
    """Publish while the caller holds the workspace operation lock."""
    state = manager.state_store.load(workspace_id)
    if state is not None and _portable_active(manager, workspace_id):
        runtime = _require_portable_runtime(manager)
        preview = runtime.preview(state)
        if preview is None or preview[0] != "running" or not preview[1]:
            raise OrchestratorError(
                code="container_failure",
                message="portable draft gateway is not running",
                status_code=503,
            )
        host = _draft_preview_host(workspace_id)
        await nginx_writer.publish_http(host, 3000, upstream_host=preview[1], private_cell=True)
        if not await nginx_writer.ensure_tls(
            host, 3000, upstream_host=preview[1], private_cell=True
        ):
            await nginx_writer.unpublish(host, http_only=True)
            raise OrchestratorError(
                code="container_failure",
                message="draft preview TLS provisioning failed",
                status_code=503,
            )
        return _draft_preview_url(workspace_id)
    draft = await manager.inspect_draft_runtime(workspace_id)
    if state is None or state.resource_names is None or draft is None or draft.state != "running":
        raise OrchestratorError(
            code="container_failure",
            message="draft runtime is not running",
            status_code=503,
        )
    manager._verify_draft_container_record(draft, state)
    # Docker 29 does not activate published ports on internal-only networks.
    # The host can reach the bridge IP without granting the cell external egress.
    upstream_host = draft.network_ipv4.get(state.resource_names.internal_network)
    if not upstream_host:
        raise OrchestratorError(
            code="container_failure",
            message="draft runtime has no internal address",
            status_code=503,
        )
    host = _draft_preview_host(workspace_id)
    await nginx_writer.publish_http(host, 3000, upstream_host=upstream_host, private_cell=True)
    if (
        await nginx_writer.ensure_tls(
            host,
            3000,
            upstream_host=upstream_host,
            private_cell=True,
        )
        is False
    ):
        await nginx_writer.unpublish(host, http_only=True)
        raise OrchestratorError(
            code="container_failure",
            message="draft preview TLS provisioning failed",
            status_code=503,
        )
    preview_url = _draft_preview_url(workspace_id)
    if not preview_url.startswith("https://"):
        raise OrchestratorError(
            code="container_failure",
            message="draft preview requires an HTTPS development origin",
            status_code=503,
        )
    return preview_url


async def _ensure_seed_workspace_files(
    manager: DockerCellResourceManager,
    state: CellWorkspaceState,
    volume_name: str,
) -> tuple[dict[str, str], bool]:
    files = await _read_agent_workspace_files(manager, volume_name)
    if files:
        return files, False
    if await source_volume_call(manager, volume_name, "read_volume_files"):
        raise OrchestratorError(
            code="validation_failed",
            message="workspace contains unsupported binary or oversized files; refusing to reseed",
            status_code=409,
        )
    seeded_from_project = False
    seeded_files: dict[str, str] = {}
    if state.project_id is not None:
        project_root = _project_workspace_dir(str(state.project_id))
        if await asyncio.to_thread(project_root.is_dir):
            seeded_files, _dropped = await _collect_project_workspace_files(project_root)
            seeded_from_project = bool(seeded_files)
    if not seeded_files or manager.machine_runtime is not None:
        template_root = trusted_template_source(_PROJECT_CELL_TEMPLATE_DIR)

        def collect_template_files() -> tuple[dict[str, str], set[str]]:
            with materialized_template(template_root) as standalone:
                return _collect_workspace_text_files(standalone)

        template_files, _dropped = await asyncio.to_thread(
            collect_template_files,
        )
        pristine = not seeded_files or seeded_files == template_files
        if not seeded_files:
            seeded_files = template_files
            seeded_from_project = False
        if manager.machine_runtime is not None and pristine:
            from yleum_orchestrator.services.machine_defaults import next_machine_seed

            seeded_files = next_machine_seed(seeded_files)
    if ".omnia/cell.json" in seeded_files:
        await _prepare_portable_write(manager, state, seeded_files)
    await manager.docker.clear_volume(volume_name)
    if seeded_files:
        await source_volume_call(
            manager, volume_name, "write_volume_files",
            {path: content.encode("utf-8") for path, content in seeded_files.items()},
        )
    return seeded_files, seeded_from_project


def _raise_pre_effect_conflict(message: str, mutation: LifecycleMutation) -> None:
    raise OrchestratorError(
        code="conflict",
        message=message,
        status_code=409,
        details={
            "operation_id": str(mutation.operation_id),
            "fencing_epoch": mutation.fencing_epoch,
            "request_digest": mutation.request_digest,
            "effect_applied": False,
        },
    )


def _require_matching_workspace_id(path_workspace_id: UUID, body_workspace_id: UUID) -> None:
    if path_workspace_id != body_workspace_id:
        raise OrchestratorError(
            code="validation_failed",
            message="workspace_id in path and body must match",
            status_code=400,
        )


def _require_docker_resource_manager(provider: object) -> DockerCellResourceManager:
    if not isinstance(provider, DockerOwnerCanaryProvider) or provider.resource_manager is None:
        raise OrchestratorError(
            code="docker_unavailable",
            message="docker owner canary agent workspace is unavailable",
            status_code=503,
        )
    return provider.resource_manager


class _WorkspaceExecSpec:
    def __init__(self, spec: WorkspaceSpec, resource_names: CellResourceNames) -> None:
        self.spec = spec
        self.resource_names = resource_names


def _machine_manifest(
    files: dict[str, str], *, manager: DockerCellResourceManager, workspace_id: UUID
) -> MachineManifest | None:
    try:
        manifest = MachineManifest.from_files(files)
    except ValueError as exc:
        raise OrchestratorError(
            code="validation_failed", message=f"invalid machine manifest: {exc}", status_code=400
        ) from exc
    if manifest is None and _portable_active(manager, workspace_id):
        raise OrchestratorError(
            code="conflict",
            message="portable workspace manifest is missing; legacy downgrade is forbidden",
            status_code=409,
        )
    return manifest


def _workspace_agent_exec_env(
    *,
    postgres_container: str,
    redis_container: str,
    postgres_password: str,
) -> dict[str, str]:
    database_url = f"postgresql://postgres:{postgres_password}@{postgres_container}:5432/postgres"
    return {
        "HOME": "/root",
        "CI": "1",
        "NODE_ENV": "development",
        # The persistent agent home masks /root's image cache. MAX's pinned
        # package manager is bundled at this path and needs no public egress.
        "COREPACK_HOME": "/home/node/.cache/node/corepack",
        "COREPACK_ENABLE_NETWORK": "0",
        "DATABASE_URL": database_url,
        "PGHOST": postgres_container,
        "PGPORT": "5432",
        "PGUSER": "postgres",
        "PGPASSWORD": postgres_password,
        "PGDATABASE": "postgres",
        "REDIS_URL": f"redis://{redis_container}:6379/0",
    }


def _workspace_exec_spec(state: CellWorkspaceState, *, state_path: str) -> _WorkspaceExecSpec:
    from yleum_orchestrator.services.cell_deletion import is_workspace_deleted

    if is_workspace_deleted(state_path, state.workspace_id):
        raise OrchestratorError(
            code="conflict",
            message="workspace deletion is permanent",
            status_code=409,
        )
    if state.project_id is None or state.owner_id is None or state.resource_names is None:
        raise OrchestratorError(
            code="not_found",
            message="workspace identity is incomplete",
            status_code=404,
        )
    if state.bundle_state != "resources_ready":
        raise OrchestratorError(
            code="conflict",
            message="workspace resources are not ready",
            status_code=409,
        )
    return _WorkspaceExecSpec(
        WorkspaceSpec(
            workspace_id=state.workspace_id,
            project_id=state.project_id,
            owner_id=state.owner_id,
            profile_version=state.profile_version,
            generation_run_id=state.active_generation_run_id,
        ),
        state.resource_names,
    )


def _require_active_generation_lease(state: CellWorkspaceState) -> tuple[UUID, int]:
    if state.bundle_state != "resources_ready":
        raise OrchestratorError(
            code="conflict",
            message="workspace resources are not ready",
            status_code=409,
        )
    if state.active_generation_run_id is None or state.active_generation_fencing_epoch is None:
        raise OrchestratorError(
            code="conflict",
            message="workspace generation lease is not active",
            status_code=409,
        )
    return state.active_generation_run_id, state.active_generation_fencing_epoch


def _require_generation_lease_match(
    state: CellWorkspaceState,
    *,
    generation_run_id: UUID,
    fencing_epoch: int,
) -> tuple[UUID, int]:
    active_generation_run_id, active_fencing_epoch = _require_active_generation_lease(state)
    if generation_run_id != active_generation_run_id or fencing_epoch != active_fencing_epoch:
        raise OrchestratorError(
            code="conflict",
            message="workspace generation lease mismatch",
            status_code=409,
            details={
                "effect_applied": False,
                "generation_run_id": str(active_generation_run_id),
                "fencing_epoch": active_fencing_epoch,
            },
        )
    return active_generation_run_id, active_fencing_epoch


def _raise_agent_stale_conflict(
    *,
    expected_revision: str,
    current_revision: str,
) -> None:
    raise OrchestratorError(
        code="conflict",
        message="workspace changed",
        status_code=409,
        details={
            "effect_applied": False,
            "expected_revision": expected_revision,
            "current_revision": current_revision,
        },
    )


async def _workspace_volume_identity(
    manager: DockerCellResourceManager,
    workspace_id: UUID,
    *,
    source_status: bool = False,
    read_command_status: bool = False,
) -> tuple[CellWorkspaceState, str]:
    from yleum_orchestrator.services.adaptation_recovery_barrier import (
        require_candidate_writers_allowed,
    )
    from yleum_orchestrator.services.cell_deletion import is_workspace_deleted

    try:
        require_candidate_writers_allowed(manager.state_store.root, workspace_id)
    except CellIdentityConflict as exc:
        raise OrchestratorError(
            code="conflict", message="candidate recovery barrier blocks writer authority",
            status_code=409,
        ) from exc
    if not (source_status or read_command_status):
        require_source_writes_clear(manager.state_store.root, workspace_id)

    if is_workspace_deleted(manager.profile.state_path, workspace_id):
        raise OrchestratorError(
            code="conflict",
            message="workspace deletion is permanent",
            status_code=409,
        )
    state = manager.state_store.load(workspace_id)
    if (
        state is None
        or state.resource_names is None
        or state.project_id is None
        or state.owner_id is None
    ):
        raise OrchestratorError(
            code="not_found",
            message="workspace state not found",
            status_code=404,
        )
    volume_name = state.resource_names.workspace_volume
    portable = manager.machine_runtime
    active_code = None
    source_volume_labels = None
    if source_status:
        from yleum_orchestrator.services.cell_state import (
            _read_plain_json_file,
            _require_regular_file_path,
        )
        from yleum_orchestrator.services.machine_identity import machine_identity_root
        metadata_path = (
            machine_identity_root(manager.state_store.root, workspace_id) / "docker.json"
        )
        if _require_regular_file_path(metadata_path, missing_ok=True) is not None:
            metadata = _read_plain_json_file(metadata_path)
            selected = metadata.get("active_code_volume")
            if selected and selected != volume_name:
                prefix = "omnia-machine-test" if manager.namespace == "test" else "omnia-machine"
                stem = f"{prefix}-{workspace_id.hex}"
                if not isinstance(selected, str) or re.fullmatch(
                    re.escape(stem) + r"-code-[0-9a-f]{32}", selected,
                ) is None:
                    raise CellIndeterminateOperation("invalid active source volume")
                volume_name = selected
                source_volume_labels = {
                    "omnia.managed": "true", "omnia.project_machine": "true",
                    "omnia.workspace_id": str(workspace_id),
                    "omnia.project_id": str(state.project_id),
                    "omnia.owner_id": str(state.owner_id), "omnia.resource_kind": "project-volume",
                    "omnia.namespace": manager.namespace,
                }
    elif portable is not None and portable.exists(workspace_id):
        _machine, backend = portable.parts(state)
        if backend.workspace_volume != volume_name:
            active_code = backend
            volume_name = backend.workspace_volume
    volume = await manager.docker.get_volume(volume_name)
    if volume is None:
        raise OrchestratorError(
            code="not_found",
            message="workspace volume not found",
            status_code=404,
        )
    expected = identity_labels(
        WorkspaceSpec(
            workspace_id=workspace_id,
            project_id=state.project_id,
            owner_id=state.owner_id,
            profile_version=state.profile_version,
        ),
        "workspace",
    )
    if source_volume_labels is not None:
        expected = source_volume_labels
    elif active_code is not None:
        expected = active_code.labels("project-volume")
    if volume.name != volume_name or any(
        volume.labels.get(key) != value for key, value in expected.items()
    ):
        raise OrchestratorError(
            code="conflict",
            message="workspace volume identity mismatch",
            status_code=409,
        )
    return state, volume_name


_DEPENDENCY_IDENTITY_PATHS = (
    "package.json",
    "pnpm-lock.yaml",
    "package-lock.json",
    "yarn.lock",
    "pyproject.toml",
    "uv.lock",
    "requirements.txt",
    ".omnia/system-packages.txt",
)
_BUILD_CONFIG_PATHS = (
    "next.config.js",
    "next.config.mjs",
    "next.config.ts",
    "tsconfig.json",
    "vite.config.js",
    "vite.config.ts",
)


def _digest_json(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def _selected_files_digest(
    files: dict[str, str],
    *,
    fixed_paths: tuple[str, ...] = (),
    include: Callable[[str], bool] | None = None,
) -> str:
    selected: dict[str, str | None] = {path: files.get(path) for path in fixed_paths}
    if include is not None:
        selected.update(
            (path, content)
            for path, content in files.items()
            if path not in selected and include(path)
        )
    return _digest_json(selected)


def _configure_machine_cache_identity(
    backend: Any, files: dict[str, str], manifest: MachineManifest,
) -> None:
    backend.configure_cache_identity(
        dependency_digest=_selected_files_digest(files, fixed_paths=_DEPENDENCY_IDENTITY_PATHS),
        build_config_digest=_selected_files_digest(files, fixed_paths=_BUILD_CONFIG_PATHS),
        manifest_digest=manifest.digest(),
    )


def _workspace_identity_digest(
    files: dict[str, str],
    *,
    manifest: MachineManifest | None,
    environment_digest: str,
) -> WorkspaceIdentityDigest:
    schema_markers = {"migrations", "migration", "drizzle", "prisma", "schema"}
    return WorkspaceIdentityDigest(
        workspace_revision=_workspace_revision(files),
        dependency_digest=_selected_files_digest(
            files,
            fixed_paths=_DEPENDENCY_IDENTITY_PATHS,
        ),
        schema_data_digest=_selected_files_digest(
            files,
            fixed_paths=("drizzle.config.ts", "prisma/schema.prisma"),
            include=lambda path: (
                path.endswith(".sql") or bool(schema_markers.intersection(path.lower().split("/")))
            ),
        ),
        cell_manifest_digest=(
            manifest.digest() if manifest is not None else _digest_json({"portable_manifest": None})
        ),
        environment_digest=environment_digest,
        build_config_digest=_selected_files_digest(
            files,
            fixed_paths=_BUILD_CONFIG_PATHS,
        ),
    )


async def _collect_project_workspace_files(project_root: Path) -> tuple[dict[str, str], set[str]]:
    import asyncio

    if not await asyncio.to_thread(project_root.is_dir):
        raise OrchestratorError(
            code="not_found",
            message="project workspace not found",
            status_code=404,
        )
    return await asyncio.to_thread(_collect_workspace_text_files, project_root)


async def _read_agent_workspace_files(
    manager: DockerCellResourceManager,
    volume_name: str,
) -> dict[str, str]:
    # Portable machines retain package/build caches in the workspace volume.
    # Agent revisions cover source only; archiving node_modules/.next here can
    # exceed the bounded control-plane payload after a successful build.
    raw_files = await source_volume_call(manager, volume_name, "read_workspace_source_files")
    files: dict[str, str] = {}
    total_bytes = 0
    for raw_path, payload in sorted(raw_files.items()):
        safe_path = _safe_app_path(raw_path)
        if _sandbox_name_is_secret(Path(safe_path).name):
            continue
        if len(files) >= _MAX_AGENT_FILES:
            raise OrchestratorError(
                code="validation_failed",
                message="agent workspace exceeds file budget",
                status_code=413,
            )
        if len(payload) > _MAX_AGENT_FILE_BYTES:
            continue
        try:
            content = payload.decode("utf-8")
        except UnicodeDecodeError:
            continue
        total_bytes += len(payload)
        if total_bytes > _MAX_AGENT_TOTAL_BYTES:
            raise OrchestratorError(
                code="validation_failed",
                message="agent workspace exceeds payload budget",
                status_code=413,
            )
        files[safe_path] = content
    return files


def _normalize_agent_write_files(files: dict[str, str]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    for raw_path, content in files.items():
        safe_path = _safe_app_path(raw_path)
        _require_agent_non_secret_path(safe_path)
        normalized[safe_path] = content
    return normalized


def _normalize_agent_delete_paths(
    deletes: list[str],
    writes: dict[str, str],
) -> tuple[str, ...]:
    normalized: set[str] = set()
    for raw_path in deletes:
        safe_path = _safe_app_path(raw_path)
        _require_agent_non_secret_path(safe_path)
        normalized.add(safe_path)
    normalized.difference_update(writes)
    return tuple(sorted(normalized))


def _require_agent_non_secret_path(path: str) -> None:
    if _sandbox_name_is_secret(Path(path).name):
        raise OrchestratorError(
            code="validation_failed",
            message=f"secret file is not allowed in the agent workspace: {path}",
            status_code=403,
        )


def _apply_agent_workspace_patch(
    current_files: dict[str, str],
    writes: dict[str, str],
    deletes: tuple[str, ...],
) -> dict[str, str]:
    desired_files = dict(current_files)
    for path in deletes:
        desired_files.pop(path, None)
    desired_files.update(writes)
    return desired_files


def _require_agent_patch_budget(
    files: dict[str, str],
    deletes: tuple[str, ...],
) -> None:
    if len(files) + len(deletes) > _MAX_AGENT_FILES:
        raise OrchestratorError(
            code="validation_failed",
            message="agent workspace exceeds file budget",
            status_code=413,
        )
    _require_agent_workspace_budget(files)


def _require_agent_workspace_budget(files: dict[str, str]) -> None:
    if len(files) > _MAX_AGENT_FILES:
        raise OrchestratorError(
            code="validation_failed",
            message="agent workspace exceeds file budget",
            status_code=413,
        )
    total_bytes = 0
    for content in files.values():
        payload = content.encode("utf-8")
        if len(payload) > _MAX_AGENT_FILE_BYTES:
            raise OrchestratorError(
                code="validation_failed",
                message="agent workspace file exceeds size budget",
                status_code=413,
            )
        total_bytes += len(payload)
        if total_bytes > _MAX_AGENT_TOTAL_BYTES:
            raise OrchestratorError(
                code="validation_failed",
                message="agent workspace exceeds payload budget",
                status_code=413,
            )
