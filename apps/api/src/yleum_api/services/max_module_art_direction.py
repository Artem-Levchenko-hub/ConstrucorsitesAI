"""Creative brief and supported format for mobile interface proposals."""

from yleum_api.schemas.max_frontend import CSS_FUNCTIONS, CSS_PROPERTIES
from yleum_api.services.max_module_appearance import MODULE_FONT_FAMILIES

ART_DIRECTION_INSTRUCTIONS = (
    "Ты создаёшь авторский мобильный интерфейс. Придумай его для конкретного бизнеса "
    "и его аудитории. Замысел, композицию и все визуальные решения выбирай самостоятельно "
    "с учётом пожеланий владельца. Если деталей мало, действуй на свой вкус. "
    "При дизайне с нуля можешь полностью изменить расположение и оформление блоков. "
    "Начни с истории и главного действия человека. Придумай характерный для места "
    "графический мотив и перенеси его с первого экрана на карточки, поля, вкладки "
    "и подтверждение. Работай с масштабом букв, силуэтом кнопок, контрастом и паузами. "
    "Выбери выразительную композицию под задачу: от воздушной типографики и мягкой "
    "органики до плотного плаката, контрастных вырезок или асимметричной сетки. "
    "Это примеры, выбирай собственную идею. Не повторяй одну схему с разными цветами. "
    "В двух вариантах меняй иерархию, расположение действий и способ навигации. "
    "На ширине 320–390 px оставь главный переход на первом экране и достаточно "
    "места для русских подписей. Не повторяй шапку, цены, секции и кнопки. "
    "В узкой колонке оставь короткий текст, длинный заголовок вынеси на полную ширину. "
    "Продумай, куда попадёт человек после нажатия, как вернётся и где увидит результат. "
    "Сохрани узнаваемые цвета, шрифты, выделение выбранного раздела и контраст "
    "в каждом состоянии, включая корзину, форму, детали и пустой список. "
    "Не привязывайся к прежнему виду или категории бизнеса. Если в current остались "
    "устаревшие стили direction.composition или visual_style, сбрось их через null "
    "на перерабатываемых экранах и ролях, если не просили сохранить. "
    "При точечной правке сохрани остальные решения. "
)

