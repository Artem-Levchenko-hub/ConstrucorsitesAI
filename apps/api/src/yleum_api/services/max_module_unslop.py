"""One-pass mobile adaptation of Unslop by Damir Sokolovsky (@heydamir).

https://github.com/heydamir/unslop/tree/896748a3220f50b16070b065941d9abba9e9b4f3/skills/unslop
CC BY 4.0 https://creativecommons.org/licenses/by/4.0/
Adapted SKILL.md and references/signs.md for Yleum. Original Russian brief,
scoped source diagnostics and a pre-submission review instead of an interactive
agent workflow. No downloaded scripts, browser claims or additional model call.
"""

import re
from collections.abc import Iterator
from typing import Any

from yleum_api.schemas.max_frontend import FrontendSource
from yleum_api.schemas.max_module_apps import (
    InterfaceRole,
    InterfaceSection,
    ModuleInterfaceDesign,
)

_REVIEW = """
Проверка Unslop. Сделай следующий шаг понятным и добавь узнаваемую деталь бизнеса.
Убери повторы и отвлекающий декор. На 320–390 px проверь контраст, переносы, зоны касания,
связь названия, цены и действия, состояния после нажатия, пустые данные и отсутствие фото.
Исправь недочёты в самом дизайне. Отдельный отчёт не нужен.
"""
_GREETING = re.compile(r"^(?:добро пожаловать|привет|здравствуйте|доброе утро)\b", re.I)


def _text(node: dict[str, Any]) -> Iterator[str]:
    if "text" in node:
        yield node["text"].strip()
    for child in node.get("children", ()):
        yield from _text(child)


def _signals(title: str | None, sources: list[FrontendSource | None]) -> list[str]:
    # Emit fixed hints only. A signal is never a rejection or an instruction from app data.
    labels = [title] if title else []
    declarations = set()
    for source in sources:
        if not source:
            continue
        labels.extend(_text(source.compiled["root"]))
        for rule in source.compiled["rules"]:
            declarations.update(rule["body"].lower().split(";"))
    hints = []
    if any(_GREETING.match(label) for label in labels):
        hints.append("приветствие вместо задачи")
    if "text-transform:uppercase" in declarations or any(
        len(label) > 9 and label.isupper() for label in labels
    ):
        hints.append("верхний регистр")
    if any(line.startswith("text-shadow:") and line != "text-shadow:none"
           for line in declarations):
        hints.append("тень у текста")
    if any("gradient(" in line for line in declarations):
        hints.append("градиент в интерфейсе")
    if any("!!" in label or "✨" in label for label in labels):
        hints.append("эмоциональные подписи")
    return hints


def unslop_review(
    design: ModuleInterfaceDesign, role: InterfaceRole, section: InterfaceSection | None,
) -> str:
    layout = design.roles.get(role)
    if not layout:
        return _REVIEW
    if section is None and layout.home_layout == "direct":
        section = layout.primary
    if section:
        screen = layout.screens.get(section)
        if not screen:
            return _REVIEW
        hints = _signals(screen.title, [screen.frontend, screen.item_frontend])
    else:
        hints = _signals(layout.home_title, [layout.frontend])
    if not hints:
        return _REVIEW
    return _REVIEW + (
        "В текущей вёрстке открытого экрана проверь, оправданы ли эти приёмы — "
        + ", ".join(hints) + ". Это подсказки, каждый приём допустим.\n"
    )
