from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4, uuid5

import pytest
from pydantic import ValidationError

from yleum_orchestrator.core.cell_resources import (
    CellFenceRejected,
    CellIdentityConflict,
    CellResourceError,
)
from yleum_orchestrator.core.errors import OrchestratorError
from yleum_orchestrator.routers.runtime import _workspace_revision
from yleum_orchestrator.schemas.workspace import (
    WorkspaceAgentExecRequest,
    WorkspaceCheckpointPreviewRequest,
)
from yleum_orchestrator.services import checkpoint_preview as slots
from yleum_orchestrator.services import checkpoint_preview_runtime as driver
from yleum_orchestrator.services.project_machine import ProjectMachine


@pytest.fixture
def setup(tmp_path, monkeypatch):
    canonical, project, owner, run = (uuid4() for _ in range(4))
    files = {"src/app/page.tsx": "export default function Page() {}"}
    payload = dict(project_id=project, owner_id=owner, run_id=run, checkpoint_digest="c" * 64)
    source = WorkspaceCheckpointPreviewRequest(
        **payload, files=files, source_revision=_workspace_revision(files)
    )
    lookup = WorkspaceCheckpointPreviewRequest(**payload)
    state = SimpleNamespace(
        workspace_id=canonical,
        project_id=project,
        owner_id=owner,
        active_generation_run_id=None,
        phase="completed",
    )

    @asynccontextmanager
    async def named(name):
        assert name == f"checkpoint-preview-{canonical}"
        yield

    manager = SimpleNamespace(
        state_store=SimpleNamespace(root=tmp_path / "cells", load=lambda _: state),
        operation_lock=SimpleNamespace(hold_named=named),
    )
    monkeypatch.setattr(slots, "_manager", lambda _: manager)
    monkeypatch.setattr(
        slots, "get_settings", lambda: SimpleNamespace(cell_state_path=tmp_path / "cells")
    )
    monkeypatch.setattr(slots.readers, "require_if_configured", lambda: None)
    # Native directory fsync is a separate release/CI contract on Linux.
    # These request/workflow tests do not emulate Project Cell Docker effects.
    if os.name == "nt":
        monkeypatch.setattr(
            "yleum_orchestrator.services.source_write_journal._sync_directory",
            lambda _: None,
        )
    return SimpleNamespace(
        canonical=canonical,
        project=project,
        owner=owner,
        source=source,
        lookup=lookup,
        state=state,
        manager=manager,
    )


def test_request_requires_all_or_none_of_source(setup):
    req = setup.lookup.model_dump(exclude_none=True)
    for kwargs in (
        {"source_revision": "a" * 64},
        {"files": {"x": "y"}},
        {"source_revision": "a" * 64, "files": {}},
    ):
        with pytest.raises(ValidationError):
            WorkspaceCheckpointPreviewRequest(**req, **kwargs)


async def test_cold_probe_owner_and_busy_guards(setup):
    s = setup
    with pytest.raises(OrchestratorError) as absent:
        await slots.checkpoint_session(s.canonical, s.lookup)
    assert absent.value.details == {"reason": "draft_preview_source_required"}
    for field in ("project_id", "owner_id"):
        with pytest.raises(OrchestratorError) as denied:
            await slots.checkpoint_session(
                s.canonical, s.source.model_copy(update={field: uuid4()})
            )
        assert denied.value.status_code == 404
    s.state.active_generation_run_id = uuid4()
    with pytest.raises(OrchestratorError) as busy:
        await slots.checkpoint_session(s.canonical, s.source)
    assert busy.value.details == {"reason": "draft_preview_workspace_busy"}
    assert not slots._slot_path(s.canonical).exists()


