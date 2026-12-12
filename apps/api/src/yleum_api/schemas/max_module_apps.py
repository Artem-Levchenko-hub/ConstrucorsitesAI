from typing import Annotated, Literal, get_args
from uuid import UUID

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


class CreateModuleProject(StrictInput):
    request_id: UUID
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    composition: ModuleComposition
    appearance: ModuleProjectAppearance | None = None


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


ModuleDesignWorkStage = Literal["generating", "checking", "retrying"]


class ModuleDesignProgress(StrictInput):
    stage: ModuleDesignWorkStage | Literal["accepted", "ready", "ended"] | None
    result_json: str | None = None


InterfaceRole = Literal["customer", "staff", "admin"]
InterfaceSection = ModuleId | Literal["team"]
InterfaceTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]
InterfaceText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]
HomeBlock = Literal["intro", "artwork", "cards", "sections"]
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


ArtShape = Annotated[ArtRectangle | ArtCircle | ArtLine, Field(discriminator="kind")]


class InterfaceArtwork(StrictInput):
    background: Color
    shapes: list[ArtShape] = Field(min_length=1, max_length=28)


class InterfaceCard(StrictInput):
    section: InterfaceSection
    title: InterfaceTitle
    description: InterfaceText | None = None
    tone: Literal["plain", "accent"] = "plain"


class InterfaceFormStep(StrictInput):
    title: InterfaceTitle
    description: InterfaceText | None = None
    fields: Annotated[int, Field(strict=True, ge=1, le=16)]


class ModuleScreenDesign(StrictInput):
    title: InterfaceTitle | None = None
    description: InterfaceText | None = None
    layout: Literal["list", "cards"] | None = None
    artwork: InterfaceArtwork | None = None
    form_steps: list[InterfaceFormStep] | None = Field(default=None, min_length=1, max_length=8)


class ModuleRoleDesign(StrictInput):
    navigation: list[InterfaceSection] = Field(
        default_factory=list, max_length=len(get_args(ModuleId)) + 1,
    )
    home_title: InterfaceTitle | None = None
    home_description: InterfaceText | None = None
    home_layout: Literal["standard", "compact", "sections-first"] = "standard"
    visual_style: InterfaceVisualStyle | None = None
    primary: InterfaceSection | None = None
    primary_label: InterfaceTitle | None = None
    home_blocks: list[HomeBlock] | None = Field(default=None, max_length=4)
    home_artwork: InterfaceArtwork | None = None
    home_cards: list[InterfaceCard] | None = Field(default=None, max_length=4)
    screens: dict[InterfaceSection, ModuleScreenDesign] = Field(default_factory=dict)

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


class ModuleInterfaceState(StrictInput):
    snapshot_id: UUID
    design: ModuleInterfaceDesign
    editable: bool
    requires_module_update: bool = False
    supports_visual_design: bool = False
    supports_form_steps: bool = False
    prepared_design: ModuleInterfaceDesign | None = None


class SuggestModuleInterface(StrictInput):
    brief: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1200)]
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
