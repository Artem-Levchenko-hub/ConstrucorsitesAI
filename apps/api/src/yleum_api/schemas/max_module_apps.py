import math
import re
from typing import Annotated, Literal, get_args
from uuid import UUID

from fontTools.pens.areaPen import AreaPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.pointInsidePen import PointInsidePen
from fontTools.pens.recordingPen import RecordingPen
from fontTools.svgLib.path import parse_path
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from yleum_api.schemas.max_frontend import FrontendSource
from yleum_api.sections.palettes import contrast_ratio
from yleum_api.services.max_module_appearance import PALETTE_IDS, TYPOGRAPHY_IDS

ModuleId = Literal[
    "catalog", "cart", "orders", "booking", "payments", "analytics", "assistant",
    "forms", "calculator", "requests", "documents", "resources", "ai_tasks", "reminders",
]
IntegrationId = Literal["max-notifications", "yookassa", "moysklad", "iiko"]
PresetId = Literal["retail", "beauty", "cafe"]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
MODULE_THEME_PREFIX = "module-theme:v1:"
MODULE_CATALOG_THEME_PREFIX = "module-theme:v2:"
CatalogId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")]
ModuleCatalogStatus = Literal["legacy", "supported", "needs_update", "unavailable"]


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ModuleComposition(StrictInput):
    preset: PresetId
    modules: Annotated[list[ModuleId], Field(min_length=1, max_length=len(get_args(ModuleId)))]
    integrations: Annotated[list[IntegrationId], Field(max_length=4)] = Field(default_factory=list)

    @field_validator("modules", "integrations")
    @classmethod
    def unique_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values):
            raise ValueError("У каждой позиции должен быть уникальный идентификатор")
        return values


class ModuleAppearance(StrictInput):
    palette_id: CatalogId | None = None
    typography_id: CatalogId | None = None

    @field_validator("palette_id")
    @classmethod
    def known_palette(cls, value: str | None) -> str | None:
        if value is not None and value not in PALETTE_IDS:
            raise ValueError("Цветовая палитра отсутствует в каталоге")
        return value

    @field_validator("typography_id")
    @classmethod
    def known_typography(cls, value: str | None) -> str | None:
        if value is not None and value not in TYPOGRAPHY_IDS:
            raise ValueError("Шрифты отсутствуют в каталоге")
        return value

    @property
    def uses_catalog(self) -> bool:
        return self.palette_id is not None or self.typography_id is not None


class ModuleTheme(ModuleAppearance):
    """The appearance editor can submit only presentation values through this schema."""

    accent: Color
    surface: Color
    radius: Literal[4, 8, 12, 16, 20]
    font: Literal["system", "sans", "serif"]
    legacy: Literal["none", "colors", "font", "both"] | None = None

    @model_validator(mode="after")
    def readable_colors(self) -> "ModuleTheme":
        _check_readable_colors(self.accent, self.surface)
        return self


def _check_readable_colors(accent: str, surface: str) -> None:
    if contrast_ratio(accent, "#ffffff") < 4.5 or contrast_ratio(surface, "#17201d") < 4.5:
        raise ValueError("Цвета должны сохранять контраст текста")


class ModuleCustomColors(StrictInput):
    accent: Color
    surface: Color

    @model_validator(mode="after")
    def readable_colors(self) -> "ModuleCustomColors":
        _check_readable_colors(self.accent, self.surface)
        return self


class ModuleProjectAppearance(ModuleAppearance):
    custom_colors: ModuleCustomColors | None = None

    @model_validator(mode="after")
    def one_palette(self) -> "ModuleProjectAppearance":
        if self.palette_id is not None and self.custom_colors is not None:
            raise ValueError("Выберите готовую палитру или свои цвета")
        return self

    def apply_to(self, preset: ModuleTheme) -> ModuleTheme:
        colors = self.custom_colors
        return preset.model_copy(update={
            "palette_id": self.palette_id, "typography_id": self.typography_id,
            "legacy": "colors" if colors else "none",
            **(colors.model_dump() if colors else {}),
        })

    @classmethod
    def from_theme(cls, theme: ModuleTheme) -> "ModuleProjectAppearance":
        colors = (
            ModuleCustomColors(accent=theme.accent, surface=theme.surface)
            if theme.legacy == "colors" and theme.palette_id is None else None
        )
        return cls(
            palette_id=theme.palette_id,
            typography_id=theme.typography_id,
            custom_colors=colors,
        )


