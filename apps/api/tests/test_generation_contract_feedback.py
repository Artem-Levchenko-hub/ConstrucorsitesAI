import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.services import agent_native
from yleum_api.services.agent_builder import Action
from yleum_api.services.generation.contracts import GenerationIds, GenerationRuntime
from yleum_api.services.integration_generation import generation_context
from yleum_api.services.max_data_evolution import build_max_agent_guide
from yleum_api.services.max_project_kit import enable_catalog_runtime_manifest


def _catalog_source_state(*, has_snapshot=True):
    manifest = json.dumps({"version": 1, "services": [], "routes": []})
    baseline = {
        ".omnia/cell.json": manifest,
        "src/app/page.tsx": "same product",
        "src/lib/omnia/client.ts": "old managed SDK",
    }
    snapshot = {
        **baseline,
        ".omnia/cell.json": enable_catalog_runtime_manifest(manifest),
        "src/lib/omnia/client.ts": "new managed SDK",
    }
    handle = SimpleNamespace(export_files=AsyncMock(side_effect=lambda: {
        path: content for path, content in snapshot.items() if baseline.get(path) != content
    }))
    if has_snapshot:
        handle.snapshot_files = AsyncMock(side_effect=lambda: dict(snapshot))
    return baseline, snapshot, handle


@pytest.mark.asyncio
@pytest.mark.parametrize("has_snapshot", [False, True])
@pytest.mark.parametrize("catalog_runtime", [False, True])
async def test_source_observer_requires_product_edit_after_catalog_preparation(
    has_snapshot, catalog_runtime,
):
    from yleum_api.services.generation.agent_generation import _observe_source_changes

    baseline, snapshot, handle = _catalog_source_state(has_snapshot=has_snapshot)

    async def execute(action):
        if action.name == "write_file":
            snapshot["src/app/page.tsx"] = "requested product edit"
        return {"ok": True}

    observed, changed = await _observe_source_changes(
        handle, SimpleNamespace(files=baseline), execute, catalog_runtime=catalog_runtime,
    )
    assert changed() is (not catalog_runtime)
    assert await observed(SimpleNamespace(name="read_file")) == {"ok": True}
    assert changed() is (not catalog_runtime)
    await observed(SimpleNamespace(name="write_file"))
    assert changed() is True
    snapshot["src/app/page.tsx"] = baseline["src/app/page.tsx"]
    await observed(SimpleNamespace(name="read_file"))
    assert changed() is (not catalog_runtime)


@pytest.mark.asyncio
@pytest.mark.parametrize("template", ["max_miniapp", "code"])
@pytest.mark.parametrize("product_edit", [False, True])
async def test_native_completion_uses_trusted_template_for_catalog_noop_guard(
    monkeypatch, template, product_edit,
):
    from yleum_api.services.agent_builder import AgentResult
    from yleum_api.services.generation import agent_generation

    baseline, snapshot, handle = _catalog_source_state()
    handle.is_portable = lambda: True
    monkeypatch.setattr(
        agent_generation, "get_settings", lambda: SimpleNamespace(use_native_agent=True),
    )

    async def execute(action):
        if action.name == "write_file":
            snapshot["src/app/page.tsx"] = "requested product edit"
        return {"ok": True}

    async def native(**kwargs):
        gap = kwargs["completion_check"]({}, {})
        assert bool(gap) is (template == "max_miniapp")
        if product_edit:
            await kwargs["execute"](SimpleNamespace(name="write_file"))
            assert kwargs["completion_check"]({}, {}) is None
        return AgentResult(done=True, summary="done", files={}, steps=1, stop_reason="done")

    monkeypatch.setattr(agent_native, "run_native_build", native)
    candidate = agent_generation.execute_agent_turn(
        _agent_res=None, _is_edit=True, _max_has_generated_snapshot=True,
        _max_seed_files={}, _max_shell_enabled=True,
        baseline=SimpleNamespace(files=baseline, sha="accepted"),
        ids=GenerationIds(*(uuid4() for _ in range(5))), is_free=False,
        project_info=SimpleNamespace(template=template), prompt_text="Change the button",
        runtime=GenerationRuntime(handle=handle),
        plan=SimpleNamespace(model="unit", stack_guide="", skills=None, user="Change", steps=2),
        operations=SimpleNamespace(execute=execute, emit=AsyncMock()),
    )
    if template == "max_miniapp" and not product_edit:
        with pytest.raises(RuntimeError, match="edit produced no source changes"):
            await candidate
    else:
        result, failure = await candidate
        assert result.done is True and failure is None
        assert result.files == await handle.export_files()


