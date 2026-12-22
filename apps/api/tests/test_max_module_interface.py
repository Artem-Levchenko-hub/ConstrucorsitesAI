import asyncio
import base64
import hashlib
import json
import re
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError

from yleum_api.core.errors import ApiError
from yleum_api.routers import integration_runtime, max_module_projects
from yleum_api.schemas.integration_runtime import RuntimeAIPublic
from yleum_api.schemas.max_module_apps import (
    CreateModuleProject,
    ModuleComposition,
    ModuleId,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    ModuleTheme,
    SuggestModuleInterface,
    SuggestModuleTheme,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import image_resolver, max_module_images, max_module_interface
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


@pytest.mark.parametrize(("field", "limit"), [("home_title", 60), ("home_description", 500)])
def test_initial_and_saved_home_copy_share_the_same_trimmed_limits(field, limit):
    payload = {"request_id": uuid4(), "name": "Кафе", "composition": CAFE}
    assert getattr(CreateModuleProject.model_validate(payload), field) is None
    text = "☕" * (limit - 1) + "🧁"
    copy = {field: f" {text} "}
    assert getattr(CreateModuleProject.model_validate(payload | copy), field) == text
    assert getattr(design({"customer": copy}).roles["customer"], field) == text
    for invalid in (" ", text + "а"):
        with pytest.raises(ValidationError):
            CreateModuleProject.model_validate(payload | {field: invalid})
        with pytest.raises(ValidationError):
            design({"customer": {field: invalid}})


def test_role_specific_navigation_label_roundtrip():
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("СТО"), CAFE)
    updated = design({"customer": {"screens": {"booking": {"nav_label": "Запись на СТО"}}}})
    changes = design_overlay(package.files, updated, CAFE)
    stored = read_design({**package.files, **changes})
    assert stored.roles["customer"].screens["booking"].nav_label == "Запись на СТО"
    assert "staff" not in stored.roles
    for label in (" ", "а" * 25):
        with pytest.raises(ValidationError):
            design({"customer": {"screens": {"booking": {"nav_label": label}}}})


def test_long_home_copy_upgrades_the_previous_schema_and_preserves_custom_page(monkeypatch):
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("Кафе"), CAFE)
    schema = "src/lib/modular/interface.ts"
    previous = "previous stock schema"
    monkeypatch.setattr(max_module_interface, "_PRE_EXTENDED_HOME_COPY", hashlib.sha256(
        previous.encode(),
    ).hexdigest())
    installed = package.files | {schema: previous, "src/app/page.tsx": "custom page source"}
    short = design({"customer": {"home_description": "Кофейня"}})
    assert set(design_overlay(installed, short, CAFE)) == {DESIGN_PATH}
    long = design({"customer": {"home_description": "а" * 500}})
    changes = design_overlay(installed, long, CAFE)
    assert set(changes) == {DESIGN_PATH, schema}
    assert changes[schema] == package.files[schema]
    assert read_design(changes) == long
    assert design_overlay(installed | changes, long, CAFE) == {}

    style = "src/app/module-app.module.css"
    before_wrap = ".hero p { max-width: 44ch; }"
    monkeypatch.setitem(max_module_interface._COMPATIBLE_SOURCES, style, (
        hashlib.sha256(before_wrap.encode()).hexdigest(),
    ))
    for text in ("а" * 500, "𝐀" * 100):
        copy = design({"customer": {"home_description": text}})
        wrapped = design_overlay(installed | {style: before_wrap}, copy, CAFE)
        assert wrapped[style] == package.files[style]
        assert wrapped[schema] == package.files[schema]
    assert style not in design_overlay(installed | {style: "custom stylesheet"}, long, CAFE)

    extended = "stock schema supporting long copy"
    monkeypatch.setattr(max_module_interface, "_PRE_CATALOG_ACTION", hashlib.sha256(
        extended.encode(),
    ).hexdigest())
    assert set(design_overlay(installed | {schema: extended}, long, CAFE)) == {DESIGN_PATH}

    custom = installed | {schema: "custom schema"}
    assert set(design_overlay(custom, short, CAFE)) == {DESIGN_PATH}
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(custom, long, CAFE)


def layout_spec(slot="module"):
    return {"root": "page", "elements": {
        "page": {"type": "Stack", "props": {}, "children": ["grid", "live"]},
        "grid": {"type": "Grid", "props": {"gap": "tight"}, "children": ["title", "next"]},
        "title": {"type": "Text", "props": {"value": "Завтрак"}},
        "next": {"type": "Link", "props": {"section": "cart", "label": "В корзину"}},
        "live": {"type": "Slot", "props": {"name": slot}},
    }}


@pytest.mark.parametrize("node,edits", [
    ("page", {"children": ["page", "live"]}),
    ("page", {"children": ["grid", "absent", "live"]}),
    ("page", {"children": ["grid", "live", "live"]}),
    ("page", {"children": ["grid"]}),
    ("grid", {"children": ["title", "live"]}),
    ("title", {"type": "Slot", "props": {"name": "module"}}),
    ("title", {"props": {"value": {"$state": "/customer"}}}),
    ("next", {"on": {"press": {"action": "submit"}}}),
    ("next", {"props": {"label": "Ссылка", "section": "cart", "href": "/elsewhere"}}),
    ("title", {"props": {"value": "Текст", "style": {"fill": "url(/foo)"}}}),
    ("title", {"props": {"value": "Текст", "style": {"position": "fixed"}}}),
    ("title", {"props": {"value": "Текст", "style": {"size": 1000}}}),
    ("grid", {"props": {"split": 95}}),
    ("live", {"props": {"name": "action"}}),
    ("live", {"type": "Text", "props": {"value": "Вместо модуля"}}),
])
def test_screen_layout_rejects_invalid_trees_and_untrusted_bindings(node, edits):
    spec = layout_spec()
    spec["elements"][node].update(edits)
    with pytest.raises(ValidationError):
        design({"customer": {"screens": {"catalog": {"spec": spec}}}})


