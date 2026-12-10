"""Authorize an exact accepted Cell candidate, never an owner's preview URL."""

from __future__ import annotations

import asyncio
from typing import Any, NoReturn
from uuid import UUID, uuid4, uuid5

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.crypto import decrypt_strong
from yleum_api.core.errors import ApiError
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.module_trial import PriorModulePublication
from yleum_api.models.project import Project
from yleum_api.models.project_cell import (
    ProjectCellCandidate,
    ProjectCellProof,
    ProjectCellProofResult,
    ProjectCellWorkspace,
)
from yleum_api.models.project_version import ProjectVersion
from yleum_api.models.restoration import Restoration
from yleum_api.models.snapshot import Snapshot
from yleum_api.schemas.max_module_apps import ModuleInstallBinding
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.schemas.restoration import RestoreReport, RuntimeRestoration
from yleum_api.services import entitlements, orchestrator_client, project_cell_runtime, repo
from yleum_api.services.max_content_delivery import public_business_config
from yleum_api.services.max_finalization import preview_product_test_failed
from yleum_api.services.project_cell_proofs import (
    ProofDimension,
    proof_identity_from_model,
)

log = structlog.get_logger(__name__)


def _unproven(reason: str) -> NoReturn:
    raise ApiError(
        "deploy_not_proven",
        "Публикация не начата: проверка текущей версии не подтверждена. "
        "Работающее приложение не изменено.",
        409,
        details={"reason": reason},
    )


def validate_publication_evidence(
    *,
    project: Project,
    workspace: ProjectCellWorkspace,
    snapshot: Snapshot,
    run: GenerationRun,
    candidate: ProjectCellCandidate,
    proof: ProjectCellProof,
    results: list[ProjectCellProofResult],
) -> dict[str, Any]:
    """Pure fail-closed check, shared by submission and readiness inspection.

    A release operation may advance the workspace fence after generation; it
    must not erase the completed generation's accepted proof. The controller
    checks BOTH fences and the actual current source before sealing its clone.
    """
    if (
        workspace.project_id != project.id
        or workspace.owner_id != project.owner_id
        or workspace.provider != "docker_owner_canary"
    ):
        _unproven("workspace_identity_mismatch")
    if workspace.generation_run_id is not None or workspace.state not in {"ready", "stopped"}:
        _unproven("workspace_busy")
    if (
        snapshot.id != project.current_snapshot_id
        or snapshot.project_id != project.id
        or run.project_id != project.id
        or run.user_id != project.owner_id
        or run.status != "completed"
    ):
        _unproven("snapshot_run_mismatch")
    if (
        candidate.workspace_id != workspace.id
        or candidate.generation_run_id != run.id
        or candidate.status != "accepted"
        or candidate.cancelled
    ):
        _unproven("candidate_not_accepted")
    state = run.agent_state or {}
    finalization = state.get("max_finalization")
    finalization = finalization if isinstance(finalization, dict) else {}
    checkpoint = finalization.get("checkpoint")
    checkpoint = checkpoint if isinstance(checkpoint, dict) else {}
    if (
        state.get("snapshot_id") != str(snapshot.id)
        or state.get("commit_sha") != snapshot.commit_sha
        or finalization.get("outcome") != "complete"
        or checkpoint.get("phase") != "complete"
        or checkpoint.get("candidate_id") != str(candidate.id)
        or checkpoint.get("proof_key") != proof.proof_key
    ):
        _unproven("finalization_not_bound_to_snapshot")
    if (
        proof.workspace_id != workspace.id
        or proof.generation_run_id != run.id
        or proof.fencing_epoch != candidate.fencing_epoch
        or workspace.fencing_epoch < candidate.fencing_epoch
        or proof.workspace_revision != candidate.source_revision
        or proof.schema_data_digest != candidate.migration_digest
    ):
        _unproven("proof_identity_mismatch")
    try:
        identity = proof_identity_from_model(proof)
        if identity.proof_key != proof.proof_key:
            _unproven("proof_digest_invalid")
        if not candidate.build_ref.startswith("build/sha256/"):
            _unproven("build_ref_invalid")
        build_digest = candidate.build_ref.removeprefix("build/sha256/")
        for dimension in (
            ProofDimension.BOOTSTRAP,
            ProofDimension.FULL_BUILD,
            ProofDimension.RUNTIME,
            ProofDimension.RELEASE,
        ):
            key = identity.dimension_key(
                dimension,
                artifact_digest=(
                    build_digest
                    if dimension in {ProofDimension.RUNTIME, ProofDimension.RELEASE}
                    else None
                ),
            )
            matching = [
                row
                for row in results
                if row.workspace_id == workspace.id
                and row.dimension == dimension.value
                and row.dimension_key == key
            ]
            if len(matching) != 1 or matching[0].outcome != "green":
                _unproven(f"{dimension.value}_not_proven")
            if (
                dimension is ProofDimension.FULL_BUILD and preview_product_test_failed(matching[0])
            ):
                _unproven("product_test_failed")
            expected_ref = (
                candidate.build_ref
                if dimension is ProofDimension.FULL_BUILD
                else candidate.verification_ref
                if dimension is ProofDimension.RELEASE
                else None
            )
            if expected_ref is not None and matching[0].artifact_ref != expected_ref:
                _unproven(f"{dimension.value}_artifact_mismatch")
    except ValueError:
        _unproven("proof_digest_invalid")
    return {
        "project_id": str(project.id),
        "owner_id": str(project.owner_id),
        "slug": project.slug,
        "workspace_id": str(workspace.id),
        "snapshot_id": str(snapshot.id),
        "commit_sha": snapshot.commit_sha,
        "candidate_id": str(candidate.id),
        "source_revision": candidate.source_revision,
        "fencing_epoch": workspace.fencing_epoch,
        "accepted_fencing_epoch": candidate.fencing_epoch,
        "proof_key": proof.proof_key,
        "schema_data_digest": proof.schema_data_digest,
        "build_ref": candidate.build_ref,
        "verification_ref": candidate.verification_ref,
    }


