import importlib
import importlib.util
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tests.test_project_machine_manifest import payload
from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.schemas.workspace import WorkspaceAgentExecRequest


def module():
    name = "yleum_orchestrator.services.machine_adapter"
    assert importlib.util.find_spec(name) is not None, "portable provider integration is missing"
    return importlib.import_module(name)


@pytest.fixture(autouse=True)
def _legacy_adapter_controller_root(tmp_path, monkeypatch):
    # Legacy unit doubles predate persistent controller state. Supply a real,
    # empty isolated root; run the actual barrier guard, never bypass it.
    adapter = module().MachineAdapter
    original = adapter.__init__

    def initialize(self, manager, settings):
        if not hasattr(manager, "state_store"):
            manager.state_store = SimpleNamespace(root=tmp_path / "controller-state")
        original(self, manager, settings)

    monkeypatch.setattr(adapter, "__init__", initialize)


@pytest.mark.parametrize("backend_image,guard,expected", [
    (None, "guard@sha256:" + "4" * 64, False),
    ("backup", "guard@sha256:" + "4" * 64, False),
    ("guard:tag", "guard:tag", False),
    ("guard@sha256:" + "4" * 64, "guard@sha256:" + "4" * 64, True),
])
def test_guarded_write_capability_is_bound_to_actual_pinned_backend(backend_image, guard, expected):
    runtime = module().MachineAdapter(
        SimpleNamespace(docker=SimpleNamespace(write_helper_image=backend_image)),
        SimpleNamespace(cell_machine_guard_image=guard),
    )
    assert runtime.capabilities()["source_write_nofollow_v1"] is expected


@pytest.mark.parametrize("mode", ["release", "default", "no_capture", "network", "recovery"])
async def test_halt_retains_trusted_only_after_successful_release_capture(tmp_path, mode):
    from unittest.mock import AsyncMock

    runtime = module().MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.exists = lambda _: True
    runtime.recovery_required = lambda _: mode == "recovery"
    runtime.checkpoint = AsyncMock(return_value="captured")
    removed = []
    records = []
    trusted = {kind: SimpleNamespace(remove=lambda **_: removed.append(True)) for kind in (
        "max-gateway", "managed-max-core", "namespace-guard", "egress-proxy",
    )}
    backend = SimpleNamespace(
        invalidate_retained_preview=lambda: None, _container=lambda: object(),
        _reconcile_recovery_helpers=lambda: None, remove=lambda: removed.append("product"),
        stop=lambda: removed.append("stopped"), stem="owned",
        client=SimpleNamespace(containers=None, networks=None),
        _lookup=lambda _, _name, kind: trusted.get(kind),
        record_retained_preview=lambda ref, **kw: records.append((ref, kw)) or True,
    )
    runtime.parts = lambda _: (SimpleNamespace(state=lambda: {"epoch": 7}), backend)
    await runtime.halt(SimpleNamespace(workspace_id=uuid4()),
                       retain_trusted=mode != "default", capture=mode != "no_capture",
                       remove_network=mode == "network")
    assert len(removed) == (1 if mode == "release" else 5)
    assert records == ([] if mode in {"no_capture", "recovery"} else [
        ("captured", {"epoch": 7, **({"retain_trusted": True} if mode == "release" else {})}),
    ])


@pytest.mark.parametrize("missing", ["development", "project-postgres"])
def test_retained_gateway_without_product_cannot_report_ready(missing):
    runtime = module().MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.exists = lambda _: True
    gateway = SimpleNamespace(status="running", reload=lambda: None, attrs={
        "NetworkSettings": {"Networks": {"internal": {"IPAddress": "10.0.0.1"}}},
    })
    running = SimpleNamespace(status="running", reload=lambda: None, attrs={})
    backend = SimpleNamespace(
        client=SimpleNamespace(containers=None), stem="owned", internal_network="internal",
        _lookup=lambda _, _name, kind: (
            gateway if kind == "max-gateway" else None if kind == missing else running
        ),
    )
    runtime.parts = lambda _: (None, backend)
    assert runtime.preview(SimpleNamespace(workspace_id=uuid4())) == ("stopped", "10.0.0.1")


