"""Validate and install presentation plans for existing module actions."""

import hashlib
import re
from collections.abc import Callable
from pathlib import Path

from yleum_api.schemas.max_module_apps import (
    InterfaceRole,
    InterfaceSection,
    ModuleComposition,
    ModuleInterfaceDesign,
    ModuleInterfaceIdeas,
)

DESIGN_PATH = "src/lib/modular/interface.json"
RENDERER_FILES = (
    "src/app/page.tsx",
    "src/app/module-app.module.css",
    "src/lib/modular/interface.ts",
    "src/lib/modular/views.tsx",
)
_TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "max-modular" / "v1"
_VISUAL_FILES = (
    "src/lib/modular/interface-visual.tsx",
    "src/lib/modular/interface-visual.module.css",
    "src/lib/modular/form-design-context.tsx",
)
_FORM_VIEW = "src/lib/modular/forms/respond.tsx"
INTERFACE_FILES = frozenset((DESIGN_PATH, *RENDERER_FILES, *_VISUAL_FILES, _FORM_VIEW))
# The automatic update only replaces known stock presentation files.
_COMPATIBLE_SOURCES = {
    "src/app/page.tsx": (
        "e85993b12bfac040f1da3089218458d364a680835ded224928c7213b347bcf7d",
        "216d100d612adac8c29dc7cc5d23613b1637339fa9fde5584b21c9cbf7297306",
        "58a3e89e40550a885b21ba8c70406a9b97fcaf3d19031f119547c07f4a6babce",
        "dfc65644e9de9bdb463cce503d737cf1bf825a338c5ad58af3a354ae421da963",
    ),
    "src/lib/modular/interface.ts": (
        "ab50ff9f3dca740c990ff35bf38776ec6b05a0cfc38dca376daf28bc2c9f821b",
        "2fdf7d59492dcdb36611fc462886f2e1f462164b528dcbcf9d21b00dfc7afb97",
        "a3a969ffe55ca29ce701b51641bc93c3e4e6ba98eb5927b00ef106d24562f8e5",
    ),
    "src/lib/modular/forms/respond.tsx": (
        "59c0b4f48336082e9e4b6ab8df77a0926424db9bf84775fbe3b9290d95361f4b",
    ),
    "src/lib/modular/interface-visual.tsx": (
        "6d06826f67415b35a2a76c26a05e3f127fea02f1d11ef5b8f3ce3f39b9b47b7f",
        "b0fd59f400032d79e146e1aba6553c39ba1004d2486a347e555cd5a684bd1c5c",
    ),
    "src/lib/modular/interface-visual.module.css": (
        "9940bb73a112a45e3b3f57b76516a55df54d0864a9dbd17ee26a633017818521",
        "84ea5bf64d95693d4850dd61c02fdfdbef6d54e06350448daa8ab592ae46ac15",
    ),
}
_JSON_CODE_BLOCK = re.compile(
    r"(?P<fence>```|~~~)[ \t]*(?:json)?[ \t]*\r?\n(?P<body>.*?)\r?\n[ \t]*(?P=fence)",
    re.IGNORECASE | re.DOTALL,
)


def available_sections(
    composition: ModuleComposition,
) -> dict[InterfaceRole, set[InterfaceSection]]:
    customer: set[InterfaceSection] = set(composition.modules)
    work = customer - {"cart"} if "orders" in customer else customer.copy()
    return {"customer": customer, "staff": work, "admin": work | {"team"}}


def validate_design(
    design: ModuleInterfaceDesign, composition: ModuleComposition,
) -> ModuleInterfaceDesign:
    allowed = available_sections(composition)
    for role, layout in design.roles.items():
        card_sections = [card.section for card in layout.home_cards or []]
        if len(set(card_sections)) != len(card_sections):
            raise ValueError("Каждый раздел можно указать в карточках только один раз")
        sections = set(layout.navigation) | layout.screens.keys() | set(card_sections)
        if layout.primary is not None:
            sections.add(layout.primary)
        if not sections <= allowed[role]:
            raise ValueError("Можно использовать только разделы, доступные выбранной роли")
        if layout.primary_label is not None and layout.primary is None:
            raise ValueError("Укажите раздел для главной кнопки")
        if any(
            screen.form_steps and (role != "customer" or section not in {"forms", "calculator"})
            for section, screen in layout.screens.items()
        ):
            raise ValueError("Шаги доступны только в анкете и расчёте цены для клиента")
    return design


def read_design(files: dict[str, str]) -> ModuleInterfaceDesign:
    return ModuleInterfaceDesign.model_validate_json(files.get(DESIGN_PATH, "{}"))


