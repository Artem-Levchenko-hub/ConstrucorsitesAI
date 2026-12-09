"""Verify the shipped order workflow, including optional PostgreSQL race tests."""

import os
from pathlib import Path
from subprocess import run
from uuid import UUID

import pytest

from yleum_api.schemas.max_module_apps import ModuleComposition
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_package import assemble_module_sources


@pytest.mark.parametrize("modules", [["catalog"], ["cart"], ["orders"], ["orders", "payments"]])
def test_order_workflow_is_installed_with_cart_only(modules):
    files = assemble_module_sources(
        UUID(int=1),
        MaxProjectConfigPayload.default_for("Самовывоз"),
        ModuleComposition(preset="cafe", modules=modules, integrations=[]),
    ).files
    enabled = modules != ["catalog"]
    for part in ("pickup.ts", "fulfillment.ts", "queue.tsx", "queue.module.css", "checkout.tsx"):
        assert (f"src/lib/modular/cart/{part}" in files) == enabled
    for migration in (
        "0176_module_pickup_windows",
        "0177_module_order_fulfillment",
        "0178_module_order_substitutions",
        "0179_module_pickup_policy",
    ):
        path = f"drizzle/{migration}.sql"
        assert (path in files) == enabled
        if enabled:
            sql = files[path].upper()
            assert sql.count("CREATE TABLE") == 1
            assert "DROP " not in sql
    if enabled:
        assert "drizzle/0180_module_catalog_display.sql" in files
        assert "drizzle/0185_module_staff_limits.sql" in files


def test_order_transactions_in_isolated_postgres():
    if not all(
        os.getenv(key)
        for key in ("QA_MAX_MODULE_NODE_MODULES", "QA_MAX_MODULE_TEST_DATABASE_URL")
    ):
        pytest.skip("Set the template dependency path and isolated QA database URL")
    run(
        [
            "node",
            "--test",
            "--test-name-pattern=repeat uses current prices|pickup capacity",
            str(Path(__file__).with_name("module_booking_flow.test.cjs")),
        ],
        check=True,
        timeout=120,
    )