async def test_concurrent_start_and_reopen_keep_one_cell_and_canonical_identity(setup, monkeypatch):
    s = setup
    candidate = uuid5(
        s.canonical, f"owner-draft-preview:{s.source.run_id}:{s.source.checkpoint_digest}"
    )
    building, release = asyncio.Event(), asyncio.Event()

    async def materialize(_manager, actual, logical_project, owner, lease, revision, files):
        assert (actual, logical_project, owner) == (candidate, s.project, s.owner)
        assert lease not in {s.source.run_id, candidate} and revision == _workspace_revision(files)
        building.set()
        await release.wait()

    build = AsyncMock(side_effect=materialize)
    monkeypatch.setattr(driver, "materialize", build)
    signed = AsyncMock(return_value=object())
    monkeypatch.setattr(driver, "signed_session", signed)
    with pytest.raises(OrchestratorError) as pending:
        await slots.checkpoint_session(s.canonical, s.source)
    assert pending.value.details == {"reason": "draft_preview_preparing"}
    await asyncio.wait_for(building.wait(), timeout=3)
    with pytest.raises(OrchestratorError):
        await slots.checkpoint_session(s.canonical, s.lookup)
    task = slots._jobs[s.canonical]
    release.set()
    await task
    slot = slots._read(s.canonical)
    assert slot.phase == "ready" and slot.candidate == candidate
    assert signed.return_value is await slots.checkpoint_session(s.canonical, s.lookup)
    signed.assert_awaited_once_with(s.manager, candidate, s.project, s.owner)
    assert build.await_count == 1 and s.state.active_generation_run_id is None
    with pytest.raises(OrchestratorError) as changed:
        await slots.checkpoint_session(
            s.canonical, s.source.model_copy(update={"source_revision": "b" * 64})
        )
    assert changed.value.details == {"reason": "draft_preview_source_changed"}


async def test_reader_inhibit_before_effect_preserves_retry(setup, monkeypatch):
    s = setup
    monkeypatch.setattr(
        slots.readers,
        "require_if_configured",
        Mock(side_effect=slots.readers.ReaderInventoryUnavailable("inhibited")),
    )
    build = AsyncMock()
    monkeypatch.setattr(driver, "materialize", build)
    with pytest.raises(slots.readers.ReaderInventoryUnavailable):
        await slots._run(s.canonical, s.source, restart=False)
    assert slots._read(s.canonical) is None
    build.assert_not_awaited()


async def test_failed_reopen_becomes_terminal_until_retry(setup, monkeypatch):
    s = setup
    slot = slots.Slot(
        canonical=s.canonical,
        project=s.project,
        owner=s.owner,
        run=s.lookup.run_id,
        checkpoint=s.lookup.checkpoint_digest,
        revision=s.source.source_revision,
        lease=uuid4(),
        phase="ready",
    )
    slots._write(slot)
    monkeypatch.setattr(
        driver, "signed_session", AsyncMock(side_effect=driver.PreviewProcessStopped())
    )
    resume = AsyncMock(side_effect=driver.CellResourceError("cannot start app"))
    monkeypatch.setattr(driver, "resume_candidate", resume)
    cleanup = AsyncMock()
    monkeypatch.setattr(slots, "_clean", cleanup)
    with pytest.raises(OrchestratorError) as pending:
        await slots.checkpoint_session(s.canonical, s.lookup)
    assert pending.value.details == {"reason": "draft_preview_preparing"}
    await slots._jobs[s.canonical]
    with pytest.raises(OrchestratorError) as failed:
        await slots.checkpoint_session(s.canonical, s.lookup)
    assert failed.value.details == {"reason": "draft_preview_build_failed"}
    assert cleanup.await_count == 1 and resume.await_count == 1


def test_lookup_only_key_does_not_mint_credentials(setup, tmp_path):
    state = setup.state
    runtime = Mock(root=tmp_path)
    with pytest.raises(driver.PreviewProcessStopped):
        driver._serving_key(runtime, state)
    runtime.secret.assert_not_called()
    runtime.preview.assert_not_called()
    path = tmp_path / "boundary-secrets" / f"{state.workspace_id}.json"
    assert not path.exists()
    driver.write_controller_json(path, {"postgres_password": "existing"})
    runtime.preview.return_value = ("stopped", "")
    with pytest.raises(driver.PreviewProcessStopped):
        driver._serving_key(runtime, state)
    runtime.preview.assert_called_once_with(state, signing_secret="existing")


