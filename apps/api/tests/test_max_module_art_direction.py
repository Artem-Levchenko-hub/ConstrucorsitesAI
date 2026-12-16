import json
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.routers import max_module_projects
from yleum_api.schemas.max_module_apps import (
    ModuleComposition,
    ModuleId,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    SuggestModuleInterface,
)
from yleum_api.services import max_module_images


@pytest.fixture
def editor(monkeypatch):
    project_id, owner_id, snapshot_id = uuid4(), uuid4(), uuid4()
    composition = ModuleComposition(preset="cafe", modules=list(get_args(ModuleId)))
    state = ModuleInterfaceState(
        snapshot_id=snapshot_id, editable=True, design=ModuleInterfaceDesign(),
        supports_visual_design=True, supports_form_steps=True,
    )
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(owner_id=owner_id, name="Медный чайник"),
        SimpleNamespace(composition=composition, customer_answer="private answer fixture"),
        None,
    )))
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    monkeypatch.setattr(max_module_images, "get_settings", lambda: SimpleNamespace(
        use_image_gen=False, image_gen_max_unique=0,
    ))
    session = AsyncMock()
    session.scalar.return_value = snapshot_id
    user = SimpleNamespace(id=owner_id)
    gateway = AsyncMock()
    monkeypatch.setattr(max_module_projects, "_request_gateway_ai", gateway)
    reserve, finish, release = AsyncMock(return_value=uuid4()), AsyncMock(), AsyncMock()
    for name, mock in (
        ("reserve", reserve), ("finish", finish), ("release", release),
        ("record_progress", AsyncMock()),
    ):
        monkeypatch.setattr(max_module_projects.module_design_allowance, name, mock)

    def answer(payload):
        gateway.return_value = SimpleNamespace(answer=json.dumps(payload))

    def request(brief, **fields):
        return SuggestModuleInterface.model_validate({
            "brief": brief, "request_id": uuid4(), "expected_snapshot_id": snapshot_id, **fields,
        })

    async def suggest(payload):
        return await max_module_projects.suggest_module_interface(
            project_id, payload, session, user,
        )

    return SimpleNamespace(
        state=state, composition=composition, gateway=gateway, reserve=reserve, finish=finish,
        release=release, answer=answer, request=request, suggest=suggest,
    )


async def test_editor_accepts_json_render_without_treating_node_ids_as_image_requests(editor):
    editor.answer({"roles": {"customer": {"screens": {"catalog": {"spec": {
        "root": "page", "elements": {
            "page": {"type": "Stack", "props": {}, "children": ["image", "stock"]},
            "image": {"type": "Text", "props": {"value": "К завтраку"}},
            "stock": {"type": "Slot", "props": {"name": "module"}},
        },
    }}}}}})
    proposal = await editor.suggest(editor.request(
        "Измени компоновку меню", chat={"role": "customer", "section": "catalog"},
    ))
    instructions = editor.gateway.await_args.kwargs["system_prompt"]
    assert "json-render" in instructions and "Slot module" in instructions
    assert "Unslop" not in instructions
    spec = proposal.roles["customer"].screens["catalog"].spec
    assert spec.elements["image"].props.value == "К завтраку"
    editor.finish.assert_awaited_once()


