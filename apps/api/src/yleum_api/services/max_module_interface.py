"""Validate and install presentation plans for existing module actions."""

import hashlib
import json
import re
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

from yleum_api.schemas.max_module_apps import (
    InterfaceRole,
    InterfaceSection,
    LinkElement,
    ModuleComposition,
    ModuleInterfaceDesign,
    ModuleInterfaceIdeas,
    ModuleScreenDesign,
)
from yleum_api.services.max_project_kit import _template_file

DESIGN_PATH = "src/lib/modular/interface.json"
_INTERFACE_SCHEMA = "src/lib/modular/interface.ts"
RENDERER_FILES = (
    "src/app/page.tsx",
    "src/app/module-app.module.css",
    _INTERFACE_SCHEMA,
    "src/lib/modular/views.tsx",
)
_TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "max-modular" / "v1"
LAYOUT_FILES = (
    "src/lib/modular/frontend-dock.tsx",
    "src/lib/modular/react-frontend.tsx",
    "src/lib/modular/json-layout.tsx",
    "src/lib/modular/json-layout.module.css",
)
_VISUAL_FILES = (
    *LAYOUT_FILES,
    "src/lib/modular/interface-visual.tsx",
    "src/lib/modular/interface-image.tsx",
    "src/lib/modular/interface-visual.module.css",
    "src/lib/modular/form-design-context.tsx",
)
_CATALOG_VIEW = "src/lib/modular/catalog/view.tsx"
_CART_VIEW = "src/lib/modular/cart/view.tsx"
_FORM_VIEW = "src/lib/modular/forms/respond.tsx"
_FORM_LAYOUT_FIELDS = ("form_steps", "form_blocks", "field_order")
_APP_STYLE = "src/app/module-app.module.css"
INTERFACE_FILES = frozenset((
    DESIGN_PATH, *RENDERER_FILES, *_VISUAL_FILES, _FORM_VIEW, _CATALOG_VIEW, _CART_VIEW,
    "package.json", "pnpm-lock.yaml",
))
_PRE_RENDER_LOCK = "e7a2deb624ecbd7f77827591f444cd2e3c41394ba3d29617ce1aaa67279ef5bb"
_PRE_EXTENDED_HOME_COPY = "594547535e367d1714352af87b37f3a28365359b6fd54f15e8794a48af13d672"
_PRE_FRONTEND_CATALOG = "d4598630126d575f262cd63ae4eb6819ba259fdad2f4bc3ab59739d742659b3b"
_PRE_CATALOG_ACTION = "c6ffc6891837c8f32a38e6aaa6bb2583a085fef459f6aadab4ea52d14d4b5564"
# The automatic update only replaces known stock presentation files.
_STOCK_SHOP_VIEWS = {
    _CATALOG_VIEW: (
        _PRE_FRONTEND_CATALOG,
        "0163895813ec2cbe188e8281d4ef2f4a489d7d342af64828248ea55350c28dc8",
    ),
    _CART_VIEW: ("9d33bbe2d1059ee6080e832bb7ed24551baf1acbc5bb489d918375b58dd57953",),
}
_COMPATIBLE_SOURCES = {
    "src/lib/modular/react-frontend.tsx": (
        "5054723c13e694fca1110974649089c55b1bd302229595eb793c38da548c9f08",
        "e75a2a3679955a19380d44177e50a938d6e0da8824c77390852d36b42ef715af",
        "43fa9b46475ec84a683ef4645950a40288cefb794b412dd3c00de8a6be628a63",
    ),
    "src/lib/modular/json-layout.tsx": (
        "df81a4071d65543722bc620c739e0226d0ace25361981e8f2c67040de8d98cec",
        "66bad5da894a3663ee739080451c85a0a6c95f36fe85123f888f4e515cda6704",
        "0ce55fd397f589ba2bacba2ac14cef899f0cb119a3468234cb186c4da6d73d97",
        "80dac727e0c3639020ede66145c9383702dde1c869e6f31ea0ea148cd7e5db09",
    ),
    "src/lib/modular/json-layout.module.css": (
        "0bb769930acd91aa274ad333dcec9fb8bd127ff709c2bb84867a9d60cfe11c17",
        "746c63f0fbd7a03ddf06809a3ac5dd1ec8d0221c28f31999361c43707fe2d4bf",
        "8751bb2b46aa45d08f6b66ce9e19ba6a960f13a9b5fb2866e1dedec40c04592c",
        "cb130a25232b58795c949ed5e6eee90f3e60c3731b7db9df2084a2affc429a24",
    ),
    _APP_STYLE: (
        "6c0001d3382f810e3e13504bfaaeedf5c51e06013a54edf7d4348402aa99f890",
        "9fdd2c168555b269bbfbaa8cd76c02eb286f085967b174f6f854fb655ceedc6d",
        "ef800d79546996cf6f09aae359c1a6ca8f16016200d5803b1bab1770b0669df3",
        "2bf9eb98983ebfb45363d9cce0a2d6d63e923ca0b504e95051bcf3f9abea3e46",
    ),
    "src/app/page.tsx": (
        "2f3e9521514abb1a673a9dc923b7612b503468069a3be759815055fd7a995c84",
        "687ca27bb3ead462a5d7fe1964b1acfbf06e13ef0336fa861bf8885d3fc87bf8",
        "775b34975f7340d0d1bfb1f14ec6f9e4a2437b3a86e36308afa2a017294fbfd0",
        "386f7d147f9299cdd56b2857d9bbbe48808c38f91957ecdeec9e8ee7f71498f1",
        "326cf83cc6b6e4be755adc7f3764be575ec088dab1fd3fb2fad58e5196a009ee",
        "37a07b0a760e7751a4f08a285c85dad0d63203c66c3647c051f52af2be1c2979",
        "eea2bbb5f97486e453d6cafa1d9013673271fd64f3dd2a6930bcca53ca4e575c",
        "7844594a414f1fe114bfa0ded95896fe5d74f1ec80183ca205a1dc016c20de92",
        "d53b0e8ab4fed6013570a091c9741808612448abc9a5ec68d36d9a81c8d57a71",
        "b4a18b6336f7ea745359b90cc873a6d90789e5803c1cf4d35b2364f5756e0ced",
        "20e94389312493b924c6375f82b775a3776753609aaeb27bc2c625d5248f4584",
        "72c7b5ea729c50a78655d178f228d634f0a1b4ad91e1da4ae236f8c3035ff55f",
        "e85993b12bfac040f1da3089218458d364a680835ded224928c7213b347bcf7d",
        "216d100d612adac8c29dc7cc5d23613b1637339fa9fde5584b21c9cbf7297306",
        "58a3e89e40550a885b21ba8c70406a9b97fcaf3d19031f119547c07f4a6babce",
        "dfc65644e9de9bdb463cce503d737cf1bf825a338c5ad58af3a354ae421da963",
        "e3ca8b677330b871430365faa5509d0db0fa3864ec4fc9f20464fd4373240242",
    ),
    _INTERFACE_SCHEMA: (
        "c5e98c0f8a9f5d7470149bb98d78e7215640acb13248fcd2ccbfbf21c2edf97a",
        "ec0826f114efc8e32f36cb2561f3c1785cf4992fd16b0fcfc29c09eea3e8f892",
        "62343e751b04663b8b7a124e099db6424ee9ca53cdc12ddbb3cbc2ef92addd45",
        "b030fb5b2bc561982133a57b3551143304ff35df0234960254c1253435e39065",
        "adbf8157c1c017ef9e7417441cee5c9c515b50e77877c09efe45870ca9f10c92",
        "5d1a70145b71f9066d92ed959b233a5f1d0eaabe542ce6aba57e11945aba94b7",
        "fa4cd8d9caff78d1b32799df1117b816ad8d614857d40b601f7955eef8054c43",
        "8f47980ff5d3c4c2708aaeb4e23c02d3f95755827bc7970a12970287f9f7491f",
        "59b5fa89e67d6c0e75bdb8c7c4e7d3e0f6b300bb6e6a0cfeec4c8978359ff486",
        "88e826e82ae9aacb873eb8a2a456113d39aa86f499482f6e27f68f00340bee0a",
        "ab50ff9f3dca740c990ff35bf38776ec6b05a0cfc38dca376daf28bc2c9f821b",
        "2fdf7d59492dcdb36611fc462886f2e1f462164b528dcbcf9d21b00dfc7afb97",
        "a3a969ffe55ca29ce701b51641bc93c3e4e6ba98eb5927b00ef106d24562f8e5",
        "5e4b316591cfa529c05261110088ae4a2c3cf39e7c47244321120b56a29153df",
        _PRE_EXTENDED_HOME_COPY,
        _PRE_CATALOG_ACTION,
    ),
    "src/lib/modular/form-design-context.tsx": (
        "67df8ffa028c6e3c173c3135b8af54d74a07fce5659f9eb9c02d62f6b5bf2167",
    ),
    "src/lib/modular/forms/respond.tsx": (
        "1167a7ae6f09c890a225288821ac8447efcf0157217b3bad37e964f1a19e23a4",
        "0bf95e49616cbf03f96e490c960556558f8f0e5bca5a32d36617eeaae3c7b673",
        "59c0b4f48336082e9e4b6ab8df77a0926424db9bf84775fbe3b9290d95361f4b",
        "9f253d45eea31187f7d42b554236866a1a8af9340f95d97e13c93d4904e0ec9d",
    ),
    "src/lib/modular/interface-visual.tsx": (
        "ca68791c3a1574a18e8b179384b5328e0fedb5879cf463e9800319c0cc4d5223",
        "67ba3dbf08bbf59fa7f9ddebf455e0febd30d94b4167584c35a3376c3895e90a",
        "e44a5db2c1b3d1b3aaddbc049f032e8637d504878cd061c698a68a4cc754edbc",
        "942015fd7a8a027b1be9faeb41dccd44d7f5ca88b7aa0858b86361a65864c747",
        "d7ca275c89a31242fce7fc9163116252694ba7c256cf836c9a270f7e0cd3013f",
        "1496f69c63558e281854a56cd2f06661b4ede965fe24ade5e237ab3b035b23b6",
        "14c914e57f3b873b8e5243bc8c2e804a3d687c10141cc45e68a35692793b79f5",
        "e070c8c4c4312d1cc06d1442f44871c17b9a60f604f431690083ed53f2c2092a",
        "d73bff935c09b6cb6981b75bd718d8fc1b2c1dbd09377f4d378a7df7ba54d37d",
        "e2ed09059731a3872562f02f3b7c62cf27d246d3bef29cae24dfd4cc1e40ff6e",
        "da25de40f97c4dca5487f105946fb4287c9887444c344099a7e798f0e24bd01f",
        "64c2c61e9e22e947d73668b50576f7a4bc6b82ccc9705655e9e2ece052d9c769",
        "6d06826f67415b35a2a76c26a05e3f127fea02f1d11ef5b8f3ce3f39b9b47b7f",
        "b0fd59f400032d79e146e1aba6553c39ba1004d2486a347e555cd5a684bd1c5c",
        "22651029a892e90f42fa6367357cb82d549242aaa5d69a7b7514b20e91699a3d",
    ),
    "src/lib/modular/interface-visual.module.css": (
        "38432edeab78f9b00df861a2b91135bd940e4694487050172da2aa60a5c5cbcd",
        "025fc81b38eb8a44975ac28c150bf8a2d5a74d08d6df725937ba234787a3a4be",
        "d8d767baace34dc59796fc8d686fcfd923d2da018156e7bc2c17c2852077c773",
        "2d78d9428644a4dcb21334d0336cdb980e1be588740ed442081135d83fcfcf5b",
        "4d5126d0c0970cabb6cc2b64ae53a02d9526bf549d256fa16c4eac3cfd9e3a46",
        "a05e59f3a962526b2e7dd3b1851811a7e687b11ee29d4b3e80c068a03beffe5e",
        "46d78afa62515f6e9f0c30fa63c3a868dc27233498a09fad41031364fa4f17b7",
        "efe54141bdba28674f2da805f58cd8791f9772c68e3a0cf3422238c868a4d44d",
        "9f355311eda05c3f7e6476aaee6bc44577f057c00adf3f7d2d2918e3b4aa58bf",
        "f28b29871b7561043a010e89c48ab2de62b9e2e5fa595a1a27b000b6a7bc5e0a",
        "7032a2b5a6f7c3d1f8a392d841dda9d97f70d6ad4b04d062e2dab1268f9f071b",
        "9940bb73a112a45e3b3f57b76516a55df54d0864a9dbd17ee26a633017818521",
        "84ea5bf64d95693d4850dd61c02fdfdbef6d54e06350448daa8ab592ae46ac15",
        "3018d65b6255eaed4cc32d51d542034010b4e127cb2b2ee45d5915ed6fe3e1dd",
        "ba312344fcdb6b61184f7ea43747e083dc411ddf870b8e8fc161a8e5b3d5e424",
        "3b4dc6c1b9e85ca4ea18ae07b02ada55b4ebb9c54950a29d375a865fb32bb78a",
    ),
}
_JSON_CODE_BLOCK = re.compile(
    r"(?P<fence>```|~~~)[ \t]*(?:json)?[ \t]*\r?\n(?P<body>.*?)\r?\n[ \t]*(?P=fence)",
    re.IGNORECASE | re.DOTALL,
)