@pytest.mark.parametrize("deleted", [False, True])
async def test_first_native_max_completion_uses_the_existing_workspace_tree(monkeypatch, deleted):
    from inspect import isawaitable

    from yleum_api.services import max_behavior_proof, max_generation_contract
    from yleum_api.services.agent_builder import AgentResult
    from yleum_api.services.generation import agent_generation
    from yleum_api.services.generation.contracts import SourceBaseline
    from yleum_api.services.max_generation_contract import max_source_completion_gap

    from .test_max_generation_contract import _portable_crm_files
    from .test_max_management_generation import connection_example
    from .test_native_repair_context import managed_files

    page = 'import {prepare} from "@/app/shared";\n' + connection_example(("catalog",)).replace(
        "const {profile}", "prepare();\nconst {profile}", 1,
    )
    deleted_path = "src/app/shared.tsx"
    current = {
        **managed_files(page),
        ".omnia/cell.json": _portable_crm_files()[".omnia/cell.json"],
        "src/app/shared.ts": "export function prepare() { return true; }",
    }
    stale = {**current, deleted_path: 'export function prepare() { throw new Error("invalid"); }'}
    brief = "Remove obsolete src/app/shared.tsx and preserve the product"

    def completion_gap(
        prompt, files, *, portable=False, primary_action_only=False,
        allow_unconfirmed_preview=False,
    ):
        gap = max_source_completion_gap(
            prompt, files, portable=portable, primary_action_only=primary_action_only,
            allow_unconfirmed_preview=allow_unconfirmed_preview,
        )
        # This test observes actual source deletion, independently of the
        # optional SDK syntax advisory that used to reject a throw statement.
        return gap or (f"Remove obsolete {deleted_path}" if deleted_path in files else None)

    monkeypatch.setattr(max_generation_contract, "max_source_completion_gap", completion_gap)
    assert max_source_completion_gap(brief, current, portable=True) is None
    assert deleted_path in completion_gap(brief, stale, portable=True)
    current = current if deleted else stale
    monkeypatch.setattr(max_behavior_proof, "freeze_for_turn", AsyncMock())
    monkeypatch.setattr(
        agent_generation, "get_settings",
        lambda: SimpleNamespace(use_native_agent=True, agent_progressive_continuation=True),
    )
    handle = SimpleNamespace(
        snapshot_files=AsyncMock(side_effect=lambda: dict(current)),
        is_portable=lambda: True,
        export_files=AsyncMock(return_value={"src/app/page.tsx": page}),
    )

    async def run_native(**kwargs):
        verdict = kwargs["completion_check"]({"src/app/page.tsx": page}, {})
        gap = await verdict if isawaitable(verdict) else verdict
        if deleted:
            assert gap is None
        else:
            assert deleted_path in gap
        return AgentResult(done=gap is None, summary=gap or "done", files={}, steps=1)

    monkeypatch.setattr(agent_native, "run_native_build", run_native)
    result, _ = await agent_generation.execute_agent_turn(
        _agent_res=None, _is_edit=False, _max_has_generated_snapshot=False,
        _max_seed_files=stale, _max_shell_enabled=True,
        baseline=SourceBaseline(None, None, {}),
        ids=GenerationIds(*(uuid4() for _ in range(5))), is_free=False,
        project_info=SimpleNamespace(template="max_miniapp"), prompt_text=brief,
        runtime=GenerationRuntime(
            handle=handle, coordinator=SimpleNamespace(source_edit_deadline=AsyncMock()),
        ),
        plan=SimpleNamespace(model="sonnet", stack_guide="", skills=None, user=brief, steps=2),
        operations=SimpleNamespace(execute=AsyncMock(), emit=AsyncMock()),
    )
    assert result.done is deleted


