from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.restoration import Restoration
from yleum_api.models.snapshot import Snapshot
from yleum_api.schemas.max_module_apps import ModuleComposition, ModuleInterfaceDesign
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import max_module_update
from yleum_api.services.max_module_composition import compile_module_project
from yleum_api.services.max_module_package import COFFEE_ILLUSTRATION, assemble_module_sources
from yleum_api.services.promotion_permit import workspace_revision_digest


def sources():
    return {
        ".omnia/cell.json": '{"version": 1}',
        "src/lib/modular/composition.json": '{"modules": ["booking"]}',
        "package.json": '{"name": "existing"}',
        "drizzle/0100_module_team.sql": "create table module_team (id text);",
        "drizzle/0140_module_booking.sql": "create table module_bookings (id text);",
        "src/app/page.tsx": "old page",
    }


def test_module_update_only_stages_the_interface_overlay():
    previous = sources()
    latest = previous | {
        "src/app/page.tsx": "new page",
        "src/lib/modular/navigation.ts": "new navigation",
        COFFEE_ILLUSTRATION: "<svg/>",
        "package.json": '{"name": "different-package"}',
    }
    assert max_module_update.interface_overlay(previous, latest) == {
        "src/app/page.tsx": "new page",
        "src/lib/modular/navigation.ts": "new navigation",
        COFFEE_ILLUSTRATION: "<svg/>",
    }
    assert previous["src/app/page.tsx"] == "old page"


@pytest.mark.parametrize("overlay", [
    max_module_update.interface_overlay,
    max_module_update.composition_overlay,
])
def test_module_package_refresh_keeps_the_existing_design_and_migrations(overlay):
    selection = ModuleComposition(
        preset="cafe",
        modules=["catalog", "cart", "orders", "booking", "payments", "analytics", "assistant"],
        integrations=["yookassa"],
    )
    config = MaxProjectConfigPayload.default_for("Кафе")
    packaged = assemble_module_sources(uuid4(), config, selection).files
    design = "src/lib/modular/interface.json"
    workflow = "src/lib/modular/workflow.tsx"
    path = "src/lib/modular/payments/view.tsx"
    saved_design = '{"roles":{"customer":{"home_title":"Наше кафе"}}}'
    # Older installations predate the shared sheet imported by the new page.
    installed = packaged | {design: saved_design, path: "previous", "src/app/page.tsx": "old"}
    for missing in (
        workflow, COFFEE_ILLUSTRATION, "src/app/ModuleSheet.tsx", "src/app/module-sheet.module.css",
    ):
        del installed[missing]

    changes = overlay(installed, packaged)
    assert installed | changes == packaged | {design: saved_design}
    assert design not in changes
    assert all(not name.startswith("drizzle/") for name in changes)
    assert overlay(installed | changes, packaged) == {}


@pytest.mark.parametrize("overlay", [
    max_module_update.interface_overlay,
    max_module_update.composition_overlay,
])
def test_refresh_upgrades_only_the_stock_legacy_shell(overlay):
    layout = "src/app/layout.tsx"
    legacy = (Path(__file__).parent / "fixtures/max_legacy_module_layout.tsx.txt").read_text(
        encoding="utf-8",
    )
    packaged = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Салон"),
        ModuleComposition(preset="beauty", modules=["catalog", "booking"], integrations=[]),
    ).files
    current = packaged[layout]
    for script in ("omnia-inspector.js", "omnia-brief-narration.js"):
        assert f'{{!modular && <Script src="/{script}"' in current
    assert "src/lib/modular/composition.json" in packaged
    assert "max-web-app.js" in current and "MaxAppProvider" in current
    for original in (legacy, legacy.replace("\n", "\r\n")):
        installed = packaged | {layout: original}
        changes = overlay(installed, packaged)
        assert changes == {layout: current}
        assert overlay(installed | changes, packaged) == {}
    custom = legacy.replace("<body>", '<body className="salon">')
    assert overlay(packaged | {layout: custom}, packaged) == {}


def test_existing_salon_gets_navigation_and_mobile_visit_fixes_without_a_database_change():
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Салон"),
        ModuleComposition(preset="beauty", modules=["catalog", "booking"]),
    ).files
    page = "src/app/page.tsx"
    booking = "src/lib/modular/booking/"
    paths = (
        page,
        "src/app/module-app.module.css",
        booking + "view.tsx",
        booking + "booking.module.css",
    )
    changed = {path: package[path] for path in paths}
    previous = package | dict.fromkeys(changed, "previous interface")
    for overlay in (max_module_update.interface_overlay, max_module_update.composition_overlay):
        assert overlay(previous, package) == changed
    # Section switches must also work when a client router response is discarded.
    assert 'from "next/link"' not in package[page]
    assert '<a href={sectionHref(entry.id)}' in package[page]
    assert 'aria-current={active === entry.id ? "page" : undefined}' in package[page]


