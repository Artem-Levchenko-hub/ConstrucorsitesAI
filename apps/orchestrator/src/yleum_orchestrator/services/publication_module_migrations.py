"""Bind additions from the immutable modular packages to a publication migration."""

import hashlib
import json
from dataclasses import dataclass

from yleum_orchestrator.services.module_packages import MODULE_PACKAGES
from yleum_orchestrator.services.publication_additive_plan import MigrationBinding
from yleum_orchestrator.services.publication_additive_resolver import CatalogTable, catalog_digest

_PACKAGES = MODULE_PACKAGES


@dataclass(frozen=True)
class ModulePublicationPlan:
    binding: MigrationBinding
    migrations: tuple[tuple[str, str], ...]
    new_tables: tuple[str, ...]
    live_catalog_sha256: str
    target_catalog_sha256: str

    @property
    def sha256(self) -> str:
        value = {
            "kind": "module_tables_v1",
            "binding": self.binding.projection(),
            "migrations": self.migrations,
            "tables": self.new_tables,
            "live_catalog": self.live_catalog_sha256,
            "target_catalog": self.target_catalog_sha256,
        }
        canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def plan_module_publication(
    binding: MigrationBinding,
    pending: dict[str, str],
    live: tuple[CatalogTable, ...],
    target: tuple[CatalogTable, ...],
) -> ModulePublicationPlan:
    old = {table.name: table for table in live}
    new = {table.name: table for table in target}
    migrations = []
    tables: set[str] = set()
    for path, sql in sorted(pending.items()):
        package = _PACKAGES.get(path)
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        if package is None or package[0] != checksum:
            raise ValueError("migration_module_package_unverified")
        migrations.append((path, checksum))
        tables.update(package[1])
    if (
        not migrations
        or new.keys() - old.keys() != tables
        or any(new.get(name) != table for name, table in old.items())
    ):
        raise ValueError("migration_module_catalog_changed")
    return ModulePublicationPlan(
        binding, tuple(migrations), tuple(sorted(tables)),
        catalog_digest(live), catalog_digest(target),
    )