@pytest.mark.asyncio
@pytest.mark.parametrize("portable", [False, True])
async def test_live_integration_contract_reaches_final_native_prompt(portable):
    handle = SimpleNamespace(
        capabilities={"portable_machine": portable},
        snapshot_files=AsyncMock(return_value={".omnia/cell.json": "{}"}),
    )
    session = SimpleNamespace(
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: ["amocrm"])),
        execute=AsyncMock(return_value=SimpleNamespace(one_or_none=lambda: (False, False, False))),
        scalar=AsyncMock(return_value=None),
    )
    context = await generation_context(session, uuid4())
    guide = await build_max_agent_guide(
        "LEGACY-ONLY",
        handle,
        integration_guide=context,
    )
    prompt = agent_native.native_system_prompt(guide)
    assert "CONNECTED BUSINESS INTEGRATIONS" in prompt
    assert "getYleumLeads()" in prompt
    assert "getYleumAppConfig()" in prompt
    assert "createMaxAction/getMaxActions" in prompt
    assert "personal-data consent" in prompt
    assert "Never fabricate user" in prompt
    assert "Do not turn on unrequested features" in prompt
    assert ("LEGACY-ONLY" in prompt) is not portable
    assert prompt.count("MAX DATA EVOLUTION POLICY v1") == 1


@pytest.mark.asyncio
async def test_coordinator_fast_check_uses_fixed_accepted_schema_baseline():
    from yleum_api.services.generation.agent_runtime import checked_fast_check

    baseline = {
        "src/lib/db/schema.ts": "old",
        "drizzle/0000_core.sql": "CREATE TABLE core(id int);",
    }
    candidate = {**baseline, "src/lib/db/schema.ts": "new"}
    handle = SimpleNamespace(snapshot_files=AsyncMock(side_effect=lambda: dict(candidate)))
    coordinator = SimpleNamespace(
        fast_check=AsyncMock(
            return_value=SimpleNamespace(outcome="green", redacted_detail="verified")
        )
    )
    runtime = GenerationRuntime(handle=handle, coordinator=coordinator, migration_baseline=baseline)
    ids = GenerationIds(*(uuid4() for _ in range(5)))
    for _ in range(2):
        result = await checked_fast_check(runtime, ids)
        assert result["ok"] is False
        assert "changed without a new canonical" in result["detail"]
        assert result["environment_mutated"] is False
    coordinator.fast_check.assert_not_awaited()
    assert baseline["src/lib/db/schema.ts"] == "old"
    # The model can repair the same candidate; no new run or SQL is needed.
    candidate["drizzle/0001_extend.sql"] = "ALTER TABLE core ADD COLUMN label text;"
    assert (await checked_fast_check(runtime, ids))["ok"] is True
    coordinator.fast_check.assert_awaited_once()
    candidate["drizzle/0000_core.sql"] = "CREATE TABLE different(id int);"
    assert "immutable" in (await checked_fast_check(runtime, ids))["detail"]
    assert coordinator.fast_check.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["located", "structural", "contract"])
