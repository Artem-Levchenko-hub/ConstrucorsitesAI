"""Keep independently validated JSX/CSS pairs across a single design correction."""

import json
from typing import Any

from pydantic import ValidationError

from yleum_api.schemas.max_frontend import FrontendError, FrontendSource
from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleInterfaceDesign
from yleum_api.services.max_module_interface import available_sections


class FrontendBatch:
    """Transient, per-request file set. Only the complete design goes into the editor."""

    def __init__(
        self, composition: ModuleComposition, base: ModuleInterfaceDesign | None = None,
    ) -> None:
        self.direct = {
            name for name, role in (base.roles.items() if base else ())
            if role.home_layout == "direct"
        }
        access = available_sections(composition)
        self.links = {str(role): set(map(str, keys)) for role, keys in access.items()}
        self.keys = {
            f"{role}/{key}" for role, keys in self.links.items() for key in ("home", *keys)
        }
        if "catalog" in self.links["customer"]:
            self.keys.add("customer/catalog/item")
        self._presentation: dict[str, Any] = {}
        self._required: set[str] = set()
        self._accepted: dict[str, dict[str, str]] = {}

    def instructions(self) -> str:
        return (
            'Верни один JSON {"explanation":"Кратко опиши решение владельцу по-русски",'
            '"files":{"роль/раздел":{"jsx":"...","css":"..."}}}. '
            "Выбери ключи из списка " + ", ".join(sorted(self.keys)) + ". "
            "Перечисли все нужные экраны в одном объекте files, каждый ключ только раз. "
            "У каждого экрана своя пара jsx и css. customer/home — главная гостя. "
            "У атрибутов JSX используй одинарные кавычки, чтобы сохранить корректный JSON. "
            "Для меню с карточками нужны ДВА отдельных файла customer/catalog с <Module/> "
            "и customer/catalog/item с <Name/>, <Price/>, <Buy/>. Если также нужна главная, "
            "включи все три ключа в files одного ответа. Сохраняй указанные владельцем роли. "
            "Никогда не вставляй компоненты карточки в файл экрана или в Go. "
            "Допускается дополнительное поле roles для изменений параметров роли или разделов. "
            "Саму вёрстку указывай только в files. "
        )

    def _check(self, key: str, raw: object) -> dict[str, str]:
        role, section, *item = key.split("/")
        source = FrontendSource.model_validate(raw)
        source.check("item" if item else "home" if section == "home" else "screen")
        if not set(source.compiled["links"]) <= self.links[role]:
            raise FrontendError("Используйте для Go только ID разделов этой роли из sections")
        return {"jsx": source.jsx, "css": source.css}

    def _extract(self, body: dict[str, Any]) -> dict[str, Any]:
        """Accept old role patches too, without weakening normal role or screen checks."""
        files = body.pop("files", {})
        roles = body.setdefault("roles", {})
        if not isinstance(files, dict) or not isinstance(roles, dict):
            raise FrontendError("files и roles должны быть объектами")
        if not files.keys() <= self.keys:
            raise FrontendError("В files допустимы только перечисленные ключи роль/раздел")
        for role, layout in roles.items():
            if role not in self.links or not isinstance(layout, dict):
                raise FrontendError("В roles укажите объект для customer, staff или admin")
            if not isinstance(layout.get("screens", {}), dict):
                raise FrontendError("screens должен быть объектом по ID разделов")
            for area, patch in (("home", layout), *layout.get("screens", {}).items()):
                if not isinstance(patch, dict):
                    raise FrontendError("Каждый раздел должен быть объектом")
                for field, suffix in (("frontend", ""), ("item_frontend", "/item")):
                    key = f"{role}/{area}{suffix}"
                    if key in self.keys and patch.get(field) is not None:
                        if key in files:
                            raise FrontendError("Каждый исходник указывайте только один раз")
                        files[key] = patch.pop(field)

        return files

    def assemble(self, raw: str) -> str:
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise FrontendError(
                "Некорректный JSON. Пиши JSX с одинарными кавычками и CSS одной строкой"
            ) from exc
        if not isinstance(body, dict):
            raise FrontendError("Ожидается один объект с ключом files")
        # A files-only correction may omit its previously planned artwork and
        # typography. Carry only the non-source role patch through the regular
        # image planner and full design validation. Explicit roles replace it.
        body.setdefault("roles", self._presentation.copy())
        files = self._extract(body)
        roles = body["roles"]
        self._required.update(files)
        problems = []
        for key, source in files.items():
            try:
                self._accepted[key] = self._check(key, source)
            except (FrontendError, ValidationError) as exc:
                self._accepted.pop(key, None)
                reason = frontend_reason(exc) or "Нужны строки jsx и css до 12000 символов"
                problems.append(f"{key} — {reason}")
        missing = sorted(self._required - self._accepted.keys())
        if missing:
            self._presentation = roles
            # Diagnostic keys come from the platform allowlist. No provider text is echoed.
            raise FrontendError(
                "Исправь файлы " + ", ".join(missing) + ". " + ". ".join(problems[:6])
                + ". Остальные проверенные файлы сохранены, можешь не повторять их"
            )

        for key, accepted in self._accepted.items():
            role, section, *item = key.split("/")
            target = roles.setdefault(role, {})
            if section == "home" and role in self.direct:
                target.setdefault("home_layout", "standard")
            if section != "home":
                target = target.setdefault("screens", {}).setdefault(section, {})
            target["item_frontend" if item else "frontend"] = accepted
        return json.dumps(body, ensure_ascii=False)


def frontend_reason(exc: Exception) -> str:
    """Only fixed compiler explanations and trusted file keys can enter a retry."""
    if isinstance(exc, FrontendError):
        return str(exc)
    if isinstance(exc, ValidationError):
        for problem in exc.errors(include_input=False, include_url=False):
            error = problem.get("ctx", {}).get("error")
            if isinstance(error, FrontendError):
                return str(error)
    return ""
