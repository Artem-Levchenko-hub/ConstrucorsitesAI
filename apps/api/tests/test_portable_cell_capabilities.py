import json
from uuid import uuid4

import pytest

from yleum_api.services import project_cell_executor
from yleum_api.services.orchestrator_client import ProjectCellAgentWorkspaceSnapshot


def test_bootstrap_transports_real_provider_capability_and_legacy_remains_empty():
    payload = {
        "files": {},
        "seeded_from_project": False,
        "generation_run_id": str(uuid4()),
        "fencing_epoch": 7,
        "workspace_revision": "a" * 64,
        "capabilities": {"portable_machine": True, "manifest_path": ".omnia/cell.json"},
    }
    assert (
        ProjectCellAgentWorkspaceSnapshot.from_json(payload).capabilities["portable_machine"]
        is True
    )
    payload.pop("capabilities")
    assert ProjectCellAgentWorkspaceSnapshot.from_json(payload).capabilities == {}


def test_portable_dispatch_requires_provider_capability_and_manifest():
    files = {".omnia/cell.json": "{}", "server.py": "print('product')"}
    assert project_cell_executor.portable_selected({"portable_machine": True}, files)
    assert not project_cell_executor.portable_selected({}, files)
    assert not project_cell_executor.portable_selected({"portable_machine": True}, {})
    assert not project_cell_executor.portable_selected({"portable_machine": "true"}, files)


def test_adaptation_execution_requires_controller_attested_copy():
    gap = project_cell_executor.adaptation_execution_capability_gap

    assert gap({"portable_machine": True, "database_admin": "full"}) == (
        "изолированная копия базы данных не подтверждена"
    )
    assert (
        gap(
            {
                "portable_machine": True,
                "database_admin": "isolated_copy",
                "restoration_adaptation_database_copy_v1": True,
            }
        )
        is None
    )


def test_main_stack_guide_keeps_next_max_tools_and_preserves_legacy_selection():
    from yleum_api.services import agent_native
    from yleum_api.services.portable_cell_contract import machine_stack_guide

    legacy = "MAX PLATFORM CORE CONTRACT\nlegacy Next guide"
    assert machine_stack_guide(legacy, {"portable_machine": True}, {}) == legacy
    guide = machine_stack_guide(legacy, {"portable_machine": True}, {".omnia/cell.json": "{}"})
    prompt = agent_native.native_system_prompt(guide)
    assert "MAX VERIFICATION OVERRIDE" in prompt
    assert "Next.js" in guide and "Node.js 22" in guide and "pnpm" in guide
    assert "any language, framework" not in guide
    assert "src/app/page.tsx" in guide
    assert "DATABASE_URL" in guide
    assert "dedicated project PostgreSQL" in guide
    assert "isolated from the managed MAX core" in guide
    assert "Do NOT call or retry probe/verify_isolation" in prompt
    manifest, _ = json.JSONDecoder().raw_decode(guide[guide.index('{"version":'):])
    assert [(task["role"], task["argv"]) for task in manifest["tasks"]] == [
        ("bootstrap", ["pnpm", "install", "--frozen-lockfile"]),
        ("fast_check", ["pnpm", "typecheck"]),
        ("full_build", ["pnpm", "build"]),
        ("full_build", ["pnpm", "test"]),
    ]
    assert manifest["services"][0]["readiness"]["path"] == "/api/omnia/health"
    delivered = " ".join(prompt.split())
    for requirement in (
        "Database-backed application tests belong in full_build",
        "after the controller applies project migrations",
        "Declare custom fast_check tests only when they can run without the project database",
        "controller runs pnpm build followed by pnpm test for the managed root Next stack",
        "Preserve an existing database-test opt-in flag so the database suite runs",
        "append node --test tests/<file>.mjs after the package tests",
        "SQL integration tests remain useful storage/isolation checks",
        "cannot substitute for the client-route contract",
        "actual UI payload",
        "response mapping",
        "write -> read/reload",
        "matching history values",
        "Read-only means no writes",
        "API-only means no extra UI changes",
        "isolated disposable test records",
        "own local test environment",
        "no external business actions",
        "never change existing or unrelated data",
        "never truncate the database",
    ):
        assert requirement in delivered


