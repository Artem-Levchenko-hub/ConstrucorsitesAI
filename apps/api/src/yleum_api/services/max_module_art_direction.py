"""Art direction for the installed mobile screens and safe layout defaults."""

import re

from yleum_api.schemas.max_module_apps import (
    DirectionComposition,
    InterfaceRole,
    InterfaceSection,
    ModuleInterfaceDesign,
    ModuleRoleDesign,
    VisualDirection,
)

ART_DIRECTION_INSTRUCTIONS = (
    "Для широкого редизайна выбери одну визуальную идею для бизнеса и начни с "
    "roles.<роль>.direction.composition. Это готовая система макета, типографики, "
    "цвета и действий. atelier — бутик: выразительный первый экран, крупные фото, "
    "витрина в две колонки. journal — редакционная композиция: асимметрия, крупный "
    "заголовок, чередование полных и парных карточек. studio — компактный сервисный "
    "интерфейс: сканируемые списки, ясные формы, заметные итоги и статусы. "
    "Для конкретного модуля при необходимости переопредели композицию через "
    "screens.<раздел>.direction.composition. Задавай остальные параметры только ради "
    "замысла. Не дублируй базовые настройки в каждом модуле. "
    "Ориентируйся на layout_priorities, чтобы оформление помогало выполнить основную задачу "
    "в каждом установленном разделе. Для команды держи рабочие списки компактными. "
    "В каталоге или записи размещай тематическую иллюстрацию в screens.catalog.artwork "
    "или screens.booking.artwork: она объединится с заголовком в один баннер. "
    "Для объединения не задавай screen_blocks. Явный порядок сохраняет картинку "
    "и заголовок отдельными блоками. Не дублируй баннер через components. "
    "В оплате, очереди и формах держи сверху "
    "содержимое и действия; добавляй графику только когда она помогает понять задачу. "
    "Если просят лишь другую картинку, цвет, кнопку, порядок или текст, меняй "
    "только запрошенное и не применяй новую композицию ко всей роли. "
    "Визуальный редизайн сохраняет существующие переходы, подписи действий и порядок. "
    "Явную просьбу переставить блок, кнопку, раздел или поле выполни отдельно через "
    "соответствующее поле порядка, сохранив действие и права доступа. "
)

JSON_LAYOUT_INSTRUCTIONS = (
    "Для нового макета или полного редизайна собери экран через Vercel json-render. "
    "Ставь spec в roles.<роль> для отдельной главной либо в screens.<раздел> для модуля. "
    "Если приложение открывает сразу раздел, делай spec этого раздела. Сохраняй текущую "
    "точку входа. При узкой правке цвета, текста или изображения сохрани структуру. "
    "Меняй spec целиком только для затронутого экрана, null возвращает обычную компоновку. "
    "spec имеет приоритет над home_blocks или screen_blocks. "
    'Пример для раздела: {"root":"page","elements":{'
    '"page":{"type":"Stack","props":{"gap":"normal"},"children":["title","work"]},'
    '"title":{"type":"Slot","props":{"name":"intro"}},'
    '"work":{"type":"Slot","props":{"name":"module"}}}}. '
    "Каждый элемент — объект с type и props. Ключи — латинская буква, далее буквы, цифры, "
    "дефис или подчёркивание, до 32 знаков. До 32 элементов и 5 уровней. Корень Stack. "
    "Только контейнеры имеют children со списком ключей. Включи каждый элемент "
    "в дерево один раз. Каталог: Stack — вертикальная группа, props.gap tight/normal/airy, "
    "surface plain/card/tint. Grid — две колонки, gap как у Stack, внутри 2–8 Text или Link. "
    "Text — value до 160 знаков, variant heading/body/caption, align left/center/right. "
    "Link — переход в доступный этой роли модуль, section из sections, label до 60 знаков, "
    "tone plain/accent/outline. Slot — существующий блок, имя в props.name. "
    "В разделе обязательно один Slot module с рабочим модулем на всю ширину. Допустимы "
    "также intro, artwork, top, body, bottom. На отдельной главной обязательно один Slot "
    "action с главной кнопкой, допустимы также intro, artwork, cards, sections. "
    "Каждый Slot не более раза. Явно включай нужные заголовки, иллюстрации и блоки. "
    "Выбирай композицию по задаче клиента. Избегай повторных ссылок и типовой шапки "
    "на каждом экране. Для разных идей меняй порядок и группировку блоков, ритм, "
    "типографику и акценты. Для каталога на телефоне используй direction.composition "
    "atelier с columns 2 для плиток, journal с rhythm lead для крупного первого товара "
    "или studio для списка. Числа, цены, персональные "
    "данные, формы и операции оставь внутри module. Никаких HTML, URL, кода, событий, "
    "выражений, состояния и прочих ключей. "
)

DIRECT_ENTRY_INSTRUCTIONS = (
    'Если пользователь хочет сразу открыть модуль вместо «Главной», укажи у customer '
    'home_layout: "direct" и ID нужного модуля в primary. Подходит любой установленный '
    'раздел из sections.customer, включая каталог, запись, анкету, расчёт, оплату и заявки. '
    'Если нужный primary уже задан, сохраняй его. Не используй direct для staff или admin. '
    'При direct не добавляй промежуточную обложку или кнопку входа в раздел; для первого '
    'экрана меняй screens.<ID раздела>. Чтобы вернуть отдельную главную или убрать '
    'главный раздел, верни home_layout: "standard" или другой режим обычной главной. '
    'Без просьбы поменять точку входа оставь home_layout и primary как есть. '
)

