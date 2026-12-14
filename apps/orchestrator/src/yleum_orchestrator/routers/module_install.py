"""Install deterministic module packages into the project's own Project Cell."""

import asyncio
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID, uuid5

import structlog
from fastapi import APIRouter, Header, Response
from pydantic import BaseModel, ConfigDict, Field

from yleum_orchestrator.core.cell_resources import CellCapacityUnavailable, CellIdentityConflict
from yleum_orchestrator.core.config import get_settings
from yleum_orchestrator.core.errors import OrchestratorError
from yleum_orchestrator.core.internal_auth import verify_internal_token
from yleum_orchestrator.routers import workspace as ws
from yleum_orchestrator.services import generation_reader_inventory as readers
from yleum_orchestrator.services.cell_deletion import is_workspace_deleted
from yleum_orchestrator.services.cell_state import _read_plain_json_file
from yleum_orchestrator.services.checkpoint_preview_runtime import (
    PreviewProcessStopped,
    check_candidate,
    materialize_source,
)
from yleum_orchestrator.services.docker_cell_resources import DockerCellResourceManager
from yleum_orchestrator.services.machine_startup import MachineInventoryUnavailable
from yleum_orchestrator.services.project_machine import write_controller_json

router = APIRouter(prefix="/internal", tags=["module-install"])
log = structlog.get_logger(__name__)
_jobs: dict[UUID, asyncio.Task[None]] = {}
_path = "/workspaces/{workspace_id}/module-install"
_TRANSIENT = (
    CellCapacityUnavailable, MachineInventoryUnavailable, PreviewProcessStopped,
    TimeoutError, ConnectionError,
)


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    workspace_id: UUID
    project_id: UUID
    owner_id: UUID
    snapshot_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    source_revision: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def lease(self) -> UUID:
        return uuid5(self.workspace_id, f"module-install-v1:{self.source_revision}")


class InstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    owner_id: UUID
    snapshot_id: UUID
    commit_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    source_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    files: dict[str, str] = Field(min_length=1, repr=False)


InstallState = Literal["pending", "preparing", "capacity", "interrupted", "failed", "ready"]


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    binding: Binding
    state: InstallState
    fencing_epoch: int | None = Field(default=None, gt=0)
    provider_ref: str | None = None


def _receipt_path(workspace_id: UUID) -> Path:
    return Path(get_settings().cell_state_path).parent / "module-installs" / f"{workspace_id}.json"


def _receipt(workspace_id: UUID) -> Receipt | None:
    path = _receipt_path(workspace_id)
    if not path.exists() and not path.is_symlink():
        return None
    receipt = Receipt.model_validate(_read_plain_json_file(path))
    if receipt.binding.workspace_id != workspace_id:
        raise CellIdentityConflict("module installation receipt belongs to a different cell")
    return receipt


def _persist(receipt: Receipt) -> None:
    write_controller_json(
        _receipt_path(receipt.binding.workspace_id),
        receipt.model_dump(mode="json"),
        durable=True,
    )


def _bound_receipt(binding: Binding) -> Receipt | None:
    record = _receipt(binding.workspace_id)
    if record is not None and record.binding != binding:
        raise OrchestratorError("conflict", "Module installation identity changed", 409)
    return record


def _installation_status(binding: Binding) -> Receipt:
    receipt = _bound_receipt(binding)
    if receipt is not None and receipt.state == "ready":
        return receipt
    job = _jobs.get(binding.workspace_id)
    if job is not None and not job.done():
        return Receipt(binding=binding, state="preparing")
    if receipt is not None and receipt.state == "preparing":
        # A controller restart can leave the receipt behind without its in-process job.
        return Receipt(binding=binding, state="interrupted")
    return receipt or Receipt(binding=binding, state="pending")


def _manager(workspace_id: UUID) -> DockerCellResourceManager:
    return ws._require_docker_resource_manager(ws._workspace_provider(workspace_id))


async def _materialize(
    manager: DockerCellResourceManager, binding: Binding, files: dict[str, str],
) -> Receipt:
    await asyncio.to_thread(readers.require_if_configured)
    await materialize_source(
        manager, binding.workspace_id, binding.project_id, binding.owner_id,
        binding.lease, binding.source_revision, files,
    )
    state = check_candidate(
        manager.state_store.load(binding.workspace_id), binding.workspace_id,
        binding.project_id, binding.owner_id,
    )
    if state.phase != "completed" or state.active_generation_run_id or not state.provider_ref:
        raise CellIdentityConflict("module installation did not reach an owner workspace")
    return Receipt(
        binding=binding, state="ready", fencing_epoch=state.fencing_epoch,
        provider_ref=state.provider_ref,
    )


