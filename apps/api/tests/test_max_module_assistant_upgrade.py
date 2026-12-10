"""Regression coverage for saved assistant requests. Never reaches a model."""

import os
from dataclasses import dataclass
from pathlib import Path
from subprocess import run
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.schemas.integration_runtime import RuntimeAIPublic
from yleum_api.schemas.max_module_apps import AssistantContext, AssistantProfile
from yleum_api.services import max_module_ai_tasks as tasks


@dataclass
class Target:
    project: object
    target: UUID


@pytest.mark.asyncio
async def test_chat_recovery_never_dispatches_and_can_persist_cached_answer(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    target = Target(project, uuid4())
    profile = AssistantProfile(provider="aitunnel", model="configured", instructions="Роль")
    context = AssistantContext(task="module_chat_v1", turn_id=uuid4(), recover_only=True)
    plan = {"status": "pending", "message": "Вопрос", "knowledge": "Открыто до 18", "history": []}
    answer = RuntimeAIPublic(answer="Ответ", model="configured")
    ready = {"status": "ready", **answer.model_dump()}
    rpc = AsyncMock(side_effect=[plan, plan, ready, ready])
    monkeypatch.setattr(tasks.max_management, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(tasks.max_management, "_owned", AsyncMock(return_value=project))
    monkeypatch.setattr(tasks.max_management, "_rpc", rpc)

    async def cache_miss(request, configured, history, start):
        assert request.message == "Вопрос"
        assert "Открыто до 18" in configured.instructions
        await start()
        pytest.fail("Free check reached a paid dispatch")

    with pytest.raises(ApiError) as err:
        await tasks.run_saved_chat(session, project, 42, context, profile, cache_miss)
    assert err.value.code == "integration_operation_unknown"
    cached = AsyncMock(return_value=answer)
    for _ in range(2):
        assert await tasks.run_saved_chat(session, project, 42, context, profile, cached) == answer
    cached.assert_awaited_once()
    assert [call.args[3]["op"] for call in rpc.await_args_list] == [
        "module-assistant-plan",
        "module-assistant-plan",
        "module-assistant-complete",
        "module-assistant-plan",
    ]


@pytest.mark.asyncio
async def test_stale_form_request_cannot_pay_for_another_version(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    target = Target(project, uuid4())
    profile = AssistantProfile(provider="aitunnel", model="configured", instructions="Роль")
    context = tasks.FormTaskContext(task="module_chat_v1", form_submission_id=uuid4())
    plan = {
        "status": "pending",
        "message": "Вопрос",
        "instructions": "Ответ",
        "format": "text",
        "generation": str(uuid4()),
    }
    rpc = AsyncMock(return_value=plan)
    monkeypatch.setattr(tasks.max_management, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(tasks.max_management, "_rpc", rpc)
    infer = AsyncMock()
    with pytest.raises(ApiError) as err:
        await tasks.run_form_task(session, project, 42, context, profile, infer)
    assert err.value.code == "conflict"
    infer.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_cannot_bypass_budget_or_switch_publication(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    target = SimpleNamespace(commit_sha="1" * 40)
    monkeypatch.setattr(tasks.max_management, "_owned", AsyncMock(return_value=project))
    monkeypatch.setattr(tasks.max_management, "_target", AsyncMock(return_value=target))
    files = {"src/lib/modular/assistant/chat.tsx", "src/lib/modular/assistant/rpc.ts"}
    monkeypatch.setattr(tasks.repo, "read_file", lambda _p, _c, f: b"data" if f in files else None)
    with pytest.raises(ApiError):
        await tasks.legacy_chat_guard(session, project)
    files.remove("src/lib/modular/assistant/rpc.ts")
    guard = await tasks.legacy_chat_guard(session, project)
    await guard()
    monkeypatch.setattr(tasks.max_management, "_target", AsyncMock(return_value=object()))
    with pytest.raises(ApiError):
        await guard()


def test_chat_and_tasks_postgres(tmp_path):
    if not os.environ.get("QA_MAX_MODULE_TEST_DATABASE_URL"):
        pytest.skip("Set QA_MAX_MODULE_TEST_DATABASE_URL to an isolated test database")
    root = Path(__file__).resolve().parents[1] / "src/yleum_api/templates/max-modular/v1"
    template = Path(__file__).resolve().parents[2] / "orchestrator/templates/max-miniapp-nextjs"
    deps = Path(os.environ.get("QA_MAX_MODULE_NODE_MODULES", template / "node_modules")).resolve()
    if not (deps / "typescript/lib/typescript.js").is_file():
        pytest.skip("Locked MAX template dependencies unavailable")
    script = tmp_path / "assistant.cjs"
    script.write_text(HARNESS, encoding="utf-8")
    result = run(
        ["node", str(script), str(root)],
        env={**os.environ, "QA_MAX_MODULE_NODE_MODULES": str(deps)},
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr


HARNESS = r"""
const assert = require("node:assert/strict");
const { randomUUID: id } = require("node:crypto");
const path = require("node:path"),
  fs = require("node:fs");
const deps = process.env.QA_MAX_MODULE_NODE_MODULES;
const root = process.argv[2];
const ts = require(path.join(deps, "typescript"));
const read = (f) => fs.readFileSync(path.join(root, f), "utf8");
const schema = "chat_" + id().replaceAll("-", "");
const pool = new (require(path.join(deps, "pg")).Pool)({
  connectionString: process.env.QA_MAX_MODULE_TEST_DATABASE_URL,
  options: "-c search_path=" + schema,
});
const sql = (q, args) => pool.query(q, args);
const modules = { zod: require(path.join(deps, "zod")), "@/lib/db": { pool } };
function load(file) {
  const compiled = ts.transpileModule(read(file), {
    compilerOptions: {
      esModuleInterop: true,
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  });
  const out = {};
  new Function("require", "exports", compiled.outputText)(
    (key) => modules[key] ?? require(key),
    out,
  );
  return out;
}
function form(data) {
  const f = new FormData();
  for (const [k, v] of Object.entries(data)) f.set(k, v);
  return f;
}
const admin = { id: "13", role: "admin" },
  staff = { id: "14", role: "staff" },
  alice = { id: "1", role: "customer" },
  bob = { id: "2", role: "customer" };
async function test() {
  await sql("create schema " + schema);
  await sql(read("common/drizzle/0100_module_team.sql"));
  await sql(
    "insert into module_team(max_user_id,role) values('13','admin'),('14','staff')",
  );
  await sql("create table module_form_submissions(id uuid primary key,owner_id text)");
  await sql(read("modules/ai_tasks/drizzle/0166_module_ai_tasks.sql"));
  await sql(
    "insert into module_ai_task_settings values(1,'Старая задача','Старая инструкция','text')",
  );
  for (const [module, name] of [
    ["assistant", "0194_module_chat_policy"],
    ["assistant", "0195_module_chat_turns"],
    ["assistant", "0196_module_chat_usage"],
    ["ai_tasks", "0197_module_task_versions"],
  ]) {
    await sql(read("modules/" + module + "/drizzle/" + name + ".sql"));
  }
  modules["./business-trial"] = modules["@/lib/modular/business-trial"] =
    load("common/src/lib/modular/business-trial.ts");
  for (const name of ["transaction", "access"])
    modules["@/lib/modular/" + name] = load("common/src/lib/modular/" + name + ".ts");
  const chat = (modules["@/lib/modular/assistant/store"] = load(
    "modules/assistant/src/lib/modular/assistant/store.ts",
  ));
  modules["./store"] = chat;
  const rpc = (modules["@/lib/modular/assistant/rpc"] = load(
    "modules/assistant/src/lib/modular/assistant/rpc.ts",
  ));
  assert.equal(await rpc.handleModuleAssistant({ op: "module-ai-plan" }), null);
  assert.equal(
    (
      await rpc.handleModuleAssistant({
        op: "module-assistant-complete",
        actor: "1",
        turn: id(),
        answer_zlib: "x",
        model: "m",
      })
    ).status,
    400,
  );
  modules["@/lib/modular/forms/store"] = {
    loadOwnFormSubmission: async (actor, submission) =>
      (
        await sql("select id from module_form_submissions where id=$1 and owner_id=$2", [
          submission,
          actor.id,
        ])
      ).rowCount
        ? { id: submission, title: "Анкета", answers: [{ label: "Город", value: "Томск" }] }
        : null,
  };
  const tasks = (modules["./store"] = load(
    "modules/ai_tasks/src/lib/modular/ai_tasks/store.ts",
  ));
  const taskRpc = load("modules/ai_tasks/src/lib/modular/ai_tasks/rpc.ts");
  const page = (actor) => chat.chatPage(actor, false, 0);
  assert.equal((await page(admin)).admin.config.days, 30);
  const settings = form({
    revision: 1,
    knowledge: "Открыто до 18",
    days: 7,
    daily: 1,
    personal: 1,
  });
  assert.equal(await chat.savePolicy(staff, settings), false);
  assert.equal(await chat.savePolicy(admin, settings), true);
  assert.equal(await chat.savePolicy(admin, settings), false);
  const a = await chat.createQuestion(alice, "Вы открыты?", false);
  const b = await chat.createQuestion(bob, "Можно завтра?", false);
  assert.equal((await chat.readTurn(alice.id, a)).knowledge, "Открыто до 18");
  assert.equal((await chat.readTurn(bob.id, a)).status, "missing");
  const attempts = [id(), id()];
  const claims = await Promise.all([
    chat.claimTurn(alice.id, a, attempts[0]),
    chat.claimTurn(bob.id, b, attempts[1]),
  ]);
  assert.equal(claims.filter((x) => x.claimed).length, 1);
  assert.equal(claims.filter((x) => x.limited).length, 1);
  const won = claims.findIndex((x) => x.claimed);
  const person = [alice, bob][won],
    turn = [a, b][won];
  assert.equal((await chat.refuseTurn(person.id, turn, id())).released, false);
  assert.equal((await chat.refuseTurn(person.id, turn, attempts[won])).released, true);
  assert.equal((await chat.claimTurn(alice.id, a, id())).claimed, true);
  assert.equal((await chat.finishTurn(alice.id, a, "До 18", "m")).answer, "До 18");
  assert.equal((await chat.finishTurn(alice.id, a, "Изменено", "m")).answer, "До 18");
  const q = await chat.createQuestion(alice, "А завтра?", false);
  assert.equal((await chat.readTurn(alice.id, q)).history.length, 2);
  assert.equal((await page(staff)).inbox.length, 0);
  const share = form({ id: q, op: "forward" });
  assert.equal(await chat.contact(bob, share), false);
  assert.equal(await chat.contact(alice, share), true);
  assert.equal((await page(staff)).inbox[0].question, "А завтра?");
  assert.equal((await chat.readTurn(alice.id, q)).status, "missing");
  const reply = form({ id: q, op: "answer", reply: "Да" });
  assert.equal(await chat.contact(bob, reply), false);
  assert.equal(await chat.contact(staff, reply), true);
  assert.equal(await chat.contact(admin, reply), false);
  assert.equal((await page(alice)).turns.at(-1).reply, "Да");
  const direct = await chat.createQuestion(bob, "К сотруднику", true);
  await sql("delete from module_team where max_user_id='14'");
  assert.equal(
    await chat.contact(staff, form({ id: direct, op: "answer", reply: "Нет" })),
    false,
  );
  assert.equal(await chat.contact(alice, form({ op: "clear", confirm: "yes" })), true);
  assert.equal((await page(alice)).turns.length, 0);
  assert.equal((await page(admin)).admin.used, 1);
  await sql("update module_chat_turns set created_at=now()-interval '8 days'");
  assert.equal((await page(bob)).turns.length, 0);

  const submission = id();
  await sql("insert into module_form_submissions values($1,'1')", [submission]);
  const config = form({
    title: "Новая задача",
    instructions: "Подготовь список",
    format: "text",
    revision: "",
  });
  assert.equal(await tasks.saveTaskSettings(staff, config), false);
  assert.equal(await tasks.saveTaskSettings(admin, config), true);
  assert.equal(await tasks.saveTaskSettings(admin, config), false);
  assert.equal((await tasks.instructionHistory(admin)).length, 2);
  assert.equal((await tasks.instructionHistory(staff)).length, 0);
  assert.equal((await tasks.planTask(alice, submission, true)).status, "missing");
  assert.equal((await tasks.planTask(bob, submission)).status, "missing");
  const plan = await tasks.planTask(alice, submission);
  assert.equal(plan.generation, null);
  const dispatch = id();
  assert.equal(
    (await tasks.claimTaskDispatch(alice, submission, dispatch, null)).limited,
    true,
  );
  settings.set("revision", 2);
  settings.set("daily", "");
  settings.set("personal", "");
  assert.equal(await chat.savePolicy(admin, settings), true);
  assert.equal(
    (await tasks.claimTaskDispatch(alice, submission, dispatch, null)).claimed,
    true,
  );
  assert.equal(
    (await tasks.claimTaskDispatch(alice, submission, id(), null)).claimed,
    false,
  );
  const repeat = form({ submission, dispatch, consent: "yes" });
  assert.equal(await tasks.prepareRepeat(alice, repeat), false);
  assert.equal(
    (await tasks.completeTask(bob, submission, "Нет", "m", null)).status,
    "missing",
  );
  assert.equal(
    (await tasks.completeTask(alice, submission, "Есть", "m", null)).status,
    "ready",
  );
  assert.equal((await tasks.planTask(alice, submission, true)).answer, "Есть");
  assert.equal(await tasks.prepareRepeat(bob, repeat), false);
  assert.equal(await tasks.prepareRepeat(alice, form({ submission, dispatch })), false);
  const race = await Promise.all([
    tasks.prepareRepeat(alice, repeat),
    tasks.prepareRepeat(alice, repeat),
  ]);
  assert.equal(race.filter(Boolean).length, 1);
  assert.equal((await tasks.archivedAnswers(alice, [submission]))[0].answer, "Есть");
  assert.equal((await tasks.archivedAnswers(bob, [submission])).length, 0);
  const generation = (await tasks.ownTaskRuns(alice, [submission])).get(
    submission,
  ).generation;
  assert.ok(generation);
  assert.equal(
    (await tasks.claimTaskDispatch(alice, submission, id(), null)).claimed,
    false,
  );
  assert.equal(
    (await tasks.claimTaskDispatch(alice, submission, id(), generation)).claimed,
    true,
  );
  assert.equal(
    (await tasks.completeTask(alice, submission, "Старый", "m", null)).status,
    "missing",
  );
  const encoded = require("node:zlib").deflateSync(Buffer.from("Новый")).toString("base64");
  const res = await taskRpc.handleModuleAiTask({
    op: "module-ai-complete",
    actor: alice.id,
    submission,
    generation,
    model: "m",
    answer_zlib: encoded,
  });
  assert.equal((await res.json()).answer, "Новый");
}
test()
  .finally(async () => {
    try {
      await sql("drop schema if exists " + schema + " cascade");
    } finally {
      await pool.end();
    }
  })
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
"""


def test_chat_forms_keep_the_action_when_browser_omits_submitter():
    root = Path(__file__).resolve().parents[1] / "src/yleum_api/templates/max-modular/v1/modules"
    chat = (root / "assistant/src/lib/modular/assistant/view.tsx").read_text(encoding="utf-8")
    for action in ("answer", "forward", "clear"):
        assert f'<input type="hidden" name="op" value="{action}"' in chat
    tasks = (root / "ai_tasks/src/lib/modular/ai_tasks/view.tsx").read_text(encoding="utf-8")
    assert '<input type="checkbox" name="consent" value="yes" required' in tasks
