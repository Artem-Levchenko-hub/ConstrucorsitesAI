from typing import Annotated, Literal, get_args
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)

ModuleId = Literal[
    "catalog", "cart", "orders", "booking", "payments", "analytics", "assistant",
    "forms", "calculator", "requests", "documents", "resources", "ai_tasks", "reminders",
]
IntegrationId = Literal["max-notifications", "yookassa", "moysklad", "iiko"]
PresetId = Literal["retail", "beauty", "cafe"]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
MODULE_THEME_PREFIX = "module-theme:v1:"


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


class ModuleTheme(StrictInput):
    """The appearance editor can submit only presentation values through this schema."""

    accent: Color
    surface: Color
    radius: Literal[4, 8, 12, 16, 20]
    font: Literal["system", "sans", "serif"]

    @model_validator(mode="after")
    def readable_colors(self) -> "ModuleTheme":
        if _contrast(self.accent, "#ffffff") < 4.5 or _contrast(self.surface, "#17201d") < 4.5:
            raise ValueError("Цвета должны сохранять контраст текста")
        return self


def _contrast(first: str, second: str) -> float:
    def luminance(color: str) -> float:
        values = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        return sum(
            weight * (value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
            for weight, value in zip((0.2126, 0.7152, 0.0722), values, strict=True)
        )

    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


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


class SuggestModuleTheme(StrictInput):
    brief: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=600)]
    request_id: UUID


InterfaceRole = Literal["customer", "staff", "admin"]
InterfaceSection = ModuleId | Literal["team"]
InterfaceTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]
InterfaceText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)
]


class ModuleScreenDesign(StrictInput):
    title: InterfaceTitle | None = None
    description: InterfaceText | None = None
    layout: Literal["list", "cards"] | None = None


class ModuleRoleDesign(StrictInput):
    navigation: list[InterfaceSection] = Field(
        default_factory=list, max_length=len(get_args(ModuleId)) + 1,
    )
    home_title: InterfaceTitle | None = None
    home_description: InterfaceText | None = None
    home_layout: Literal["standard", "compact", "sections-first"] = "standard"
    primary: InterfaceSection | None = None
    primary_label: InterfaceTitle | None = None
    screens: dict[InterfaceSection, ModuleScreenDesign] = Field(default_factory=dict)

    @field_validator("navigation")
    @classmethod
    def unique_navigation(cls, value: list[InterfaceSection]) -> list[InterfaceSection]:
        if len(set(value)) != len(value):
            raise ValueError("Разделы в навигации не должны повторяться")
        return value


class ModuleInterfaceDesign(StrictInput):
    roles: dict[InterfaceRole, ModuleRoleDesign] = Field(default_factory=dict)


class ModuleInterfaceState(StrictInput):
    snapshot_id: UUID
    design: ModuleInterfaceDesign
    editable: bool
    requires_module_update: bool = False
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
    task: Literal["module_chat_v1"]
    history: list[AssistantTurn] = Field(default_factory=list, max_length=8)