def encode_module_theme(theme: ModuleTheme, *, default_radius: int | None = None) -> str:
    if not theme.uses_catalog:
        if theme.legacy == "none" and theme.radius == default_radius:
            return ""
        if theme.legacy in (None, "both"):
            values = theme.model_dump_json(exclude={"legacy"}, exclude_none=True)
            return MODULE_THEME_PREFIX + values
    return MODULE_CATALOG_THEME_PREFIX + theme.model_dump_json(exclude_none=True)


def decode_module_theme(source: str) -> ModuleTheme | None:
    for prefix in (MODULE_THEME_PREFIX, MODULE_CATALOG_THEME_PREFIX):
        if source.startswith(prefix):
            try:
                theme = ModuleTheme.model_validate_json(source.removeprefix(prefix))
            except ValidationError:
                return None
            extended = theme.uses_catalog or theme.legacy is not None
            if extended == (prefix == MODULE_CATALOG_THEME_PREFIX):
                return theme
    return None


class ModuleInstallPlan(StrictInput):
    schema_version: Literal[1] = 1
    composition: ModuleComposition
    install_order: tuple[ModuleId, ...]
    roles: tuple[Literal["customer"], Literal["staff"], Literal["admin"]] = (
        "customer",
        "staff",
        "admin",
    )


InterfaceTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]
InterfaceHomeDescription = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
]


class CreateModuleProject(StrictInput):
    request_id: UUID
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    composition: ModuleComposition
    appearance: ModuleProjectAppearance | None = None
    home_title: InterfaceTitle | None = None
    home_description: InterfaceHomeDescription | None = None


ModuleInstallState = Literal["pending", "preparing", "capacity", "interrupted", "failed", "ready"]


class ModuleProjectPublic(StrictInput):
    id: UUID
    name: str
    composition: ModuleComposition
    state: ModuleInstallState
    snapshot_id: UUID | None = None


class ModuleCatalogItem(StrictInput):
    id: UUID
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(max_length=1200)
    price_minor: int = Field(ge=0, le=1_000_000_000)
    in_stock: int = Field(ge=0, le=1_000_000)
    category: str = Field(default="", max_length=48)
    photo: str = Field(default="", max_length=2048)
    bookable: bool = False
    kind: Literal["product", "service"] | None = None


class ModuleCatalogPage(StrictInput):
    items: list[ModuleCatalogItem] = Field(max_length=30)
    next_cursor: UUID | None = None


class PrepareModuleUpdate(StrictInput):
    request_id: UUID
    expected_snapshot_id: UUID
    composition: ModuleComposition


class ApplyModuleUpdate(StrictInput):
    expected_snapshot_id: UUID
    report_revision: int = Field(ge=1)


class ModuleInstallBinding(StrictInput):
    workspace_id: UUID
    project_id: UUID
    owner_id: UUID
    snapshot_id: UUID
    commit_sha: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]
    source_revision: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class ModuleInstallReceipt(StrictInput):
    binding: ModuleInstallBinding
    state: ModuleInstallState
    fencing_epoch: int | None = Field(default=None, gt=0)
    provider_ref: str | None = None


class ModuleThemeState(StrictInput):
    theme: ModuleTheme
    version: int = Field(ge=1)


class ModuleCatalogChoices(StrictInput):
    palette_ids: tuple[str, ...]
    typography_ids: tuple[str, ...]


class ModuleThemeView(ModuleThemeState):
    supports_catalog: bool
    catalog_status: ModuleCatalogStatus
    catalog_choices: ModuleCatalogChoices | None = None


class SuggestModuleTheme(StrictInput):
    brief: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=600)]
    request_id: UUID


ModuleDesignWorkStage = Literal[
    "generating", "checking", "retrying", "images", "rendering", "reviewing", "rechecking",
]


class ModuleDesignProgress(StrictInput):
    stage: ModuleDesignWorkStage | Literal["accepted", "ready", "ended"] | None
    result_json: str | None = None