async def test_sweeper_cleans_abandoned_or_expired_candidate_only(setup, monkeypatch):
    s = setup
    slot = slots.Slot(
        canonical=s.canonical,
        project=s.project,
        owner=s.owner,
        run=s.lookup.run_id,
        checkpoint=s.lookup.checkpoint_digest,
        revision=s.source.source_revision,
        lease=uuid4(),
        phase="ready",
    )
    slots._write(slot)
    retire = AsyncMock()
    monkeypatch.setattr(driver, "retire_candidate", retire)
    await slots.sweep_previews()
    retire.assert_not_awaited()
    old = time.time() - slots._IDLE_SECONDS - 10
    os.utime(slots._slot_path(s.canonical), (old, old))
    await slots.sweep_previews()
    retire.assert_awaited_once_with(
        s.manager, slot.candidate, s.project, s.owner, slot.lease, slot.revision
    )
    assert slots._read(s.canonical) is None


async def test_source_identity_checked_before_workspace_or_runtime_effect(setup):
    with pytest.raises(CellIdentityConflict):
        await driver.materialize(
            None, uuid4(), setup.project, setup.owner, uuid4(), "0" * 64, setup.source.files
        )


def test_uses_explicit_build_but_skips_final_acceptance():
    def task(name):
        return SimpleNamespace(role="full_build", name=name, cwd=".", argv=["pnpm", name])

    manifest = SimpleNamespace(tasks=[task("build"), task("final-test")])
    assert driver._build_commands(manifest, {}) == ["cd . && pnpm build"]
    assert driver._build_commands(SimpleNamespace(tasks=[]), {}) == []


@pytest.mark.parametrize("gap", ["transient", "inhibit", "preview"])
async def test_module_startup_waits_at_undispatched_resource_without_restarting(monkeypatch, gap):
    from yleum_orchestrator.services import generation_reader_inventory as readers

    effects = []
    reason = "rollout inhibited" if gap == "inhibit" else "reader readiness is unavailable"
    guard = Mock(side_effect=[None, readers.ReaderInventoryUnavailable(reason), None])
    monkeypatch.setattr(readers, "require_if_configured", guard)
    monkeypatch.setattr(readers, "_wait_for_dispatch_retry", lambda *_: None)

    def ensure():
        readers.reader_dispatch(effects.append, "proxy")
        readers.reader_dispatch(effects.append, "guard")

    async def prepare(*_):
        await driver.machine_effect(ensure)

    startup = AsyncMock(side_effect=prepare)
    monkeypatch.setattr(driver.ws, "prepare_bound_workspace_environment", startup)
    operation = driver._prepare_install_environment(
        uuid4(), Mock(), checkpoint_preview=gap == "preview",
    )
    if gap == "transient":
        await operation
        assert effects == ["proxy", "guard"]
        assert guard.call_count == 3
    else:
        with pytest.raises(readers.ReaderInventoryUnavailable):
            await operation
        assert effects == ["proxy"]
    startup.assert_awaited_once()