async def load_publication_evidence(
    session: AsyncSession,
    project: Project,
    workspace: ProjectCellWorkspace,
) -> dict[str, Any]:
    if await project_cell_runtime._active_generation(session, project.id) is not None:
        _unproven("generation_active")
    from yleum_api.services.restorations import assert_no_active_restoration

    await assert_no_active_restoration(session, project.id)
    snapshot = (
        await session.get(Snapshot, project.current_snapshot_id)
        if project.current_snapshot_id
        else None
    )
    restoration = (
        await session.scalar(
            select(Restoration).where(
                Restoration.project_id == project.id,
                Restoration.applied_snapshot_id == project.current_snapshot_id,
            )
        )
        if snapshot is not None
        else None
    )
    if project.source == "modules" and snapshot is not None:
        await require_trial_capable_draft(session, project.id, snapshot.commit_sha)
    if restoration is not None:
        assert snapshot is not None
        version = await session.get(ProjectVersion, restoration.applied_version_id)
        if version is None:
            _unproven("restored_version_missing")
        return validate_restoration_publication_evidence(
            project=project,
            workspace=workspace,
            snapshot=snapshot,
            restoration=restoration,
            version=version,
        )
    if project.source == "modules":
        return await load_module_install_evidence(session, project, workspace, snapshot)
    candidate = await session.scalar(
        select(ProjectCellCandidate).where(
            ProjectCellCandidate.workspace_id == workspace.id,
            ProjectCellCandidate.status == "accepted",
        )
    )
    if snapshot is None or candidate is None:
        _unproven("accepted_candidate_missing")
    run = await session.get(GenerationRun, candidate.generation_run_id)
    if run is None:
        _unproven("generation_missing")
    finalization = (run.agent_state or {}).get("max_finalization")
    checkpoint = finalization.get("checkpoint") if isinstance(finalization, dict) else None
    key = checkpoint.get("proof_key") if isinstance(checkpoint, dict) else None
    if not isinstance(key, str):
        _unproven("finalization_missing")
    proof = await session.scalar(
        select(ProjectCellProof).where(
            ProjectCellProof.workspace_id == workspace.id,
            ProjectCellProof.fencing_epoch == candidate.fencing_epoch,
            ProjectCellProof.proof_key == key,
        )
    )
    if proof is None:
        _unproven("proof_missing")
    results = list(
        await session.scalars(
            select(ProjectCellProofResult).where(
                ProjectCellProofResult.workspace_id == workspace.id,
            )
        )
    )
    return validate_publication_evidence(
        project=project,
        workspace=workspace,
        snapshot=snapshot,
        run=run,
        candidate=candidate,
        proof=proof,
        results=results,
    )


