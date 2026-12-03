from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from yleum_orchestrator.core.cell_resources import (
    CellResourceNames,
    LifecycleMutation,
    identity_labels,
)
from yleum_orchestrator.core.workspace_provider import WorkspaceSpec
from yleum_orchestrator.services import project_machine
from yleum_orchestrator.services import project_purge as purge
from yleum_orchestrator.services import project_purge_resources as resources
from yleum_orchestrator.services.cell_state import CellStateStore

WORKSPACE, PROJECT, OWNER, OP = (UUID(int=i) for i in range(1, 5))
SPEC = WorkspaceSpec(WORKSPACE, PROJECT, OWNER, "docker-owner-cell-resources-v2")
NAMES = CellResourceNames.for_workspace(WORKSPACE)
MUTATION = LifecycleMutation(OP, 2, "a" * 64)


def write(path: Path, value: Any) -> Path:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


class Engine:
    def __init__(self) -> None:
        self.api = self
        self.items: dict[str, dict[str, Any]] = {}
        self.users: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []
        self.removed: list[str] = []
        self.add(NAMES.checkpoint_volume, identity_labels(SPEC, "checkpoints"))
        self.add(
            f"omnia-machine-{WORKSPACE.hex}-home",
            {
                "omnia.project_machine": "true",
                "omnia.managed": "true",
                "omnia.resource_kind": "project-volume",
                "omnia.namespace": "prod",
                "omnia.owner_id": str(OWNER),
                "omnia.project_id": str(PROJECT),
                "omnia.workspace_id": str(WORKSPACE),
            },
        )
        self.add("platform-data", {})

    def add(self, name: str, labels: dict[str, str]) -> None:
        self.items[name] = dict(
            Name=name,
            Driver="local",
            Scope="local",
            Options=None,
            CreatedAt="old",
            Mountpoint="/volumes/" + name,
            Labels=labels,
        )

    def volumes(self) -> dict[str, Any]:
        return {"Volumes": list(self.items.values()), "Warnings": []}

    def containers(self, *, all: bool) -> list[dict[str, Any]]:
        assert all
        return self.users

    def networks(self) -> list[dict[str, Any]]:
        return self.links

    def inspect_volume(self, name: str) -> dict[str, Any]:
        return self.items[name]

    def remove_volume(self, name: str, *, force: bool) -> None:
        assert not force
        self.items.pop(name)
        self.removed.append(name)

    def close(self) -> None:
        pass


def marker(root: Path) -> Path:
    return root / "cell-deletions" / f"{WORKSPACE}.json"


def journal(root: Path) -> Path:
    return root / "project-cells" / f"{WORKSPACE}.json"


def artifact(root: Path) -> Path:
    return root / "project-machines" / "artifacts" / str(WORKSPACE) / "snapshot.tar"


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Engine:
    if os.name == "nt":
        # Windows cannot fsync directory handles. Production uses the real Linux fsync.
        monkeypatch.setattr(project_machine, "sync_controller_parent_chain", lambda _: None)
        monkeypatch.setattr(resources, "_sync_directory", lambda _: None)
    engine = Engine()
    monkeypatch.setattr(purge, "_client", lambda: engine)
    store = CellStateStore(tmp_path / "project-cells")
    store.begin(
        SPEC,
        MUTATION,
        kind="destroy",
        phase="planned",
        checkpoint_ref="final",
        resource_names=NAMES,
    )
    store.complete(
        WORKSPACE, MUTATION, phase="completed", provider_ref=None, bundle_state="retained"
    )
    write(
        marker(tmp_path), dict(workspace_id=str(WORKSPACE), operation_id=str(OP), fencing_epoch=2)
    )
    write(artifact(tmp_path), "data")
    return engine