def test_free_layout_roundtrips_local_styles_but_keeps_nested_module_full_width():
    spec = layout_spec()
    nodes = spec["elements"]
    nodes["grid"]["props"]["split"] = 65
    nodes["grid"]["children"] = ["lead", "next"]
    nodes["lead"] = {
        "type": "Stack", "props": {"style": {"fill": "#122230", "corners": [2, 18, 2, 18]}},
        "children": ["title", "image"],
    }
    nodes["title"]["props"]["style"] = {"font": "serif", "size": 32, "tracking": -2}
    nodes["image"] = {"type": "Slot", "props": {"name": "artwork"}}
    proposal = design({"customer": {"screens": {"catalog": {"spec": spec}}}})
    saved = proposal.model_dump_json(exclude_defaults=True)
    assert json.loads(saved)["roles"]["customer"]["screens"]["catalog"]["spec"] == spec
    assert read_design({DESIGN_PATH: saved}) == proposal
    nodes["lead"]["children"].append("live")
    nodes["page"]["children"].remove("live")
    with pytest.raises(ValidationError, match="полная ширина"):
        design({"customer": {"screens": {"catalog": {"spec": spec}}}})


def test_custom_home_can_open_a_section_without_a_stock_button():
    spec = {"root": "root", "elements": {
        "root": {"type": "Stack", "props": {}, "children": ["entry"]},
        "entry": {"type": "Link", "props": {"section": "catalog", "label": "Завтраки"},
                  "children": ["pair"]},
        "pair": {"type": "Grid", "props": {}, "children": ["title", "mark"]},
        "title": {"type": "Text", "props": {"value": "Выбрать завтрак"}},
        "mark": {"type": "Icon", "props": {"d": "M4 12H20L13 5", "size": 36}},
    }}
    result = design({"customer": {"spec": spec}})
    saved = result.model_dump_json(exclude_defaults=True)
    assert read_design({DESIGN_PATH: saved}) == result
    assert json.loads(saved)["roles"]["customer"]["spec"] == spec
    nodes = spec["elements"]
    for invalid in (
        {"type": "Link", "props": {"section": "orders", "label": "Заказы"}},
        {"type": "Slot", "props": {"name": "action"}},
        {"type": "Slot", "props": {"name": "module"}},
        {"type": "Icon", "props": {"d": "M0 0L3 3<script>"}},
        {"type": "Icon", "props": {"d": "M1 1 L9999 0"}},
        {"type": "Icon", "props": {"d": "M1 1 L3 4", "color": "url(/external)"}},
    ):
        nodes["mark"] = invalid
        with pytest.raises(ValidationError):
            design({"customer": {"spec": spec}})
    nodes["root"]["children"] = ["title"]
    with pytest.raises(ValidationError, match="переход"):
        design({"customer": {"spec": {
            **spec, "elements": {k: nodes[k] for k in ("root", "title")},
        }}})


@pytest.mark.parametrize("position", ["left", "center", "right", "stretch"])
def test_catalog_action_is_presentation_only_and_scoped_to_the_selected_screen(position):
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("Кафе"), CAFE)
    current = design({"customer": {"direction": {"ink": "#14283c"}}})
    proposed = design({"customer": {"screens": {"catalog": {
        "direction": {"catalog_action": position},
    }}}})
    updated = apply_design_patch(current, proposed, CAFE)
    changes = design_overlay(package.files, updated, CAFE)
    assert set(changes) == {DESIGN_PATH}
    saved = read_design(package.files | changes).roles["customer"]
    assert saved.direction.ink == "#14283c"
    assert saved.direction.catalog_action is None
    assert saved.screens["catalog"].direction.catalog_action == position
    with pytest.raises(ValidationError):
        design({"customer": {"direction": {"catalog_action": "hidden"}}})


def test_free_canvas_survives_install_and_can_move_just_one_form_action():
    composition = ModuleComposition(preset="cafe", modules=["catalog", "booking", "forms"])
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Сад"), composition,
    ).files
    board = {"root": "page", "elements": {
        "page": {"type": "Stack", "props": {}, "children": ["scene"]},
        "scene": {"type": "Canvas", "children": ["title", "go"], "props": {
            "cells": [[1, 1, 6, 2], [8, 2, 5, 3]], "row_height": 26,
            "style": {"fill": "#113366", "fade": "#001122", "angle": 165,
                      "art": [{"kind": "path", "d": "M0 0H80L0 80Z", "color": "#cc2266"}]},
        }},
        "title": {"type": "Text", "props": {"value": "Тихий сад", "variant": "heading"}},
        "go": {"type": "Link", "props": {"section": "booking", "label": "За столик",
               "style": {"pill": True, "width": 85, "anchor": "right", "height": 72,
                         "shadow": {"x": 2, "y": 4, "blur": 6, "color": "#222222"}}}},
    }}
    original = design({"customer": {
        "navigation_position": "top", "spec": board,
        "direction": {"form": {
            "action_align": "left", "action_width": 68, "field_style": "filled",
        }},
    }})
    updated = apply_design_patch(original, design({"customer": {
        "direction": {"form": {"action_align": "right"}},
    }}), composition)
    changes = design_overlay(package, updated, composition)
    assert set(changes) == {DESIGN_PATH}
    saved = read_design(package | changes)
    assert saved == updated
    role = saved.roles["customer"]
    assert role.spec.model_dump(mode="json", exclude_defaults=True) == board
    assert role.direction.form.action_width == 68 and role.direction.form.action_align == "right"
    assert role.direction.form.field_style == "filled"
    assert role.navigation_position == "top"
    assert design_overlay(package | changes, saved, composition) == {}
    with pytest.raises(ValueError):
        apply_design_patch(
            ModuleInterfaceDesign(), original,
            ModuleComposition(preset="retail", modules=["forms"]),
        )


@pytest.mark.parametrize("cells", [
    [[1, 1, 6, 2]], [[1, 1, 6, 2], [6, 2, 5, 2]], [[1, 1, 6, 2], [8, 2, 6, 1]],
    [[1, 1, 6, 2], [8, 12, 5, 2]], [[0, 1, 6, 2], [7, 1, 5, 2]],
    [[1, 1, 2, 2], [7, 1, 5, 2]], [[True, 1, 4, 2], [7, 1, 5, 2]],
])
def test_canvas_rejects_hidden_or_unreachable_targets(cells):
    with pytest.raises(ValidationError):
        design({"customer": {"spec": {"root": "root", "elements": {
            "root": {"type": "Stack", "props": {}, "children": ["board"]},
            "board": {"type": "Canvas", "props": {"cells": cells}, "children": ["a", "b"]},
            "a": {"type": "Text", "props": {"value": "Кофе"}},
            "b": {"type": "Link", "props": {"label": "Меню", "section": "catalog"}},
        }}}})


