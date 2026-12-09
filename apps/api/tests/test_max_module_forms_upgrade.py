"""Exercise the actual assembled forms package with isolated PostgreSQL."""

import os
from pathlib import Path
from subprocess import run
from uuid import UUID

import pytest

from yleum_api.schemas.max_module_apps import ModuleComposition
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.max_module_package import assemble_module_sources


def package(modules):
    return assemble_module_sources(
        UUID(int=4),
        MaxProjectConfigPayload.default_for("Заявки"),
        ModuleComposition(preset="cafe", modules=modules, integrations=[]),
    ).files


@pytest.mark.parametrize("modules", [["forms"], ["requests", "cart"], ["requests", "booking"]])
def test_request_targets_reference_only_installed_modules(modules):
    files = package(modules)
    targets = files["src/lib/modular/forms/targets.ts"]
    assert ("../cart/store" in targets) == ("cart" in modules)
    assert ("../booking/store" in targets) == ("booking" in modules)
    assert "src/lib/modular/forms/workflow-ui.tsx" in files
    assert "drizzle/0192_module_form_receipts.sql" in files


def test_forms_business_path(tmp_path):
    if not all(
        os.getenv(key)
        for key in ("QA_MAX_MODULE_NODE_MODULES", "QA_MAX_MODULE_TEST_DATABASE_URL")
    ):
        pytest.skip("Set template dependencies and isolated PostgreSQL connection")
    files = package(["requests", "calculator", "documents", "orders", "booking", "ai_tasks"])
    for name, content in files.items():
        if name.endswith((".ts", ".sql", ".json")):
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    run(
        ["node", str(Path(__file__).with_name("module_forms_upgrade.cjs")), str(tmp_path)],
        check=True,
        timeout=120,
    )
