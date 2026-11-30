"""Normal MAX authoring yields its actual candidate without a fresh paid segment."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.services import agent_builder, agent_native
from yleum_api.services.portable_cell_contract import MAX_COORDINATOR_HANDOFF

PAGE = "src/app/page.tsx"


@pytest.fixture(autouse=True)
def local_settings(monkeypatch):
    from yleum_api.core.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql://local:unused@127.0.0.1:1/authoring_unit")
    monkeypatch.setenv("JWT_SECRET", "local-authoring-unit-only")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def action(name, **args):
    return name, args


async def run_script(monkeypatch, protocol, actions, *, steps=1000, segments=None,
                     gap=None, edit=False, initial=None, driver=None, repair=False,
                     bounded=True):
    tree = dict(initial or {})
    baseline = dict(tree)
    calls, tools = [], []

    async def execute(current):
        tools.append(current.name)
        if current.name in {"write_file", "edit_file"}:
            before = tree.get(current.path)
            content = current.args["content"] if current.name == "write_file" else (
                tree[current.path].replace(current.args["search"], current.args["replace"], 1)
            )
            tree[current.path] = content
            return {"ok": True, "content": content, "content_change": {
                "path": current.path,
                "before_sha256": hashlib.sha256(before.encode()).hexdigest()
                if before is not None else None,
                "after_sha256": hashlib.sha256(content.encode()).hexdigest(),
            }}
        if current.name == "read_file":
            return {"ok": True, "content": tree.get(current.path, "")}
        return {"ok": True, "detail": "Compiler check only", "environment_mutated": False}

    async def snapshot():
        return dict(tree)

    async def provider(*_args, **_kwargs):
        index = len(calls)
        assert index < len(actions), "authoring started an unnecessary model request"
        name, args = actions[index]
        calls.append((name, dict(args)))
        if protocol == "legacy":
            return f'<omnia:action name="{name}">{json.dumps(args)}</omnia:action>'
        return {"stop_reason": "tool_use", "content": [{
            "type": "tool_use", "id": f"tool-{index}", "name": name, "input": args,
        }]}

    options = {
        "model": "fixture", "execute": execute, "snapshot_files": snapshot,
        "completion_check": gap if callable(gap) else lambda files, evidence: gap,
        "max_steps": steps, "max_segments": segments,
        "edit_deadline": driver.deadline if driver else datetime.now(UTC) + timedelta(hours=1),
        "coordinator_handoff": True, "first_preview": not edit,
        "edit_source_changed": (lambda: tree != baseline) if edit else None,
        "continuation": driver,
    }
    options["bounded_authoring"] = bounded
    if protocol == "legacy":
        result = await agent_builder.run_agent_build(
            **options, system_prompt="MAX source", user_prompt="implement owner request",
            complete=provider, report_managed_build_gap=True, edit_mode=edit,
            bounded_repair=repair,
        )
    else:
        monkeypatch.setattr(agent_native, "_call_messages", provider)
        result = await agent_native.run_native_build(
            **options, system=MAX_COORDINATOR_HANDOFF, task="implement owner request",
            portable_cell=True, initial_files=baseline, source_repair=repair,
        )
    return result, calls, tools, tree


@pytest.mark.parametrize("protocol", ["legacy", "native"])
@pytest.mark.parametrize("edit", [False, True])
@pytest.mark.parametrize("segments", [None, 8])
async def test_normal_authoring_hands_off_current_source_within_twenty_four_turns(
    monkeypatch, protocol, edit, segments,
):
    actions = [action("write_file", path=PAGE, content="implemented entry")]
    actions += [action("write_file", path=f"src/components/part{i}.tsx", content=f"part {i}")
                for i in range(200)]
    result, calls, _tools, tree = await run_script(
        monkeypatch, protocol, actions, edit=edit, segments=segments,
        initial={PAGE: "accepted entry"} if edit else None,
    )
    assert len(calls) <= 24
    assert result.steps == len(calls)
    assert result.segments == 1
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_FINALIZATION_HANDOFF
    assert result.proof_checkpoint is None
    assert all(tree[path] == content for path, content in result.files.items())
    assert tree[PAGE] == "implemented entry"


@pytest.mark.parametrize("protocol", ["legacy", "native"])
@pytest.mark.parametrize("edit", [False, True])
async def test_repeating_green_current_source_hands_off_without_a_third_check(
    monkeypatch, protocol, edit,
):
    result, calls, tools, _tree = await run_script(monkeypatch, protocol, [
        action("write_file", path=PAGE, content="implemented request"),
        action("build"), action("build"),
        action("read_file", path=PAGE), action("done", summary="unneeded request"),
    ], edit=edit, initial={PAGE: "accepted entry"} if edit else None)
    assert 2 <= len(calls) <= 3
    assert 2 <= tools.count("build") <= 3  # Native may own one early compiler check.
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_FINALIZATION_HANDOFF
    assert result.continuation_reason == "repeated_green_source"
    assert result.proof_checkpoint is None


@pytest.mark.parametrize("protocol", ["legacy", "native"])
async def test_first_green_leaves_room_for_the_remaining_multi_file_work(monkeypatch, protocol):
    result, calls, _tools, tree = await run_script(monkeypatch, protocol, [
        action("write_file", path=PAGE, content="implemented entry"), action("build"),
        action("write_file", path="src/lib/owner-action.ts", content="implemented handler"),
        action("write_file", path="src/components/form.tsx", content="mounted form"),
        action("build"), action("done", summary="finished owner request"),
    ])
    assert len(calls) == 6
    assert tree["src/components/form.tsx"] == "mounted form"
    assert result.done


@pytest.mark.parametrize("protocol", ["legacy", "native"])
async def test_green_seed_without_a_model_product_write_is_not_handed_off(monkeypatch, protocol):
    result, calls, _tools, _tree = await run_script(
        monkeypatch, protocol, [action("build")] * 30, steps=4,
        initial={".omnia/cell.json": "{}"}, gap="Actual product page is missing.",
    )
    assert len(calls) <= 4
    assert not result.done and not result.needs_finalization


@pytest.mark.parametrize("protocol", ["legacy", "native"])
@pytest.mark.parametrize("candidate", ["unchanged", "unsafe", "invalid_check", "failed_check"])
async def test_exhaustion_keeps_unchanged_unsafe_or_uncheckable_source_rejected(
    monkeypatch, protocol, candidate,
):
    def broken_check(_files, _evidence):
        raise RuntimeError("local checker is unavailable")

    content = 'const secret = process.env.DATABASE_URL;' if candidate == "unsafe" else "product"
    gap = broken_check if candidate == "failed_check" else {} if candidate == "invalid_check" else (
        "Actual product work is missing."
    )
    result, calls, _tools, _tree = await run_script(
        monkeypatch, protocol, [action("write_file", path=PAGE, content=content)],
        steps=1, initial={PAGE: "product"} if candidate == "unchanged" else None, gap=gap,
    )
    assert len(calls) == 1 and result.segments == 1
    assert not result.needs_finalization and not result.done


@pytest.mark.parametrize("protocol", ["legacy", "native"])
@pytest.mark.parametrize("segments", [None, 3, 8])
@pytest.mark.parametrize("steps", [8, 1000])
async def test_source_gap_at_exhaustion_yields_one_finite_coordinator_repair_handoff(
    monkeypatch, protocol, segments, steps,
):
    actions = [action("write_file", path=PAGE, content="unfinished product")]
    actions += [action("write_file", path=f"src/components/missing{i}.tsx", content=f"part {i}")
                for i in range(100)]
    result, calls, _tools, _tree = await run_script(
        monkeypatch, protocol, actions, steps=steps, segments=segments,
        gap="The requested main action is missing.",
    )
    assert len(calls) == min(steps, 24) and result.segments == 1
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_REPAIR_HANDOFF
    assert result.proof_checkpoint is None
    assert result.continuation_reason == "authoring_budget_exhausted"


class SavedModelResponse(BaseException):
    pass


class LoopRecovery:
    """Retain one accepted response with the real driver's monotonic counter contract."""

    def __init__(self, *, spent=0, interrupt_at=None):
        self.context = {"completed": {}}
        self.state = SimpleNamespace(execution=SimpleNamespace(
            budget=SimpleNamespace(steps=spent), stage="agent",
        ))
        self.interrupt_at = interrupt_at
        self.retained = None
        self.reconcile = False
        self.fresh_calls = 0
        self.deadline = datetime.now(UTC) + timedelta(hours=1)

    def restore_frame(self, kind):
        frame = self.context.get("active_frame") if self.reconcile else None
        assert frame is None or frame["kind"] == kind
        return frame["value"] if frame else None

    async def provider(self, frame, invoke):
        if self.reconcile:
            assert self.context["active_frame"] == frame
            self.reconcile = False
            return self.retained
        self.context["active_frame"] = frame
        self.state.execution.budget.steps += 1
        self.fresh_calls += 1
        response = await invoke()
        if self.fresh_calls == self.interrupt_at:
            self.retained = response
            self.reconcile = True
            raise SavedModelResponse
        return response

    async def tool(self, _key, _action, invoke):
        return await invoke()


