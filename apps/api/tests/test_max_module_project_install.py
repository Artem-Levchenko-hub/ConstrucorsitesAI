import json
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project import Project
from yleum_api.models.snapshot import Snapshot
from yleum_api.models.user import User
from yleum_api.routers import max_module_projects, projects
from yleum_api.schemas.max_module_apps import (
    ModuleCatalogPage,
    ModuleComposition,
    ModuleInstallReceipt,
    decode_module_theme,
)
from yleum_api.services import orchestrator_client, orchestrator_placement, repo
from yleum_api.services.max_module_composition import compile_module_project
from yleum_api.services.max_module_interface import DESIGN_PATH
from yleum_api.services.max_module_package import (
    APPEARANCE_CATALOG_PATH,
    COMPOSITION_PATH,
    INITIAL_APPEARANCE_PATH,
)
from yleum_api.services.promotion_permit import workspace_revision_digest


@pytest.mark.parametrize(
    ("appearance", "home"), [
        (None, {}),
        (
            {"palette_id": "espresso", "typography_id": "lora-onest"},
            {"home_title": "Наша студия", "home_description": "О" * 499 + "."},
        ),
    ],
)
async def test_module_creation_and_install_are_owner_bound_and_ai_free(
    client, db_session, monkeypatch, appearance, home,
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
            assert APPEARANCE_CATALOG_PATH in files
            assert "src/app/module-fonts/[file]/route.ts" in files
            assert json.loads(files[DESIGN_PATH]) == ({"roles": {"customer": home}} if home else {})
            if appearance:
                assert json.loads(files[INITIAL_APPEARANCE_PATH]) == appearance
                assert "module-theme:v2:" in files["src/lib/omnia/max-config.ts"]
            else:
                assert INITIAL_APPEARANCE_PATH not in files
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
        **{key: f" {value} " for key, value in home.items()},
    }
    if appearance:
        payload["appearance"] = appearance
    initial = await client.post("/api/max/module-projects", json=payload)
    assert initial.status_code == 201, initial.text
    repeated = await client.post("/api/max/module-projects", json=payload | home)
    assert repeated.json() == initial.json()
    changed = await client.post("/api/max/module-projects", json={**payload, "name": "Other"})
    assert changed.status_code == 409
    changed_theme = await client.post("/api/max/module-projects", json={
        **payload, "appearance": {"palette_id": "pine"},
    })
    assert changed_theme.status_code == 409
    edited_home = {"home_title": "Новый заголовок", "home_description": "Новое описание"}
    for key, value in edited_home.items():
        changed_text = await client.post("/api/max/module-projects", json=payload | {key: value})
        assert changed_text.status_code == 409
        assert changed_text.json()["error"]["code"] == "idempotency_conflict"
    project_id = initial.json()["id"]
    config = await db_session.get(MaxProjectConfig, UUID(project_id))
    assert config is not None
    if appearance:
        initial_theme = decode_module_theme(config.config["brand_colors"])
        assert initial_theme is not None
        assert initial_theme.palette_id == "espresso"
        assert initial_theme.typography_id == "lora-onest"
    else:
        assert config.config["brand_colors"] == ""
    path = f"/api/max/module-projects/{project_id}"

    app.dependency_overrides[get_current_user] = lambda: outsider
    denied = await client.post(f"{path}/install")
    assert denied.status_code == 404
    assert (await client.get(f"{path}/catalog")).status_code == 404
    assert (await client.get(f"{path}/theme")).status_code == 404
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
    theme = await client.get(f"{path}/theme")
    assert theme.status_code == 200 and theme.json()["supports_catalog"], theme.text
    assert theme.json()["catalog_status"] == "supported"
    assert theme.json()["theme"]["legacy"] == "none"
    for field in ("palette_id", "typography_id"):
        assert theme.json()["theme"].get(field) == (appearance or {}).get(field)
    if appearance:
        with monkeypatch.context() as legacy:
            legacy.setattr(
                max_module_projects, "_snapshot_appearance_catalog", lambda *_: ("legacy", None),
            )
            old_theme = await client.get(f"{path}/theme")
            assert old_theme.status_code == 200 and not old_theme.json()["supports_catalog"]
            assert "palette_id" not in old_theme.json()["theme"]
            denied_theme = await client.put(
                f"{path}/theme", json={"theme": theme.json()["theme"], "version": 1},
            )
            assert denied_theme.status_code == 409

        with monkeypatch.context() as older_catalog:
            older_catalog.setattr(
                max_module_projects, "_snapshot_appearance_catalog",
                lambda *_: ("needs_update", None),
            )
            pinned = await client.get(f"{path}/theme")
            assert pinned.status_code == 200 and not pinned.json()["supports_catalog"]
            assert pinned.json()["catalog_status"] == "needs_update"
            assert pinned.json()["theme"]["palette_id"] == "espresso"
            cannot_apply = await client.put(
                f"{path}/theme", json={"theme": theme.json()["theme"], "version": 1},
            )
            assert cannot_apply.status_code == 409

        with monkeypatch.context() as compatible:
            choices = max_module_projects.ModuleCatalogChoices(
                palette_ids=("espresso",), typography_ids=("lora-onest",),
            )
            compatible.setattr(
                max_module_projects, "_snapshot_appearance_catalog",
                lambda *_: ("supported", choices),
            )
            available = await client.get(f"{path}/theme")
            assert available.status_code == 200 and available.json()["supports_catalog"]
            assert available.json()["catalog_choices"] == {
                "palette_ids": ["espresso"], "typography_ids": ["lora-onest"],
            }
            missing_theme = {**theme.json()["theme"], "palette_id": "cobalt"}
            missing = await client.put(f"{path}/theme", json={"theme": missing_theme, "version": 1})
            assert missing.status_code == 409

        with monkeypatch.context() as offline_repo:
            def unavailable_catalog(*_):
                raise RuntimeError("Storage unavailable")

            offline_repo.setattr(
                max_module_projects, "_snapshot_appearance_catalog", unavailable_catalog,
            )
            saved_theme = await client.get(f"{path}/theme")
            assert saved_theme.status_code == 200 and not saved_theme.json()["supports_catalog"]
            assert saved_theme.json()["catalog_status"] == "unavailable"
            assert saved_theme.json()["theme"]["palette_id"] == "espresso"
            cannot_verify = await client.put(
                f"{path}/theme", json={"theme": theme.json()["theme"], "version": 1},
            )
            assert cannot_verify.status_code == 503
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

    if home:
        # The catalog handler ends its transaction before the cell request.
        # This fixture shares a session and a user instance across requests.
        await db_session.refresh(owner)
        current = await client.get(f"{path}/interface")
        assert current.status_code == 200, current.text
        roles = current.json()["design"]["roles"]
        assert set(roles) == {"customer"}
        assert {key: roles["customer"][key] for key in home} == home
        start = await db_session.get(Snapshot, module_record.snapshot_id)
        project = await db_session.get(Project, module_record.project_id)
        assert start is not None and project is not None
        plan = compile_module_project(ModuleComposition(
            preset="beauty", modules=["catalog", "booking", "forms"],
        ))
        edited = Snapshot(
            project_id=project.id, parent_id=start.id, commit_sha=repo.commit_files(
                project.id,
                {
                    COMPOSITION_PATH: plan.model_dump_json(),
                    DESIGN_PATH: json.dumps({"roles": {"customer": edited_home}}),
                },
                "Update installed modules and home copy", parent_sha=start.commit_sha,
            ),
        )
        db_session.add(edited)
        await db_session.flush()
        project.current_snapshot_id = edited.id
        module_record.composition = plan.composition.model_dump(mode="json")
        await db_session.commit()

        retry = await client.post("/api/max/module-projects", json=payload)
        assert retry.status_code == 201, retry.text
        assert retry.json()["id"] == project_id and retry.json()["snapshot_id"] == str(edited.id)
        for changed_settings in (edited_home, {"composition": module_record.composition}):
            changed = await client.post("/api/max/module-projects", json=payload | changed_settings)
            assert changed.status_code == 409
        assert installer.await_count == 4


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
