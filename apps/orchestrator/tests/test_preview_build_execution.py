"""Command sequencing keeps genuine compile/start failures fatal in ordinary preview."""

import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from tests.test_next_compilation_capture import managed_manifest
from tests.test_project_machine_manifest import payload
from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.schemas.workspace import WorkspaceAgentExecRequest
from yleum_orchestrator.services.project_machine import MachineOperationResult


def test_inferred_next_preview_keeps_ast_preflight_without_changing_strict_plan():
    pytest.importorskip("fcntl", reason="Machine adapter imports the POSIX database controller")
    from yleum_orchestrator.services import machine_adapter as api

    manifest = managed_manifest([], test_script=None)
    assert api._node_preflight_commands(manifest) == []
    assert api._node_preflight_commands(manifest, preview=True) == [
        (api.REACT_EFFECT_CHECK_PHASE, ["node", "-e", api.REACT_EFFECT_CONTRACT_JS], ".", 30),
    ]


@pytest.mark.parametrize("stack", ["managed", "custom"])
@pytest.mark.parametrize("has_tests", [False, True])
@pytest.mark.parametrize("failure", [None, "compile", "start"])
async def test_preview_compiles_and_starts_without_executing_optional_tests(
    tmp_path, monkeypatch, stack, has_tests, failure,
):
    pytest.importorskip("fcntl", reason="Machine adapter imports the POSIX database controller")
    from yleum_orchestrator.services import machine_adapter as api
    from yleum_orchestrator.services import next_compilation_capture
    from yleum_orchestrator.services.machine_services import MachineServiceFailed

    compile_command = ["pnpm", "build"] if stack == "managed" else ["python", "compile.py"]
    if stack == "managed":
        # No declared build and no scripts.test still requires an actual Next compiler.
        manifest = managed_manifest(
            [["pnpm", "test"]] if has_tests else [], test_script=None,
        )
    else:
        value = payload()
        value["tasks"] = [{
            "name": "compile", "role": "build", "argv": compile_command, "cwd": "product",
        }]
        if has_tests:
            value["tasks"].append({
                "name": "regression", "role": "test", "argv": ["python", "regression.py"],
                "timeout_seconds": 900,
            })
        manifest = MachineManifest.from_files({".omnia/cell.json": json.dumps(value)})

    events = []
    preflight_commands = [
        ["node", "-e", api.REACT_EFFECT_CONTRACT_JS],
        ["python3", "-I", "-S", "-c", api.NEXT_TYPE_PREPARATION_PY],
    ]

    async def start(argv, cwd, mutation):
        # Starting a suite here could hang, fail, or delete .next. None is a preview gate.
        assert argv == compile_command or argv in preflight_commands
        events.append(("command", argv, cwd))
        return str(mutation.operation_id)

    async def status(*_):
        argv = next(event[1] for event in reversed(events) if event[0] == "command")
        return NS(
            state="completed", exit_code=int(failure == "compile" and argv == compile_command),
            output="compiler result",
        )

    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:full_build:preview", task_role="full_build",
    )
    record = {}
    machine = NS(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_heartbeat=AsyncMock(),
        request_finish=AsyncMock(side_effect=lambda _, result: result),
        exec_start=start, exec_status=status, path=tmp_path / "machine.json",
        state=lambda: {"operations": {str(request.operation_id): record}},
    )
    adapter = api.MachineAdapter(NS(state_store=NS(root=tmp_path)), NS())
    adapter.parts = lambda _: (machine, object())
    adapter._project_migrations = AsyncMock(return_value={"contract": "project-migrations-v1"})

    async def activate(*_):
        events.append(("runtime",))
        if failure == "start":
            raise MachineServiceFailed("runtime cannot start")

    def capture(*_):
        events.append(("capture",))
        return {"collector_version": "next-fixed-data-v1"} if stack == "managed" else None

    adapter._activate_runtime = activate
    monkeypatch.setattr(next_compilation_capture, "capture_next_compilation", capture)
    # The command journal is the fake machine's shared dictionary in this sequencing test.
    monkeypatch.setattr(api, "write_controller_json", lambda *_: None)

    result = await adapter._execute(NS(workspace_id=uuid4()), manifest, request)

    assert result.exit_code == int(failure is not None)
    assert result.product_test_deferred is has_tests
    commands = [event for event in events if event[0] == "command"]
    compile_events = [event[1] for event in commands if event[1] not in preflight_commands]
    assert compile_events == [compile_command]
    if stack == "custom":
        assert commands == [("command", ["python", "compile.py"], "product")]
    if failure == "compile":
        assert all(event[0] == "command" for event in events)
        adapter._project_migrations.assert_awaited_once()
    else:
        assert events[-2:] == [("capture",), ("runtime",)]
        assert adapter._project_migrations.await_count == 2
    if failure is None and stack == "managed":
        assert record["compiled_asset_receipt"] == {
            "collector_version": "next-fixed-data-v1",
            **({"product_test_deferred": True} if has_tests else {}),
        }
    else:
        assert "compiled_asset_receipt" not in record


