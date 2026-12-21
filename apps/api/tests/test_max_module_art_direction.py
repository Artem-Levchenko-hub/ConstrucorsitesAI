import json
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.routers import max_module_projects
from yleum_api.schemas.max_module_apps import (
    ModuleCatalogPage,
    ModuleComposition,
    ModuleId,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    SuggestModuleInterface,
)
from yleum_api.services import max_module_images
from yleum_api.services.max_module_browser import Shot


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
        SimpleNamespace(id=uuid4(), state="ready", orchestrator="test"),
    )))
    catalog = AsyncMock(return_value=ModuleCatalogPage.model_validate({"items": [{
        "id": uuid4(), "name": "Раф", "description": "", "price_minor": 32500, "in_stock": 6,
    }]}))
    monkeypatch.setattr(max_module_projects.orch, "project_cell_module_catalog", catalog)
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    monkeypatch.setattr(max_module_images, "get_settings", lambda: SimpleNamespace(
        use_image_gen=False, image_gen_max_unique=0,
    ))
    monkeypatch.setattr(max_module_projects, "_preview_theme", AsyncMock(
        return_value=SimpleNamespace(theme=max_module_projects.THEMES["cafe"]),
    ))
    capture = AsyncMock(return_value=[])
    monkeypatch.setattr(max_module_projects.max_module_visual_review, "capture", capture)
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
        session=session, state=state, composition=composition, gateway=gateway,
        reserve=reserve, finish=finish, catalog=catalog,
        release=release, answer=answer, request=request, suggest=suggest, capture=capture,
        progress=max_module_projects.module_design_allowance.record_progress,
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
    for prompt in (first, second):
        assert all(key in prompt for key in (
            "[data-items]", "[data-selected]", "[data-add]", "[data-stepper]",
            "</Buy>", "aria-label", "[data-visual-card]", "[data-visual-primary]",
        ))
    assert "layout: list или cards" not in first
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
    with pytest.raises(ApiError, match="нужна новая вёрстка экрана"):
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


def _draft(*, title="Выбрать чай"):
    return {"roles": {"customer": {"frontend": {
        "jsx": f'<section className="s"><Go to="catalog">{title}</Go></section>',
        "css": ".s {display:grid}",
    }}}}


def _images(_fixture, screens, _art):
    return [Shot(s, w, f"test-{w}".encode(), ()) for s in screens for w in (320, 390)]


def _review(*edits):
    return SimpleNamespace(answer=json.dumps({"reviews": [
        {"comment": "Проверены переносы в меню", "edits": edits},
    ]}))


async def test_vision_gets_both_widths_and_rechecks_before_spending_once(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    edited = _draft(title="Подобрать чай")["roles"]["customer"]["frontend"]
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_draft())), _review({"key": "customer/home", **edited}),
    ]
    request = editor.request("Спроектируй экран чайной", chat={"generate_frontend": True})
    result = await editor.suggest(request)
    assert result.visual_check.status == "improved"
    assert result.visual_check.screens == result.visual_check.total == 1
    assert "Подобрать чай" in result.roles["customer"].frontend.jsx
    assert editor.capture.await_count == 2
    original, revised = [call.args[1][0] for call in editor.capture.await_args_list]
    assert original.sources != revised.sources
    assert revised.sources["customer/home"] == result.roles["customer"].frontend.compiled["scope"]
    initial, review = [call.kwargs for call in editor.gateway.await_args_list]
    assert "preview_pngs" not in initial
    assert review["preview_pngs"] == (b"test-320", b"test-390")
    assert "append_css" in review["system_prompt"]
    assert "overflow-wrap" in review["system_prompt"]
    assert review["model"] == initial["model"] == "gpt-6.2-sol"
    assert review["included_module_edit"]
    context = json.loads(review["user_message"])
    assert context["brief"] == request.brief
    assert "compiled" not in review["user_message"]
    assert [(f["width"], f["height"]) for f in context["frames"]] == [(320, 694), (390, 844)]
    assert [c.args[1] for c in editor.progress.await_args_list][-3:] == [
        "rendering", "reviewing", "rechecking",
    ]
    editor.finish.assert_awaited_once()
    editor.reserve.return_value = editor.finish.await_args.args[2]
    assert await editor.suggest(request) == result
    assert editor.gateway.await_count == 2
    assert editor.capture.await_count == 2