@pytest.mark.parametrize("fault", [
    "healthy", "restart", "missing", "corrupt", "array", "null", "incomplete",
    "symlink", "unsafe_mode", "foreign_gateway", "unverified_identity",
])
def test_preview_requires_current_owner_boundary_incarnation(tmp_path, fault):
    from yleum_orchestrator.core.cell_resources import CellIdentityConflict
    from yleum_orchestrator.services.docker_machine_backend import DockerMachineBackend
    from yleum_orchestrator.services.project_machine import write_controller_json

    runtime = module().MachineAdapter(SimpleNamespace(), SimpleNamespace())
    state = SimpleNamespace(workspace_id=uuid4())
    runtime.exists = lambda _: True
    gateway = SimpleNamespace(id="same-gateway", status="running", reload=lambda: None, attrs={
        "State": {"StartedAt": "2026-10-18T01:00:00Z"}, "Image": "sha256:" + "a" * 64,
        "Config": {"Labels": {"kind": "max-gateway"}}, "HostConfig": {"Privileged": False},
        "Mounts": [], "NetworkSettings": {"Networks": {"internal": {"IPAddress": "10.0.0.1"}}},
    })
    core = SimpleNamespace(status="running", reload=lambda: None, attrs={
        "Config": {"Env": ["OMNIA_OWNER_PREVIEW=1"]},
    })
    backend = SimpleNamespace(
        client=SimpleNamespace(containers=None), stem="owned", internal_network="internal",
        labels=lambda kind: {"kind": kind},
        _lookup=lambda _, _name, kind: gateway if kind == "max-gateway" else core,
    )
    backend.trusted_container_identity = lambda item, kind: (
        DockerMachineBackend.trusted_container_identity(backend, item, kind)
    )
    runtime.parts = lambda _: (None, backend)
    stamp = runtime.root / "owner-boundary-runtime" / f"{state.workspace_id}.json"
    write_controller_json(stamp, {
        "digest": "b" * 64, "gateway": backend.trusted_container_identity(gateway, "max-gateway"),
    })
    if fault == "restart":
        # Docker ID survives restart, while its injected runtime tmpfs does not.
        gateway.attrs["State"]["StartedAt"] = "2026-10-18T02:00:00Z"
    elif fault == "missing":
        stamp.unlink()
    elif fault in {"corrupt", "array", "null", "incomplete"}:
        stamp.write_text({"corrupt": "{", "array": "[]", "null": "null",
                          "incomplete": '{"gateway":{}}'}[fault], encoding="utf-8")
    elif fault == "symlink":
        target = tmp_path / "foreign-stamp.json"
        stamp.rename(target)
        stamp.symlink_to(target)
    elif fault == "unsafe_mode":
        stamp.chmod(0o666)
    elif fault == "foreign_gateway":
        gateway.attrs["Config"]["Labels"]["kind"] = "foreign"
    elif fault == "unverified_identity":
        gateway.attrs["State"]["StartedAt"] = ""
    if fault == "foreign_gateway":
        with pytest.raises(CellIdentityConflict):
            runtime.preview(state)
    else:
        assert runtime.preview(state) == (
            "running" if fault == "healthy" else "stopped", "10.0.0.1",
        )


async def test_build_executes_manifest_bootstrap_build_and_test_argv_in_order(tmp_path):
    api = module()
    commands = []

    class Machine:
        async def ensure(self, manifest, mutation):
            pass

        async def exec_start(self, argv, cwd, mutation):
            commands.append((argv, cwd))
            return str(mutation.operation_id)

        async def exec_status(self, operation, mutation):
            return SimpleNamespace(state="completed", exit_code=0, output="passed")

        async def request_start(self, mutation, **kwargs):
            return None

        async def request_heartbeat(self, mutation, **kwargs):
            pass

        async def request_finish(self, mutation, result):
            return result

    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda state: (Machine(), object())
    value = payload()
    value["tasks"].insert(
        1, {"name": "compile", "role": "build", "argv": ["go", "build", "./..."], "cwd": "backend"}
    )
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(),
        fencing_epoch=7,
        expected_revision="a" * 64,
        cmd="omnia:build",
        task_role="build",
    )
    result = await runtime.execute(
        SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(value), request
    )
    assert result.exit_code == 0
    assert commands == [
        (["sh", "install.sh"], "."),
        (["go", "build", "./..."], "backend"),
        (["python", "-m", "unittest"], "."),
    ]


async def test_publication_checkpoint_can_capture_only_release_workspace_without_replacing_recovery(
    tmp_path, monkeypatch
):
    api = module()
    from yleum_orchestrator.services.machine_environment import MachineEnvironmentRef

    workspace_id = uuid4()
    manifest = MachineManifest.model_validate(payload())
    captured = {}
    reference = MachineEnvironmentRef(
        workspace_id=workspace_id,
        image_id="sha256:" + "a" * 64,
        artifact_ref="b" * 32 + ".tar",
        sha256="c" * 64,
        size=1,
        base_image="base",
        manifest_digest=manifest.digest(),
        volumes=(),
        manifest=manifest,
    )

    class Store:
        def __init__(self, *_args, **_kwargs):
            pass

        def capture(self, **kwargs):
            captured.update(kwargs)
            return reference

    backend = SimpleNamespace(
        base_image="base",
        disk_bytes=1024,
        metadata_path=tmp_path / "machine.json",
        _container=lambda: object(),
        _metadata=lambda: {"environment_ref": None},
        snapshot_volume_names=lambda _manifest: (_ for _ in ()).throw(
            AssertionError("warm publication must use its explicit volume set")
        ),
    )
    runtime = api.MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "state")),
        SimpleNamespace(),
    )
    runtime.exists = lambda _workspace_id: True
    runtime.parts = lambda _state: (
        SimpleNamespace(state=lambda: {"manifest": manifest.model_dump(mode="json")}),
        backend,
    )
    monkeypatch.setattr(api, "MachineEnvironmentStore", Store)
    monkeypatch.setattr(
        api,
        "write_controller_json",
        lambda *_args: (_ for _ in ()).throw(
            AssertionError("partial publication capture must not replace recovery checkpoint")
        ),
    )

    result = await runtime.checkpoint(
        SimpleNamespace(workspace_id=workspace_id),
        volumes=("release-workspace",),
        persist=False,
    )

    assert result == reference
    assert captured["volumes"] == ("release-workspace",)


