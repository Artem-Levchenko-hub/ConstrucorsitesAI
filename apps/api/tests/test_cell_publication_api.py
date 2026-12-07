from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from tests.test_cell_publication_evidence import evidence
from yleum_api.core.crypto import encrypt_strong
from yleum_api.core.deps import get_current_user
from yleum_api.main import app
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.user import User
from yleum_api.services import orchestrator_client, project_cell_runtime


async def seed(session):
    value = evidence()
    project, run = value["project"], value["run"]
    user = User(
        id=project.owner_id,
        email="publish-owner@example.com",
        password_hash="test",
        email_verified_at=datetime.now(UTC),
        status="active",
        is_anon=False,
    )
    session.add(user)
    await session.flush()
    snapshot_id = project.current_snapshot_id
    project.current_snapshot_id = None
    session.add(project)
    await session.flush()
    run.prompt_hash, run.idempotency_key = "0" * 64, uuid4().hex
    value["snapshot"].prompt_text = "Create a real app"
    session.add_all([run, value["snapshot"]])
    await session.flush()
    project.current_snapshot_id = snapshot_id
    session.add(value["workspace"])
    await session.flush()
    session.add_all([value["candidate"], value["proof"]])
    await session.flush()
    session.add_all(value["results"])
    integration = MaxIntegration(
        project_id=project.id,
        owner_id=user.id,
        status="verified",
        bot_token_enc=encrypt_strong("disposable-test-bot"),
        webhook_secret_enc=encrypt_strong("disposable-test-webhook"),
        verified_at=datetime.now(UTC),
    )
    session.add(integration)
    session.add(
        MaxProjectConfig(
            project_id=project.id,
            owner_id=user.id,
            config_version=2,
            config={
                "app_name": "Warehouse",
                "app_type": "custom",
                "summary": "Stock records",
                "primary_action": "Add stock",
                "operator": {"legal_name": "QA owner"},
                "support": {"email": "qa@example.com"},
                "legal": {"terms_accepted": True},
            },
        )
    )
    await session.commit()
    app.dependency_overrides[get_current_user] = lambda: user
    return value, integration


