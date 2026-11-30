from __future__ import annotations

from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest

from yleum_api.schemas.restoration import (
    ActivationBusinessProbe,
    ActivationBusinessWitness,
    ActivationPreparedTarget,
    RestorationAdaptationActivationCommand,
    RestorationAdaptationActivationOffer,
    RestorationAdaptationActivationOfferRequest,
    canonical_activation_digest,
)
from yleum_api.services import orchestrator_client
from yleum_api.services.orchestrator_client import (
    ControlProjectCellResourcesRequest,
    EnsureProjectCellResourcesRequest,
    HttpProjectCellOrchestratorClient,
    ObserveProjectCellResourcesRequest,
    OrchestratorBadRequest,
    OrchestratorUnavailable,
    ProjectCellAgentExecResponse,
    ProjectCellAgentWorkspaceSnapshot,
    ProjectCellAgentWriteResponse,
    ProjectCellCapacityRejection,
    ProjectCellCapacityWait,
    ProjectCellDraftApplyResponse,
    ProjectCellPreEffectRejection,
    ProjectCellPreviewSession,
    ProjectCellResourceResponse,
    RestorationAdaptationWorkspace,
)
from yleum_api.services.project_cell_lifecycle import (
    _build_control_request,
    _strict_release_rejection,
)
from yleum_api.services.project_cells import ClaimedCellOperation


@pytest.mark.parametrize("strict", [False, True])
def test_recovery_release_binding_survives_cell_dispatch(strict: bool) -> None:
    binding = {"source_sha256": "1" * 64, "environment_sha256": "2" * 64}
    request: dict[str, object] = {"require_environment_proof": binding} if strict else {}
    operation = ClaimedCellOperation(
        operation_id=uuid4(), workspace_id=uuid4(), project_id=uuid4(), owner_id=uuid4(),
        generation_run_id=uuid4(), kind="release", request=request,
        request_digest="a" * 64, fencing_epoch=9,
    )
    wire = _build_control_request(operation).to_wire_json()
    assert ("require_environment_proof" in wire) is strict
    if strict:
        assert wire["require_environment_proof"] == binding


@pytest.mark.parametrize("case", ["matching", "wrong_fence", "unknown_effect", "not_recovery"])
def test_recovery_release_rejection_retains_only_bound_reason(case: str) -> None:
    operation = ClaimedCellOperation(
        operation_id=uuid4(), workspace_id=uuid4(), project_id=uuid4(), owner_id=uuid4(),
        generation_run_id=uuid4(), kind="release",
        request={} if case == "not_recovery" else {"require_environment_proof": {
            "source_sha256": "1" * 64, "environment_sha256": "2" * 64,
        }},
        request_digest="a" * 64, fencing_epoch=9,
    )
    reason = "recovery_release_environment_changed"
    details = {
        "reason": reason,
        "operation_id": str(operation.operation_id),
        "request_digest": operation.request_digest,
        "fencing_epoch": 8 if case == "wrong_fence" else 9,
        "effect_applied": None if case == "unknown_effect" else False,
    }
    rejection = OrchestratorBadRequest("release refused", 409, details, "conflict")
    assert _strict_release_rejection(operation, rejection) == (
        reason if case == "matching" else None
    )


def _activation_contract() -> tuple[
    RestorationAdaptationActivationOfferRequest,
    RestorationAdaptationActivationCommand,
    dict[str, object],
]:
    workspace_id, operation_id, project_id, owner_id, run_id = (uuid4() for _ in range(5))
    candidate_id, activation_id = uuid4(), uuid4()
    witness = ActivationBusinessWitness(
        entity="tasks",
        id_column="id",
        owner_column="owner_id",
        value_column="title",
        create_values={"status": "active"},
    )
    raw_probe = {
        "version": 1,
        "endpoint": "/api/activation-probe",
        "data_contract_digest": "1" * 64,
        "witnesses": [witness.model_dump(mode="json")],
        "max_payload_bytes": 4096,
        "pointers": {
            "items": "/items",
            "item": "/item",
            "item_id": "/item/id",
            "owner_id": "/item/ownerId",
            "entity": "/item/entity",
            "marker": "/item/marker",
            "phase": "/item/phase",
            "contract_digest": "/probeContractDigest",
        },
    }
    probe = ActivationBusinessProbe(
        **raw_probe,
        contract_digest=canonical_activation_digest(raw_probe),
    )
    request = RestorationAdaptationActivationOfferRequest(
        workspace_id=workspace_id,
        operation_id=operation_id,
        project_id=project_id,
        owner_id=owner_id,
        generation_run_id=run_id,
        candidate_workspace_id=candidate_id,
        candidate_fencing_epoch=8,
        candidate_workspace_revision="2" * 64,
        proof_attempt=3,
        proof_digest="3" * 64,
    )
    raw_offer = {
        "state": "offered",
        **request.model_dump(mode="json"),
        "activation_id": str(activation_id),
        "expected_source_fencing_epoch": 7,
        "target_fencing_epoch": 9,
        "source_workspace_revision": "4" * 64,
        "source_code_volume": "source-code",
        "live_database_volume": "live-db",
        "live_database_identity_digest": "5" * 64,
        "candidate_artifact_digest": "6" * 64,
        "candidate_source_manifest_digest": "b" * 64,
        "candidate_files_digest": "7" * 64,
        "archive_digest": "8" * 64,
        "business_probe": probe.model_dump(mode="json"),
        "probe_contract_digest": probe.contract_digest,
        "probe_rehearsal_digest": "c" * 64,
        "probe_rehearsal_database_digest": "d" * 64,
    }
    offer = RestorationAdaptationActivationOffer(
        **raw_offer,
        offer_digest=canonical_activation_digest(raw_offer),
    )
    command = RestorationAdaptationActivationCommand(
        offer=offer,
        planned_commit_sha="a" * 40,
    )
    source = ActivationPreparedTarget(
        workspace_id=workspace_id,
        fencing_epoch=7,
        code_volume="source-code",
        code_digest="4" * 64,
        database_volume="live-db",
        database_identity_digest="5" * 64,
    )
    target = ActivationPreparedTarget(
        workspace_id=workspace_id,
        fencing_epoch=9,
        code_volume="target-code",
        code_digest="8" * 64,
        database_volume="live-db",
        database_identity_digest="5" * 64,
    )
    receipt_core = {
        "state": "activated",
        "effects_admitted": True,
        "operation_id": str(operation_id),
        "generation_run_id": str(run_id),
        "project_id": str(project_id),
        "owner_id": str(owner_id),
        "activation_id": str(activation_id),
        "activation_digest": command.activation_digest(),
        "proof_digest": request.proof_digest,
        "fencing_epoch": 9,
        "source_volume_identity": source.model_dump(mode="json"),
        "target_volume_identity": target.model_dump(mode="json"),
        "health_digest": "9" * 64,
    }
    status = {
        "state": "activated",
        "effects_admitted": True,
        "offer": offer.model_dump(mode="json"),
        "planned_commit_sha": command.planned_commit_sha,
        "activation_digest": command.activation_digest(),
        "fencing_epoch": 9,
        "source_volume_identity": source.model_dump(mode="json"),
        "target_volume_identity": target.model_dump(mode="json"),
        "health_digest": "9" * 64,
        "receipt_digest": canonical_activation_digest(receipt_core),
    }
    return request, command, status


