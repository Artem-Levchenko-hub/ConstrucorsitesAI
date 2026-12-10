"""First-party builder analytics wire format. No arbitrary dimensions or client timestamps."""

from datetime import date, datetime
from typing import ClassVar, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, StrictBool, model_validator

Route = Literal[
    "landing",
    "pricing",
    "register",
    "login",
    "oauth_complete",
    "projects",
    "builder",
    "project",
    "management",
    "publish",
    "billing",
    "account",
    "help",
    "company",
    "onboarding",
]
RegistrationSource = Literal["email", "vk", "yandex", "guest_upgrade"]
SOURCES: tuple[RegistrationSource, ...] = ("email", "vk", "yandex", "guest_upgrade")

_ACQUISITION = frozenset(
    {"start_builder", "open_signup", "open_pricing", "open_login", "choose_plan"}
)
_AUTH = frozenset(
    {"submit_signup", "start_vk", "start_yandex", "open_signup", "open_login", "submit_login"}
)
_PROJECT = frozenset(
    {
        "open_preview",
        "open_management",
        "open_publish",
        "publish_project",
        "edit_design",
        "open_appearance",
        "open_modules",
        "open_documents",
        "open_bot",
        "save_settings",
        "prepare_design",
        "apply_design",
        "apply_update",
        "cancel_update",
        "choose_palette",
        "choose_typography",
    }
)
_PUBLIC = frozenset({"start_builder", "open_signup", "open_pricing", "open_login"})
_BUILDER = frozenset(
    {
        "next_step",
        "previous_step",
        "select_preset",
        "select_module",
        "open_preview",
        "create_project",
        "stage_basics",
        "stage_modules",
        "stage_addons",
        "stage_appearance",
        "stage_preview",
        "preset_retail",
        "preset_beauty",
        "preset_cafe",
        "module_catalog",
        "module_cart",
        "module_orders",
        "module_booking",
        "module_payments",
        "module_analytics",
        "module_assistant",
        "module_forms",
        "module_calculator",
        "module_requests",
        "module_documents",
        "module_resources",
        "module_ai_tasks",
        "module_reminders",
        "integration_max_notifications",
        "integration_yookassa",
        "integration_moysklad",
        "integration_iiko",
        "choose_palette",
        "choose_typography",
    }
)
_COMMON = frozenset({"other_button", "other_link", "other_form", "other_choice", "expand_section"})


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID4
    route: Route
    action: Literal["view", "click"]
    target: str = Field(strict=True, min_length=1, max_length=32)
    clicks: ClassVar[dict[str, frozenset[str]]] = {
        "landing": _ACQUISITION | {"view_example", "open_help", "open_company"},
        "pricing": _ACQUISITION,
        "register": _AUTH,
        "login": _AUTH,
        "oauth_complete": _AUTH,
        "projects": frozenset({"start_builder", "open_project"}),
        "project": _PROJECT,
        "management": _PROJECT,
        "publish": _PROJECT,
        "builder": _BUILDER,
        "help": _PUBLIC,
        "company": _PUBLIC,
        "onboarding": _PUBLIC,
        "billing": frozenset({"choose_plan"}),
        "account": frozenset({"open_billing"}),
    }

    @model_validator(mode="after")
    def valid_target(self) -> "Event":
        if self.action == "view" and self.target == "page":
            return self
        if self.action == "click" and (
            self.target in self.clicks[self.route] or self.target in _COMMON
        ):
            return self
        raise ValueError("Unknown metric")


class EventBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    consent: StrictBool
    session_id: UUID4
    events: list[Event] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def consent_and_distinct_ids(self) -> "EventBatch":
        if not self.consent or len({event.id for event in self.events}) != len(self.events):
            raise ValueError("Unsupported event batch")
        return self


class Totals(BaseModel):
    sessions: int
    views: int
    clicks: int
    registrations: int


class Daily(Totals):
    date: date


class Page(BaseModel):
    route: Route
    views: int
    sessions: int


class Action(BaseModel):
    route: Route
    target: str
    clicks: int


class Stage(BaseModel):
    stage: Literal["landing_view", "signup_open", "signup_submit"]
    sessions: int


class Source(BaseModel):
    source: RegistrationSource
    registrations: int


class BuilderStage(BaseModel):
    stage: Literal["builder_open", "create_project", "preview_open", "publish_request"]
    sessions: int


class Summary(BaseModel):
    days: int
    from_utc: datetime
    until_utc: datetime
    collection_started_at: datetime
    totals: Totals
    daily: list[Daily]
    pages: list[Page]
    actions: list[Action]
    funnel: list[Stage]
    builder_funnel: list[BuilderStage]
    registration_sources: list[Source]