def test_layout_is_role_scoped_replaceable_and_reversible_without_touching_module_code():
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Пекарня"), CAFE,
    ).files
    baseline = read_design(package)
    home = layout_spec("action")
    for config in ({"spec": home}, {"screens": {"orders": {"spec": layout_spec()}}}):
        with pytest.raises(ValueError, match="только разделы"):
            apply_design_patch(baseline, design({"staff": config}), CAFE)
    with pytest.raises(ValidationError):
        design({"customer": {"spec": layout_spec()}})
    first = apply_design_patch(baseline, design({"customer": {
        "spec": home, "screens": {"catalog": {"spec": layout_spec()}},
    }}), CAFE)
    assert max_module_interface.uses_visual_design(first)
    applied = design_overlay(package, first, CAFE)
    assert set(applied) == {DESIGN_PATH}
    assert read_design(package | applied) == first
    replacement = {"root": "new", "elements": {
        "new": {"type": "Stack", "props": {}, "children": ["work"]},
        "work": {"type": "Slot", "props": {"name": "module"}},
    }}
    second = apply_design_patch(first, design({"customer": {
        "spec": None, "screens": {"catalog": {"spec": replacement}},
    }}), CAFE)
    assert second.roles["customer"].spec is None
    assert set(second.roles["customer"].screens["catalog"].spec.elements) == {"new", "work"}
    restored = design_overlay(package | applied, baseline, CAFE)
    assert read_design(package | applied | restored) == baseline


def test_layout_dependency_upgrade_keeps_scripts_and_rejects_unrecognized_locks(monkeypatch):
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Пекарня"), CAFE,
    ).files
    manifest = json.loads(package["package.json"])
    manifest["scripts"]["check"] = "tsc --noEmit"
    del manifest["dependencies"]["@json-render/react"]
    del manifest["dependencies"]["zod4"]
    del manifest["pnpm"]["packageExtensions"]
    old = {"package.json": json.dumps(manifest), "pnpm-lock.yaml": "old lock\r\n"}
    with pytest.raises(ValueError, match="json-render"):
        max_module_interface.renderer_dependencies(old)
    monkeypatch.setattr(
        max_module_interface, "_PRE_RENDER_LOCK", hashlib.sha256(b"old lock\n").hexdigest(),
    )
    upgraded = max_module_interface.renderer_dependencies(old)
    assert json.loads(upgraded["package.json"])["scripts"]["check"] == "tsc --noEmit"
    assert upgraded["pnpm-lock.yaml"] == package["pnpm-lock.yaml"]
    assert max_module_interface.renderer_dependencies(upgraded) == {}


@pytest.mark.parametrize("role,primary", [
    ("customer", None), ("staff", "booking"), ("admin", "team"),
    ("customer", "team"), ("customer", "payments"),
])
def test_direct_entry_requires_an_installed_customer_destination(role, primary):
    with pytest.raises(ValueError, match=r"прямого входа|только разделы"):
        apply_design_patch(ModuleInterfaceDesign(), design({
            role: {"home_layout": "direct", "primary": primary},
        }), CAFE)


def test_direct_entry_edits_only_presentation_and_can_be_reversed():
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Пекарня"), CAFE,
    ).files
    direct = design({"customer": {"home_layout": "direct", "primary": "catalog"}})
    assert max_module_interface.uses_visual_design(direct)
    baseline = read_design(package)
    proposal = apply_design_patch(baseline, direct, CAFE)
    proposal = apply_design_patch(proposal, design({"customer": {
        "direction": {"composition": "atelier"},
        "screens": {"booking": {"direction": {"composition": "studio"}}},
    }}), CAFE)
    assert proposal.roles["customer"].primary == "catalog"
    changes = design_overlay(package, proposal, CAFE)
    assert set(changes) == {DESIGN_PATH}
    installed = package | changes
    assert read_design(installed) == proposal
    assert design_overlay(installed, proposal, CAFE) == {}
    assert read_design(installed | design_overlay(installed, baseline, CAFE)) == baseline
    with pytest.raises(ValueError, match="обновите редактор"):
        design_overlay(package | {"src/app/page.tsx": "// custom"}, direct, CAFE)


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


@pytest.mark.parametrize("field_order", ([4, 2, 16], ["Компания", "Комментарий"]))
def test_control_order_round_trips_and_reset_preserves_existing_actions_and_screens(field_order):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator", "requests"])
    current = design({
        "customer": {
            "primary": "calculator", "primary_label": "Узнать цену",
            "navigation": ["requests", "calculator"],
            "screens": {"calculator": {
                "title": "Расчёт", "form_steps": [{"title": "Детали", "fields": 2}],
            }},
        },
        "admin": {"primary": "requests"},
    })
    order = {
        "screen_blocks": ["module", "intro"], "form_blocks": ["actions", "total"],
        "field_order": field_order,
    }
    patch = design({"customer": {
        "home_blocks": ["action", "sections", "intro", "artwork", "cards"],
        "screens": {"calculator": order},
    }})
    result = apply_design_patch(current, patch, composition)
    role = result.roles["customer"]
    before = current.roles["customer"]
    assert role.primary == before.primary and role.primary_label == before.primary_label
    assert role.navigation == before.navigation
    assert result.roles["admin"] == current.roles["admin"]
    assert role.screens["calculator"].model_dump(exclude_defaults=True) == {
        "title": "Расчёт", "form_steps": [{"title": "Детали", "fields": 2}], **order,
    }

    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Демо"), composition,
    ).files
    overlay = design_overlay(package, result, composition)
    assert set(overlay) == {DESIGN_PATH}
    assert read_design(package | overlay) == result

    reset = design({"customer": {
        "home_blocks": None, "screens": {"calculator": dict.fromkeys(order)},
    }})
    assert apply_design_patch(result, reset, composition) == current


@pytest.mark.parametrize("order", (
    {"screen_blocks": ["module", "module"]}, {"screen_blocks": ["script"]}, {"screen_blocks": []},
    {"form_blocks": ["actions", "actions"]}, {"form_blocks": ["hide"]}, {"form_blocks": []},
    {"field_order": [2, 2]}, {"field_order": [0]}, {"field_order": [17]},
    {"field_order": [True]}, {"field_order": [2.0]}, {"field_order": []},
    {"field_order": [2, "Компания"]}, {"field_order": ["Компания", " компания "]},
    {"field_order": [" "]}, {"field_order": ["А" * 121]},
    {"field_order": [*range(1, 17), 1]}, {"screen_blocks": ["module"], "onClick": "changeAction()"},
))
def test_control_order_rejects_invalid_names_numbers_and_empty_orders(order):
    with pytest.raises(ValidationError):
        design({"customer": {"screens": {"forms": order}}})