async def test_restoration_activation_uses_exact_offer_and_apply_envelopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request, command, status = _activation_contract()
    calls: list[tuple[str, str, object]] = []

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        calls.append((method, path, kwargs.get("json")))
        if path.endswith("/activation-offer"):
            return command.offer.model_dump(mode="json")
        return status

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    offer = await orchestrator_client.project_cell_offer_restoration_adaptation_activation(
        request
    )
    receipt = await orchestrator_client.project_cell_apply_restoration_adaptation_activation(
        command
    )

    assert offer == command.offer
    assert receipt.receipt_digest == status["receipt_digest"]
    assert calls == [
        (
            "POST",
            f"/internal/workspaces/{request.workspace_id}/restoration-adaptations/"
            f"{request.generation_run_id}/activation-offer",
            request.model_dump(mode="json"),
        ),
        (
            "POST",
            f"/internal/workspaces/{request.workspace_id}/restoration-adaptations/"
            f"{request.generation_run_id}/activations/{command.offer.activation_id}/apply",
            command.model_dump(mode="json"),
        ),
    ]


async def test_restoration_activation_rejects_tampered_binding_digest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, command, status = _activation_contract()
    status["activation_digest"] = "f" * 64

    async def fake_request(*_args: object, **_kwargs: object) -> dict[str, object]:
        return status

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    with pytest.raises(OrchestratorUnavailable, match="invalid restoration adaptation"):
        await orchestrator_client.project_cell_status_restoration_adaptation_activation(command)


@pytest.mark.parametrize("applied", [False, True, None, "false"])
@pytest.mark.parametrize("matching", [False, True])
async def test_business_config_requires_confirmed_applied_or_deferred_status(
    monkeypatch, applied, matching,
):
    from unittest.mock import AsyncMock

    workspace_id = uuid4()
    monkeypatch.setattr(orchestrator_client, "_request", AsyncMock(return_value={
        "workspace_id": str(workspace_id if matching else uuid4()),
        "version": 2, "applied": applied,
    }))
    request = orchestrator_client.project_cell_apply_business_config(
        workspace_id, project_id=uuid4(), owner_id=uuid4(), version=2, config={},
    )
    if matching and isinstance(applied, bool):
        assert await request is applied
    else:
        with pytest.raises(OrchestratorUnavailable, match="invalid MAX configuration"):
            await request


async def test_project_cell_capability_client_calls_exact_internal_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    project_id = UUID("00000000-0000-0000-0000-000000000005")
    expected = {
        "project_id": str(project_id),
        "provider": "disabled",
        "enabled": False,
        "ready": False,
        "state": "disabled",
        "detail": "workspace provider is disabled",
    }

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return expected

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.get_project_cell_capabilities(project_id)

    assert result is expected
    assert observed == {
        "method": "GET",
        "path": f"/internal/projects/{project_id}/workspace/capabilities",
    }


async def test_project_cell_agent_bootstrap_calls_exact_internal_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    workspace_id = UUID("00000000-0000-0000-0000-000000000006")

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {
            "files": {
                "src/app/page.tsx": "export default function Page(){return null}\n",
            },
            "seeded_from_project": True,
            "generation_run_id": "00000000-0000-0000-0000-000000000099",
            "fencing_epoch": 4,
            "workspace_revision": "a" * 64,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.project_cell_agent_bootstrap(
        workspace_id,
        generation_run_id=UUID("00000000-0000-0000-0000-000000000099"),
        fencing_epoch=4,
    )

    assert result == ProjectCellAgentWorkspaceSnapshot(
        files={"src/app/page.tsx": "export default function Page(){return null}\n"},
        seeded_from_project=True,
        generation_run_id=UUID("00000000-0000-0000-0000-000000000099"),
        fencing_epoch=4,
        workspace_revision="a" * 64,
    )
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/agent/bootstrap",
        "json": {
            "generation_run_id": "00000000-0000-0000-0000-000000000099",
            "fencing_epoch": 4,
        },
    }