async def test_changed_draft_during_render_does_not_send_images_or_charge(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    editor.answer(_draft())
    editor.session.scalar.side_effect = [editor.state.snapshot_id, uuid4()]
    with pytest.raises(ApiError) as error:
        await editor.suggest(editor.request("Обнови чайную", chat={"generate_frontend": True}))
    assert error.value.code == "revision_conflict"
    editor.gateway.assert_awaited_once()
    editor.finish.assert_not_awaited()
    editor.release.assert_awaited_once()


async def test_incomplete_render_cannot_claim_review_or_send_a_partial_frame(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = lambda *args: _images(*args)[:1]
    editor.answer({**_draft(), "visual_check": {"status": "kept", "screens": 1, "total": 1}})
    result = await editor.suggest(editor.request("Обнови чайную", chat={"generate_frontend": True}))
    assert result.visual_check.status == "unavailable" and not result.visual_check.screens
    editor.gateway.assert_awaited_once()


@pytest.mark.parametrize(
    "failure", ["no-render", "stale-render", "overflow", "removed-link", "script"],
)
async def test_failed_review_never_replaces_a_sound_layout(editor, failure):
    editor.state.supports_frontend = True
    edited = _draft(title="Исправленное меню")["roles"]["customer"]["frontend"]
    if failure == "removed-link":
        edited["jsx"] = '<div className="s"><Action/></div>'
    if failure == "script":
        edited["jsx"] = '<div className="s"><script/><Action/></div>'
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_draft())), _review({"key": "customer/home", **edited}),
    ]

    def capture(*args):
        if editor.capture.await_count == 1:
            return _images(*args)
        if failure == "no-render":
            return []
        if failure == "stale-render":
            return _images(*editor.capture.await_args_list[0].args)
        return [Shot(s.screen, s.width, s.png, ("overflow",)) for s in _images(*args)]

    editor.capture.side_effect = capture
    result = await editor.suggest(editor.request("Обнови чайную", chat={"generate_frontend": True}))
    assert result.visual_check.status == "original"
    assert "Выбрать чай" in result.roles["customer"].frontend.jsx
    assert result.visual_check.comment is None
    assert editor.gateway.await_count == 2


async def test_unsolved_visible_defect_releases_unit(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = lambda *args: [
        Shot(s.screen, s.width, s.png, ("overflow",)) for s in _images(*args)
    ]
    editor.gateway.side_effect = [SimpleNamespace(answer=json.dumps(_draft())), _review()]
    with pytest.raises(ApiError, match="не потрачена"):
        await editor.suggest(editor.request("Исправь карточки", chat={"generate_frontend": True}))
    editor.release.assert_awaited_once()
    editor.finish.assert_not_awaited()
    assert "overflow" in editor.gateway.await_args.kwargs["user_message"]


async def test_two_ideas_share_one_visual_pass_with_separate_results(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"choices": [
            {"title": "Этикетка", "design": _draft()},
            {"title": "Карта", "design": _draft(title="Карта вкусов")},
        ]})),
        SimpleNamespace(answer=json.dumps({"reviews": [
            {"comment": "Контраст и размеры подходят", "edits": []},
            {"comment": "Переход на виду", "edits": []},
        ]})),
    ]
    ideas = await editor.suggest(editor.request(
        "Два варианта", ideas=True, chat={"generate_frontend": True},
    ))
    assert [c.visual_check.status for c in ideas.choices] == ["kept", "kept"]
    assert "на виду" in ideas.choices[1].visual_check.comment
    assert len(editor.gateway.await_args.kwargs["preview_pngs"]) == 4
    editor.capture.assert_awaited_once()
    editor.finish.assert_awaited_once()