@pytest.mark.parametrize("role_protocol", [None, 1], ids=["legacy_unproved", "reconciled"])
async def test_persisted_checkpoint_role_provenance_requires_current_database_protocol(
    tmp_path,
    monkeypatch,
    role_protocol,
):
    import json
    from unittest.mock import AsyncMock

    from yleum_orchestrator.routers import workspace
    from yleum_orchestrator.services.machine_environment import MachineEnvironmentRef
    from yleum_orchestrator.services.published_machine_backend import PublishedMachineBackend

    api = module()
    workspace_id = uuid4()
    manifest = MachineManifest.model_validate(payload())
    metadata = {"environment_revision": "old", "environment_schema_digest": "old"}
    if role_protocol is not None:
        metadata["project_database_role_protocol"] = role_protocol
    else:
        metadata["environment_project_db_role_protocol"] = 1
    reference = MachineEnvironmentRef(
        workspace_id=workspace_id,
        image_id="sha256:" + "a" * 64,
        artifact_ref="b" * 32 + ".tar",
        sha256="c" * 64,
        size=1,
        base_image="base",
        manifest_digest=manifest.digest(),
        volumes=(),
        manifest=manifest,
    )

    class Store:
        def __init__(self, *args, **kwargs):
            pass

        def capture(self, **kwargs):
            return reference

    backend = SimpleNamespace(
        base_image="base",
        disk_bytes=1024,
        workspace_volume="owned-source",
        metadata_path=tmp_path / "docker.json",
        _container=lambda: object(),
        _metadata=lambda: dict(metadata),
        snapshot_volume_names=lambda _: (),
    )
    adapter = api.MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "state")), SimpleNamespace()
    )
    adapter.exists = lambda _: True
    adapter.parts = lambda _: (
        SimpleNamespace(state=lambda: {"manifest": manifest.model_dump(mode="json")}),
        backend,
    )
    monkeypatch.setattr(api, "MachineEnvironmentStore", Store)
    monkeypatch.setattr(
        workspace,
        "_read_agent_workspace_files",
        AsyncMock(return_value={"README.md": "retained source"}),
    )
    monkeypatch.setattr(PublishedMachineBackend, "schema_digest", lambda _: "a" * 64)
    await adapter.checkpoint(SimpleNamespace(workspace_id=workspace_id))
    saved = json.loads(backend.metadata_path.read_text())
    assert saved["environment_revision"] != "old"
    assert saved["environment_schema_digest"] == "a" * 64
    if role_protocol == 1:
        assert saved["environment_project_db_role_protocol"] == 1
    else:
        assert "environment_project_db_role_protocol" not in saved


@pytest.mark.parametrize("activation_fails", [False, True])
async def test_full_build_bootstraps_before_ast_but_never_executes_fast_check(
    tmp_path, activation_fails,
):
    from unittest.mock import AsyncMock

    api = module()
    commands = []

    class Machine:
        async def ensure(self, manifest, mutation):
            pass

        async def request_start(self, mutation, **kwargs):
            return None

        async def request_heartbeat(self, mutation, **kwargs):
            pass

        async def request_finish(self, mutation, result):
            return result

        async def exec_start(self, argv, cwd, mutation):
            commands.append(argv)
            return str(mutation.operation_id)

        async def exec_status(self, operation, mutation):
            return SimpleNamespace(state="completed", exit_code=0, output="passed" + "x" * 16000)

    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda state: (Machine(), object())
    runtime._project_migrations = AsyncMock(return_value={"contract": "project-migrations-v1"})
    runtime._store_migration_receipt = lambda *_: None
    from yleum_orchestrator.services.machine_services import MachineServiceFailed

    runtime._activate_runtime = AsyncMock(
        side_effect=MachineServiceFailed("service web readiness failed: missing build")
        if activation_fails else None
    )
    value = payload()
    value["tasks"] = [
        {"name": "install", "role": "bootstrap", "argv": ["pnpm", "install"]},
        {"name": "types", "role": "fast_check", "argv": ["pnpm", "typecheck"]},
        {"name": "build", "role": "full_build", "argv": ["pnpm", "build"]},
        {"name": "final-test", "role": "full_build", "argv": ["pnpm", "test"]},
    ]
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(),
        fencing_epoch=7,
        expected_revision="a" * 64,
        cmd="omnia:full_build",
        task_role="full_build",
    )

    result = await runtime.execute(
        SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(value), request
    )

    assert result.exit_code == (1 if activation_fails else 0)
    if activation_fails:
        assert "[final-test] passed" in result.output
        assert result.output.startswith("service web readiness failed: missing build")
        assert 4096 < len(result.output) <= 24000
    assert commands[0] == ["pnpm", "install"]
    assert commands[1] == ["node", "-e", api.REACT_EFFECT_CONTRACT_JS]
    assert commands[2:] == [["pnpm", "build"], ["pnpm", "test"]]
    runtime._activate_runtime.assert_awaited_once()
    assert runtime._project_migrations.await_count == 2


@pytest.mark.parametrize("install_exit", [0, 1])
async def test_fresh_fast_check_installs_before_ast_and_replays_receipt(install_exit):
    from unittest.mock import AsyncMock

    api = module()
    commands = []
    stored = None

    async def start(argv, cwd, mutation):
        commands.append((argv, cwd, mutation.operation_id))
        return str(mutation.operation_id)

    async def result(operation, mutation):
        argv = commands[-1][0]
        if argv[0] == "pnpm" and argv[1] == "install":
            code = install_exit
        elif argv[0] == "node":
            code = 0 if commands[0][0] == ["pnpm", "install", "--frozen-lockfile"] else 1
        else:
            code = 0
        return SimpleNamespace(state="completed", exit_code=code, output="phase result")

    async def finish(mutation, result):
        nonlocal stored
        stored = result
        return result

    machine = SimpleNamespace(
        ensure=AsyncMock(), request_start=AsyncMock(side_effect=lambda *a, **kw: stored),
        request_heartbeat=AsyncMock(), request_finish=finish, exec_start=start, exec_status=result,
    )
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda _: (machine, object())
    runtime._migration_dependency_gap = AsyncMock(return_value=None)
    runtime._project_migrations = AsyncMock()
    value = payload()
    value["tasks"] = [
        {"name": "install", "role": "bootstrap", "argv": ["pnpm", "install", "--frozen-lockfile"]},
        {"name": "types", "role": "fast_check", "argv": ["pnpm", "typecheck"]},
        {"name": "unit-test", "role": "fast_check", "argv": ["pnpm", "test:unit"]},
        {"name": "build", "role": "full_build", "argv": ["pnpm", "build"]},
    ]
    manifest = MachineManifest.model_validate(value)
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:fast_check", task_role="fast_check",
    )
    first = await runtime.execute(SimpleNamespace(workspace_id=uuid4()), manifest, request)
    assert first.exit_code == install_exit
    assert [argv for argv, _, _ in commands] == (
        [["pnpm", "install", "--frozen-lockfile"]] if install_exit else [
            ["pnpm", "install", "--frozen-lockfile"],
            ["node", "-e", api.REACT_EFFECT_CONTRACT_JS], ["pnpm", "typecheck"],
            ["pnpm", "test:unit"],
        ]
    )
    count = len(commands)
    replayed = await runtime.execute(SimpleNamespace(workspace_id=uuid4()), manifest, request)
    assert replayed == first
    assert len(commands) == count
    runtime._project_migrations.assert_not_awaited()