def _saved_module(setup, monkeypatch):
    from yleum_orchestrator.core.project_machine import MachineManifest
    from yleum_orchestrator.services.machine_startup import PrepareBinding, StartupJournal

    manager, state, workspace = setup.manager, setup.state, setup.canonical
    lease = uuid4()
    manifest = MachineManifest.model_validate({
        "version": 1,
        "services": [{"name": "app", "argv": ["node", "app.js"]}],
        "routes": [{"path": "/", "service": "app", "port": 3000}],
        "tasks": [
            {"name": "install", "role": "bootstrap", "argv": ["pnpm", "install"]},
            {"name": "build", "role": "full_build", "argv": ["pnpm", "build"]},
            {"name": "final-test", "role": "full_build", "argv": ["pnpm", "test"]},
        ],
    })
    files = {".omnia/cell.json": manifest.model_dump_json(), "app.js": "main()"}
    revision = _workspace_revision(files)
    ensure = SimpleNamespace(
        operation_id=uuid5(lease, "ensure"), request_digest=revision, fencing_epoch=1,
        status="completed", kind="ensure", bundle_state="resources_ready",
        generation_run_id=lease, startup_contract_version=1,
    )
    state.bundle_state = "resources_ready"
    state.resource_names = SimpleNamespace(workspace_volume="code")
    state.active_generation_run_id = lease
    state.active_generation_fencing_epoch = state.fencing_epoch = 1
    state.last_operation_id = ensure.operation_id
    state.operations = [ensure]
    state.operation = lambda key: ensure if key == ensure.operation_id else None
    manager.profile = SimpleNamespace(profile_version="test")
    manager.ensure = AsyncMock()
    manager.operation_lock.hold = lambda _: nullcontext()
    manager.release_generation = AsyncMock()
    runtime = driver.MachineAdapter(manager, SimpleNamespace())
    manager.machine_runtime = runtime
    binding = PrepareBinding(
        workspace_id=workspace, project_id=state.project_id, owner_id=state.owner_id,
        generation_run_id=lease, fencing_epoch=1, admission_operation_id=ensure.operation_id,
        admission_request_sha256=revision, physical_volume="code",
        physical_volume_identity="a" * 64,
        workspace_revision=revision, manifest_digest=manifest.digest(),
    )
    journal = StartupJournal(runtime.root, workspace)
    journal.dispatch(binding)
    journal.reconcile(binding, {
        "operation_id": str(binding.operation_id), "binding_sha256": binding.digest(),
        "incarnation": "b" * 64,
    }, "b" * 64)
    def stopped(id_char, name, target):
        return SimpleNamespace(id=id_char * 64, reload=Mock(), attrs={
            "Id": id_char * 64, "Image": "sha256:" + "3" * 64,
            "Config": {"Labels": {"omnia.fencing_epoch": "1"}},
            "Mounts": [{"Name": name, "Destination": target, "Type": "volume", "RW": True}],
            "Created": "2026-01-01T00:00:00Z",
            "State": {"Status": "exited", "Running": False, "Paused": False,
                      "StartedAt": "2026-01-01T00:00:01Z"},
        })

    container = stopped("1", "code", "/workspace")
    postgres = stopped("2", "db", "/var/lib/postgresql/data")
    path = runtime.root / str(workspace) / "docker.json"
    backend = SimpleNamespace(
        _container=lambda: container, _project_postgres=lambda: postgres,
        startup_incarnation=lambda: driver.DockerMachineBackend.startup_incarnation(backend),
        _metadata=lambda: driver._read_plain_json_file(path) if path.exists() else {},
        metadata_path=path, workspace_volume="code", project_postgres_volume="db",
        labels=lambda _: {}, root=runtime.root, base_image="base", disk_bytes=10**6,
    )
    machine = ProjectMachine(runtime.root, workspace, backend, lease_epoch=lambda: 1)
    monkeypatch.setattr(runtime, "parts", lambda _, **kw: (machine, backend))
    operations = {}
    for name, command in (
        ("install", "omnia:bootstrap"), ("migrations", "omnia:owner-preview-migrations"),
        ("build-0", "cd . && pnpm build"), ("build-1", "cd . && pnpm test"),
    ):
        request = WorkspaceAgentExecRequest(
            generation_run_id=lease, operation_id=uuid5(lease, name), expected_revision=revision,
            fencing_epoch=1, timeout_seconds=900, cmd=command,
            task_role="bootstrap" if name == "install" else None,
        )
        key = str(request.operation_id)
        operations[key] = {
            "kind": "request", "epoch": 1, "digest": runtime._request_digest(manifest, request),
            "started_at": "2026-01-01T00:00:02Z", "heartbeat_at": "2026-01-01T00:00:08Z",
            "state": "completed", "result": {
                "operation_id": key, "state": "completed", "exit_code": 0, "timed_out": False,
            },
        }
    return SimpleNamespace(
        runtime=runtime, machine=machine, backend=backend, operations=operations, path=path,
        manifest=manifest, lease=lease, files=files, revision=revision,
        container=container, postgres=postgres,
    )