InterfaceRole = Literal["customer", "staff", "admin"]
InterfaceSection = ModuleId | Literal["team"]
InterfaceText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
HomeBlock = Literal["intro", "artwork", "cards", "sections", "action"]
ScreenBlock = Literal["top", "intro", "body", "artwork", "module", "bottom"]
FormBlock = Literal["fields", "total", "actions"]
FormFieldNumber = Annotated[int, Field(strict=True, ge=1, le=16)]
FormFieldName = Annotated[str, StringConstraints(
    strict=True, strip_whitespace=True, min_length=1, max_length=120,
)]
InterfaceVisualStyle = Literal["editorial", "gallery", "poster"]
ArtCoordinate = Annotated[int, Field(strict=True, ge=0, le=320)]
ArtSize = Annotated[int, Field(strict=True, ge=1, le=320)]


class ArtRectangle(StrictInput):
    kind: Literal["rect"]
    x: ArtCoordinate
    y: ArtCoordinate
    width: ArtSize
    height: ArtSize
    radius: ArtCoordinate = 0
    color: Color


class ArtCircle(StrictInput):
    kind: Literal["circle"]
    x: ArtCoordinate
    y: ArtCoordinate
    radius: ArtSize
    color: Color


class ArtLine(StrictInput):
    kind: Literal["line"]
    points: list[tuple[ArtCoordinate, ArtCoordinate]] = Field(min_length=2, max_length=16)
    width: Annotated[int, Field(strict=True, ge=1, le=18)]
    color: Color


_PATH_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def _visible_fill(contour: RecordingPen) -> bool:
    area = AreaPen()
    contour.replay(area)
    if not math.isfinite(area.value) or area.value == 0:
        return False
    bounds = BoundsPen(None)
    contour.replay(bounds)
    x0, y0, x1, y1 = bounds.bounds
    if x0 >= 320 or x1 <= 0 or y0 >= 160 or y1 <= 0:
        return False
    if any(0 <= x <= 320 and 0 <= y <= 160 for _, points in contour.value for x, y in points[-1:]):
        return True
    # A contour with all vertices outside the view may still cover it.
    center = ((max(x0, 0) + min(x1, 320)) / 2, (max(y0, 0) + min(y1, 160)) / 2)
    inside = PointInsidePen(None, center)
    contour.replay(inside)
    return bool(inside.getResult())


class VectorPath(StrictInput):
    d: Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=4, max_length=900,
        pattern=r"^[Mm][MmLlHhVvCcSsQqTtAaZz0-9., +\-]*$",
    )]

    @staticmethod
    def commands(value: str) -> RecordingPen:
        # FontTools separates compact arc flags, but tolerates stray separators
        # that make a browser stop drawing the path.
        if re.search(r"[a-zA-Z] *,|, *(?:,|[a-zA-Z]|$)", value) or re.search(
            r"[.+-]", _PATH_NUMBER.sub("", value),
        ):
            raise ValueError("Проверьте разделители контура")
        drawing = RecordingPen()
        try:
            parse_path(value, drawing)
            return drawing
        except (ArithmeticError, IndexError, ValueError, AssertionError) as exc:
            raise ValueError("Не удалось прочитать контур") from exc


class ArtPath(VectorPath):
    kind: Literal["path"]
    color: Color

    @field_validator("d")
    @classmethod
    def drawing_commands(cls, value: str) -> str:
        drawing = cls.commands(value)
        try:
            # Opposite winding in independent subpaths must not cancel their areas.
            contour = RecordingPen()
            for op, args in drawing.value:
                if op in ("closePath", "endPath"):
                    contour.closePath()  # SVG also fills open contours.
                    if _visible_fill(contour):
                        return value
                    contour = RecordingPen()
                else:
                    contour.value.append((op, args))
        except (ArithmeticError, IndexError, ValueError, AssertionError) as exc:
            raise ValueError("Не удалось прочитать контур") from exc
        raise ValueError("У контура нет заливки на холсте")


ArtShape = Annotated[ArtRectangle | ArtCircle | ArtLine | ArtPath, Field(discriminator="kind")]
ArtShapes = Annotated[list[ArtShape], Field(min_length=1, max_length=28)]