def test_exact_manifest_and_replay(tmp_path: Path, engine: Engine) -> None:
    other = write(tmp_path / "project-machines" / str(OWNER) / "machine.json", "keep")
    credential = write(tmp_path / "project-cells-credentials" / f"{WORKSPACE}.json", "private")
    planned = purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT)
    assert planned["status"] == "planned" and planned["volumes"] == 2 and planned["bytes"] > 0
    assert not engine.removed and artifact(tmp_path).exists()
    with pytest.raises(purge.ProjectPurgeError, match="plan_changed"):
        purge.purge_deleted_workspace(
            tmp_path, WORKSPACE, PROJECT, apply=True, expected_digest="wrong"
        )
    assert not engine.removed
    done = purge.purge_deleted_workspace(
        tmp_path,
        WORKSPACE,
        PROJECT,
        apply=True,
        expected_digest=planned["manifest_sha256"],
    )
    assert done["status"] == "purged"
    assert purge.is_workspace_purged(tmp_path, WORKSPACE, PROJECT)
    assert not purge.is_workspace_purged(tmp_path, WORKSPACE, OWNER)
    assert purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True) == done
    assert not any(
        PROJECT.exists() for PROJECT in [credential, journal(tmp_path), artifact(tmp_path)]
    )
    assert marker(tmp_path).exists() and other.exists()
    assert list(engine.items) == ["platform-data"]
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, OWNER, apply=True)
    write(artifact(tmp_path), "replacement")
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert artifact(tmp_path).exists()


@pytest.mark.parametrize(
    "fault",
    [
        "fence_missing",
        "wrong_epoch",
        "incomplete",
        "wrong_project",
        "wrong_owner",
        "ambiguous_alias",
        "foreign_driver",
        "bind_volume",
        "stopped",
        "bind",
        "network",
        "unknown_volume",
        "live_publication",
        "wrong_publication",
        "symlink",
        "hardlink",
    ],
)
def test_refuse_before_any_removal(tmp_path: Path, engine: Engine, fault: str) -> None:
    volume = engine.items[NAMES.checkpoint_volume]
    path = artifact(tmp_path)
    if fault == "fence_missing":
        marker(tmp_path).unlink()
    elif fault == "wrong_epoch":
        write(
            marker(tmp_path),
            dict(workspace_id=str(WORKSPACE), operation_id=str(OP), fencing_epoch=1),
        )
    elif fault == "incomplete":
        state = json.loads(journal(tmp_path).read_bytes())
        state["workspace"]["operations"][-1]["status"] = "indeterminate"
        write(journal(tmp_path), state)
    elif fault == "wrong_owner":
        volume["Labels"]["omnia.owner_id"] = str(PROJECT)
    elif fault == "ambiguous_alias":
        volume["Labels"]["yleum.project_id"] = str(OWNER)
    elif fault == "foreign_driver":
        volume["Driver"] = "shared"
    elif fault == "bind_volume":
        volume["Options"] = {"device": "/shared"}
    elif fault == "stopped":
        engine.users.append({"Mounts": [{"Name": volume["Name"]}], "State": "exited"})
    elif fault == "bind":
        engine.users.append({"Mounts": [{"Type": "bind", "Source": str(path)}]})
    elif fault == "network":
        engine.links.append({"Name": NAMES.internal_network})
    elif fault == "unknown_volume":
        engine.add("different", volume["Labels"])
    elif fault in ("live_publication", "wrong_publication"):
        write(
            tmp_path / "cell-publications" / str(PROJECT) / "publication.json",
            dict(
                project_id=str(PROJECT),
                source_workspace_id=str(WORKSPACE),
                production_workspace_id=str(OWNER),
                disabled=fault != "live_publication",
                deletion_completed=True,
            ),
        )
    elif fault == "symlink":
        try:
            (path.parent / "link").symlink_to(tmp_path, target_is_directory=True)
        except OSError:
            pytest.skip("host does not allow symlinks")
    elif fault == "hardlink":
        (tmp_path / "external").hardlink_to(path)
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(
            tmp_path, WORKSPACE, OWNER if fault == "wrong_project" else PROJECT, apply=True
        )
    assert not engine.removed and journal(tmp_path).exists() and path.exists()