@pytest.mark.parametrize("change", [
    None, "volume", "failed", "digest", "source", "missing", "restarted", "dev", "pg",
    "archive", "wrong_archive",
])
async def test_module_retry_after_capture_stopped_the_machine(setup, monkeypatch, change):
    """A cold retry needs the actual successful tasks, not just a matching source tree."""
    m = _saved_module(setup, monkeypatch)
    manager, state, workspace = setup.manager, setup.state, setup.canonical
    machine, backend, runtime, manifest = m.machine, m.backend, m.runtime, m.manifest
    container, postgres, path, operations = m.container, m.postgres, m.path, m.operations
    files, revision, lease = m.files, m.revision, m.lease
    last = str(uuid5(lease, "build-1"))
    if change == "failed":
        operations[last]["state"] = "failed"
        operations[last]["result"]["exit_code"] = 1
    if change == "digest":
        operations[last]["digest"] = "c" * 64
    if change == "missing":
        del operations[last]
    machine._save(dict(machine.state(), ready_epoch=1, epoch=1, operations=operations,
                       manifest=manifest.model_dump(mode="json")))
    volume = "d" * 64 if change == "volume" else "a" * 64
    monkeypatch.setattr(driver, "source_volume_call", AsyncMock(return_value=volume))
    if change == "restarted":
        container.attrs["State"]["StartedAt"] = "2026-01-01T00:00:09Z"
    if change in {"dev", "pg", "archive", "wrong_archive"}:
        driver._pin_module_build(backend, state, manifest)
        if change in {"dev", "pg"}:
            replaced = container if change == "dev" else postgres
            replaced.id = replaced.attrs["Id"] = "4" * 64
    monkeypatch.setattr(driver.ws, "_workspace_volume_identity",
                        AsyncMock(return_value=(state, "code")))
    tree = {**files, "app.js": "changed()"} if change == "source" else files
    monkeypatch.setattr(driver.ws, "_read_agent_workspace_files", AsyncMock(return_value=tree))
    prepare = AsyncMock(side_effect=driver.CellResourceError("stopped environment"))
    monkeypatch.setattr(driver.ws, "_prepare_portable_write", prepare)
    resume = AsyncMock()
    monkeypatch.setattr(driver, "resume_candidate", resume)
    if change in {"archive", "wrong_archive"}:
        # Exercise actual capture after a stop, then lose the controller after
        # teardown but before persisting the cell's release operation.
        backend.prepare_capture = backend.stop = Mock()
        backend.snapshot_volume_names = lambda _: ("code", "db")
        backend.export_image = lambda: ("sha256:" + "5" * 64, [b"image"])
        backend.export_volume = lambda name: [name.encode()]
        monkeypatch.setattr(runtime, "_seal_identity", AsyncMock(return_value=None))
        monkeypatch.setattr(driver.MachineEnvironmentStore, "_check_disk_reserve", Mock())
        await runtime.checkpoint(state)
        assert "environment_revision" not in backend._metadata()
        backend._container = lambda: None
        if change == "wrong_archive":
            metadata = backend._metadata()
            metadata["environment_generation_digest"] = "7" * 64
            driver.write_controller_json(path, metadata)
    retry = driver.materialize_source(
        manager, workspace, state.project_id, state.owner_id, lease, revision, files,
    )
    if change not in {None, "archive"}:
        with pytest.raises(CellResourceError):
            await retry
        manager.release_generation.assert_not_awaited()
        resume.assert_not_awaited()
        return
    await retry
    prepare.assert_not_awaited()
    manager.release_generation.assert_awaited_once_with(
        workspace, driver.LifecycleMutation(uuid5(lease, "release"), 2, revision),
        generation_run_id=lease,
    )
    resume.assert_awaited_once_with(manager, workspace, setup.project, setup.owner)


