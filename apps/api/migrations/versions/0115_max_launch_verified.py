"""Keep the first signed MAX launch separate from owner-edited configuration."""

import sqlalchemy as sa
from alembic import op

revision = "0115_max_launch_verified"
down_revision = "0114_attempt_project_deleted"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("max_integrations", sa.Column("launch_verified_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("max_integrations", "launch_verified_at")
