"""Regression checks for optional dependencies in the installed café, not the demo."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from subprocess import run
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


def test_installed_controls_are_packaged_and_keep_booking_and_payment_contracts():
    files = assemble_module_sources(
        UUID(int=3),
        MaxProjectConfigPayload.default_for("Кафе"),
        ModuleComposition(
            preset="cafe",
            modules=["catalog", "cart", "orders", "booking", "payments", "analytics", "assistant"],
        ),
    ).files
    root = "src/lib/modular/"
    assert root + "controls.module.css" in files
    controls = files[root + "controls.tsx"]
    assert 'type="radio"' in controls and "showModal()" in controls
    for path, source in files.items():
        if path.startswith(root) and path.endswith(".tsx"):
            assert "<summary" not in source, path
            assert "<select" not in source, path
    booking = files[root + "booking/view.tsx"] + files[root + "booking/time-input.tsx"]
    for field in ("service", "staff", "minutes", "start", "timeZone", "seats", "guests"):
        assert f'name="{field}"' in booking
    submission = files[root + "booking/booking-form.tsx"]
    assert "fallbackAction={submit}" in booking
    assert "redirect(await saveAction(form))" in booking
    assert "if (submitted.current) return" in submission
    assert submission.count("await saveAction(data)") == 1
    assert "window.location.replace(destination)" in submission
    assert 'setState("unknown")' in submission
    payments = files[root + "payments/view.tsx"]
    assert 'name="method" required' in payments
    assert 'initial="cash"' not in payments


def test_installed_module_sheets_match_the_interactive_preview():
    files = assemble_module_sources(
        UUID(int=3),
        MaxProjectConfigPayload.default_for("Кафе"),
        ModuleComposition(preset="cafe", modules=["catalog"]),
    ).files
    web = Path(__file__).resolve().parents[2] / "web"
    for name in ("ModuleSheet.tsx", "module-sheet.module.css"):
        assert files[f"src/app/{name}"] == (
            web / "src/components/max" / name
        ).read_text(encoding="utf-8")


def test_installed_appearance_runtime(tmp_path):
    template = Path(__file__).resolve().parents[2] / "orchestrator/templates/max-miniapp-nextjs"
    dependencies = Path(os.environ.get(
        "QA_MAX_MODULE_NODE_MODULES", str(template / "node_modules"),
    )).resolve()
    if not (dependencies / "typescript/lib/typescript.js").is_file():
        pytest.skip("The locked MAX template dependencies are not installed")

    files = assemble_module_sources(
        UUID(int=4),
        MaxProjectConfigPayload.default_for("Кафе"),
        ModuleComposition(preset="cafe", modules=["catalog"]),
    ).files
    for path in (
        "src/lib/modular/appearance.ts",
        "src/lib/modular/appearance-catalog.json",
        "src/lib/modular/appearance-font-assets.json",
        "src/lib/modular/theme.json",
        "src/app/module-fonts/[file]/route.ts",
    ):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(files[path], encoding="utf-8")

    fixture = Path(__file__).with_name("fixtures") / "max_module_appearance_runtime.test.mjs"
    result = run(
        ["node", str(fixture), str(tmp_path), str(dependencies)],
        check=False, capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_service_kind_is_additive_and_cart_rechecks_it_at_checkout():
    files = assemble_module_sources(
        UUID(int=4), MaxProjectConfigPayload.default_for("Салон"),
        ModuleComposition(
            preset="beauty", modules=["catalog", "booking", "cart", "orders"], integrations=[],
        ),
    ).files
    root = "src/lib/modular/"
    assert "REFERENCES module_catalog_items" in files["drizzle/0169_module_catalog_kind.sql"]
    assert "module_catalog_kind" in files[root + "catalog/kind.ts"]
    assert 'name="kind"' in files[root + "catalog/sale-fields.tsx"]
    assert "item.service" in files[root + "catalog/view.tsx"]
    cart = files[root + "cart/store.ts"]
    assert cart.count("${sellingSql}") == 4
    assert "not (${serviceSql})" in files[root + "catalog/kind.ts"]
    assert cart.index("order by item.id for update of item") < cart.index("const cart = quoteCart(")
    layout = files["src/app/layout.tsx"]
    assert 'existsSync(join(process.cwd(), "src/lib/modular/composition.json"))' in layout
    for script in ("inspector", "brief-narration"):
        assert f'!modular && <Script src="/omnia-{script}.js"' in layout
