"""Migrations approved for the exact module update path."""

import hashlib
import json
import re
from typing import Any

from yleum_orchestrator.core.cell_resources import CellIdentityConflict
from yleum_orchestrator.services.applied_migration_sources import (
    protected_sources,
    require_protected_sources,
    save_migration_intent,
)
from yleum_orchestrator.services.module_packages import MODULE_PACKAGES
from yleum_orchestrator.services.project_migrations import run_project_migrations
from yleum_orchestrator.services.restoration_catalog import catalog_contract
from yleum_orchestrator.services.restoration_data_contract import DataContract
from yleum_orchestrator.services.restoration_database import admin_sql
from yleum_orchestrator.services.versioning.contracts import InventoryReport

_SQL = re.compile(r"drizzle/[^/]+\.sql\Z")
_MIGRATION_JOURNAL = "public.__omnia_project_migrations"
_APPROVED = MODULE_PACKAGES


def added_tables(additions: dict[str, str]) -> set[str]:
    tables: set[str] = set()
    for path, sql in additions.items():
        expected = _APPROVED.get(path)
        if expected is None or hashlib.sha256(sql.encode()).hexdigest() != expected[0]:
            raise ValueError(f"Миграция модуля не проверена: {path}")
        tables.update(expected[1])
    return tables


def planned_module_additions(current: dict[str, str], target: dict[str, str]) -> dict[str, str]:
    if any(current.get(path) != target.get(path) for path in (
        "src/lib/db/schema.ts", ".omnia/data-contract.json",
    )) or any(_SQL.fullmatch(path) and target.get(path) != sql for path, sql in current.items()):
        raise ValueError("Обновление модулей изменяет существующую схему.")
    additions = {
        path: target[path] for path in sorted(target.keys() - current.keys())
        if _SQL.fullmatch(path)
    }
    added_tables(additions)
    return additions


def source_migration_inventory(target: dict[str, str]) -> dict[str, str]:
    return {path: target[path] for path in sorted(target) if _SQL.fullmatch(path)}


def apply_additions(
    backend: Any, additions: dict[str, str], source_sql: dict[str, str], epoch: int,
) -> None:
    """Keep the live volume and reuse the owner's fenced, transactional journal."""
    added_tables(additions)
    backend.prepare_project_database_migrations(epoch)
    protected = protected_sources(backend, source_sql)
    migrations = {**protected, **additions}
    require_protected_sources(protected, source_sql)
    save_migration_intent(backend, migrations)
    run_project_migrations(backend, migrations, verify_only=False)


def verify_added_catalog(
    backend: Any, original: DataContract, additions: dict[str, str],
) -> DataContract:
    added = added_tables(additions)
    actual, blockers = catalog_contract(backend)
    existing = actual.model_copy(update={"tables": [table for table in actual.tables
                                                     if table.name not in added]})
    if blockers or existing != original or {table.name for table in actual.tables} != (
        {table.name for table in original.tables} | added
    ):
        raise CellIdentityConflict("module update changed an existing database object")
    return actual


def module_journal_rows(backend: Any) -> dict[str, tuple[str, str]]:
    raw = admin_sql(
        backend,
        "BEGIN READ ONLY; SET LOCAL search_path = pg_catalog; "
        "SET LOCAL statement_timeout = '5s'; SET LOCAL TIME ZONE 'UTC'; "
        "SELECT coalesce(json_object_agg(name, json_build_array(sha256, applied_at)), '{}') "
        f"FROM {_MIGRATION_JOURNAL}; COMMIT;",
        max_bytes=128 * 1024,
        lifetime_seconds=7,
    )
    try:
        rows = json.loads(raw)
        if not isinstance(rows, dict):
            raise ValueError("invalid project migration journal")
        result = {}
        for path, entry in rows.items():
            if (
                not _SQL.fullmatch(path)
                or not isinstance(entry, list) or len(entry) != 2
                or not isinstance(entry[0], str) or not re.fullmatch(r"[a-f0-9]{64}", entry[0])
                or not isinstance(entry[1], str) or not entry[1]
            ):
                raise ValueError("invalid project migration journal entry")
            result[path] = (entry[0], entry[1])
        return result
    except (TypeError, ValueError) as exc:
        raise CellIdentityConflict("module migration journal could not be verified") from exc


def inventory_without_module_journal(inventory: InventoryReport) -> InventoryReport:
    return inventory.model_copy(update={
        "objects": [item for item in inventory.objects if item.object != _MIGRATION_JOURNAL],
    })


def copy_before_additions(
    backend: Any, inventory: InventoryReport, additions: dict[str, str],
    before_journal: dict[str, tuple[str, str]],
) -> InventoryReport:
    after_journal = module_journal_rows(backend)
    if (
        set(before_journal) & additions.keys()
        or after_journal.keys() != before_journal.keys() | additions.keys()
        or any(after_journal[path] != row for path, row in before_journal.items())
        or any(
            after_journal[path][0] != hashlib.sha256(sql.encode()).hexdigest()
            for path, sql in additions.items()
        )
    ):
        raise CellIdentityConflict("module update changed the existing migration journal")
    added = sorted(f"public.{name}" for name in added_tables(additions))
    empty = [f"NOT EXISTS(SELECT 1 FROM {name})" for name in added]
    if not added or not set(added) <= {item.object for item in inventory.objects} or (
        admin_sql(backend, "SELECT " + " AND ".join(empty) + ";", max_bytes=32).strip() != b"t"
    ):
        raise CellIdentityConflict("module update did not create an empty table set")
    business_inventory = inventory_without_module_journal(inventory)
    return business_inventory.model_copy(update={
        "objects": [item for item in business_inventory.objects if item.object not in added],
    })