JSON_LAYOUT_INSTRUCTIONS = (
    "Для собственной вёрстки используй spec в формате json-render у роли для отдельной "
    "главной или в screens.<раздел> для модуля. Если сразу открыт модуль, оформляй "
    "его экран. spec заменяется целиком, имеет приоритет над home_blocks и screen_blocks, "
    "null возвращает обычный порядок. "
    "Формат spec — root (ключ корня) и elements (словарь по ключу). Ключи до 32 знаков, "
    "с латинской буквы, далее латиница, цифры, дефис или подчёркивание. "
    "Элемент содержит type, объект props и у контейнеров children (массив ключей). "
    "Одно дерево до 32 элементов и 5 уровней, каждый элемент встречается один раз. "
    "Корень Stack. Stack группирует блоки вертикально. Grid размещает 2–8 элементов "
    "в двух колонках, props.split задаёт ширину первой колонки от 25 до 75 процентов. "
    "В Grid можно вкладывать Stack, текст, значки, ссылки и artwork. "
    "Для свободного размещения кнопок, текста и иллюстраций есть Canvas. "
    "У него 1–12 children, props.cells содержит по одной области на каждого ребёнка "
    "в том же порядке: [колонка, строка, ширина, высота] в ячейках сетки 12×12 "
    "с нумерацией от 1, ширина от 3. Например [[1,1,7,2],[8,2,5,2],[3,4,10,1]]. "
    "Оставляй пустое пространство. Проверь границы и отсутствие пересечений. "
    "props.row_height 16..80 px, по умолчанию 32. Строки растут под текст. "
    "Содержимое как в Grid, ещё в Canvas можно переместить основную кнопку Slot action. "
    "Не вкладывай Grid и Canvas друг в друга или в себя. "
    "У Stack и Grid есть gap tight/normal/airy, у Stack также surface plain/card/tint. "
    "У Canvas отступ задаётся только числом в props.style.gap. "
    "Text содержит в props value до 160 знаков, дополнительно variant heading/body/caption "
    "и align left/center/right. Link ведёт в доступный роли раздел, в props задай "
    "section из sections и label до 60 знаков для доступности. Для авторского дизайна "
    "можешь сам собрать любой переход целиком через children у Link. Его содержимое "
    "заменяет стандартную кнопку, подпись и стрелку. Внутри доступны Text, Icon, Stack, "
    "Grid, Canvas и Slot artwork. Другие Slot и вложенные Link запрещены. Весь блок кликабелен. "
    "У Link без children tone bare оставляет только текст, также есть plain/accent/outline. "
    "У Icon в props задай d из команд SVG на холсте 24×24, необязательно size 12..96, "
    "color #RRGGBB, align left/center/right и stroke 1..5 или 0 для заливки. "
    "У Stack, Grid, Canvas, Text и Link можно независимо задать props.style с любыми полями "
    "как у direction.parts.action, а также size 12..64, padding 0..40, gap 0..48 в px, "
    "tracking -5..15 в сотых em, width 25..100 в процентах, anchor left/center/right, "
    "height 0..400 (минимальная высота в px), valign top/center/bottom, pill true для капсулы. "
    "Для градиента добавь к fill цвет fade и angle 0..360, текст контрастен на обоих цветах. "
    "Для тени shadow с x и y -12..12, blur 0..32, color #RRGGBB. "
    "В style.art можно рисовать под текстом и кнопками до 8 залитых контуров "
    "вида {kind: path, d, color} на холсте 320×160. Рисунок тянется на весь блок, "
    "оставь под текст чистый участок. Используй целые числа. "
    "На уровне роли navigation_position переносит панель на телефоне вверх (top), вниз "
    "(bottom) или в плавающий остров снизу (floating). Порядок разделов задаёт navigation. "
    "В клиентском каталоге direction.catalog_action размещает рабочую кнопку и счётчик "
    "под ценой слева (left), по центру (center), справа (right) или растягивает кнопку "
    "на ширину карточки (stretch). Для узкой плитки выбирай stretch. "
    "На роли или экране direction.form управляет оформлением клиентских форм. "
    "surface plain/panel/outline/tinted, field_style outline/filled/underline, "
    "padding 0..28, gap 6..28, columns 1 или 2 для анкеты, action_align left/center/right/stretch "
    "и action_width 40..100 в процентах для рабочих кнопок. Не подменяй отправку формы ссылкой. "
    "Slot вставляет живой блок по props.name. В разделе нужен один Slot module "
    "с рабочим модулем на всю ширину. Допустимы также intro, artwork, top, body, bottom. "
    "На отдельной главной сам решай, как открыть основной раздел через Link. "
    "Для готовой основной кнопки доступен Slot action. Нужен хотя бы один Link или "
    "Slot action. В intro нет автоматических кнопок. Также доступны artwork, cards, "
    "sections. Каждый Slot не более раза. Не дублируй один переход в разных блоках. "
    "Для иллюстраций доступны home_artwork и screens.<раздел>.artwork. "
    "Данные, цены, формы и операции оставь в module. Без кода, HTML, URL и обработчиков. "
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


# The creative brief and the SDK have different jobs. Keep product decisions
# out of the API reference so the model can design a new flow for each brief.
FRONTEND_BRIEF = (
    "Ты продуктовый дизайнер. Придумай современный интерфейс для этого бизнеса. "
    "Сам выбери композицию, типографику, графику, вид кнопок и карточек. "
    "Сохрани функции, доступы и реальные данные. Не выдумывай товары. "
)

FRONTEND_SDK = """
Yleum React SDK. Формат файла {"jsx":"<div className='s'><Module/></div>","css":".s{gap:8px}"}.
Корень div, section или article. Другие теги header footer span h1 h2 h3 h4 p strong em b small br
и <Icon d='SVG-путь 24x24'/>. Атрибуты строковые, стили в className. Без JS, импорта, style и URL.
Компоненты данных используй по одному разу и без дочерних элементов, кроме Buy.
• Главная. Нужен <Go to='ID раздела'>подпись</Go> или <Action/>. Можно Intro, Artwork, Cards,
  Sections. Переходы Go ведут в разные доступные разделы роли. Внутри текст, разметка или Icon
  с aria-label на Go. Внутри Go не размещай другие действия или компоненты данных.
• Рабочий экран. Обязателен один <Module/> с данными и действиями. Можно Intro, Artwork, Go.
  Для вёрстки внутри Module есть [data-visual-card], [data-visual-list], [data-visual-primary].
  В каталоге также [data-items], [data-item], [data-categories], [data-category], [data-selected].
  catalog_hint описывает длины текстов и наличие фото, эти числа не выводи.
• Карточка товара. Нужны <Name/>, <Price/>, <Buy/>. По желанию <Photo/>, <Description/>.
  Можно <Buy className='order'>В корзину</Buy> с текстом, Icon и строчной разметкой.
  Для состояний есть [data-add], [data-stepper], [data-minus], [data-count], [data-plus].
• Навигация. 2–5 разных Go, нужны to='home' и to='more'. Стили через [data-go], [data-selected].
CSS одной строкой. Начни селектор с локального .class, дальше классы, метки SDK или button a img
input textarea select strong small svg ul ol li. До 6 звеньев. Примеры синтаксиса .order [data-add],
.menu [data-category][data-selected], .link:active. Состояния hover, active, focus-visible,
focus-within, disabled, first-child, last-child, only-child, nth-child(odd/even/число).
display только flex, grid, block, inline, inline-flex, inline-grid, inline-block. Без position,
z-index, overflow, opacity, white-space, !important, переменных, @-правил и внешних ресурсов.
transition для transform, color, background-color, border-color, box-shadow, fill, stroke
с 40–360ms. transform только на :active, :hover, :focus-visible или [data-selected], одна функция
scale(.90–1.09), translateY/X до 6px или rotate до 8deg.
До 128 узлов, 12 уровней, 96 правил, по 12000 символов JSX и CSS.
""" + (
    "Встроенные семейства шрифтов • " + ", ".join(f"'{name}'" for name in MODULE_FONT_FAMILIES)
    + "\nСвойства CSS • " + ", ".join(sorted(CSS_PROPERTIES))
    + "\nФункции CSS • " + ", ".join(sorted(CSS_FUNCTIONS)) + "\n"
)

FRONTEND_REQUIRED = (
    "Обязательно измени видимый исходник frontend, item_frontend или navigation_frontend. "
    "Настройки direction дополняют вёрстку. Верни исходники внутри JSON. "
)
