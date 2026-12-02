from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.models.restoration import Restoration
from yleum_api.services import max_module_update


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
        "package.json": '{"name": "different-package"}',
    }
    assert max_module_update.interface_overlay(previous, latest) == {
        "src/app/page.tsx": "new page",
        "src/lib/modular/navigation.ts": "new navigation",
    }
    assert previous["src/app/page.tsx"] == "old page"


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
