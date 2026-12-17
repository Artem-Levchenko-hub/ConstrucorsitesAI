"""Keep independently validated JSX/CSS pairs across a single design correction."""

import json
from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from yleum_api.schemas.max_frontend import FrontendError, FrontendSource
from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleInterfaceDesign
from yleum_api.services.max_module_interface import available_sections


def _object(raw: str) -> dict[str, Any]:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FrontendError(
            "Некорректный JSON. Пиши JSX с одинарными кавычками и CSS одной строкой"
        ) from exc
    if not isinstance(body, dict):
        raise FrontendError("Ожидается один объект с ключом files")
    return body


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
            f"{role}/{key}" for role, keys in self.links.items()
            for key in ("home", "navigation", *keys)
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
        ) + self.file_instructions()

    def file_instructions(self) -> str:
        return (
            "Выбери ключи из списка " + ", ".join(sorted(self.keys)) + ". "
            "Перечисли все нужные экраны в одном объекте files, каждый ключ только раз. "
            "У каждого экрана своя пара jsx и css. customer/home — главная гостя. "
            "У атрибутов JSX используй одинарные кавычки, чтобы сохранить корректный JSON. "
            "Для меню с карточками нужны ДВА отдельных файла customer/catalog с <Module/> "
            "и customer/catalog/item с Name, Price, Buy. Если также нужна главная, "
            "включи все три ключа в files одного ответа. Сохраняй указанные владельцем роли. "
            "Никогда не вставляй компоненты карточки в файл экрана или в Go. "
            "Для панели навигации используй файл роль/navigation. "
            "Допускается дополнительное поле roles для изменений параметров роли или разделов. "
            "Саму вёрстку указывай только в files. "
        )

    def _check(self, key: str, raw: object) -> dict[str, str]:
        role, section, *item = key.split("/")
        source = FrontendSource.model_validate(raw)
        source.check("item" if item else "home" if section == "home" else
                     "navigation" if section == "navigation" else "screen")
        links = set(source.compiled["links"])
        if section == "navigation":
            links -= {"home", "more"}
        if not links <= self.links[role]:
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
            if layout.get("navigation_frontend") is not None:
                key = f"{role}/navigation"
                if key in files:
                    raise FrontendError("Указывайте панель только один раз")
                files[key] = layout.pop("navigation_frontend")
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
        return json.dumps(self.collect(_object(raw)), ensure_ascii=False)

    def collect(self, body: dict[str, Any]) -> dict[str, Any]:
        # A files-only correction may omit its previously planned artwork and
        # typography. Carry only the non-source role patch through the regular
        # image planner and full design validation. Explicit roles replace it.
        body.setdefault("roles", deepcopy(self._presentation))
        files = self._extract(body)
        roles = body["roles"]
        self._presentation = deepcopy(roles)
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
            # Diagnostic keys come from the platform allowlist. No provider text is echoed.
            raise FrontendError(
                "Исправь файлы " + ", ".join(missing) + ". " + ". ".join(problems[:6])
                + ". Остальные проверенные файлы сохранены, можешь не повторять их"
            )

        for key, accepted in self._accepted.items():
            role, section, *item = key.split("/")
            target = roles.setdefault(role, {})
            if section == "navigation":
                target["navigation_frontend"] = accepted
                continue
            if section == "home" and role in self.direct:
                target.setdefault("home_layout", "standard")
            if section != "home":
                target = target.setdefault("screens", {}).setdefault(section, {})
            target["item_frontend" if item else "frontend"] = accepted
        return body