def _multi_files():
    return {
        "customer/home": _draft()["roles"]["customer"]["frontend"],
        "customer/catalog": {"jsx": '<section className="s"><Module/></section>',
                             "css": ".s { display:grid }"},
        "customer/catalog/item": {
            "jsx": '<article className="s"><Name/><Price/><Buy/></article>',
            "css": ".s { display:flex; gap:6px }",
        },
    }


async def test_retry_repairs_one_file_without_regenerating_two_valid_files(editor):
    editor.state.supports_frontend = True
    files = _multi_files()
    key = "customer/catalog/item"
    bad = {"jsx": "<div>private text<Name/><Price/></div>", "css": ".card {color:#222}"}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": files | {key: bad}})),
        SimpleNamespace(answer=json.dumps({"files": {key: files[key]}})),
        _review(),
    ]
    editor.capture.side_effect = _images
    result = await editor.suggest(editor.request(
        "Сверстай главную, меню и карточки", chat={"generate_frontend": True},
    ))
    role = result.roles["customer"]
    assert role.frontend.jsx == files["customer/home"]["jsx"]
    assert role.screens["catalog"].frontend.jsx == files["customer/catalog"]["jsx"]
    assert role.screens["catalog"].item_frontend.jsx == files[key]["jsx"]
    assert result.visual_check.screens == result.visual_check.total == 2
    _, retry, review = [c.kwargs for c in editor.gateway.await_args_list]
    assert "Исправь файлы customer/catalog/item" in retry["system_prompt"]
    assert "Name, Price и Buy" in retry["system_prompt"]
    assert "private text" not in retry["system_prompt"]
    assert len(review["preview_pngs"]) == 4
    assert json.loads(review["user_message"])["ideas"][0]["sources"] == files
    editor.finish.assert_awaited_once()


@pytest.mark.parametrize("defect", ["missing", "blocked", "unknown"])
async def test_partial_retry_cannot_drop_or_bypass_a_broken_screen(editor, defect):
    editor.state.supports_frontend = True
    files = _multi_files()
    bad = {"jsx": "<section><script/></section>", "css": ".s {display:grid}"}
    files["customer/catalog"] = bad
    repair = {"missing": {"customer/home": files["customer/home"]},
              "blocked": {"customer/catalog": bad},
              "unknown": {"customer/invalid": files["customer/catalog/item"]}}[defect]
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": content})) for content in (files, repair)
    ]
    with pytest.raises(ApiError):
        await editor.suggest(editor.request("Обнови экраны", chat={"generate_frontend": True}))
    editor.capture.assert_not_awaited()
    editor.finish.assert_not_awaited()
    editor.release.assert_awaited_once()


async def test_review_uses_owned_products_once_for_both_render_passes(editor):
    editor.state.supports_frontend = True
    item = {"id": uuid4(), "name": "Раф с морской солью", "description": "Товар из проекта",
            "price_minor": 32500, "in_stock": 6}
    page = ModuleCatalogPage.model_validate({"items": [item]})
    editor.catalog.return_value = page
    editor.capture.side_effect = _images
    edited = _draft(title="Посмотреть меню")["roles"]["customer"]["frontend"]
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": _multi_files()})),
        _review({"key": "customer/home", **edited}),
    ]
    result = await editor.suggest(editor.request(
        "Новый дизайн главной и каталога", chat={"generate_frontend": True},
    ))
    assert result.visual_check.status == "improved"
    editor.catalog.assert_awaited_once()
    assert editor.catalog.await_args.kwargs == {"host": "test"}
    assert [call.args[0].catalog for call in editor.capture.await_args_list] == [(page,), (page,)]
    assert "Раф с морской солью" not in editor.gateway.await_args.kwargs["user_message"]


async def test_catalog_failure_never_substitutes_fake_products(editor):
    editor.state.supports_frontend = True
    editor.catalog.side_effect = TimeoutError()
    editor.answer({"files": _multi_files()})
    result = await editor.suggest(editor.request(
        "Новый дизайн главной и каталога", chat={"generate_frontend": True},
    ))
    assert result.visual_check.status == "unavailable"
    editor.capture.assert_not_awaited()
    editor.gateway.assert_awaited_once()


