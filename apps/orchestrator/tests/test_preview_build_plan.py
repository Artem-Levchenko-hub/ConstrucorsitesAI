"""Preview compiles the product without making its optional tests a startup gate."""

import json

import pytest

from tests.test_next_compilation_capture import managed_manifest, setup
from tests.test_project_machine_manifest import payload
from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.schemas.workspace import WorkspaceAgentExecResponse
from yleum_orchestrator.services.next_compilation_capture import (
    capture_next_compilation,
    full_build_tasks,
)
from yleum_orchestrator.services.project_machine import MachineOperationResult


@pytest.mark.parametrize("commands", [[], [["pnpm", "build"]]])
@pytest.mark.parametrize("test_script", [None, "", "   "])
def test_managed_preview_without_a_suite_still_compiles_and_captures(commands, test_script):
    manifest = managed_manifest(commands, test_script=test_script)
    backend, request, _, _, _ = setup({"collector_version": "next-fixed-data-v1"})
    request.task_role, request.cmd = "full_build", "omnia:full_build:preview"

    assert [task.argv for task in full_build_tasks(manifest, preview=True)] == [["pnpm", "build"]]
    receipt = capture_next_compilation(backend, request, manifest)
    assert receipt is not None
    assert "product_test_deferred" not in receipt
    assert "product_test_failed" not in receipt
    request.cmd = "omnia:full_build"
    assert capture_next_compilation(backend, request, manifest) is None


@pytest.mark.parametrize("test_command", [
    ["pnpm", "test"],
    ["env", "SHOPPING_TEST_DATABASE=1", "pnpm", "test"],
    ["sh", "-lc", "pnpm test && node --test tests/product.mjs"],
    ["node", "--test", "tests/product.mjs"],
    ["pnpm", "exec", "node", "--test", "tests/product.mjs"],
    ["pnpm", "run", "test:integration"],
])
def test_preview_defers_only_product_tests_and_keeps_a_genuine_compiler(test_command):
    commands = [["pnpm", "build"], test_command]
    manifest = managed_manifest(commands)
    backend, request, _, _, _ = setup({"collector_version": "next-fixed-data-v1"})
    request.task_role, request.cmd = "full_build", "omnia:full_build:preview"

    assert [task.argv for task in full_build_tasks(manifest, preview=True)] == [["pnpm", "build"]]
    receipt = capture_next_compilation(backend, request, manifest)
    assert receipt is not None
    assert receipt["product_test_deferred"] is True
    assert "product_test_failed" not in receipt
    strict = full_build_tasks(manifest)
    assert test_command in [task.argv for task in strict]


@pytest.mark.parametrize("explicit_test", [False, True])
def test_custom_preview_uses_original_build_role_and_cwd_without_requiring_a_test(explicit_test):
    value = payload()
    value["tasks"] = [{
        "name": "compile", "role": "build", "argv": ["python", "compile.py"],
        "cwd": "product", "timeout_seconds": 240,
    }]
    if explicit_test:
        value["tasks"].insert(0, {
            "name": "regression", "role": "test", "argv": ["python", "regression.py"],
            "cwd": "checks", "timeout_seconds": 900,
        })
    manifest = MachineManifest.from_files({".omnia/cell.json": json.dumps(value)})
    tasks = full_build_tasks(manifest, preview=True)
    assert [(task.name, task.argv, task.cwd, task.timeout_seconds) for task in tasks] == [
        ("compile", ["python", "compile.py"], "product", 240),
    ]
    assert tasks[0].role == "full_build"
    assert manifest.tasks[-1].role == "build"


@pytest.mark.parametrize("commands", [
    [["sh", "-lc", "pnpm build && pnpm custom-compile"]],
    [["pnpm", "build"], ["pnpm", "custom-compile"]],
])
def test_preview_preserves_custom_compiler_commands_and_withholds_unknown_next_capture(commands):
    manifest = managed_manifest(commands)
    backend, request, _, _, containers = setup({"collector_version": "next-fixed-data-v1"})
    request.task_role, request.cmd = "full_build", "omnia:full_build:preview"

    assert [task.argv for task in full_build_tasks(manifest, preview=True)] == commands
    assert capture_next_compilation(backend, request, manifest) is None
    assert not containers.calls


@pytest.mark.parametrize("deferred", [False, True])
def test_deferred_test_metadata_survives_journal_and_preserves_old_false_wire(deferred):
    journal = MachineOperationResult(
        operation_id="owned-operation", state="completed", exit_code=0,
        product_test_deferred=deferred,
    )
    serialized = journal.model_dump(mode="json")
    assert ("product_test_deferred" in serialized) is deferred
    assert MachineOperationResult.model_validate(serialized).product_test_deferred is deferred
    identity = dict.fromkeys([
        "workspace_revision", "dependency_digest", "schema_data_digest", "cell_manifest_digest",
        "environment_digest", "build_config_digest",
    ], "a" * 64)
    wire = {
        "ok": True, "exit_code": 0, "detail": "compiled", "timed_out": False,
        "workspace_revision": "a" * 64,
        "operation_id": "00000000-0000-4000-8000-000000000001",
        "before_identity": identity, "after_identity": identity, "environment_mutated": False,
        "project_migration_receipt": None, "compiled_asset_receipt": None,
    }
    response = WorkspaceAgentExecResponse.model_validate({
        **wire, "product_test_deferred": deferred,
    })
    assert response.product_test_deferred is deferred
    assert response.model_dump(mode="json") == {
        **wire, **({"product_test_deferred": True} if deferred else {}),
    }