ImageKind = Literal["photo", "illustration", "cutout"]


class InterfaceImage(StrictInput):
    kind: ImageKind
    url: Annotated[str, StringConstraints(pattern=(
        r"^https://yleum\.ru/minio/omnia-images/"
        r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/[0-9a-f]{32}\.png$"
    ))]


class InterfaceArtwork(StrictInput):
    background: Color
    shapes: ArtShapes
    image: InterfaceImage | None = None


class ActionMotion(StrictInput):
    rotate: Annotated[int, Field(strict=True, ge=-35, le=35)]
    rise: Annotated[int, Field(strict=True, ge=-16, le=16)]
    scale: Annotated[float, Field(strict=True, ge=0.85, le=1.15)]
    duration_ms: Annotated[int, Field(strict=True, ge=250, le=1800)]


class InterfaceActionArt(StrictInput):
    shapes: ArtShapes
    motion: ActionMotion | None = None
    image: InterfaceImage | None = None

    @field_validator("shapes")
    @classmethod
    def visible_action(cls, shapes: ArtShapes) -> ArtShapes:
        for shape in shapes:
            if isinstance(shape, ArtPath):
                return shapes
            if isinstance(shape, ArtLine):
                if len(set(shape.points)) > 1 and min(y for _, y in shape.points) < 160:
                    return shapes
            elif isinstance(shape, ArtCircle):
                if shape.y - shape.radius < 160:
                    return shapes
            elif shape.x < 320 and shape.y < 160:
                return shapes
        raise ValueError("Нарисуйте кнопку внутри холста 320×160")


class InterfaceCard(StrictInput):
    section: InterfaceSection
    title: InterfaceTitle
    description: InterfaceText | None = None
    tone: Literal["plain", "accent"] = "plain"


class InterfaceFormStep(StrictInput):
    title: InterfaceTitle
    description: InterfaceText | None = None
    fields: Annotated[int, Field(strict=True, ge=1, le=16)]


DirectionFont = Literal["sans", "serif", "mono", "condensed", "rounded", "display"]
DirectionComposition = Literal["atelier", "journal", "studio"]
TextAlignment = Literal["left", "center", "right"]
ActionAlignment = Literal["left", "center", "right", "stretch"]
CornerRadius = Annotated[int, Field(strict=True, ge=0, le=40)]
ShadowOffset = Annotated[int, Field(strict=True, ge=-8, le=8)]
ColumnCount = Annotated[int, Field(strict=True, ge=1, le=2)]
Corners = tuple[CornerRadius, CornerRadius, CornerRadius, CornerRadius]
Stroke = Annotated[int, Field(strict=True, ge=0, le=5)]
Weight = Annotated[int, Field(strict=True, ge=400, le=1000)]


class VisualPart(StrictInput):
    fill: Color | None = None
    ink: Color | None = None
    outline: Color | None = None
    stroke: Stroke | None = None
    edge: Literal["solid", "dashed", "dotted", "double"] | None = None
    corners: Corners | None = None
    font: DirectionFont | None = None
    weight: Weight | None = None


class VisualParts(StrictInput):
    header: VisualPart | None = None
    navigation: VisualPart | None = None
    selected: VisualPart | None = None
    action: VisualPart | None = None
    field: VisualPart | None = None
    price: VisualPart | None = None
    status: VisualPart | None = None


class FormAppearance(StrictInput):
    columns: ColumnCount | None = None
    action_align: ActionAlignment | None = None
    action_width: Annotated[int, Field(strict=True, ge=40, le=100)] | None = None
    gap: Annotated[int, Field(strict=True, ge=6, le=28)] | None = None
    padding: Annotated[int, Field(strict=True, ge=0, le=28)] | None = None
    surface: Literal["plain", "panel", "outline", "tinted"] | None = None
    field_style: Literal["outline", "filled", "underline"] | None = None