async def test_full_build_migration_failure_never_builds_or_activates():
    from unittest.mock import AsyncMock

    from yleum_orchestrator.core.cell_resources import CellResourceError

    api = module()
    machine = SimpleNamespace(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_finish=AsyncMock(side_effect=lambda _mutation, result: result),
        exec_start=AsyncMock(),
    )
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda _: (machine, object())
    runtime._project_migrations = AsyncMock(side_effect=CellResourceError("pending SQL failed"))
    runtime._activate_runtime = AsyncMock()
    value = payload()
    value["tasks"] = [{"name": "build", "role": "full_build", "argv": ["pnpm", "build"]}]
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:full_build", task_role="full_build",
    )
    result = await runtime.execute(
        SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(value), request
    )
    assert result.exit_code == 1
    assert "pending SQL failed" in result.output
    machine.exec_start.assert_not_awaited()
    runtime._activate_runtime.assert_not_awaited()


async def test_fast_check_missing_database_dependency_is_feedback_before_commands():
    from unittest.mock import AsyncMock

    api = module()
    machine = SimpleNamespace(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_finish=AsyncMock(side_effect=lambda _mutation, result: result),
        exec_start=AsyncMock(),
    )
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda _: (machine, object())
    runtime._migration_dependency_gap = AsyncMock(
        return_value="absent product table public.max_users",
    )
    runtime._project_migrations = AsyncMock()
    value = payload()
    value["tasks"] = [{"name": "types", "role": "fast_check", "argv": ["pnpm", "typecheck"]}]
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:fast_check", task_role="fast_check",
    )
    result = await runtime.execute(
        SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(value), request,
    )
    assert result.exit_code == 1
    assert "public.max_users" in result.output
    machine.exec_start.assert_not_awaited()
    runtime._project_migrations.assert_not_awaited()


@pytest.mark.parametrize("recovers", [True, False])
async def test_fast_check_settles_reader_denial_after_request_journal(
    monkeypatch, tmp_path, recovers,
):
    from yleum_orchestrator.services import generation_reader_inventory as readers

    api = module()
    workspace_id = uuid4()
    state = SimpleNamespace(workspace_id=workspace_id)
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:fast_check", task_role="fast_check",
    )
    value = payload()
    value["tasks"] = [{"name": "types", "role": "fast_check", "argv": ["pnpm", "typecheck"]}]
    manifest = MachineManifest.model_validate(value)
    commands = []
    checks = []
    now = 0.0

    def guard():
        if now == 0 or not recovers:
            raise readers.ReaderInventoryUnavailable("reader inventory is incompatible or stale")

    def wait(seconds):
        nonlocal now
        now += seconds

    def start(argv, cwd, operation_id):
        return readers.reader_dispatch(lambda: commands.append((argv, cwd, operation_id)) or "exec")

    backend = SimpleNamespace(
        ensure=lambda *_: None, exec_start=start,
        exec_status=lambda _: {"running": False, "exit_code": 0, "output": "verified"},
    )
    machine = api.ProjectMachine(tmp_path, workspace_id, backend, lease_epoch=lambda: 7)
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda _: (machine, backend)

    async def dependency_check(_state):
        journal = machine.state()["operations"]
        assert list(journal) == [str(request.operation_id)]
        assert journal[str(request.operation_id)]["phase"] == "fast_check"
        return await api.machine_effect(readers.reader_dispatch, lambda: checks.append("catalog"))

    monkeypatch.setattr(runtime, "_migration_dependency_gap", dependency_check)
    monkeypatch.setattr(readers, "require_if_configured", guard)
    monkeypatch.setattr(readers, "monotonic", lambda: now)
    monkeypatch.setattr(readers, "_wait_for_dispatch_retry", lambda _, seconds: wait(seconds))

    if not recovers:
        with pytest.raises(readers.ReaderInventoryUnavailable):
            await runtime.execute(state, manifest, request)
        journal = machine.state()["operations"]
        assert list(journal) == [str(request.operation_id)]
        parent = journal[str(request.operation_id)]
        assert parent["state"] == "failed" and parent["result"]["exit_code"] == 1
        assert checks == commands == []
        return

    result = await runtime.execute(state, manifest, request)
    assert result.exit_code == 0 and now == 1
    assert checks == ["catalog"]
    assert [argv[:2] for argv, _, _ in commands] == [["node", "-e"], ["pnpm", "typecheck"]]
    journal = machine.state()["operations"]
    assert journal[str(request.operation_id)]["state"] == "completed"
    assert all(journal[operation_id]["state"] == "completed" for _, _, operation_id in commands)


def test_capabilities_advertise_dedicated_project_postgres():
    capabilities = module().MachineAdapter(SimpleNamespace(), SimpleNamespace()).capabilities()
    assert capabilities["portable_machine"] is True
    assert capabilities["dedicated_postgres"] is True
    assert capabilities["database_url_env"] == "DATABASE_URL"
    assert capabilities["database_admin"] == "runtime-crud"