async def test_card_retry_preserves_the_first_home_direction_and_artwork(editor):
    editor.state.supports_frontend = True
    files = _multi_files()
    key = "customer/catalog/item"
    broken = {"jsx": "<div><Name/><Price/></div>", "css": ".s {display:grid}"}
    fresh = {
        "files": files | {key: broken},
        "roles": {"customer": {
            "direction": {"font": "mono"},
            "home_artwork": {"background": "#123456", "shapes": [
                {"kind": "circle", "x": 25, "y": 25, "radius": 10, "color": "#fefefe"},
            ]},
        }},
    }
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(fresh)),
        SimpleNamespace(answer=json.dumps({"files": {key: files[key]}})),
        _review(),
    ]
    editor.capture.side_effect = _images
    result = await editor.suggest(editor.request(
        "Главная, меню и карточка", chat={"generate_frontend": True},
    ))
    role = result.roles["customer"]
    assert role.direction.font == "mono"
    assert role.home_artwork.background == "#123456"


@pytest.mark.parametrize("failure", ["bad-css", "script", "binding", "link"])
async def test_multiscreen_review_retains_other_valid_changes_without_a_new_call(editor, failure):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    files = _multi_files()
    key = "customer/catalog/item"
    invalid = {
        "bad-css": {"append_css": ".s {position:fixed}"},
        "script": {"jsx": "<section><script/></section>", "css": ".s {padding:12px}"},
        "binding": {"jsx": "<div><Price/><Name/></div>"},
        "link": {"jsx": "<div><Name/><Price/><Buy/><Go to='cart'>Купить</Go></div>"},
    }[failure]
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": files})),
        _review(
            {"key": "customer/home", "append_css": ".s {gap:14px}"},
            {"key": "customer/catalog", "css": ".s {display:flex}"},
            {"key": key, **invalid},
        ),
    ]
    request = editor.request("Оформи оба экрана", chat={"generate_frontend": True})
    result = await editor.suggest(request)
    role = result.roles["customer"]
    assert result.visual_check.status == "improved"
    assert result.visual_check.screens == result.visual_check.total == 2
    assert "часть" in result.visual_check.comment.lower()
    assert "Проверены переносы" not in result.visual_check.comment
    assert role.frontend.css.startswith(files["customer/home"]["css"])
    assert role.frontend.css.endswith(".s {gap:14px}")
    assert role.frontend.jsx == files["customer/home"]["jsx"]
    catalog = role.screens["catalog"]
    assert catalog.frontend.css == ".s {display:flex}"
    assert catalog.item_frontend.jsx == files[key]["jsx"]
    assert catalog.item_frontend.css == files[key]["css"]
    before, after = [call.args[1] for call in editor.capture.await_args_list]
    keys = ["customer/home", "customer/catalog"]
    assert [s.key for s in before] == [s.key for s in after] == keys
    assert after[0].sources != before[0].sources
    assert after[1].sources[key] == before[1].sources[key]
    assert after[1].sources["customer/catalog"] == catalog.frontend.compiled["scope"]
    assert editor.gateway.await_count == 2
    editor.finish.assert_awaited_once()


@pytest.mark.parametrize("second", ["customer/home", "staff/home", "customer/cart"])
async def test_review_does_not_use_duplicate_or_unseen_screen_keys(editor, second):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    files = _multi_files()
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": files})),
        _review({"key": "customer/home", "append_css": ".s {gap:14px}"},
                {"key": second, "append_css": ".s {padding:12px}"}),
    ]
    request = editor.request("Оформи оба экрана", chat={"generate_frontend": True})
    result = await editor.suggest(request)
    assert result.visual_check.status == "original"
    assert result.roles["customer"].frontend.css == files["customer/home"]["css"]
    editor.capture.assert_awaited_once()