def _shopping_source_with_final_tests(
    *commands: list[str], cwd: str | None = None,
) -> dict[str, str]:
    location = {} if cwd is None else {"cwd": cwd}
    return {
        ".omnia/cell.json": json.dumps({
            "version": 1,
            "app_config_protocol": 1,
            "tasks": [
                {"name": "fast-test", "role": "fast_check", "argv": ["pnpm", "test"]},
                {"name": "build", "role": "full_build", "argv": ["pnpm", "build"], **location},
                *(
                    {"name": f"test-{index}", "role": "full_build", "argv": command, **location}
                    for index, command in enumerate(commands)
                ),
            ],
            "services": [{"name": "web", "argv": ["pnpm", "start"]}],
            "routes": [{"path": "/", "service": "web", "port": 3000}],
        }),
        "package.json": json.dumps({
            "scripts": {"build": "next build", "test": "node --test tests/*.test.mjs"},
            "dependencies": {"next": "15.5.24"},
        }),
        "src/app/page.tsx": (
            "export default function Home() { return <main>Список покупок</main>; }"
        ),
    }


_SHOPPING_NODE_TEST = ["node", "--test", "tests/shopping.integration.mjs"]


@pytest.mark.parametrize("commands", [
    [["pnpm", "exec", *_SHOPPING_NODE_TEST]],
    [_SHOPPING_NODE_TEST, ["node", "tests/persistence.mjs"]],
])
@pytest.mark.parametrize("cwd", [None, ".", "./", "././"])
def test_managed_next_done_hands_product_suites_to_the_controller(commands, cwd):
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests(*commands, cwd=cwd)
    assert max_source_completion_gap("Список покупок", files, portable=True) is None


def test_managed_root_next_package_is_a_declared_suite_without_manifest_boilerplate():
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests(cwd="./")
    assert max_source_completion_gap("Список покупок", files, portable=True) is None
    package = json.loads(files["package.json"])
    del package["scripts"]["test"]
    files["package.json"] = json.dumps(package)
    assert "declared test task" in max_source_completion_gap("Список покупок", files, portable=True)


def test_primary_action_leaves_unproved_secondary_features_out_of_the_source_gate():
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests()
    request = "Список покупок. Покажи историю покупок."
    assert "история действий" in max_source_completion_gap(request, files, portable=True)
    assert "tests/first-use.test.mjs" in max_source_completion_gap(
        request, files, portable=True, primary_action_only=True,
    )
    for placeholder in (
        "test.skip('shop from the catalog', async () => exerciseFirstUse(journey));",
        "test('shop from the catalog', async () => {});",
        "test('shop from the catalog', async () => { exerciseFirstUse(journey); });",
    ):
        files["tests/first-use.test.mjs"] = placeholder
        assert "tests/first-use.test.mjs" in max_source_completion_gap(
            request, files, portable=True, primary_action_only=True,
        )
    files["tests/first-use.test.mjs"] = (
        "test('shop from the catalog', async () => exerciseFirstUse(journey));"
    )
    assert max_source_completion_gap(
        request, files, portable=True, primary_action_only=True,
    ) is None
    assert "GET /api/purchases" in max_source_completion_gap(
        "Список покупок. Добавь GET /api/purchases.",
        files, portable=True, primary_action_only=True,
    )

    package = json.loads(files["package.json"])
    package["scripts"]["test"] = "node --test tests/starter.test.mjs tests/first-use.test.mjs"
    files["package.json"] = json.dumps(package)
    assert max_source_completion_gap(
        request, files, portable=True, primary_action_only=True,
    ) is None
    del package["scripts"]["test"]
    files["package.json"] = json.dumps(package)
    assert "declared test task" in max_source_completion_gap(
        request, files, portable=True, primary_action_only=True,
    )


