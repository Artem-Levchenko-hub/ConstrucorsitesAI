"""Compile declarative TSX and local CSS to inert, bounded React render data.

The generated file is source for editing, never an import or executable script.
Only the application supplies events, images, data and working controls.
"""
import hashlib
import html
import re
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from tree_sitter import Language, Node, Parser
from tree_sitter_typescript import language_tsx

_TSX = Language(language_tsx())
_ELEMENTS = frozenset(
    "section article header footer div span h1 h2 h3 h4 p strong em b small br".split()
)
_REPEAT = re.compile(r"\brepeat\((?!\s*(?:[1-9]|1[0-2]|auto-(?:fit|fill))\s*,)", re.I)
_BINDINGS = {
    "navigation": {"Go"},
    "home": {"Go", "Action", "Intro", "Artwork", "Sections", "Cards"},
    "screen": {"Go", "Module", "Intro", "Artwork"},
    "item": {"Name", "Photo", "Description", "Price", "Buy"},
}
_SLOTS = set.union(*_BINDINGS.values()) - {"Go"}
_CLASS = re.compile(r"[A-Za-z][a-zA-Z0-9_-]{0,39}")
_HOOK = (
    r"\[data-(?:items|item|categories|category|selected|add|stepper|minus|count|plus|"
    r"go|visual-card|visual-list|visual-primary)\]"
)
_STATE = (
    r":(?:hover|active|focus|focus-visible|disabled|focus-within|first-child|last-child|"
    r"only-child|nth-child\((?:odd|even|[1-9][0-9]?)\))"
)
_TAG = (
    r"div|section|article|header|footer|h[1-4]|p|span|em|b|br|button|a|img|input|textarea|"
    r"select|strong|small|svg|path|ul|ol|li"
)
_TARGET = rf"(?:\.{_CLASS.pattern}|{_HOOK})"
_COMPOUND = re.compile(
    rf"(?:{_TAG}|{_TARGET})(?:{_TARGET}|{_STATE}|:not\((?:{_HOOK}|{_STATE})\)){{0,4}}"
)
CSS_PROPERTIES = frozenset("""
display flex flex-flow flex-shrink flex-grow flex-direction flex-wrap flex-basis
align-items align-self align-content justify-content justify-items justify-self place-items
grid-template-columns grid-template-rows grid-auto-flow grid-column grid-row gap row-gap column-gap
grid-auto-columns grid-auto-rows place-content place-self
width max-width min-width height min-height max-height aspect-ratio object-fit object-position
box-sizing
margin margin-top margin-bottom margin-left margin-right margin-inline margin-block
padding padding-top padding-bottom padding-left padding-right padding-inline padding-block
border border-width border-color border-style border-radius border-bottom border-top border-left
border-right border-bottom-left-radius border-bottom-right-radius border-top-left-radius
border-top-right-radius outline outline-offset box-shadow text-shadow background background-color
background-image background-size background-position background-repeat color font-family font-size
font-weight font-style line-height letter-spacing word-spacing text-align text-transform
text-decoration text-decoration-color text-underline-offset text-wrap overflow-wrap hyphens
vertical-align font-variant-numeric cursor border-inline border-block border-inline-start
border-inline-end border-block-start border-block-end background-origin background-clip
text-decoration-thickness text-decoration-style fill stroke stroke-width stroke-linecap
stroke-linejoin transition transform
""".split())
CSS_FUNCTIONS = frozenset("""
rgb rgba hsl hsla linear-gradient repeating-linear-gradient radial-gradient conic-gradient
min max clamp calc minmax repeat fit-content
""".split())
_CSS_RULE = re.compile(r"\s*([^{}]{1,320})\{([^{}]{1,2500})\}")


class FrontendError(ValueError):
    """A fixed diagnostic safe to give to the designer on its one correction attempt."""


def _local_selector(selector: str) -> bool:
    # The first class belongs to this source. The renderer rewrites every class.
    parts = re.split(r" *[>+~] *| +", selector)
    return selector.startswith(".") and len(parts) <= 6 and all(
        _COMPOUND.fullmatch(part) for part in parts
    )


def _blocks(css: str) -> Iterator[tuple[re.Match[str], list[str]]]:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL).strip()
    offset = 0
    while offset < len(css):
        match = _CSS_RULE.match(css, offset)
        if not match:
            raise FrontendError("CSS: нужны отдельные правила .class { свойство: значение }")
        offset = match.end()
        yield match, [s.strip() for s in match[1].split(",")]


def review_additions(css: str) -> tuple[str, bool]:
    """Keep independent local rules in CSS-only corrections, then recompile the whole file."""
    kept = []
    partial = False
    for match, selectors in _blocks(css):
        if all(map(_local_selector, selectors)):
            kept.append(match[0])
        else:
            partial = True
    if not kept:
        raise FrontendError("CSS: для правок нужны локальные селекторы")
    return ("".join(kept).strip() if partial else css), partial


