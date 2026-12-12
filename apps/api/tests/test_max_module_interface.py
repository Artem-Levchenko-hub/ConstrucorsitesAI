import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError

from yleum_api.core.errors import ApiError
from yleum_api.routers import integration_runtime, max_module_projects
from yleum_api.schemas.integration_runtime import RuntimeAIPublic
from yleum_api.schemas.max_module_apps import (
    ModuleComposition,
    ModuleId,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    ModuleTheme,
    SuggestModuleInterface,
    SuggestModuleTheme,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import max_module_interface
from yleum_api.services.max_module_interface import (
    DESIGN_PATH,
    RENDERER_FILES,
    apply_design_patch,
    design_overlay,
    parse_design_suggestion,
    read_design,
)
from yleum_api.services.max_module_package import assemble_module_sources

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
    screen = result.roles["customer"].screens["catalog"]
    assert screen.title is None
    assert screen.model_dump(exclude_none=True) == {
        "description": "Сезонные блюда", "layout": "cards",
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


def test_visual_design_updates_only_the_renderer_and_keeps_form_actions(monkeypatch):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator", "requests"])
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Маршрут 24"), composition,
    ).files
    preview = Path(__file__).resolve().parents[2] / "web/src/lib/max-module-visual"
    for name in ("interface-visual.tsx", "interface-visual.module.css"):
        assert package[f"src/lib/modular/{name}"] == (preview / name).read_text(encoding="utf-8")
    legacy = package.copy()
    old_sources = {
        path: f"stock v1 source: {path}" for path in max_module_interface._COMPATIBLE_SOURCES
    }
    legacy.update(old_sources)
    monkeypatch.setattr(max_module_interface, "_COMPATIBLE_SOURCES", {
        path: (hashlib.sha256(source.encode()).hexdigest(),) for path, source in old_sources.items()
    })
    for path in max_module_interface._VISUAL_FILES:
        legacy.pop(path)
    proposal = design({"customer": {
        "home_blocks": ["artwork", "intro", "cards", "sections"],
        "home_artwork": {
            "background": "#15263b",
            "shapes": [{
                "kind": "line", "points": [[40, 95], [100, 66], [267, 32]],
                "width": 4, "color": "#86f3bd",
            }],
        },
        "home_cards": [{"section": "calculator", "title": "Рассчитать маршрут", "tone": "accent"}],
        "screens": {"forms": {"form_steps": [
            {"title": "Маршрут", "fields": 2}, {"title": "Детали", "fields": 1},
        ]}},
    }})
    update = design_overlay(legacy, proposal, composition)
    assert set(update) == {DESIGN_PATH, *old_sources, *max_module_interface._VISUAL_FILES}
    assert read_design(update) == proposal
    assert design_overlay(legacy | update, proposal, composition) == {}
    response_path = "src/lib/modular/forms/respond.tsx"
    legacy[response_path] = "custom form response"
    appearance = design({"customer": {"visual_style": "gallery"}})
    assert response_path not in design_overlay(legacy, appearance, composition)
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(legacy, proposal, composition)
    legacy["src/app/page.tsx"] = "custom source"
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(legacy, proposal, composition)


@pytest.mark.asyncio
async def test_interface_capabilities_keep_custom_form_working(monkeypatch):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator"])
    project_id, snapshot_id = uuid4(), uuid4()
    files = assemble_module_sources(
        project_id, MaxProjectConfigPayload.default_for("Демо"), composition,
    ).files
    files["src/lib/modular/forms/respond.tsx"] = "custom form response"
    monkeypatch.setattr(max_module_projects.repo, "read_files", lambda *_: files)
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(
        id=snapshot_id, project_id=project_id, commit_sha="a" * 40,
    )
    state = await max_module_projects._interface_state(
        session, SimpleNamespace(id=project_id, current_snapshot_id=snapshot_id),
        SimpleNamespace(state="ready"), composition,
    )
    assert state.supports_visual_design and not state.supports_form_steps


@pytest.mark.parametrize("preset", ["retail", "beauty", "cafe"])
def test_styling_all_modules_preserves_installed_sources_and_role_settings(preset):
    composition = ModuleComposition(
        preset=preset, modules=list(get_args(ModuleId)), integrations=["max-notifications"],
    )
    installed = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Демо"), composition,
    ).files
    current = design({
        "customer": {"primary": "calculator", "navigation": ["calculator", "forms"],
                     "screens": {"calculator": {"title": "Смета", "form_steps": [
                         {"title": "Параметры", "fields": 2},
                     ]}}},
        "staff": {"primary": "requests"},
        "admin": {"navigation": ["team", "analytics"]},
    })
    patch = design({
        "customer": {"visual_style": "editorial"},
        "staff": {"visual_style": "gallery"},
        "admin": {"visual_style": "poster"},
    })
    result = apply_design_patch(current, patch, composition)
    reset = design({role: {"visual_style": None} for role in current.roles})
    assert apply_design_patch(result, reset, composition) == current
    changes = design_overlay(installed, result, composition)
    assert set(changes) == {DESIGN_PATH}
    assert read_design(installed | changes) == result


