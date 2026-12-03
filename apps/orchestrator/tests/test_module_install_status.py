import asyncio
from unittest.mock import Mock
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
        ("failed", False, "failed"),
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
