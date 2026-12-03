from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.user import User
from yleum_api.routers import max_module_projects, projects
from yleum_api.schemas.max_module_apps import ModuleCatalogPage, ModuleInstallReceipt
from yleum_api.services import orchestrator_client, orchestrator_placement
from yleum_api.services.promotion_permit import workspace_revision_digest


async def test_module_creation_and_install_are_owner_bound_and_ai_free(
    client, db_session, monkeypatch,
):
    owner = User(email="module-owner@example.test")
    outsider = User(email="other-owner@example.test")
    db_session.add_all([owner, outsider])
    await db_session.commit()
    owner_id = owner.id
    app.dependency_overrides[get_current_user] = lambda: owner
    monkeypatch.setattr(projects, "require_max_studio_access", AsyncMock())
    monkeypatch.setattr(projects, "assert_can_create_project", AsyncMock())
    monkeypatch.setattr(projects, "admit_new_project_cell", lambda _: True)
    monkeypatch.setattr(
        orchestrator_placement, "choose_orchestrator", AsyncMock(return_value="commerce"),
    )
    successful_starts = 0

    async def transport(binding, *, host, files=None):
        nonlocal successful_starts
        assert host == "commerce"
        assert binding.owner_id == owner.id
        if files is not None:
            assert workspace_revision_digest(files) == binding.source_revision
            assert "drizzle/0140_module_booking.sql" in files
            assert str(binding.project_id) in files["src/lib/max/session.ts"]
            successful_starts += 1
            return ModuleInstallReceipt(binding=binding, state="preparing")
        if successful_starts == 1:
            return ModuleInstallReceipt(binding=binding, state="interrupted")
        ready = successful_starts > 1
        return ModuleInstallReceipt(
            binding=binding,
            state="ready" if ready else "pending",
            fencing_epoch=2 if ready else None,
            provider_ref=f"docker:{binding.workspace_id}" if ready else None,
        )

    installer = AsyncMock(side_effect=transport)
    monkeypatch.setattr(orchestrator_client, "project_cell_module_install", installer)
    catalog = AsyncMock(return_value=ModuleCatalogPage(items=[]))
    monkeypatch.setattr(orchestrator_client, "project_cell_module_catalog", catalog)
    payload = {
        "request_id": str(uuid4()),
        "name": "Проверка онлайн-записи",
        "composition": {"preset": "beauty", "modules": ["catalog", "booking"]},
    }
    initial = await client.post("/api/max/module-projects", json=payload)
    assert initial.status_code == 201, initial.text
    repeated = await client.post("/api/max/module-projects", json=payload)
    assert repeated.json() == initial.json()
    changed = await client.post("/api/max/module-projects", json={**payload, "name": "Other"})
    assert changed.status_code == 409
    project_id = initial.json()["id"]
    path = f"/api/max/module-projects/{project_id}"

    app.dependency_overrides[get_current_user] = lambda: outsider
    denied = await client.post(f"{path}/install")
    assert denied.status_code == 404
    assert (await client.get(f"{path}/catalog")).status_code == 404
    catalog.assert_not_awaited()
    installer.assert_not_awaited()

    app.dependency_overrides[get_current_user] = lambda: owner
    assert (await client.get(f"{path}/catalog")).status_code == 409
    catalog.assert_not_awaited()
    response = await client.post(f"{path}/install")
    assert response.status_code == 200 and response.json()["state"] == "preparing", response.text
    interrupted = await client.get(path)
    assert interrupted.status_code == 200 and interrupted.json()["state"] == "interrupted"
    resumed = await client.post(f"{path}/install")
    assert resumed.status_code == 200 and resumed.json()["state"] == "preparing"
    status = await client.get(path)
    assert status.status_code == 200 and status.json()["state"] == "ready", status.text
    assert (await client.post(f"{path}/install")).json() == status.json()
    assert installer.await_count == 4
    cursor = uuid4()
    catalog_response = await client.get(f"{path}/catalog", params={"after": str(cursor)})
    assert catalog_response.status_code == 200 and catalog_response.json() == {
        "items": [], "next_cursor": None,
    }
    assert catalog_response.headers["cache-control"] == "no-store"
    module_record = await db_session.scalar(select(MaxModuleProject))
    assert module_record is not None
    catalog.assert_awaited_once_with(
        module_record.workspace_id, module_record.project_id, owner_id, cursor, host="commerce",
    )
    assert await db_session.scalar(select(func.count()).select_from(MaxModuleProject)) == 1
    assert await db_session.scalar(select(func.count()).select_from(GenerationRun)) == 0


@pytest.mark.parametrize("drained", [True, False])
async def test_module_install_respects_deployment_admission(drained, monkeypatch):
    from types import SimpleNamespace

    from yleum_api.core.errors import ApiError

    session = AsyncMock()
    project_id, owner, snapshot_id = uuid4(), uuid4(), uuid4()
    project = SimpleNamespace(id=project_id, current_snapshot_id=snapshot_id)
    record = SimpleNamespace(snapshot_id=snapshot_id, source_revision="1" * 64)
    workspace = SimpleNamespace(id=uuid4(), state="provisioning")
    session.get.return_value = SimpleNamespace(
        id=snapshot_id, project_id=project_id, commit_sha="2" * 40,
    )
    monkeypatch.setattr(
        max_module_projects, "_owned", AsyncMock(return_value=(project, record, workspace)),
    )
    failure = ApiError("generation_draining", "Drained", 503) if drained else None
    admission = AsyncMock(side_effect=failure)
    monkeypatch.setattr(max_module_projects, "require_generation_admission", admission)
    read = AsyncMock(return_value={"file": "changed"})
    monkeypatch.setattr(max_module_projects.asyncio, "to_thread", read)
    transport = AsyncMock()
    monkeypatch.setattr(orchestrator_client, "project_cell_module_install", transport)

    with pytest.raises(ApiError) as error:
        await max_module_projects._installation(session, project_id, owner, start=True)
    assert error.value.code == ("generation_draining" if drained else "conflict")
    assert read.await_count == (0 if drained else 1)
    transport.assert_not_awaited()