def test_visual_design_rejects_new_routes_raw_graphics_and_non_customer_form_steps():
    with pytest.raises(ValueError, match="доступные выбранной роли"):
        apply_design_patch(ModuleInterfaceDesign(), design({
            "customer": {"home_cards": [{"section": "team", "title": "Управление"}]},
        }), CAFE)
    forms = ModuleComposition(preset="retail", modules=["forms"])
    with pytest.raises(ValueError, match="только в анкете"):
        apply_design_patch(ModuleInterfaceDesign(), design({
            "admin": {"screens": {"forms": {"form_steps": [{"title": "Шаг", "fields": 2}]}}},
        }), forms)
    with pytest.raises(ValidationError, match="color"):
        design({"customer": {"home_artwork": {"background": "#15263b", "shapes": [
            {"kind": "circle", "x": 12, "y": 12, "radius": 5, "color": "url(https://example.org/art)"},
        ]}}})


@pytest.mark.parametrize("template", (
    "{}", "```json\n{}\n```", " \n~~~JSON\r\n{}\r\n~~~\n ", "```\n{}\n```",
))
@pytest.mark.parametrize("interrupted", [False, True])
async def test_module_interface_repeat_uses_cached_full_design_after_reset(
    monkeypatch, template, interrupted,
):
    owner, project_id, snapshot = uuid4(), uuid4(), uuid4()
    session = AsyncMock()
    session.scalar.return_value = snapshot
    current = design({"customer": {"home_title": "Старый заголовок"}})
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project_id, owner_id=owner, name="Кафе"),
        SimpleNamespace(composition=CAFE),
        None,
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
    lease, reserve, finish, release = allowance(monkeypatch)
    request = SuggestModuleInterface(
        brief="Верни стандартный заголовок", expected_snapshot_id=snapshot, request_id=uuid4(),
    )
    args = (project_id, request, session, SimpleNamespace(id=owner))
    assert await max_module_projects.suggest_module_interface(*args) == ModuleInterfaceDesign()
    expected_calls = 2 if interrupted else 1
    assert len(requests) == expected_calls
    payload = json.loads(requests[0].content)
    assert payload["model"] == "openai/gpt-sol-latest"
    assert payload["metadata"] == {
        "project_id": str(project_id), "free": True, "require_billing": False,
        "stage": "module_design",
    }
    assert payload["max_tokens"] == 128_000
    assert requests[0].extensions["timeout"]["read"] == 250.0
    if interrupted:
        retry = json.loads(requests[1].content)
        assert retry["messages"][0]["content"] != payload["messages"][0]["content"]
        assert retry["messages"][-1] == payload["messages"][-1]
        assert retry["model"] == payload["model"] and retry["max_tokens"] == payload["max_tokens"]
    assert finish.await_count == 1
    finish.assert_awaited_once_with(session, lease, '{"roles":{}}')
    reserve.return_value = finish.await_args.args[2]
    assert await max_module_projects.suggest_module_interface(*args) == ModuleInterfaceDesign()
    assert finish.await_count == 1
    release.assert_not_awaited()
    assert len(requests) == expected_calls
    reserve.return_value = uuid4()
    session.scalar.return_value = uuid4()  # A newer snapshot arrived during inference.
    with pytest.raises(ApiError, match="Черновик изменился"):
        await max_module_projects.suggest_module_interface(*args)
    release.assert_awaited_once_with(session, reserve.return_value)
    assert finish.await_count == 1
    expected_calls += 1
    state.editable = False
    with pytest.raises(ApiError, match="актуальный черновик"):
        await max_module_projects.suggest_module_interface(*args)
    state.requires_module_update = True
    with pytest.raises(ApiError, match="обновите установленные модули"):
        await max_module_projects.suggest_module_interface(*args)
    assert len(requests) == expected_calls


def allowance(monkeypatch):
    lease = uuid4()
    reserve, finish, release = AsyncMock(return_value=lease), AsyncMock(), AsyncMock()
    for name, method in (("reserve", reserve), ("finish", finish), ("release", release)):
        monkeypatch.setattr(max_module_projects.module_design_allowance, name, method)
    monkeypatch.setattr(max_module_projects.module_design_allowance, "record_progress", AsyncMock())
    return lease, reserve, finish, release


