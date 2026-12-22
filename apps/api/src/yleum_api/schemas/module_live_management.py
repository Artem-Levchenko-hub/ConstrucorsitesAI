import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator


class LiveManagement(BaseModel):
    state: Literal["not_published", "requires_update", "unavailable", "ready"]
    publication_id: UUID | None = None
    public_url: str | None = None
    max_url: str | None = None
    admin_count: int | None = None
    desktop_available: bool = False


class DesktopLogin(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    publication_id: UUID
    code: SecretStr

    @field_validator("code")
    @classmethod
    def validate_code(cls, code: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[a-f0-9]{20}", code.get_secret_value()):
            raise ValueError("Нужен код входа с компьютера")
        return code


class AdminLinkConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    publication_id: UUID
    operation_id: UUID
    code: SecretStr

    @field_validator("code")
    @classmethod
    def validate_code(cls, code: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[a-f0-9]{16}", code.get_secret_value()):
            raise ValueError("Нужен код из профиля в MAX")
        return code


class AdminLinkResult(BaseModel):
    publication_id: UUID
    admin_count: int


AdminReference = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=64,
        max_length=64,
        pattern=r"^[a-f0-9]{64}$",
    ),
]


class PublishedAdministrator(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reference: AdminReference
    display_name: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None
    id_suffix: Annotated[str, StringConstraints(max_length=4, pattern=r"^[0-9]{0,4}$")]

    @field_validator("display_name")
    @classmethod
    def safe_display_name(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or re.search(r"[\x00-\x1f\x7f]", value)):
            raise ValueError("Некорректное имя участника")
        return value


class AdminAccessPage(BaseModel):
    publication_id: UUID
    admins: list[PublishedAdministrator]
    next_cursor: AdminReference | None


class AdminAccessRevocation(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    publication_id: UUID
    operation_id: UUID
    reference: AdminReference


class _OverviewModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class OrderCounts(_OverviewModel):
    submitted: int = Field(ge=0)
    ready: int = Field(ge=0)


class CatalogCounts(_OverviewModel):
    total: int = Field(ge=0)
    empty: int = Field(ge=0)
    hidden: int = Field(ge=0)


class UpcomingVisit(_OverviewModel):
    service: str = Field(max_length=120)
    specialist: str = Field(max_length=64)
    starts: str = Field(max_length=16)
    zone: str = Field(max_length=100)


class ResourceBooking(_OverviewModel):
    name: str = Field(max_length=120)
    quantity: int = Field(ge=1, le=999)
    starts: str = Field(max_length=10)
    ends: str = Field(max_length=10)


class LiveOverview(_OverviewModel):
    orders: OrderCounts | None
    catalog: CatalogCounts | None
    bookings: list[UpcomingVisit] | None = Field(max_length=20)
    resources: list[ResourceBooking] | None = Field(max_length=20)