@pytest.mark.parametrize("command,accepted", [
    (["pnpm", "build"], True), (["pnpm", "custom-build"], False),
])
def test_legacy_build_only_requires_a_test_unless_the_controller_supplies_it(command, accepted):
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests()
    manifest = json.loads(files[".omnia/cell.json"])
    manifest["tasks"] = [{"name": "compile", "role": "build", "argv": command}]
    files[".omnia/cell.json"] = json.dumps(manifest)
    gap = max_source_completion_gap("Список покупок", files, portable=True)
    assert (gap is None) is accepted


@pytest.mark.parametrize("cwd", ["", "/", "..", "subproject"])
def test_next_package_test_gap_only_classifies_root_tasks(cwd):
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests(_SHOPPING_NODE_TEST, cwd=cwd)
    assert max_source_completion_gap("Список покупок", files, portable=True) is None


@pytest.mark.parametrize("commands", [
    [["pnpm", "test"]],
    [["pnpm", "test"], ["pnpm", "exec", *_SHOPPING_NODE_TEST]],
    [["env", "SHOPPING_TEST_DATABASE=1", "pnpm", "test"], _SHOPPING_NODE_TEST],
    [["sh", "-lc", "pnpm test && node --test tests/shopping.integration.mjs"]],
])
def test_managed_next_done_accepts_package_suite_with_optional_product_tests(commands):
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests(*commands)
    assert max_source_completion_gap("Список покупок", files, portable=True) is None


def test_portable_done_leaves_unmanaged_next_test_commands_to_their_own_manifest():
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    files = _shopping_source_with_final_tests(_SHOPPING_NODE_TEST)
    manifest = json.loads(files[".omnia/cell.json"])
    manifest.pop("app_config_protocol")
    files[".omnia/cell.json"] = json.dumps(manifest)
    assert max_source_completion_gap("Список покупок", files, portable=True) is None


@pytest.mark.parametrize("protocol", ["text build", "text edit", "native"])
def test_coordinator_source_prompt_does_not_require_agent_runtime_proof(protocol):
    from yleum_api.services import agent_builder, agent_native
    from yleum_api.services.portable_cell_contract import machine_stack_guide

    guide = machine_stack_guide(
        "legacy", {"portable_machine": True}, {".omnia/cell.json": "{}"},
        coordinator_handoff=True,
    )
    skills = agent_builder.load_stack_skills("max-miniapp-nextjs")
    if protocol == "text edit":
        prompt = agent_builder.build_edit_system_prompt(guide, coordinator_handoff=True)
    else:
        compose = (
            agent_native.native_system_prompt
            if protocol == "native" else agent_builder.build_system_prompt
        )
        prompt = compose(guide, skills, coordinator_handoff=True)
    normalized = " ".join(prompt.split())
    assert "FAST_CHECK" in normalized
    assert "call done" in normalized
    assert "signed runtime proof" in normalized
    assert "Run build and runtime_check" not in normalized
    assert "Call runtime_check before" not in normalized
    assert "run runtime_check after the final" not in normalized
    assert "runtime_check главные роуты" not in normalized
    assert "pnpm typecheck` and `pnpm build" not in normalized