@pytest.mark.parametrize("modern", [False, True])
async def test_prepare_restoration_adaptation_uses_bound_internal_contract(
    monkeypatch: pytest.MonkeyPatch, modern,
) -> None:
    observed: dict[str, object] = {}
    workspace_id = uuid4()
    operation_id = uuid4()
    project_id = uuid4()
    owner_id = uuid4()
    run_id = uuid4()
    source_snapshot_id = uuid4()
    base_snapshot_id = uuid4()
    candidate_id = uuid4()

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {
            "state": "ready",
            **({"request_digest": "c" * 64} if modern else {}),
            "source_workspace_id": str(workspace_id),
            "candidate_workspace_id": str(candidate_id),
            "operation_id": str(operation_id),
            "project_id": str(project_id),
            "owner_id": str(owner_id),
            "generation_run_id": str(run_id),
            "candidate_fencing_epoch": 1,
            "source_database_digest": "1" * 64,
            "proof_digest": "2" * 64,
            "capabilities": {
                "portable_machine": True,
                "database_admin": "isolated_copy",
                "restoration_adaptation_database_copy_v1": True,
            },
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.project_cell_prepare_restoration_adaptation(
        workspace_id,
        operation_id=operation_id,
        project_id=project_id,
        owner_id=owner_id,
        generation_run_id=run_id,
        fencing_epoch=7,
        source_workspace_revision="0" * 64,
        source_snapshot_id=source_snapshot_id,
        base_draft_snapshot_id=base_snapshot_id,
        source_commit_sha="a" * 40,
        adaptation_bundle_digest="b" * 64,
    )

    assert isinstance(result, RestorationAdaptationWorkspace)
    assert result.request_digest == ("c" * 64 if modern else None)
    assert result.candidate_workspace_id == candidate_id
    assert observed["method"] == "POST"
    assert observed["path"] == (
        f"/internal/workspaces/{workspace_id}/restoration-adaptations/{run_id}/prepare"
    )
    assert observed["json"] == {
        "workspace_id": str(workspace_id),
        "operation_id": str(operation_id),
        "project_id": str(project_id),
        "owner_id": str(owner_id),
        "generation_run_id": str(run_id),
        "fencing_epoch": 7,
        "source_workspace_revision": "0" * 64,
        "source_snapshot_id": str(source_snapshot_id),
        "base_draft_snapshot_id": str(base_snapshot_id),
        "source_commit_sha": "a" * 40,
        "adaptation_bundle_digest": "b" * 64,
    }


async def test_prove_restoration_adaptation_returns_candidate_bound_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    workspace_id = uuid4()
    operation_id = uuid4()
    project_id = uuid4()
    owner_id = uuid4()
    run_id = uuid4()
    candidate_id = uuid4()
    workspace = RestorationAdaptationWorkspace(
        source_workspace_id=workspace_id,
        candidate_workspace_id=candidate_id,
        operation_id=operation_id,
        project_id=project_id,
        owner_id=owner_id,
        generation_run_id=run_id,
        candidate_fencing_epoch=3,
        source_database_digest="1" * 64,
        proof_digest="2" * 64,
        capabilities={
            "portable_machine": True,
            "database_admin": "isolated_copy",
            "restoration_adaptation_database_copy_v1": True,
        },
    )

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {
            "state": "proof_ready",
            "reason_code": None,
            "source_workspace_id": str(workspace_id),
            "candidate_workspace_id": str(candidate_id),
            "operation_id": str(operation_id),
            "project_id": str(project_id),
            "owner_id": str(owner_id),
            "generation_run_id": str(run_id),
            "candidate_fencing_epoch": 3,
            "proof_attempt": 2,
            "source_workspace_revision": "3" * 64,
            "candidate_workspace_revision": "4" * 64,
            "candidate_proof_key": "5" * 64,
            "candidate_artifact_digest": "6" * 64,
            "source_database_digest": "1" * 64,
            "candidate_database_digest": "1" * 64,
            "source_schema_digest": "7" * 64,
            "candidate_schema_digest": "7" * 64,
            "source_business_digest": "8" * 64,
            "candidate_business_digest": "8" * 64,
            "source_technical_digest": "9" * 64,
            "candidate_technical_digest": "9" * 64,
            "probe_contract_digest": "b" * 64,
            "probe_rehearsal_digest": "c" * 64,
            "probe_rehearsal_database_digest": "d" * 64,
            "candidate_source_manifest_digest": "e" * 64,
            "proof_digest": "a" * 64,
            "capabilities": {
                "portable_machine": True,
                "database_admin": "isolated_copy",
                "restoration_adaptation_database_copy_v1": True,
                "restoration_adaptation_proof_v1": True,
            },
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.project_cell_prove_restoration_adaptation(
        workspace,
        candidate_workspace_revision="4" * 64,
        candidate_proof_key="5" * 64,
        candidate_artifact_digest="6" * 64,
        proof_attempt=2,
    )

    assert result.state == "proof_ready"
    assert result.candidate_workspace_id == candidate_id
    assert result.proof_attempt == 2
    assert observed["json"]["proof_attempt"] == 2
    assert observed["path"] == (
        f"/internal/workspaces/{workspace_id}/restoration-adaptations/{run_id}/proof"
    )


async def test_terminal_adaptation_owner_status_uses_bound_internal_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    workspace_id, operation_id = uuid4(), uuid4()
    project_id, owner_id, run_id = uuid4(), uuid4(), uuid4()

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {"state": "terminal"}

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    await orchestrator_client.project_cell_update_restoration_adaptation_owner_status(
        workspace_id=workspace_id,
        operation_id=operation_id,
        project_id=project_id,
        owner_id=owner_id,
        generation_run_id=run_id,
        state="terminal",
    )

    assert observed["path"] == (
        f"/internal/workspaces/{workspace_id}/restoration-adaptations/"
        f"{run_id}/owner-status"
    )
    assert observed["json"] == {
        "workspace_id": str(workspace_id),
        "operation_id": str(operation_id),
        "project_id": str(project_id),
        "owner_id": str(owner_id),
        "generation_run_id": str(run_id),
        "state": "terminal",
    }


async def test_project_cell_agent_write_files_validates_and_calls_exact_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    workspace_id = UUID("00000000-0000-0000-0000-000000000007")
    run_id = UUID("00000000-0000-0000-0000-000000000008")

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {"written": 1, "deleted": 1, "workspace_revision": "b" * 64}

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.project_cell_agent_write_files(
        workspace_id,
        generation_run_id=run_id,
        fencing_epoch=5,
        expected_revision="a" * 64,
        files={
            "src/app/page.tsx": "updated\n",
        },
        deletes=("obsolete.txt",),
    )

    assert result == ProjectCellAgentWriteResponse(
        written=1,
        deleted=1,
        workspace_revision="b" * 64,
    )
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/agent/write-files",
        "timeout": 300.0,
        "json": {
            "generation_run_id": str(run_id),
            "fencing_epoch": 5,
            "expected_revision": "a" * 64,
            "files": {
                "src/app/page.tsx": "updated\n",
            },
            "deletes": ["obsolete.txt"],
        },
    }

    with pytest.raises(ValueError):
        await orchestrator_client.project_cell_agent_write_files(
            workspace_id,
            generation_run_id=run_id,
            fencing_epoch=5,
            expected_revision="a" * 64,
            files={"broken.txt": 7},  # type: ignore[arg-type]
        )

    with pytest.raises(ValueError):
        await orchestrator_client.project_cell_agent_write_files(
            workspace_id,
            generation_run_id=run_id,
            fencing_epoch=5,
            expected_revision="a" * 64,
            files={"same.txt": "x"},
            deletes=("same.txt",),
        )


@pytest.mark.parametrize("outcome", ["success", "timeout", "cancelled"])
async def test_agent_write_reserves_cold_start_time_without_retrying_or_swallowing_cancellation(
    monkeypatch: pytest.MonkeyPatch, outcome: str,
) -> None:
    import asyncio

    requests: list[httpx.Request] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.extensions["timeout"]["read"] == 300.0
        if outcome == "timeout":
            raise httpx.ReadTimeout("cold start timed out", request=request)
        if outcome == "cancelled":
            raise asyncio.CancelledError
        return httpx.Response(200, json={
            "written": 1, "deleted": 0, "workspace_revision": "b" * 64,
        })

    async def base_url(*_args: object) -> str:
        return "http://orchestrator.test"

    real_client = httpx.AsyncClient
    monkeypatch.setattr(orchestrator_client, "_base_url", base_url)
    monkeypatch.setattr(orchestrator_client.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(respond), **kwargs,
    ))
    monkeypatch.setattr(orchestrator_client, "get_settings", lambda: SimpleNamespace(
        orchestrator_internal_token=SimpleNamespace(get_secret_value=lambda: "test-internal-token"),
    ))
    call = orchestrator_client.project_cell_agent_write_files(
        uuid4(), generation_run_id=uuid4(), fencing_epoch=7,
        expected_revision="a" * 64, files={"src/app.ts": "updated"},
    )
    if outcome == "timeout":
        with pytest.raises(OrchestratorUnavailable) as error:
            await call
        assert isinstance(error.value.__cause__, httpx.ReadTimeout)
    elif outcome == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            await call
    else:
        assert (await call).workspace_revision == "b" * 64
    assert len(requests) == 1


async def test_project_cell_agent_exec_validates_and_calls_exact_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}
    workspace_id = UUID("00000000-0000-0000-0000-000000000008")
    run_id = UUID("00000000-0000-0000-0000-000000000009")

    async def fake_request(
        method: str, path: str, *, shell_dispatch: object, **kwargs: object,
    ) -> dict[str, object]:
        assert shell_dispatch is not None
        observed.update(method=method, path=path, **kwargs)
        return {
            "ok": True,
            "exit_code": 0,
            "detail": "build clean",
            "timed_out": False,
            "workspace_revision": "c" * 64,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.project_cell_agent_exec(
        workspace_id,
        "pnpm typecheck",
        generation_run_id=run_id,
        fencing_epoch=6,
        expected_revision="b" * 64,
        timeout_seconds=321,
    )

    assert result == ProjectCellAgentExecResponse(
        ok=True,
        exit_code=0,
        detail="build clean",
        timed_out=False,
        workspace_revision="c" * 64,
    )
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/agent/exec",
        "json": {
            "generation_run_id": str(run_id),
            "fencing_epoch": 6,
            "expected_revision": "b" * 64,
            "cmd": "pnpm typecheck",
            "timeout_seconds": 321,
        },
        "timeout": 351.0,
    }

    with pytest.raises(ValueError):
        await orchestrator_client.project_cell_agent_exec(
            workspace_id,
            "",
            generation_run_id=run_id,
            fencing_epoch=6,
            expected_revision="b" * 64,
        )