@pytest.mark.parametrize("failure,expected", [
    ("quota", "design_allowance_exhausted"), ("provider", "integration_provider_unavailable"),
    ("invalid", "integration_response_invalid"), ("unchanged", "validation_failed"),
    ("gateway_budget", "integration_provider_unavailable"), ("stale", "revision_conflict"),
    ("catalog_no_change", "validation_failed"),
    ("catalog_metadata", "integration_response_invalid"),
    ("repair_contrast", None), ("repair_unchanged", None),
])
async def test_theme_validates_and_repairs_before_settlement(monkeypatch, failure, expected):
    owner, project = uuid4(), uuid4()
    session = AsyncMock()
    lease, reserve, finish, release = allowance(monkeypatch)
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project, owner_id=owner), SimpleNamespace(composition=CAFE),
        SimpleNamespace(state="ready"),
    )))
    config = SimpleNamespace(
        config_version=2, config={"app_name": "Кафе", "app_type": "catalog", "summary": "Меню"},
    )
    monkeypatch.setattr(max_module_projects, "_style_config", AsyncMock(return_value=config))
    monkeypatch.setattr(max_module_projects, "_appearance_catalog_state", AsyncMock(
        return_value=("supported", None),
    ))
    current = ModuleTheme(accent="#000000", surface="#ffffff", radius=4, font="serif")
    if failure == "catalog_no_change":
        current = current.model_copy(update={"palette_id": "cobalt"})
    monkeypatch.setattr(max_module_projects, "_current_theme", lambda *_, **__: current)
    manual = {"accent", "surface", "radius", "font"}
    answer = RuntimeAIPublic(answer=current.model_dump_json(include=manual), model="test")
    provider = AsyncMock(return_value=answer)
    if failure == "quota":
        reserve.side_effect = ApiError("design_allowance_exhausted", "test quota", 409)
    if failure == "provider":
        provider.side_effect = ApiError("integration_provider_unavailable", "test failure", 503)
    if failure == "invalid":
        provider.return_value = RuntimeAIPublic(answer="invalid", model="test")
    if failure == "catalog_metadata":
        supplied = current.model_copy(update={"palette_id": "cobalt", "font": "sans"})
        provider.return_value = RuntimeAIPublic(answer=supplied.model_dump_json(), model="test")
    if failure == "stale":
        session.scalar.return_value = config.config_version + 1
        provider.return_value = RuntimeAIPublic(
            answer=current.model_copy(update={"font": "sans"}).model_dump_json(include=manual),
            model="test",
        )
    if failure.startswith("repair_"):
        rejected = (
            current.model_dump_json(include=manual)
            if failure == "repair_unchanged"
            else '{"accent":"#eeeeee","surface":"#ffffff","radius":4,"font":"sans"}'
        )
        improved = ModuleTheme(accent="#0052cc", surface="#f4f6f9", radius=8, font="sans")
        fenced = "```json\n" + improved.model_dump_json(include=manual) + "\n```"
        provider.side_effect = [
            RuntimeAIPublic(answer=rejected, model="openai/gpt-sol-latest"),
            RuntimeAIPublic(answer=fenced, model="openai/gpt-sol-latest"),
        ]
        session.scalar.return_value = config.config_version
    if failure == "gateway_budget":
        client = httpx.AsyncClient
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(
            **kwargs, transport=httpx.MockTransport(lambda _: httpx.Response(402)),
        ))
        monkeypatch.setattr(integration_runtime, "get_settings", lambda: SimpleNamespace(
            llm_gateway_url="http://gateway.test", max_runtime_ai_model="test",
        ))
    else:
        monkeypatch.setattr(max_module_projects, "_request_gateway_ai", provider)
    if expected is None:
        assert await max_module_projects.suggest_module_theme(
            project, SuggestModuleTheme(brief="Светлее", request_id=uuid4()),
            session, SimpleNamespace(id=owner),
        ) == improved
        first, retry = (call.kwargs for call in provider.await_args_list)
        for request in (first, retry):
            assert request["model"] == "openai/gpt-sol-latest"
            assert request["max_tokens"] == 128_000
            assert request["timeout_seconds"] == 250.0
            assert request["require_complete"] is True
            assert request["user_message"] == "Светлее"
        assert retry["system_prompt"] != first["system_prompt"]
        stages = max_module_projects.module_design_allowance.record_progress.await_args_list
        assert [entry.args for entry in stages] == [
            (lease, "generating"), (lease, "checking"), (lease, "retrying"), (lease, "checking"),
        ]
        finish.assert_awaited_once_with(session, lease, improved.model_dump_json())
        release.assert_not_awaited()
        return
    with pytest.raises(ApiError) as error:
        await max_module_projects.suggest_module_theme(
            project, SuggestModuleTheme(brief="Светлее", request_id=uuid4()),
            session, SimpleNamespace(id=owner),
        )
    assert error.value.code == expected
    finish.assert_not_awaited()
    if failure == "quota":
        provider.assert_not_awaited()
        release.assert_not_awaited()
    else:
        release.assert_awaited_once_with(session, lease)
        if failure != "gateway_budget":
            assert provider.await_args.kwargs["included_module_edit"] is True


@pytest.mark.parametrize("answer", (
    'Some text\n```json\n{"roles":{}}\n```',
    '```json\n{"roles":{}}\n```\n```json\n{"roles":{}}\n```',
    '```python\n{"roles":{}}\n```',
    '```json\n{"roles":{"customer":{"scripts":["script"]}}}\n```',
))
def test_module_interface_rejects_non_json_blocks_and_invalid_designs(answer):
    with pytest.raises(ValidationError):
        parse_design_suggestion(answer)