def test_form_field_order_accepts_actual_label_length_and_preserves_case():
    label = "А" * 120
    parsed = design({"customer": {"screens": {"forms": {"field_order": [f" {label} "]}}}})
    assert parsed.roles["customer"].screens["forms"].field_order == [label]


@pytest.mark.parametrize(("role", "section", "order"), (
    ("admin", "forms", {"field_order": [1]}),
    ("staff", "calculator", {"form_blocks": ["fields"]}),
    ("customer", "requests", {"field_order": [1]}),
))
def test_form_control_order_requires_customer_form_or_calculator(role, section, order):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator", "requests"])
    with pytest.raises(ValueError, match="только в анкете"):
        apply_design_patch(
            ModuleInterfaceDesign(), design({role: {"screens": {section: order}}}), composition,
        )


HAT = {
    "shapes": [
        {"kind": "path", "color": "#272336",
         "d": "M80 106 Q88 12 103 12 L217 12 Q232 12 240 106 Z"},
        {"kind": "path", "color": "#504363",
         "d": "M14 109 C14 77 306 77 306 109 S14 150 14 109 Z"},
    ],
    "motion": {"rotate": -12, "rise": 7, "scale": 1.06, "duration_ms": 720},
}


def test_module_parts_preserve_partial_edits_and_clear_only_named_properties():
    def update(parts):
        return design({"customer": {"direction": {"parts": parts}}})

    start = update({"action": {"corners": [18, 0, 18, 0], "edge": "double", "stroke": 4},
                    "price": {"fill": "#fcfe78", "font": "mono"}})
    edited = apply_design_patch(start, update({"action": {"edge": None, "stroke": 0}}), CAFE)
    parts = edited.roles["customer"].direction.parts
    assert parts.action.model_dump(exclude_none=True) == {"corners": (18, 0, 18, 0), "stroke": 0}
    assert parts.price == start.roles["customer"].direction.parts.price
    cleared = apply_design_patch(edited, update({"action": None, "price": None}), CAFE)
    assert cleared.roles == {}


@pytest.mark.parametrize("markers", [
    r' data-visual-(?:card|list|primary|status|price|form|form-action)=(?:""|\{[^{}]+\})',
    r' data-visual-form(?:-action)?=""',
])
def test_visual_hooks_upgrade_only_identical_stock_views_and_never_change_logic(markers):
    composition = ModuleComposition(
        preset="retail", modules=list(get_args(ModuleId)), integrations=["max-notifications"],
    )
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Студия"), composition,
    ).files
    markers = re.compile(markers)
    old = {
        path: markers.sub("", content)
        if path.endswith(".tsx") and path != "src/app/page.tsx" else content
        for path, content in package.items()
    }
    custom = "src/lib/modular/forms/respond.tsx"
    old[custom] += "// Custom form\n"
    old["src/lib/modular/workflow.tsx"] = old["src/lib/modular/workflow.tsx"].replace("\n", "\r\n")
    proposal = design({"customer": {"direction": {"parts": {"price": {"fill": "#223344"}}}}})
    changes = design_overlay(old, proposal, composition)
    marked = {path for path in package if package[path] != old[path].replace("\r\n", "\n")}
    assert set(changes) == (marked - {custom}) | {DESIGN_PATH}
    for path, marker in (
        ("src/lib/modular/catalog/view.tsx", "price"),
        ("src/lib/modular/workflow.tsx", "status"),
        ("src/lib/modular/analytics/view.tsx", "price"),
        ("src/app/ModuleSheet.tsx", "card"),
        ("src/lib/modular/cart/checkout.tsx", "form-action"),
        ("src/lib/modular/booking/view.tsx", "form-action"),
    ):
        assert f"data-visual-{marker}" in (old | changes)[path]
    assert all(content == package[path] for path, content in changes.items() if path != DESIGN_PATH)
    assert design_overlay(old | changes, proposal, composition) == {}


def test_art_direction_composes_across_all_modules_and_resets_independently():
    composition = ModuleComposition(
        preset="retail", modules=list(get_args(ModuleId)), integrations=["max-notifications"],
    )
    routes = max_module_interface.available_sections(composition)
    assert set(max_module_interface.MODULE_PRESENTATION) == set.union(*routes.values())
    current = design({
        "customer": {"primary": "calculator", "screens": {"calculator": {
            "title": "Смета", "form_steps": [{"fields": 2, "title": "Детали"}],
        }}},
        "staff": {"primary": "requests"}, "admin": {"primary": "team"},
    })
    patch = design({role: {
        "direction": {"stroke": 3, "radius": 4, "uppercase": True, "press": "push"},
        "components": [{"slot": "body", "title": "В студии", "span": 1, "tilt": -2}],
        "screens": {section: {
            "direction": {"heading_size": 38, "accent": "#ffd925"},
            "components": [{"slot": "bottom", "title": "От студии", "caption": "Детали"}],
        } for section in sections},
    } for role, sections in routes.items()})
    result = apply_design_patch(current, patch, composition)
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Студия"), composition,
    ).files
    change = design_overlay(package, result, composition)
    assert set(change) == {DESIGN_PATH}
    assert read_design(change) == result
    for role, sections in routes.items():
        assert result.roles[role].screens.keys() == sections
        assert result.roles[role].primary == current.roles[role].primary
    edit = design({"customer": {
        "direction": {"stroke": None, "radius": 0, "uppercase": False},
        "components": None,
        "screens": {"calculator": {"direction": {"heading_size": None}}},
    }})
    revised = apply_design_patch(result, edit, composition)
    customer = revised.roles["customer"]
    assert customer.direction.model_dump(exclude_none=True) == {
        "radius": 0, "uppercase": False, "press": "push",
    }
    assert customer.components is None
    screen = customer.screens["calculator"]
    assert screen.direction.model_dump(exclude_none=True) == {"accent": "#ffd925"}
    assert screen.form_steps == current.roles["customer"].screens["calculator"].form_steps
    assert screen.components == result.roles["customer"].screens["calculator"].components
    assert revised.roles["admin"] == result.roles["admin"]
    assert revised.roles["staff"] == result.roles["staff"]
    reset = design({role: {
        "direction": None, "components": None,
        "screens": {section: {"direction": None, "components": None} for section in sections},
    } for role, sections in routes.items()})
    assert apply_design_patch(revised, reset, composition) == current