async def test_redesign_keeps_the_model_layout_and_preserves_intent_and_cached_result(editor):
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {"customer": {
        "primary": "catalog", "primary_label": "Открыть меню", "navigation": ["catalog", "cart"],
    }}})
    brief = "Полностью переделай дизайн приложения. Переставь кнопку и поля анкеты."
    payload = editor.request(brief, chat={"role": "customer", "section": "forms"})
    editor.answer({"roles": {"customer": {
        "direction": {"accent": "#783E2C"},
        "home_blocks": ["sections", "action"],
        "screens": {"forms": {"form_blocks": ["actions", "fields"], "field_order": [2, 1]}},
    }, "staff": {"direction": {"composition": "studio"}}}})
    proposal = await editor.suggest(payload)
    customer = proposal.roles["customer"]
    assert customer.direction.composition is None
    assert customer.direction.accent == "#783E2C"
    assert customer.navigation == ["catalog", "cart"]
    assert customer.primary == "catalog"
    assert customer.primary_label == "Открыть меню"
    assert customer.home_layout == "standard"
    assert customer.home_blocks == ["sections", "action"]
    assert customer.screens["forms"].form_blocks == ["actions", "fields"]
    assert customer.screens["forms"].field_order == [2, 1]
    assert proposal.roles["staff"].direction.composition == "studio"
    assert "admin" not in proposal.roles

    sent = editor.gateway.await_args.kwargs
    assert sent["user_message"] == brief
    instructions, raw_context = sent["system_prompt"].split("Данные проекта в JSON: ", 1)
    assert all(word in instructions for word in (
        "авторский", 'home_layout: "direct"', "json-render", "props.style",
        "props.split", "Slot module", "direction.composition", "children у Link", "Icon",
        "Canvas", "props.cells", "navigation_position", "direction.form", "style.art",
        "direction.catalog_action",
    ))
    presets = ("atelier", "journal", "studio", "layout_priorities")
    assert all(word not in instructions for word in presets)
    assert "private answer fixture" not in raw_context
    context = json.loads(raw_context)
    assert context["preview"] == {"role": "customer", "section": "forms"}
    assert "layout_priorities" not in context
    assert set(context["modules"]) == set(get_args(ModuleId)) | {"team"}
    assert "cart" in context["sections"]["customer"] and "cart" not in context["sections"]["staff"]

    editor.reserve.return_value = editor.finish.await_args.args[2]
    assert await editor.suggest(payload) == proposal
    editor.gateway.assert_awaited_once()
    editor.finish.assert_awaited_once()
    editor.release.assert_not_awaited()


@pytest.mark.parametrize("brief", [
    "Измени только цвет кнопки",
    "Кардинально измени дизайн одной кнопки",
    "Полностью переделай дизайн на экране записи",
    "Смени цвет шапки. Не нужен редизайн всего приложения.",
    "Смени цвет шапки без глобального редизайна всего приложения.",
    "Полностью переделай весь интерфейс, сохрани текущую композицию",
])
async def test_targeted_change_never_adds_composition(editor, brief):
    editor.answer({"roles": {"customer": {"direction": {"accent": "#783E2C"}}}})
    proposal = await editor.suggest(editor.request(brief, chat={}))
    assert proposal.roles["customer"].direction.composition is None
    assert proposal.roles["customer"].direction.accent == "#783E2C"
    editor.gateway.assert_awaited_once()


async def test_screen_only_patch_does_not_restyle_the_entire_role(editor):
    editor.answer({"roles": {"customer": {"screens": {"booking": {
        "direction": {"composition": "journal"},
    }}}}})
    proposal = await editor.suggest(editor.request("Полностью измени дизайн при выборе даты"))
    customer = proposal.roles["customer"]
    assert customer.direction is None
    assert customer.screens["booking"].direction.composition == "journal"


@pytest.mark.parametrize("description", [
    "Премиальный бутик", "Журнальная вёрстка", "Деловой сервис", "Сделай на свой вкус",
])
async def test_full_redesign_never_infers_presets_or_fabricates_role_edits(editor, description):
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {
        "customer": {"primary": "catalog", "home_layout": "direct"},
        "staff": {"navigation": ["booking", "orders"]},
    }})
    brief = f"Переработай весь интерфейс для всех ролей. {description}."
    patch = {"customer": {"direction": {"ink": "#302539", "columns": 2}}}
    editor.answer({"roles": patch})
    proposal = await editor.suggest(editor.request(brief, chat={}))
    assert set(proposal.roles) == {"customer", "staff"}
    customer = proposal.roles["customer"]
    assert customer.direction.model_dump(exclude_defaults=True) == patch["customer"]["direction"]
    assert (customer.home_layout, customer.primary) == ("direct", "catalog")
    assert proposal.roles["staff"] == editor.state.design.roles["staff"]
    editor.gateway.assert_awaited_once()
    editor.finish.assert_awaited_once()


async def test_model_can_remove_legacy_styles_without_affecting_a_targeted_edit(editor):
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {"customer": {
        "direction": {"composition": "journal", "ink": "#334455"}, "visual_style": "gallery",
    }}})
    editor.answer({"roles": {"customer": {"direction": {"accent": "#122334"}}}})
    touch = await editor.suggest(editor.request("Меняй только акцент"))
    assert touch.roles["customer"].direction.composition == "journal"
    assert touch.roles["customer"].visual_style == "gallery"
    editor.answer({"roles": {"customer": {
        "direction": {"composition": None, "accent": "#122334"}, "visual_style": None,
    }}})
    fresh = await editor.suggest(editor.request("Придумай дизайн с нуля"))
    assert fresh.roles["customer"].direction.composition is None
    assert fresh.roles["customer"].direction.ink == "#334455"
    assert fresh.roles["customer"].visual_style is None
    assert editor.state.design.roles["customer"].direction.composition == "journal"