_TRANSITION = re.compile(
    r"(?:transform|color|background-color|border-color|box-shadow|fill|stroke) +"
    r"(?:[4-9]\d|[12]\d\d|3[0-5]\d|360)ms(?: +(?:linear|ease|ease-in|ease-out|ease-in-out))?"
)
_TRANSFORM = re.compile(
    r"(?:scale\((?:0?\.9\d?|1(?:\.0\d?)?)\)|translate[XY]\(-?[0-6]px\)|rotate\(-?[0-8]deg\))"
)


def _motion(prop: str, value: str, selectors: list[str]) -> bool:
    if prop == "transition":
        parts = value.split(",")
        return len(parts) <= 4 and all(_TRANSITION.fullmatch(item.strip()) for item in parts)
    return bool(_TRANSFORM.fullmatch(value)) and all(
        re.search(r":(?:active|hover|focus)|\[data-selected\]", s) for s in selectors
    )


def _rules(css: str) -> list[dict[str, str]]:
    rules: list[dict[str, str]] = []
    for match, selectors in _blocks(css):
        if len(rules) + len(selectors) > 96:
            raise FrontendError("CSS: сократите число правил до 96")
        if not all(map(_local_selector, selectors)):
            raise FrontendError("CSS: проверьте локальный класс и вложенность селектора")
        lines = []
        for declaration in match[2].split(";"):
            if not declaration.strip():
                continue
            prop, _, raw = declaration.partition(":")
            prop = prop.strip().lower()
            value = raw.strip()
            if prop in {"transition", "transform"}:
                if not _motion(prop, value, selectors):
                    raise FrontendError(
                        "Для transition нужен список свойств с 40–360ms. transform только в "
                        "состоянии: scale(0.90–1.09), translateY/X до 6px или rotate до 8deg"
                    )
                lines.append(f"{prop}:{value}")
                continue
            if (
                prop not in CSS_PROPERTIES
                or not re.fullmatch(r"""[a-zA-Z0-9 .,#%()+*/'"\-]{1,300}""", value)
                or value.count("(") != value.count(")")
                or value.count("(") > 14
                or "/*" in value or "*/" in value
                or any(
                    fn.lower() not in CSS_FUNCTIONS for fn in re.findall(r"([\w-]+)\s*\(", value)
                )
                or _REPEAT.search(value)
                or (prop == "display" and value not in {
                    "flex", "inline-flex", "grid", "inline-grid", "block", "inline", "inline-block",
                })
            ):
                raise FrontendError("CSS: недопустимое свойство или значение, упростите стили")
            lines.append(f"{prop}:{value}")
        if lines:
            rules.extend({"selector": s, "body": ";".join(lines)} for s in selectors)
    if not rules:
        raise FrontendError("Добавьте локальные стили к JSX")
    return rules


def _text(node: Node) -> str:
    return (node.text or b"").decode()


def _root(jsx: str) -> Node:
    tree = Parser(_TSX).parse(jsx.encode()).root_node
    if tree.has_error:
        raise FrontendError("Проверьте синтаксис JSX")
    chain: tuple[str, ...]
    if re.fullmatch(r"export\s+default\s+function\s+[A-Z]\w*\s*\(\s*\)\s*\{.*\}", jsx, re.S):
        chain = ("export_statement", "function_declaration", "statement_block", "return_statement")
    else:
        chain = ("expression_statement",)
    for kind in chain:
        nodes = tree.named_children
        if tree.type == "function_declaration":
            nodes = [n for n in nodes if n.type not in {"identifier", "formal_parameters"}]
        if len(nodes) != 1 or nodes[0].type != kind:
            raise FrontendError("Разрешена одна функция без аргументов с единственным return JSX")
        tree = nodes[0]
    while tree.type in {"expression_statement", "parenthesized_expression", "return_statement"}:
        if len(tree.named_children) != 1:
            raise FrontendError("Нужен один корень JSX")
        tree = tree.named_children[0]
    return tree


def _attributes(node: Node, tag: str) -> dict[str, str]:
    allowed = {"className"}
    if tag == "Go":
        allowed.update(("to", "aria-label"))
    if tag == "Icon":
        allowed.add("d")
    attrs: dict[str, str] = {}
    for attr in node.named_children[1:]:
        if attr.type != "jsx_attribute" or len(attr.named_children) != 2:
            raise FrontendError("Нужны строковые атрибуты JSX")
        name, value = attr.named_children
        key = _text(name)
        if key not in allowed or key in attrs or value.type != "string":
            raise FrontendError("Допустимы className, to и aria-label у Go и d у Icon")
        attrs[key] = html.unescape(_text(value)[1:-1]).strip()
    classes = attrs.get("className", "").split()
    if len(classes) > 6 or not all(_CLASS.fullmatch(c) for c in classes):
        raise FrontendError("Используйте короткие имена классов")
    if tag == "Go" and not _CLASS.fullmatch(attrs.get("to", "")):
        raise FrontendError("Укажите раздел в Go to")
    if "aria-label" in attrs and not 1 <= len(attrs["aria-label"]) <= 100:
        raise FrontendError("Нужна короткая подпись перехода")
    if tag == "Icon" and not re.fullmatch(
        r"[Mm][MmLlHhVvCcSsQqTtAaZz0-9., +\-]{1,899}", attrs.get("d", ""),
    ):
        raise FrontendError("Для Icon нужен SVG-путь в d")
    return attrs


