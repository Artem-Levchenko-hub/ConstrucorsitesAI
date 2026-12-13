"""A second controller must not sweep the primary controller's containers or nginx."""
from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
@pytest.mark.parametrize("dedicated", [True, False])
async def test_private_controller_keeps_host_jobs_with_primary(monkeypatch, tmp_path, dedicated):
    from yleum_orchestrator import main
    from yleum_orchestrator.core.config import get_settings
    from yleum_orchestrator.services import studio_origins

    host = str(tmp_path / "host/cells.json")
    monkeypatch.setenv("PRIMARY_CELL_STATE_PATH", host if dedicated else "")
    monkeypatch.setenv("CELL_STATE_PATH", str(tmp_path / "state" / "cells.json"))
    monkeypatch.setenv("WORKSPACE_ORIGIN", "https://studio.example.org")
    monkeypatch.setenv("WORKSPACE_LEGACY_ORIGINS", "")
    monkeypatch.setenv("INTERNAL_TOKEN", "test-only-value")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/unused")
    monkeypatch.setenv("WORKSPACE_PROVIDER", "disabled")
    get_settings.cache_clear()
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


def test_one_host_ledger_separate_workspace_state(monkeypatch, tmp_path):
    from yleum_orchestrator.core.config import Settings
    from yleum_orchestrator.services import workspace_provider_factory as factory

    monkeypatch.setattr(factory, "_host_supports_live_docker_provider", lambda: True)
    host = Settings(
        database_url="postgresql://localhost/unused", internal_token="internal-test",
        workspace_provider="docker_owner_canary", docker_owner_canary_enabled=True,
        cell_state_path=str(tmp_path / "host" / "cells.json"),
        cell_postgres_image="postgres@sha256:" + "1" * 64,
        cell_redis_image="redis@sha256:" + "2" * 64,
        cell_backup_image="alpine@sha256:" + "3" * 64,
    )
    demo = host.model_copy(update={
        "primary_cell_state_path": host.cell_state_path,
        "cell_state_path": str(tmp_path / "demo" / "cells.json"),
    })
    a = factory.build_workspace_provider(host).resource_manager
    b = factory.build_workspace_provider(demo).resource_manager
    assert a.capacity_lock.root == b.capacity_lock.root
    assert a.capacity_reservations.root == b.capacity_reservations.root
    assert not a.shared_capacity_guest and b.shared_capacity_guest
    assert a.state_store.root != b.state_store.root
    assert a.credential_store.root != b.credential_store.root
