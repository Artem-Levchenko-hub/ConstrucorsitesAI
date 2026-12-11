"""The layout plan can arrange existing role views and plain text only."""

import re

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
        sections = set(layout.navigation) | layout.screens.keys()
        if layout.primary is not None:
            sections.add(layout.primary)
        if not sections <= allowed[role]:
            raise ValueError("Можно использовать только разделы, доступные выбранной роли")
        if layout.primary_label is not None and layout.primary is None:
            raise ValueError("Укажите раздел для главной кнопки")
    return design


def read_design(files: dict[str, str]) -> ModuleInterfaceDesign:
    return ModuleInterfaceDesign.model_validate_json(files.get(DESIGN_PATH, "{}"))


def has_design_renderer(files: dict[str, str]) -> bool:
    return DESIGN_PATH in files and all(path in files for path in RENDERER_FILES)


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
    if read_design(installed) == design:
        return {}
    return {DESIGN_PATH: design.model_dump_json(exclude_defaults=True) + "\n"}
