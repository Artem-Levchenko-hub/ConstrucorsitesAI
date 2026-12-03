"""Bind additions from the immutable modular packages to a publication migration."""

import hashlib
import json
from dataclasses import dataclass

from yleum_orchestrator.services.publication_additive_plan import MigrationBinding
from yleum_orchestrator.services.publication_additive_resolver import CatalogTable, catalog_digest

# These are the reviewed package bytes, never SQL supplied by a project author.
# Each file creates only the named new relations and their indexes.
_PACKAGES = {
    "drizzle/0110_module_catalog.sql": (
        "4d00be7cd199f0250753d159c2679b1a6487685736554d5a70110af1a859411f",
        ("module_catalog_items",),
    ),
    "drizzle/0120_module_cart.sql": (
        "615acab20c00691db63f2692c1a7c014a867ed42b39fff5e368e4696b5fca697",
        ("module_cart_items", "module_order_items", "module_orders"),
    ),
    "drizzle/0121_module_order_cancellations.sql": (
        "f14c11ca51c9f8684abccde26ad548b1b66489bf21ea46079ab0df6d65d15690",
        ("module_order_cancellations",),
    ),
    "drizzle/0140_module_booking.sql": (
        "99f3af6d57751db662c7ba3526d55500a927c7022f51c40e27c79ee048bd3cf2",
        ("module_booking_slots", "module_bookings"),
    ),
    "drizzle/0150_module_payments.sql": (
        "c3ac45b5c05ff591bb0afc9b7a6491d51b5775e78d88fcd212c1022efb4c3da7",
        ("module_payments",),
    ),
    "drizzle/0151_module_online_payments.sql": (
        "21b38335a34f3f96b4909db604a7056c55f79b7184e2eacc1188e6edf5d2c145",
        ("module_online_payments",),
    ),
}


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