def test_capabilities_never_advertise_protected_database_or_encrypted_crud():
    settings = SimpleNamespace(cell_data_vault_address="https://vault.example.test")
    runtime = module().MachineAdapter(SimpleNamespace(), settings)
    runtime.parts = lambda _state: pytest.fail("capabilities must not inspect workspace policy")
    capabilities = runtime.capabilities()
    assert capabilities["database_admin"] == "runtime-crud"
    assert "secure_data_crud" not in capabilities


async def test_legacy_build_without_build_or_test_work_is_not_successful(tmp_path):
    api = module()
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    value = payload()
    value["tasks"] = []
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(),
        fencing_epoch=7,
        expected_revision="a" * 64,
        cmd="omnia:build",
        task_role="build",
    )
    with pytest.raises(ValueError, match="declared build or test task"):
        await runtime.execute(
            SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(value), request
        )


async def test_explicit_legacy_restore_clears_marker_only_selection(tmp_path):
    from yleum_orchestrator.services.machine_identity import is_portable_workspace
    from yleum_orchestrator.services.project_machine import write_controller_json

    api = module()
    workspace = uuid4()
    manager = SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "states"))
    runtime = api.MachineAdapter(manager, SimpleNamespace())
    path = runtime.root / str(workspace) / "machine.json"
    write_controller_json(path.parent / "portable.json", {"workspace_id": str(workspace)})
    runtime.parts = lambda state: (
        SimpleNamespace(path=path),
        SimpleNamespace(metadata_path=path.parent / "docker.json"),
    )
    assert is_portable_workspace(manager.state_store.root, workspace)
    await runtime.restore_payload(SimpleNamespace(workspace_id=workspace), None)
    assert not is_portable_workspace(manager.state_store.root, workspace)


async def test_halt_failed_quiesce_preserves_rootfs_without_recapturing(tmp_path):
    from unittest.mock import AsyncMock

    api = module()
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.exists = lambda workspace: True
    runtime.checkpoint = AsyncMock(side_effect=AssertionError("failed state must not be captured"))
    events = []
    backend = SimpleNamespace(
        invalidate_retained_preview=lambda: None,
        _metadata=lambda: {"quiesce_state": "failed"},
        _reconcile_recovery_helpers=lambda: events.append("helpers-confirmed-dead"),
        stop=lambda: events.append("stop-preserve-rootfs"),
        remove=lambda: events.append("remove"),
        _lookup=lambda *args: None,
        stem="owned",
        client=SimpleNamespace(containers=None),
    )
    runtime.parts = lambda state: (None, backend)
    await runtime.halt(SimpleNamespace(workspace_id=uuid4()))
    assert events == ["helpers-confirmed-dead", "stop-preserve-rootfs"]


@pytest.mark.parametrize("initial_ensure", [False, True])
@pytest.mark.parametrize("metadata_file", [False, True])
async def test_preview_before_materialization_rejects_without_runtime_or_source_effects(
    tmp_path, initial_ensure, metadata_file,
):
    from unittest.mock import AsyncMock, Mock

    from tests.test_docker_machine_backend import backend as real_backend
    from yleum_orchestrator.core.cell_resources import CellPreviewNotMaterialized
    from yleum_orchestrator.services.project_machine import ProjectMachine, write_controller_json

    runtime = module().MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "states")), SimpleNamespace(),
    )
    workspace_id = uuid4()
    actual = real_backend(tmp_path / "metadata", workspace_id=workspace_id)
    if metadata_file:
        write_controller_json(actual.metadata_path, {})
    backend = SimpleNamespace(
        _metadata=actual._metadata, _container=Mock(return_value=None),
        ensure=Mock(side_effect=AssertionError("no implicit materialization")),
        start_service=Mock(side_effect=AssertionError("no service launch")),
    )
    machine = ProjectMachine(tmp_path / "machines", workspace_id, backend, lease_epoch=lambda: None)
    if initial_ensure:
        write_controller_json(machine.path, {
            "workspace_id": str(workspace_id), "epoch": 1, "cancelled_epoch": 0,
            "ready_epoch": None, "operations": {},
        })
    runtime.parts = lambda _: (machine, backend)
    runtime.checkpoint = AsyncMock(side_effect=AssertionError("no checkpoint"))
    runtime._start_boundary = Mock(side_effect=AssertionError("no gateway launch"))
    guest = tmp_path / "guest-manifest.json"
    guest.write_text('{"untrusted":"never bootstrap from guest source"}', encoding="utf-8")
    before = machine.path.read_bytes() if machine.path.exists() else None

    with pytest.raises(CellPreviewNotMaterialized, match="first successful build"):
        await runtime.resume_preview(SimpleNamespace(workspace_id=workspace_id))

    assert (machine.path.read_bytes() if machine.path.exists() else None) == before
    assert guest.read_text(encoding="utf-8") == '{"untrusted":"never bootstrap from guest source"}'
    backend.ensure.assert_not_called()
    backend.start_service.assert_not_called()
    runtime.checkpoint.assert_not_called()
    runtime._start_boundary.assert_not_called()


