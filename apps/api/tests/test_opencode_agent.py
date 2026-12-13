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
        return "MAX_INCOMPLETE" if case == "partial" else "MAX_READY"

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
