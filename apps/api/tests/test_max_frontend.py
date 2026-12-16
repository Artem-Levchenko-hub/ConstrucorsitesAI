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