@pytest.mark.parametrize("evidence", [
    "ready", "operations", "retained", "container", "epoch", "null-manifest", "invalid-manifest",
    "metadata-extra", "metadata-null", "metadata-list", "metadata-services", "epoch-bool",
])
async def test_missing_or_invalid_preview_manifest_does_not_hide_integrity_failure(
    tmp_path, evidence,
):
    from unittest.mock import Mock

    from yleum_orchestrator.core.cell_resources import (
        CellIdentityConflict,
        CellPreviewNotMaterialized,
    )
    from yleum_orchestrator.services.project_machine import ProjectMachine, write_controller_json

    runtime = module().MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "states")), SimpleNamespace(),
    )
    workspace_id = uuid4()
    metadata = {
        "retained": {"environment_ref": "retained"},
        "metadata-extra": {"unknown": {}},
        "metadata-null": {"services": None},
        "metadata-list": {"exec_pids": []},
        "metadata-services": {"services": {"web": {}}},
    }.get(evidence, {})
    backend = SimpleNamespace(
        _metadata=Mock(return_value=metadata),
        _container=Mock(return_value=object() if evidence == "container" else None),
        ensure=Mock(side_effect=AssertionError("no repair from incomplete controller metadata")),
    )
    machine = ProjectMachine(tmp_path / "machines", workspace_id, backend, lease_epoch=lambda: None)
    saved = {
        "workspace_id": str(workspace_id), "epoch": "corrupt" if evidence == "epoch" else 7,
        "cancelled_epoch": 0, "ready_epoch": 7 if evidence == "ready" else None,
        "operations": {"previous": {}} if evidence == "operations" else {},
    }
    if evidence == "epoch-bool":
        saved["epoch"] = True
    if evidence in {"null-manifest", "invalid-manifest"}:
        saved["manifest"] = None if evidence == "null-manifest" else {}
    write_controller_json(machine.path, saved)
    before = machine.path.read_bytes()
    runtime.parts = lambda _: (machine, backend)

    with pytest.raises((CellIdentityConflict, ValueError)) as failure:
        await runtime.resume_preview(SimpleNamespace(workspace_id=workspace_id))

    assert not isinstance(failure.value, CellPreviewNotMaterialized)
    assert machine.path.read_bytes() == before
    backend.ensure.assert_not_called()


@pytest.mark.parametrize("receipt_valid", [False, True])
@pytest.mark.parametrize("state_changed", [False, True])
async def test_preview_resume_uses_only_consumed_halt_receipt(
    tmp_path, monkeypatch, receipt_valid, state_changed
):
    import json
    from unittest.mock import AsyncMock

    from tests.test_docker_machine_backend import retained_preview_fixture
    from yleum_orchestrator.core.cell_resources import CellIdentityConflict

    api = module()
    backend, reference, *_ = retained_preview_fixture(tmp_path)
    runtime = api.MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "states")), SimpleNamespace()
    )
    machine_path = tmp_path / "machine.json"
    machine_path.write_text(
        json.dumps(
            {
                "manifest": reference.manifest.model_dump(mode="json"),
                "epoch": 7,
                "ready_epoch": 3,
            }
        ),
        encoding="utf-8",
    )
    machine = SimpleNamespace(
        path=machine_path,
        state=lambda: json.loads(machine_path.read_text(encoding="utf-8")),
    )
    runtime.parts = lambda _: (machine, backend)
    events = []

    def consume(*_, **kwargs):
        assert kwargs == {"epoch": 7}
        events.append("consume")
        return receipt_valid

    monkeypatch.setattr(backend, "consume_retained_preview", consume)
    monkeypatch.setattr(backend, "ensure", lambda *_: events.append("ensure"))
    monkeypatch.setattr(backend, "start_service", lambda *_: events.append("service"))
    monkeypatch.setattr(backend, "service_status", lambda *_, **kw: {"ready": True})
    monkeypatch.setattr(api.MachineEnvironmentStore, "restore", lambda *_args, **_kwargs:
                        events.append("restore"))
    def boundary(*_):
        assert json.loads(machine_path.read_text(encoding="utf-8"))["ready_epoch"] == 3
        events.append("boundary")
        if state_changed:
            changed = json.loads(machine_path.read_text(encoding="utf-8"))
            changed["epoch"] = 8
            machine_path.write_text(json.dumps(changed), encoding="utf-8")

    runtime._start_boundary = boundary
    runtime.checkpoint = AsyncMock(side_effect=AssertionError("resume must not recapture"))
    if state_changed:
        with pytest.raises(CellIdentityConflict, match="state changed"):
            await runtime.resume_preview(SimpleNamespace(workspace_id=backend.workspace_id))
    else:
        await runtime.resume_preview(SimpleNamespace(workspace_id=backend.workspace_id))
    assert events == ["consume", *([] if receipt_valid else ["restore"]),
                      "ensure", "service", "service", "boundary"]
    completed = json.loads(machine_path.read_text(encoding="utf-8"))
    assert completed["ready_epoch"] == (3 if state_changed else 7)
    assert completed["epoch"] == (8 if state_changed else 7)


@pytest.mark.parametrize("failure", [None, "capture", "teardown", "no_capture", "already_absent"])
@pytest.mark.parametrize("retain_trusted", [False, True])
async def test_halt_certifies_retained_volumes_only_after_complete_capture_and_teardown(
    tmp_path, failure, retain_trusted,
):
    from unittest.mock import AsyncMock

    api = module()
    events = []
    reference = object()
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.exists = lambda _: True
    runtime.recovery_required = lambda _: False

    async def checkpoint(_):
        events.append("capture")
        if failure == "capture":
            raise RuntimeError("capture failed")
        return reference

    def remove():
        events.append("teardown")
        if failure == "teardown":
            raise RuntimeError("teardown failed")

    def record(ref, *, epoch, **options):
        assert ref is reference and epoch == 7
        assert options == ({"retain_trusted": True} if retain_trusted else {})
        assert events[-1] == "teardown"
        events.append("receipt")
        return True

    backend = SimpleNamespace(
        invalidate_retained_preview=lambda: events.append("invalidate"),
        _container=lambda: None if failure == "already_absent" else object(),
        _reconcile_recovery_helpers=lambda: None,
        remove=remove, _lookup=lambda *_: None, record_retained_preview=record,
        stem="owned", client=SimpleNamespace(containers=None),
    )
    runtime.parts = lambda _: (SimpleNamespace(state=lambda: {"epoch": 7}), backend)
    runtime.checkpoint = AsyncMock(side_effect=checkpoint)
    if failure in {"capture", "teardown"}:
        with pytest.raises(RuntimeError, match="failed"):
            await runtime.halt(SimpleNamespace(workspace_id=uuid4()), retain_trusted=retain_trusted)
        assert "receipt" not in events and events[0] == "invalidate"
    else:
        await runtime.halt(SimpleNamespace(workspace_id=uuid4()), capture=failure != "no_capture",
                           retain_trusted=retain_trusted)
        expected = ["invalidate", *([] if failure == "no_capture" else ["capture"]), "teardown"]
        if failure is None:
            expected.append("receipt")
        assert events == expected


