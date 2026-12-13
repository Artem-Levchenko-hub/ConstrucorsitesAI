"""The cell-only controller must not sweep unrelated containers or nginx."""
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("dedicated", [True, False])
async def test_cell_only_controller_disables_host_jobs(monkeypatch, tmp_path, dedicated):
    from yleum_orchestrator.core.config import get_settings
    from yleum_orchestrator.services import studio_origins

    monkeypatch.setenv("CELL_STATE_PATH", str(tmp_path / "state" / "cells.json"))
    monkeypatch.setenv("WORKSPACE_ORIGIN", "https://studio.example.org")
    monkeypatch.setenv("WORKSPACE_LEGACY_ORIGINS", "")
    monkeypatch.setenv("INTERNAL_TOKEN", "test-only-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/unused")
    monkeypatch.setenv("WORKSPACE_PROVIDER", "disabled")
    get_settings.cache_clear()
    from yleum_orchestrator import main

    refresh, start, stop = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(main.nginx_writer, "refresh_vhosts", refresh)
    monkeypatch.setattr(main, "start_hibernate_loop", start)
    monkeypatch.setattr(main, "stop_hibernate_loop", stop)
    try:
        api = main.create_cell_app() if dedicated else main.app
        paths = api.openapi()["paths"]
        assert ("/internal/projects/{project_id}/destroy" in paths) is not dedicated
        assert "/internal/workspaces/ensure" in paths
        async with main._operational_lifespan(api):
            assert studio_origins.studio_origins() == ["https://studio.example.org"]
            assert studio_origins.platform_api_url() == "https://studio.example.org"
        for hook in (refresh, start, stop):
            assert hook.await_count == (0 if dedicated else 1)
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("dedicated", [True, False])
async def test_generation_can_check_migrations_without_granting_writes(monkeypatch, dedicated):
    from yleum_orchestrator import main
    from yleum_orchestrator.core.config import get_settings
    from yleum_orchestrator.routers import publication_migration

    monkeypatch.setenv("INTERNAL_TOKEN", "test-only-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/unused")
    get_settings.cache_clear()
    try:
        app = main.create_app(cell_only=dedicated)
        service = Mock()
        service.get.return_value = None
        monkeypatch.setattr(
            publication_migration, "get_publication_migration_service", lambda: service,
        )
        project_id, owner_id = uuid4(), uuid4()
        path = f"/internal/projects/{project_id}/publication-migrations"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://controller.test"
        ) as client:
            params = {"owner_id": str(owner_id)}
            assert (await client.get(path, params=params)).status_code == 401
            service.get.assert_not_called()
            client.headers["X-Internal-Token"] = "test-only-value"
            result = await client.get(path, params=params)
            assert result.status_code == 200 and result.json() == {"migration": None}
            service.get.assert_called_once_with(project_id, owner_id)
            if dedicated:
                assert (await client.post(path)).status_code == 405
                assert (await client.post(f"{path}/{uuid4()}/confirm")).status_code == 404
            else:
                paths = app.openapi()["paths"]
                base = "/internal/projects/{project_id}/publication-migrations"
                assert "post" in paths[base] and "post" in paths[base + "/{operation_id}/confirm"]
            service.prepare.assert_not_called()
            service.confirm.assert_not_called()
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("dedicated", [True, False])
async def test_publication_reads_require_auth_on_both_controllers(monkeypatch, dedicated):
    from yleum_orchestrator import main
    from yleum_orchestrator.core.config import get_settings
    from yleum_orchestrator.routers import cell_publication
    from yleum_orchestrator.schemas.runtime import DeployResponse

    monkeypatch.setenv("INTERNAL_TOKEN", "test-only-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/unused")
    get_settings.cache_clear()
    try:
        app = main.create_app(cell_only=dedicated)
        project_id = uuid4()
        path = f"/internal/projects/{project_id}/deploy"
        service = Mock()
        published = DeployResponse(project_id=project_id, phase="done", commit_sha="a" * 40)
        service.get.side_effect = [None, published]
        service.history.return_value = [published]
        monkeypatch.setattr(cell_publication, "get_cell_publication_service", lambda: service)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://controller.test"
        ) as client:
            assert (await client.get(path)).status_code == 401
            assert (await client.get(path + "/history")).status_code == 401
            service.get.assert_not_called()
            service.history.assert_not_called()
            client.headers["X-Internal-Token"] = "test-only-value"
            assert (await client.get(path)).json()["phase"] == "idle"
            assert (await client.get(path)).json()["commit_sha"] == published.commit_sha
            assert (await client.get(path + "/history")).json()[0]["phase"] == "done"
            service.get.assert_called_with(project_id)
            service.history.assert_called_once_with(project_id)
            if dedicated:
                assert (await client.get(path.removesuffix("deploy") + "status")).status_code == 404
    finally:
        get_settings.cache_clear()
