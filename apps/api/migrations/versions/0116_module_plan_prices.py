"""Publish new monthly prices without modifying existing contracts or checkouts."""

from alembic import op

revision = "0116_module_plan_prices"
down_revision = "0115_max_launch_verified"
branch_labels = None
depends_on = None

# Freeze predecessor IDs here. Copy their allowances, including any historical
# fields, independently of the defaults used to seed a fresh database.
_PRICES = (
    ("pro", 6, 999, "00000000-0000-4000-8000-000000000012", "00000000-0000-4000-8000-000000000013"),
    ("business", 4, 3990, "00000000-0000-4000-8000-000000000010", "00000000-0000-4000-8000-000000000014"),
)


def upgrade() -> None:
    op.execute("LOCK TABLE billing_plans IN SHARE ROW EXCLUSIVE MODE")
    for code, version, price, old, new in _PRICES:
        op.execute(f"""
            DO $$
            BEGIN
                INSERT INTO billing_plans
                    (id, code, version, name, price_rub, billing_interval, included_credit_rub,
                     entitlements, sort_order, is_active)
                SELECT '{new}'::uuid, code, {version}, name, {price}, billing_interval,
                       included_credit_rub, entitlements, sort_order, false
                FROM billing_plans
                WHERE id = '{old}'::uuid AND code = '{code}' AND version = {version - 1}
                  AND billing_interval = 'month' AND is_active;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'unexpected active {code} catalog version';
                END IF;
                UPDATE billing_plans SET is_active = false WHERE id = '{old}'::uuid;
                UPDATE billing_plans SET is_active = true WHERE id = '{new}'::uuid;
            END $$;
        """)


def downgrade() -> None:
    op.execute("LOCK TABLE billing_plans, subscriptions, payments IN SHARE ROW EXCLUSIVE MODE")
    for code, version, _, old, new in _PRICES:
        op.execute(f"""
            DO $$
            BEGIN
                IF EXISTS (SELECT 1 FROM subscriptions WHERE plan_id = '{new}'::uuid)
                   OR EXISTS (SELECT 1 FROM payments WHERE package_code = 'subscription:{code}:v{version}')
                THEN
                    RAISE EXCEPTION 'cannot remove {code} v{version} with contract or payment references';
                END IF;
                DELETE FROM billing_plans WHERE id = '{new}'::uuid;
                UPDATE billing_plans SET is_active = true WHERE id = '{old}'::uuid;
            END $$;
        """)
