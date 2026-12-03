"""Retire already destroyed auxiliary workspaces belonging to a deleted project."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

from yleum_orchestrator.core.cell_resources import LifecycleMutation
from yleum_orchestrator.services.build_retention import deletion_fences_lifecycle
from yleum_orchestrator.services.build_retention_inventory import (
    _directory,
    _read_json,
    _workspace_state,
)
from yleum_orchestrator.services.cell_deletion import mark_workspace_deleted
from yleum_orchestrator.services.cell_lock import WorkspaceOperationLock
from yleum_orchestrator.services.project_machine import write_controller_json
from yleum_orchestrator.services.project_purge_resources import (
    Owner,
    ProjectPurgeError,
    digest,
    entries,
    remove_entries,
    require,
    volumes,
    workspace_paths,
)


async def _retire(
    root: Path,
    parent: UUID,
    project: UUID,
    owner_id: UUID,
    api: Any,
    path: Path,
    apply: bool,
) -> None:
    workspace = UUID(path.stem)
    async with WorkspaceOperationLock(root).hold(workspace):
        state = _workspace_state(root, path, _read_json(path))
        if state is None or state.project_id != project or state.owner_id != owner_id:
            raise ProjectPurgeError("auxiliary_identity_mismatch")
        owner = Owner(workspace, project, owner_id, state.profile_version)
        last = state.operation(state.last_operation_id)
        if last is None or state.active_generation_run_id is not None:
            raise ProjectPurgeError("auxiliary_not_retired")
        marker = dict(
            workspace_id=str(workspace),
            operation_id=str(last.operation_id),
            fencing_epoch=last.fencing_epoch,
        )
        require(
            state.resource_names == owner.names and deletion_fences_lifecycle(state, marker),
            "auxiliary_not_retired",
        )
        fence = root / "cell-deletions" / path.name
        if fence.exists() or fence.is_symlink():
            require(_read_json(fence) == marker, "auxiliary_fence_conflict")
        paths = [*workspace_paths(root, workspace), path]
        require(not volumes(api, owner, paths), "auxiliary_resources_present")
        files = dict(entry for item in paths for entry in entries(root, item))
        binding = dict(parent=str(parent), project=str(project), owner=str(owner_id), marker=marker)
        intent = root / "auxiliary-purges" / path.name
        if intent.exists() or intent.is_symlink():
            saved = _read_json(intent)
            original = saved["files"]
            require(
                saved["digest"] == digest([binding, original])
                and all(original.get(k) == v for k, v in files.items()),
                "auxiliary_manifest_changed",
            )
        elif apply:
            write_controller_json(
                intent, dict(**binding, files=files, digest=digest([binding, files])), durable=True
            )
        if apply:
            # Bind the permanent fence to the real completed destroy before dropping its journal.
            mark_workspace_deleted(
                root / "project-cells",
                workspace,
                LifecycleMutation(
                    last.operation_id,
                    last.fencing_epoch,
                    last.request_digest,
                ),
            )
            require(_read_json(fence) == marker, "auxiliary_fence_conflict")
            remove_entries(root, files)


def purge_secondary(
    root: Path,
    workspace: UUID,
    project: UUID,
    owner_id: UUID,
    api: Any,
    *,
    apply: bool,
) -> None:
    """Caller holds the fenced primary workspace and publication locks."""
    directory = root / "project-cells"
    _directory(directory)
    for path in sorted(directory.glob("*.json")):
        if path.name == f"{workspace}.json":
            continue
        try:
            record = _read_json(path)
        except FileNotFoundError:
            continue
        if record.get("workspace", {}).get("project_id") == str(project):
            asyncio.run(_retire(root, workspace, project, owner_id, api, path, apply))