async def require_trial_capable_draft(
    session: AsyncSession, project_id: UUID, commit_sha: str,
) -> None:
    prior = await session.get(PriorModulePublication, project_id)
    if prior is None or prior.draft_revision is None:
        return
    # Look at the exact snapshot, including restores. A design-only edit of
    # a legacy draft may change its revision without updating its runtime.
    prefix = "src/lib/modular/"
    paths = {prefix + name for name in ("business-trial.ts", "transaction.ts", "cart/store.ts",
                                        "booking/store.ts", "resources/store.ts")}
    files = await asyncio.to_thread(
        repo.read_files, project_id, commit_sha, include=paths.__contains__,
    )
    if (
        not files.get(prefix + "business-trial.ts")
        or "await admitBusinessAction(client)" not in files.get(prefix + "transaction.ts", "")
        or any("newBusinessAction(" not in files[path]
               for module in ("cart", "booking", "resources")
               if (path := prefix + module + "/store.ts") in files)
    ):
        raise ApiError("source_changed", "Обновите сборку из модулей перед первой публикацией. "
                       "Данные проекта сохранятся.", 409)


async def load_module_install_evidence(
    session: AsyncSession,
    project: Project,
    workspace: ProjectCellWorkspace,
    snapshot: Snapshot | None,
) -> dict[str, Any]:
    record = await session.get(MaxModuleProject, project.id)
    if (
        record is None or snapshot is None or record.owner_id != project.owner_id
        or workspace.owner_id != project.owner_id or workspace.project_id != project.id
        or workspace.provider != "docker_owner_canary" or workspace.generation_run_id is not None
        or workspace.state not in {"ready", "stopped"} or workspace.deleted_at is not None
        or record.workspace_id != workspace.id or record.snapshot_id != snapshot.id
        or snapshot.id != project.current_snapshot_id or snapshot.project_id != project.id
    ):
        _unproven("module_install_identity")
    binding = ModuleInstallBinding(
        workspace_id=workspace.id, project_id=project.id, owner_id=project.owner_id,
        snapshot_id=snapshot.id, commit_sha=snapshot.commit_sha,
        source_revision=record.source_revision,
    )
    try:
        receipt = await orchestrator_client.project_cell_module_install(
            binding, host=workspace.orchestrator
        )
    except (
        orchestrator_client.OrchestratorUnavailable,
        orchestrator_client.OrchestratorBadRequest,
    ):
        _unproven("module_install_receipt_unavailable")
    if (
        receipt.state != "ready" or receipt.fencing_epoch is None
        or receipt.fencing_epoch > workspace.fencing_epoch
        or receipt.provider_ref != workspace.provider_ref
    ):
        _unproven("module_install_unconfirmed")
    lease = uuid5(workspace.id, f"module-install-v1:{record.source_revision}")
    return {
        **binding.model_dump(mode="json"),
        "slug": project.slug,
        "candidate_id": str(lease),
        "module_install_id": str(lease),
        "fencing_epoch": workspace.fencing_epoch,
        "accepted_fencing_epoch": receipt.fencing_epoch,
    }


