"""Irreversible second phase of an admitted project deletion.

Destroy has already stopped writers and established a permanent fence. Persist
an exact, identity-bound manifest before removing data. Only a shrinking subset
of that manifest is admissible on retry. Never restore, wake or force-remove.
"""

from __future__ import annotations

import asyncio
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import docker  # type: ignore[import-untyped]

from yleum_orchestrator.core.config import get_settings
from yleum_orchestrator.services.build_retention import deletion_fences_lifecycle
from yleum_orchestrator.services.build_retention_inventory import (
    _directory,
    _read_json,
    _workspace_state,
)
from yleum_orchestrator.services.cell_lock import WorkspaceOperationLock
from yleum_orchestrator.services.project_machine import write_controller_json
from yleum_orchestrator.services.project_purge_resources import (
    Owner,
    digest,
    entries,
    remove_entries,
    require,
    volume_digest,
    volumes,
    workspace_paths,
)
from yleum_orchestrator.services.project_purge_resources import (
    ProjectPurgeError as ProjectPurgeError,
)


def _optional(path: Path) -> dict[str, Any] | None:
    try:
        _directory(path.parent)
        data = _read_json(path)
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ProjectPurgeError("invalid_record")
    return data


def _publication(root: Path, workspace: UUID, project: UUID, owner: Owner | None) -> UUID | None:
    path = root / "cell-publications" / str(project) / "publication.json"
    record = _optional(path)
    if record is None:
        return None
    require(
        record.get("project_id") == str(project)
        and record.get("source_workspace_id") == str(workspace)
        and (owner is None or record.get("owner_id") == str(owner.owner_id))
        and record.get("disabled") is True
        and record.get("deletion_completed") is True
        and not record.get("activation_pending")
        and not record.get("recovery_required"),
        "publication_not_retired",
    )
    public = uuid5(NAMESPACE_URL, f"omnia:public-cell:{project}")
    require(
        record.get("production_workspace_id") == str(public) and public != workspace,
        "publication_identity_mismatch",
    )
    return public


def _fence(root: Path, workspace: UUID) -> str:
    marker = _optional(root / "cell-deletions" / f"{workspace}.json")
    if (
        not marker
        or set(marker) != {"workspace_id", "operation_id", "fencing_epoch"}
        or marker["workspace_id"] != str(workspace)
        or type(marker["fencing_epoch"]) is not int
        or marker["fencing_epoch"] <= 0
        or str(UUID(marker["operation_id"])) != marker["operation_id"]
    ):
        raise ProjectPurgeError("missing_deletion_fence")
    return digest(marker)


def require_deletion_fence(state_root: Path, workspace_id: UUID) -> None:
    """Require an existing durable controller fence before retiring public ingress."""
    try:
        _fence(state_root, workspace_id)
    except Exception:
        raise ProjectPurgeError("missing_deletion_fence") from None


def _identity(root: Path, workspace: UUID, project: UUID) -> Owner | None:
    path = root / "project-cells" / f"{workspace}.json"
    data = _optional(path)
    if data is None:
        return None
    state = _workspace_state(root, path, data)
    marker = _optional(root / "cell-deletions" / path.name)
    if (
        state is None
        or state.project_id != project
        or state.owner_id is None
        or not deletion_fences_lifecycle(state, marker)
    ):
        raise ProjectPurgeError("destroy_not_confirmed")
    owner = Owner(workspace, project, state.owner_id, state.profile_version)
    require(state.resource_names == owner.names, "workspace_names_mismatch")
    return owner


def _client() -> Any:
    host = get_settings().docker_host
    require(host.startswith("unix:///"), "nonlocal_docker")
    return docker.DockerClient(base_url=host, timeout=60)


def _subset(current: dict[str, Any], previous: dict[str, Any]) -> None:
    require(all(previous.get(k) == v for k, v in current.items()), "purge_inventory_changed")


def _receipt(root: Path, workspace: UUID) -> Path:
    return root / "project-purges" / f"{workspace}.json"


def is_workspace_purged(state_root: Path, workspace_id: UUID, project_id: UUID) -> bool:
    """A subsequent cleanup stage needs both the completed receipt and its original fence."""
    try:
        row = _optional(_receipt(state_root, workspace_id))
        return bool(
            row
            and row.get("version") == 1
            and row.get("status") == "purged"
            and row.get("workspace_id") == str(workspace_id)
            and row.get("project_id") == str(project_id)
            and row.get("fence_sha256") == _fence(state_root, workspace_id)
        )
    except Exception:
        return False


