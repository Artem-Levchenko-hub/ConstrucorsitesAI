"""Record explicit permanent deletion without inferring intent from missing projects."""

import sqlalchemy as sa
from alembic import op

revision = "0114_attempt_project_deleted"
down_revision = "0113_max_module_projects"
branch_labels = None
depends_on = None

_TABLE = "generation_provider_attempts"


def upgrade() -> None:
    # Historical attempts remain unmarked, even when the project is absent.
    op.add_column(_TABLE, sa.Column("project_deleted_at", sa.DateTime(timezone=True)))
    op.create_index(
        "ix_generation_attempt_project_deleted", _TABLE, ["project_deleted_at", "attempt_id"],
        postgresql_where=sa.text("project_deleted_at IS NOT NULL"),
    )


def downgrade() -> None:
    # Do not silently lose an outstanding authorization to retire private bodies.
    op.execute("LOCK TABLE generation_provider_attempts IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text(
        "SELECT EXISTS(SELECT 1 FROM generation_provider_attempts "
        "WHERE project_deleted_at IS NOT NULL)"
    )):
        raise RuntimeError("project deletion evidence prevents downgrade")
    op.drop_index("ix_generation_attempt_project_deleted", table_name=_TABLE)
    op.drop_column(_TABLE, "project_deleted_at")
