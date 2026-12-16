"""Catalog and self-hosted fonts for the MAX modular renderer and its editor."""

import base64
import json
from functools import lru_cache
from pathlib import Path
from typing import NotRequired, TypedDict, cast

from yleum_api.sections.palettes import contrast_ratio

_DATA = Path(__file__).resolve().parents[1] / "data" / "module-appearance"
EDITOR_FONT_ROOT = "/api/max/module-projects/appearance/fonts"
APP_FONT_ROOT = "/module-fonts"
STYLESHEET = "appearance.css"
LICENSES = "licenses.txt"


class PaletteSource(TypedDict):
    id: str
    name: str
    primary: str
    background: str
    highlight: NotRequired[str]


class TypographySource(TypedDict):
    id: str
    heading: str
    body: str
    heading_scale: NotRequired[float]


class CatalogSource(TypedDict):
    palettes: list[PaletteSource]
    typography: list[TypographySource]


class FontFace(TypedDict):
    file: str
    weight: str
    unicode_range: str


class Font(TypedDict):
    fallback: str
    faces: list[FontFace]


_SOURCE = cast(CatalogSource, json.loads((_DATA / "catalog.json").read_text(encoding="utf-8")))
_FONTS = cast(dict[str, Font], json.loads((_DATA / "fonts.json").read_text(encoding="utf-8")))
MODULE_FONT_FAMILIES = tuple(f"Yleum Module {family}" for family in _FONTS)
PALETTE_IDS = frozenset(palette["id"] for palette in _SOURCE["palettes"])
TYPOGRAPHY_IDS = frozenset(style["id"] for style in _SOURCE["typography"])
_FONT_FILES = {
    face["file"]: _DATA / "fonts" / face["file"]
    for font in _FONTS.values()
    for face in font["faces"]
}


def font_file(filename: str) -> Path | None:
    return _FONT_FILES.get(filename)


def font_licenses() -> str:
    return (_DATA / LICENSES).read_text(encoding="utf-8")


@lru_cache(maxsize=2)
def font_stylesheet(root: str) -> str:
    rules = [f"/* SIL Open Font License notices: {root}/{LICENSES} */"]
    for family, font in _FONTS.items():
        for face in font["faces"]:
            rules.append(
                f'@font-face {{ font-family: "Yleum Module {family}"; font-style: normal; '
                f'font-weight: {face["weight"]}; font-display: swap; '
                f'src: url("{root}/{face["file"]}") format("woff2"); '
                f'unicode-range: {face["unicode_range"]}; }}'
            )
    return "\n".join(rules) + "\n"


def _mix(base: str, tint: str, amount: float) -> str:
    channels = (
        (int(base[index:index + 2], 16), int(tint[index:index + 2], 16))
        for index in (1, 3, 5)
    )
    return "#" + "".join(f"{round(a + (b - a) * amount):02X}" for a, b in channels)


def _ink_on(color: str) -> str:
    if contrast_ratio(color, "#161616") >= 4.5:
        return "#161616"
    return max(("#FFFFFF", "#000000"), key=lambda ink: contrast_ratio(color, ink))


def _palette(palette: PaletteSource) -> dict[str, object]:
    primary = palette["primary"]
    background = palette["background"]
    highlight = palette.get("highlight")
    banner = highlight or primary
    text = _ink_on(background)
    surface = _mix(background, "#FFFFFF", 0.08 if text == "#FFFFFF" else 0.73)
    selection = _mix(background, banner, 0.42 if highlight else 0.14)
    colors = {"primary": primary, "background": background}
    if highlight:
        colors["highlight"] = highlight
    return {
        "id": palette["id"],
        "name": palette["name"],
        "colors": colors,
        "tokens": {
            "primary": primary,
            "on_primary": _ink_on(primary),
            "background": background,
            "surface": surface,
            "text": text,
            "muted": _mix(text, background, 0.23),
            "border": _mix(background, text, 0.16),
            "banner": banner,
            "on_banner": _ink_on(banner),
            "selection": selection,
            "on_selection": _ink_on(selection),
        },
    }


def _font_stack(family: str) -> str:
    return f'"Yleum Module {family}", {_FONTS[family]["fallback"]}'


@lru_cache(maxsize=2)
def appearance_catalog(font_root: str = EDITOR_FONT_ROOT) -> dict[str, object]:
    return {
        "palettes": [_palette(palette) for palette in _SOURCE["palettes"]],
        "typography": [
            {
                **style,
                "heading_stack": _font_stack(style["heading"]),
                "body_stack": _font_stack(style["body"]),
                "heading_scale": style.get("heading_scale", 1.0),
            }
            for style in _SOURCE["typography"]
        ],
        "font_stylesheet": f"{font_root}/{STYLESHEET}",
    }


def compatible_catalog_options(candidate: object) -> dict[str, tuple[str, ...]] | None:
    """Keep installed catalogs editable when new releases only add options."""
    expected = appearance_catalog(APP_FONT_ROOT)
    if not isinstance(candidate, dict) or candidate.keys() != expected.keys():
        return None
    if candidate["font_stylesheet"] != expected["font_stylesheet"]:
        return None
    options: dict[str, tuple[str, ...]] = {}
    for field, section in (("palette_ids", "palettes"), ("typography_ids", "typography")):
        rows = candidate[section]
        if not isinstance(rows, list) or not rows:
            return None
        canonical = {row["id"]: row for row in cast(list[dict[str, object]], expected[section])}
        ids: dict[str, None] = {}
        for row in rows:
            option_id = row.get("id") if isinstance(row, dict) else None
            if (
                not isinstance(option_id, str)
                or option_id in ids
                or row != canonical.get(option_id)
            ):
                return None
            ids[option_id] = None
        options[field] = tuple(ids)
    return options


@lru_cache(maxsize=1)
def packaged_font_assets() -> str:
    return json.dumps(
        {
            "stylesheet": font_stylesheet(APP_FONT_ROOT),
            "licenses": font_licenses(),
            "fonts": {
                filename: base64.b64encode(path.read_bytes()).decode("ascii")
                for filename, path in _FONT_FILES.items()
            },
        },
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ) + "\n"
