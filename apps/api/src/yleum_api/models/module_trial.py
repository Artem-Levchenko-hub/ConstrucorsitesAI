from uuid import UUID

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class ModuleTrialUnit(Base):
    """The owner keeps their history even when an application is deleted."""

    __tablename__ = "module_trial_units"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    project_key: Mapped[UUID] = mapped_column(primary_key=True)
    receipt: Mapped[str] = mapped_column(String(64), primary_key=True)
    rollback_token: Mapped[UUID | None]


class PriorModulePublication(Base):
    __tablename__ = "prior_module_publications"

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    # NULL for a grandfathered publication, otherwise the unsupported draft revision.
    draft_revision: Mapped[str | None] = mapped_column(String(64))