@pytest.mark.parametrize("section", get_args(ModuleId))
async def test_direct_customer_entry_can_open_any_installed_module(editor, section):
    editor.answer({"roles": {"customer": {"home_layout": "direct", "primary": section}}})
    proposal = await editor.suggest(editor.request("Открывай этот раздел сразу", chat={
        "role": "customer", "section": section,
    }))
    assert proposal.roles["customer"].home_layout == "direct"
    assert proposal.roles["customer"].primary == section
    editor.gateway.assert_awaited_once()


@pytest.mark.parametrize("roles", [
    {"customer": {"home_layout": "direct"}},
    {"customer": {"home_layout": "direct", "primary": "team"}},
    {"staff": {"home_layout": "direct", "primary": "booking"}},
    {"admin": {"home_layout": "direct", "primary": "team"}},
])
async def test_unavailable_direct_entry_keeps_the_existing_retry_and_releases_allowance(
    editor, roles,
):
    editor.answer({"roles": roles})
    with pytest.raises(ApiError, match="не вернула корректную схему") as failure:
        await editor.suggest(editor.request("Открывай раздел сразу", chat={}))
    assert failure.value.code == "integration_response_invalid"
    assert editor.gateway.await_count == 2
    editor.reserve.assert_awaited_once()
    editor.finish.assert_not_awaited()
    editor.release.assert_awaited_once()


async def test_legacy_prompt_and_cached_design_keep_the_standard_layout(editor):
    editor.state.supports_visual_design = False
    editor.state.supports_form_steps = False
    legacy = {"roles": {"customer": {"home_layout": "compact", "home_title": "Наше меню"}}}
    editor.answer(legacy)
    payload = editor.request("Полностью переделай дизайн всего приложения")
    result = await editor.suggest(payload)
    assert result.model_dump(exclude_defaults=True) == legacy
    instructions, raw_context = editor.gateway.await_args.kwargs["system_prompt"].split(
        "Данные проекта в JSON: ", 1,
    )
    assert 'home_layout: "direct"' not in instructions
    assert "atelier" not in instructions
    assert "layout_priorities" not in json.loads(raw_context)
    editor.reserve.return_value = json.dumps(legacy)
    assert await editor.suggest(payload) == result
    editor.gateway.assert_awaited_once()
    editor.finish.assert_awaited_once()


async def test_frontend_retry_with_sdk_diagnostic_and_real_data_binding(editor):
    editor.state.supports_frontend = True

    def answer(body):
        screen = {
            "frontend": {
                "jsx": f'<div className="menu">{body}</div>',
                "css": ".menu { display:grid; gap:12px }",
            },
            "item_frontend": {
                "jsx": '<article className="item"><Name/><Price/><Buy/></article>',
                "css": ".item { padding:12px }",
            },
        }
        return SimpleNamespace(answer=json.dumps({
            "roles": {"customer": {"screens": {"catalog": screen}}},
            "explanation": "Кнопка покупки рядом с ценой",
        }))

    editor.gateway.side_effect = [answer("private rejected output"), answer("<Module/>")]
    request = editor.request("Придумай новое меню", chat={
        "role": "customer", "section": "catalog", "generate_frontend": True,
        "catalog_hint": {
            "sample_size": 2, "photos": 0, "services": 1, "longest_name": 27, "longest_price": 6,
        },
    })
    result = await editor.suggest(request)
    first, second = (c.kwargs["system_prompt"] for c in editor.gateway.await_args_list)
    assert "Yleum React SDK" in first and "item_frontend" in first and "json-render" not in first
    assert "Unslop" in first and "Unslop" in second
    assert "Сохраните на экране рабочий блок <Module/>" in second
    assert '"longest_name": 27' in first
    assert "private rejected output" not in second
    assert result.roles["customer"].screens["catalog"].item_frontend.compiled["slots"] == [
        "Buy", "Name", "Price",
    ]
    editor.reserve.assert_awaited_once()
    editor.finish.assert_awaited_once()
    editor.release.assert_not_awaited()
    editor.reserve.return_value = editor.finish.await_args.args[2]
    assert await editor.suggest(request) == result
    assert editor.gateway.await_count == 2

    editor.reserve.return_value = uuid4()
    editor.gateway.side_effect = None
    editor.answer({"roles": {"customer": {"screens": {"catalog": {"title": "Завтраки"}}}}})
    base = {"roles": result.model_dump(mode="json")["roles"]}
    revised = await editor.suggest(editor.request("Измени заголовок", chat={"base": base}))
    current = editor.gateway.await_args.kwargs["system_prompt"].split("Данные проекта в JSON: ")[1]
    assert '"compiled"' not in current and "<Module/>" in current
    assert "Unslop" not in editor.gateway.await_args.kwargs["system_prompt"]
    assert revised.roles["customer"].screens["catalog"].title == "Завтраки"
    assert revised.roles["customer"].screens["catalog"].frontend is not None