@pytest.mark.parametrize("invalid", [
    {"direction": {"composition": "custom"}}, {"home_layout": "payments"},
    {"direction": {"paper": "url(logo)"}}, {"direction": {"stroke": -1}},
    {"direction": {"parts": {"action": {"fill": "url(bad)"}}}},
    {"direction": {"parts": {"field": {"corners": [10, 10, 40, 41]}}}},
    {"direction": {"parts": {"status": {"edge": "none"}}}},
    {"direction": {"parts": {"delete": {"weight": 650}}}},
    {"direction": {"texture": "url(texture)"}}, {"direction": {"card_corners": [2, 4]}},
    {"direction": {"heading_size": True}}, {"direction": {"css": "display:none"}},
    {"direction": {"font": "url(custom)"}}, {"direction": {"duration_ms": 9000}},
    {"components": [{"title": "Оплатить", "slot": "body", "href": "/pay"}]},
    {"components": [{"title": "Назначить", "slot": "top", "section": "team"}]},
    {"components": [{"title": "Текст", "slot": "top"}] * 7},
])
def test_custom_presentation_rejects_code_actions_and_excessive_layout(invalid):
    with pytest.raises(ValidationError):
        design({"customer": invalid})
    with pytest.raises(ValidationError):
        design({"staff": {"screens": {"orders": invalid}}})


def test_screen_only_direction_requires_a_compatible_renderer_and_a_visible_section():
    update = design({"customer": {"screens": {"booking": {"direction": {"stroke": 2}}}}})
    assert max_module_interface.uses_visual_design(update)
    with pytest.raises(ValueError, match="обновите редактор"):
        design_overlay(dict.fromkeys(RENDERER_FILES, "custom") | {DESIGN_PATH: "{}"}, update, CAFE)
    with pytest.raises(ValueError, match="доступные выбранной роли"):
        apply_design_patch(update, design({"customer": {"screens": {
            "team": {"components": [{"slot": "top", "title": "Текст"}]},
        }}}), CAFE)


def test_action_art_changes_the_shape_but_not_the_destination():
    current = design({"customer": {"primary": "booking", "primary_label": "Выбрать время"},
                      "staff": {"primary": "orders"}})
    artwork = design({"customer": {"primary_art": HAT}})
    updated = apply_design_patch(current, artwork, CAFE)
    assert updated.roles["staff"] == current.roles["staff"]
    assert updated.roles["customer"].primary == "booking"
    assert updated.roles["customer"].primary_label == "Выбрать время"
    assert max_module_interface.uses_visual_design(updated)
    reset = design({"customer": {"primary_art": None}})
    assert apply_design_patch(updated, reset, CAFE) == current
    with pytest.raises(ValueError, match="обновите редактор"):
        design_overlay(dict.fromkeys(RENDERER_FILES, "custom") | {DESIGN_PATH: "{}"}, updated, CAFE)


@pytest.mark.parametrize("bad_path", [
    "M", "M0 2 C 3", "M0 0 L3 5<script>", "M1 2 L3 4 url(javascript:alert(1))",
    "M,20 20 L30 30 L50 40 Z", "M5,5 L6, ,8", "M5 5 L20 40,", "M5 5 A4 5 0 2 0 50 30",
    "M10 10 Z",
    "M20 20 L100 100 Z", "M500 500 L650 500 L650 650 Z",
    "M-20 5 L5 -20 L-20 -20 Z",
    "M0 0 L" + "9" * 308 + " 20 L10 50 Z",
    "M0 0" + " L2 2" * 200,
])
def test_action_paths_only_accept_drawing_data(bad_path):
    with pytest.raises(ValidationError):
        design({"customer": {"primary_art": {"shapes": [
            {"kind": "path", "color": "#103751", "d": bad_path},
        ]}}})


@pytest.mark.parametrize("path", [
    "M60 60 A40 30 0 0130 90 Z", "M10 10 H50 V50 Z M100 10 V50 H140 Z",
    "M-5 -5 H325 V165 H-5 Z", "M10 10 L45 40 L10 60",
])
def test_action_supports_compact_arcs_separate_fills_and_implicit_closure(path):
    shape = {"kind": "path", "color": "#164C40", "d": path}
    design({"customer": {"primary_art": {"shapes": [shape]}}})


def test_action_rejects_an_empty_drawing():
    with pytest.raises(ValidationError):
        design({"customer": {"primary_art": {"shapes": [
            {"kind": "circle", "x": 20, "y": 260, "radius": 4, "color": "#123456"},
        ]}}})


@pytest.mark.parametrize("bad_motion", [
    {"scale": 10}, {"rise": -50}, {"rotate": 360}, {"duration_ms": 0}, {"onClick": "submit"},
])
def test_motion_is_bounded_and_cannot_change_actions(bad_motion):
    with pytest.raises(ValidationError):
        design({"customer": {"primary_art": HAT | {"motion": HAT["motion"] | bad_motion}}})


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
    for name in (
        "interface-visual.tsx", "interface-visual.module.css", "interface-image.tsx",
        "json-layout.tsx", "json-layout.module.css",
    ):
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
        "direction": {"stroke": 3, "font": "mono"},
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
    custom_theme = legacy | {"src/app/module-app.module.css": "custom stylesheet"}
    assert not max_module_interface.has_custom_module_styles(package)
    assert max_module_interface.has_custom_module_styles(custom_theme)
    changed = design_overlay(custom_theme, proposal, composition)
    assert "src/app/module-app.module.css" not in changed
    response_path = "src/lib/modular/forms/respond.tsx"
    legacy[response_path] = "custom form response"
    appearance = design({"customer": {"visual_style": "gallery"}})
    assert response_path not in design_overlay(legacy, appearance, composition)
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(legacy, proposal, composition)
    legacy["src/app/page.tsx"] = "custom source"
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(legacy, proposal, composition)


@pytest.mark.parametrize("form_order", (
    {"form_blocks": ["actions"]}, {"field_order": [2]}, {"field_order": ["Компания"]},
))
def test_form_order_replaces_only_the_compatible_form_renderer(monkeypatch, form_order):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator"])
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Демо"), composition,
    ).files
    path = "src/lib/modular/forms/respond.tsx"
    previous = "stock form renderer"
    approved_hash = hashlib.sha256(previous.encode()).hexdigest()
    monkeypatch.setitem(max_module_interface._COMPATIBLE_SOURCES, path, (approved_hash,))
    proposal = design({"customer": {"screens": {"calculator": form_order}}})
    changes = design_overlay(package | {path: previous}, proposal, composition)
    assert set(changes) == {DESIGN_PATH, path}
    assert changes[path] == package[path]
    assert read_design(changes) == proposal

    customized = package | {path: "custom form renderer"}
    with pytest.raises(ValueError, match="обновите редактор экранов"):
        design_overlay(customized, proposal, composition)
    screen = design({"admin": {"screens": {"calculator": {"screen_blocks": ["module"]}}}})
    assert set(design_overlay(customized, screen, composition)) == {DESIGN_PATH}


