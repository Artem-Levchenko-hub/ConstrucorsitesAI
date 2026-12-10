"""Account-wide design usage survives project removal; project content does not."""

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class ModuleDesignEdit(Base):
    __tablename__ = "module_design_edits"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    billing_account_id: Mapped[UUID] = mapped_column(
        ForeignKey("billing_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id: Mapped[UUID] = mapped_column(nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    project_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
    )
    bucket: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    token: Mapped[UUID | None] = mapped_column(unique=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("billing_account_id", "request_id", name="uq_module_design_account_req"),
        Index("ix_module_design_account_bucket", "billing_account_id", "bucket"),
        Index("ix_module_design_edit_project", "project_id"),
        CheckConstraint(
            "(state = 'reserved' AND token IS NOT NULL AND expires_at IS NOT NULL"
            " AND completed_at IS NULL) OR "
            "(state = 'released' AND token IS NULL AND expires_at IS NULL"
            " AND completed_at IS NULL) OR "
            "(state = 'completed' AND token IS NULL AND expires_at IS NULL"
            " AND completed_at IS NOT NULL)",
            name="ck_module_design_edit_state",
        ),
    )


class ModuleDesignResult(Base):
    __tablename__ = "module_design_results"

    edit_id: Mapped[UUID] = mapped_column(
        ForeignKey("module_design_edits.id", ondelete="CASCADE"),
        primary_key=True,
    )
    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
