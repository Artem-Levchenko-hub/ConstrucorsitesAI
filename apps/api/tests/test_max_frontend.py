import json
from pathlib import Path
from uuid import uuid4

import pytest

from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleInterfaceDesign
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_interface import (
    DESIGN_PATH,
    apply_design_patch,
    design_overlay,
    read_design,
    supports_frontend,
    validate_design,
)
from yleum_api.services.max_module_package import assemble_module_sources

CAFE = ModuleComposition(preset="cafe", modules=["catalog", "cart", "orders", "booking"])
HOME = '<section className="paper"><h1>Зёрна</h1><Go to="catalog">Выбрать кофе</Go></section>'
ITEM = '<article className="paper"><Photo/><Name/><Price/><Buy/></article>'
CSS = ".paper { display:grid; gap:12px; background:linear-gradient(30deg,#def,#fff) }"


def frontend(jsx=HOME, css=CSS):
    return {"jsx": jsx, "css": css}


def customer(**fields):
    return ModuleInterfaceDesign.model_validate({"roles": {"customer": fields}})


def test_react_frontend_round_trip_live_card_and_legacy_switch():
    home = frontend("export default function Screen() { return (" + HOME + "); }")
    screen = frontend('<div className="paper"><Intro/><Module/></div>')
    result = customer(frontend=home, screens={"catalog": {
        "frontend": screen, "item_frontend": frontend(ITEM),
    }})
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("Зёрна"), CAFE)
    installed = package.files
    path = "src/lib/modular/react-frontend.tsx"
    web = Path(__file__).resolve().parents[2] / "web/src/lib/max-module-visual"
    assert installed[path] == (web / "react-frontend.tsx").read_text(encoding="utf8")
    changes = design_overlay(installed, result, CAFE)
    assert changes.keys() == {DESIGN_PATH}
    assert read_design(installed | changes) == result
    stored = json.loads(changes[DESIGN_PATH])
    compiled = stored["roles"]["customer"]["frontend"]["compiled"]
    assert compiled["root"]["tag"] == "section"
    compiled["root"]["tag"] = "script"
    assert ModuleInterfaceDesign.model_validate(stored) == result
    edited = apply_design_patch(result, customer(home_title="Зёрна"), CAFE)
    assert edited.roles["customer"].frontend == result.roles["customer"].frontend
    reset = apply_design_patch(edited, customer(frontend=None), CAFE)
    assert reset.roles["customer"].frontend is None


@pytest.mark.parametrize("jsx", [
    '<div onClick="submit"><Go to="cart">Открыть</Go></div>',
    '<div><script>alert(1)</script><Action/></div>',
    '<div><Go to="cart">{fetch(1)}</Go></div>',
    'export default function Screen(){alert(1);return <div><Action/></div>}',
    '<section><Go to="cart"><Action/></Go></section>',
    '<section><Go to="cart"> </Go></section>',
    '<div><Module/></div>',
    '<><Action/></>',
    '<div><p><div>Неверная вложенность</div></p><Action/></div>',
    '<article><h1>Пусто</h1></article>',
    '<div><Action/><Action/></div>',
    '<div><Action/></section>',
    "<div>" * 17 + "<Action/>" + "</div>" * 17,
])
def test_frontend_rejects_unsafe_and_unusable_jsx(jsx):
    with pytest.raises(ValueError):
        customer(frontend=frontend(jsx))


@pytest.mark.parametrize("css", [
    "body{color:red}", ".paper{background:url(https://example.org)}",
    ".paper{position:fixed}", ".paper{display:none}", ".paper{color:red} @import 'x';",
    ".paper{color:#111;} </style>", ".paper{background:u\\72l(x)}",
    ".paper{padding:0} html *{display:block}", ".paper{color:var(--secret)}",
])
def test_css_cannot_escape_its_component(css):
    with pytest.raises(ValueError):
        customer(frontend=frontend(css=css))


def test_frontend_checks_role_permissions_and_required_slots():
    with pytest.raises(ValueError):
        validate_design(customer(frontend=frontend(HOME.replace("catalog", "team"))), CAFE)
    with pytest.raises(ValueError):
        customer(screens={"cart": {"frontend": frontend()}})
    with pytest.raises(ValueError):
        customer(screens={"catalog": {"item_frontend": frontend(ITEM.replace("<Price/>", ""))}})
    with pytest.raises(ValueError):
        validate_design(customer(screens={"cart": {"item_frontend": frontend(ITEM)}}), CAFE)
    with pytest.raises(ValueError):
        validate_design(ModuleInterfaceDesign.model_validate({"roles": {"staff": {
            "screens": {"catalog": {"item_frontend": frontend(ITEM)}},
        }}}), CAFE)


def test_frontend_upgrades_missing_runtime_and_preserves_custom_catalog():
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("Зёрна"), CAFE)
    runtime = "src/lib/modular/react-frontend.tsx"
    view = "src/lib/modular/catalog/view.tsx"
    old = {path: val for path, val in package.files.items() if path != runtime}
    assert supports_frontend(old)
    new = customer(screens={"catalog": {"item_frontend": frontend(ITEM)}})
    assert design_overlay(old, new, CAFE).keys() == {DESIGN_PATH, runtime}
    old[view] += "// owned customization"
    assert not supports_frontend(old)
    with pytest.raises(ValueError, match="обновите редактор"):
        design_overlay(old, new, CAFE)
    assert view not in design_overlay(old, customer(frontend=frontend()), CAFE)