async def test_frontend_generation_does_not_accept_a_palette_change(editor):
    payload = editor.request("Переделай меню", chat={"generate_frontend": True})
    with pytest.raises(ApiError, match="обновите модули"):
        await editor.suggest(payload)
    editor.reserve.assert_not_awaited()
    editor.state.supports_frontend = True
    editor.answer({"roles": {"customer": {"home_title": "Новое меню"}}})
    with pytest.raises(ApiError, match="не вернула корректную схему"):
        await editor.suggest(payload)
    assert editor.gateway.await_count == 2
    editor.reserve.assert_awaited_once()
    editor.release.assert_awaited_once()
    editor.finish.assert_not_awaited()


async def test_unslop_audits_the_open_screen_inside_one_free_layout_generation(editor):
    editor.state.supports_frontend = True
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {
        "customer": {"screens": {"catalog": {"frontend": {
            "jsx": '<div className="a"><h2>Добро пожаловать!</h2><Module/></div>',
            "css": ".a {text-transform:uppercase; text-shadow:0 0 4px #caf}",
        }}}},
        "admin": {"home_title": "Привет!"},
    }})
    new_screen = {
        "jsx": '<section className="menu"><h2>Чай на вес</h2><Module/></section>',
        "css": ".menu {display:grid; gap:14px; background:linear-gradient(#fff,#eff)}",
    }
    editor.answer({"roles": {"customer": {"screens": {"catalog": {"frontend": new_screen}}}}})
    result = await editor.suggest(editor.request("Покажи вес перед выбором", chat={
        "role": "customer", "section": "catalog", "generate_frontend": True,
    }))
    instructions = editor.gateway.await_args.kwargs["system_prompt"]
    review = instructions.split("Проверка Unslop")[1].split("Данные проекта в JSON")[0]
    assert "приветствие вместо задачи" in review
    assert "тень у текста" in review
    assert "верхний регистр" in review
    assert "Добро пожаловать" not in review and "Привет!" not in review
    assert "linear-gradient" in result.roles["customer"].screens["catalog"].frontend.css
    editor.gateway.assert_awaited_once()
    editor.reserve.assert_awaited_once()
    editor.finish.assert_awaited_once()


async def test_unslop_reviews_both_ideas_without_importing_other_roles_or_screens(editor):
    editor.state.supports_frontend = True
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {
        "customer": {
            "home_layout": "direct", "primary": "catalog",
            "home_title": "Добро пожаловать!",
            "screens": {"catalog": {"title": "Меню!!"}},
        },
        "admin": {"home_title": "ДОБРО ПОЖАЛОВАТЬ"},
    }})
    ideas = []
    for title, style in (("Лента", "flex"), ("Витрина", "grid")):
        frontend = {
            "jsx": '<div className="items"><Module/></div>',
            "css": f".items {{ display:{style} }}",
        }
        roles = {"customer": {"screens": {"catalog": {"frontend": frontend}}}}
        ideas.append({"title": title, "design": {"roles": roles}})
    editor.answer({"choices": ideas})
    result = await editor.suggest(editor.request(
        "Предложи две идеи", ideas=True, chat={"generate_frontend": True},
    ))
    assert len(result.choices) == 2
    instructions = editor.gateway.await_args.kwargs["system_prompt"]
    assert "Проверка Unslop" in instructions
    assert "эмоциональные подписи" in instructions
    assert "приветствие вместо задачи" not in instructions
    assert "верхний регистр" not in instructions
    editor.gateway.assert_awaited_once()
    editor.finish.assert_awaited_once()