class VisualDirection(StrictInput):
    """Only presentation values. A section inherits omitted values from its role."""

    composition: DirectionComposition | None = None
    paper: Color | None = None
    ink: Color | None = None
    surface: Color | None = None
    accent: Color | None = None
    outline: Color | None = None
    shadow_color: Color | None = None
    font: DirectionFont | None = None
    heading_font: DirectionFont | None = None
    heading_size: Annotated[int, Field(strict=True, ge=22, le=60)] | None = None
    heading_weight: Weight | None = None
    tracking: Annotated[int, Field(strict=True, ge=-5, le=10)] | None = None
    uppercase: Annotated[bool, Field(strict=True)] | None = None
    align: TextAlignment | None = None
    stroke: Stroke | None = None
    radius: CornerRadius | None = None
    card_corners: Corners | None = None
    parts: VisualParts | None = None
    form: FormAppearance | None = None
    catalog_action: ActionAlignment | None = None
    texture: Literal["dots", "grid", "stripes", "none"] | None = None
    rhythm: Literal["equal", "lead", "alternate"] | None = None
    button_radius: Annotated[int, Field(strict=True, ge=0, le=48)] | None = None
    gap: Annotated[int, Field(strict=True, ge=6, le=28)] | None = None
    padding: Annotated[int, Field(strict=True, ge=8, le=28)] | None = None
    shadow_x: ShadowOffset | None = None
    shadow_y: ShadowOffset | None = None
    shadow_blur: Annotated[int, Field(strict=True, ge=0, le=32)] | None = None
    columns: ColumnCount | None = None
    enter: Literal["rise", "slide", "fade", "none"] | None = None
    press: Literal["push", "lift", "tilt", "none"] | None = None
    duration_ms: Annotated[int, Field(strict=True, ge=100, le=900)] | None = None


class VisualComponent(StrictInput):
    slot: Literal["top", "body", "bottom"]
    title: InterfaceTitle
    eyebrow: InterfaceTitle | None = None
    caption: InterfaceText | None = None
    artwork: InterfaceArtwork | None = None
    art_position: Literal["top", "left", "right", "bottom"] = "top"
    background: Color | None = None
    ink: Color | None = None
    align: TextAlignment | None = None
    span: ColumnCount = 2
    radius: CornerRadius | None = None
    tilt: Annotated[int, Field(strict=True, ge=-5, le=5)] | None = None


ElementId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,31}$")]
LayoutGap = Literal["tight", "normal", "airy"]


LayoutOffset = Annotated[int, Field(strict=True, ge=-12, le=12)]


class LayoutShadow(StrictInput):
    x: LayoutOffset
    y: LayoutOffset
    blur: Annotated[int, Field(strict=True, ge=0, le=32)]
    color: Color


class LayoutStyle(VisualPart):
    """Local styling for authored elements, independent of the app's base theme."""

    size: Annotated[int, Field(strict=True, ge=12, le=64)] | None = None
    padding: Annotated[int, Field(strict=True, ge=0, le=40)] | None = None
    gap: Annotated[int, Field(strict=True, ge=0, le=48)] | None = None
    tracking: Annotated[int, Field(strict=True, ge=-5, le=15)] | None = None
    width: Annotated[int, Field(strict=True, ge=25, le=100)] | None = None
    anchor: TextAlignment | None = None
    height: Annotated[int, Field(strict=True, ge=0, le=400)] | None = None
    valign: Literal["top", "center", "bottom"] | None = None
    pill: bool | None = None
    fade: Color | None = None
    angle: Annotated[int, Field(strict=True, ge=0, le=360)] | None = None
    shadow: LayoutShadow | None = None
    art: list[ArtPath] | None = Field(default=None, min_length=1, max_length=8)


class StyledProps(StrictInput):
    style: LayoutStyle | None = None


class StackProps(StyledProps):
    gap: LayoutGap = "normal"
    surface: Literal["plain", "card", "tint"] = "plain"


class GridProps(StyledProps):
    gap: LayoutGap = "normal"
    split: Annotated[int, Field(strict=True, ge=25, le=75)] | None = None


GridUnit = Annotated[int, Field(strict=True, ge=1, le=12)]
GridSpan = Annotated[int, Field(strict=True, ge=3, le=12)]


class CanvasProps(StyledProps):
    cells: list[tuple[GridUnit, GridUnit, GridSpan, GridUnit]] = Field(min_length=1, max_length=12)
    row_height: Annotated[int, Field(strict=True, ge=16, le=80)] = 32