# Describe the actual installed screens without sharing customer records with the model.
MODULE_PRESENTATION: dict[InterfaceSection, str] = {
    "catalog": "Товары или услуги, фото, варианты, цена, наличие, поиск",
    "cart": "Позиции, количество, сумма и оформление заказа",
    "orders": "Заказы клиента, статусы и выдача сотрудником",
    "booking": "Услуга, выбор времени, запись и рабочее расписание",
    "payments": "Сумма, способ оплаты и состояние платежа",
    "analytics": "Личная активность клиента, показатели и отчёты команды",
    "assistant": "Чат с помощником, история и ввод сообщения",
    "forms": "Вопросы, условные поля, сохранение ответов",
    "calculator": "Расчёт по анкете, тарифы, доплаты и итог",
    "requests": "Отправка заявки и изменение её статуса сотрудниками",
    "documents": "Личные документы клиента и скачивание PDF",
    "resources": "Бронирование ресурса, даты и наличие",
    "ai_tasks": "Задание ИИ по анкете и личный результат",
    "reminders": "Подписка на напоминания MAX и настройки отправки",
    "team": "Доступы к приложению, сотрудники и клиенты",
}


def available_sections(
    composition: ModuleComposition,
) -> dict[InterfaceRole, set[InterfaceSection]]:
    customer: set[InterfaceSection] = set(composition.modules)
    work = customer - {"cart"} if "orders" in customer else customer.copy()
    return {"customer": customer, "staff": work, "admin": work | {"team"}}