def validate_restoration_publication_evidence(
    *,
    project: Project,
    workspace: ProjectCellWorkspace,
    snapshot: Snapshot,
    restoration: Restoration,
    version: ProjectVersion,
) -> dict[str, Any]:
    """A real restored snapshot uses controller activation provenance, not a fake run."""
    from yleum_api.services.restorations import validate_runtime_response

    if (
        workspace.project_id != project.id
        or workspace.owner_id != project.owner_id
        or workspace.provider != "docker_owner_canary"
        or workspace.generation_run_id is not None
        or workspace.state not in {"ready", "stopped"}
        or workspace.deleted_at is not None
        or restoration.state != "completed"
        or not restoration.apply_digest
        or restoration.project_id != project.id
        or restoration.owner_id != project.owner_id
        or restoration.workspace_id != workspace.id
        or restoration.candidate_id is None
        or snapshot.id != project.current_snapshot_id
        or snapshot.project_id != project.id
        or restoration.applied_snapshot_id != snapshot.id
        or restoration.planned_commit_sha != snapshot.commit_sha
        or snapshot.parent_id != restoration.base_draft_snapshot_id
        or workspace.fencing_epoch < restoration.fencing_epoch
        or version.id != restoration.applied_version_id
        or version.project_id != project.id
        or version.snapshot_id != snapshot.id
        or version.commit_sha != snapshot.commit_sha
        or version.restored_from_snapshot_id != restoration.source_snapshot_id
        or version.status != "ready"
    ):
        _unproven("restoration_identity_mismatch")
    try:
        runtime = RuntimeRestoration.model_validate(restoration.runtime_result)
        # Persisted reports may predate additive informational fields. Compare
        # their validated defaults while retaining all explicit evidence values.
        persisted_report = RestoreReport.model_validate(restoration.report, strict=True)
        validate_runtime_response(restoration.request_payload, runtime)
        expected = {
            "operation_id": str(restoration.id),
            "workspace_id": str(workspace.id),
            "project_id": str(project.id),
            "owner_id": str(project.owner_id),
            "candidate_id": str(restoration.candidate_id),
            "planned_commit_sha": snapshot.commit_sha,
            "target_commit_sha": restoration.target_commit_sha,
            "expected_source_head": restoration.base_commit_sha,
            "fencing_epoch": restoration.fencing_epoch,
        }
        if any(restoration.request_payload.get(key) != value for key, value in expected.items()):
            _unproven("restoration_request_mismatch")
        observed = runtime.observed
        if (
            runtime.state != "completed"
            or observed is None
            or not observed.applied
            or runtime.report is None
            or runtime.report.blockers
            or runtime.report != persisted_report
            or not getattr(observed, "source_revision", None)
        ):
            _unproven("restoration_activation_unproven")
    except (ValueError, KeyError, TypeError):
        _unproven("restoration_activation_unproven")
    return {
        "project_id": str(project.id),
        "owner_id": str(project.owner_id),
        "slug": project.slug,
        "workspace_id": str(workspace.id),
        "snapshot_id": str(snapshot.id),
        "commit_sha": snapshot.commit_sha,
        "candidate_id": str(restoration.candidate_id),
        "restoration_operation_id": str(restoration.id),
        "source_revision": observed.source_revision,
        "fencing_epoch": workspace.fencing_epoch,
        "accepted_fencing_epoch": restoration.fencing_epoch,
    }


def integration_runtime_env(integration: MaxIntegration) -> dict[str, str]:
    # Private internal transport only; never merge into generated source/env.
    return {
        "MAX_BOT_TOKEN": decrypt_strong(integration.bot_token_enc),
        "MAX_WEBHOOK_SECRET": decrypt_strong(integration.webhook_secret_enc),
        "MAX_API_BASE_URL": "https://platform-api2.max.ru",
    }


