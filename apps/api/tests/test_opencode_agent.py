"""Portable cell authoring through OpenCode, without an external model call."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

from yleum_api.services.generation import opencode_agent as demo
from yleum_api.services.generation.contracts import GenerationIds


def ids():
    return GenerationIds(*(uuid4() for _ in range(5)))


@pytest.mark.parametrize("report,ok", [
    ("MAX_READY", True),
    ("Проверил приложение.\r\n\r\nMAX_READY\n", True),
    ("MAX_READY\nОстались правки", False),
    ("Не удалось получить MAX_READY", False),
    ("\u0060\u0060\u0060\nMAX_READY\n\u0060\u0060\u0060", False),
    ("Пример\n```text\nMAX_READY", False),
    ("Пример\n~~~\nMAX_READY", False),
    ("Статус MAX_READY подтверждён.\nMAX_READY", True),
    ("MAX_INCOMPLETE\nMAX_READY", False),
    ("MAX_READY\nMAX_READY", False),
    ("", False),
])
def test_ready_requires_an_unambiguous_final_line(report, ok):
    assert demo.ready_report(report) is ok


@pytest.mark.parametrize("fault", ["none", "drift", "build", "managed", "source", "after"])
async def test_saved_product_runs_only_a_fresh_build_before_full_proof(monkeypatch, fault):
    from yleum_api.services.generation.agent_generation import execute_agent_turn

    page = "src/app/page.tsx"
    original = {page: "export default function Page() { return <div>Старт</div> }"}
    product = {page: "export default function Page() { return <button>Бег</button> }"}
    current = dict(original if fault == "drift" else product)
    actions = []

    async def build(action):
        actions.append(action)
        if fault == "after":
            current[page] += "changed"
        return {"ok": fault != "build", "managed_source_gap": "gap" if fault == "managed" else None}

    async def guard(*args, **kwargs):
        return build, lambda *_: "gap" if fault == "source" else None

    monkeypatch.setattr(
        "yleum_api.services.generation.agent_runtime.guard_native_source_contract", guard,
    )
    author = AsyncMock(side_effect=AssertionError("must never call OpenCode"))
    monkeypatch.setattr(demo, "author_in_cell", author)
    turn = execute_agent_turn(
        _agent_res=None, _is_edit=False, _max_has_generated_snapshot=False, _max_seed_files={},
        _max_shell_enabled=False, baseline=SimpleNamespace(files=original), ids=ids(),
        is_free=True, project_info=SimpleNamespace(template="max_miniapp"), prompt_text="Бег",
        runtime=SimpleNamespace(
            handle=SimpleNamespace(), coordinator=None, migration_baseline=original,
            opencode=True, opencode_verify_only=True, legacy_coordinator_handoff=lambda: True,
        ),
        plan=SimpleNamespace(model=demo.SOL_MODEL, user="Бег"),
        operations=SimpleNamespace(
            execute=build, emit=AsyncMock(), snapshot_files=AsyncMock(return_value=current),
        ),
        source_checkpoint=AsyncMock(), workspace_context_files=product,
    )
    if fault == "none":
        result, failure = await turn
        assert not failure and result.needs_finalization and not result.done
        assert result.stop_reason == demo.agent_builder.SOURCE_FINALIZATION_HANDOFF
        assert result.files == product
    else:
        with pytest.raises(demo.ProjectCellInfrastructureError):
            await turn
    assert actions == ([] if fault == "drift" else [demo.agent_builder.Action("build", {})])
    author.assert_not_awaited()


@pytest.mark.parametrize("missing", [False, True])
def test_continue_first_draft_uses_only_trusted_core_migrations(missing):
    from yleum_api.services.max_data_evolution import max_migration_contract_errors
    from yleum_api.services.max_starter_artifacts import STARTER_MIGRATIONS, starter_baseline

    first, second = STARTER_MIGRATIONS
    seed = {p: starter_baseline()[p] for p in STARTER_MIGRATIONS}
    core = {"drizzle/0003_owner_management.sql": "SELECT 1;"}
    product = {"drizzle/0004_runs.sql": "CREATE TABLE runs (id int);", "src/app/page.tsx": "app"}
    files = {**product, **({} if missing else seed)}
    if missing:
        files[first] = ""
    original = dict(files)
    deleted = [second, "obsolete.ts"] if missing else ["obsolete.ts"]
    draft = {"files": files, "deleted_paths": deleted}
    assert max_migration_contract_errors(core, {**core, **seed, **product})

    trusted, restored = demo.restore_starter_migrations(draft, core)
    assert trusted == seed
    assert restored == {"files": {**seed, **product}, "deleted_paths": ["obsolete.ts"]}
    assert files == original
    assert not max_migration_contract_errors({**core, **trusted}, {**core, **restored["files"]})
    unsafe = {**restored["files"], "drizzle/0004_runs.sql": "DROP TABLE runs;"}
    assert max_migration_contract_errors({**core, **trusted}, {**core, **unsafe})
    for path in STARTER_MIGRATIONS:
        assert demo._valid_action("read_file", {"path": path})
        assert not demo._valid_action("write_file", {"path": path, "content": ""})
        assert not demo._valid_action("edit_file", {"path": path, "search": "x", "replace": "y"})
    assert demo._valid_action("write_file", {"path": "drizzle/0004_runs.sql", "content": "ok"})


def test_continue_will_not_replace_a_different_existing_migration():
    from yleum_api.services.max_starter_artifacts import STARTER_MIGRATIONS
    from yleum_api.services.project_cell_errors import ProjectCellInfrastructureError

    different = {STARTER_MIGRATIONS[0]: "CREATE TABLE owner_data(id int);"}
    with pytest.raises(ProjectCellInfrastructureError):
        demo.restore_starter_migrations({"files": {}, "deleted_paths": []}, different)
    with pytest.raises(ProjectCellInfrastructureError):
        demo.restore_starter_migrations({"files": different, "deleted_paths": []}, {})


@pytest.mark.asyncio
@pytest.mark.parametrize("engine,images", [("claude", []), ("sol", [uuid4()])])
async def test_unsupported_input_rejected_before_reservation(engine, images):
    from yleum_api.services.generation.acceptance import ApiError, PromptAcceptance

    owner = uuid4()
    attempt = SimpleNamespace(
        project=SimpleNamespace(owner_id=owner, template="max_miniapp"),
        settings=SimpleNamespace(max_demo_opencode=True),
        payload=SimpleNamespace(reference_image_ids=images),
        generation_engine=engine,
        current_user=SimpleNamespace(id=owner),
    )
    with pytest.raises(ApiError):
        await PromptAcceptance.check_engine_access(attempt)


@pytest.mark.asyncio
async def test_owned_sol_request(monkeypatch):
    job = ids()
    settings = SimpleNamespace(
        mock_llm=False, generation_provider_attempts_enabled=True,
        generation_response_retention_enabled=True, llm_gateway_url="http://gateway:8001/",
    )
    monkeypatch.setattr(demo, "get_settings", lambda: settings)
    post = AsyncMock(return_value=httpx.Response(200, json={"choices": []}))
    monkeypatch.setattr(demo.llm_client, "_chat_post", post)
    tools = [{"type": "function", "function": {"name": "cell_build"}}]
    await demo._complete(job, True, [], tools, 15)
    payload, url, _ = post.await_args.args
    assert url == "http://gateway:8001/v1/chat/completions"
    assert payload["model"] == "gpt-6.2-sol"
    assert payload["tools"] == tools and payload["stream"] is False
    assert payload["user"] == str(job.user_id)
    assert payload["metadata"] == {
        "stage": "agent", "project_id": str(job.project_id), "run_id": str(job.run_id),
        "message_id": str(job.assistant_message_id), "free": True,
    }
    settings.generation_response_retention_enabled = False
    with pytest.raises(demo.OpenCodeRunnerError):
        await demo._complete(job, True, [], tools, 15)
    post.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case", ["edit", "no_diff", "failed_rebuild", "rejected", "stopped", "partial"],
)
async def test_author_only_accepts_changed_verified_source(monkeypatch, case):
    file = "src/app/page.tsx"
    state = {file: "initial"}
    events = AsyncMock()
    builds = []

    async def snapshot():
        return state.copy()

    async def apply(action):
        if action.name == "write_file":
            state[action.path] = action.args["content"]
        else:
            assert action.name == "build"
            builds.append(state[file])
            if state[file] == "broken":
                return {"ok": False}
        return {"ok": True}

    async def cli(*, execute, model, prompt, **kwargs):
        assert model == "gpt-6.2-sol" and "Добавь календарь" in prompt
        for path in ["../x", "/etc/passwd", ".env", ".git/config", "a\\..\\b",
                     next(iter(demo.MAX_SECURITY_LOCKED_FILES))]:
            assert not (await execute("write_file", {"path": path, "content": "x"}))["ok"]
        assert not (await execute("shell", {"command": "id"}))["ok"]
        assert not (await execute("read_file", {"path": file, "start_line": True}))["ok"]
        if case != "no_diff":
            await execute("write_file", {"path": file, "content": "ok"})
        if case == "stopped":
            raise demo.OpenCodeRunnerError("opencode_model_refusal")
        result = await execute("build", {})
        assert result["ok"] is (case not in ("no_diff", "rejected"))
        if case == "failed_rebuild":
            await execute("write_file", {"path": file, "content": "broken"})
        return "MAX_INCOMPLETE" if case == "partial" else "Проверил сборку.\nMAX_READY"

    monkeypatch.setattr(demo, "run_opencode", cli)
    result = await demo.author_in_cell(
        task="Добавь календарь", ids=ids(),
        operations=SimpleNamespace(snapshot_files=snapshot, emit=events),
        execute=apply, check=lambda *_: "missing contract" if case == "rejected" else None,
        free=False, deadline=datetime.now(UTC) + timedelta(seconds=10),
    )
    assert result.done is (case == "edit")
    assert result.files == ({} if case == "no_diff" else {file: state[file]})
    if case == "stopped":
        assert not builds and result.stop_reason == "error"
        assert events.await_args.args[1]["code"] == "opencode_model_refusal"
    if case == "failed_rebuild":
        assert builds == ["ok", "broken"]


@pytest.mark.parametrize(
    "repair,changes,green_at,requested,allowed,success",
    [
        (True, {12: "fix"}, None, 13, 13, True),
        (False, {36: "early"}, None, 49, 48, False),  # reads since the edit
        (False, {48: "initial"}, None, 49, 48, False),  # no-op write
        (False, {48: "new", 60: "initial"}, None, 61, 60, False),  # cycle
        (False, {2: "a", 36: "b", 48: "a"}, None, 49, 48, False),  # non-boundary cycle
        (False, {48: "new", 60: "fix"}, None, 61, 61, True),
        (True, {12: "a", 18: "b", 24: "c"}, None, 25, 24, False),
        (False, {n: str(n) for n in range(48, 97, 12)}, None, 97, 96, False),
        (True, {6: "new"}, 12, 13, 13, True),  # green at the cutoff
        (True, {6: "new"}, 12, 14, 13, False),  # no second final response
        (True, {6: "new", 12: "new"}, 11, 13, 13, True),  # no-op preserves green
        (True, {6: "new", 12: "rejected"}, 11, 13, 13, True),
        (True, {6: "new", 13: "late"}, 12, 13, 13, False),  # report cannot edit
        (True, {12: "a", 18: "b", 23: "c"}, 24, 25, 25, True),
    ],
)
async def test_author_extends_only_for_recent_progress_or_one_verified_report(
    monkeypatch, repair, changes, green_at, requested, allowed, success,
):
    path = "src/app/page.tsx"
    files = {path: "initial"}
    emit = AsyncMock()
    provider = AsyncMock(return_value={})
    built = []

    async def apply(action):
        if action.name == "write_file":
            assert action.args["content"] != "late", "final report must not change verified files"
            if action.args["content"] == "rejected":
                return {"ok": False}
            files[path] = action.args["content"]
        elif action.name == "build":
            built.append(files[path])
        else:
            assert action.name == "read_file"
        return {"ok": True}

    async def cli(*, execute, complete, **kwargs):
        for turn in range(1, requested + 1):
            await complete([], [])
            if turn in changes:
                await execute("write_file", {"path": path, "content": changes[turn]})
            elif turn == green_at:
                assert (await execute("build", {}))["ok"]
            elif turn < requested:
                await execute("read_file", {"path": path})
        return "MAX_READY"

    monkeypatch.setattr(demo, "_complete", provider)
    monkeypatch.setattr(demo, "run_opencode", cli)
    result = await demo.author_in_cell(
        task="Исправь расчёт темпа", ids=ids(), repair=repair,
        operations=SimpleNamespace(snapshot_files=AsyncMock(side_effect=files.copy), emit=emit),
        execute=apply, check=lambda *_: None, free=False,
        deadline=datetime.now(UTC) + timedelta(seconds=30),
    )
    assert provider.await_count == allowed
    assert result.done is success
    assert all(call.args[0] == "agent.step" for call in emit.await_args_list)
    if success:
        assert built == [files[path]]
        assert any("в этом же запуске" in call.args[1].get("human", "")
                   or "итоговый ответ" in call.args[1].get("human", "")
                   for call in emit.await_args_list)
    else:
        assert emit.await_args.args[1]["ok"] is False
        assert emit.await_args.args[1]["human"] == result.summary
        assert result.files == ({} if files[path] == "initial" else files)


async def test_notes_cannot_buy_extra_repair_turns(monkeypatch):
    files = {}
    provider = AsyncMock(return_value={})

    async def apply(action):
        files[action.path] = action.args["content"]
        return {"ok": True}

    async def cli(*, execute, complete, **kwargs):
        for _ in range(12):
            await complete([], [])
        await execute("write_file", {"path": "README.md", "content": "note"})
        await complete([], [])
        pytest.fail("Documentation is not product progress")

    monkeypatch.setattr(demo, "_complete", provider)
    monkeypatch.setattr(demo, "run_opencode", cli)
    result = await demo.author_in_cell(
        task="Исправь темп", ids=ids(), repair=True,
        operations=SimpleNamespace(
            snapshot_files=AsyncMock(side_effect=files.copy), emit=AsyncMock(),
        ),
        execute=apply, check=lambda *_: None, free=True,
        deadline=datetime.now(UTC) + timedelta(seconds=30),
    )
    assert not result.done and "нет новых изменений" in result.summary
    assert provider.await_count == 12


async def test_extension_does_not_restart_the_clock(monkeypatch):
    path = "src/app/page.tsx"
    files = {path: "initial"}
    now = datetime.now(UTC)
    deadline = now + timedelta(seconds=60)
    provider = AsyncMock(return_value={})

    async def apply(action):
        assert action.name == "edit_file"
        files[path] = files[path].replace(action.args["search"], action.args["replace"])
        return {"ok": True}

    async def cli(*, execute, complete, **kwargs):
        nonlocal now
        for _ in range(12):
            await complete([], [])
        await execute("edit_file", {"path": path, "search": "initial", "replace": "fixed"})
        now = deadline - timedelta(seconds=5)
        await complete([], [])
        assert provider.await_args.args[-1] == 5
        now = deadline
        await complete([], [])
        pytest.fail("The original deadline has expired")

    monkeypatch.setattr(demo, "datetime", SimpleNamespace(now=lambda tz: now))
    monkeypatch.setattr(demo, "_complete", provider)
    monkeypatch.setattr(demo, "run_opencode", cli)
    result = await demo.author_in_cell(
        task="Исправь темп", ids=ids(), repair=True,
        operations=SimpleNamespace(
            snapshot_files=AsyncMock(side_effect=files.copy), emit=AsyncMock(),
        ),
        execute=apply, check=lambda *_: None, free=True, deadline=deadline,
    )
    assert not result.done and "истекло" in result.summary and provider.await_count == 13
    assert result.files == {path: "fixed"}