def _has_form_layout(screen: ModuleScreenDesign) -> bool:
    return any(getattr(screen, field) is not None for field in _FORM_LAYOUT_FIELDS)


def validate_design(
    design: ModuleInterfaceDesign, composition: ModuleComposition,
) -> ModuleInterfaceDesign:
    allowed = available_sections(composition)
    for role, layout in design.roles.items():
        card_sections = [card.section for card in layout.home_cards or []]
        if len(set(card_sections)) != len(card_sections):
            raise ValueError("Каждый раздел можно указать в карточках только один раз")
        if layout.navigation_frontend:
            destinations = set(layout.navigation_frontend.compiled["links"]) - {"home", "more"}
            if not destinations <= allowed[role]:
                raise ValueError("Панель ведёт в недоступный раздел")
        sections = set(layout.navigation) | layout.screens.keys() | set(card_sections)
        for section, screen in layout.screens.items():
            if screen.item_frontend and (role != "customer" or section != "catalog"):
                raise ValueError("Своя карточка товара доступна только в каталоге клиента")
        for area in (layout, *layout.screens.values()):
            if area.frontend and not set(area.frontend.compiled["links"]) <= allowed[role]:
                raise ValueError("Переход JSX ведёт в недоступный раздел")
            if area.spec:
                sections.update(
                    node.props.section for node in area.spec.elements.values()
                    if isinstance(node, LinkElement)
                )
        if layout.primary is not None:
            sections.add(layout.primary)
        if not sections <= allowed[role]:
            raise ValueError("Можно использовать только разделы, доступные выбранной роли")
        if layout.home_layout == "direct" and (role != "customer" or not layout.primary):
            raise ValueError("Для прямого входа выберите доступный клиенту раздел в primary")
        if layout.primary_label is not None and layout.primary is None:
            raise ValueError("Укажите раздел для главной кнопки")
        if any(
            _has_form_layout(screen)
            and (role != "customer" or section not in {"forms", "calculator"})
            for section, screen in layout.screens.items()
        ):
            raise ValueError(
                "Шаги и порядок полей доступны только в анкете и расчёте цены для клиента",
            )
    return design


