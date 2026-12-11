"""Validate and install presentation plans for existing module actions."""

import hashlib
import re
from pathlib import Path

from yleum_api.schemas.max_module_apps import (
    InterfaceRole,
    InterfaceSection,
    ModuleComposition,
    ModuleInterfaceDesign,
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
# The automatic update only replaces known stock presentation files.
_COMPATIBLE_SOURCES = {
    "src/app/page.tsx": "e85993b12bfac040f1da3089218458d364a680835ded224928c7213b347bcf7d",
    "src/lib/modular/interface.ts": (
        "ab50ff9f3dca740c990ff35bf38776ec6b05a0cfc38dca376daf28bc2c9f821b"
    ),
    "src/lib/modular/forms/respond.tsx": (
        "59c0b4f48336082e9e4b6ab8df77a0926424db9bf84775fbe3b9290d95361f4b"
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
        layout.home_blocks or layout.home_artwork or layout.home_cards
        or any(screen.artwork or screen.form_steps for screen in layout.screens.values())
        for layout in design.roles.values()
    )


def visual_renderer_overlay(
    installed: dict[str, str], composition: ModuleComposition,
) -> dict[str, str] | None:
    paths = {path: "common" for path in (
        "src/app/page.tsx", "src/lib/modular/interface.ts", *_VISUAL_FILES,
    )}
    if "forms" in composition.modules:
        paths["src/lib/modular/forms/respond.tsx"] = "modules/forms"
    changes = {}
    for path, folder in paths.items():
        packaged = (_TEMPLATES / folder / path).read_text(encoding="utf-8")
        current = installed.get(path)
        if current == packaged:
            continue
        if path in _COMPATIBLE_SOURCES:
            if current is None:
                return None
            digest = hashlib.sha256(current.replace("\r\n", "\n").encode()).hexdigest()
            if digest != _COMPATIBLE_SOURCES[path]:
                return None
        elif current is not None:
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
    changes = visual_renderer_overlay(installed, composition) if uses_visual_design(design) else {}
    if changes is None:
        raise ValueError("Сначала обновите редактор экранов через раздел «Модули»")
    if read_design(installed) != design:
        changes[DESIGN_PATH] = design.model_dump_json(exclude_defaults=True) + "\n"
    return changes
