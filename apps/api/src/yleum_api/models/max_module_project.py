from uuid import UUID

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from yleum_api.models.base import Base


class MaxModuleProject(Base):
    __tablename__ = "max_module_projects"
    __table_args__ = (UniqueConstraint("owner_id", "request_id", name="uq_module_project_request"),)

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    owner_id: Mapped[UUID]
    request_id: Mapped[UUID]
    workspace_id: Mapped[UUID] = mapped_column(
        ForeignKey("project_cell_workspaces.id", ondelete="CASCADE"), unique=True
    )
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"))
    initial_name: Mapped[str] = mapped_column(String(100))
    source_revision: Mapped[str] = mapped_column(String(64))
    composition: Mapped[dict[str, object]] = mapped_column(JSONB)
    assistant_config: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    assistant_key_enc: Mapped[str | None] = mapped_column(Text)