def test_disabled_publication_fence_survives(tmp_path: Path, engine: Engine) -> None:
    public = uuid5(NAMESPACE_URL, f"omnia:public-cell:{PROJECT}")
    record = write(
        tmp_path / "cell-publications" / str(PROJECT) / "publication.json",
        dict(
            project_id=str(PROJECT),
            source_workspace_id=str(WORKSPACE),
            production_workspace_id=str(public),
            owner_id=str(OWNER),
            disabled=True,
            deletion_completed=True,
        ),
    )
    credential = write(tmp_path / "project-machines" / "boundary-secrets" / f"{public}.json", {})
    payloads = [
        write(record.parent / name, {"private": True})
        for name in (
            "requests/old.json",
            "project-role-bridges/old.json",
            "seed-secret.json",
            "configuration.json",
        )
    ]
    identity = write(record.parent.parent / "identities" / f"{public}.json", {})
    purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert record.exists() and identity.exists() and not credential.exists()
    assert not any(path.exists() for path in payloads)
    assert (
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)["status"]
        == "purged"
    )


def test_never_created_cannot_authorize_unknown_data(tmp_path: Path, engine: Engine) -> None:
    journal(tmp_path).unlink()
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert not engine.removed
    engine.items.clear()
    artifact(tmp_path).unlink()
    artifact(tmp_path).parent.rmdir()
    assert purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)["volumes"] == 0


def test_interrupted_volume_removal_rechecks_identity(
    tmp_path: Path,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = engine.remove_volume

    def interrupt(name: str, *, force: bool) -> None:
        if engine.removed:
            raise OSError("simulated transport failure")
        original(name, force=force)

    monkeypatch.setattr(engine, "remove_volume", interrupt)
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert len(engine.removed) == 1 and not purge.is_workspace_purged(tmp_path, WORKSPACE, PROJECT)
    monkeypatch.setattr(engine, "remove_volume", original)
    remaining = next(v for k, v in engine.items.items() if k != "platform-data")
    remaining["CreatedAt"] = "new"
    with pytest.raises(purge.ProjectPurgeError, match="inventory_changed"):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    remaining["CreatedAt"] = "old"
    purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert len(engine.removed) == 2


def test_restart_after_last_unlink(
    tmp_path: Path,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = project_machine.write_controller_json

    def interrupt(path: Path, payload: dict[str, Any], *, durable: bool) -> None:
        if payload["status"] == "purged":
            raise OSError("interrupted before final receipt")
        original(path, payload, durable=durable)

    monkeypatch.setattr(purge, "write_controller_json", interrupt)
    with pytest.raises(purge.ProjectPurgeError):
        purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert not journal(tmp_path).exists() and not purge.is_workspace_purged(
        tmp_path, WORKSPACE, PROJECT
    )
    monkeypatch.setattr(purge, "write_controller_json", original)
    assert purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)["volumes"] == 2


@pytest.mark.parametrize("case", ["retired", "live", "foreign_owner", "foreign_project"])
def test_secondary_cleanup(tmp_path: Path, engine: Engine, case: str) -> None:
    secondary = UUID(int=99)
    spec = WorkspaceSpec(
        secondary,
        UUID(int=100) if case == "foreign_project" else PROJECT,
        UUID(int=101) if case == "foreign_owner" else OWNER,
        SPEC.profile_version,
    )
    state = tmp_path / "project-cells"
    store = CellStateStore(state)
    store.begin(
        spec,
        MUTATION,
        kind="ensure" if case == "live" else "destroy",
        phase="planned",
        checkpoint_ref="final",
        resource_names=CellResourceNames.for_workspace(secondary),
    )
    store.complete(
        secondary, MUTATION, phase="completed", provider_ref=None, bundle_state="retained"
    )
    proof = state / f"{secondary}.json"
    fence = tmp_path / "cell-deletions" / proof.name
    data = write(tmp_path / "project-machines" / str(secondary) / "state.json", "private")
    if case in {"live", "foreign_owner"}:
        with pytest.raises(purge.ProjectPurgeError):
            purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
        assert data.exists() and proof.exists() and not fence.exists()
        assert not engine.removed
        return
    purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT)
    assert data.exists() and proof.exists() and not fence.exists()
    purge.purge_deleted_workspace(tmp_path, WORKSPACE, PROJECT, apply=True)
    assert data.exists() == proof.exists() == (case == "foreign_project")
    assert fence.exists() == (case == "retired")