@pytest.mark.parametrize("elapsed", [250, 300])
async def test_plain_shell_keeps_original_deadline_after_admission(monkeypatch, elapsed):
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from yleum_orchestrator.services import generation_reader_inventory as readers

    api = module()
    now = 0
    starts = []

    async def start(argv, cwd, mutation):
        starts.append((now, argv))
        return "shell-exec"

    async def status(operation, mutation):
        nonlocal now
        assert operation == "shell-exec"
        assert now < 300, "polled the shell beyond its original deadline"
        now = 300
        return SimpleNamespace(state="running", output="")

    machine = SimpleNamespace(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_heartbeat=AsyncMock(),
        exec_start=start, exec_status=status, exec_terminate=AsyncMock(),
        request_finish=AsyncMock(side_effect=lambda _mutation, result: result),
    )
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())
    runtime.parts = lambda _: (machine, object())
    monkeypatch.setattr(readers, "monotonic", lambda: now)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: now))
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="echo nutrition", timeout_seconds=300,
    )
    with readers.command_reader_dispatch_wait(
        None, remaining=lambda seconds: seconds, deadline=300,
    ):
        now = elapsed
        before = datetime.now(UTC)
        result = await runtime.execute(
            SimpleNamespace(workspace_id=uuid4()), MachineManifest.model_validate(payload()),
            request,
        )
        after = datetime.now(UTC)

    remaining = 300 - elapsed
    journal_deadline = machine.request_start.await_args.kwargs["deadline_at"]
    assert (journal_deadline - after).total_seconds() <= remaining
    assert (journal_deadline - before).total_seconds() >= remaining
    assert result.timed_out and result.exit_code == 124
    assert result.start_timed_out is (not remaining)
    assert starts == ([(250, ["sh", "-lc", request.cmd])] if remaining else [])
    assert machine.exec_terminate.await_count == (1 if remaining else 0)


@pytest.mark.parametrize("budget", [600, 900])
@pytest.mark.parametrize("role", ["build", "fast_check"])
async def test_sequential_install_build_share_one_request_budget(monkeypatch, budget, role):
    from unittest.mock import AsyncMock

    api = module()
    clock = [0]
    started = []
    command_names = []
    cancelled = []

    class Machine:
        async def ensure(self, manifest, mutation):
            pass

        async def exec_start(self, argv, cwd, mutation):
            started.append(clock[0])
            command_names.append(argv[1])
            return len(started)

        async def exec_status(self, operation, mutation):
            name = command_names[operation - 1]
            duration = 500 if name == "bootstrap" else 200 if name in {"build", "fast_check"} else 0
            complete = clock[0] - started[operation - 1] >= duration
            return SimpleNamespace(
                state="completed" if complete else "running", exit_code=0, output="real work"
            )

        async def exec_terminate(self, operation, mutation, *, grace_seconds):
            cancelled.append(clock[0])

        async def request_start(self, mutation, **kwargs):
            return None

        async def request_heartbeat(self, mutation, **kwargs):
            pass

        async def request_finish(self, mutation, result):
            return result

    async def tick(_seconds):
        clock[0] += 100

    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(api.asyncio, "sleep", tick)
    runtime = api.MachineAdapter(
        SimpleNamespace(), SimpleNamespace(cell_machine_command_grace_seconds=20)
    )
    runtime.parts = lambda state: (Machine(), object())
    runtime._migration_dependency_gap = AsyncMock(return_value=None)
    value = payload()
    value["tasks"] = [
        {"name": task, "role": task, "argv": ["pnpm" if role == "fast_check" else "sh", task],
         "timeout_seconds": 900}
        for task in ("bootstrap", role, "test")
    ]
    result = await runtime.execute(
        SimpleNamespace(workspace_id=uuid4()),
        MachineManifest.model_validate(value),
        WorkspaceAgentExecRequest(
            generation_run_id=uuid4(),
            fencing_epoch=7,
            expected_revision="a" * 64,
            cmd=f"omnia:{role}",
            task_role=role,
            timeout_seconds=budget,
        ),
    )
    if budget == 600:
        assert result.timed_out and result.exit_code == 124
        assert started == ([0, 500] if role == "build" else [0, 500, 500])
        assert cancelled == [600]
    else:
        assert not result.timed_out and result.exit_code == 0
        assert started == ([0, 500, 700] if role == "build" else [0, 500, 500])
        assert cancelled == []


async def test_apply_total_timeout_drains_then_cleans_up(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    api = module()
    monkeypatch.setattr(api, "MACHINE_APPLY_TIMEOUT_SECONDS", 0.01, raising=False)
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())

    async def slow(*args):
        await asyncio.sleep(1)

    runtime._apply = slow
    runtime.halt = AsyncMock()
    result = await runtime.apply(
        SimpleNamespace(workspace_id=uuid4()),
        MachineManifest.model_validate(payload()), SimpleNamespace()
    )
    assert result.timed_out and result.exit_code == 124
    runtime.halt.assert_awaited_once()
    assert runtime.halt.await_args.kwargs == {"capture": False}


