from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy.exc import DBAPIError

from tests.test_billing_catalog_migration import _rows, _seed_subscription
from tests.test_migrations_single_head import (
    ProjectCellMigrationDatabase,
    project_cell_migration_database,
)
from tests.test_public_price_migration import _seed_pending_pro_checkout

assert project_cell_migration_database


def test_new_catalog_preserves_accepted_prices_and_pending_receipts(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    db = project_cell_migration_database
    previous = "0115_max_launch_verified"
    current = "0116_module_plan_prices"
    db.upgrade(previous)
    pending = _seed_subscription(db, 9, "pending_payment")
    db.fetchval(
        f"UPDATE subscriptions SET plan_id = (SELECT id FROM billing_plans WHERE code='pro' "
        f"AND is_active) WHERE id='{pending}'::uuid RETURNING id"
    )
    _seed_pending_pro_checkout(db, pending, version=5, amount=Decimal("1.00"))
    existing = _rows(db, "billing_plans")
    accepted = {t: _rows(db, t) for t in ("subscriptions", "payments")}
    db.upgrade(current)
    assert all(_rows(db, t) == rows for t, rows in accepted.items())
    assert [tuple(row) for row in db.fetch(
        "SELECT code, version, price_rub FROM billing_plans WHERE is_active ORDER BY sort_order"
    )] == [
        ("free", 4, Decimal("0.00")),
        ("pro", 6, Decimal("999.00")),
        ("business", 4, Decimal("3990.00")),
    ]
    assert db.fetchval(
        "SELECT count(*) FROM billing_plans n JOIN billing_plans p "
        "ON p.code=n.code AND p.version=n.version-1 WHERE n.is_active AND n.code!='free' "
        "AND NOT p.is_active AND p.entitlements=n.entitlements"
    ) == 2
    command.downgrade(db.config, previous)
    assert _rows(db, "billing_plans") == existing
    db.upgrade(current)
    db.fetchval("UPDATE payments SET package_code='subscription:business:v4' RETURNING id")
    with pytest.raises(DBAPIError, match="cannot remove business"):
        command.downgrade(db.config, previous)
    assert db.fetchval("SELECT version FROM billing_plans WHERE code='pro' AND is_active") == 6