@pytest.mark.parametrize("protocol", ["legacy", "native"])
async def test_durable_authoring_counts_turns_spent_before_the_current_window(
    monkeypatch, protocol,
):
    driver = LoopRecovery(spent=23)
    result, calls, _tools, _tree = await run_script(monkeypatch, protocol, [
        action("write_file", path=PAGE, content="last allowed product change"),
        action("write_file", path="src/app/extra.tsx", content="unneeded request"),
    ], driver=driver, bounded=True)
    assert len(calls) == driver.fresh_calls == 1
    assert driver.state.execution.budget.steps == 24
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_FINALIZATION_HANDOFF


@pytest.mark.parametrize("protocol", ["legacy", "native"])
async def test_restored_authoring_context_cannot_spend_a_new_repair_allowance(
    monkeypatch, protocol,
):
    driver = LoopRecovery(spent=23)
    actions = [action("write_file", path=PAGE, content="last allowed product change")]
    actions += [action("write_file", path=f"src/components/resume{i}.tsx", content=f"part {i}")
                for i in range(20)]
    result, calls, _tools, _tree = await run_script(
        monkeypatch, protocol, actions, driver=driver, repair=True,
        initial={PAGE: "retained draft"},
    )
    assert len(calls) == 1
    assert driver.state.execution.budget.steps == 24
    assert result.needs_finalization and not result.done