async def submit_publication(
    session: AsyncSession,
    project: Project,
    workspace: ProjectCellWorkspace | None,
    *,
    requested_sha: str | None,
    idempotency_key: str | None,
) -> dict[str, Any]:
    if workspace is None:
        _unproven("workspace_missing")
    if project.template != "max_miniapp":
        raise ApiError("conflict", "Project Cell публикуется на изолированном хостинге Yleum", 409)
    await project_cell_runtime._try_preview_project_lock(session, project.id)
    await session.refresh(project)
    await session.refresh(workspace)
    pending_wake = await project_cell_runtime._unfinished_owner_wake(session, workspace.id)
    if pending_wake is not None:
        if (
            workspace.project_id != project.id
            or workspace.owner_id != project.owner_id
            or workspace.generation_run_id is not None
            or await project_cell_runtime._active_generation(session, project.id) is not None
        ):
            _unproven("workspace_busy")
        await project_cell_runtime._wake_owner_workspace(
            session,
            workspace,
            operation=pending_wake,
        )
        await project_cell_runtime._try_preview_project_lock(session, project.id)
        await session.refresh(project)
        await session.refresh(workspace)
    evidence = await load_publication_evidence(session, project, workspace)
    if requested_sha is not None and requested_sha != evidence["commit_sha"]:
        _unproven("requested_snapshot_not_current")
    resources = await project_cell_runtime._get_cell_resources(workspace.id)
    if resources.state in {"resources_paused", "retained"}:
        # Use the existing durable fenced owner lifecycle. Never wake behind
        # the API's fence or create a new generation merely to publish.
        await project_cell_runtime._wake_owner_workspace(
            session,
            workspace,
            operation=await project_cell_runtime._unfinished_owner_wake(session, workspace.id),
        )
        await project_cell_runtime._try_preview_project_lock(session, project.id)
        await session.refresh(project)
        await session.refresh(workspace)
        evidence = await load_publication_evidence(session, project, workspace)
        if requested_sha is not None and requested_sha != evidence["commit_sha"]:
            _unproven("requested_snapshot_not_current")
    elif resources.state != "resources_ready":
        raise ApiError("conflict", "Среда проекта ещё готовится. Повторите публикацию позже", 409)
    integration = await session.scalar(
        select(MaxIntegration).where(
            MaxIntegration.project_id == project.id,
        )
    )
    if (
        integration is None
        or integration.owner_id != project.owner_id
        or integration.status not in {"verified", "active"}
    ):
        raise ApiError("conflict", "Сначала подключите и проверьте MAX-бота", 409)
    record = await session.get(MaxProjectConfig, project.id)
    if record is not None and record.owner_id != project.owner_id:
        raise ApiError("conflict", "Настройки приложения принадлежат другому владельцу", 409)
    # A project that was never configured publishes with its defaults; the only
    # thing an owner must do first is confirm the app's own documents. No
    # requisites (ИНН, ОГРН, ФИО, phone) are ever required.
    config = (
        MaxProjectConfigPayload.model_validate(record.config)
        if record is not None
        else MaxProjectConfigPayload.default_for(project.name)
    )
    if not config.legal.terms_accepted:
        raise ApiError("conflict", "Подтвердите документы приложения перед публикацией", 409)
    from yleum_api.services.max_staff_team import guard_staff_publication

    await guard_staff_publication(session, project, evidence["commit_sha"])
    # Plan publish slots: checked after every evidence gate so an app that is
    # not ready never "spends" a refusal on the plan, and before the controller
    # is asked so nothing public changes when the plan is full.
    await entitlements.assert_can_publish(session, project)
    publication_key = idempotency_key or uuid4().hex
    payload = await orchestrator_client.publish_project_cell(
        project.id,
        {
            **evidence,
            "idempotency_key": publication_key,
            "runtime_env": integration_runtime_env(integration),
            "business_config": public_business_config(config, project.id),
            "business_config_version": record.config_version if record is not None else 0,
        },
    )
    # The controller accepted the release: journal it for the usage report and
    # the publish-slot count. The journal never blocks a publication that is
    # already under way.
    try:
        await entitlements.record_publication(
            session,
            project,
            idempotency_key=publication_key,
            backend="project_cell",
            commit_sha=str(evidence.get("commit_sha") or "") or None,
        )
        await session.commit()
    except Exception:
        log.exception("cell_publication.journal_failed", project_id=str(project.id))
        await session.rollback()
    return payload


async def update_public_credentials(
    project_id: UUID,
    owner_id: UUID,
    integration: MaxIntegration | None,
) -> None:
    await orchestrator_client.configure_published_cell(
        project_id,
        {
            "owner_id": str(owner_id),
            "runtime_env": integration_runtime_env(integration) if integration else {},
        },
    )