async def test_visual_review_keeps_safe_menu_rules_with_an_unsupported_selector(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    files = _multi_files()
    css = ".s [data-category][data-selected]{color:#fff} .s [data-items]{gap:4px}"
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps({"files": files})),
        _review({"key": "customer/catalog", "append_css": css + " .s [data-unknown]{gap:0}"}),
    ]
    result = await editor.suggest(editor.request("Оформи меню", chat={"generate_frontend": True}))
    catalog = result.roles["customer"].screens["catalog"]
    assert result.visual_check.status == "improved"
    assert "часть" in result.visual_check.comment.lower()
    assert catalog.frontend.css.endswith(css)
    assert catalog.item_frontend.css == files["customer/catalog/item"]["css"]
    assert editor.gateway.await_count == 2
    assert editor.capture.await_count == 2
    recheck = editor.capture.await_args.args[1]
    assert recheck[1].sources["customer/catalog"] == catalog.frontend.compiled["scope"]


_PLAN = {
    "concepts": [
        {"name": "Лавка", "first_action": "Собрать чай", "signature": "Весы для купажа"},
        {"name": "Атлас", "first_action": "Выбрать регион", "signature": "Карта высот"},
        {"name": "Время", "first_action": "Занять столик", "signature": "Циферблат"},
    ],
    "selected": [2],
}
_RAIL = {
    "jsx": "<div className='rail'><Go to='home'>Дом</Go><Go to='catalog'>Чай</Go>"
           "<Go to='more'>Ещё</Go></div>",
    "css": ".rail{display:flex}.rail [data-go]{transition:transform 160ms ease-out}"
           ".rail [data-go]:active{transform:scale(.96)}.rail [data-selected]{color:#123}",
}


async def test_fresh_design_excludes_old_sources_and_reviews_the_chosen_navigation(editor):
    editor.state.supports_frontend = True
    old = _draft(title="След старого шаблона")["roles"]["customer"]
    editor.state.design = ModuleInterfaceDesign.model_validate({"roles": {
        "customer": {**old, "primary": "catalog", "home_layout": "direct",
                     "direction": {"paper": "#cccccc"}, "screens": {
                         "catalog": {"layout": "cards"}, "forms": {"field_order": [2, 1]},
                     }},
        "staff": {"home_title": "Закрытый раздел"},
    }})
    editor.capture.side_effect = _images
    files = _multi_files() | {"customer/navigation": _RAIL}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_PLAN | {"files": files})),
        _review({"key": "customer/navigation", "append_css": ".rail{gap:8px}"}),
    ]
    result = await editor.suggest(editor.request(
        "Главная и меню", chat={"generate_frontend": True, "fresh_start": True},
    ))
    generation, review = [call.kwargs for call in editor.gateway.await_args_list]
    prompt = generation["system_prompt"]
    context = json.loads(prompt.split("Данные проекта в JSON: ")[1])
    assert "current" not in context and "След старого" not in prompt and "Закрытый" not in prompt
    assert "concepts" in prompt and "first_action" in prompt and "customer/navigation" in prompt
    assert "Атлас" in result.explanation and "Выбрать регион" in review["user_message"]
    assert "customer/navigation" in review["user_message"]
    role = result.roles["customer"]
    assert role.home_layout == "standard" and role.direction is None
    assert role.screens["catalog"].layout is None and role.screens["forms"].field_order == [2, 1]
    assert result.roles["staff"] == editor.state.design.roles["staff"]
    assert role.navigation_frontend.css.endswith(".rail{gap:8px}")
    assert result.visual_check.screens == result.visual_check.total == 2
    assert editor.capture.await_count == 2
    assert all("customer/navigation" in s.sources for s in editor.capture.await_args.args[1])