@pytest.mark.parametrize("change", [
    None, "owner_volume", "incarnation", "digest", "role", "epoch", "other_writer",
    "later_step", "source_guard", "bootstrap_failed", "controlled_restart", "during_stop",
    "replaced_db", "manual_restart", "after_sql",
])
async def test_interrupted_module_migration_is_the_only_recoverable_writer(
    setup, monkeypatch, change,
):
    m = _saved_module(setup, monkeypatch)
    state, manager = setup.state, setup.manager
    steps = driver._install_steps(
        m.manifest, m.files, m.lease, 1, m.revision, checkpoint_preview=False,
    )
    migration = steps[1][1]
    key = str(migration.operation_id)
    row = m.operations[key]
    row.update(state="running", phase="shell", startup_role="shell")
    del row["result"]
    for _, step in steps[2:]:
        if change != "later_step":
            del m.operations[str(step.operation_id)]
    if change == "digest":
        row["digest"] = "0" * 64
    if change == "role":
        row["startup_role"] = "build"
    if change == "epoch":
        row["epoch"] = 2
    if change == "other_writer":
        m.operations[str(uuid4())] = dict(row)
    if change == "source_guard":
        row["source_guard_failure"] = True
    if change == "bootstrap_failed":
        m.operations[str(steps[0][1].operation_id)]["result"]["exit_code"] = 1
    m.machine._save(dict(m.machine.state(), epoch=1, ready_epoch=1, operations=m.operations,
                         manifest=m.manifest.model_dump(mode="json")))
    volume = "d" * 64 if change == "owner_volume" else "a" * 64
    monkeypatch.setattr(driver, "source_volume_call", AsyncMock(return_value=volume))
    incarnation = "c" if change == "incarnation" else "b"
    m.backend.startup_incarnation = Mock(return_value=incarnation * 64)
    if change in {
        "controlled_restart", "during_stop", "manual_restart", "replaced_db", "after_sql",
    }:
        backend, dev, pg = m.backend, m.container, m.postgres
        backend._require_recovery_access = backend.prepare_capture = Mock()
        backend.resume_module_migration = lambda obj: (
            driver.DockerMachineBackend.resume_module_migration(backend, obj)
        )
        for item in (dev, pg):
            item.labels = item.attrs["Config"]["Labels"]
            item.status = "running"
            item.attrs["State"].update(Status="running", Running=True)
        def stop(timeout):
            dev.status = "exited"
            dev.attrs["State"].update(Status="exited", Running=False)

        def start():
            dev.status = "running"
            dev.attrs["State"].update(
                Status="running", Running=True, StartedAt="2026-01-01T00:00:06Z",
            )
        dev.stop, dev.start = stop, start
        driver.write_controller_json(m.path, {"epoch": 1, "services": {}})
        driver._bind_module_pair(backend, state, fresh=True, migrating=False)
        if change == "during_stop":
            dev.start = Mock(side_effect=ConnectionError())
            with pytest.raises(ConnectionError):
                driver.DockerMachineBackend.prepare_project_database_migrations(backend, 1)
            dev.start = start
        elif change == "manual_restart":
            start()
        elif change == "replaced_db":
            pg.id = pg.attrs["Id"] = "9" * 64
        else:
            driver.DockerMachineBackend.prepare_project_database_migrations(backend, 1)
        backend.startup_incarnation = Mock(return_value="f" * 64)
        if change == "after_sql":
            saved = m.machine.state()
            saved["operations"][key].update(state="completed", result={
                "operation_id": key, "state": "completed", "exit_code": 0, "timed_out": False,
            })
            m.machine._save(saved)
    protect, sql = AsyncMock(), AsyncMock()
    execute = AsyncMock(return_value=SimpleNamespace(exit_code=0, timed_out=False))
    monkeypatch.setattr(m.runtime, "guarded_execute", execute)
    monkeypatch.setattr(m.runtime, "protect_migration_sources", protect)
    monkeypatch.setattr(m.runtime, "_project_migrations", sql)
    if change != "after_sql":
        with pytest.raises(CellResourceError):
            driver.require_startup_history_clear(manager.state_store.root, state.workspace_id)
    recover = driver._reconcile_module_build(
        manager, m.runtime, state, "code", m.manifest, steps, m.files,
    )
    if change not in {None, "controlled_restart", "during_stop", "after_sql"}:
        with pytest.raises(CellResourceError):
            await recover
        sql.assert_not_awaited()
        assert "result" not in m.machine.state()["operations"][key]
        return
    assert await recover is True
    assert [call.args[2] for call in execute.await_args_list] == [step for _, step in steps[2:]]
    assert "module_install_pair" not in m.backend._metadata()
    driver.require_startup_history_clear(manager.state_store.root, state.workspace_id)
    await driver._migrate_empty_database(m.runtime, state, m.manifest, migration)
    protect.assert_awaited_once_with(state, m.files, resume=False)
    if change == "after_sql":
        sql.assert_not_awaited()
    else:
        sql.assert_awaited_once_with(state, migration, verify_applied=False)
    assert m.machine.state()["operations"][key]["result"]["exit_code"] == 0
    manager.release_generation.assert_not_awaited()