@pytest.mark.parametrize("header,exit_code,timed_out,expected", [
    ("rejected", 126, False, "rejected"),
    ("start_timeout", 124, True, "start_timeout"),
    ("exited", 126, False, "exited"),
    (None, 126, False, None),
    ("rejected", 127, False, None),
    ("start_timeout", 124, False, None),
    ("exited", 124, True, None),
    ("unrecognized", 126, False, None),
])
async def test_shell_dispatch_header_never_changes_the_command_wire_response(
    monkeypatch, header, exit_code, timed_out, expected,
) -> None:
    body = dict(ok=False, exit_code=exit_code, timed_out=timed_out,
                detail="command blocked by safety denylist", workspace_revision="a" * 64)

    async def respond(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path.endswith("/agent/exec")
        headers = {"X-Yleum-Shell-Dispatch": header} if header is not None else {}
        return httpx.Response(200, json=body, headers=headers)

    async def base_url(*_args: object) -> str:
        return "http://orchestrator.test"

    real_client = httpx.AsyncClient
    monkeypatch.setattr(orchestrator_client, "_base_url", base_url)
    monkeypatch.setattr(orchestrator_client.httpx, "AsyncClient", lambda **kwargs: real_client(
        transport=httpx.MockTransport(respond), **kwargs,
    ))
    monkeypatch.setattr(orchestrator_client, "get_settings", lambda: SimpleNamespace(
        orchestrator_internal_token=SimpleNamespace(get_secret_value=lambda: "test-internal-token"),
    ))
    result = await orchestrator_client.project_cell_agent_exec(
        uuid4(), "synthetic script", generation_run_id=uuid4(), fencing_epoch=7,
        expected_revision="a" * 64,
    )
    assert result.shell_dispatch == expected
    assert result.command_wire_json() == ProjectCellAgentExecResponse.from_json(
        body,
    ).command_wire_json()


async def test_project_cell_agent_exec_parses_identity_transport_and_new_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid4()
    run_id = uuid4()
    operation_id = uuid4()
    before = {
        "workspace_revision": "1" * 64,
        "dependency_digest": "2" * 64,
        "schema_data_digest": "3" * 64,
        "cell_manifest_digest": "4" * 64,
        "environment_digest": "5" * 64,
        "build_config_digest": "6" * 64,
    }
    after = {**before, "workspace_revision": "7" * 64}

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        assert method == "POST"
        assert path.endswith("/agent/exec")
        assert kwargs["json"]["task_role"] == "full_build"  # type: ignore[index]
        return {
            "ok": True,
            "exit_code": 0,
            "detail": "green",
            "timed_out": False,
            "workspace_revision": "7" * 64,
            "operation_id": str(operation_id),
            "before_identity": before,
            "after_identity": after,
            "environment_mutated": True,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    result = await orchestrator_client.project_cell_agent_exec(
        workspace_id,
        "omnia:full_build",
        generation_run_id=run_id,
        fencing_epoch=7,
        expected_revision="1" * 64,
        task_role="full_build",
        operation_id=operation_id,
    )

    assert result.operation_id == operation_id
    assert result.before_identity is not None
    assert result.after_identity is not None
    assert result.before_identity.workspace_revision == "1" * 64
    assert result.after_identity.workspace_revision == "7" * 64
    assert result.environment_mutated is True


async def test_cell_draft_apply_uses_lease_revision_and_explicit_deletes(monkeypatch) -> None:
    observed: dict[str, object] = {}
    workspace_id, run_id = uuid4(), uuid4()

    async def fake_request(method, path, **kwargs):
        observed.update(method=method, path=path, **kwargs)
        return {
            "state": "draft_running",
            "workspace_revision": "b" * 64,
            "preview_url": "https://cell.preview.example.test",
            "runtime_log_tail": "ready",
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    result = await orchestrator_client.project_cell_apply_draft(
        workspace_id,
        generation_run_id=run_id,
        fencing_epoch=7,
        expected_revision="a" * 64,
        files={"empty.txt": ""},
        deletes=("old.txt",),
    )
    assert result.workspace_revision == "b" * 64
    assert result.runtime_log_tail == "ready"
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/draft/apply",
        "json": {
            "generation_run_id": str(run_id),
            "fencing_epoch": 7,
            "expected_revision": "a" * 64,
            "files": {"empty.txt": ""},
            "deletes": ["old.txt"],
        },
        "timeout": 930.0,
    }


def _cell_preview_payload(workspace_id: UUID) -> dict[str, str]:
    origin = f"https://cell-{workspace_id.hex[:12]}-dev.preview.lead-generator.ru"
    return {
        "workspace_id": str(workspace_id),
        "state": "draft_running",
        "preview_url": origin,
        "bootstrap_url": f"{origin}/api/omnia/preview-session"
        "?expires=1893456000&signature=" + "a" * 43,
        "expires_at": "2030-01-01T00:00:00Z",
    }


async def test_cell_preview_session_is_bound_to_workspace_and_lease(monkeypatch) -> None:
    observed: dict[str, object] = {}
    workspace_id, run_id = uuid4(), uuid4()
    payload = _cell_preview_payload(workspace_id)

    async def fake_request(method, path, **kwargs):
        observed.update(method=method, path=path, **kwargs)
        return payload

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    response = await orchestrator_client.project_cell_create_preview_session(
        workspace_id,
        generation_run_id=run_id,
        fencing_epoch=7,
    )
    assert response.workspace_id == workspace_id
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/draft/preview-session",
        "json": {"generation_run_id": str(run_id), "fencing_epoch": 7},
    }
    other_id = uuid4()
    payload.update(_cell_preview_payload(other_id))
    with pytest.raises(OrchestratorUnavailable, match="different cell"):
        await orchestrator_client.project_cell_create_preview_session(
            workspace_id,
            generation_run_id=run_id,
            fencing_epoch=7,
        )


async def test_owner_cell_preview_is_bound_to_workspace_and_owner_not_generation(monkeypatch):
    observed = {}
    workspace_id, project_id, owner_id = uuid4(), uuid4(), uuid4()
    payload = _cell_preview_payload(workspace_id)

    async def fake_request(method, path, **kwargs):
        observed.update(method=method, path=path, **kwargs)
        return payload

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    response = await orchestrator_client.project_cell_create_owner_preview_session(
        workspace_id,
        project_id=project_id,
        owner_id=owner_id,
    )
    assert response.workspace_id == workspace_id
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/draft/owner-preview-session",
        "json": {"project_id": str(project_id), "owner_id": str(owner_id)},
    }
    payload.update(_cell_preview_payload(uuid4()))
    with pytest.raises(OrchestratorUnavailable, match="different cell"):
        await orchestrator_client.project_cell_create_owner_preview_session(
            workspace_id,
            project_id=project_id,
            owner_id=owner_id,
        )


async def test_meal_cell_session_is_fenced_and_redacts_both_cookies(monkeypatch) -> None:
    workspace_id, run_id, operation_id, fixture_id = uuid4(), uuid4(), uuid4(), uuid4()
    observed: dict[str, object] = {}
    buyer_cookie, other_cookie = "c" * 72 + "." + "a" * 43, "d" * 72 + "." + "b" * 43
    payload = {
        "workspace_id": str(workspace_id),
        "preview_url": _cell_preview_payload(workspace_id)["preview_url"],
        "buyer_id": "mealqa_" + uuid4().hex,
        "buyer_cookie": buyer_cookie,
        "other_id": "mealqa_" + uuid4().hex,
        "other_cookie": other_cookie,
        "expires_at": "2030-01-01T00:00:00Z",
    }

    async def fake_request(method, path, **kwargs):
        observed.update(method=method, path=path, **kwargs)
        return payload

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    async def request():
        return await orchestrator_client.project_cell_create_meal_acceptance_session(
            workspace_id, generation_run_id=run_id, fencing_epoch=7, operation_id=operation_id,
            fixture_id=fixture_id,
        )

    response = await request()
    assert (response.buyer_cookie, response.other_cookie) == (buyer_cookie, other_cookie)
    assert buyer_cookie not in repr(response) and other_cookie not in repr(response)
    assert observed == {
        "method": "POST",
        "path": f"/internal/workspaces/{workspace_id}/draft/meal-acceptance-session",
        "json": {
            "generation_run_id": str(run_id), "fencing_epoch": 7,
            "operation_id": str(operation_id),
            "fixture_id": str(fixture_id),
        },
    }
    payload["other_id"] = "123"
    with pytest.raises(OrchestratorUnavailable, match="invalid meal session"):
        await request()
    payload["other_id"] = "mealqa_" + uuid4().hex
    payload["preview_url"] += "?sig=" + buyer_cookie
    with pytest.raises(OrchestratorUnavailable, match="invalid meal session") as error:
        await request()
    assert error.value.__cause__ is None and buyer_cookie not in str(error.value)
    other_workspace_id = uuid4()
    payload.update(
        workspace_id=str(other_workspace_id),
        preview_url=_cell_preview_payload(other_workspace_id)["preview_url"],
    )
    with pytest.raises(OrchestratorUnavailable, match="different meal cell"):
        await request()