def _purge(
    root: Path,
    workspace: UUID,
    project: UUID,
    api: Any,
    *,
    apply: bool,
    expected_digest: str | None,
) -> dict[str, Any]:
    from yleum_orchestrator.services.project_purge_secondary import purge_secondary

    receipt = _receipt(root, workspace)
    binding = dict(
        version=1,
        workspace_id=str(workspace),
        project_id=str(project),
        fence_sha256=_fence(root, workspace),
    )
    previous = _optional(receipt)
    if previous:
        _subset(binding, previous)
        require(previous.get("status") in {"purging", "purged"}, "invalid_purge_receipt")
    owner = _identity(root, workspace, project)
    public = _publication(root, workspace, project, owner)
    paths = workspace_paths(root, workspace)
    # Never use a journal-supplied path. Published identities are deterministic.
    if public:
        require(
            not _optional(root / "project-cells" / f"{public}.json"), "public_workspace_pending"
        )
        paths.extend(workspace_paths(root, public))
        # Disabled identities, the publication journal and the shared signing
        # key must survive. Retired request/config payloads can contain secrets.
        publication = root / "cell-publications" / str(project)
        paths.extend(
            publication / name
            for name in (
                "requests",
                "seed-secret.json",
                "configuration.json",
                "project-role-bridges",
            )
        )
        require(
            not volumes(api, Owner(public, project, UUID(int=0), ""), paths),
            "public_volume_pending",
        )
    paths.append(root / "project-cells" / f"{workspace}.json")  # remove proof last
    files = dict(entry for path in paths for entry in entries(root, path))
    current = volumes(api, owner or Owner(workspace, project, UUID(int=0), ""), paths)
    # Destroy of an unprovisioned workspace writes only the permanent marker.
    # It may produce an empty receipt but cannot authorize removal of any bytes.
    require(owner or not (files or current), "missing_workspace_proof")
    manifest: dict[str, Any] = dict(files=files, volumes=current)
    if previous:
        if previous["status"] == "purged":
            require(not (files or current), "purged_resources_reappeared")
            require(expected_digest in (None, previous["manifest_sha256"]), "purge_plan_changed")
            return previous
        original = previous["manifest"]
        require(digest([binding, original]) == previous["manifest_sha256"], "invalid_purge_receipt")
        _subset(files, original["files"])
        _subset(current, original["volumes"])
        manifest = original
    fingerprint = digest([binding, manifest])
    require(expected_digest in (None, fingerprint), "purge_plan_changed")
    summary = dict(
        **binding,
        manifest_sha256=fingerprint,
        volumes=len(manifest["volumes"]),
        bytes=sum(v[2] for v in manifest["files"].values() if len(v) == 4),
    )
    if not apply:
        if owner:
            purge_secondary(root, workspace, project, owner.owner_id, api, apply=False)
        return dict(**summary, status="planned")
    write_controller_json(
        receipt, dict(**summary, status="purging", manifest=manifest), durable=True
    )
    if owner:
        purge_secondary(root, workspace, project, owner.owner_id, api, apply=True)
        for name, fingerprint in sorted(current.items()):
            require(volume_digest(owner, api.inspect_volume(name)) == fingerprint, "volume_changed")
            api.remove_volume(name, force=False)
        require(not volumes(api, owner, paths), "volume_removal_incomplete")
    remove_entries(root, files)
    require(not any(list(entries(root, p)) for p in paths), "file_removal_incomplete")
    result = dict(**summary, status="purged")
    write_controller_json(receipt, result, durable=True)
    return result


async def _locked(
    root: Path,
    workspace: UUID,
    project: UUID,
    apply: bool,
    expected_digest: str | None,
) -> dict[str, Any]:
    _directory(root)
    async with (
        WorkspaceOperationLock(root / "cell-publications").hold(project),
        WorkspaceOperationLock(root).hold(workspace),
    ):
        with closing(_client()) as client:
            return await asyncio.to_thread(
                _purge,
                root,
                workspace,
                project,
                client.api,
                apply=apply,
                expected_digest=expected_digest,
            )


def purge_deleted_workspace(
    state_root: Path,
    workspace_id: UUID,
    project_id: UUID,
    *,
    apply: bool = False,
    expected_digest: str | None = None,
) -> dict[str, Any]:
    """Synchronous maintenance entry point. Async callers use asyncio.to_thread."""
    try:
        require(
            type(workspace_id) is UUID and type(project_id) is UUID and type(apply) is bool,
            "invalid_purge_request",
        )
        require(state_root.is_absolute() and ".." not in state_root.parts, "invalid_state_root")
        return asyncio.run(_locked(state_root, workspace_id, project_id, apply, expected_digest))
    except ProjectPurgeError:
        raise
    except Exception:
        raise ProjectPurgeError("purge_inventory_or_io_failed") from None