@pytest.mark.parametrize("protocol", ["legacy", "native"])
async def test_repair_has_one_short_window_after_the_primary_budget_is_spent(monkeypatch, protocol):
    driver = LoopRecovery(spent=24)
    driver.state.execution.stage = "finalization"
    actions = [action("write_file", path=PAGE, content="repaired entry")]
    actions += [action("write_file", path=f"src/components/fix{i}.tsx", content=f"fix {i}")
                for i in range(30)]
    result, calls, _tools, _tree = await run_script(
        monkeypatch, protocol, actions, driver=driver, repair=True, bounded=True,
        initial={PAGE: "broken entry"},
    )
    assert 1 <= len(calls) <= 12
    assert driver.state.execution.budget.steps <= 36
    assert result.needs_finalization and not result.done
    assert result.segments == 1


@pytest.mark.parametrize("protocol", ["legacy", "native"])
@pytest.mark.parametrize("spent", [23, 130])
@pytest.mark.parametrize("already_applied", [False, True])
async def test_resume_reconciles_the_paid_response_without_restarting_authoring(
    monkeypatch, protocol, spent, already_applied,
):
    driver = LoopRecovery(spent=spent, interrupt_at=1)
    with pytest.raises(SavedModelResponse):
        await run_script(monkeypatch, protocol, [
            action("write_file", path=PAGE, content="retained paid change"),
        ], driver=driver, steps=40, bounded=spent == 23)
    paid_turns = driver.state.execution.budget.steps
    result, calls, tools, tree = await run_script(
        monkeypatch, protocol, [], driver=driver, steps=40, bounded=True,
        initial={PAGE: "retained paid change"} if already_applied else None,
    )
    assert calls == [] and driver.fresh_calls == 1
    assert driver.state.execution.budget.steps == paid_turns
    assert tree[PAGE] == "retained paid change"
    assert tools.count("write_file") == 1
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_FINALIZATION_HANDOFF


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("mode", ["build", "edit", "resume"])
@pytest.mark.parametrize("durable", [False, True])
async def test_actual_max_entry_bounds_both_protocols_despite_large_deployment_limits(
    monkeypatch, native, mode, durable,
):
    from yleum_api.core.config import get_settings
    from yleum_api.services import max_behavior_proof, max_finalization, max_generation_contract
    from yleum_api.services.generation import agent_generation
    from yleum_api.services.generation.contracts import (
        GenerationIds,
        GenerationRuntime,
        SourceBaseline,
    )

    baseline = {PAGE: "accepted entry"} if mode != "build" else {}
    tree = dict(baseline)
    calls = []
    driver = LoopRecovery() if durable else None
    settings = get_settings().model_copy(update={
        "use_native_agent": native, "agent_progressive_continuation": True,
        "agent_builder_max_steps": 1000, "agent_max_segments": 8,
    })
    monkeypatch.setattr(agent_generation, "get_settings", lambda: settings)
    monkeypatch.setattr(max_behavior_proof, "freeze_for_turn", AsyncMock(return_value=None))
    monkeypatch.setattr(max_finalization, "primary_action_preview", lambda *_a, **_kw: False)
    monkeypatch.setattr(
        max_generation_contract, "max_source_completion_gap", lambda *_a, **_kw: None,
    )

    async def provider(*_args, **_kwargs):
        number = len(calls)
        path = PAGE if number == 0 else f"src/components/entry{number}.tsx"
        args = {"path": path, "content": f"implemented part {number}"}
        calls.append(path)
        assert number < 30, "the normal entry failed to stop its authoring session"
        if native:
            return {"stop_reason": "tool_use", "content": [{
                "type": "tool_use", "id": f"entry-{number}", "name": "write_file", "input": args,
            }]}
        return '<omnia:action name="write_file">' + json.dumps(args) + "</omnia:action>"

    async def execute(current):
        if current.name == "write_file":
            tree[current.path] = current.args["content"]
        return {"ok": True, "content": tree.get(current.path, ""), "environment_mutated": False}

    snapshot = AsyncMock(side_effect=lambda: dict(tree))
    handle = SimpleNamespace(
        capabilities={"portable_machine": True}, is_portable=lambda: True,
        snapshot_files=snapshot,
        export_files=AsyncMock(side_effect=lambda: {
            path: content for path, content in tree.items() if baseline.get(path) != content
        }),
    )
    runtime = GenerationRuntime(handle=handle, coordinator=SimpleNamespace(
        source_edit_deadline=AsyncMock(return_value=datetime.now(UTC) + timedelta(hours=1)),
    ), continuation=driver)
    monkeypatch.setattr(agent_builder.llm_client, "complete_chat", provider)
    monkeypatch.setattr(agent_native, "_call_messages", provider)
    result, failure = await agent_generation.execute_agent_turn(
        _agent_res=None, _is_edit=mode == "edit", _max_has_generated_snapshot=mode != "build",
        _max_seed_files={}, _max_shell_enabled=False,
        baseline=SourceBaseline(None, "accepted" if baseline else None, baseline),
        ids=GenerationIds(*(uuid4() for _ in range(5))), is_free=False,
        project_info=SimpleNamespace(template="max_miniapp"), prompt_text="Implement the request",
        runtime=runtime,
        plan=SimpleNamespace(
            model="fixture", system="MAX source", stack_guide=MAX_COORDINATOR_HANDOFF,
            skills=None, user="Implement the request", steps=1000, escalate_model=None,
            bare_stack=False,
        ),
        operations=SimpleNamespace(
            execute=execute, emit=AsyncMock(), snapshot_files=snapshot, continuation=driver,
        ),
    )
    assert failure is None
    assert 1 <= len(calls) <= 24
    assert result.segments == 1
    assert result.needs_finalization and not result.done
    assert result.stop_reason == agent_builder.SOURCE_FINALIZATION_HANDOFF
    assert result.files[PAGE] == tree[PAGE] == "implemented part 0"