@pytest.mark.parametrize(
    "patch",
    [
        {"bootstrap_url": "https://elsewhere.example.test/api/omnia/preview-session"},
        {"preview_url": "https://cell-000000000000-dev.attacker.example"},
        {"preview_url": "http://cell.preview.example.test"},
        {"expires_at": "invalid"},
        {"expires_at": "2030-01-01"},
        {"state": "running"},
        {"workspace_id": "not-uuid"},
        {"unexpected": "secret"},
    ],
)
def test_cell_preview_rejects_malformed_or_cross_origin_session(patch) -> None:
    with pytest.raises(OrchestratorUnavailable):
        ProjectCellPreviewSession.from_json(_cell_preview_payload(uuid4()) | patch)


def test_cell_preview_constructor_cannot_bypass_host_validation() -> None:
    with pytest.raises(ValueError, match="invalid Project Cell preview session"):
        ProjectCellPreviewSession(
            workspace_id=uuid4(),
            preview_url="https://attacker.example",
            bootstrap_url="https://attacker.example/api/omnia/preview-session"
            "?expires=1893456000&signature=" + "a" * 43,
            expires_at="2030-01-01T00:00:00Z",
        )


@pytest.mark.parametrize(
    "patch",
    [
        {"state": "failed"},
        {"workspace_revision": "bad"},
        {"package_exit_code": True},
        {"migration_exit_code": "0"},
        {"runtime_log_tail": []},
        {"extra": "secret"},
        {"state": "draft_failed", "migration_exit_code": 0},
        {"state": "draft_running", "migration_exit_code": 1},
    ],
)
def test_cell_draft_rejects_invalid_response(patch) -> None:
    with pytest.raises(OrchestratorUnavailable):
        ProjectCellDraftApplyResponse.from_json(
            {
                "state": "draft_running",
                "workspace_revision": "a" * 64,
                "preview_url": "https://cell.preview.example.test",
                **patch,
            }
        )


def test_cell_draft_accepts_honest_failed_migration_response() -> None:
    result = ProjectCellDraftApplyResponse.from_json(
        {
            "state": "draft_failed",
            "workspace_revision": "a" * 64,
            "preview_url": "https://cell.preview.example.test",
            "migration_exit_code": 1,
            "migration_stderr_tail": "migration failed",
        }
    )
    assert result.migration_exit_code == 1


async def test_project_shell_and_dependency_sync_use_long_deadlines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[dict[str, object]] = []

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.append({"method": method, "path": path, **kwargs})
        return {"ok": True}

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    project_id = UUID("00000000-0000-0000-0000-000000000001")

    await orchestrator_client.hot_reload(
        project_id,
        "max-preview",
        {"package.json": '{"name":"app"}'},
    )

    assert [call["timeout"] for call in observed] == [1800.0]


async def test_hot_reload_forwards_explicit_empty_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict[str, object] = {}

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        observed.update(method=method, path=path, **kwargs)
        return {"state": "hot_reloaded"}

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)

    result = await orchestrator_client.hot_reload(
        UUID("00000000-0000-0000-0000-000000000010"),
        "max-preview",
        {"blank.txt": "", "removed.txt": ""},
        empty_files=("blank.txt",),
    )

    assert result == {"state": "hot_reloaded"}
    assert observed["json"] == {
        "project_id": "00000000-0000-0000-0000-000000000010",
        "files": {"blank.txt": "", "removed.txt": ""},
        "empty_files": ["blank.txt"],
    }