def test_salon_refresh_repairs_missing_module_tables_without_changing_existing_sql():
    package = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Салон"),
        ModuleComposition(
            preset="beauty", modules=["catalog", "booking", "reminders"],
            integrations=["max-notifications"],
        ),
    ).files
    missing = {
        "drizzle/0200_module_delivery_errors.sql",
        "drizzle/0201_module_customer_notes.sql",
    }
    installed = {path: value for path, value in package.items() if path not in missing}
    changes = max_module_update.composition_overlay(installed, package)
    assert changes == {path: package[path] for path in missing}
    assert max_module_update.composition_overlay(installed | changes, package) == {}
    with pytest.raises(ValueError, match="schema"):
        max_module_update.interface_overlay(installed, package)
    with pytest.raises(ValueError, match="миграции"):
        max_module_update.composition_overlay(package, installed)
    for path in missing:
        with pytest.raises(ValueError, match="миграции"):
            max_module_update.composition_overlay(package, package | {path: "changed"})


def test_refresh_recognizes_every_shipped_module_migration_and_protects_legacy_sql():
    root = Path(max_module_update.__file__).parents[1] / "templates/max-modular/v1"
    shipped = {f"drizzle/{path.name}": path.read_text(encoding="utf-8")
               for path in root.glob("**/drizzle/*.sql")}
    assert shipped
    files = shipped | {"drizzle/0003_owner_management.sql": "platform schema"}
    assert max_module_update._module_migrations(files) == shipped
    with pytest.raises(ValueError, match="миграции"):
        max_module_update._module_migrations({"drizzle/0190_unknown.sql": "custom"})


def test_module_update_adds_canonical_dependencies_and_preserves_old_migrations():
    def composition(modules, integrations):
        return compile_module_project(ModuleComposition(
            preset="cafe", modules=modules, integrations=integrations,
        )).model_dump_json()

    installed = sources() | {
        "src/lib/modular/composition.json": composition(["booking"], []),
        "drizzle/0003_owner_management.sql": "platform schema",
    }
    new_composition = composition(["booking"], ["yookassa"])
    next_files = installed | {
        "src/lib/modular/composition.json": new_composition,
        "drizzle/0151_module_online_payments.sql": "additional table",
        "src/app/api/omnia/owner/route.ts": "module integration bridge",
        "package.json": '{"name":"do not replace"}',
    }
    assert max_module_update.composition_overlay(installed, next_files) == {
        path: next_files[path] for path in (
            "src/lib/modular/composition.json",
            "drizzle/0151_module_online_payments.sql",
            "src/app/api/omnia/owner/route.ts",
        )
    }
    with pytest.raises(ValueError, match="миграции"):
        max_module_update.composition_overlay(
            installed, next_files | {"drizzle/0140_module_booking.sql": ""},
        )
    with pytest.raises(ValueError, match="Можно добавить"):
        max_module_update.composition_overlay(
            installed, next_files | {
                "src/lib/modular/composition.json": composition(["catalog"], []),
            },
        )


async def test_active_module_package_requires_exact_restore_receipt():
    project, owner, workspace, install_snapshot, active = (uuid4() for _ in range(5))
    record = MaxModuleProject(
        project_id=project, owner_id=owner, workspace_id=workspace, snapshot_id=install_snapshot,
        source_revision="a" * 64,
    )
    base = Snapshot(id=active, project_id=project, commit_sha="b" * 40)
    session = AsyncMock()
    session.scalar.return_value = Restoration(
        idempotency_key="module-interface-v1:" + "a" * 64,
        source_binding={"database_strategy": "preserve_current"},
        runtime_result={"observed": {
            "applied": True, "source_revision": workspace_revision_digest(sources()),
        }},
    )
    await max_module_update._verify_current_package(session, record, base, sources())
    with pytest.raises(ApiError, match="проверенной версией"):
        await max_module_update._verify_current_package(
            session, record, base, sources() | {"unexpected": "content"},
        )


@pytest.mark.parametrize(
    ("path", "replacement", "message"),
    [
        ("drizzle/0140_module_booking.sql", "alter table module_bookings", "schema"),
        ("drizzle/0151_module_online_payments.sql", "create table new_payments", "schema"),
        (".omnia/cell.json", '{"version": 2}', "contract"),
        ("src/lib/modular/composition.json", '{"modules": ["catalog"]}', "contract"),
    ],
)
def test_module_update_rejects_contract_changes(path, replacement, message):
    previous = sources()
    with pytest.raises(ValueError, match=message):
        max_module_update.interface_overlay(previous, previous | {path: replacement})


