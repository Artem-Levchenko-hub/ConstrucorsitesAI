"""Real owner endpoints and DB CAS; runtime clients remain isolated fake transports."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.test_project_cell_runtime_api import _seed
from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.user import User
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import orchestrator_client as oc


async def seed_catalog(db_session, monkeypatch):
    owner, project, run, workspace = await _seed(db_session, monkeypatch)
    workspace.generation_run_id = None
    await db_session.commit()
    monkeypatch.setattr(oc, "get_deploy", AsyncMock(return_value={"phase": "done"}))
    monkeypatch.setattr(oc, "configure_published_cell", AsyncMock(return_value={"applied": True}))
    monkeypatch.setattr(oc, "project_cell_apply_business_config", AsyncMock(return_value=False))

    async def public_status(_project, body):
        return {"state": "pending", "desired_config_version": body["desired_config_version"],
                "controller_config_version": body["desired_config_version"],
                "reason": "runtime_not_confirmed"}

    async def preview_status(_workspace, body):
        return {"state": "deferred", "desired_config_version": body["desired_config_version"],
                "controller_config_version": body["desired_config_version"],
                "reason": "preview_sleeping"}

    monkeypatch.setattr(oc, "published_cell_config_status", public_status)
    monkeypatch.setattr(oc, "project_cell_business_config_status", preview_status)
    return owner, project, run, workspace


async def test_saved_price_recovers_after_public_delivery_is_interrupted(
    client, db_session, test_engine, monkeypatch,
):
    _owner, project, _, _ = await seed_catalog(db_session, monkeypatch)
    path = f"/api/projects/{project.id}/max/content"
    public_catalog = {"price": "190 ₽", "version": 1}
    network_available = False

    async def configure(_project_id, body):
        if not network_available:
            raise TimeoutError("first request lost before reaching the controller")
        public_catalog.update(
            price=body["business_config"]["content"][0]["price"],
            version=body["business_config_version"],
        )
        return {"applied": True}

    async def status(_project_id, body):
        desired = body["desired_config_version"]
        version = public_catalog["version"]
        return {"state": "applied" if version == desired else "pending",
                "desired_config_version": desired, "controller_config_version": version,
                "confirmed_config_version": version if version == desired else None}

    monkeypatch.setattr(oc, "configure_published_cell", configure)
    monkeypatch.setattr(oc, "published_cell_config_status", status)
    config = MaxProjectConfigPayload.default_for(project.name).model_dump(mode="json")
    config["content"] = [{"id": "tea", "title": "Tea", "price": "190 ₽"}]
    record = MaxProjectConfig(project_id=project.id, owner_id=project.owner_id, config=config)
    db_session.add(record)
    await db_session.commit()
    saved = await client.patch(path, json={"expected_config_version": 1, "content": [
        {"id": "tea", "title": "Tea", "price": "220 ₽"},
    ]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"]["config_version"] == 2
    assert saved.json()["public"]["state"] == "pending"
    assert public_catalog["price"] == "190 ₽"

    await db_session.refresh(record)
    assert getattr(record, "catalog_delivery_after", None) is not None, (
        "A lost delivery must leave a durable retry after the owner's PATCH has finished"
    )
    from yleum_api.services.max_catalog_delivery import reconcile_catalog_deliveries

    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    await reconcile_catalog_deliveries(factory)
    assert public_catalog == {"price": "190 ₽", "version": 1}
    await db_session.refresh(record)
    assert record.catalog_delivery_after is not None
    network_available = True
    record.catalog_delivery_after = datetime.now(UTC)
    await db_session.commit()
    await reconcile_catalog_deliveries(factory)

    assert public_catalog == {"price": "220 ₽", "version": 2}
    assert (await client.get(path)).json()["public"]["state"] == "applied"
    await db_session.refresh(record)
    assert record.catalog_delivery_after is None
    assert oc.project_cell_apply_business_config.await_count == 1


async def test_two_tabs_keep_ids_and_unrelated_config_with_stale_equal_convergence(
    client, db_session, monkeypatch,
):
    _owner, project, run, workspace = await seed_catalog(db_session, monkeypatch)
    before = project.current_snapshot_id
    path = f"/api/projects/{project.id}/max/content"
    first = {"expected_config_version": 0, "content": [{"id": "tea", "title": "Tea"}]}
    saved = await client.patch(path, json=first)
    assert saved.status_code == 200, saved.text
    assert saved.json()["saved"] == {"state": "saved", "config_version": 1}
    assert saved.json()["public"]["state"] == "pending"
    assert saved.json()["preview"]["state"] == "deferred"
    second = {"expected_config_version": 1, "content": [{"id": "tea", "title": "New tea"}]}
    assert (await client.patch(path, json=second)).status_code == 200
    conflict = await client.patch(path, json=first)
    assert conflict.status_code == 409
    second["expected_config_version"] = 0
    repeated = await client.patch(path, json=second)
    assert repeated.status_code == 200 and repeated.json()["config_version"] == 2
    fresh = await client.get(path)
    assert fresh.json()["content"][0]["id"] == "tea"
    assert fresh.json()["content"][0]["title"] == "New tea"
    assert fresh.headers["cache-control"] == "no-store"
    record = await db_session.get(MaxProjectConfig, project.id)
    assert record.config["summary"] == "Мини-приложение для пользователей MAX"
    await db_session.refresh(project)
    await db_session.refresh(run)
    await db_session.refresh(workspace)
    assert project.current_snapshot_id == before
    assert run.status == "completed" and workspace.fencing_epoch == 7
    assert workspace.generation_run_id is None


async def test_saved_survives_public_outage_and_legacy_put_requires_content_baseline(
    client, db_session, monkeypatch,
):
    _, project, _, _ = await seed_catalog(db_session, monkeypatch)
    monkeypatch.setattr(
        oc, "configure_published_cell", AsyncMock(side_effect=oc.OrchestratorUnavailable("outage")),
    )
    path = f"/api/projects/{project.id}/max/content"
    payload = {"expected_config_version": 0, "content": [{"id": "tea", "title": "Tea"}]}
    assert (await client.patch(path, json=payload)).status_code == 200
    fresh = await client.get(path)
    assert fresh.json()["config_version"] == 1 and fresh.json()["content"][0]["id"] == "tea"
    config_path = f"/api/projects/{project.id}/max/config"
    config = (await client.get(config_path)).json()["config"]
    config["content"] = []
    assert (await client.put(config_path, json=config)).status_code == 409
    stale = await client.put(config_path, json=config, headers={"X-Max-Config-Version": "0"})
    assert stale.status_code == 409
    assert (await client.get(path)).json()["config_version"] == 1


@pytest.mark.parametrize("principal", ["foreign", "anonymous", "unauthenticated"])
async def test_catalog_owner_boundary(client, db_session, monkeypatch, principal):
    from yleum_api.services.generation_deployment_drain import begin_drain

    owner, project, _, _ = await seed_catalog(db_session, monkeypatch)
    if principal == "foreign":
        other = User(email="catalog-foreign@example.com", password_hash="x", is_anon=False)
        db_session.add(other)
        await db_session.commit()
        app.dependency_overrides[get_current_user] = lambda: other
    elif principal == "anonymous":
        owner.is_anon = True
        await db_session.commit()
    else:
        app.dependency_overrides.pop(get_current_user)
    path = f"/api/projects/{project.id}/max/content"
    assert (await client.get(path)).status_code in {401, 403, 404}
    denied = await client.patch(path, json={"expected_config_version": 0, "content": []})
    assert denied.status_code in {401, 403, 404}
    await begin_drain(db_session, "3" * 40)
    await db_session.commit()
    base = f"/api/projects/{project.id}/max/release-"
    patch = await client.patch(
        base + "content", json={"expected_config_version": 0, "content": []},
    )
    put = await client.put(
        base + "config", headers={"X-Max-Config-Version": "0"},
        json=MaxProjectConfigPayload.default_for("Denied").model_dump(mode="json"),
    )
    assert patch.status_code in {401, 403, 404} and put.status_code in {401, 403, 404}
    assert await db_session.get(MaxProjectConfig, project.id) is None


async def test_release_saves_latest_version_without_runtime_then_delivers(
    client, db_session, test_engine, monkeypatch,
):
    from sqlalchemy import text

    from yleum_api.services.generation_deployment_drain import begin_drain, end_drain
    from yleum_api.services.max_catalog_delivery import reconcile_catalog_deliveries

    owner, project, _, workspace = await seed_catalog(db_session, monkeypatch)
    head = project.current_snapshot_id
    path = f"/api/projects/{project.id}/max"
    payload = MaxProjectConfigPayload.default_for("Release edit").model_dump(mode="json")
    headers = {"X-Max-Config-Version": "0"}
    put = f"{path}/release-config"
    patch = f"{path}/release-content"
    assert (await client.put(put, headers=headers, json=payload)).status_code == 503
    sha = "1" * 40
    await begin_drain(db_session, sha)
    await db_session.commit()
    assert (await client.put(put, json=payload)).status_code == 422
    async with test_engine.begin() as competing:
        await competing.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:pid))"), {"pid": str(project.id)},
        )
        busy = await client.put(put, headers=headers, json=payload)
        assert busy.status_code == 503 and busy.json()["error"]["code"] == "generation_draining"
    assert await db_session.get(MaxProjectConfig, project.id) is None
    for _ in range(2):
        save = await client.put(put, headers=headers, json=payload)
        assert save.status_code == 200, save.text
        assert save.json()["config_version"] == 1
        assert save.json()["application_mode"] == "runtime"
        assert save.json()["synced_snapshot_id"] is None
    content = [{"id": "coffee", "title": "Latte", "price": "250 ₽"}]
    for _ in range(2):
        saved = await client.patch(patch, json={"expected_config_version": 1, "content": content})
        assert saved.status_code == 200 and saved.json()["saved"]["config_version"] == 2
        assert saved.json()["public"]["state"] == "pending"
        assert saved.json()["preview"]["state"] == "deferred"
    assert (await client.put(put, headers=headers, json=payload)).status_code == 409
    stale = await client.patch(patch, json={"expected_config_version": 1, "content": []})
    assert stale.status_code == 409
    fetched = (await client.get(f"{path}/config")).json()
    assert fetched["config"]["app_name"] == "Release edit"
    assert fetched["config"]["content"][0]["title"] == "Latte"
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    await reconcile_catalog_deliveries(factory)
    oc.get_deploy.assert_not_awaited()
    oc.configure_published_cell.assert_not_awaited()
    oc.project_cell_apply_business_config.assert_not_awaited()
    await end_drain(db_session, sha)
    record = await db_session.get(MaxProjectConfig, project.id)
    assert record.catalog_delivery_after is not None
    record.catalog_delivery_after = datetime.now(UTC)
    await db_session.commit()
    monkeypatch.setattr(oc, "project_cell_business_config_status", AsyncMock(return_value={
        "state": "deferred", "desired_config_version": 2, "controller_config_version": 1,
    }))
    oc.project_cell_apply_business_config.return_value = True
    await reconcile_catalog_deliveries(factory)
    await reconcile_catalog_deliveries(factory)
    oc.configure_published_cell.assert_awaited_once()
    oc.project_cell_apply_business_config.assert_awaited_once()
    call = oc.project_cell_apply_business_config.await_args
    assert call.args == (workspace.id,) and call.kwargs["version"] == 2
    assert call.kwargs["owner_id"] == owner.id
    assert call.kwargs["config"]["content"][0]["title"] == "Latte"
    await db_session.refresh(record)
    assert record.catalog_delivery_after is None and record.synced_snapshot_id == head
    await db_session.refresh(project)
    assert project.current_snapshot_id == head


async def test_release_legacy_project_cannot_edit_sources(client, db_session, monkeypatch):
    from yleum_api.services.generation_deployment_drain import begin_drain

    _, project, _, _ = await _seed(db_session, monkeypatch, cell=False)
    await begin_drain(db_session, "2" * 40)
    await db_session.commit()
    path = f"/api/projects/{project.id}/max/release-config"
    payload = MaxProjectConfigPayload.default_for("No source rewrite").model_dump(mode="json")
    response = await client.put(path, headers={"X-Max-Config-Version": "0"}, json=payload)
    assert response.status_code == 503 and response.json()["error"]["code"] == "generation_draining"
    assert await db_session.get(MaxProjectConfig, project.id) is None