async def test_control_client_sends_only_fenced_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_calls: list[dict[str, object]] = []
    workspace_id = UUID("00000000-0000-0000-0000-000000000011")

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        raw_calls.append({"method": method, "path": path, **kwargs})
        return {
            "workspace_id": str(workspace_id),
            "state": "resources_ready",
            "provider_ref": "cell-1",
            "fencing_epoch": 4,
            "checkpoint_ref": None,
            "has_workspace": True,
            "has_agent_home": True,
            "has_postgres": True,
            "has_redis": True,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    client = HttpProjectCellOrchestratorClient()
    dto = ControlProjectCellResourcesRequest(
        workspace_id=workspace_id,
        kind="wake",
        checkpoint_ref=None,
        operation_id=uuid4(),
        fencing_epoch=4,
        request_digest="a" * 64,
    )

    result = await client.control(dto)

    assert result == ProjectCellResourceResponse(
        workspace_id=workspace_id,
        state="resources_ready",
        provider_ref="cell-1",
        fencing_epoch=4,
        checkpoint_ref=None,
        has_workspace=True,
        has_agent_home=True,
        has_postgres=True,
        has_redis=True,
    )
    assert raw_calls == [
        {
            "method": "POST",
            "path": f"/internal/workspaces/{workspace_id}/control",
            "json": {
                "workspace_id": str(workspace_id),
                "kind": "wake",
                "checkpoint_ref": None,
                "operation_id": str(dto.operation_id),
                "fencing_epoch": 4,
                "request_digest": "a" * 64,
            },
            "timeout": 300.0,
        }
    ]


@pytest.mark.parametrize("kind", ["pause", "stop", "destroy", "restore", "release"])
async def test_long_control_operations_use_checkpoint_deadline(
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    raw_calls: list[dict[str, object]] = []
    workspace_id = uuid4()

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        raw_calls.append({"method": method, "path": path, **kwargs})
        return {
            "workspace_id": str(workspace_id),
            "state": "resources_paused",
            "provider_ref": "cell-1",
            "fencing_epoch": 5,
            "checkpoint_ref": "checkpoint-1" if kind in {"pause", "stop", "restore"} else None,
            "has_workspace": True,
            "has_agent_home": True,
            "has_postgres": True,
            "has_redis": True,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    request = ControlProjectCellResourcesRequest(
        workspace_id=workspace_id,
        kind=kind,
        checkpoint_ref="checkpoint-1" if kind in {"pause", "stop", "restore"} else None,
        operation_id=uuid4(),
        fencing_epoch=5,
        request_digest="f" * 64,
    )

    await HttpProjectCellOrchestratorClient().control(request)

    assert raw_calls[0]["timeout"] == 930.0


@pytest.mark.parametrize("method_name", ["ensure", "observe_resources"])
async def test_every_client_body_preserves_mutation_identity(
    monkeypatch: pytest.MonkeyPatch,
    method_name: str,
) -> None:
    raw_calls: list[dict[str, object]] = []
    workspace_id = UUID("00000000-0000-0000-0000-000000000021")
    generation_run_id = UUID("00000000-0000-0000-0000-000000000022")
    operation_id = uuid4()
    digest = "b" * 64

    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        raw_calls.append({"method": method, "path": path, **kwargs})
        return {
            "workspace_id": str(workspace_id),
            "state": "resources_ready",
            "provider_ref": "cell-2",
            "fencing_epoch": 9,
            "checkpoint_ref": None,
            "has_workspace": True,
            "has_agent_home": True,
            "has_postgres": True,
            "has_redis": True,
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    client = HttpProjectCellOrchestratorClient()
    if method_name == "ensure":
        dto = EnsureProjectCellResourcesRequest(
            workspace_id=workspace_id,
            project_id=uuid4(),
            owner_id=uuid4(),
            generation_run_id=generation_run_id,
            profile_version="docker-owner-cell-resources-v1",
            operation_id=operation_id,
            fencing_epoch=9,
            request_digest=digest,
        )
        result = await client.ensure(dto)
    else:
        dto = ObserveProjectCellResourcesRequest(
            workspace_id=workspace_id,
            operation_id=operation_id,
            fencing_epoch=9,
            request_digest=digest,
        )
        result = await client.observe_resources(dto)

    sent_json = raw_calls[0]["json"]
    assert isinstance(sent_json, dict)
    assert result.fencing_epoch == 9
    assert sent_json["operation_id"] == str(operation_id)
    assert sent_json["fencing_epoch"] == 9
    assert sent_json["request_digest"] == digest
    if method_name == "ensure":
        assert sent_json["generation_run_id"] == str(generation_run_id)
        # Replacing a portable machine checkpoints its complete environment.
        # A normal capture must not hit the short metadata-request timeout.
        assert raw_calls[0]["timeout"] == 930.0
    else:
        assert "timeout" not in raw_calls[0]
    assert sent_json == dto.to_wire_json()


def test_control_request_enforces_checkpoint_rules() -> None:
    with pytest.raises(ValueError):
        ControlProjectCellResourcesRequest(
            workspace_id=uuid4(),
            kind="restore",
            checkpoint_ref=None,
            operation_id=uuid4(),
            fencing_epoch=1,
            request_digest="c" * 64,
        )

    with pytest.raises(ValueError):
        ControlProjectCellResourcesRequest(
            workspace_id=uuid4(),
            kind="release",
            checkpoint_ref="accepted-1",
            operation_id=uuid4(),
            fencing_epoch=1,
            request_digest="c" * 64,
        )

    with pytest.raises(ValueError):
        ControlProjectCellResourcesRequest(
            workspace_id=uuid4(),
            kind="pause",
            checkpoint_ref="../escape",
            operation_id=uuid4(),
            fencing_epoch=1,
            request_digest="c" * 64,
        )


async def test_real_orchestrator_error_envelope_exposes_pre_effect_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    operation_id = uuid4()
    rejection = {
        "operation_id": str(operation_id),
        "fencing_epoch": 7,
        "request_digest": "d" * 64,
        "effect_applied": False,
    }
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            409,
            request=request,
            json={
                "error": {
                    "code": "conflict",
                    "message": "fence rejected",
                    "details": rejection,
                }
            },
        )
    )
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        orchestrator_client.httpx,
        "AsyncClient",
        lambda **kwargs: real_async_client(transport=transport, **kwargs),
    )
    monkeypatch.setattr(
        orchestrator_client,
        "get_settings",
        lambda: SimpleNamespace(
            orchestrator_url="http://orchestrator",
            orchestrator_internal_token=SimpleNamespace(
                get_secret_value=lambda: "test-internal-token"
            ),
        ),
    )

    with pytest.raises(OrchestratorBadRequest) as caught:
        await orchestrator_client._request_raw("POST", "/internal/workspaces/ensure")

    assert caught.value.status_code == 409
    assert caught.value.details == rejection
    parsed = ProjectCellPreEffectRejection.from_json(caught.value.details)
    assert parsed.operation_id == operation_id

    with pytest.raises(ValueError):
        ControlProjectCellResourcesRequest(
            workspace_id=uuid4(),
            kind="wake",
            checkpoint_ref="accepted-1",
            operation_id=uuid4(),
            fencing_epoch=1,
            request_digest="c" * 64,
        )


def test_pre_effect_rejection_requires_exact_typed_shape() -> None:
    payload = {
        "operation_id": "00000000-0000-0000-0000-000000000041",
        "fencing_epoch": 4,
        "request_digest": "e" * 64,
        "effect_applied": False,
    }

    rejection = ProjectCellPreEffectRejection.from_json(payload)

    assert rejection.operation_id == UUID(payload["operation_id"])
    assert rejection.fencing_epoch == 4
    assert rejection.request_digest == "e" * 64
    assert rejection.effect_applied is False

    with pytest.raises(ValueError):
        ProjectCellPreEffectRejection.from_json(payload | {"detail": "extra"})

    with pytest.raises(ValueError):
        ProjectCellPreEffectRejection.from_json(payload | {"effect_applied": True})


async def test_ensure_parses_only_exact_matching_capacity_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = EnsureProjectCellResourcesRequest(
        workspace_id=uuid4(),
        project_id=uuid4(),
        owner_id=uuid4(),
        generation_run_id=uuid4(),
        profile_version="docker-owner-cell-resources-v1",
        operation_id=uuid4(),
        fencing_epoch=8,
        request_digest="f" * 64,
    )
    details = {
        "operation_id": str(request.operation_id),
        "fencing_epoch": request.fencing_epoch,
        "request_digest": request.request_digest,
        "effect_applied": False,
        "reason": "insufficient_disk",
        "retry_after_seconds": 4,
    }

    async def capacity_wait(*_args: object, **_kwargs: object):
        raise OrchestratorBadRequest(
            "wait",
            status_code=429,
            details=details,
            upstream_code="capacity_wait",
        )

    monkeypatch.setattr(orchestrator_client, "_request", capacity_wait)

    with pytest.raises(ProjectCellCapacityWait) as caught:
        await HttpProjectCellOrchestratorClient().ensure(request)

    assert caught.value.rejection == ProjectCellCapacityRejection(
        operation_id=request.operation_id,
        fencing_epoch=8,
        request_digest="f" * 64,
        effect_applied=False,
        reason="insufficient_disk",
        retry_after_seconds=4,
    )


@pytest.mark.parametrize(
    "details",
    [
        None,
        {"operation_id": str(uuid4())},
        {
            "operation_id": "00000000-0000-0000-0000-000000000071",
            "fencing_epoch": 1,
            "request_digest": "a" * 64,
            "effect_applied": False,
            "reason": "not_allowlisted",
            "retry_after_seconds": 2,
        },
    ],
)
async def test_ensure_rejects_malformed_or_mismatched_capacity_wait(
    monkeypatch: pytest.MonkeyPatch,
    details: dict[str, object] | None,
) -> None:
    request = EnsureProjectCellResourcesRequest(
        workspace_id=uuid4(),
        project_id=uuid4(),
        owner_id=uuid4(),
        generation_run_id=uuid4(),
        profile_version="docker-owner-cell-resources-v1",
        operation_id=uuid4(),
        fencing_epoch=1,
        request_digest="a" * 64,
    )

    async def bad_wait(*_args: object, **_kwargs: object):
        raise OrchestratorBadRequest("wait", status_code=429, details=details)

    monkeypatch.setattr(orchestrator_client, "_request", bad_wait)

    with pytest.raises(OrchestratorUnavailable):
        await HttpProjectCellOrchestratorClient().ensure(request)


async def test_ensure_rejects_exact_details_under_wrong_error_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = EnsureProjectCellResourcesRequest(
        workspace_id=uuid4(),
        project_id=uuid4(),
        owner_id=uuid4(),
        generation_run_id=uuid4(),
        profile_version="docker-owner-cell-resources-v1",
        operation_id=uuid4(),
        fencing_epoch=3,
        request_digest="b" * 64,
    )
    details = {
        "operation_id": str(request.operation_id),
        "fencing_epoch": request.fencing_epoch,
        "request_digest": request.request_digest,
        "effect_applied": False,
        "reason": "insufficient_memory",
        "retry_after_seconds": 2,
    }

    async def wrong_code(*_args: object, **_kwargs: object):
        raise OrchestratorBadRequest(
            "wait",
            status_code=429,
            details=details,
            upstream_code="conflict",
        )

    monkeypatch.setattr(orchestrator_client, "_request", wrong_code)

    with pytest.raises(OrchestratorUnavailable):
        await HttpProjectCellOrchestratorClient().ensure(request)


async def test_resource_response_rejects_invalid_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_request(method: str, path: str, **kwargs: object) -> dict[str, object]:
        return {
            "workspace_id": "00000000-0000-0000-0000-000000000031",
            "state": "resources_ready",
            "provider_ref": "cell-3",
            "fencing_epoch": 2,
            "checkpoint_ref": None,
            "has_workspace": True,
            "has_agent_home": True,
            "has_postgres": True,
            "has_redis": True,
            "raw_labels": {"leak": True},
        }

    monkeypatch.setattr(orchestrator_client, "_request", fake_request)
    client = HttpProjectCellOrchestratorClient()

    with pytest.raises(OrchestratorUnavailable):
        await client.observe_resources(
            ObserveProjectCellResourcesRequest(
                workspace_id=UUID("00000000-0000-0000-0000-000000000031"),
                operation_id=uuid4(),
                fencing_epoch=2,
                request_digest="d" * 64,
            )
        )


def test_agent_workspace_snapshot_requires_exact_typed_shape() -> None:
    payload = {
        "files": {"src/app/page.tsx": "ok\n"},
        "seeded_from_project": False,
        "generation_run_id": None,
        "fencing_epoch": 2,
        "workspace_revision": "f" * 64,
    }

    snapshot = ProjectCellAgentWorkspaceSnapshot.from_json(payload)

    assert snapshot == ProjectCellAgentWorkspaceSnapshot(
        files={"src/app/page.tsx": "ok\n"},
        seeded_from_project=False,
        generation_run_id=None,
        fencing_epoch=2,
        workspace_revision="f" * 64,
    )

    with pytest.raises(OrchestratorUnavailable):
        ProjectCellAgentWorkspaceSnapshot.from_json(payload | {"detail": "extra"})

    with pytest.raises(OrchestratorUnavailable):
        ProjectCellAgentWorkspaceSnapshot.from_json(
            {
                "files": {"src/app/page.tsx": 7},
                "seeded_from_project": False,
                "generation_run_id": None,
                "fencing_epoch": 2,
                "workspace_revision": "f" * 64,
            }
        )


def test_resource_response_accepts_optional_draft_status_but_no_unknown_fields() -> None:
    payload: dict[str, object] = {
        "workspace_id": "00000000-0000-0000-0000-000000000031",
        "state": "resources_ready",
        "provider_ref": "cell-3",
        "fencing_epoch": 2,
        "checkpoint_ref": None,
        "has_workspace": True,
        "has_agent_home": True,
        "has_postgres": True,
        "has_redis": True,
        "has_draft_runtime": True,
        "draft_state": "running",
        "preview_url": "https://cell.preview.example.test",
    }
    response = ProjectCellResourceResponse.from_json(payload)
    assert response.has_draft_runtime is True
    assert response.draft_state == "running"
    assert response.preview_url == "https://cell.preview.example.test"
    assert response.to_wire_json() == payload
    with pytest.raises(OrchestratorUnavailable):
        ProjectCellResourceResponse.from_json(payload | {"raw_container": "secret"})
    with pytest.raises(OrchestratorUnavailable):
        ProjectCellResourceResponse.from_json(payload | {"draft_state": "unknown"})


async def test_tracked_source_write_returns_exact_receipt_and_reads_without_replay(monkeypatch):
    workspace, run, operation, project, owner = (uuid4() for _ in range(5))
    receipt = dict(
        version=1,
        operation_id=str(operation),
        workspace_id=str(workspace),
        project_id=str(project),
        owner_id=str(owner),
        generation_run_id=str(run),
        fencing_epoch=5,
        physical_volume="owned-volume",
        physical_volume_identity="d" * 64,
        request_sha256="c" * 64,
        before_revision="a" * 64,
        after_revision="b" * 64,
        written=1,
        deleted=0,
    )
    calls = []

    async def request(method, path, **kwargs):
        calls.append((method, path, kwargs))
        if method == "POST":
            return dict(written=1, deleted=0, workspace_revision="b" * 64, receipt=receipt)
        return dict(operation_id=str(operation), state="terminal", receipt=receipt)

    monkeypatch.setattr(orchestrator_client, "_request", request)
    result = await orchestrator_client.project_cell_agent_write_files(
        workspace,
        generation_run_id=run,
        fencing_epoch=5,
        expected_revision="a" * 64,
        files={"src/a.ts": "ok"},
        operation_id=operation,
    )
    assert result.receipt.operation_id == operation
    status = await orchestrator_client.project_cell_agent_write_operation(
        workspace,
        operation_id=operation,
        generation_run_id=run,
    )
    assert status.receipt == result.receipt
    assert status.state == "terminal"
    assert [c[0] for c in calls] == ["POST", "GET"]
    assert calls[0][2]["json"]["operation_id"] == str(operation)
    assert calls[1][1] == f"/internal/workspaces/{workspace}/agent/write-operations/{operation}"
    assert calls[1][2]["params"] == {"generation_run_id": str(run)}


@pytest.mark.parametrize(
    "mutation",
    [
        "foreign",
        "missing",
        "pending_receipt",
        "bool_version",
        "missing_incarnation",
        "bad_incarnation",
    ],
)
async def test_source_write_status_rejects_invalid_receipts(monkeypatch, mutation):
    workspace, run, operation, project, owner = (uuid4() for _ in range(5))
    receipt = dict(
        version=1,
        operation_id=str(operation),
        workspace_id=str(workspace),
        project_id=str(project),
        owner_id=str(owner),
        generation_run_id=str(run),
        fencing_epoch=5,
        physical_volume="owned-volume",
        physical_volume_identity="d" * 64,
        request_sha256="c" * 64,
        before_revision="a" * 64,
        after_revision="b" * 64,
        written=1,
        deleted=0,
    )
    payload = dict(operation_id=str(operation), state="terminal", receipt=receipt)
    if mutation == "foreign":
        receipt["workspace_id"] = str(uuid4())
    elif mutation == "missing":
        payload["receipt"] = None
    elif mutation == "pending_receipt":
        payload["state"] = "pending"
    elif mutation == "missing_incarnation":
        receipt.pop("physical_volume_identity")
    elif mutation == "bad_incarnation":
        receipt["physical_volume_identity"] = "D" * 64
    else:
        receipt["version"] = True

    async def request(*args, **kwargs):
        return payload

    monkeypatch.setattr(orchestrator_client, "_request", request)
    with pytest.raises(OrchestratorUnavailable):
        await orchestrator_client.project_cell_agent_write_operation(
            workspace,
            operation_id=operation,
            generation_run_id=run,
        )


@pytest.mark.parametrize("damage", [None, "hash", "version", "extra", "proof", "cycle", "fence"])
@pytest.mark.parametrize("action", ["hold", "status", "rebind"])
async def test_adaptation_recovery_client_preserves_exact_transition(monkeypatch, action, damage):
    identity = {
        "version": 1,
        "transition_id": str(uuid4()),
        "workspace_id": str(uuid4()),
        "generation_run_id": str(uuid4()),
        "operation_id": str(uuid4()),
        "project_id": str(uuid4()),
        "owner_id": str(uuid4()),
        "candidate_workspace_id": str(uuid4()),
        "request_digest": "a" * 64,
    }
    command = dict(identity)
    if action == "hold":
        command.update(expected_cycle=0, control_fencing_epoch=7, candidate_fencing_epoch=1)
    elif action == "rebind":
        command.update(
            expected_cycle=0, expected_hold_receipt_digest="b" * 64, new_control_fencing_epoch=9
        )
    reply = {
        **identity,
        "state": "resumable" if action == "rebind" else "held",
        "cycle": 1 if action == "rebind" else 0,
        "original_control_fencing_epoch": 7,
        "current_control_fencing_epoch": 9 if action == "rebind" else 7,
        "original_candidate_fencing_epoch": 1,
        "current_candidate_fencing_epoch": 2 if action == "rebind" else 1,
        "barrier_operation_id": str(uuid4()),
        "barrier_receipt_digest": "b" * 64,
        "checkpoint_ref_digest": "c" * 64,
        "physical_incarnation_digest": "d" * 64,
        "physical_proof_digest": "e" * 64,
        "restore_operation_id": str(uuid4()) if action == "rebind" else None,
        "terminal_receipt_digest": "f" * 64,
    }
    import hashlib
    import json

    reply["terminal_receipt_digest"] = hashlib.sha256(
        json.dumps(
            {key: value for key, value in reply.items() if key != "terminal_receipt_digest"},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    observed = []

    async def request(method, path, **kw):
        observed.append((method, path, kw))
        return reply

    monkeypatch.setattr(orchestrator_client, "_request", request)
    if damage:
        field, value = {
            "hash": ("terminal_receipt_digest", "0" * 64),
            "version": ("version", True),
            "extra": ("unknown", True),
            "proof": ("physical_proof_digest", None),
            "cycle": ("cycle", 90),
            "fence": ("current_control_fencing_epoch", 99),
        }[damage]
        reply[field] = value
        with pytest.raises(orchestrator_client.OrchestratorUnavailable):
            await orchestrator_client.project_cell_restoration_recovery(action, command)
        assert len(observed) == 1
        return
    result = await orchestrator_client.project_cell_restoration_recovery(action, command)
    assert result.model_dump(mode="json") == reply
    assert observed[0][0] == "POST"
    assert observed[0][1] == (
        f"/internal/workspaces/{identity['workspace_id']}/restoration-adaptations/"
        f"{identity['generation_run_id']}/recovery/{action}"
    )
    assert observed[0][2]["json"] == command
    reply["owner_id"] = str(uuid4())
    with pytest.raises(orchestrator_client.OrchestratorUnavailable):
        await orchestrator_client.project_cell_restoration_recovery(action, command)


@pytest.mark.parametrize(
    "pair", [(None, None), (0, "a" * 64), (0, None), (None, "a" * 64), (True, "a" * 64)]
)
async def test_adaptation_cleanup_current_cycle_pair_is_explicit(monkeypatch, pair):
    workspace = orchestrator_client.RestorationAdaptationWorkspace(
        source_workspace_id=uuid4(),
        candidate_workspace_id=uuid4(),
        operation_id=uuid4(),
        project_id=uuid4(),
        owner_id=uuid4(),
        generation_run_id=uuid4(),
        candidate_fencing_epoch=3,
        source_database_digest="b" * 64,
        proof_digest="c" * 64,
        capabilities={},
    )
    observed = []

    async def request(*args, **kw):
        observed.append(kw["json"])
        return {"state": "cleaned"}

    monkeypatch.setattr(orchestrator_client, "_request", request)
    cycle, digest = pair
    if (cycle is None) != (digest is None) or type(cycle) is bool:
        with pytest.raises(orchestrator_client.OrchestratorUnavailable):
            await orchestrator_client.project_cell_cleanup_restoration_adaptation(
                workspace,
                recovery_cycle=cycle,
                recovery_receipt_digest=digest,
            )
        assert observed == []
    else:
        await orchestrator_client.project_cell_cleanup_restoration_adaptation(
            workspace,
            recovery_cycle=cycle,
            recovery_receipt_digest=digest,
        )
        assert len(observed) == 1
        if cycle is None:
            assert (
                "recovery_cycle" not in observed[0] and "recovery_receipt_digest" not in observed[0]
            )
        else:
            assert observed[0]["recovery_cycle"] == cycle
            assert observed[0]["recovery_receipt_digest"] == digest


def _tracked_command_wire(workspace, run, operation):
    import hashlib
    import json

    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                         ensure_ascii=True).encode()).hexdigest()

    request = dict(generation_run_id=str(run), fencing_epoch=5, expected_revision="a" * 64,
                   cmd="omnia:fast_check", timeout_seconds=480, task_role="fast_check",
                   operation_id=str(operation), track_receipt=True)
    identity = dict(workspace_revision="a" * 64, dependency_digest="b" * 64,
                    schema_data_digest="c" * 64, cell_manifest_digest="d" * 64,
                    environment_digest="e" * 64, build_config_digest="f" * 64)
    response = dict(ok=True, exit_code=0, detail="Проверено", timed_out=False,
                    workspace_revision="a" * 64, operation_id=str(operation),
                    before_identity=identity, after_identity=identity,
                    environment_mutated=False, project_migration_receipt=None,
                    compiled_asset_receipt=None)
    receipt = dict(version=1, operation_id=str(operation), workspace_id=str(workspace),
                   project_id=str(uuid4()), owner_id=str(uuid4()), generation_run_id=str(run),
                   dispatch_fencing_epoch=5, physical_volume="owned-volume",
                   physical_volume_identity="d" * 64, before_revision="a" * 64,
                   after_revision="a" * 64, response_sha256=digest(response),
                   request_sha256=digest(dict(protocol="tracked-command/v1",
                                              workspace_id=str(workspace), request=request)))
    return request, response, receipt


def test_deferred_suite_flag_is_bound_to_the_command_receipt():
    from yleum_api.services.orchestrator_client import command_wire_digest

    _, body, receipt = _tracked_command_wire(uuid4(), uuid4(), uuid4())
    legacy = ProjectCellAgentExecResponse.from_json({**body, "command_receipt": receipt})
    assert not legacy.product_test_deferred
    assert "product_test_deferred" not in legacy.command_wire_json()
    body["product_test_deferred"] = True
    with pytest.raises(OrchestratorUnavailable):
        ProjectCellAgentExecResponse.from_json({**body, "command_receipt": receipt})
    receipt["response_sha256"] = command_wire_digest(body)
    preview = ProjectCellAgentExecResponse.from_json({**body, "command_receipt": receipt})
    assert preview.product_test_deferred and preview.command_wire_json() == body


async def test_tracked_command_client_verifies_original_envelope_and_current_status_fence(
    monkeypatch,
):
    workspace, run, operation = uuid4(), uuid4(), uuid4()
    expected, response, receipt = _tracked_command_wire(workspace, run, operation)
    calls = []

    async def request(method, path, **kw):
        calls.append((method, path, kw))
        if method == "POST":
            assert kw["json"] == expected
            return {**response, "command_receipt": receipt}
        return dict(operation_id=str(operation), state="terminal", receipt=receipt,
                    terminal_response=response)

    monkeypatch.setattr(orchestrator_client, "_request", request)
    result = await orchestrator_client.project_cell_agent_exec(
        workspace, "omnia:fast_check", generation_run_id=run, fencing_epoch=5,
        expected_revision="a" * 64, timeout_seconds=480, task_role="fast_check",
        operation_id=operation, track_receipt=True,
    )
    status = await orchestrator_client.project_cell_agent_command_operation(
        workspace, operation_id=operation, generation_run_id=run, fencing_epoch=8,
    )
    assert status.receipt == result.command_receipt
    assert status.terminal_response.detail == "Проверено"
    assert status.receipt.dispatch_fencing_epoch == 5
    assert [c[0] for c in calls] == ["POST", "GET"]
    assert calls[1][1] == f"/internal/workspaces/{workspace}/agent/command-operations/{operation}"
    assert calls[1][2]["params"] == {"generation_run_id": str(run), "fencing_epoch": 8}


@pytest.mark.parametrize("damage", ["foreign", "hash", "body", "bool_version", "no_incarnation",
                                    "pending_receipt", "missing_body", "unknown_shape"])
async def test_tracked_command_status_denies_unowned_or_incomplete_receipts(monkeypatch, damage):
    workspace, run, operation = uuid4(), uuid4(), uuid4()
    _, response, receipt = _tracked_command_wire(workspace, run, operation)
    payload = dict(operation_id=str(operation), state="terminal", receipt=receipt,
                   terminal_response=response)
    if damage == "foreign":
        receipt["generation_run_id"] = str(uuid4())
    elif damage == "hash":
        receipt["response_sha256"] = "9" * 64
    elif damage == "body":
        response["detail"] += " forged"
    elif damage == "bool_version":
        receipt["version"] = True
    elif damage == "no_incarnation":
        receipt.pop("physical_volume_identity")
    elif damage == "pending_receipt":
        payload["state"] = "pending"
    elif damage == "missing_body":
        payload["terminal_response"] = None
    else:
        payload["latest"] = True
    from unittest.mock import AsyncMock
    monkeypatch.setattr(orchestrator_client, "_request", AsyncMock(return_value=payload))
    with pytest.raises(OrchestratorUnavailable):
        await orchestrator_client.project_cell_agent_command_operation(
            workspace, operation_id=operation, generation_run_id=run, fencing_epoch=8,
        )