@pytest.mark.parametrize("supports_form_layout", [True, False])
@pytest.mark.parametrize(("field_order", "brief"), (
    ([2], "Покажи поле №2 первым"), (["Компания"], "Покажи поле «Компания» первым"),
))
async def test_suggestion_gates_form_order_by_renderer(
    monkeypatch, supports_form_layout, field_order, brief,
):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator"])
    owner, project_id, snapshot = uuid4(), uuid4(), uuid4()
    private_answer = "Private customer answer fixture"
    state = ModuleInterfaceState(
        snapshot_id=snapshot, editable=True, design=ModuleInterfaceDesign(),
        supports_visual_design=True, supports_form_steps=supports_form_layout,
    )
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project_id, owner_id=owner, name="Демо"),
        SimpleNamespace(composition=composition, answers=[private_answer]),
        None,
    )))
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    patch = design({"customer": {
        "home_blocks": ["action"],
        "screens": {"calculator": {"screen_blocks": ["module"], "field_order": field_order}},
    }})

    async def fake_suggestion(_session, _project, _owner, _request, prompt, parse, *_args, **_kw):
        assert private_answer not in prompt
        assert "screen_blocks" in prompt
        assert ("field_order" in prompt) is supports_form_layout
        if supports_form_layout:
            assert "точные заголовки полей из запроса пользователя" in prompt
            assert "только если пользователь явно указал исходные номера" in prompt
            assert "сохрани состав каждого шага" in prompt
        return parse(patch.model_dump_json(exclude_unset=True))

    monkeypatch.setattr(max_module_projects, "_suggest_appearance", fake_suggestion)
    request = SuggestModuleInterface(
        brief=brief, expected_snapshot_id=snapshot, request_id=uuid4(),
    )
    args = (project_id, request, AsyncMock(), SimpleNamespace(id=owner))
    if supports_form_layout:
        assert await max_module_projects.suggest_module_interface(*args) == patch
    else:
        with pytest.raises(ValueError, match="не поддерживает шаги и перестановку"):
            await max_module_projects.suggest_module_interface(*args)


@pytest.mark.asyncio
async def test_interface_capabilities_keep_custom_form_working(monkeypatch):
    composition = ModuleComposition(preset="retail", modules=["forms", "calculator"])
    project_id, snapshot_id = uuid4(), uuid4()
    files = assemble_module_sources(
        project_id, MaxProjectConfigPayload.default_for("Демо"), composition,
    ).files
    files["src/lib/modular/forms/respond.tsx"] = "custom form response"
    monkeypatch.setattr(max_module_projects.repo, "read_files", lambda *_, **kw: files)
    session = AsyncMock()
    session.get.return_value = SimpleNamespace(
        id=snapshot_id, project_id=project_id, commit_sha="a" * 40,
    )
    state = await max_module_projects._interface_state(
        session, SimpleNamespace(id=project_id, current_snapshot_id=snapshot_id),
        SimpleNamespace(state="ready"), composition,
    )
    assert state.supports_visual_design and not state.supports_form_steps


async def test_interface_cache_keeps_only_immutable_per_project_commit_data(monkeypatch):
    p1, p2 = uuid4(), uuid4()
    files = assemble_module_sources(p1, MaxProjectConfigPayload.default_for("Демо"), CAFE).files
    reads = []

    def read(project_id, sha, **kw):
        reads.append((project_id, sha))
        value = design({"customer": {"home_title": f"Версия {len(reads)}"}})
        return files | {DESIGN_PATH: value.model_dump_json()}

    monkeypatch.setattr(max_module_projects.repo, "read_files", read)
    session = AsyncMock()

    async def open_editor(project_id, sha, status="ready"):
        sid = uuid4()
        session.get.return_value = SimpleNamespace(id=sid, project_id=project_id, commit_sha=sha)
        return await max_module_projects._interface_state(
            session, SimpleNamespace(id=project_id, current_snapshot_id=sid),
            SimpleNamespace(state=status), CAFE,
        )

    first = await open_editor(p1, "a" * 40)
    first.design.roles["customer"].home_title = "Локальная правка"
    again = await open_editor(p1, "a" * 40, "provisioning")
    assert first.editable and not again.editable and first.snapshot_id != again.snapshot_id
    assert again.design.roles["customer"].home_title == "Версия 1"
    assert (await open_editor(p1, "b" * 40)).design.roles["customer"].home_title == "Версия 2"
    assert (await open_editor(p2, "b" * 40)).design.roles["customer"].home_title == "Версия 3"
    assert len(reads) == 3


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
    assert payload["model"] == "gpt-6.2-sol"
    assert payload["metadata"] == {
        "project_id": str(project_id), "free": True, "require_billing": False,
        "stage": "module_design",
    }
    assert "max_tokens" not in payload
    assert requests[0].extensions["timeout"]["read"] == 250.0
    if interrupted:
        retry = json.loads(requests[1].content)
        assert retry["messages"][0]["content"] != payload["messages"][0]["content"]
        assert retry["messages"][-1] == payload["messages"][-1]
        assert retry["model"] == payload["model"] and "max_tokens" not in retry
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


def image_settings(monkeypatch):
    config = SimpleNamespace(
        minio_public_url="https://yleum.ru/minio", minio_bucket_images="omnia-images",
        llm_gateway_url="http://gateway", use_image_gen=True, image_gen_max_unique=8,
        image_optimize=True,
    )
    for module in (max_module_images, image_resolver):
        monkeypatch.setattr(module, "get_settings", lambda: config)
    locks = {}
    monkeypatch.setattr(max_module_images, "get_redis", lambda: SimpleNamespace(
        lock=lambda name, **_: locks.setdefault(name, asyncio.Lock()),
    ))
    return config


def art(kind, prompt):
    return {
        "background": "#202020",
        "shapes": [{"kind": "circle", "x": 160, "y": 80, "radius": 33, "color": "#fedcba"}],
        "image": {"kind": kind, "prompt": prompt},
    }


