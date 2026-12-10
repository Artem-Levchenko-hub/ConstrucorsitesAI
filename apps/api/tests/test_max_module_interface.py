import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from yleum_api.core.errors import ApiError
from yleum_api.routers import integration_runtime, max_module_projects
from yleum_api.schemas.max_module_apps import (
    ModuleComposition,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    SuggestModuleInterface,
)
from yleum_api.services.max_module_interface import (
    DESIGN_PATH,
    RENDERER_FILES,
    apply_design_patch,
    design_overlay,
    parse_design_suggestion,
    read_design,
)

CAFE = ModuleComposition(preset="cafe", modules=["catalog", "cart", "orders", "booking"])


def design(roles):
    return ModuleInterfaceDesign.model_validate({"roles": roles})


def test_module_interface_preserves_untouched_roles_and_screen_fields():
    current = design({
        "customer": {"home_title": "Кафе", "screens": {"catalog": {
            "title": "Сезонное меню", "description": "Сезонные блюда", "layout": "list",
        }}},
        "staff": {"home_title": "Текущая смена", "navigation": ["orders"]},
    })
    patch = design({"customer": {
        "primary": "cart", "navigation": ["cart", "catalog"],
        "screens": {"catalog": {"title": None, "layout": "cards"}},
    }})
    result = apply_design_patch(current, patch, CAFE)
    assert result.roles["staff"] == current.roles["staff"]
    assert result.roles["customer"].home_title == "Кафе"
    assert result.roles["customer"].primary == "cart"
    assert result.roles["customer"].screens["catalog"].model_dump() == {
        "title": None, "description": "Сезонные блюда", "layout": "cards",
    }


@pytest.mark.parametrize(
    "role, section", [("customer", "team"), ("staff", "cart"), ("admin", "payments")],
)
def test_module_interface_rejects_sections_unavailable_to_role(role, section):
    with pytest.raises(ValueError, match="доступные выбранной роли"):
        apply_design_patch(
            ModuleInterfaceDesign(), design({role: {"navigation": [section]}}), CAFE,
        )


def test_module_interface_does_not_accept_source_or_duplicate_routes():
    with pytest.raises(ValidationError):
        design({"customer": {"scripts": ["arbitrary source"], "navigation": ["cart"]}})
    with pytest.raises(ValidationError):
        design({"customer": {"navigation": ["cart", "cart"]}})


def test_module_interface_overlay_only_changes_saved_layout_for_an_older_package():
    installed = dict.fromkeys(RENDERER_FILES, "installed renderer")
    installed |= {
        DESIGN_PATH: "{}",
        "drizzle/table.sql": "original SQL",
        "src/lib/modular/cart/store.ts": "installed store",
        "src/lib/modular/catalog/view.tsx": "installed catalog",
    }
    proposed = design({"customer": {"primary": "cart"}})
    changes = design_overlay(installed, proposed, CAFE)
    assert set(changes) == {DESIGN_PATH}
    assert read_design(changes) == proposed
    assert design_overlay(installed | changes, proposed, CAFE) == {}
    del installed["src/lib/modular/interface.ts"]
    with pytest.raises(ValueError, match="обновите установленные модули"):
        design_overlay(installed, proposed, CAFE)


@pytest.mark.parametrize("template", (
    "{}", "```json\n{}\n```", " \n~~~JSON\r\n{}\r\n~~~\n ", "```\n{}\n```",
))
@pytest.mark.parametrize("interrupted", [False, True])
async def test_module_interface_repeat_uses_cached_full_design_after_reset(
    monkeypatch, template, interrupted,
):
    owner, project_id, snapshot = uuid4(), uuid4(), uuid4()
    session = AsyncMock()
    current = design({"customer": {"home_title": "Старый заголовок"}})
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project_id, owner_id=owner), SimpleNamespace(composition=CAFE), None,
    )))
    state = ModuleInterfaceState(snapshot_id=snapshot, editable=True, design=current)
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    settings = SimpleNamespace(
        llm_gateway_url="http://gateway.test",
        max_runtime_ai_model="gemini-3.1-pro-preview-customtools",
    )
    monkeypatch.setattr(integration_runtime, "get_settings", lambda: settings)
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if interrupted and len(requests) == 1:
            return httpx.Response(200, json={"choices": [{
                "message": {"content": '{"roles":{"customer":{"home_title":"Неполный ответ"}}}'},
                "finish_reason": "length",
            }]})
        return httpx.Response(200, json={
            "choices": [{"message": {
                "content": template.format('{"roles":{"customer":{"home_title":null}}}'),
            }, "finish_reason": "stop"}],
        })

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
        **kwargs, transport=httpx.MockTransport(respond),
    ))
    store = SimpleNamespace(record_outcome=AsyncMock())
    reserve = AsyncMock(return_value=store)
    monkeypatch.setattr(max_module_projects, "reserve_runtime_ai", reserve)
    request = SuggestModuleInterface(
        brief="Верни стандартный заголовок", expected_snapshot_id=snapshot, request_id=uuid4(),
    )
    args = (project_id, request, session, SimpleNamespace(id=owner))
    assert await max_module_projects.suggest_module_interface(*args) == ModuleInterfaceDesign()
    expected_calls = 2 if interrupted else 1
    assert len(requests) == expected_calls
    payload = json.loads(requests[0].content)
    assert payload["model"] == "openai/gpt-sol-latest"
    assert payload["max_tokens"] == 128_000
    assert requests[0].extensions["timeout"]["read"] == 250.0
    if interrupted:
        retry = json.loads(requests[1].content)
        assert retry["messages"][0]["content"] != payload["messages"][0]["content"]
        assert retry["messages"][-1] == payload["messages"][-1]
        assert retry["model"] == payload["model"] and retry["max_tokens"] == payload["max_tokens"]
    reserve.return_value = store.record_outcome.await_args.args[0]
    assert reserve.return_value.answer == '{"roles":{}}'
    assert await max_module_projects.suggest_module_interface(*args) == ModuleInterfaceDesign()
    assert len(requests) == expected_calls
    state.editable = False
    with pytest.raises(ApiError, match="актуальный черновик"):
        await max_module_projects.suggest_module_interface(*args)
    state.requires_module_update = True
    with pytest.raises(ApiError, match="обновите установленные модули"):
        await max_module_projects.suggest_module_interface(*args)
    assert len(requests) == expected_calls


@pytest.mark.parametrize("answer", (
    'Some text\n```json\n{"roles":{}}\n```',
    '```json\n{"roles":{}}\n```\n```json\n{"roles":{}}\n```',
    '```python\n{"roles":{}}\n```',
    '```json\n{"roles":{"customer":{"scripts":["script"]}}}\n```',
))
def test_module_interface_rejects_non_json_blocks_and_invalid_designs(answer):
    with pytest.raises(ValidationError):
        parse_design_suggestion(answer)