@pytest.mark.parametrize("strategy", ["preserve_current", "replace_verified_empty"])
async def test_module_update_apply_requires_the_original_database(monkeypatch, strategy):
    project, owner, operation_id, snapshot = (uuid4() for _ in range(4))
    operation = Restoration(
        id=operation_id, project_id=project, owner_id=owner, base_draft_snapshot_id=snapshot,
        idempotency_key="module-interface-v1:" + "a" * 64,
        source_binding={"database_strategy": strategy}, execution_policy="manual",
    )
    session = AsyncMock()
    session.get.return_value = operation
    monkeypatch.setattr(max_module_update, "require_generation_admission", AsyncMock())
    monkeypatch.setattr(max_module_update, "assert_no_active_migration", AsyncMock())
    apply = AsyncMock()
    monkeypatch.setattr(max_module_update.restorations, "apply_restoration", apply)
    runtime = AsyncMock()
    if strategy != "preserve_current":
        with pytest.raises(ApiError) as error:
            await max_module_update.apply_module_update(
                session, project, owner, operation_id, snapshot, 7, runtime,
            )
        assert error.value.status_code == 409
        apply.assert_not_awaited()
        return
    await max_module_update.apply_module_update(
        session, project, owner, operation_id, snapshot, 7, runtime,
    )
    request = apply.await_args.args[4]
    assert request.expected_draft_snapshot_id == snapshot
    assert request.report_revision == 7


async def test_published_module_interface_prepares_a_separate_exact_draft(monkeypatch):
    p, owner, ws, snapshot = (uuid4() for _ in range(4))
    project = SimpleNamespace(
        id=p, source="modules", template="max_miniapp", current_snapshot_id=snapshot,
    )
    settings = MaxProjectConfigPayload.default_for("Кафе")
    package = assemble_module_sources(
        p, settings, ModuleComposition(preset="cafe", modules=["catalog"]),
    )
    record = MaxModuleProject(
        project_id=p, owner_id=owner, workspace_id=ws, snapshot_id=snapshot,
        source_revision=workspace_revision_digest(package.files),
        composition=package.plan.composition.model_dump(mode="json"),
    )
    session = AsyncMock()
    session.add = Mock()
    session.scalar.return_value = uuid4()  # Any published-integration lookup finds a row.
    session.get.side_effect = [
        record, SimpleNamespace(owner_id=owner, config=settings.model_dump(mode="json")),
        Snapshot(id=snapshot, project_id=p, commit_sha="a" * 40),
        SimpleNamespace(owner_id=owner, project_id=p, state="ready", deleted_at=None),
        None,
    ]
    monkeypatch.setattr(max_module_update, "require_generation_admission", AsyncMock())
    monkeypatch.setattr(max_module_update, "assert_no_active_migration", AsyncMock())
    monkeypatch.setattr(max_module_update, "_find_update", AsyncMock(return_value=None))
    monkeypatch.setattr(
        max_module_update.restorations, "lock_restoration_admission",
        AsyncMock(return_value=project),
    )
    monkeypatch.setattr(max_module_update.repo, "read_files", lambda *_: package.files)
    prepared = {}

    def stage(*_, overrides):
        prepared.update(overrides)
        return {"commit_sha": "b" * 40}

    monkeypatch.setattr(max_module_update.repo, "prepare_restore_commit", stage)
    monkeypatch.setattr(max_module_update, "record_manual_version", AsyncMock(
        return_value=SimpleNamespace(id=uuid4()),
    ))
    create = AsyncMock()
    monkeypatch.setattr(max_module_update.restorations, "create_restoration", create)
    design = ModuleInterfaceDesign.model_validate({"roles": {"customer": {
        "home_title": "Меню", "primary": "catalog", "home_blocks": ["action", "intro"],
        "screens": {"catalog": {"screen_blocks": ["module", "intro"]}},
    }}})

    await max_module_update.prepare_module_update(
        session, p, owner, snapshot, AsyncMock(), design=design, request_id=uuid4(),
    )

    assert project.current_snapshot_id == snapshot
    path = "src/lib/modular/interface.json"
    assert set(prepared) == {path}
    assert ModuleInterfaceDesign.model_validate_json(prepared[path]) == design
    assert create.await_args.kwargs == {"module_update": True}
    assert create.await_args.args[3].expected_draft_snapshot_id == snapshot


def test_provider_upgrade_requires_known_source_and_preserves_custom_code(monkeypatch):
    import hashlib

    path = "src/components/MaxAppProvider.tsx"
    original = "previous provider\n"
    monkeypatch.setattr(
        max_module_update, "_PRE_FOCUS_FIX_SHA256", hashlib.sha256(original.encode()).hexdigest(),
    )
    packaged = assemble_module_sources(
        uuid4(), MaxProjectConfigPayload.default_for("Салон"),
        ModuleComposition(preset="beauty", modules=["catalog", "booking"], integrations=[]),
    ).files
    assert "focusGeneration" in packaged[path]
    for overlay in (max_module_update.interface_overlay, max_module_update.composition_overlay):
        installed = {**packaged, path: original.replace("\n", "\r\n")}
        assert overlay(installed, packaged) == {path: packaged[path]}
        assert overlay({**installed, path: "custom"}, packaged) == {}
        assert overlay(packaged, packaged) == {}