async def test_fresh_ideas_repair_one_bad_card_without_paying_to_repeat_both_designs(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    files = _multi_files() | {"customer/navigation": _RAIL}
    item = "customer/catalog/item"
    second = files | {"customer/home": _draft(title="Карта")["roles"]["customer"]["frontend"],
                      item: {"jsx": "<div>private</div>", "css": ".s{color:red}"}}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_PLAN | {"selected": [1, 2], "choices": [
            {"title": "Лавка", "files": files}, {"title": "Атлас", "files": second},
        ]})),
        SimpleNamespace(answer=json.dumps({"choices": [{}, {"files": {item: files[item]}}]})),
        SimpleNamespace(answer=json.dumps({"reviews": [{"comment": "OK", "edits": []}] * 2})),
    ]
    result = await editor.suggest(editor.request(
        "Две идеи", ideas=True, chat={"generate_frontend": True, "fresh_start": True},
    ))
    retry = editor.gateway.await_args_list[1].kwargs["system_prompt"]
    assert "Идея 2" in retry and "Исправь файлы customer/catalog/item" in retry
    assert "private" not in retry
    assert [c.title for c in result.choices] == ["Лавка", "Атлас"]
    assert all(c.design.roles["customer"].navigation_frontend for c in result.choices)
    assert all(c.visual_check.screens == 2 for c in result.choices)
    editor.finish.assert_awaited_once()


@pytest.mark.parametrize("plan", [
    {"concepts": [_PLAN["concepts"][1]] * 3}, {"selected": [4]},
    {"concepts": [{**p, "first_action": "Читать"} for p in _PLAN["concepts"]]},
])
async def test_fresh_start_requires_three_distinct_routes_and_a_valid_selection(editor, plan):
    editor.state.supports_frontend = True
    editor.answer(_PLAN | plan | {"files": _multi_files() | {"customer/navigation": _RAIL}})
    with pytest.raises(ApiError):
        await editor.suggest(editor.request(
            "Новый дизайн", chat={"generate_frontend": True, "fresh_start": True},
        ))
    editor.release.assert_awaited_once()
    editor.finish.assert_not_awaited()


async def test_invalid_role_settings_can_be_repaired_without_repeating_frontend(editor):
    editor.state.supports_frontend = True
    files = _multi_files() | {"customer/navigation": _RAIL}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_PLAN | {
            "files": files, "roles": {"customer": {"direction": {"untrusted_key": "secret"}}},
        })),
        SimpleNamespace(answer=json.dumps({"roles": {"customer": {"direction": {
            "paper": "#123456",
        }}}})),
    ]
    result = await editor.suggest(editor.request(
        "Главная и меню", chat={"generate_frontend": True, "fresh_start": True},
    ))
    assert result.roles["customer"].direction.paper == "#123456"
    assert result.roles["customer"].screens["catalog"].item_frontend
    prompt = editor.gateway.await_args.kwargs["system_prompt"]
    assert "roles.direction.extra_forbidden" in prompt
    assert "untrusted_key" not in prompt and "secret" not in prompt
    editor.finish.assert_awaited_once()


async def test_fresh_empty_catalog_checks_real_screen_without_waiting_for_item(editor):
    editor.state.supports_frontend = True
    editor.catalog.return_value = ModuleCatalogPage(items=[])
    editor.capture.side_effect = _images
    files = _multi_files() | {"customer/navigation": _RAIL}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_PLAN | {"files": files})),
        _review({"key": "customer/catalog", "append_css": ".s{gap:8px}"}),
    ]
    result = await editor.suggest(editor.request(
        "Street Beat, японский дизайн", chat={"generate_frontend": True, "fresh_start": True},
    ))
    assert result.visual_check.status == "improved"
    assert result.visual_check.screens == 2
    assert result.roles["customer"].screens["catalog"].item_frontend
    for call in editor.capture.await_args_list:
        _, menu = call.args[1]
        assert set(menu.sources) == {"customer/catalog", "customer/navigation"}
    review = json.loads(editor.gateway.await_args.kwargs["user_message"])
    assert "customer/catalog/item" not in review["ideas"][0]["sources"]
    assert "пуст" in result.visual_check.comment.lower()
    editor.finish.assert_awaited_once()


