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
Проверка Unslop перед выдачей. Проверь каждую идею отдельно и исправь недочёты в самом ответе.
Сохрани формат JSON. Не выводи отдельный отчёт и не добавляй служебный текст на экран.

1. Для кого этот экран и какое действие здесь главное? Подставь название чужого бизнеса.
Если всё по-прежнему подходит, уточни композицию, текст или одну узнаваемую деталь,
связанную с реальной услугой, товаром или процессом. Сохрани заданный владельцем характер.
2. Проследи путь взгляда до действия. Отступами свяжи цену с товаром, подпись с полем,
результат с действием. Сверь выравнивание, читаемость и размеры зон касания на узком экране.
Проверь длинные подписи, карточку без фото, состояние после нажатия и отсутствие данных.
3. Оцени, что отвлекает. Убери лишние рамки, повтор заголовка из шапки, одинаковые плашки,
бессмысленные значки, свечение и конкурирующие акценты там, где они мешают. Проверь единый
ритм шрифтов и иконок. Если приём выражает бренд или нужен по запросу, сохрани его.
4. На кнопке назови результат нажатия. Замени общие приветствия полезной фразой.
Не выдумывай скидки, сроки, адреса и обещания. Сохрани работающие элементы и права каждой роли.
Сильное решение меняй только в рамках запроса. Цвета, шрифты и геометрию выбирай сам.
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