@pytest.mark.parametrize("capabilities,files,portable", [
    ({"portable_machine": True}, {".omnia/cell.json": "{}"}, True),
    ({"portable_machine": True}, {}, False),
    ({}, {".omnia/cell.json": "{}"}, False),
])
def test_async_loading_contract_reaches_native_prompt_only_for_portable_apps(
    capabilities, files, portable,
):
    from yleum_api.services import agent_native
    from yleum_api.services.portable_cell_contract import machine_stack_guide

    legacy = "MAX PLATFORM CORE CONTRACT\nlegacy Next guide"
    guide = machine_stack_guide(legacy, capabilities, files)
    prompt = agent_native.native_system_prompt(guide)
    if not portable:
        assert guide == legacy
        assert prompt == agent_native.native_system_prompt(legacy)
        return

    delivered = " ".join(prompt.split())
    for requirement in (
        "idle/loading/success/error",
        "Automatically fetch only idle resources",
        "null data plus !loading is not a retry condition",
        "including empty lists",
        "After failure, stop until an explicit Retry action",
        "only one in-flight request",
        "synchronous in-flight guard inside the shared loader",
        "before the first await or state update",
        "initial load, Retry, focus and visibility",
        "React loading state alone is not a lock",
        "Release the guard in finally, including error paths",
        "401/403 access failures",
        "network/503 temporary failures",
        "never bypass authentication",
        "Reset cached state when the authenticated identity or query changes",
    ):
        assert requirement in delivered


@pytest.mark.asyncio
@pytest.mark.parametrize("portable,new_product", [(True, False), (False, False), (False, True)])
async def test_prompt_assembly_awaits_real_executor_snapshot(portable, new_product):
    from yleum_api.services.portable_cell_contract import machine_stack_guide_from_executor

    called = []

    async def snapshot():
        called.append("awaited")
        return {".omnia/cell.json": "{}"} if portable else {}

    async def unused(*args):
        raise AssertionError("only source snapshot may run during guide assembly")

    handle = project_cell_executor.ProjectCellExecutorHandle(
        execute=unused,
        sync_preview=unused,
        snapshot_files=snapshot,
        stage_patch=unused,
        stage_files=unused,
        apply_external_files=unused,
        export_files=unused,
        workspace_id=uuid4(),
        create_preview_session=unused,
        release=unused,
        capabilities={"portable_machine": True},
    )
    guide = await machine_stack_guide_from_executor("legacy guide", handle, new_product=new_product)
    assert called == ["awaited"]
    assert ("EXTENSIBLE MAIN STACK" in guide) is portable


@pytest.mark.asyncio
async def test_portable_build_client_sends_task_role_and_stable_operation_id(monkeypatch):
    from yleum_api.services import orchestrator_client

    captured = []

    async def request(method, path, **kwargs):
        captured.append(kwargs["json"])
        return {
            "ok": True,
            "exit_code": 0,
            "detail": "compiled",
            "timed_out": False,
            "workspace_revision": "a" * 64,
        }

    monkeypatch.setattr(orchestrator_client, "_request", request)
    operation = uuid4()
    await orchestrator_client.project_cell_agent_exec(
        uuid4(),
        "omnia:build",
        generation_run_id=uuid4(),
        fencing_epoch=7,
        expected_revision="a" * 64,
        task_role="build",
        operation_id=operation,
    )
    assert captured[0]["task_role"] == "build"
    assert captured[0]["operation_id"] == str(operation)


def test_portable_loading_prompt_prevents_effect_cleanup_deadlock():
    from yleum_api.services import agent_native
    from yleum_api.services.portable_cell_contract import machine_stack_guide

    prompt = agent_native.native_system_prompt(machine_stack_guide(
        'legacy', {'portable_machine': True}, {'.omnia/cell.json': '{}'}))
    delivered = ' '.join(prompt.split())
    for rule in (
        'Do not invent loading for static content',
        'Changing an effect dependency runs its cleanup',
        'stable identity/query/retry key',
        'loading reaches success or error',
    ):
        assert rule in delivered


def test_old_green_build_without_effect_check_cannot_promote():
    from types import SimpleNamespace

    from yleum_api.services.max_finalization import _current_build_result

    result = SimpleNamespace(
        redacted_detail='[build-contract:max-full-build-project-migrations-v2] green',
        outcome='green', artifact_ref='build/sha256/' + 'a' * 64)
    assert not _current_build_result(result, 'a' * 64)
