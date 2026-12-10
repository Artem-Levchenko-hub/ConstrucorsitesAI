"""Track included AI appearance suggestions separately from purchases and runtime AI."""

import sqlalchemy as sa
from alembic import op

revision = "0117_module_design_edits"
down_revision = "0116_module_plan_prices"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "module_design_edits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "billing_account_id",
            sa.Uuid(),
            sa.ForeignKey("billing_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="SET NULL")),
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("token", sa.Uuid(), unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "billing_account_id", "request_id", name="uq_module_design_account_req"
        ),
        sa.CheckConstraint(
            "(state = 'reserved' AND token IS NOT NULL AND expires_at IS NOT NULL"
            " AND completed_at IS NULL) OR "
            "(state = 'released' AND token IS NULL AND expires_at IS NULL"
            " AND completed_at IS NULL) OR "
            "(state = 'completed' AND token IS NULL AND expires_at IS NULL"
            " AND completed_at IS NOT NULL)",
            name="ck_module_design_edit_state",
        ),
    )
    op.create_index(
        "ix_module_design_account_bucket", "module_design_edits", ["billing_account_id", "bucket"]
    )
    op.create_index("ix_module_design_edit_project", "module_design_edits", ["project_id"])
    op.create_table(
        "module_design_results",
        sa.Column(
            "edit_id",
            sa.Uuid(),
            sa.ForeignKey("module_design_edits.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("result_json", sa.Text(), nullable=False),
    )
    op.create_index("ix_module_design_results_project_id", "module_design_results", ["project_id"])


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        LOCK TABLE module_design_edits IN ACCESS EXCLUSIVE MODE;
        IF EXISTS (SELECT 1 FROM module_design_edits) THEN
            RAISE EXCEPTION 'Cannot remove a nonempty module design usage journal';
        END IF;
    END $$""")
    op.drop_table("module_design_results")
    op.drop_table("module_design_edits")
