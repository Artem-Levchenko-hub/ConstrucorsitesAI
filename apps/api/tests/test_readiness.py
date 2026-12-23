from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from yleum_api.services import readiness


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (b'{"at":"2026-08-20T12:00:00+00:00","release_sha":"a7c4fc22"}', (True, "a7c4fc22")),
        (b"2026-08-20T12:00:00+00:00", (True, "unknown")),
        (b'{"at":"2026-08-20T12:00:00+00:00","release_sha":"UNSAFE"}', (True, "unknown")),
        (None, (False, "unknown")),
    ],
)
def test_worker_heartbeat_parser_is_rolling_upgrade_safe(raw, expected) -> None:
    assert readiness.parse_worker_heartbeat(raw) == expected


@pytest.mark.asyncio
async def test_worker_heartbeat_has_a_bounded_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, int]] = []

    class FakeRedis:
        async def set(self, key: str, value: str, *, ex: int) -> None:
            calls.append((key, value, ex))

    monkeypatch.setattr(readiness, "get_redis", lambda: FakeRedis())
    monkeypatch.setattr(
        readiness,
        "get_settings",
        lambda: SimpleNamespace(omnia_release_sha="a7c4fc22"),
    )
    await readiness.write_worker_heartbeat(180)
    assert calls[0][0] == readiness.WORKER_HEARTBEAT_KEY
    payload = json.loads(calls[0][1])
    assert payload["at"].endswith("+00:00")
    assert payload["release_sha"] == "a7c4fc22"
    assert calls[0][2] == 180


@pytest.mark.asyncio
async def test_readiness_names_independent_control_plane_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def yes() -> bool:
        return True

    async def redis_and_worker() -> tuple[bool, bool, str]:
        return True, True, "a7c4fc22"

    async def deploy_control_plane() -> tuple[bool, str]:
        return True, "a7c4fc22"

    monkeypatch.setattr(readiness, "_database_ok", yes)
    monkeypatch.setattr(readiness, "_redis_and_worker", redis_and_worker)
    monkeypatch.setattr(readiness, "_deploy_control_plane_ok", deploy_control_plane)
    monkeypatch.setattr(readiness, "_preview_storage_ok", yes)

    class _Redis:
        async def get(self, _key: str) -> bytes:
            return b"heartbeat"

    # The billing tick is reported through its own heartbeat key; it is never a gate.
    monkeypatch.setattr(readiness, "get_redis", lambda: _Redis())
    monkeypatch.setattr(readiness, "parse_worker_heartbeat", lambda _raw: (True, "a7c4fc22"))
    report = await readiness.probe_readiness()
    assert report.checks == {
        "database": "ok",
        "redis": "ok",
        "worker": "ok",
        "deploy_control_plane": "ok",
        "preview_storage": "ok",
    }
    assert report.dependencies == {
        "worker_release_sha": "a7c4fc22",
        "orchestrator_release_sha": "a7c4fc22",
        "billing_worker": "ok",
        "billing_worker_release_sha": "a7c4fc22",
    }


@pytest.mark.asyncio
async def test_deploy_control_plane_reports_orchestrator_release(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok", "release_sha": "a7c4fc22"})

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        readiness.httpx,
        "AsyncClient",
        lambda **_kwargs: real_client(transport=transport),
    )
    monkeypatch.setattr(
        readiness,
        "get_settings",
        lambda: SimpleNamespace(orchestrator_url="http://orchestrator.test"),
    )

    assert await readiness._deploy_control_plane_ok() == (True, "a7c4fc22")


@pytest.mark.asyncio
@pytest.mark.parametrize("heartbeat", [None, '{"release_sha":"a7c4fc22"}'])
async def test_enabled_generation_worker_is_required_for_readiness(monkeypatch, heartbeat):
    async def yes():
        return True

    async def redis_and_worker():
        return True, True, "a7c4fc22"

    async def deploy():
        return True, "a7c4fc22"

    class Redis:
        async def get(self, key):
            assert key == "omnia:health:generation-worker"
            return heartbeat

    monkeypatch.setattr(
        readiness, "get_settings", lambda: SimpleNamespace(use_generation_worker=True)
    )
    monkeypatch.setattr(readiness, "get_redis", Redis)
    monkeypatch.setattr(readiness, "_database_ok", yes)
    monkeypatch.setattr(readiness, "_redis_and_worker", redis_and_worker)
    monkeypatch.setattr(readiness, "_deploy_control_plane_ok", deploy)
    monkeypatch.setattr(readiness, "_preview_storage_ok", yes)
    report = await readiness.probe_readiness()
    assert report.checks["generation_worker"] == ("ok" if heartbeat else "failed")
    assert report.dependencies["generation_worker_release_sha"] == (
        "a7c4fc22" if heartbeat else "unknown"
    )


@pytest.mark.parametrize("dependency", ["deploy_control_plane", "generation_worker", "worker"])
async def test_rollout_requires_fresh_recovery(tmp_path, monkeypatch, dependency):
    marker = tmp_path / "rollout-inhibit.json"
    marker.touch()
    samples = [readiness.ReadinessReport({dependency: v}, {}) for v in ("failed", "ok")]

    async def probe():
        return samples.pop(0)

    settings = SimpleNamespace(generation_recovery_inventory_dir=str(tmp_path))
    monkeypatch.setattr(readiness, "get_settings", lambda: settings)
    monkeypatch.setattr(readiness, "_sample_readiness", probe)
    result = await readiness.probe_readiness()
    assert not samples and result.checks == {dependency: "ok"}


@pytest.mark.parametrize(
    ("fenced", "failures"),
    [
        (False, ["worker"]),
        (True, ["database", "worker"]),
        (True, ["preview_storage"]),
        (True, ["redis"]),
    ],
)
async def test_real_faults_do_not_wait_for_rollout(tmp_path, monkeypatch, fenced, failures):
    if fenced:
        (tmp_path / "rollout-inhibit.json").touch()
    report = readiness.ReadinessReport(dict.fromkeys(failures, "failed"), {})
    calls = []

    async def probe():
        calls.append(1)
        return report

    settings = SimpleNamespace(generation_recovery_inventory_dir=str(tmp_path))
    monkeypatch.setattr(readiness, "get_settings", lambda: settings)
    monkeypatch.setattr(readiness, "_sample_readiness", probe)
    assert await readiness.probe_readiness() is report
    assert len(calls) == 1


async def test_rollout_never_converts_persistent_failure_to_success(tmp_path, monkeypatch):
    (tmp_path / "rollout-inhibit.json").touch()
    failed = readiness.ReadinessReport({"deploy_control_plane": "failed"}, {})

    async def probe():
        return failed

    settings = SimpleNamespace(generation_recovery_inventory_dir=str(tmp_path))
    monkeypatch.setattr(readiness, "get_settings", lambda: settings)
    monkeypatch.setattr(readiness, "_ROLLOUT_PROBE_SECONDS", 0.02)
    monkeypatch.setattr(readiness, "_sample_readiness", probe)
    assert await readiness.probe_readiness() is failed
