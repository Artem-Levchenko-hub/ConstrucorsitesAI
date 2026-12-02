from pathlib import Path

import pytest

from yleum_orchestrator.services import module_additions

ROOT = Path(__file__).resolve().parents[2] / "api/src/yleum_api/templates/max-modular/v1"


def test_module_migration_inventory_is_pinned_to_the_shipping_package():
    additions = {
        f"drizzle/{file.name}": file.read_text(encoding="utf-8")
        for file in ROOT.rglob("*.sql") if f"drizzle/{file.name}" in module_additions._APPROVED
    }
    assert set(additions) == set(module_additions._APPROVED)
    assert {
        "module_bookings", "module_order_cancellations", "module_online_payments",
    } <= module_additions.added_tables(additions)


def test_module_plan_refuses_changed_migration_or_unreviewed_addition():
    current = {"drizzle/0003_owner_management.sql": "old"}
    with pytest.raises(ValueError, match="существующую схему"):
        module_additions.planned_module_additions(
            current, {"drizzle/0003_owner_management.sql": "changed"},
        )
    with pytest.raises(ValueError, match="не проверена"):
        module_additions.planned_module_additions(
            current, current | {"drizzle/0151_module_online_payments.sql": "different"},
        )


def test_module_plan_keeps_nonmigration_sources_out_of_database_execution():
    path = "drizzle/0151_module_online_payments.sql"
    previous = {"drizzle/0003_owner_management.sql": "old"}
    added = next(ROOT.rglob("0151_module_online_payments.sql")).read_text(encoding="utf-8")
    target = previous | {path: added, "src/app/page.tsx": "new"}
    assert module_additions.planned_module_additions(previous, target) == {path: added}
    assert module_additions.source_migration_inventory(target) == previous | {path: added}