async def _install(binding: Binding, files: dict[str, str]) -> None:
    workspace = binding.workspace_id
    manager = _manager(workspace)
    # The release observer already inspects this lock family before restarting readers.
    async with manager.operation_lock.hold_named(f"checkpoint-preview-{workspace}"):
        if is_workspace_deleted(manager.state_store.root, workspace):
            return
        record = _bound_receipt(binding)
        if record is not None and record.state == "ready":
            return
        _persist(Receipt(binding=binding, state="preparing"))
        # All attempts share one immutable package, operation IDs and lifetime lock.
        # Never retry a rejected identity or an application command failure here.
        readiness_delays = iter((1, 3, 6, 10, 15, *([20] * 15)))
        transient_delays = iter((1, 3))
        while True:
            try:
                receipt = await _materialize(manager, binding, files)
            except Exception as exc:
                retry = 0
                state: InstallState = "failed"
                if isinstance(exc, readers.ReaderInventoryUnavailable):
                    # The next attempt checks readiness before touching the workspace.
                    # A missing observer snapshot says nothing about free capacity.
                    retry = next(readiness_delays, 0)
                    state = "interrupted"
                elif isinstance(exc, _TRANSIENT) or (
                    isinstance(exc, OrchestratorError) and exc.status_code == 503
                ):
                    retry = next(transient_delays, 0)
                    if isinstance(exc, CellCapacityUnavailable):
                        state = "capacity"
                log.warning(
                    "module_install_retry" if retry else "module_install_failed",
                    workspace_id=str(workspace), error=type(exc).__name__, retry_after=retry,
                    code=exc.code if isinstance(exc, OrchestratorError) else None,
                )
                if retry:
                    await asyncio.sleep(retry)
                    if is_workspace_deleted(manager.state_store.root, workspace):
                        return
                    continue
                receipt = Receipt(binding=binding, state=state)
            _persist(receipt)
            return


def _schedule(binding: Binding, files: dict[str, str]) -> None:
    workspace = binding.workspace_id
    current = _jobs.get(workspace)
    if current is not None and not current.done():
        return
    task = asyncio.create_task(_install(binding, files), name=f"module-install-{workspace}")
    _jobs[workspace] = task

    def finish(completed: asyncio.Task[None]) -> None:
        if _jobs.get(workspace) is completed:
            _jobs.pop(workspace)
        if not completed.cancelled() and (error := completed.exception()) is not None:
            log.warning(
                "module_install_dispatch_failed",
                workspace_id=str(workspace),
                error=type(error).__name__,
            )

    task.add_done_callback(finish)


@router.post(_path, response_model=Receipt, status_code=202)
async def start_module_install(
    workspace_id: UUID,
    request: InstallRequest,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> Receipt:
    verify_internal_token(x_internal_token)
    response.headers["Cache-Control"] = "no-store"
    binding = Binding(
        workspace_id=workspace_id,
        project_id=request.project_id,
        owner_id=request.owner_id,
        snapshot_id=request.snapshot_id,
        commit_sha=request.commit_sha,
        source_revision=request.source_revision,
    )
    status = _installation_status(binding)
    if status.state in {"ready", "preparing"}:
        return status
    _schedule(binding, request.files)
    return Receipt(binding=binding, state="preparing")


@router.get(_path, response_model=Receipt)
async def module_install_status(
    workspace_id: UUID,
    project_id: UUID,
    owner_id: UUID,
    snapshot_id: UUID,
    commit_sha: str,
    source_revision: str,
    response: Response,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> Receipt:
    verify_internal_token(x_internal_token)
    response.headers["Cache-Control"] = "no-store"
    binding = Binding(
        workspace_id=workspace_id,
        project_id=project_id,
        owner_id=owner_id,
        snapshot_id=snapshot_id,
        commit_sha=commit_sha,
        source_revision=source_revision,
    )
    return _installation_status(binding)


def require_ready_install(binding: Binding, lease: UUID, accepted_epoch: int | None) -> None:
    receipt = _bound_receipt(binding)
    if (
        receipt is None
        or receipt.state != "ready"
        or binding.lease != lease
        or receipt.fencing_epoch is None
        or receipt.fencing_epoch != accepted_epoch
    ):
        raise CellIdentityConflict("module installation publication evidence changed")