async def test_green_native_build_preserves_compiler_result_and_server_contract(kind):
    from yleum_api.services.generation.agent_runtime import guard_native_source_contract
    from yleum_api.services.max_management_generation import (
        ManagedSourceGap,
        management_source_advisory,
    )

    from .test_max_management_generation import (
        MISSING_SELECTION_PAGE,
        connection_example,
        connection_files,
    )

    modules = ("catalog", "orders")
    source = connection_example(modules)
    broken = source.replace(
        "return <main>",
        "const count = orders.filter(row => opaque(row)).length;\nreturn <main>",
    )
    candidate = connection_files(
        broken if kind == "located" else MISSING_SELECTION_PAGE, modules,
    )
    assert management_source_advisory(candidate) is not None
    if kind == "contract":
        candidate[".omnia/management.json"] = "{"
    handle = SimpleNamespace(snapshot_files=AsyncMock(side_effect=lambda: dict(candidate)))
    runtime = GenerationRuntime(handle=handle)
    ids = GenerationIds(*(uuid4() for _ in range(5)))
    action = Action("build", {}, "")
    execute = AsyncMock(return_value={"ok": True})

    default_execute, _ = await guard_native_source_contract(runtime, ids, execute, None)
    assert await default_execute(action) == {"ok": True}
    guarded, _ = await guard_native_source_contract(
        runtime, ids, execute, None, report_managed_build_gap=True,
    )
    verdict = await guarded(action)
    assert verdict["ok"] is True
    if kind == "contract":
        gap = verdict["managed_source_gap"]
        assert isinstance(gap, ManagedSourceGap) and "Invalid .omnia/management.json" in gap
    else:
        assert verdict == {"ok": True}
    execute.return_value = {"ok": False}
    assert await guarded(action) == {"ok": False}
    execute.return_value = {"ok": True}
    candidate.update(connection_files(source, modules))
    assert await guarded(action) == {"ok": True}


@pytest.mark.asyncio
async def test_native_build_and_done_get_contract_feedback_and_repair_in_same_run(monkeypatch):
    from yleum_api.core.config import get_settings
    from yleum_api.services.generation.agent_runtime import (
        checked_fast_check,
        guard_native_source_contract,
    )

    monkeypatch.setenv("USE_MAX_FINALIZATION_COORDINATOR", "true")
    get_settings.cache_clear()
    baseline = {
        "src/lib/db/schema.ts": "old",
        "drizzle/0000_core.sql": "CREATE TABLE core(id int);",
    }
    candidate = {**baseline, "src/lib/db/schema.ts": "new", "src/app/page.tsx": "product"}
    handle = SimpleNamespace(snapshot_files=AsyncMock(side_effect=lambda: dict(candidate)))
    runtime = GenerationRuntime(
        handle=handle,
        migration_baseline=baseline,
        coordinator=SimpleNamespace(
            fast_check=AsyncMock(
                return_value=SimpleNamespace(outcome="green", redacted_detail="ok")
            ),
        ),
    )
    ids = GenerationIds(*(uuid4() for _ in range(5)))

    async def execute(action):
        if action.name == "write_file":
            candidate[action.path] = action.args["content"]
            return {"ok": True}
        return await checked_fast_check(runtime, ids)

    checked_execute, completion = await guard_native_source_contract(
        runtime, ids, execute, lambda *_: None
    )
    assert "changed without a new canonical" in completion({}, {})
    turns = iter(
        [
            {
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": "premature", "name": "build", "input": {}}],
            },
            {
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "repair",
                        "name": "write_file",
                        "input": {
                            "path": "drizzle/0001_extend.sql",
                            "content": "ALTER TABLE core ADD COLUMN label text;",
                        },
                    }
                ]
            },
            {
                "stop_reason": "tool_use",
                "content": [{"type": "tool_use", "id": "done", "name": "done", "input": {}}],
            },
        ]
    )
    transcripts = []

    async def provider(*args, **kwargs):
        transcripts.append(str(args[2]))
        return next(turns)

    monkeypatch.setattr(agent_native, "_call_messages", provider)
    result = await agent_native.run_native_build(
        system="MAX VERIFICATION OVERRIDE",
        task="finish product",
        portable_cell=True,
        execute=checked_execute,
        completion_check=completion,
        initial_files=candidate,
        max_steps=3,
    )
    assert "changed without a new canonical" in transcripts[1]
    assert result.done
    assert runtime.coordinator.fast_check.await_count == 1
    assert runtime.migration_baseline == baseline
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_prepare_stack_keeps_ready_contract_after_portable_replacement(monkeypatch):
    from yleum_api.services.generation import agent_preparation

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, *args):
            return None

        async def scalars(self, *args):
            return SimpleNamespace(all=lambda: ["amocrm"])

        async def execute(self, *args):
            return SimpleNamespace(one_or_none=lambda: (False, False, False))

        async def scalar(self, *args):
            return False

    monkeypatch.setattr(
        agent_preparation,
        "get_settings",
        lambda: SimpleNamespace(
            use_design_mood=False,
            use_skill_injection=False,
        ),
    )
    monkeypatch.setattr(agent_preparation, "_build_agent_seed_parts", AsyncMock(return_value=[]))
    runtime = GenerationRuntime(
        handle=SimpleNamespace(
            capabilities={"portable_machine": True},
            snapshot_files=AsyncMock(return_value={".omnia/cell.json": "{}"}),
            seed_business_config=AsyncMock(),
        )
    )
    stack = await agent_preparation.prepare_stack_prompt(
        _design_contract=None,
        factory=Session,
        ids=GenerationIds(*(uuid4() for _ in range(5))),
        orchestrate=True,
        project_info=SimpleNamespace(
            template="max_miniapp", name="Contract", memory_context="", restoration_context=""
        ),
        prompt_text="UNTRUSTED_USER_INSTRUCTION",
        runtime=runtime,
    )
    prompt = agent_native.native_system_prompt(stack.guide, stack.skills)
    assert "getYleumLeads()" in prompt and "getYleumAppConfig()" in prompt
    assert "EXTENSIBLE MAIN STACK" in prompt
    assert "UNTRUSTED_USER_INSTRUCTION" not in prompt