def read_design(files: dict[str, str]) -> ModuleInterfaceDesign:
    return ModuleInterfaceDesign.model_validate_json(files.get(DESIGN_PATH, "{}"))


def has_design_renderer(files: dict[str, str]) -> bool:
    return DESIGN_PATH in files and all(path in files for path in RENDERER_FILES)


def frontend_sources(design: ModuleInterfaceDesign) -> dict[str, str]:
    """Index visible components without comparing untrusted compiled payloads."""
    result = {}
    for role, layout in design.roles.items():
        if layout.navigation_frontend:
            result[f"{role}/navigation"] = layout.navigation_frontend.compiled["scope"]
        if layout.frontend and layout.home_layout != "direct":
            result[f"{role}/home"] = layout.frontend.compiled["scope"]
        for section, screen in layout.screens.items():
            if screen.frontend:
                result[f"{role}/{section}"] = screen.frontend.compiled["scope"]
            if screen.item_frontend:
                result[f"{role}/{section}/item"] = screen.item_frontend.compiled["scope"]
    return result


def supports_frontend(files: dict[str, str]) -> bool:
    return visual_renderer_overlay(files, with_catalog=_CATALOG_VIEW in files) is not None


def uses_visual_design(design: ModuleInterfaceDesign) -> bool:
    return any(
        layout.home_layout == "direct" or layout.navigation_position != "bottom"
        or layout.navigation_frontend or layout.frontend or layout.direction
        or layout.components or layout.spec
        or layout.visual_style or layout.home_blocks
        or layout.home_artwork or layout.home_cards or layout.primary_art
        or any(
            screen.nav_label or screen.frontend or screen.item_frontend or screen.direction
            or screen.components or screen.artwork or screen.spec
            or screen.screen_blocks is not None or _has_form_layout(screen)
            for screen in layout.screens.values()
        )
        for layout in design.roles.values()
    )