async def test_fresh_correction_keeps_validated_files_and_ignores_unused_layout_hint(editor):
    editor.state.supports_frontend = True
    files = _multi_files() | {"customer/navigation": _RAIL}
    item = "customer/catalog/item"
    first = _PLAN | {
        "files": files | {item: {"jsx": "<div/>", "css": ".s{gap:4px}"}},
        "roles": {"customer": {"home_layout": "custom", "direction": {"ink": "#101010"}}},
    }
    repair = {"files": {item: files[item], "customer/home": {"jsx": "broken"}}}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(data)) for data in (first, repair)
    ]
    result = await editor.suggest(editor.request(
        "Новый стиль", chat={"generate_frontend": True, "fresh_start": True},
    ))
    role = result.roles["customer"]
    assert role.home_layout == "standard" and role.direction.ink == "#101010"
    assert role.frontend.jsx == files["customer/home"]["jsx"]
    assert role.screens["catalog"].item_frontend
    editor.finish.assert_awaited_once()


async def test_first_retry_lists_broken_screen_and_both_missing_companions(editor):
    editor.state.supports_frontend = True
    files = _multi_files()
    first = {"customer/home": files["customer/home"], "customer/catalog": {
        "jsx": "<div/>", "css": ".s{display:flex}",
    }}
    fixed = {k: v for k, v in files.items() if k != "customer/home"}
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_PLAN | {"files": first})),
        SimpleNamespace(answer=json.dumps({"files": fixed | {"customer/navigation": _RAIL}})),
    ]
    result = await editor.suggest(editor.request(
        "Новая главная и каталог", chat={"generate_frontend": True, "fresh_start": True},
    ))
    diagnostic = editor.gateway.await_args.kwargs["system_prompt"].split("Исправь файлы ")[-1]
    assert diagnostic.startswith("customer/catalog, customer/catalog/item, customer/navigation.")
    assert result.roles["customer"].navigation_frontend
    assert result.roles["customer"].screens["catalog"].item_frontend


async def test_item_only_change_in_empty_catalog_never_claims_visual_review(editor):
    editor.state.supports_frontend = True
    editor.catalog.return_value = ModuleCatalogPage(items=[])
    item = "customer/catalog/item"
    editor.answer({"files": {item: _multi_files()[item]}})
    result = await editor.suggest(editor.request(
        "Оформи карточку", chat={"generate_frontend": True},
    ))
    assert result.visual_check.status == "unavailable" and result.visual_check.screens == 0
    editor.capture.assert_not_awaited()
    editor.gateway.assert_awaited_once()


async def test_long_review_caption_cannot_invalidate_valid_changes(editor):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_draft())),
        SimpleNamespace(answer=json.dumps({"reviews": [{
            "comment": "Улучшил интервалы. " * 23,
            "edits": [{"key": "customer/home", "jsx": "", "append_css": ".s{gap:8px}"}],
        }]})),
    ]
    result = await editor.suggest(editor.request("Сибуя", chat={"generate_frontend": True}))
    assert result.visual_check.status == "improved"
    assert len(result.visual_check.comment) <= 300
    assert result.roles["customer"].frontend.css.endswith(".s{gap:8px}")
    assert editor.gateway.await_count == editor.capture.await_count == 2


@pytest.mark.parametrize("fails_again", [True, False])
async def test_malformed_visual_report_reuses_verified_frames_once(editor, fails_again):
    editor.state.supports_frontend = True
    editor.capture.side_effect = _images
    malformed = SimpleNamespace(answer='{"reviews":[{"private":"not for the prompt"}]}')
    editor.gateway.side_effect = [
        SimpleNamespace(answer=json.dumps(_draft())), malformed,
        malformed if fails_again else _review({
            "key": "customer/home", "append_css": ".s{gap:8px}",
        }),
    ]
    result = await editor.suggest(editor.request("Сибуя", chat={"generate_frontend": True}))
    assert editor.gateway.await_count == 3
    _, review, retry = [call.kwargs for call in editor.gateway.await_args_list]
    assert review["preview_pngs"] == retry["preview_pngs"]
    assert review["user_message"] == retry["user_message"]
    assert review["system_prompt"] != retry["system_prompt"]
    assert "private" not in retry["system_prompt"]
    assert "not for the prompt" not in retry["system_prompt"]
    assert result.visual_check.status == ("unavailable" if fails_again else "improved")
    assert editor.capture.await_count == (1 if fails_again else 2)
    editor.finish.assert_awaited_once()
