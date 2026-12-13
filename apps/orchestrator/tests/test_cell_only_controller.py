"""The cell-only controller must not sweep unrelated containers or nginx."""
from unittest.mock import AsyncMock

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