@pytest.mark.parametrize("sql_succeeds", [True, False])
async def test_empty_database_migration_journal_allows_recovery_and_replays_once(
    setup, tmp_path, monkeypatch, sql_succeeds
):
    from yleum_orchestrator.core.project_machine import MachineManifest
    from yleum_orchestrator.services import applied_migration_sources, machine_adapter
    from yleum_orchestrator.services.docker_machine_backend import DockerMachineBackend
    from yleum_orchestrator.services.machine_startup import require_startup_history_clear

    candidate, lease = uuid4(), uuid4()
    state = SimpleNamespace(workspace_id=candidate, active_generation_run_id=lease, operations=[])
    manifest = MachineManifest.model_validate({
        "version": 1,
        "services": [{"name": "app", "argv": ["node", "app.js"]}],
        "routes": [{"path": "/", "service": "app", "port": 3000}],
    })
    backend = SimpleNamespace(
        root=tmp_path / "project-machines", workspace_id=candidate, _metadata=dict, ensure=Mock()
    )
    machine = ProjectMachine(backend.root, candidate, backend, lease_epoch=lambda: 1)
    runtime = machine_adapter.MachineAdapter(setup.manager, SimpleNamespace())
    migrations = {"drizzle/0001.sql": "select 1;"}
    # Keep the real pre-SQL recovery guard and persisted machine journal. Only
    # Docker/SQL and the disposable source/DB backing stores are substitutes.
    backend.prepare_project_database_migrations = Mock(
        side_effect=lambda _: DockerMachineBackend._require_recovery_access(backend, "exec")
    )
    monkeypatch.setattr(runtime, "parts", lambda _: (machine, backend))
    monkeypatch.setattr(runtime, "_migration_inventory", AsyncMock(return_value=migrations))
    save_intent = Mock()
    apply_sql = Mock(return_value={"contract": "project-migrations-v1"})
    if not sql_succeeds:
        apply_sql.side_effect = CellResourceError("isolated database rejected migration")
    monkeypatch.setattr(applied_migration_sources, "save_migration_intent", save_intent)
    monkeypatch.setattr(machine_adapter, "run_project_migrations", apply_sql)
    req = WorkspaceAgentExecRequest(
        generation_run_id=lease,
        operation_id=uuid5(lease, "migrations"),
        fencing_epoch=1,
        expected_revision="2" * 64,
        cmd="omnia:owner-preview-migrations",
    )
    for attempt in range(2):
        if sql_succeeds:
            await driver._migrate_empty_database(runtime, state, manifest, req)
        else:
            reason = "database rejected" if attempt == 0 else "isolated migration failed"
            with pytest.raises(CellResourceError, match=reason):
                await driver._migrate_empty_database(runtime, state, manifest, req)
        require_startup_history_clear(tmp_path / "project-cells", candidate)
    row = machine.state()["operations"][str(req.operation_id)]
    assert row["startup_role"] == "shell" and row["kind"] == "request"
    assert row["result"]["exit_code"] == (0 if sql_succeeds else 1)
    receipt = runtime.migration_receipt(state, req.operation_id)
    if sql_succeeds:
        assert receipt["workspace_id"] == str(candidate)
        assert receipt["source_revision"] == req.expected_revision
    else:
        assert receipt is None
    with pytest.raises(CellFenceRejected, match="replay envelope mismatch"):
        await driver._migrate_empty_database(
            runtime, state, manifest, req.model_copy(update={"expected_revision": "a" * 64})
        )
    save_intent.assert_called_once_with(backend, migrations)
    apply_sql.assert_called_once_with(backend, migrations, verify_only=False, verify_applied=False)


def test_signed_session_uses_real_product_id_in_private_host(setup):
    from urllib.parse import parse_qs, urlsplit

    from yleum_orchestrator.routers import workspace as ws

    s = setup
    candidate = uuid4()
    result = ws._sign_draft_preview_session(
        candidate, s.project, "https://candidate.preview.example", "secret"
    )
    query = parse_qs(urlsplit(result.bootstrap_url).query)
    expires = int(query["expires"][0])
    signature = ws._max_preview_bootstrap_signature("secret", str(s.project), expires)
    assert result.workspace_id == candidate and signature == query["signature"][0]
    assert signature != ws._max_preview_bootstrap_signature("secret", str(candidate), expires)


