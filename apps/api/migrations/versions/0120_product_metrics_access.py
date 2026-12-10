"""Separate read-only credential for product analytics. No default password."""

import sqlalchemy as sa
from alembic import op

revision = "0120_product_metrics_access"
down_revision = "0119_product_metrics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "product_metrics_credential",
        sa.Column("singleton", sa.Boolean(), primary_key=True),
        sa.Column("password_hash", sa.String(160), nullable=False),
        sa.CheckConstraint("singleton", name="ck_product_metrics_singleton"),
    )


def downgrade() -> None:
    op.drop_table("product_metrics_credential")
