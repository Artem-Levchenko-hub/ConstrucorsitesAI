"""Record a separate, revocable Studio registration decision."""

import sqlalchemy as sa
from alembic import op

revision = "0123_manual_verification"
down_revision = "0122_signup_offers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("manual_verified_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("users", "manual_verified_at")
