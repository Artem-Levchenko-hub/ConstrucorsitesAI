import base64
import json
import zlib
from dataclasses import dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.schemas.integration_runtime import RuntimeAIPublic
from yleum_api.schemas.max_module_apps import AssistantProfile
from yleum_api.services import max_module_ai_tasks
from yleum_api.services.max_module_ai_tasks import (
    FormTaskContext,
    format_task_result,
    run_form_task,
)


@dataclass
class FakeTarget:
    project: object
    target: UUID


def test_meal_plan_requires_every_day_in_order():
    days = [
        {"day": day, "meals": ["Завтрак", "Обед", "Ужин"]} for day in range(1, 31)
    ]
    valid = RuntimeAIPublic(answer=json.dumps({"days": days}, ensure_ascii=False), model="stub")
    result = format_task_result(valid, "meal_plan")
    assert result.answer.startswith("День 1\nЗавтрак\nОбед\nУжин")
    assert result.answer.count("День ") == 30
    assert "День 30\n" in result.answer
    days[-1]["day"] = 29
    with pytest.raises(ApiError, match="полное меню"):
        format_task_result(
            valid.model_copy(update={"answer": json.dumps({"days": days})}), "meal_plan",
        )


def test_result_accepts_a_full_cyrillic_menu_larger_than_an_ordinary_owner_request():
    meal = "Каша с ягодами и орехами, чай без сахара. " * 4
    days = [{"day": day, "meals": [meal] * 3} for day in range(1, 31)]
    raw = RuntimeAIPublic(answer=json.dumps({"days": days}, ensure_ascii=False), model="stub")
    result = format_task_result(raw, "meal_plan")
    assert result.answer.count("День ") == 30
    assert len(result.answer.encode("utf-8")) > 16 * 1024
    assert len(result.answer.encode("utf-8")) < 64 * 1024


@pytest.mark.asyncio
async def test_job_loads_owner_settings_and_replays_saved_result(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    task = FormTaskContext(task="module_chat_v1", form_submission_id=uuid4())
    profile = AssistantProfile(provider="aitunnel", model="configured", instructions="Чат")
    target = FakeTarget(project=project, target=uuid4())
    answer = RuntimeAIPublic(answer="Готовый результат", model="configured")
    ready = {"status": "ready", **answer.model_dump()}
    rpc = AsyncMock(side_effect=[
        {
            "status": "pending", "instructions": "Сделай отчёт",
            "format": "text", "message": "Данные",
        },
        {"claimed": True}, ready, ready,
    ])
    broker = max_module_ai_tasks.max_management
    monkeypatch.setattr(broker, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(broker, "_owned", AsyncMock(return_value=project))
    monkeypatch.setattr(max_module_ai_tasks.max_management, "_rpc", rpc)
    async def dispatch(request, task_profile, output, start):
        await start()
        return answer

    infer = AsyncMock(side_effect=dispatch)
    for _ in range(2):
        assert await run_form_task(session, project, 42, task, profile, infer) == answer
    infer.assert_awaited_once()
    request, task_profile, output, _ = infer.await_args.args
    assert request.message == "Данные"
    assert request.idempotency_key == f"module-form-task:{task.form_submission_id}"
    assert "Сделай отчёт" in task_profile.instructions
    assert output == "text"
    assert [call.args[3]["op"] for call in rpc.await_args_list] == [
        "module-ai-plan", "module-ai-dispatch", "module-ai-complete", "module-ai-plan",
    ]
    for call in rpc.await_args_list:
        assert call.args[3]["actor"] == "42"
        assert call.args[3]["submission"] == str(task.form_submission_id)
    persisted = rpc.await_args_list[2].args[3]["answer_zlib"]
    assert zlib.decompress(base64.b64decode(persisted)).decode() == answer.answer


@pytest.mark.asyncio
async def test_missing_owned_submission_does_not_dispatch_inference(monkeypatch):
    target = SimpleNamespace(target=uuid4())
    broker = max_module_ai_tasks.max_management
    monkeypatch.setattr(broker, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(broker, "_rpc", AsyncMock(return_value={"status": "missing"}))
    infer = AsyncMock()
    with pytest.raises(ApiError) as error:
        await run_form_task(
            AsyncMock(), SimpleNamespace(id=uuid4(), owner_id=uuid4()), 99,
            FormTaskContext(task="module_chat_v1", form_submission_id=uuid4()),
            AssistantProfile(provider="llmgw", model="configured", instructions="Чат"), infer,
        )
    assert error.value.status_code == 404
    infer.assert_not_awaited()


@pytest.mark.asyncio
async def test_lost_save_does_not_infer_again_after_cache_expiry(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    task = FormTaskContext(task="module_chat_v1", form_submission_id=uuid4())
    profile = AssistantProfile(provider="aitunnel", model="configured", instructions="Чат")
    target = FakeTarget(project=project, target=uuid4())
    pending = {"status": "pending", "instructions": "Задача", "format": "text", "message": "Данные"}
    broker = max_module_ai_tasks.max_management
    monkeypatch.setattr(broker, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(broker, "_owned", AsyncMock(return_value=project))
    monkeypatch.setattr(broker, "_rpc", AsyncMock(side_effect=[
        pending, {"claimed": True}, TimeoutError(), pending, {"claimed": False},
    ]))
    provider = AsyncMock(return_value=RuntimeAIPublic(answer="Готово", model="configured"))

    async def infer(request, configured, output, start):
        # A fresh reservation would exist again after Redis expiry.
        await start()
        return await provider()

    with pytest.raises(ApiError, match="сохранить результат"):
        await run_form_task(session, project, 42, task, profile, infer)
    with pytest.raises(ApiError) as repeat:
        await run_form_task(session, project, 42, task, profile, infer)
    assert repeat.value.code == "integration_operation_unknown"
    provider.assert_awaited_once()


@pytest.mark.asyncio
async def test_confirmed_rate_limit_releases_only_the_refused_attempt(monkeypatch):
    session = AsyncMock()
    project = SimpleNamespace(id=uuid4(), owner_id=uuid4())
    task = FormTaskContext(task="module_chat_v1", form_submission_id=uuid4())
    profile = AssistantProfile(provider="aitunnel", model="configured", instructions="Чат")
    target = FakeTarget(project=project, target=uuid4())
    pending = {"status": "pending", "instructions": "Задача", "format": "text", "message": "Данные"}
    broker = max_module_ai_tasks.max_management
    monkeypatch.setattr(broker, "_prepare", AsyncMock(return_value=target))
    monkeypatch.setattr(broker, "_owned", AsyncMock(return_value=project))
    rpc = AsyncMock(side_effect=[pending, {"claimed": True}, {"released": True}])
    monkeypatch.setattr(broker, "_rpc", rpc)

    async def infer(request, configured, output, start):
        await start()
        raise ApiError("rate_limited", "Попробуйте чуть позже", 429)

    with pytest.raises(ApiError) as error:
        await run_form_task(session, project, 42, task, profile, infer)
    assert error.value.code == "rate_limited"
    claim, refused = (call.args[3] for call in rpc.await_args_list[1:])
    assert claim["op"] == "module-ai-dispatch"
    assert refused["op"] == "module-ai-refused"
    assert refused["attempt"] == claim["attempt"]
