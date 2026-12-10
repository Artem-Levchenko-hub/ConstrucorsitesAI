"""Separate opt-in builder events and server-confirmed registration totals."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0119_product_metrics"
down_revision = "0118_module_trial"
branch_labels = None
depends_on = None


def _install_registration_counter() -> None:
    # Deferred execution observes the freshly created OAuth identity in the same transaction.
    # No account identifier enters a metrics table. Login, linking another provider to an
    # existing account and rolling back an unsuccessful registration never create a counter.
    op.execute("""CREATE FUNCTION product_metric_account_registered() RETURNS trigger
    LANGUAGE plpgsql SET search_path FROM CURRENT AS $$
    DECLARE method text;
    BEGIN
        SELECT CASE WHEN u.password_hash IS NOT NULL THEN 'email' ELSE
            (SELECT provider FROM user_identities i WHERE i.user_id=u.id
             AND i.provider IN ('vk','yandex') ORDER BY i.provider LIMIT 1) END
        INTO method FROM users u WHERE u.id=NEW.id AND NOT u.is_anon AND u.email IS NOT NULL;
        -- A provisional row (or one inserted and deleted in this transaction) is not a signup.
        IF method IS NULL THEN RETURN NULL; END IF;
        IF TG_OP='UPDATE' THEN method := 'guest_upgrade'; END IF;
        INSERT INTO product_registration_days(day,source,count)
        VALUES ((statement_timestamp() AT TIME ZONE 'UTC')::date,method,1)
        ON CONFLICT(day,source) DO UPDATE SET count=product_registration_days.count+1;
        RETURN NULL;
    END; $$""")
    op.execute("""CREATE CONSTRAINT TRIGGER product_metric_new_account
        AFTER INSERT ON users DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (NOT NEW.is_anon AND NEW.email IS NOT NULL)
        EXECUTE FUNCTION product_metric_account_registered()""")
    op.execute("""CREATE CONSTRAINT TRIGGER product_metric_guest_upgrade
        AFTER UPDATE OF is_anon ON users DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
        WHEN (OLD.is_anon AND NOT NEW.is_anon AND NEW.email IS NOT NULL)
        EXECUTE FUNCTION product_metric_account_registered()""")


def upgrade() -> None:
    op.create_table(
        "product_metric_events",
        sa.Column("sequence", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("route", sa.String(24), nullable=False),
        sa.Column("action", sa.String(8), nullable=False),
        sa.Column("target", sa.String(32), nullable=False),
        sa.CheckConstraint("action IN ('view','click')", name="action"),
    )
    op.create_index("ix_product_metric_received", "product_metric_events", ["received_at"])
    op.create_table(
        "product_registration_days",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("source", sa.String(16), primary_key=True),
        sa.Column("count", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("source IN ('email','vk','yandex','guest_upgrade')", name="source"),
        sa.CheckConstraint("count > 0", name="positive"),
    )
    op.create_table(
        "product_metric_epoch",
        sa.Column("singleton", sa.Integer(), autoincrement=False, primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("singleton = 1", name="singleton"),
    )
    op.execute("INSERT INTO product_metric_epoch (singleton) VALUES (1)")
    _install_registration_counter()


def downgrade() -> None:
    # This schema is separate from application and business records.
    op.execute("DROP TRIGGER product_metric_new_account ON users")
    op.execute("DROP TRIGGER product_metric_guest_upgrade ON users")
    op.execute("DROP FUNCTION product_metric_account_registered()")
    op.drop_table("product_metric_events")
    op.drop_table("product_registration_days")
    op.drop_table("product_metric_epoch")