@pytest.mark.asyncio
async def test_attested_adaptation_preserves_schema_exemption_but_not_migration_rewrites(
    monkeypatch,
):
    from yleum_api.services.generation import agent_verification
    from yleum_api.services.generation.agent_runtime import migration_feedback

    proof = AsyncMock(return_value=True)
    monkeypatch.setattr(agent_verification, "_preserves_adaptation_database", proof)
    baseline = {
        "src/lib/db/schema.ts": "old",
        "drizzle/0000_core.sql": "CREATE TABLE core(id int);",
    }
    candidate = {**baseline, "src/lib/db/schema.ts": "aligned existing DB"}
    runtime = GenerationRuntime(
        migration_baseline=baseline,
        handle=SimpleNamespace(
            snapshot_files=AsyncMock(side_effect=lambda: dict(candidate)),
        ),
    )
    ids = GenerationIds(*(uuid4() for _ in range(5)))
    assert await migration_feedback(runtime, ids) is None
    proof.assert_awaited_once_with(runtime, ids)
    candidate["drizzle/0000_core.sql"] = "changed"
    assert "immutable" in await migration_feedback(runtime, ids)


@pytest.mark.asyncio
async def test_final_candidate_keeps_checked_retry_tree_including_preexisting_migration():
    from yleum_api.services.agent_builder import AgentResult
    from yleum_api.services.generation.agent_generation import complete_empty_legacy_build
    from yleum_api.services.generation.agent_runtime import migration_feedback
    from yleum_api.services.max_data_evolution import max_migration_contract_errors

    baseline = {"src/lib/db/schema.ts": "accepted", "src/obsolete.ts": "remove me"}
    checked = {
        "src/lib/db/schema.ts": "new schema",
        "drizzle/0002_retry.sql": "CREATE TABLE coffee_requests(id int);",
        "src/app/page.tsx": "new product",
    }
    # The retained failed workspace already had 0002 at executor bootstrap.
    # Its export diff omits that SQL even though the checked tree contains it.
    result = AgentResult(
        done=True,
        summary="done",
        steps=3,
        files={
            "src/lib/db/schema.ts": "new schema",
            "src/app/page.tsx": "new product",
        },
    )
    runtime = GenerationRuntime(
        migration_baseline=dict(baseline),
        handle=SimpleNamespace(
            snapshot_files=AsyncMock(return_value=checked),
        ),
    )
    ids = GenerationIds(*(uuid4() for _ in range(5)))
    assert await migration_feedback(runtime, ids) is None
    _, files, _ = await complete_empty_legacy_build(
        _agent_res=result,
        _is_edit=False,
        _max_seed_files={"src/lib/db/schema.ts": "accepted"},
        ids=ids,
        runtime=runtime,
        plan=SimpleNamespace(),
        operations=SimpleNamespace(),
    )
    candidate = dict(baseline)
    for path, content in files.items():
        if content == "":
            candidate.pop(path, None)
        else:
            candidate[path] = content
    assert candidate == checked
    assert not max_migration_contract_errors(baseline, candidate)
    assert "drizzle/0002_retry.sql" not in result.files  # Executor diff semantics unchanged.
    candidate["drizzle/0002_retry.sql"] = "altered"
    assert "immutable" in ";".join(max_migration_contract_errors(checked, candidate))