class TextProps(StyledProps):
    value: InterfaceText
    variant: Literal["heading", "body", "caption"] = "body"
    align: TextAlignment = "left"


class LinkProps(StyledProps):
    section: InterfaceSection
    label: InterfaceTitle
    tone: Literal["plain", "accent", "outline", "bare"] = "plain"


class IconProps(VectorPath):
    size: Annotated[int, Field(strict=True, ge=12, le=96)] = 24
    color: Color | None = None
    stroke: Stroke = 2
    align: TextAlignment = "left"

    @field_validator("d")
    @classmethod
    def icon_commands(cls, value: str) -> str:
        pen = BoundsPen(None)
        try:
            cls.commands(value).replay(pen)
        except (ArithmeticError, IndexError, ValueError, AssertionError) as exc:
            raise ValueError("Не удалось прочитать значок") from exc
        if not pen.bounds or not all(-24 <= point <= 48 for point in pen.bounds):
            raise ValueError("Проверьте размер значка на холсте 24 × 24")
        return value


class SlotProps(StrictInput):
    name: HomeBlock | ScreenBlock


class StackElement(StrictInput):
    type: Literal["Stack"]
    props: StackProps
    children: list[ElementId] = Field(min_length=1, max_length=31)


class GridElement(StrictInput):
    type: Literal["Grid"]
    props: GridProps
    children: list[ElementId] = Field(min_length=2, max_length=8)


class CanvasElement(StrictInput):
    type: Literal["Canvas"]
    props: CanvasProps
    children: list[ElementId] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def check_cells(self) -> "CanvasElement":
        if len(self.children) != len(self.props.cells):
            raise ValueError("Для каждого элемента Canvas нужна одна область")
        occupied: set[tuple[int, int]] = set()
        for x, y, width, height in self.props.cells:
            if x + width > 13 or y + height > 13:
                raise ValueError("Область выходит за границы Canvas 12 × 12")
            area = {(i, j) for i in range(x, x + width) for j in range(y, y + height)}
            if occupied & area:
                raise ValueError("Области Canvas не должны перекрываться")
            occupied.update(area)
        return self


class LeafElement(StrictInput):
    children: list[ElementId] = Field(default_factory=list, max_length=0)


class TextElement(LeafElement):
    type: Literal["Text"]
    props: TextProps


class IconElement(LeafElement):
    type: Literal["Icon"]
    props: IconProps


class LinkElement(StrictInput):
    type: Literal["Link"]
    props: LinkProps
    children: list[ElementId] = Field(default_factory=list, max_length=31)


class SlotElement(LeafElement):
    type: Literal["Slot"]
    props: SlotProps


LayoutElement = Annotated[
    StackElement | GridElement | CanvasElement | TextElement
    | IconElement | LinkElement | SlotElement,
    Field(discriminator="type"),
]


class ModuleLayoutSpec(StrictInput):
    """A bounded json-render tree. Slots are owned by the installed app."""

    root: ElementId
    elements: dict[ElementId, LayoutElement] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def check_tree(self) -> "ModuleLayoutSpec":
        if not isinstance(self.elements.get(self.root), StackElement):
            raise ValueError("Корень макета должен быть Stack")
        visited: set[str] = set()
        slots: set[str] = set()
        pending: list[tuple[str, int, str | None, bool]] = [(self.root, 1, None, False)]
        while pending:
            key, depth, grid, in_link = pending.pop()
            node = self.elements.get(key)
            if node is None or key in visited or depth > 5:
                raise ValueError("Проверьте связи и глубину макета")
            visited.add(key)
            if in_link and (
                isinstance(node, LinkElement)
                or (isinstance(node, SlotElement) and node.props.name != "artwork")
            ):
                raise ValueError("Ссылка не может содержать другие действия или рабочие блоки")
            if isinstance(node, SlotElement):
                if node.props.name in slots:
                    raise ValueError("Блок приложения можно разместить только один раз")
                slots.add(node.props.name)
            if isinstance(node, (GridElement, CanvasElement)):
                if grid:
                    raise ValueError("Для сетки и рабочих блоков нужна полная ширина экрана")
                grid = node.type
            if grid and isinstance(node, SlotElement) and node.props.name != "artwork":
                if grid != "Canvas" or node.props.name != "action":
                    raise ValueError("Для сетки и рабочих блоков нужна полная ширина экрана")
            link = in_link or isinstance(node, LinkElement)
            pending.extend((child, depth + 1, grid, link) for child in node.children)
        if len(visited) != len(self.elements):
            raise ValueError("Все элементы должны входить в макет")
        return self

    def check_slots(self, *, home: bool) -> None:
        names = {
            node.props.name for node in self.elements.values() if isinstance(node, SlotElement)
        }
        allowed = get_args(HomeBlock) if home else get_args(ScreenBlock)
        if not names.issubset(allowed):
            raise ValueError("Проверьте блоки экрана")
        if home and "action" not in names and not any(
            isinstance(node, LinkElement) for node in self.elements.values()
        ):
            raise ValueError("На главной нужен переход через Link или Slot action")
        if not home and "module" not in names:
            raise ValueError("Проверьте блоки экрана. Обязательный блок — module")