@pytest.mark.parametrize("handoff", ["ready", "unchanged", "unresolved", "truncated"])
async def test_bounded_targeted_repair_returns_changed_source_to_the_coordinator_checks(
    monkeypatch, handoff,
):
    from yleum_api.services.generation import agent_finalization
    from yleum_api.services.generation.contracts import GenerationRuntime, SourceBaseline
    from yleum_api.services.generation.source_error_classification import SourceFailure

    class CoordinatorBoundary(BaseException):
        pass

    original = {PAGE: "broken product source"}
    tree = dict(original)
    checked_sources = []
    decisions = []

    async def repair_source(**_kwargs):
        if handoff != "unchanged":
            tree[PAGE] = "repaired product source"
        return agent_builder.AgentResult(
            done=False, summary="source only", files=dict(tree), steps=12,
            needs_finalization=True,
            stop_reason=(agent_builder.SOURCE_REPAIR_HANDOFF if handoff == "unresolved"
                         else agent_builder.SOURCE_FINALIZATION_HANDOFF),
            continuation_reason="output_limit" if handoff == "truncated"
            else "authoring_budget_exhausted",
        )

    async def finalize(*, repair_source, **_options):
        ready = await repair_source(
            "Current compiler diagnostic", SourceFailure("type_error", PAGE, (PAGE,)),
        )
        decisions.append(ready)
        if ready:
            # The controller receives current source for deterministic checking.
            checked_sources.append(dict(tree))
        raise CoordinatorBoundary

    snapshot = AsyncMock(side_effect=lambda: dict(tree))
    runtime = GenerationRuntime(
        handle=SimpleNamespace(
            snapshot_files=snapshot, prove_restoration_adaptation=None,
            is_portable=lambda: True,
        ),
        coordinator=SimpleNamespace(
            finalize_with_repair=finalize,
            source_edit_deadline=AsyncMock(return_value=datetime.now(UTC) + timedelta(minutes=10)),
        ),
    )
    monkeypatch.setattr(agent_finalization, "run_native_source_repair", repair_source)
    with pytest.raises(CoordinatorBoundary):
        await agent_finalization.finalize_max_candidate(
            _is_edit=False, _max_has_generated_snapshot=False, _max_shell_enabled=False,
            accumulated="source only", baseline=SourceBaseline(None, None, {}),
            files=original, ids=SimpleNamespace(), is_free=False,
            prompt_text="Implement the request", runtime=runtime,
            plan=SimpleNamespace(user="Implement the request"),
            operations=SimpleNamespace(emit=AsyncMock()), source_handoff=True,
        )
    assert decisions == [handoff == "ready"]
    assert checked_sources == ([tree] if handoff == "ready" else [])
