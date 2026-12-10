"""Published administration belongs to every modular composition, independent of its preset."""

import os
import subprocess
from pathlib import Path
from typing import get_args
from uuid import UUID

import pytest

from yleum_api.schemas.max_module_apps import IntegrationId, ModuleComposition, ModuleId, PresetId
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_package import assemble_module_sources

PROJECT = UUID("723e14ff-8d81-41e6-9762-4e8d36da8c39")
BASE = "src/lib/modular/live-management"
MIGRATION = "drizzle/0202_module_admin_links.sql"
REVOCATION = "drizzle/0203_module_admin_revocations.sql"
CONFIG = MaxProjectConfigPayload.default_for("Тестовая мастерская")


def selection_for(preset, module):
    modules = [module]
    integrations = []
    if module == "payments":
        modules.append("cart")
    elif module == "reminders":
        modules.append("resources")
        integrations.append("max-notifications")
    return ModuleComposition(preset=preset, modules=modules, integrations=integrations)


def assert_published_admin_contract(selection):
    package = assemble_module_sources(PROJECT, CONFIG, selection)
    assert package.plan.roles == ("customer", "staff", "admin")
    assert {
        MIGRATION,
        REVOCATION,
        f"{BASE}/store.ts",
        f"{BASE}/rpc.ts",
        f"{BASE}/admin-access.ts",
        ".omnia/management.json",
    } <= (package.files.keys())
    route = package.files["src/app/api/omnia/owner/route.ts"]
    assert route.index("verifyOwnerAssertion(request, raw, contract)") < route.index(
        "await handleModuleAdminLink("
    )
    return package


@pytest.mark.parametrize("preset", get_args(PresetId))
@pytest.mark.parametrize("module", get_args(ModuleId))
def test_published_admin_contract_for_each_module_in_each_preset(preset, module):
    package = assert_published_admin_contract(selection_for(preset, module))
    assert module in package.plan.install_order


@pytest.mark.parametrize(
    "selection",
    [
        ModuleComposition(
            preset="beauty", modules=["calculator", "requests", "documents", "ai_tasks"]
        ),
        ModuleComposition(
            preset="retail",
            modules=["booking", "payments", "reminders"],
            integrations=["max-notifications", "yookassa"],
        ),
        ModuleComposition(
            preset="cafe",
            modules=list(get_args(ModuleId)),
            integrations=list(get_args(IntegrationId)),
        ),
    ],
    ids=["forms-only-business", "appointments-and-payments", "all-modules-and-integrations"],
)
def test_published_admin_contract_for_custom_compositions(selection):
    package = assert_published_admin_contract(selection)
    assert set(package.plan.composition.integrations) == set(selection.integrations)


def test_published_team_link_on_existing_business_database(tmp_path):
    """Run the actual generated server action, owner handler and role lookup on PostgreSQL."""
    database = os.environ.get("QA_MAX_MODULE_TEST_DATABASE_URL")
    if not database and os.environ.get("GITHUB_ACTIONS") == "true":
        # The API CI job provides an ephemeral, loopback Postgres service on each shard.
        database = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    if not database:
        pytest.skip("Set QA_MAX_MODULE_TEST_DATABASE_URL to a disposable loopback database")
    template = Path(__file__).resolve().parents[2] / "orchestrator/templates/max-miniapp-nextjs"
    deps = Path(os.environ.get("QA_MAX_MODULE_NODE_MODULES", template / "node_modules")).resolve()
    for package in ("typescript", "pg"):
        if not (deps / package / "package.json").is_file():
            if os.environ.get("GITHUB_ACTIONS") == "true":
                pytest.fail(f"Missing CI template dependency {package}")
            pytest.skip(f"Install locked template dependencies for {package}")
    package = assert_published_admin_contract(
        ModuleComposition(
            preset="retail",
            modules=["orders", "booking"],
        )
    )
    for name, content in package.files.items():
        if name.startswith(("drizzle/", "src/lib/")) and name.endswith((".ts", ".json", ".sql")):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    script = Path(__file__).with_name("fixtures") / "max_published_admin_flow.cjs"
    subprocess.run(
        ["node", "--test", str(script)],
        check=True,
        timeout=90,
        env={
            **os.environ,
            "QA_MAX_MODULE_NODE_MODULES": str(deps),
            "QA_MAX_MODULE_TEST_DATABASE_URL": database,
            "QA_MAX_MODULE_COMPILED_APP": str(tmp_path),
        },
    )