def _compile(jsx: str, css: str) -> dict[str, Any]:
    slots: set[str] = set()
    links: set[str] = set()
    count = 0

    def visit(
        node: Node, depth: int, in_link: bool = False, in_buy: bool = False,
    ) -> dict[str, Any]:
        nonlocal count
        count += 1
        if depth > 12 or count > 128:
            raise FrontendError("Сократите JSX до 128 узлов и 12 уровней")
        if node.type in {"jsx_text", "html_character_reference"}:
            return {"text": html.unescape(_text(node))}
        paired = node.type == "jsx_element"
        if not paired and node.type != "jsx_self_closing_element":
            raise FrontendError("В JSX используйте только разметку и компоненты приложения")
        opening = node.named_children[0] if paired else node
        if not opening.named_children:
            raise FrontendError("Замените фрагмент JSX одним контейнером")
        tag = _text(opening.named_children[0])
        if paired and _text(node.named_children[-1]) != f"</{tag}>":
            raise FrontendError("Закрывающий тег JSX не совпал")
        if tag not in _ELEMENTS | _SLOTS | {"Go", "Icon"}:
            raise FrontendError("Неизвестный тег JSX. Для действий используйте SDK")
        attrs = _attributes(opening, tag)
        nodes = node.named_children[1:-1] if paired else []
        if in_buy and tag not in {"span", "strong", "em", "b", "small", "br", "Icon"}:
            raise FrontendError("Внутри Buy допустимы только текст, строчные элементы и Icon")
        if tag != "Buy" and tag in _SLOTS | {"Icon", "br"} and nodes:
            raise FrontendError("У компонента данных не должно быть дочерних элементов")
        if tag in _SLOTS:
            if tag in slots or (in_link and tag != "Artwork"):
                raise FrontendError("Блоки приложения нельзя повторять или вкладывать в переход")
            slots.add(tag)
        if tag == "Go":
            if in_link or attrs["to"] in links:
                raise FrontendError("Уберите повторный или вложенный переход")
            links.add(attrs["to"])
        children = [
            visit(child, depth + 1, in_link or tag == "Go", in_buy or tag == "Buy")
            for child in nodes
        ]
        if tag in {"p", "h1", "h2", "h3", "h4"} and any(
            child.get("tag") in {"div", "p", "h1", "h2", "h3", "h4", "Module", "Buy"}
            for child in children
        ):
            raise FrontendError("Перенесите блоки из абзацев и заголовков в div")
        if tag == "Go" or (tag == "Buy" and nodes):
            content = _walk(node)
            has_text = any(
                n.type in {"jsx_text", "html_character_reference"}
                and html.unescape(_text(n)).strip()
                for n in content
            )
            has_icon = any(n.type == "identifier" and _text(n) == "Icon" for n in content)
            if not has_text and not (has_icon and (tag == "Buy" or attrs.get("aria-label"))):
                raise FrontendError("Добавьте текст или Icon (для Go с иконкой нужен aria-label)")
        return {"tag": tag, **attrs, "children": children}

    root = visit(_root(jsx), 1)
    if root.get("tag") not in {"div", "section", "header", "footer", "article"}:
        raise FrontendError("Оберните интерфейс в div, section или article")
    return {
        "root": root, "rules": _rules(css), "slots": sorted(slots), "links": sorted(links),
        "scope": hashlib.sha256((jsx + "\0" + css).encode()).hexdigest()[:16],
    }


def _walk(node: Node) -> list[Node]:
    return [node, *(desc for child in node.named_children for desc in _walk(child))]


class FrontendSource(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    jsx: str = Field(min_length=3, max_length=12_000)
    css: str = Field(min_length=3, max_length=12_000)
    compiled: dict[str, Any] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def compile_source(self) -> "FrontendSource":
        # Never accept a supplied render tree, including from a replayed draft.
        self.compiled = _compile(self.jsx, self.css)
        return self

    def check(self, kind: Literal["home", "screen", "item", "navigation"]) -> None:
        tags = set(self.compiled["slots"])
        links = self.compiled["links"]
        if not tags <= _BINDINGS[kind] or (kind == "item" and links):
            raise FrontendError("Эти компоненты недоступны в данном разделе")
        if kind == "navigation" and (not {"home", "more"} <= set(links) or len(links) > 5):
            raise FrontendError("Панели нужны Go to='home', Go to='more' и до трёх разделов")
        if kind == "screen" and "Module" not in tags:
            raise FrontendError("Сохраните на экране рабочий блок <Module/>")
        if kind == "home" and not links and "Action" not in tags:
            raise FrontendError("На главной нужен Go или Action")
        if kind == "item" and not {"Name", "Price", "Buy"} <= tags:
            raise FrontendError("В карточке товара нужны Name, Price и Buy")