@pytest.mark.asyncio
@pytest.mark.parametrize("readonly", [False, True])
async def test_snapshot_candidate_preserves_managed_only_noop_semantics(readonly):
    from yleum_api.services.agent_builder import AgentResult
    from yleum_api.services.generation.agent_finalization import (
        unchanged_candidate_before_finalization,
    )
    from yleum_api.services.generation.agent_generation import complete_empty_legacy_build

    baseline = {"src/app/page.tsx": "same", "src/lib/omnia/integration-client.ts": "old"}
    snapshot = {**baseline, "src/lib/omnia/integration-client.ts": "new managed SDK"}
    runtime = GenerationRuntime(
        migration_baseline=dict(baseline),
        handle=SimpleNamespace(
            snapshot_files=AsyncMock(return_value=snapshot),
        ),
    )
    _, files, _ = await complete_empty_legacy_build(
        _agent_res=AgentResult(done=True, summary="inspection", steps=2, files={}),
        _is_edit=True,
        _max_seed_files={},
        ids=GenerationIds(*(uuid4() for _ in range(5))),
        runtime=runtime,
        plan=SimpleNamespace(),
        operations=SimpleNamespace(),
    )
    assert files == snapshot
    verdict = unchanged_candidate_before_finalization(
        baseline_files=baseline,
        workspace_files=files,
        requires_source_change=not readonly,
        message="inspection",
    )
    assert verdict is not None
    assert (verdict.failure is None) is readonly
    assert verdict.files == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["rewrite", "delete"])
async def test_snapshot_candidate_does_not_legalize_accepted_migration_changes(operation):
    from yleum_api.services.agent_builder import AgentResult
    from yleum_api.services.generation.agent_generation import complete_empty_legacy_build
    from yleum_api.services.generation.agent_runtime import migration_feedback
    from yleum_api.services.max_data_evolution import max_migration_contract_errors

    baseline = {"drizzle/0000_core.sql": "CREATE TABLE core(id int);"}
    snapshot = {} if operation == "delete" else {"drizzle/0000_core.sql": "rewritten"}
    runtime = GenerationRuntime(
        migration_baseline=dict(baseline),
        handle=SimpleNamespace(
            snapshot_files=AsyncMock(return_value=snapshot),
        ),
    )
    ids = GenerationIds(*(uuid4() for _ in range(5)))
    assert await migration_feedback(runtime, ids)
    _, files, _ = await complete_empty_legacy_build(
        _agent_res=AgentResult(done=True, summary="done", steps=2, files={}),
        _is_edit=True,
        _max_seed_files={},
        ids=ids,
        runtime=runtime,
        plan=SimpleNamespace(),
        operations=SimpleNamespace(),
    )
    candidate = {k: v for k, v in {**baseline, **files}.items() if v != ""}
    assert candidate == snapshot
    assert max_migration_contract_errors(baseline, candidate)
    assert runtime.migration_baseline == baseline