@pytest.mark.parametrize("has_tests", [False, True])
async def test_interpreted_preview_bootstraps_and_starts_without_inventing_a_compiler(
    tmp_path, monkeypatch, has_tests,
):
    pytest.importorskip("fcntl", reason="Machine adapter imports the POSIX database controller")
    from yleum_orchestrator.services import machine_adapter as api

    value = payload()
    value["tasks"] = [{
        "name": "setup", "role": "bootstrap", "argv": ["python3", "bootstrap.py"],
    }]
    if has_tests:
        value["tasks"].append({
            "name": "unit", "role": "test", "argv": ["python3", "-m", "unittest"],
        })
    manifest = MachineManifest.model_validate(value)
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:full_build:preview", task_role="full_build",
    )
    record = {}
    machine = NS(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_heartbeat=AsyncMock(),
        request_finish=AsyncMock(side_effect=lambda _, result: result),
        exec_start=AsyncMock(return_value="owned-exec"),
        exec_status=AsyncMock(return_value=NS(state="completed", exit_code=0, output="installed")),
        state=lambda: {"operations": {str(request.operation_id): record}},
        path=tmp_path / "machine.json",
    )
    adapter = api.MachineAdapter(NS(state_store=NS(root=tmp_path)), NS())
    adapter.parts = lambda _: (machine, object())
    adapter._project_migrations = AsyncMock(return_value={})
    adapter._activate_runtime = AsyncMock()
    monkeypatch.setattr(api, "write_controller_json", lambda *_: None)

    result = await adapter._execute(NS(workspace_id=uuid4()), manifest, request)

    assert result.exit_code == 0 and result.product_test_deferred is has_tests
    assert [call.args[0] for call in machine.exec_start.await_args_list] == [
        ["python3", "bootstrap.py"],
    ]
    assert "compiled_asset_receipt" not in record
    assert adapter._project_migrations.await_count == 2
    adapter._activate_runtime.assert_awaited_once()


@pytest.mark.parametrize("terminal", [False, True])
async def test_old_preview_terminal_replays_but_old_pending_plan_cannot_redispatch(
    tmp_path, terminal,
):
    pytest.importorskip("fcntl", reason="Machine adapter imports the POSIX database controller")
    from yleum_orchestrator.core.cell_resources import CellFenceRejected
    from yleum_orchestrator.services import machine_adapter as api

    manifest = managed_manifest([["pnpm", "build"], ["pnpm", "test"]])
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:full_build:preview", task_role="full_build",
    )
    adapter = api.MachineAdapter(NS(state_store=NS(root=tmp_path)), NS())
    old_digest = adapter._request_digest(manifest, request, legacy_preview=True)
    # Captured from the pre-deferral implementation for this exact manifest/request.
    assert old_digest == "f59223871d25440cde5bae54aa932fbf2f4afbdb2596438c06535b1d81125071"
    old_result = MachineOperationResult(
        operation_id=str(request.operation_id), state="completed", exit_code=0,
        output="previously observed product test failure",
    )
    record = {
        "kind": "request", "epoch": 7, "digest": old_digest,
        "state": "completed" if terminal else "running",
        "result": old_result.model_dump() if terminal else None,
    }

    async def request_start(mutation, **_):
        if mutation.request_digest != old_digest:
            raise CellFenceRejected("machine request replay envelope mismatch")
        return old_result

    machine = NS(
        ensure=AsyncMock(), request_start=request_start, exec_start=AsyncMock(),
        state=lambda: {"operations": {str(request.operation_id): record}},
    )
    adapter.parts = lambda _: (machine, object())
    adapter._activate_runtime = AsyncMock()
    if terminal:
        result = await adapter._execute(NS(workspace_id=uuid4()), manifest, request)
        assert result.exit_code == 0
        assert result.output == "previously observed product test failure"
        assert result.product_test_deferred is False
    else:
        with pytest.raises(CellFenceRejected, match="replay envelope"):
            await adapter._execute(NS(workspace_id=uuid4()), manifest, request)
    machine.exec_start.assert_not_awaited()
    adapter._activate_runtime.assert_not_awaited()


@pytest.mark.parametrize("declared_role", ["build", "test", "full_build", None])
async def test_legacy_build_runs_declared_work_without_requiring_a_product_suite(
    tmp_path, declared_role,
):
    pytest.importorskip("fcntl", reason="Machine adapter imports the POSIX database controller")
    from yleum_orchestrator.services import machine_adapter as api

    value = payload()
    value["tasks"] = [{
        "name": "setup", "role": "bootstrap", "argv": ["python3", "bootstrap.py"],
    }]
    if declared_role:
        value["tasks"].append({
            "name": "work", "role": declared_role, "argv": ["python3", "work.py"],
        })
    manifest = MachineManifest.model_validate(value)
    machine = NS(
        ensure=AsyncMock(), request_start=AsyncMock(return_value=None),
        request_heartbeat=AsyncMock(),
        request_finish=AsyncMock(side_effect=lambda _, result: result),
        exec_start=AsyncMock(return_value="owned-exec"),
        exec_status=AsyncMock(return_value=NS(state="completed", exit_code=0, output="verified")),
    )
    adapter = api.MachineAdapter(NS(state_store=NS(root=tmp_path)), NS())
    adapter.parts = lambda _: (machine, object())
    request = WorkspaceAgentExecRequest(
        generation_run_id=uuid4(), fencing_epoch=7, expected_revision="a" * 64,
        cmd="omnia:build", task_role="build",
    )
    if declared_role in {"build", "test"}:
        result = await adapter._execute(NS(workspace_id=uuid4()), manifest, request)
        assert result.exit_code == 0 and result.product_test_deferred is False
        assert [call.args[0] for call in machine.exec_start.await_args_list] == [
            ["python3", "bootstrap.py"], ["python3", "work.py"],
        ]
    else:
        with pytest.raises(ValueError, match=r"declared.*task"):
            await adapter._execute(NS(workspace_id=uuid4()), manifest, request)
        machine.ensure.assert_not_awaited()
        machine.exec_start.assert_not_awaited()
