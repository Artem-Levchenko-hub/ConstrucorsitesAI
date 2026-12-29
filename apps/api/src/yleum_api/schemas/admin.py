from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class AdminUserPublic(BaseModel):
    id: UUID
    email: str
    role: Literal["user", "admin"]
    is_admin: bool
    status: str
    email_verified_at: datetime | None
    phone_verified: bool
    manual_review_eligible: bool
    manual_verified_at: datetime | None
    created_at: datetime
    last_login_at: datetime | None
    wallet_balance_rub: str


class RegistrationDecision(BaseModel, extra="forbid", str_strip_whitespace=True):
    approved: bool = Field(strict=True)
    note: str = Field(min_length=4, max_length=300)


class AdminUserUpdate(BaseModel):
    role: Literal["user", "admin"] | None = None
    email_verified: bool | None = None
    status: Literal["active", "suspended"] | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def at_least_one_change(self) -> "AdminUserUpdate":
        if (
            self.role is None
            and self.email_verified is None
            and self.status is None
        ):
            raise ValueError("at least one account change is required")
        return self


class AdminAuditEventPublic(BaseModel):
    id: UUID
    actor_email: str
    target_email: str
    action: str
    details: dict[str, object]
    created_at: datetime
