import asyncio
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from fastapi import Response

from yleum_orchestrator.routers import module_install


def _binding():
    return module_install.Binding(
        workspace_id=uuid4(), project_id=uuid4(), owner_id=uuid4(), snapshot_id=uuid4(),
        commit_sha="a" * 40, source_revision="b" * 64,
    )


@pytest.mark.parametrize(
    ("saved", "job_done", "expected"),
    [
        (None, None, "pending"),
        (None, False, "preparing"),
        ("preparing", False, "preparing"),
        ("preparing", True, "interrupted"),
        ("preparing", None, "interrupted"),
        ("capacity", None, "capacity"),
        ("capacity", False, "preparing"),
        ("failed", False, "preparing"),
        ("failed", None, "failed"),
        ("ready", False, "ready"),
    ],
)
async def test_module_install_status_distinguishes_active_job_from_saved_receipt(
    saved, job_done, expected, monkeypatch,
):
    binding = _binding()
    receipt = module_install.Receipt(binding=binding, state=saved) if saved else None
    jobs = {} if job_done is None else {
        binding.workspace_id: Mock(done=Mock(return_value=job_done)),
    }
    monkeypatch.setattr(module_install, "_jobs", jobs)
    monkeypatch.setattr(module_install, "_bound_receipt", Mock(return_value=receipt))
    monkeypatch.setattr(module_install, "verify_internal_token", Mock())
    persist = Mock()
    monkeypatch.setattr(module_install, "_persist", persist)

    actual = await module_install.module_install_status(**binding.model_dump(), response=Response())

    assert actual.binding == binding
    assert actual.state == expected
    persist.assert_not_called()


async def test_module_install_accepts_retry_after_job_finishes(monkeypatch):
    binding = _binding()
    jobs = {}
    monkeypatch.setattr(module_install, "_jobs", jobs)
    release = asyncio.Event()
    installs = []

    async def install(binding, _files):
        installs.append(binding.lease)
        await release.wait()

    monkeypatch.setattr(module_install, "_install", install)
    finished_job = asyncio.create_task(asyncio.sleep(0))
    await finished_job
    jobs[binding.workspace_id] = finished_job

    module_install._schedule(binding, {"package.json": "{}"})
    next_job = jobs[binding.workspace_id]
    module_install._schedule(binding, {"package.json": "{}"})
    assert next_job is not finished_job
    assert jobs[binding.workspace_id] is next_job
    release.set()
    await next_job
    assert installs == [binding.lease]
    assert binding.workspace_id not in jobs


@pytest.fixture
def installer(monkeypatch):
    binding = _binding()
    state = SimpleNamespace(
        workspace_id=binding.workspace_id, project_id=binding.project_id, owner_id=binding.owner_id,
        phase="completed", active_generation_run_id=None, provider_ref="owned", fencing_epoch=2,
    )
    manager = Mock()
    manager.operation_lock.hold_named.return_value = nullcontext()
    manager.state_store.load.return_value = state
    history = [module_install.Receipt(binding=binding, state="failed")]
    monkeypatch.setattr(module_install, "_manager", lambda _: manager)
    monkeypatch.setattr(module_install, "_jobs", {})
    monkeypatch.setattr(module_install, "_receipt", lambda _: history[-1])
    monkeypatch.setattr(module_install, "_persist", history.append)
    monkeypatch.setattr(module_install, "verify_internal_token", Mock())
    monkeypatch.setattr(module_install, "is_workspace_deleted", lambda *_: False)
    monkeypatch.setattr(module_install.readers, "require_if_configured", Mock())
    build = AsyncMock()
    monkeypatch.setattr(module_install, "materialize_source", build)
    return binding, history, build


async def test_retry_failed_install_reuses_same_package_and_never_restarts_ready(installer):
    binding, history, build = installer
    request = module_install.InstallRequest(
        **binding.model_dump(exclude={"workspace_id"}), files={"package.json": "{}"},
    )
    start = module_install.start_module_install
    assert (await start(binding.workspace_id, request, Response())).state == "preparing"
    await module_install._jobs[binding.workspace_id]
    assert (await start(binding.workspace_id, request, Response())).state == "ready"
    assert history[-1].fencing_epoch == 2
    assert build.await_count == 1
    assert build.await_args.args[4:] == (binding.lease, binding.source_revision, request.files)
    with pytest.raises(module_install.OrchestratorError):
        changed = request.model_copy(update={"owner_id": uuid4()})
        await start(binding.workspace_id, changed, Response())


async def test_reader_gap_during_install_recovers_without_click(installer, monkeypatch):
    binding, history, build = installer
    build.side_effect = [module_install.readers.ReaderInventoryUnavailable("gap"), None]
    pause = AsyncMock()
    monkeypatch.setattr(module_install.asyncio, "sleep", pause)
    await module_install._install(binding, {"app": "ok"})
    assert build.await_count == 2
    assert build.await_args_list[0] == build.await_args_list[1]
    assert [r.state for r in history[1:]] == ["preparing", "ready"]
    pause.assert_awaited_once()


async def test_unavailable_capacity_is_bounded_and_does_not_fake_success(installer, monkeypatch):
    binding, history, build = installer
    monkeypatch.setattr(module_install.asyncio, "sleep", AsyncMock())
    build.side_effect = module_install.CellCapacityUnavailable("insufficient_cpu")
    await module_install._install(binding, {"app": "ok"})
    assert 1 < build.await_count <= 3
    assert history[-1].state == "capacity"


@pytest.mark.parametrize("outcome", ["ready", "deleted", "interrupted"])
async def test_prolonged_observer_gap_does_not_restart_the_build(installer, monkeypatch, outcome):
    binding, history, build = installer
    gap = module_install.readers.ReaderInventoryUnavailable("maintenance")
    check = module_install.readers.require_if_configured
    check.side_effect = [None, *([gap] * (6 if outcome == "ready" else 40)), None]
    build.side_effect = [gap, None]
    pause = AsyncMock()
    monkeypatch.setattr(module_install.asyncio, "sleep", pause)
    if outcome == "deleted":
        monkeypatch.setattr(
            module_install, "is_workspace_deleted", lambda *_: pause.await_count > 3,
        )
    await module_install._install(binding, {"app": "ok"})
    assert 3 < pause.await_count <= 20
    if outcome == "deleted":
        assert history[-1].state == "preparing" and build.await_count == 1
    else:
        assert history[-1].state == outcome
        assert build.await_count == (2 if outcome == "ready" else 1)


async def test_identity_conflict_is_not_retried_or_marked_ready(installer):
    binding, history, build = installer
    build.side_effect = module_install.CellIdentityConflict("changed")
    await module_install._install(binding, {"app": "ok"})
    assert history[-1].state == "failed"
    assert build.await_count == 1