def has_design_renderer(files: dict[str, str]) -> bool:
    return DESIGN_PATH in files and all(path in files for path in RENDERER_FILES)


def uses_visual_design(design: ModuleInterfaceDesign) -> bool:
    return any(
        layout.visual_style or layout.home_blocks or layout.home_artwork or layout.home_cards
        or layout.primary_art
        or any(screen.artwork or screen.form_steps for screen in layout.screens.values())
        for layout in design.roles.values()
    )


def introduces_form_steps(current: ModuleInterfaceDesign, proposed: ModuleInterfaceDesign) -> bool:
    for role, layout in proposed.roles.items():
        existing = current.roles.get(role)
        for section, screen in layout.screens.items():
            before = existing.screens.get(section) if existing else None
            if screen.form_steps and (before is None or before.form_steps != screen.form_steps):
                return True
    return False


def visual_renderer_overlay(
    installed: dict[str, str], *, with_form_steps: bool = False,
) -> dict[str, str] | None:
    paths = {path: "common" for path in (
        "src/app/page.tsx", "src/lib/modular/interface.ts", *_VISUAL_FILES,
    )}
    if with_form_steps:
        paths[_FORM_VIEW] = "modules/forms"
    changes = {}
    for path, folder in paths.items():
        packaged = (_TEMPLATES / folder / path).read_text(encoding="utf-8")
        current = installed.get(path)
        if current == packaged:
            continue
        if current is None:
            if path not in _VISUAL_FILES:
                return None
        elif hashlib.sha256(current.replace("\r\n", "\n").encode()).hexdigest() not in (
            _COMPATIBLE_SOURCES.get(path, ())
        ):
            return None
        changes[path] = packaged
    return changes


def design_json_text(answer: str) -> str:
    """Unwrap a single fenced response without accepting surrounding prose."""
    answer = answer.strip()
    block = _JSON_CODE_BLOCK.fullmatch(answer)
    return block["body"] if block else answer


def parse_design_suggestion(answer: str) -> ModuleInterfaceDesign:
    return ModuleInterfaceDesign.model_validate_json(design_json_text(answer))


def parse_design_ideas(
    answer: str, resolve: Callable[[ModuleInterfaceDesign], ModuleInterfaceDesign],
) -> ModuleInterfaceIdeas:
    """Resolve both patches against the same snapshot before consuming the edit."""
    result = ModuleInterfaceIdeas.model_validate_json(design_json_text(answer))
    for idea in result.choices:
        idea.design = resolve(idea.design)
    left, right = result.choices
    if left.design == right.design or left.title.casefold() == right.title.casefold():
        raise ValueError("Нужны два разных варианта оформления")
    return result


def apply_design_patch(
    current: ModuleInterfaceDesign,
    patch: ModuleInterfaceDesign,
    composition: ModuleComposition,
) -> ModuleInterfaceDesign:
    roles = current.model_dump(mode="json", exclude_defaults=True).get("roles", {})
    for role, edits in patch.model_dump(mode="json", exclude_unset=True).get("roles", {}).items():
        existing = roles.get(role, {})
        screens = existing.get("screens", {}).copy()
        for section, settings in edits.pop("screens", {}).items():
            screens[section] = screens.get(section, {}) | settings
        roles[role] = existing | edits | {"screens": screens}
    merged = ModuleInterfaceDesign.model_validate({"roles": roles})
    for role in merged.roles.values():
        role.screens = {
            section: screen for section, screen in role.screens.items()
            if screen.model_dump(exclude_defaults=True)
        }
    return validate_design(ModuleInterfaceDesign(roles={
        role: settings for role, settings in merged.roles.items()
        if settings.model_dump(exclude_defaults=True)
    }), composition)


def design_overlay(
    installed: dict[str, str],
    design: ModuleInterfaceDesign,
    composition: ModuleComposition,
) -> dict[str, str]:
    validate_design(design, composition)
    if not has_design_renderer(installed):
        raise ValueError("Сначала обновите установленные модули приложения")
    current = read_design(installed)
    with_form_steps = "forms" in composition.modules and introduces_form_steps(current, design)
    changes = (
        visual_renderer_overlay(installed, with_form_steps=with_form_steps)
        if uses_visual_design(design) else {}
    )
    if changes is None:
        raise ValueError("Сначала обновите редактор экранов через раздел «Модули»")
    if current != design:
        changes[DESIGN_PATH] = design.model_dump_json(exclude_defaults=True) + "\n"
    return changes