class InterfacePresentation(StrictInput):
    frontend: FrontendSource | None = None
    direction: VisualDirection | None = None
    components: list[VisualComponent] | None = Field(default=None, min_length=1, max_length=6)
    spec: ModuleLayoutSpec | None = None


class ModuleScreenDesign(InterfacePresentation):
    item_frontend: FrontendSource | None = None

    @model_validator(mode="after")
    def check_frontend(self) -> "ModuleScreenDesign":
        if self.frontend:
            self.frontend.check("screen")
        if self.item_frontend:
            self.item_frontend.check("item")
        return self

    nav_label: str | None = Field(
        default=None, min_length=1, max_length=24, pattern=r"^\S(?:.*\S)?$"
    )
    title: InterfaceTitle | None = None
    description: InterfaceText | None = None
    layout: Literal["list", "cards"] | None = None
    artwork: InterfaceArtwork | None = None
    screen_blocks: list[ScreenBlock] | None = Field(
        default=None, min_length=1, max_length=len(get_args(ScreenBlock)),
    )
    form_steps: list[InterfaceFormStep] | None = Field(default=None, min_length=1, max_length=8)
    form_blocks: list[FormBlock] | None = Field(
        default=None, min_length=1, max_length=len(get_args(FormBlock)),
    )
    field_order: list[FormFieldNumber] | list[FormFieldName] | None = Field(
        default=None, min_length=1, max_length=16,
    )

    @field_validator("spec")
    @classmethod
    def screen_spec(cls, spec: ModuleLayoutSpec | None) -> ModuleLayoutSpec | None:
        if spec:
            spec.check_slots(home=False)
        return spec

    @field_validator("screen_blocks", "form_blocks", "field_order")
    @classmethod
    def unique_screen_order(
        cls, value: list[str] | list[int] | None,
    ) -> list[str] | list[int] | None:
        if value is not None:
            keys = {item.lower() if isinstance(item, str) else item for item in value}
            if len(keys) != len(value):
                raise ValueError("Элементы в порядке отображения не должны повторяться")
        return value


class ModuleRoleDesign(InterfacePresentation):
    navigation_frontend: FrontendSource | None = None

    @field_validator("navigation_frontend")
    @classmethod
    def check_navigation(cls, value: FrontendSource | None) -> FrontendSource | None:
        if value:
            value.check("navigation")
        return value

    @field_validator("frontend")
    @classmethod
    def check_frontend(cls, value: FrontendSource | None) -> FrontendSource | None:
        if value:
            value.check("home")
        return value

    navigation_position: Literal["bottom", "top", "floating"] = "bottom"
    navigation: list[InterfaceSection] = Field(
        default_factory=list, max_length=len(get_args(ModuleId)) + 1,
    )
    home_title: InterfaceTitle | None = None
    home_description: InterfaceHomeDescription | None = None
    home_layout: Literal["standard", "compact", "sections-first", "direct"] = "standard"
    visual_style: InterfaceVisualStyle | None = None
    primary: InterfaceSection | None = None
    primary_label: InterfaceTitle | None = None
    primary_art: InterfaceActionArt | None = None
    home_blocks: list[HomeBlock] | None = Field(default=None, max_length=len(get_args(HomeBlock)))
    home_artwork: InterfaceArtwork | None = None
    home_cards: list[InterfaceCard] | None = Field(default=None, max_length=4)
    screens: dict[InterfaceSection, ModuleScreenDesign] = Field(default_factory=dict)

    @field_validator("spec")
    @classmethod
    def home_spec(cls, spec: ModuleLayoutSpec | None) -> ModuleLayoutSpec | None:
        if spec:
            spec.check_slots(home=True)
        return spec

    @field_validator("navigation")
    @classmethod
    def unique_navigation(cls, value: list[InterfaceSection]) -> list[InterfaceSection]:
        if len(set(value)) != len(value):
            raise ValueError("Разделы в навигации не должны повторяться")
        return value

    @field_validator("home_blocks")
    @classmethod
    def unique_home_blocks(cls, value: list[HomeBlock] | None) -> list[HomeBlock] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Блоки главного экрана не должны повторяться")
        return value