def introduces_form_layout(current: ModuleInterfaceDesign, proposed: ModuleInterfaceDesign) -> bool:
    for role, layout in proposed.roles.items():
        existing = current.roles.get(role)
        for section, screen in layout.screens.items():
            before = existing.screens.get(section) if existing else None
            for field in _FORM_LAYOUT_FIELDS:
                value = getattr(screen, field)
                if value is not None and value != getattr(before, field, None):
                    return True
    return False


def _source_digest(source: str) -> str:
    return hashlib.sha256(source.replace("\r\n", "\n").encode()).hexdigest()


def _approved_source(path: str, current: str) -> bool:
    return _source_digest(current) in _COMPATIBLE_SOURCES.get(path, ())


def has_custom_module_styles(files: dict[str, str]) -> bool:
    current = files.get(_APP_STYLE)
    if current is None or _approved_source(_APP_STYLE, current):
        return False
    return current != (_TEMPLATES / "common" / _APP_STYLE).read_text(encoding="utf-8")


def renderer_dependencies(installed: dict[str, str]) -> dict[str, str]:
    """Upgrade the original portable lock and manifest together, keeping project scripts."""
    lock = installed.get("pnpm-lock.yaml", "").replace("\r\n", "\n")
    manifest = json.loads(installed.get("package.json", "{}"))
    package = "@json-render/react"
    if not isinstance(manifest, dict):
        raise ValueError("Проверьте package.json приложения")
    starter = json.loads(_template_file("package.json"))
    dependencies = manifest.get("dependencies", {})
    if (
        isinstance(dependencies, dict)
        and dependencies.get(package) == starter["dependencies"][package]
        and dependencies.get("zod4") == starter["dependencies"]["zod4"]
        and f"'{package}':\n        specifier: {dependencies[package]}\n" in lock
        and f"      zod4:\n        specifier: {dependencies['zod4']}\n" in lock
    ):
        return {}
    if hashlib.sha256(lock.encode()).hexdigest() != _PRE_RENDER_LOCK:
        raise ValueError("Зависимости приложения изменены. Проверьте установку json-render.")
    original = starter["dependencies"].copy()
    original.pop(package)
    original.pop("zod4")
    if (
        dependencies != original
        or manifest.get("devDependencies") != starter["devDependencies"]
        or manifest.get("pnpm") != {"overrides": starter["pnpm"]["overrides"]}
    ):
        raise ValueError("Не удалось согласовать зависимости приложения с json-render")
    manifest["dependencies"] = starter["dependencies"]
    manifest["pnpm"] = starter["pnpm"]
    return {
        "package.json": json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        "pnpm-lock.yaml": _template_file("pnpm-lock.yaml"),
    }


