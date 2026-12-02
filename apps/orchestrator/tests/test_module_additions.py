import hashlib
import json
from pathlib import Path

import pytest

from yleum_orchestrator.core.cell_resources import CellIdentityConflict
from yleum_orchestrator.services import module_additions, restoration_binding
from yleum_orchestrator.services.versioning.contracts import InventoryObject, InventoryReport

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


@pytest.mark.parametrize(
    "change", ["append", "unexpected_migration", "changed_timestamp", "changed_rows"],
)
def test_module_copy_separately_proves_migration_journal_and_business_counts(monkeypatch, change):
    added_path = "drizzle/0151_module_online_payments.sql"
    added_sql = next(ROOT.rglob("0151_module_online_payments.sql")).read_text(encoding="utf-8")
    old_path = "drizzle/0150_module_payments.sql"
    old_entry = ("a" * 64, "2026-12-01T10:00:00+00:00")
    before_journal = {old_path: old_entry}
    after_journal = before_journal | {
        added_path: (hashlib.sha256(added_sql.encode()).hexdigest(), "2026-12-02T10:00:00+00:00"),
    }
    if change == "unexpected_migration":
        after_journal["drizzle/9999_unexpected.sql"] = old_entry
    elif change == "changed_timestamp":
        after_journal[old_path] = (old_entry[0], "2026-12-02T10:00:00+00:00")

    def item(name, rows):
        return InventoryObject(
            object=f"public.{name}", kind="table", classification="business",
            presence="present" if rows else "empty", count_kind="exact", row_count=rows,
        )

    def inventory(*objects):
        return InventoryReport(
            observed_on="candidate_copy", presence="present", coverage="complete",
            schema_analysis="complete", objects=list(objects),
        )

    before = inventory(item("__omnia_project_migrations", 1), item("module_payments", 2))
    after_count = 1 if change == "changed_rows" else 2
    after = inventory(
        item("__omnia_project_migrations", 2),
        item("module_payments", after_count),
        item("module_online_payments", 0),
    )
    monkeypatch.setattr(
        module_additions, "admin_sql",
        lambda _backend, sql, **_kwargs: json.dumps(after_journal).encode()
        if "json_object_agg" in sql else b"t",
    )
    if change in {"unexpected_migration", "changed_timestamp"}:
        with pytest.raises(CellIdentityConflict, match="existing migration journal"):
            module_additions.copy_before_additions(
                None, after, {added_path: added_sql}, before_journal,
            )
        return

    preserved = module_additions.copy_before_additions(
        None, after, {added_path: added_sql}, before_journal,
    )
    expected = module_additions.inventory_without_module_journal(before)
    preserved_digests = restoration_binding.inventory_partition_digests(preserved)
    original_digests = restoration_binding.inventory_partition_digests(expected)
    assert (preserved_digests == original_digests) == (change == "append")
