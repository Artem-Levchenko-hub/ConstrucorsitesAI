"""Optional signup benefits. Existing subscriptions remain untouched."""

import sqlalchemy as sa
from alembic import op

revision = "0122_signup_offers"
down_revision = "0121_project_shop"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "signup_offers",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("digest", sa.Text(), unique=True, nullable=False),
        sa.Column("suffix", sa.Text(), nullable=False),
        sa.Column("plan", sa.Text(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("uses", sa.Integer(), nullable=False),
        sa.Column("disabled", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "uses BETWEEN 0 AND capacity AND capacity BETWEEN 1 AND 10000", name="usage_range"
        ),
        sa.CheckConstraint(
            "days BETWEEN 1 AND 366 AND plan IN ('pro', 'business')", name="plan_range"
        ),
    )
    op.create_table(
        "signup_claims",
        sa.Column(
            "user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("offer_id", sa.UUID(), sa.ForeignKey("signup_offers.id"), nullable=False),
        sa.Column("subscription_id", sa.UUID(), sa.ForeignKey("subscriptions.id")),
    )


def downgrade() -> None:
    op.drop_table("signup_claims")
    op.drop_table("signup_offers")