def visual_renderer_overlay(
    installed: dict[str, str], *, with_form_layout: bool = False, with_direction: bool = False,
    with_catalog: bool = False,
) -> dict[str, str] | None:
    paths = {path: "common" for path in (
        "src/app/page.tsx", _INTERFACE_SCHEMA, *_VISUAL_FILES,
    )}
    if with_catalog:
        paths[_CATALOG_VIEW] = "modules/catalog"
        if _CART_VIEW in installed:
            paths[_CART_VIEW] = "modules/cart"
    if with_form_layout:
        paths[_FORM_VIEW] = "modules/forms"
    if with_direction:
        paths[_APP_STYLE] = "common"
    try:
        changes = renderer_dependencies(installed)
    except ValueError:
        return None
    for path, folder in paths.items():
        packaged = (_TEMPLATES / folder / path).read_text(encoding="utf-8")
        current = installed.get(path)
        if current == packaged:
            continue
        if current is None:
            if path not in _VISUAL_FILES:
                return None
        elif path in _STOCK_SHOP_VIEWS:
            if _source_digest(current) not in _STOCK_SHOP_VIEWS[path]:
                return None
        elif not _approved_source(path, current):
            if path == _APP_STYLE:
                # The shared renderer works with legacy and owner-customised themes.
                continue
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