ART_DIRECTION_IMAGES = (
    "Когда дизайн требует фотографии для каталога или записи, используй image с kind photo "
    "в artwork самого экрана. Переиспользуй подходящий ref из current, если он есть. "
    "Сделай сюжет характерным именно для бизнеса. Сохрани исходные фото позиций, реальные "
    "названия и цены. Оформление рабочих экранов не требует отдельных картинок. "
)

LAYOUT_PRIORITIES: dict[InterfaceSection, str] = {
    "catalog": "Фото, читаемые названия и цены в витрине, поиск и карточка позиции под рукой.",
    "cart": "Позиции и количество рядом, итог и оформление заметны внизу списка.",
    "orders": "Статус и следующий шаг видны сразу, история отделена от активной очереди.",
    "booking": "Услуга, календарь, выбранное время и подтверждение образуют одну цепочку.",
    "payments": "Сумма, состояние платежа и доступное действие видны на одном экране.",
    "analytics": "Период и основные показатели первыми, таблицы и подписи хорошо читаются.",
    "assistant": "Переписка и поле ввода занимают основное пространство.",
    "forms": "Вопросы и поля в порядке заполнения, действие отправки хорошо различимо.",
    "calculator": "Поля и тарифы легко просмотреть, итог виден возле действий.",
    "requests": "Клиенту видно создание и статус, команде — очередь и следующее действие.",
    "documents": "Название, дата и скачивание в одной строке или карточке.",
    "resources": "Доступность и сроки рядом с выбором ресурса, рабочие списки сгруппированы.",
    "ai_tasks": "Поле задания и действие рядом, результат отделён от ввода.",
    "reminders": "Условия подписки и её состояние рядом с настройкой.",
    "team": "Роли и права легко проверить, операции с доступом визуально отличимы.",
}

_BROAD_REDESIGN = re.compile(
    r"\b(?:редизайн|полностью|целиком|кардинально|радикально|с нуля)\b"
    r"[^.!?\n]{0,80}\b(?:редизайн|дизайн|оформлени[ея]|интерфейс|приложени[ея])\b"
    r"|\b(?:редизайн|переделай|переработай|обнови|измени)\b[^.!?\n]{0,80}\b"
    r"(?:вс[её] приложение|всего приложения|весь интерфейс|все роли|всех ролей)\b"
    r"|\b(?:дизайн|оформление|интерфейс|приложение) (?:с нуля|целиком|полностью)\b",
)
_PRESERVE_COMPOSITION = re.compile(
    r"\b(?:только|лишь|исключительно)\b|\b(?:без изменения|сохрани|не меняй|"
    r"не трогай|не изменяй) (?:текущую |исходную )?(?:композици|компоновк|макет)"
    r"|\bне (?:нужно )?(?:полностью|целиком|кардинально|радикально|переделывай)\b"
    r"|\b(?:без|никакого|не|не нужен|не делай|не надо|не нужно|не хочу) "
    r"(?:полно\w* |глобально\w* )?редизайн\w*"
    r"|\b(?:редизайн|дизайн|оформлени[ея]|интерфейс) "
    r"(?:(?:на|для|в|у) )?(?:(?:этой|этого|этом|одной|одного|одном|конкретного) )?"
    r"(?:кнопк|экран|каталог|корзин|запис|анкет|форм|заяв|оплат|сч[её]т|блок|карточ|раздел)\w*",
)
_ALL_ROLES = re.compile(r"\b(?:все роли|всех ролей)\b")
_STYLE_WORDS: tuple[tuple[DirectionComposition, re.Pattern[str]], ...] = (
    ("atelier", re.compile(r"\b(?:atelier|бутиков\w*|премиальн\w*|люксов\w*)\b")),
    ("journal", re.compile(r"\b(?:journal|редакционн\w*|журнальн\w*)\b")),
    ("studio", re.compile(r"\b(?:studio|сервисн\w*|делов\w*)\b")),
)


def complete_redesign_composition(
    brief: str,
    design: ModuleInterfaceDesign,
    patch: ModuleInterfaceDesign,
    allowed: dict[InterfaceRole, set[InterfaceSection]],
) -> ModuleInterfaceDesign:
    """Supply a missing presentation default without altering the model's edits."""
    brief = " ".join(brief.casefold().split())
    if not _BROAD_REDESIGN.search(brief) or _PRESERVE_COMPOSITION.search(brief):
        return design
    matching_styles = [kind for kind, words in _STYLE_WORDS if words.search(brief)]
    requested = matching_styles[0] if len(matching_styles) == 1 else None
    all_roles = bool(_ALL_ROLES.search(brief))
    targets = allowed if all_roles else patch.roles
    roles = design.roles.copy()
    for role in targets:
        changes = patch.roles.get(role)
        if not all_roles and changes and changes.model_fields_set == {"screens"}:
            continue
        layout = roles.get(role)
        if layout is None and requested is None:
            continue
        # A type suggested by the model or a reset takes priority over inference.
        if changes and "direction" in changes.model_fields_set and (
            changes.direction is None or "composition" in changes.direction.model_fields_set
        ):
            continue
        layout = layout or ModuleRoleDesign()
        direction = layout.direction or VisualDirection()
        if requested is None and direction.composition is not None:
            continue
        selection = requested or (
            "atelier" if role == "customer" and allowed[role] & {"catalog", "booking"}
            else "studio"
        )
        roles[role] = layout.model_copy(update={
            "direction": direction.model_copy(update={"composition": selection}),
        })
    return design if roles == design.roles else design.model_copy(update={"roles": roles})