def test_item_button_accepts_original_artwork_and_scoped_control_states():
    jsx = ITEM.replace(
        "<Buy/>", '<Buy className="order"><span>Хочу</span><Icon d="M2 12h20"/></Buy>',
    )
    css = (
        ".order [data-add]{border-radius:50%;height:48px}"
        ".order svg{fill:none;stroke:currentColor;stroke-width:2}"
        ".order [data-stepper]{display:inline-flex}.order [data-plus]:disabled{color:#777}"
        ".order [data-minus]{color:#123}.order [data-count]{font-weight:700}"
    )
    screen = frontend(
        '<section><Module className="menu"/></section>',
        ".menu [data-items]{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}"
        ".menu [data-item]:nth-child(odd){grid-column:1/-1}"
        ".menu [data-categories]{display:flex}.menu [data-category]{border:0}"
        ".menu [data-selected]{border-bottom:2px solid}.menu [data-visual-card]{border:0}"
        ".menu [data-visual-primary]{border-radius:0}.menu ul{padding:0}.menu li{gap:5px}",
    )
    design = customer(screens={"catalog": {
        "frontend": screen, "item_frontend": frontend(jsx, css),
    }})
    validate_design(design, CAFE)
    program = design.roles["customer"].screens["catalog"].item_frontend.compiled
    assert program["slots"].count("Buy") == 1
    assert program["root"]["children"][-1]["children"][1]["tag"] == "Icon"


@pytest.mark.parametrize("label", [
    "<Name/>", "<Artwork/>", "<div>Да</div>", "<Buy/>", "<span><Go to='cart'>Заказ</Go></span>",
    "<span onClick='run'>Да</span>", "{add()}", "  ", "<br/>",
])
def test_buy_label_cannot_change_behavior_or_leave_a_blank_button(label):
    with pytest.raises(ValueError):
        frontend_item = frontend(ITEM.replace("<Buy/>", f"<Buy>{label}</Buy>"))
        customer(screens={"catalog": {"item_frontend": frontend_item}})


@pytest.mark.parametrize("css", [
    ".paper [data-role]{color:red}", ".paper [data-add] *{color:red}",
    ".paper [data-add]{border:0!important}", ".paper [data-add]{display:none}",
])
def test_control_styles_cannot_target_other_attributes_or_override_guards(css):
    with pytest.raises(ValueError):
        customer(frontend=frontend(css=css))


def test_icon_only_navigation_requires_an_accessible_name():
    go = '<Go to="cart"><Icon d="M2 12h20"/></Go>'
    with pytest.raises(ValueError):
        customer(frontend=frontend(f"<section>{go}</section>"))
    named = go.replace("<Go ", '<Go aria-label="Корзина" ')
    design = customer(frontend=frontend(f"<section>{named}</section>"))
    assert design.roles["customer"].frontend.compiled["links"] == ["cart"]
    with pytest.raises(ValueError):
        customer(frontend=frontend('<section><Go aria-label="Заказ" to="cart"/></section>'))


def test_custom_cart_is_preserved_during_renderer_upgrades():
    package = assemble_module_sources(uuid4(), MaxProjectConfigPayload.default_for("Зёрна"), CAFE)
    path = "src/lib/modular/cart/view.tsx"
    files = package.files | {path: package.files[path] + "// custom cart"}
    assert not supports_frontend(files)
    with pytest.raises(ValueError, match="обновите редактор"):
        layout = customer(screens={"catalog": {"item_frontend": frontend(ITEM)}})
        design_overlay(files, layout, CAFE)
    assert path not in design_overlay(files, customer(frontend=frontend()), CAFE)


@pytest.mark.parametrize("selector", [
    ".paper > .label", ".paper:hover .label svg path", ".paper .title + .price",
    ".paper [data-category][data-selected]", ".paper [data-category]:not([data-selected])",
    ".paper [data-categories] > button:first-child", ".paper [data-stepper] button:disabled",
    ".paper [data-items] [data-item]:nth-child(even)", ".paper h1",
])
def test_local_styles_can_compose_selectors(selector):
    design = customer(frontend=frontend(css=selector + "{color:#123}"))
    assert design.roles["customer"].frontend.compiled["rules"][0]["selector"] == selector


@pytest.mark.parametrize("selector", [
    ".paper .link > body", ".paper > [data-role]", ".paper:has(input)", ".paper ~ *",
    ".paper :global(.nav)", ".paper .x:not([data-role])", ".paper [data-add] >",
    ".paper > > .label", "button.paper", ".paper .a .b .c .d .e .f", ".paper .x::before",
])
def test_composed_selectors_cannot_escape_the_local_scope(selector):
    with pytest.raises(ValueError):
        customer(frontend=frontend(css=selector + "{color:#123}"))


@pytest.mark.parametrize("extra", [
    "transform:scale(2)", "transform:translateY(-100px)", "transition:all 2s",
    "transition:transform 800ms", "transform:rotate(190deg)", "animation:spin 1s",
])
def test_bounded_motion_and_navigation_routes(extra):
    rail = "<div className='x'><Go to='home'>Дом</Go><Go to='more'>Ещё</Go></div>"
    css = (".x{transition:color 120ms linear, transform 240ms ease}"
           ".x:active{transform:translateY(-2px)}")
    valid = customer(navigation_frontend=frontend(rail, css))
    validate_design(valid, CAFE)
    with pytest.raises(ValueError):
        customer(navigation_frontend=frontend(rail, css + ".x:active{" + extra + "}"))
    for invalid in (rail.replace("more", "teamOnly"), rail.replace("home", "catalog"),
                    rail.replace("</div>", "<Go to='forbidden'>X</Go></div>")):
        with pytest.raises(ValueError):
            validate_design(customer(navigation_frontend=frontend(invalid, css)), CAFE)