async def test_apply_shielded_readiness_uses_remaining_budget_and_cleanup_reserve(monkeypatch):
    import http.client

    from yleum_orchestrator.services import project_machine

    api = module()
    clock = [0.0]
    events = []
    fake_time = SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds)
    )
    monkeypatch.setattr(api, "time", fake_time)
    monkeypatch.setattr(project_machine, "time", fake_time, raising=False)

    class Connection:
        def __init__(self, *args, **kwargs):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return SimpleNamespace(status=503, read=lambda _: b"")

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", Connection)
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())

    async def late_boundary(*args):
        clock[0] = 860  # Only10s work left;30s is reserved for stopping resources.
        try:
            await project_machine.machine_effect(
                runtime._wait_http,
                SimpleNamespace(status="running", reload=lambda: None),
                "127.0.0.1",
                "/api/health",
                expected=200,
                timeout=120,
            )
        finally:
            events.append("helper-finished")

    async def cleanup(state, *, capture):
        assert not capture
        events.append("cleanup")

    runtime._apply = late_boundary
    runtime.halt = cleanup
    result = await runtime.apply(
        SimpleNamespace(workspace_id=uuid4()),
        MachineManifest.model_validate(payload()), SimpleNamespace()
    )
    assert result.exit_code == 124 and result.timed_out
    assert clock[0] == pytest.approx(870)
    assert events == ["helper-finished", "cleanup"]


async def test_apply_timeout_cleans_up_after_shielded_helper_raises(monkeypatch):
    import asyncio
    import threading

    from yleum_orchestrator.core.cell_resources import CellResourceError
    from yleum_orchestrator.services.project_machine import machine_effect

    api = module()
    monkeypatch.setattr(api, "MACHINE_APPLY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(api, "MACHINE_APPLY_CLEANUP_RESERVE_SECONDS", 0, raising=False)
    release = threading.Event()
    events = []
    runtime = api.MachineAdapter(SimpleNamespace(), SimpleNamespace())

    def failing_helper():
        assert release.wait(2), "test did not release the shielded helper"
        events.append("helper-failed")
        raise CellResourceError("late boundary readiness failure")

    async def work(*args):
        await machine_effect(failing_helper)

    async def cleanup(state, *, capture):
        events.append("cleanup")

    runtime._apply = work
    runtime.halt = cleanup
    task = asyncio.create_task(
        runtime.apply(
            SimpleNamespace(workspace_id=uuid4()),
            MachineManifest.model_validate(payload()), SimpleNamespace()
        )
    )
    cancellation_seen = asyncio.Event()
    loop = asyncio.get_running_loop()

    def observe_cancellation():
        if task.cancelling() or task.done():
            cancellation_seen.set()
        else:
            loop.call_later(0.001, observe_cancellation)

    loop.call_soon(observe_cancellation)
    try:
        await asyncio.wait_for(cancellation_seen.wait(), 1)
        assert task.cancelling()
        assert not task.done(), "shielded mutation was detached before cleanup"
    finally:
        release.set()
    result = await task
    assert result.timed_out and result.exit_code == 124
    assert events == ["helper-failed", "cleanup"]


async def test_apply_cleans_all_resources_when_nested_execute_reports_timeout():
    from yleum_orchestrator.services.docker_cell_resources import DockerCommandResult

    runtime = module().MachineAdapter(SimpleNamespace(), SimpleNamespace())
    events = []

    async def timed_out(*args):
        return DockerCommandResult(exit_code=124, output="machine fenced", timed_out=True)

    async def cleanup(state, *, capture):
        events.append(("remove-machine-core-gateway", capture))

    runtime._apply = timed_out
    runtime.halt = cleanup
    result = await runtime.apply(
        SimpleNamespace(workspace_id=uuid4()),
        MachineManifest.model_validate(payload()), SimpleNamespace()
    )
    assert result.exit_code == 124 and result.timed_out
    assert events == [("remove-machine-core-gateway", False)]


async def test_preview_resume_never_restores_live_project_database_from_checkpoint(
    tmp_path, monkeypatch,
):
    from unittest.mock import AsyncMock

    from tests.test_docker_machine_backend import retained_preview_fixture

    api = module()
    backend, reference, *_ = retained_preview_fixture(tmp_path)
    runtime = api.MachineAdapter(
        SimpleNamespace(state_store=SimpleNamespace(root=tmp_path / "states")), SimpleNamespace()
    )
    machine = SimpleNamespace(path=tmp_path / "machine.json", state=lambda: {
        "manifest": reference.manifest.model_dump(mode="json"), "epoch": 7,
    })
    runtime.parts = lambda _: (machine, backend)
    restored = {}
    monkeypatch.setattr(backend, "consume_retained_preview", lambda *_, **__: False)
    monkeypatch.setattr(backend, "ensure", lambda *_: None)
    monkeypatch.setattr(backend, "start_service", lambda *_: None)
    monkeypatch.setattr(backend, "service_status", lambda *_, **kw: {"ready": True})
    monkeypatch.setattr(api.MachineEnvironmentStore, "restore",
                        lambda _self, _ref, **kwargs: restored.update(kwargs))
    runtime._start_boundary = lambda *_: None
    runtime.checkpoint = AsyncMock(side_effect=AssertionError("resume must not recapture"))
    await runtime.resume_preview(SimpleNamespace(workspace_id=backend.workspace_id))
    assert backend.project_postgres_volume in restored["preserve_volumes"]