async def test_generated_images_follow_validated_layout_and_replay_without_new_calls(monkeypatch):
    image_settings(monkeypatch)
    project, owner, snapshot = uuid4(), uuid4(), uuid4()
    session = AsyncMock()
    session.scalar.return_value = snapshot
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project, owner_id=owner, name="Студия"),
        SimpleNamespace(composition=CAFE), None,
    )))
    state = ModuleInterfaceState(
        snapshot_id=snapshot, editable=True, design=design({}), supports_visual_design=True,
    )
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    lease, reserve, finish, _ = allowance(monkeypatch)
    cover = art("photo", "A folded wool rug")
    button = art("cutout", "Brush")
    del button["background"]
    valid = {"roles": {"customer": {
        "home_artwork": cover, "primary": "catalog", "primary_art": button,
        "screens": {"catalog": {"artwork": cover}},
        "components": [{"slot": "body", "title": "Ковры", "artwork": art("illustration", "Rug")}],
    }}}
    invalid = {"roles": {"customer": {"home_artwork": art("photo", "No"), "primary": "team"}}}
    model = AsyncMock(side_effect=[
        SimpleNamespace(answer=json.dumps(value)) for value in (invalid, valid)
    ])
    monkeypatch.setattr(max_module_projects, "_request_gateway_ai", model)
    sent, stored = [], {}
    buf = BytesIO()
    image = Image.new("RGBA", (512, 512))
    image.paste((45, 111, 42, 255), (100, 100, 410, 410))
    image.save(buf, "PNG")

    async def post(_client, url, *, json):
        assert model.await_count == 2
        sent.append(json)
        return httpx.Response(200, request=httpx.Request("POST", url), json={
            "data": [{"b64_json": base64.b64encode(buf.getvalue()).decode()}],
            "metadata": {"cost_source": "provider", "cost_rub": "1.26"},
        })

    def upload(blob, project_id, key):
        _, url = image_resolver.image_location(project_id, key)
        stored[url] = image_resolver._optimize_image_bytes(blob)
        return url

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(image_resolver, "_cached_image_url", lambda *_, **kw: None)
    monkeypatch.setattr(image_resolver, "_upload_image", upload)
    request = SuggestModuleInterface(
        brief="Фото, иллюстрация и фигурная кнопка", chat={}, request_id=uuid4(),
        expected_snapshot_id=snapshot,
    )
    args = (project, request, session, SimpleNamespace(id=owner))
    result = await max_module_projects.suggest_module_interface(*args)
    customer = result.roles["customer"]
    assert customer.home_artwork.image == customer.screens["catalog"].artwork.image
    assert customer.components[0].artwork.image.kind == "illustration"
    assert customer.primary_art.image.kind == "cutout"
    data, mime = stored[customer.primary_art.image.url]
    assert mime == "image/webp" and Image.open(BytesIO(data)).getpixel((0, 0))[3] == 0
    assert {job["model"] for job in sent} == {
        "flux-3-1-image", "gemini-nano-banana-3", "recraft-v4.1-flash-v2",
    }
    assert [j["model"] for j in sent if "background" in j] == ["gemini-nano-banana-3"]
    assert all("user" not in job for job in sent)
    max_module_projects.module_design_allowance.record_progress.assert_any_await(lease, "images")
    reserve.return_value = finish.await_args.args[2]
    assert "folded wool" not in reserve.return_value
    assert await max_module_projects.suggest_module_interface(*args) == result
    assert finish.await_count == 1 and model.await_count == 2 and len(sent) == len(stored) == 3
    package = assemble_module_sources(
        project, MaxProjectConfigPayload.default_for("Студия"), CAFE,
    ).files
    del package["src/lib/modular/interface-image.tsx"]
    changes = design_overlay(package, design(result.roles), CAFE)
    assert "src/lib/modular/interface-image.tsx" in changes
    assert read_design(changes).roles == result.roles
    with pytest.raises(ValueError, match="другому проекту"):
        max_module_images.validate_image_project(result, uuid4())
    next_plan = max_module_images.ImagePlan(project, uuid4())
    context = json.dumps(next_plan.context(result))
    assert "https:" not in context and "ref" in context
    assert ModuleInterfaceDesign.model_validate_json(next_plan.parse(context)).roles == result.roles
    assert not next_plan.jobs


async def test_optional_graphics_fall_back_on_provider_failure_limit_or_bad_data(monkeypatch):
    config = image_settings(monkeypatch)
    config.image_gen_max_unique = 2
    plan = max_module_images.ImagePlan(uuid4(), uuid4())
    output = {"roles": {role: {"home_artwork": art("photo", role)}
                        for role in ("customer", "admin", "staff")}}
    proposal = ModuleInterfaceDesign.model_validate_json(plan.parse(json.dumps(output)))
    monkeypatch.setattr(image_resolver, "_cached_image_url", lambda *_, **kw: None)
    post = AsyncMock(side_effect=[httpx.ReadTimeout("provider timeout"), httpx.Response(
        200, request=httpx.Request("POST", "http://gateway"), json={
            "data": [{"b64_json": base64.b64encode(b"<svg/>").decode()}],
        },
    )])
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    await plan.render(proposal)
    assert post.await_count == 2
    for role in proposal.roles.values():
        assert role.home_artwork.shapes and not role.home_artwork.image
    with pytest.raises(ValueError):
        plan.parse('{"image":{"kind":"photo","url":"https://example.org/track"}}')


async def test_concurrent_images_share_cache_and_failed_replacement_preserves_art(monkeypatch):
    image_settings(monkeypatch)
    project = uuid4()
    plans = [max_module_images.ImagePlan(project, uuid4()) for _ in range(2)]
    raw = json.dumps({"roles": {"customer": {"home_artwork": art("photo", "Rug")}}})
    designs = [ModuleInterfaceDesign.model_validate_json(plan.parse(raw)) for plan in plans]
    cache = {}
    buf = BytesIO()
    Image.new("RGBA", (24, 24), "blue").save(buf, "PNG")
    encoded = base64.b64encode(buf.getvalue()).decode()
    with pytest.raises(ValueError, match="cutout"):
        max_module_images._png(encoded, True)
    post = AsyncMock(return_value=httpx.Response(
        200, request=httpx.Request("POST", "http://gateway"),
        json={"data": [{"b64_json": encoded}]},
    ))
    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(image_resolver, "_cached_image_url", lambda _, k, **kw: cache.get(k))
    monkeypatch.setattr(image_resolver, "_upload_image", lambda _, p, k: cache.setdefault(
        k, image_resolver.image_location(p, k)[1],
    ))
    await asyncio.gather(*(p.render(d) for p, d in zip(plans, designs, strict=True)))
    assert post.await_count == len(cache) == 1
    replacement = max_module_images.ImagePlan(project, uuid4())
    replacement.context(designs[0])
    new_art = replacement.parse(raw.replace("Rug", "New"))
    proposal = ModuleInterfaceDesign.model_validate_json(new_art)
    post.side_effect = httpx.ReadTimeout("provider timeout")
    with pytest.raises(ApiError) as error:
        await replacement.render(proposal)
    assert error.value.code == "integration_provider_unavailable"
    assert proposal.roles == designs[0].roles


