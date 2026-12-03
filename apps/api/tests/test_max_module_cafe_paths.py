"""Regression checks for optional dependencies in the installed café, not the demo."""

import sqlite3
from contextlib import closing
from uuid import UUID

import pytest

from yleum_api.schemas.max_module_apps import ModuleComposition
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_package import assemble_module_sources


@pytest.mark.parametrize(
    ("modules", "queue"),
    [
        (["booking"], None),
        (["catalog"], None),
        (["cart"], "cart"),
        (["orders", "payments"], "orders"),
    ],
)
def test_cafe_home_only_links_installed_workflows(modules, queue):
    files = assemble_module_sources(
        UUID(int=1),
        MaxProjectConfigPayload.default_for("Кафе"),
        ModuleComposition(preset="cafe", modules=modules),
    ).files
    views = files["src/lib/modular/views.tsx"]
    catalog = modules != ["booking"]
    assert ("CatalogReadiness" in views) == catalog
    assert ("src/lib/modular/catalog/photo.tsx" in files) == catalog
    assert ("src/lib/modular/catalog/commerce.module.css" in files) == catalog
    assert ("drizzle/0160_module_cafe_details.sql" in files) == catalog
    assert ("drizzle/0162_module_pickup_notes.sql" in files) == bool(queue)
    assert ("drizzle/0164_module_stock_access.sql" in files) == catalog
    assert ("loadCart={loadCart}" in views) == bool(queue)
    assert ("ActiveOrders" in views) == bool(queue)
    if queue:
        assert f'<ModuleViews {{...props}} section="{queue}"' in views


def test_removing_and_readding_employee_drops_stock_access():
    files = assemble_module_sources(
        UUID(int=2),
        MaxProjectConfigPayload.default_for("Кафе"),
        ModuleComposition(preset="cafe", modules=["catalog"]),
    ).files
    # Run the shipped FK migration against a pre-existing team with no grants.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            PRAGMA foreign_keys = ON;
            CREATE TABLE module_team (max_user_id TEXT PRIMARY KEY);
            INSERT INTO module_team VALUES ('11'), ('22');
        """)
        db.executescript(files["drizzle/0164_module_stock_access.sql"])
        assert db.execute("SELECT * FROM module_stock_access").fetchall() == []
        db.execute("INSERT INTO module_stock_access VALUES ('11'), ('22')")
        db.execute("DELETE FROM module_team WHERE max_user_id = '11'")
        db.execute("INSERT INTO module_team VALUES ('11')")
        assert db.execute("SELECT * FROM module_stock_access").fetchall() == [("22",)]