async def test_interrupted_destroy_reconciles_then_discards_at_new_fence_without_capture(
    setup,
    tmp_path,
    monkeypatch,
):
    s = setup
    candidate, lease = uuid4(), uuid4()
    member = tmp_path / "owner-checkpoint-members" / f"{candidate}.json"
    member.parent.mkdir(mode=0o700)
    member.write_text("{}")
    state = SimpleNamespace(
        workspace_id=candidate,
        project_id=s.project,
        owner_id=s.owner,
        active_generation_run_id=lease,
        phase="indeterminate",
        fencing_epoch=3,
        last_operation_id=uuid5(lease, "retire-3"),
    )
    operations = {state.last_operation_id: SimpleNamespace(kind="destroy", status="indeterminate")}
    state.operation = operations.get

    async def reconcile(identity, mutation):
        assert identity == candidate and mutation.fencing_epoch == 4
        state.fencing_epoch = mutation.fencing_epoch
        state.last_operation_id = mutation.operation_id
        state.phase = "completed"
        operations[mutation.operation_id] = SimpleNamespace(kind="reconcile", status="completed")
        return SimpleNamespace(identity_valid=True)

    @asynccontextmanager
    async def hold(identity):
        assert identity == candidate
        yield

    manager = SimpleNamespace(
        state_store=SimpleNamespace(root=tmp_path / "cells", load=lambda _: state),
        operation_lock=SimpleNamespace(hold=hold),
        reconcile=AsyncMock(side_effect=reconcile),
        destroy_compute_without_lock=AsyncMock(),
        assert_uncreated_workspace=AsyncMock(),
        release_generation=AsyncMock(side_effect=AssertionError("failed preview cannot capture")),
        docker=SimpleNamespace(
            list_workspace_volumes=AsyncMock(return_value=[]),
            list_workspace_networks=AsyncMock(return_value=[]),
            list_workspace_containers=AsyncMock(return_value=[]),
        ),
    )
    monkeypatch.setattr(driver.nginx_writer, "unpublish", AsyncMock())
    monkeypatch.setattr(driver.ws, "_draft_preview_host", lambda _: "private-preview")
    monkeypatch.setattr(
        driver.ws,
        "_require_portable_runtime",
        lambda _: SimpleNamespace(root=tmp_path, exists=lambda _: False),
    )
    monkeypatch.setattr(driver, "_retire_controller_files", Mock())
    await driver.retire_candidate(
        manager, candidate, s.project, s.owner, lease, s.source.source_revision
    )
    call = manager.destroy_compute_without_lock.await_args
    assert call.args[0] == candidate and call.args[1].operation_id == uuid5(lease, "retire-5")
    assert call.args[1].fencing_epoch == 5 and call.kwargs["capture"] is False
    assert manager.release_generation.await_count == 0 and not member.exists()


def test_retire_removes_only_candidate_artifacts_and_credentials(tmp_path):
    candidate, canonical = uuid4(), uuid4()
    runtime = tmp_path / "project-machines"
    credential = tmp_path / "credentials"
    states = tmp_path / "states"
    manager = SimpleNamespace(
        credential_store=SimpleNamespace(root=credential),
        state_store=SimpleNamespace(workspace_path=lambda key: states / f"{key}.json"),
    )
    for key in (candidate, canonical):
        for folder in (runtime / str(key), runtime / "artifacts" / str(key)):
            folder.mkdir(mode=0o700, parents=True)
            (folder / "payload").write_bytes(b"protected")
        for folder in (
            runtime / "project-db-credentials",
            runtime / "core-runtime-credentials",
            credential,
            states,
        ):
            folder.mkdir(mode=0o700, exist_ok=True)
            (folder / f"{key}.json").write_text("private")
    driver._retire_controller_files(manager, runtime, candidate)
    for folder in (runtime, runtime / "artifacts"):
        assert (
            not (folder / str(candidate)).exists()
            and (folder / str(canonical) / "payload").is_file()
        )
    for folder in (
        runtime / "project-db-credentials",
        runtime / "core-runtime-credentials",
        credential,
        states,
    ):
        assert (
            not (folder / f"{candidate}.json").exists() and (folder / f"{canonical}.json").is_file()
        )