@pytest.mark.parametrize("second", ["valid", "forbidden", "duplicate", "missing", "no-op"])
async def test_two_design_ideas_use_one_reservation_and_reopen_without_generation(
    monkeypatch, second,
):
    owner, project_id, snapshot = uuid4(), uuid4(), uuid4()
    session = AsyncMock()
    session.scalar.return_value = snapshot
    current = design({"customer": {"primary": "booking"}, "staff": {"primary": "orders"}})
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project_id, owner_id=owner, name="Мастерская шляп"),
        SimpleNamespace(composition=CAFE), None,
    )))
    state = ModuleInterfaceState(
        snapshot_id=snapshot, editable=True, design=current, supports_visual_design=True,
    )
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    one = {"roles": {"customer": {"primary_art": HAT}}}
    two = {
        "valid": {"roles": {"customer": {"visual_style": "poster", "primary_art": HAT}}},
        "forbidden": {"roles": {"customer": {"primary": "team"}}},
        "duplicate": one,
        "missing": None,
        "no-op": {"roles": {}},
    }[second]
    choices = [
        {"title": "Фетровая шляпа", "design": one},
        {"title": "Афиша", "design": two},
    ]
    answer = json.dumps({"choices": choices if two else choices[:1]})
    model = AsyncMock(return_value=SimpleNamespace(answer=answer))
    monkeypatch.setattr(max_module_projects, "_request_gateway_ai", model)
    _, reserve, finish, release = allowance(monkeypatch)
    request = SuggestModuleInterface(
        brief="Сделай кнопку в виде шляпы с анимацией", ideas=True,
        expected_snapshot_id=snapshot, request_id=uuid4(),
    )
    args = (project_id, request, session, SimpleNamespace(id=owner))
    if second != "valid":
        with pytest.raises(ApiError) as error:
            await max_module_projects.suggest_module_interface(*args)
        assert error.value.code == (
            "validation_failed" if second == "no-op" else "integration_response_invalid"
        )
        assert model.await_count == 2
        assert reserve.await_count == release.await_count == 1
        finish.assert_not_awaited()
        return
    result = await max_module_projects.suggest_module_interface(*args)
    assert len(result.choices) == 2
    assert result.choices[0].design.roles["customer"].primary_art.motion.rotate == -12
    for idea in result.choices:
        assert idea.design.roles["customer"].primary == "booking"
        assert idea.design.roles["staff"] == current.roles["staff"]
    assert reserve.await_count == 1
    reserve.return_value = finish.await_args.args[2]
    assert await max_module_projects.suggest_module_interface(*args) == result
    assert model.await_count == finish.await_count == 1
    release.assert_not_awaited()


async def test_chat_continues_the_visible_design_and_keeps_copy_out_of_the_app(monkeypatch):
    owner, project_id, snapshot = uuid4(), uuid4(), uuid4()
    session = AsyncMock()
    session.scalar.return_value = snapshot
    state = ModuleInterfaceState(
        snapshot_id=snapshot, editable=True, design=design({}), supports_visual_design=True,
    )
    monkeypatch.setattr(max_module_projects, "_owned", AsyncMock(return_value=(
        SimpleNamespace(id=project_id, owner_id=owner, name="Студия"),
        SimpleNamespace(composition=CAFE), None,
    )))
    monkeypatch.setattr(max_module_projects, "_interface_state", AsyncMock(return_value=state))
    explanation = "Синий выделяет запись на фоне светлых карточек."
    model = AsyncMock(return_value=SimpleNamespace(answer=json.dumps({
        "explanation": explanation, "roles": {"customer": {"direction": {"accent": "#2045D2"}}},
    })))
    monkeypatch.setattr(max_module_projects, "_request_gateway_ai", model)
    _, reserve, finish, _ = allowance(monkeypatch)
    user = SimpleNamespace(id=owner)
    request = SuggestModuleInterface.model_validate({
        "brief": "Измени только цвет кнопки", "expected_snapshot_id": snapshot,
        "request_id": uuid4(), "chat": {"base": {"roles": {"customer": {"primary": "team"}}}},
    })
    with pytest.raises(ApiError, match="актуальный вариант"):
        await max_module_projects.suggest_module_interface(project_id, request, session, user)
    reserve.assert_not_awaited()
    request.chat.base = design({"customer": {"primary": "booking", "direction": {"stroke": 4}}})
    args = (project_id, request, session, user)
    request.chat.section = "team"
    with pytest.raises(ApiError, match="доступный выбранной роли"):
        await max_module_projects.suggest_module_interface(*args)
    reserve.assert_not_awaited()
    request.chat.section = "booking"
    result = await max_module_projects.suggest_module_interface(*args)
    assert result.explanation == explanation
    assert result.roles["customer"].primary == "booking"
    assert result.roles["customer"].direction.stroke == 4
    assert result.roles["customer"].direction.accent == "#2045D2"
    prompt = model.await_args.kwargs["system_prompt"]
    assert "explanation" in prompt
    assert '"preview": {"role": "customer", "section": "booking"}' in prompt
    assert not state.design.roles
    reserve.return_value = finish.await_args.args[2]
    assert await max_module_projects.suggest_module_interface(*args) == result
    assert model.await_count == finish.await_count == 1

    # Going back from a tentative edit to the saved design needs no model retry.
    reserve.return_value = uuid4()
    request.request_id = uuid4()
    request.chat.role = "staff"
    request.chat.base = design({"staff": {"home_title": "Мои смены"}})
    model.return_value.answer = json.dumps({"roles": {"staff": {"home_title": None}}})
    restored = await max_module_projects.suggest_module_interface(*args)
    assert restored.roles == state.design.roles
    assert '"preview": {"role": "staff", "section": "booking"}' in model.await_args.kwargs[
        "system_prompt"
    ]
    assert model.await_count == finish.await_count == 2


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