class _Concept(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    first_action: str = Field(min_length=2, max_length=180)
    signature: str = Field(min_length=2, max_length=180)


class FreshLayout:
    """One planning sheet and an independent repair buffer per proposed design."""

    def __init__(self, composition: ModuleComposition, ideas: bool) -> None:
        self.batches = [FrontendBatch(composition) for _ in range(2 if ideas else 1)]
        self.picked: list[_Concept] = []
        self.labels: list[dict[str, str]] = [{} for _ in self.batches]

    def instructions(self) -> str:
        count = len(self.batches)
        shape = (
            '"choices":[{"title":"…","explanation":"…","files":{},"roles":{}},'
            '{"title":"…","explanation":"…","files":{},"roles":{}}]'
            if count == 2 else '"explanation":"…","files":{},"roles":{}'
        )
        return (
            "Создай дизайн с чистого листа. Сначала спроектируй три короткие концепции. "
            "В каждой опиши другой первый шаг человека, структуру экрана и характерную "
            "для бизнеса деталь, которая помогает действовать. Простая смена палитры или "
            "названий не считается. Не привязывайся к текущему разделу, если просят весь путь. "
            "Выбери по пользе, узнаваемости и удобству на узком телефоне. "
            f"Реализуй только выбранные решения ({count}) в порядке selected. "
            'Верни один JSON в таком порядке {"concepts":[{"name":"название","first_action":'
            '"первый шаг","signature":"композиция и взаимодействие"},…ещё две],'
            f'"selected":[номера от 1 до 3 без повторов, ровно {count}],{shape}}}. '
            "Для каждого решения отдельно. "
            + self.batches[0].file_instructions()
            + "При новой главной или прямом входе обязательно сверстай файл роль/navigation. "
            "Сделай собственную панель и состояния нажатия. Задай для каждой новой главной "
            "свою палитру через roles.<роль>.direction (paper, ink, surface, accent, outline), "
            "чтобы оформление охватывало весь телефон. При создании меню с нуля "
            "включай также карточку товара. На главной создай сами действия через Go. "
            "Можешь открыть сразу раздел через roles.customer.home_layout=direct и primary "
            "с ID раздела, тогда не присылай customer/home. Для отдельной главной используй "
            "customer/home. На других ролях direct недоступен. Сохраняй границы задания. "
        )

    def _select(self, body: dict[str, Any]) -> None:
        if self.picked and "concepts" not in body and "selected" not in body:
            return
        raw = body.pop("concepts", None)
        picks = body.pop("selected", None)
        if not isinstance(raw, list) or len(raw) != 3:
            raise FrontendError("Нужны три концепции в concepts")
        try:
            concepts = [_Concept.model_validate(entry) for entry in raw]
        except ValidationError as exc:
            raise FrontendError("У каждой концепции нужны name, first_action и signature") from exc
        if any(len({" ".join(getattr(c, key).casefold().split()) for c in concepts}) < 3
               for key in ("name", "first_action", "signature")):
            raise FrontendError("Покажи три разных первых шага и три разных решения")
        if (not isinstance(picks, list) or len(picks) != len(self.batches)
                or not all(type(i) is int and 1 <= i <= 3 for i in picks)
                or len(set(picks)) != len(picks)):
            raise FrontendError("В selected укажи разные номера выбранных концепций от 1 до 3")
        self.picked = [concepts[i - 1] for i in picks]

    def assemble(self, raw: str) -> str:
        body = _object(raw)
        self._select(body)
        dual = len(self.batches) == 2
        variants = body.get("choices") if dual else [body]
        if not isinstance(variants, list) or len(variants) != len(self.batches):
            raise FrontendError("Нужны два объекта в choices")
        results = []
        problems = []
        for i, (batch, variant) in enumerate(zip(self.batches, variants, strict=True)):
            try:
                if not isinstance(variant, dict):
                    raise FrontendError("Нужен объект с files и roles")
                concept = self.picked[i]
                labels = self.labels[i]
                for key in ("title", "explanation"):
                    label = variant.get(key)
                    if isinstance(label, str) and label.strip():
                        labels[key] = " ".join(label.split())
                source = variant.get("design", variant)
                if not isinstance(source, dict):
                    raise FrontendError("Нужен объект с файлами")
                roles = batch.collect(source)["roles"]
                if not roles:
                    raise FrontendError("Добавь запрошенные экраны в files")
                for role, layout in roles.items():
                    catalog = layout.get("screens", {}).get("catalog", {})
                    if role == "customer" and catalog.get("frontend") and not (
                        catalog.get("item_frontend")
                    ):
                        raise FrontendError("Добавь customer/catalog/item, остальное сохранено")
                    if (layout.get("frontend") or layout.get("home_layout") == "direct") and not (
                        layout.get("navigation_frontend")
                    ):
                        raise FrontendError(f"Добавь файл {role}/navigation, остальное сохранено")
                summary = labels.get("explanation") or concept.signature
                action = concept.first_action.rstrip(".")
                explanation = f"«{concept.name}». {action}. {summary}"
                result: dict[str, Any] = {"explanation": explanation}
                if dual:
                    result.update(
                        title=labels.get("title", concept.name)[:60], design={"roles": roles},
                    )
                else:
                    result["roles"] = roles
                results.append(result)
            except FrontendError as exc:
                problems.append(f"Идея {i + 1}. {exc}")
        if problems:
            raise FrontendError(". ".join(problems))
        return json.dumps({"choices": results} if dual else results[0], ensure_ascii=False)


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
