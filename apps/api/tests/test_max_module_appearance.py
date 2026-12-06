import base64
import io
import json
import re
from uuid import uuid4

import pytest
from fontTools.ttLib import TTFont
from pydantic import ValidationError

from yleum_api.schemas.max_module_apps import (
    CreateModuleProject,
    ModuleTheme,
    decode_module_theme,
    encode_module_theme,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.sections.palettes import contrast_ratio
from yleum_api.services import repo
from yleum_api.services.max_module_appearance import (
    APP_FONT_ROOT,
    appearance_catalog,
    compatible_catalog_options,
    packaged_font_assets,
)
from yleum_api.services.max_module_composition import THEMES
from yleum_api.services.max_module_package import INITIAL_APPEARANCE_PATH, assemble_module_sources


def module_create_payload():
    return {
        "request_id": str(uuid4()),
        "name": "Мука и кофе",
        "composition": {"preset": "cafe", "modules": ["catalog", "booking"]},
    }


def test_create_accepts_catalog_theme_and_keeps_legacy_input_compatible():
    payload = module_create_payload()
    assert CreateModuleProject.model_validate(payload).appearance is None
    themed = CreateModuleProject.model_validate({
        **payload,
        "appearance": {"palette_id": "copper-night", "typography_id": "literata-geo"},
    })
    assert themed.appearance.model_dump(exclude_none=True) == {
        "palette_id": "copper-night",
        "typography_id": "literata-geo",
    }


def test_custom_colors_survive_project_configuration_and_creation_retry():
    colors = {"accent": "#284470", "surface": "#F8F3E9"}
    appearance = {"custom_colors": colors, "typography_id": "rubik"}
    project = CreateModuleProject.model_validate(
        {**module_create_payload(), "appearance": appearance}
    )
    assert project.appearance is not None
    theme = project.appearance.apply_to(THEMES[project.composition.preset])
    saved = encode_module_theme(theme)
    assert decode_module_theme(saved) == theme and len(saved) <= 200
    assert theme.legacy == "colors" and theme.accent == colors["accent"]
    config = MaxProjectConfigPayload.default_for(project.name).model_copy(
        update={"brand_colors": saved}
    )
    package = assemble_module_sources(uuid4(), config, project.composition)
    assert json.loads(package.files[INITIAL_APPEARANCE_PATH]) == appearance


@pytest.mark.parametrize(
    "appearance",
    [
        {"palette_id": "unknown"},
        {"typography_id": "unknown"},
        {"typography_id": "url(https://example.test/unknown)"},
        {"palette_id": "espresso", "surface": "#000000"},
        {"custom_colors": {"accent": "#FFFFFF", "surface": "#000000"}},
        {"palette_id": "espresso", "custom_colors": {"accent": "#284470", "surface": "#F8F3E9"}},
    ],
)
def test_create_rejects_unknown_presets_and_arbitrary_style(appearance):
    with pytest.raises(ValidationError):
        CreateModuleProject.model_validate({**module_create_payload(), "appearance": appearance})




def test_catalog_has_independent_accessible_palettes_and_cyrillic_font_pairs():
    catalog = appearance_catalog()
    palettes = catalog["palettes"]
    typography = catalog["typography"]
    assert len({palette["id"] for palette in palettes}) == len(palettes)
    assert sum("highlight" not in palette["colors"] for palette in palettes) >= 26
    assert sum("highlight" in palette["colors"] for palette in palettes) >= 22
    assert len({style["id"] for style in typography}) == len(typography)
    assert len({(style["heading"], style["body"]) for style in typography}) == len(typography)
    assert sum(style["heading"] == style["body"] for style in typography) >= 12
    assert sum(style["heading"] != style["body"] for style in typography) >= 32
    for palette in palettes:
        tokens = palette["tokens"]
        for ink, bg in (
            ("on_primary", "primary"), ("on_banner", "banner"), ("on_selection", "selection"),
            ("text", "background"), ("muted", "background"), ("text", "surface"),
            ("muted", "surface"), ("primary", "surface"), ("primary", "background"),
        ):
            assert contrast_ratio(tokens[ink], tokens[bg]) >= 4.5, (palette["id"], ink, bg)
        error_color = "#FFB9AD" if tokens["text"] == "#FFFFFF" else "#9C2C2C"
        for bg in ("surface", "background"):
            assert contrast_ratio(error_color, tokens[bg]) >= 4.5, (palette["id"], bg)

    assets = packaged_font_assets()
    assert len(assets.encode()) < repo.MAX_FILE_BYTES
    packed = json.loads(assets)
    assert "SIL OPEN FONT LICENSE" in packed["licenses"]
    glyphs_by_family = {}
    matcher = r'font-family: "Yleum Module ([^"]+)";[^}]+src: url\("/module-fonts/([^"]+)"\)'
    for family, file in re.findall(matcher, packed["stylesheet"]):
        font_bytes = base64.b64decode(packed["fonts"][file], validate=True)
        assert font_bytes.startswith(b"wOF2")
        with TTFont(io.BytesIO(font_bytes)) as font:
            glyphs_by_family.setdefault(family, set()).update(font.getBestCmap())
    assert {"Geologica", "Literata", "Rubik"} <= glyphs_by_family.keys()
    for style in typography:
        for role in ("heading", "body"):
            assert set(map(ord, "МукаиёЁкофеAa")) <= glyphs_by_family[style[role]]
    assert appearance_catalog(APP_FONT_ROOT)["palettes"] == palettes
    longest = ModuleTheme(
        accent="#123456", surface="#FAFAFA", radius=20, font="system", legacy="colors",
        palette_id=max((choice["id"] for choice in palettes), key=len),
        typography_id=max((choice["id"] for choice in typography), key=len),
    )
    assert len(encode_module_theme(longest)) <= 200


def test_installed_catalog_can_use_a_canonical_subset_of_current_options():
    current = appearance_catalog(APP_FONT_ROOT)
    palettes = current["palettes"][:2]
    typography = current["typography"][:2]
    installed = {**current, "palettes": palettes, "typography": typography}
    assert compatible_catalog_options(installed) == {
        "palette_ids": tuple(palette["id"] for palette in palettes),
        "typography_ids": tuple(style["id"] for style in typography),
    }
    assert compatible_catalog_options({**installed, "palettes": [palettes[0], palettes[0]]}) is None
    changed = {**palettes[0], "name": "Несовместимая палитра"}
    assert compatible_catalog_options({**installed, "palettes": [changed]}) is None


def test_theme_encoding_keeps_old_four_field_format_and_round_trips_new_selection():
    legacy = ModuleTheme(accent="#164b40", surface="#e9f2ee", radius=12, font="system")
    assert encode_module_theme(legacy) == (
        'module-theme:v1:{"accent":"#164b40","surface":"#e9f2ee","radius":12,"font":"system"}'
    )
    assert decode_module_theme(encode_module_theme(legacy)) == legacy
    themed = legacy.model_copy(update={"palette_id": "aurora", "typography_id": "unbounded-golos"})
    encoded = encode_module_theme(themed)
    assert encoded.startswith("module-theme:v2:") and len(encoded) < 200
    assert decode_module_theme(encoded) == themed
    assert decode_module_theme(encoded.replace("v2:", "v1:", 1)) is None
    explicit = legacy.model_copy(update={"legacy": "both", "typography_id": "lora-onest"})
    assert decode_module_theme(encode_module_theme(explicit)) == explicit
    untouched = legacy.model_copy(update={"legacy": "none"})
    assert encode_module_theme(untouched, default_radius=12) == ""
    manual_radius = untouched.model_copy(update={"radius": 20})
    encoded_radius = encode_module_theme(manual_radius, default_radius=12)
    assert decode_module_theme(encoded_radius) == manual_radius
    color_override = legacy.model_copy(update={"legacy": "colors"})
    encoded_color = encode_module_theme(color_override, default_radius=12)
    assert decode_module_theme(encoded_color) == color_override


async def test_catalog_and_font_endpoints_serve_only_packaged_assets(client):
    base = "/api/max/module-projects/appearance"
    catalog = await client.get(f"{base}/catalog")
    assert catalog.status_code == 200
    assert catalog.json() == appearance_catalog()
    stylesheet = await client.get(catalog.json()["font_stylesheet"])
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    path = re.search(r'url\("([^"]+)"\)', stylesheet.text)[1]
    font = await client.get(path)
    assert font.status_code == 200 and font.content.startswith(b"wOF2")
    assert font.headers["content-type"] == "font/woff2"
    assert "immutable" in font.headers["cache-control"]
    assert (await client.get(f"{base}/fonts/not-a-font.woff2")).status_code == 404
