"""Bind deterministic first installs to the exact project, workspace and snapshot."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0113_max_module_projects"
down_revision = "0112_max_booking_solution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "max_module_projects",
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("project_cell_workspaces.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "snapshot_id",
            sa.Uuid(),
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("initial_name", sa.String(100), nullable=False),
        sa.Column("source_revision", sa.String(64), nullable=False),
        sa.Column("composition", JSONB, nullable=False),
        sa.Column("assistant_config", JSONB),
        sa.Column("assistant_key_enc", sa.Text()),
        sa.UniqueConstraint("owner_id", "request_id", name="uq_module_project_request"),
    )


def downgrade() -> None:
    op.drop_table("max_module_projects")