class ModuleInterfaceDesign(StrictInput):
    roles: dict[InterfaceRole, ModuleRoleDesign] = Field(default_factory=dict)


class VisualCheck(StrictInput):
    status: Literal["kept", "improved", "original", "unavailable"]
    screens: int = Field(ge=0)
    total: int = Field(ge=0)
    comment: str | None = Field(default=None, max_length=300)


class DesignComment(StrictInput):
    """Editorial copy for the conversation only. Never part of an installed design."""

    explanation: str | None = None
    visual_check: VisualCheck | None = None

    @field_validator("explanation", mode="before")
    @classmethod
    def short_comment(cls, value: object) -> str | None:
        if not isinstance(value, str):
            return None
        text = " ".join(value.split())
        return (text[:357] + "…" if len(text) > 360 else text) or None


class ModuleInterfaceReply(ModuleInterfaceDesign, DesignComment):
    pass


class ModuleInterfaceIdea(DesignComment):
    title: InterfaceTitle
    design: ModuleInterfaceDesign


class ModuleInterfaceIdeas(StrictInput):
    choices: list[ModuleInterfaceIdea] = Field(min_length=2, max_length=2)


class ModuleInterfaceState(StrictInput):
    snapshot_id: UUID
    design: ModuleInterfaceDesign
    editable: bool
    requires_module_update: bool = False
    supports_visual_design: bool = False
    supports_frontend: bool = False
    custom_module_styles: bool = False
    supports_form_steps: bool = False
    prepared_design: ModuleInterfaceDesign | None = None
    prepared_snapshot_id: UUID | None = None


class CatalogLayoutHint(StrictInput):
    """Sizing cues from the current preview. Never a source of app data."""

    sample_size: int = Field(ge=1, le=100)
    photos: int = Field(ge=0, le=100)
    services: int = Field(ge=0, le=100)
    longest_name: int = Field(ge=1, le=120)
    longest_price: int = Field(ge=1, le=24)


class InterfaceChat(StrictInput):
    catalog_hint: CatalogLayoutHint | None = None
    generate_frontend: bool = False
    fresh_start: bool = False
    role: InterfaceRole = "customer"
    section: InterfaceSection | None = None
    base: ModuleInterfaceDesign | None = None


class SuggestModuleInterface(StrictInput):
    brief: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1200)]
    ideas: bool = False
    chat: InterfaceChat | None = None
    request_id: UUID
    expected_snapshot_id: UUID


class PrepareModuleInterface(StrictInput):
    expected_snapshot_id: UUID
    request_id: UUID
    design: ModuleInterfaceDesign


AssistantProvider = Literal["aitunnel", "llmgw"]


class AssistantProfile(StrictInput):
    provider: AssistantProvider
    model: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:/-]{1,120}$")]
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    enabled: bool = True


class AssistantSettingsUpdate(AssistantProfile):
    api_key: SecretStr | None = Field(default=None, repr=False, min_length=8, max_length=512)


class AssistantSettings(StrictInput):
    profile: AssistantProfile | None
    key_saved: bool


class AssistantTurn(StrictInput):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class AssistantContext(StrictInput):
    turn_id: UUID | None = None
    recover_only: bool = False
    task: Literal["module_chat_v1"]
    history: list[AssistantTurn] = Field(default_factory=list, max_length=8)
