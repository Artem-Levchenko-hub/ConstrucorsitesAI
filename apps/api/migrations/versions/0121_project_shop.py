"""Allow a verified YooKassa shop scoped to just one project."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0121_project_shop"
down_revision = "0120_product_metrics_access"
branch_labels = None
depends_on = None

TABLE = "app_integrations"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("scope_project_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_app_integrations_scope_project", TABLE, "projects", ["scope_project_id"], ["id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_app_integrations_shop_scope", TABLE,
        "scope_project_id IS NULL OR provider = 'yookassa'",
    )
    op.create_index(
        "uq_app_integrations_shared", TABLE, ["user_id", "provider"], unique=True,
        postgresql_where=sa.text("scope_project_id IS NULL"),
    )
    op.create_index(
        "uq_app_integrations_project_shop", TABLE, ["scope_project_id"], unique=True,
        postgresql_where=sa.text("scope_project_id IS NOT NULL"),
    )
    op.drop_constraint("uq_app_integrations_user_provider", TABLE, type_="unique")


def downgrade() -> None:
    # A scoped shop must never become a shared payment destination on rollback.
    op.execute("LOCK TABLE app_integrations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM app_integrations WHERE scope_project_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Project-specific payment connections still exist';
            END IF;
        END $$;
    """)
    op.create_unique_constraint("uq_app_integrations_user_provider", TABLE, ["user_id", "provider"])
    op.drop_index("uq_app_integrations_project_shop", table_name=TABLE)
    op.drop_index("uq_app_integrations_shared", table_name=TABLE)
    op.drop_constraint("ck_app_integrations_shop_scope", TABLE, type_="check")
    op.drop_constraint("fk_app_integrations_scope_project", TABLE, type_="foreignkey")
    op.drop_column(TABLE, "scope_project_id")
