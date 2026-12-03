"""Inventory only controller-owned paths and local, unmounted Docker volumes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

from yleum_orchestrator.core.cell_resources import CellResourceNames, identity_labels
from yleum_orchestrator.services.build_retention_inventory import _directory, _is_link
from yleum_orchestrator.services.source_write_journal import _sync_directory


class ProjectPurgeError(RuntimeError):
    """Public error codes never contain controller data or Docker diagnostics."""


def require(condition: object, code: str) -> None:
    if not condition:
        raise ProjectPurgeError(code)


def digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Owner:
    workspace_id: UUID
    project_id: UUID
    owner_id: UUID
    profile_version: str

    @property
    def names(self) -> CellResourceNames:
        return CellResourceNames.for_workspace(self.workspace_id)

    @property
    def machine_prefix(self) -> str:
        return f"omnia-machine-{self.workspace_id.hex}-"

    def owns(self, labels: dict[str, str]) -> bool:
        return any(
            labels.get(f"{prefix}.workspace_id") == str(self.workspace_id)
            for prefix in ("omnia", "yleum")
        )

    def check_volume(self, name: str, labels: dict[str, str]) -> None:
        if name.startswith(self.machine_prefix):
            suffix = name.removeprefix(self.machine_prefix)
            require(
                re.fullmatch(
                    r"app-postgres-data|home|logs|data-omnia-(?:corepack|pnpm-store|next-[0-9a-f]{24})"
                    r"|(?:code|db)-[0-9a-f]{32}",
                    suffix,
                ),
                "unknown_machine_volume",
            )
            expected = {
                "omnia.managed": "true",
                "omnia.project_machine": "true",
                "omnia.project_id": str(self.project_id),
                "omnia.owner_id": str(self.owner_id),
                "omnia.workspace_id": str(self.workspace_id),
                "omnia.namespace": "prod",
                "omnia.resource_kind": "project-volume",
            }
        else:
            require(name in self.names.retained_volumes, "unknown_cell_volume")
            expected = identity_labels(
                self, name.removeprefix(f"omnia-cell-{self.workspace_id.hex}-")
            )
        for key, value in expected.items():
            alias = key.replace("omnia.", "yleum.")
            require(
                labels.get(key) == value and labels.get(alias, value) == value,
                "volume_identity_mismatch",
            )


def volume_digest(owner: Owner, volume: dict[str, Any]) -> str:
    owner.check_volume(volume["Name"], volume.get("Labels") or {})
    require(
        volume.get("Driver") == "local"
        and volume.get("Scope") == "local"
        and volume.get("Options") in (None, {})
        and volume.get("CreatedAt")
        and volume.get("Mountpoint"),
        "unsafe_volume",
    )
    return digest(
        {
            key: volume.get(key)
            for key in (
                "Name",
                "Driver",
                "Scope",
                "CreatedAt",
                "Mountpoint",
                "Labels",
                "Options",
            )
        }
    )


def volumes(api: Any, owner: Owner, paths: list[Path]) -> dict[str, str]:
    inventory = api.volumes()
    require(not inventory.get("Warnings"), "incomplete_volume_inventory")
    result: dict[str, str] = {}
    mounts = set(paths)
    for volume in inventory["Volumes"] or []:
        name = volume["Name"]
        prefixes = (owner.machine_prefix, f"omnia-cell-{owner.workspace_id.hex}-")
        if not (owner.owns(volume.get("Labels") or {}) or name.startswith(prefixes)):
            continue
        require(name not in result, "duplicate_volume")
        result[name] = volume_digest(owner, volume)
        mounts.add(Path(volume["Mountpoint"]))
    for container in api.containers(all=True):
        require(not owner.owns(container.get("Labels") or {}), "workspace_container_present")
        for mount in container["Mounts"]:
            require(mount.get("Name") not in result, "volume_in_use")
            if mount.get("Source") and mount.get("Type") == "bind":
                source = Path(mount["Source"]).resolve()
                require(
                    not any(source.is_relative_to(p) or p.is_relative_to(source) for p in mounts),
                    "bind_mount_in_use",
                )
    for network in api.networks():
        require(
            not owner.owns(network.get("Labels") or {})
            and network["Name"] not in owner.names.networks,
            "workspace_network_present",
        )
    return result


def workspace_paths(root: Path, workspace: UUID) -> list[Path]:
    key = str(workspace)
    machine = root / "project-machines"
    return [
        machine / key,
        machine / "artifacts" / key,
        machine / "app-business-config" / key,
        *(
            machine / group / f"{key}.json"
            for group in (
                "boundary-secrets",
                "project-postgres-secrets",
                "core-runtime-credentials",
                "project-db-credentials",
                "owner-boundary-runtime",
                "public-boundary-auth",
                "public-boundary-runtime",
            )
        ),
        root / "project-cells-credentials" / f"{key}.json",
        root / "module-installs" / f"{key}.json",
        root / "source-write-operations" / key,
        root / "command-operations" / key,
        root / "code-restorations" / key,
    ]


def entries(root: Path, path: Path) -> Iterator[tuple[str, list[int]]]:
    """Postorder. A directory's mtime changes as its children are retired."""
    require(path.is_relative_to(root) and path != root, "invalid_path")
    try:
        _directory(path.parent)
        info = path.lstat()
    except FileNotFoundError:
        return
    require(
        not _is_link(info) and info.st_dev == root.stat().st_dev and not os.path.ismount(path),
        "unsafe_path",
    )
    if stat.S_ISDIR(info.st_mode):
        for child in sorted(path.iterdir()):
            yield from entries(root, child)
        stamp = [info.st_dev, info.st_ino]
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe_path")
        stamp = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    yield path.relative_to(root).as_posix(), stamp


def remove_entries(root: Path, manifest: dict[str, list[int]]) -> None:
    for relative, stamp in manifest.items():
        path = root / relative
        # The caller only passes the fresh postorder inventory of fixed UUID paths.
        _directory(path.parent)
        require(dict(entries(root, path)) == {relative: stamp}, "path_changed")
        if len(stamp) == 2:
            path.rmdir()
        else:
            path.unlink()
        _sync_directory(path.parent)