def _merge_direction(current: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    result = current.copy()
    for key, value in edits.items():
        if isinstance(value, dict):
            value = _merge_direction(result.get(key, {}), value) or None
        if value is None:
            result.pop(key, None)
        else:
            result[key] = value
    return result


def _merge_presentation(current: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    # Direction is independently editable. Artwork and ordered lists are atomic.
    merged = current | edits
    if edits.get("frontend"):
        merged.pop("spec", None)
    elif edits.get("spec"):
        merged.pop("frontend", None)
    if isinstance(edits.get("direction"), dict):
        merged["direction"] = _merge_direction(
            current.get("direction", {}), edits["direction"],
        ) or None
    return merged


def apply_design_patch(
    current: ModuleInterfaceDesign,
    patch: ModuleInterfaceDesign,
    composition: ModuleComposition,
    *, fresh_start: bool = False,
) -> ModuleInterfaceDesign:
    roles = current.model_dump(mode="json", exclude_defaults=True).get("roles", {})
    for role, edits in patch.model_dump(mode="json", exclude_unset=True).get("roles", {}).items():
        existing = roles.get(role, {})
        screens = existing.get("screens", {}).copy()
        if fresh_start and (edits.get("frontend") or edits.get("home_layout") == "direct"):
            # Clear the old role theme and landing artwork only for a redesigned entry.
            existing = {k: v for k, v in existing.items() if k in {
                "primary", "primary_label", "home_title", "home_description",
            }}
            if "primary" in edits:
                existing.pop("primary_label", None)
        for section, settings in edits.pop("screens", {}).items():
            previous = screens.get(section, {})
            if fresh_start and settings.get("frontend"):
                previous = {k: v for k, v in previous.items() if k in {
                    *_FORM_LAYOUT_FIELDS, "title", "description",
                }}
            screens[section] = _merge_presentation(previous, settings)
        roles[role] = _merge_presentation(existing, edits) | {"screens": screens}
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


@cache
def _marked_views() -> dict[str, tuple[frozenset[str], str]]:
    """Only add presentation attributes to an otherwise byte-identical old view."""
    views = {}
    marker = re.compile(r' data-visual-(?:card|list|primary|status|price)=""')
    form_marker = re.compile(r' data-visual-form(?:-action)?=""')
    for root in (
        _TEMPLATES / "common", _TEMPLATES / "integrations/transactions",
        *(_TEMPLATES / "modules").iterdir(),
    ):
        paths = list((root / "src/lib/modular").rglob("*.tsx"))
        if root == _TEMPLATES / "common":
            paths.append(root / "src/app/ModuleSheet.tsx")
        for path in paths:
            source = path.read_text(encoding="utf-8")
            previous = form_marker.sub("", source)
            original = marker.sub("", previous)
            original = re.sub(r" data-visual-price=\{[^{}]+\}", "", original)
            candidates = frozenset((previous, original)) - {source}
            if candidates:
                views[path.relative_to(root).as_posix()] = (candidates, source)
    return views


def _extended_home_copy_overlay(
    installed: dict[str, str], design: ModuleInterfaceDesign,
) -> dict[str, str] | None:
    # Legacy Zod limits were measured in UTF-16 code units.
    if not any(
        len((layout.home_title or "").encode("utf-16-le")) > 2 * 60
        or len((layout.home_description or "").encode("utf-16-le")) > 2 * 160
        for layout in design.roles.values()
    ):
        return {}
    current = installed[_INTERFACE_SCHEMA]
    packaged = (_TEMPLATES / "common" / _INTERFACE_SCHEMA).read_text(encoding="utf-8")
    if current.replace("\r\n", "\n") == packaged:
        return {}
    digest = _source_digest(current)
    if digest == _PRE_CATALOG_ACTION:
        return {}
    if digest == _PRE_EXTENDED_HOME_COPY:
        return {_INTERFACE_SCHEMA: packaged}
    return visual_renderer_overlay(installed)


def design_overlay(
    installed: dict[str, str],
    design: ModuleInterfaceDesign,
    composition: ModuleComposition,
) -> dict[str, str]:
    validate_design(design, composition)
    if not has_design_renderer(installed):
        raise ValueError("Сначала обновите установленные модули приложения")
    current = read_design(installed)
    with_form_layout = introduces_form_layout(current, design)
    with_direction = any(
        layout.direction or any(screen.direction for screen in layout.screens.values())
        for layout in design.roles.values()
    )
    customer = design.roles.get("customer")
    card = customer and customer.screens.get("catalog")
    changes = (
        visual_renderer_overlay(
            installed, with_form_layout=with_form_layout, with_direction=with_direction,
            with_catalog=bool(card and (card.frontend or card.item_frontend)),
        )
        if uses_visual_design(design) else _extended_home_copy_overlay(installed, design)
    )
    if changes is None:
        raise ValueError("Сначала обновите редактор экранов через раздел «Модули»")
    if with_direction:
        # Approved older form renderers predate the markup used to show a live quote.
        if _approved_source(_FORM_VIEW, installed.get(_FORM_VIEW, "")):
            changes[_FORM_VIEW] = (_TEMPLATES / "modules/forms" / _FORM_VIEW).read_text(
                encoding="utf-8",
            )
        for path, (previous, source) in _marked_views().items():
            if installed.get(path, "").replace("\r\n", "\n") in previous:
                changes[path] = source
    # A stock home screen must also wrap uninterrupted text after a copy-only
    # upgrade. Leave owner styles intact, just as for a full visual edit.
    has_description = any(role.home_description for role in design.roles.values())
    if has_description and _approved_source(_APP_STYLE, installed.get(_APP_STYLE, "")):
        changes[_APP_STYLE] = (_TEMPLATES / "common" / _APP_STYLE).read_text(encoding="utf-8")
    if current != design:
        changes[DESIGN_PATH] = design.model_dump_json(exclude_defaults=True) + "\n"
    return changes