async def test_publish_submits_only_the_current_accepted_cell(client, db_session, monkeypatch):
    value, _ = await seed(db_session)
    project = value["project"]
    submit = AsyncMock(return_value={"phase": "queued", "run_id": "public-one"})
    monkeypatch.setattr(orchestrator_client, "publish_project_cell", submit)
    monkeypatch.setattr(
        project_cell_runtime,
        "_get_cell_resources",
        AsyncMock(
            return_value=SimpleNamespace(state="resources_ready"),
        ),
    )
    response = await client.post(
        f"/api/projects/{project.id}/deploy",
        json={"idempotency_key": "publish-once"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["run_id"] == "public-one"
    payload = submit.await_args.args[1]
    assert payload["candidate_id"] == str(value["candidate"].id)
    assert payload["snapshot_id"] == str(value["snapshot"].id)
    assert payload["fencing_epoch"] == 8
    assert payload["accepted_fencing_epoch"] == 7
    assert payload["runtime_env"]["MAX_BOT_TOKEN"] == "disposable-test-bot"
    assert "disposable-test" not in response.text


@pytest.mark.parametrize("interrupted", [False, True])
async def test_publish_wakes_or_replays_idle_source_then_checks_fresh_fence(
    client,
    db_session,
    monkeypatch,
    interrupted,
):
    value, _ = await seed(db_session)
    workspace = value["workspace"]
    workspace.state = "provisioning" if interrupted else "stopped"
    await db_session.commit()
    pending = SimpleNamespace(id=uuid4()) if interrupted else None
    monkeypatch.setattr(
        project_cell_runtime,
        "_unfinished_owner_wake",
        AsyncMock(return_value=pending),
    )
    ready = interrupted

    async def resources(_id):
        return SimpleNamespace(state="resources_ready" if ready else "retained")

    async def wake(session, current, *, operation):
        nonlocal ready
        assert operation is pending
        current.state, current.fencing_epoch = "ready", 9
        await session.commit()
        ready = True

    wake_mock = AsyncMock(side_effect=wake)
    monkeypatch.setattr(project_cell_runtime, "_get_cell_resources", resources)
    monkeypatch.setattr(project_cell_runtime, "_wake_owner_workspace", wake_mock)
    submit = AsyncMock(return_value={"phase": "queued", "run_id": "after-wake"})
    monkeypatch.setattr(orchestrator_client, "publish_project_cell", submit)
    response = await client.post(f"/api/projects/{value['project'].id}/deploy", json={})
    assert response.status_code == 200, response.text
    wake_mock.assert_awaited_once()
    payload = submit.await_args.args[1]
    assert payload["fencing_epoch"] == 9
    assert payload["accepted_fencing_epoch"] == 7
    assert workspace.generation_run_id is None


@pytest.mark.parametrize("reason", ["proof", "generation", "other_owner"])
async def test_publish_rejects_unproven_busy_or_other_owner(
    client,
    db_session,
    monkeypatch,
    reason,
):
    value, _ = await seed(db_session)
    if reason == "proof":
        value["results"][-1].outcome = "red"
    elif reason == "generation":
        value["run"].status = "running"
    else:
        app.dependency_overrides[get_current_user] = lambda: User(id=uuid4())
    await db_session.commit()
    submit = AsyncMock()
    monkeypatch.setattr(orchestrator_client, "publish_project_cell", submit)
    response = await client.post(f"/api/projects/{value['project'].id}/deploy", json={})
    assert response.status_code == (404 if reason == "other_owner" else 409), response.text
    submit.assert_not_awaited()


async def test_module_without_workspace_never_uses_prompt_or_timestamp(
    client, db_session, monkeypatch,
):
    value, _ = await seed(db_session)
    project = value["project"]
    project.source = "modules"
    value["snapshot"].prompt_text = "legacy description"
    await db_session.commit()
    monkeypatch.setattr(
        project_cell_runtime, "resolve_project_cell_public_selection",
        AsyncMock(return_value=SimpleNamespace(selected=False)),
    )
    monkeypatch.setattr(orchestrator_client, "get_deploy", AsyncMock(return_value={
        "phase": "done", "prod_url": "https://qa.example.test",
        "finished_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "snapshot_id": str(uuid4()), "commit_sha": value["snapshot"].commit_sha,
    }))
    response = await client.get(f"/api/projects/{project.id}/max/readiness")
    assert response.status_code == 200, response.text
    statuses = {item["id"]: item["done"] for item in response.json()["items"]}
    assert not statuses["build"]
    assert not statuses["publish"]


@pytest.mark.parametrize("exact", [False, True])
async def test_readiness_requires_published_snapshot_not_just_later_timestamp(
    client,
    db_session,
    monkeypatch,
    exact,
):
    value, _ = await seed(db_session)
    deployment = {
        "phase": "done",
        "prod_url": "https://qa.example.test",
        "finished_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        "snapshot_id": str(value["snapshot"].id if exact else uuid4()),
        "commit_sha": value["snapshot"].commit_sha,
    }
    monkeypatch.setattr(orchestrator_client, "get_deploy", AsyncMock(return_value=deployment))
    response = await client.get(f"/api/projects/{value['project'].id}/max/readiness")
    assert response.status_code == 200, response.text
    statuses = {item["id"]: item["done"] for item in response.json()["items"]}
    assert statuses["build"] is True
    assert statuses["publish"] is exact


@pytest.mark.parametrize("identity", ["exact", "snapshot", "commit", "none"])
@pytest.mark.parametrize("cell_selected", [False, True])
async def test_readiness_uses_actual_active_publication_even_after_failed_attempt(
    client, db_session, monkeypatch, identity, cell_selected
):
    value, _ = await seed(db_session)
    snapshot = value["snapshot"]
    active = {
        "release_id": "active-release",
        "prod_url": "https://active.example.test",
        "snapshot_id": str(uuid4() if identity == "snapshot" else snapshot.id),
        "commit_sha": "different" if identity == "commit" else snapshot.commit_sha,
        "finished_at": datetime.now(UTC).isoformat(),
    }
    deployment = {
        "phase": "failed" if identity != "none" else "done",
        "prod_url": "https://stale.example.test",
        "snapshot_id": str(snapshot.id),
        "commit_sha": snapshot.commit_sha,
        "active_publication": active if identity != "none" else None,
    }
    monkeypatch.setattr(orchestrator_client, "get_deploy", AsyncMock(return_value=deployment))
    if not cell_selected:
        monkeypatch.setattr(
            project_cell_runtime, "resolve_project_cell_public_selection",
            AsyncMock(return_value=SimpleNamespace(selected=False)),
        )

    response = await client.get(f"/api/projects/{value['project'].id}/max/readiness")

    assert response.status_code == 200, response.text
    statuses = {item["id"]: item["done"] for item in response.json()["items"]}
    assert statuses["publish"] is (identity == "exact")


@pytest.mark.parametrize("projection", ["present", "null", "legacy"])
async def test_deploy_wire_preserves_active_projection_and_legacy_absence(
    client, db_session, monkeypatch, projection
):
    value, _ = await seed(db_session)
    deployment = {"phase": "failed", "error": "Latest attempt failed", "run_id": "latest"}
    active = {
        "release_id": "actual-release",
        "snapshot_id": str(value["snapshot"].id),
        "commit_sha": value["snapshot"].commit_sha,
        "prod_url": "https://active.example.test",
        "finished_at": datetime.now(UTC).isoformat(),
    }
    if projection != "legacy":
        deployment["active_publication"] = (
            {**active, "runtime_env": {"MAX_BOT_TOKEN": "private-token"}}
            if projection == "present" else None
        )
    monkeypatch.setattr(orchestrator_client, "get_deploy", AsyncMock(return_value=deployment))

    response = await client.get(f"/api/projects/{value['project'].id}/deploy")

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["phase"] == "failed"
    assert payload["error"] == "Latest attempt failed"
    if projection == "legacy":
        assert "active_publication" not in payload
    else:
        assert payload["active_publication"] == (active if projection == "present" else None)
    assert "private-token" not in response.text


@pytest.mark.parametrize("explicit_empty_brief", [False, True])
async def test_launch_ready_without_optional_app_brief(
    client,
    db_session,
    monkeypatch,
    explicit_empty_brief,
):
    value, _ = await seed(db_session)
    project = value["project"]
    record = await db_session.get(MaxProjectConfig, project.id)
    config = {
        "app_name": project.name,
        "app_type": "custom",
        "summary": "Мини-приложение для пользователей MAX",
        "operator": {"legal_name": "QA owner"},
        "support": {"email": "qa@example.com"},
        "legal": {"terms_accepted": True},
        "max_url_attached": True,
    }
    if explicit_empty_brief:
        config.update(audience="", primary_action="", features=[], content=[], style="brand")
    record.config = config
    await db_session.commit()
    monkeypatch.setattr(
        orchestrator_client,
        "get_deploy",
        AsyncMock(
            return_value={
                "phase": "done",
                "prod_url": "https://qa.example.test",
                "snapshot_id": str(value["snapshot"].id),
                "commit_sha": value["snapshot"].commit_sha,
            }
        ),
    )

    readiness = await client.get(f"/api/projects/{project.id}/max/readiness")

    assert readiness.status_code == 200, readiness.text
    result = readiness.json()
    assert result["ready_to_launch"] is True
    assert result["progress"] == 100
    assert {item["id"]: item["done"] for item in result["items"]} == {
        "legal": True,
        "build": True,
        "bot": True,
        "publish": True,
        "max_url": True,
    }

    monkeypatch.setattr(
        project_cell_runtime,
        "_get_cell_resources",
        AsyncMock(
            return_value=SimpleNamespace(state="resources_ready"),
        ),
    )
    monkeypatch.setattr(
        orchestrator_client,
        "publish_project_cell",
        AsyncMock(
            return_value={
                "phase": "queued",
                "run_id": "without-app-brief",
            }
        ),
    )
    publication = await client.post(f"/api/projects/{project.id}/deploy", json={})
    assert publication.status_code == 200, publication.text
    assert publication.json()["run_id"] == "without-app-brief"


@pytest.mark.parametrize(
    "override",
    [
        {"operator": {"legal_name": ""}},
        {"operator": {"legal_name": " \t\n "}},
        {"support": {"email": None}},
    ],
)
async def test_launch_never_asks_for_owner_requisites(
    client,
    db_session,
    monkeypatch,
    override,
):
    """An account is an email and a password; the business behind a bot is
    verified by MAX. Empty owner/support fields block nothing."""
    value, _ = await seed(db_session)
    project = value["project"]
    record = await db_session.get(MaxProjectConfig, project.id)
    record.config = {**record.config, "max_url_attached": True, **override}
    await db_session.commit()
    monkeypatch.setattr(
        orchestrator_client,
        "get_deploy",
        AsyncMock(
            return_value={
                "phase": "done",
                "prod_url": "https://qa.example.test",
                "snapshot_id": str(value["snapshot"].id),
                "commit_sha": value["snapshot"].commit_sha,
            }
        ),
    )

    readiness = await client.get(f"/api/projects/{project.id}/max/readiness")
    assert readiness.status_code == 200, readiness.text
    result = readiness.json()
    assert result["ready_to_launch"] is True
    assert "business" not in {item["id"] for item in result["items"]}

    monkeypatch.setattr(
        project_cell_runtime,
        "_get_cell_resources",
        AsyncMock(
            return_value=SimpleNamespace(state="resources_ready"),
        ),
    )
    submit = AsyncMock(return_value={"phase": "queued", "run_id": "no-requisites"})
    monkeypatch.setattr(orchestrator_client, "publish_project_cell", submit)
    publication = await client.post(f"/api/projects/{project.id}/deploy", json={})
    assert publication.status_code == 200, publication.text
    submit.assert_awaited_once()


@pytest.mark.parametrize(
    ("override", "blocked_item"),
    [
        ({"legal": {"terms_accepted": False}}, "legal"),
    ],
)
@pytest.mark.parametrize("check", ["readiness", "publication"])
async def test_launch_requires_explicit_document_acceptance(
    client,
    db_session,
    monkeypatch,
    override,
    blocked_item,
    check,
):
    value, _ = await seed(db_session)
    project = value["project"]
    record = await db_session.get(MaxProjectConfig, project.id)
    record.config = {**record.config, "max_url_attached": True, **override}
    await db_session.commit()
    monkeypatch.setattr(
        orchestrator_client,
        "get_deploy",
        AsyncMock(
            return_value={
                "phase": "done",
                "prod_url": "https://qa.example.test",
                "snapshot_id": str(value["snapshot"].id),
                "commit_sha": value["snapshot"].commit_sha,
            }
        ),
    )

    if check == "readiness":
        readiness = await client.get(f"/api/projects/{project.id}/max/readiness")
        assert readiness.status_code == 200, readiness.text
        result = readiness.json()
        assert result["ready_to_launch"] is False
        assert [item["id"] for item in result["items"] if not item["done"]] == [blocked_item]
        return

    monkeypatch.setattr(
        project_cell_runtime,
        "_get_cell_resources",
        AsyncMock(
            return_value=SimpleNamespace(state="resources_ready"),
        ),
    )
    submit = AsyncMock(return_value={"phase": "queued", "run_id": "must-not-publish"})
    monkeypatch.setattr(orchestrator_client, "publish_project_cell", submit)
    publication = await client.post(f"/api/projects/{project.id}/deploy", json={})
    assert publication.status_code == 409, publication.text
    assert publication.json()["error"]["code"] == "conflict"
    submit.assert_not_awaited()


@pytest.mark.parametrize("failure", [False, True])
async def test_disconnect_revokes_public_credentials_before_deleting_integration(
    client,
    db_session,
    monkeypatch,
    failure,
):
    value, integration = await seed(db_session)
    calls = []

    async def configure(project_id, payload):
        assert await db_session.get(MaxIntegration, integration.id) is not None
        calls.append(payload)
        if failure:
            raise orchestrator_client.OrchestratorUnavailable("test public control unavailable")
        return {"applied": True}

    monkeypatch.setattr(orchestrator_client, "configure_published_cell", configure)
    response = await client.delete(f"/api/projects/{value['project'].id}/integrations/max")
    assert response.status_code == (503 if failure else 204), response.text
    assert calls == [{"owner_id": str(value["project"].owner_id), "runtime_env": {}}]
    assert (await db_session.get(MaxIntegration, integration.id) is not None) is failure
