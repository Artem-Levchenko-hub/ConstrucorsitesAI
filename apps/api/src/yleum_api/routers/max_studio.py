"""Model-free Yleum configuration, managed kit and launch readiness."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Header, Request, Response, status
from fastapi.responses import HTMLResponse
from minio.error import S3Error
from sqlalchemy import case, func, literal, select, text

from yleum_api.core.deps import CurrentUserDep, OptionalUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import rate_limit_max_content_image
from yleum_api.models.deployment_drain import DeploymentDrain
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_integration import MaxIntegration
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project import Project
from yleum_api.models.snapshot import Snapshot
from yleum_api.models.usage import Usage
from yleum_api.schemas.billing import UsageCostBreakdownPublic
from yleum_api.schemas.max_studio import (
    MaxContentImagePublic,
    MaxContentItem,
    MaxContentPatch,
    MaxContentPreviewDelivery,
    MaxContentPublic,
    MaxContentPublicDelivery,
    MaxContentSaved,
    MaxPreviewSessionPublic,
    MaxPrivacyDraft,
    MaxProjectConfigPayload,
    MaxProjectConfigPublic,
    MaxPublicationMigration,
    MaxReadinessItem,
    MaxReadinessPublic,
    MaxUrlAttachedPayload,
    MaxUsagePublic,
    MaxUsageStagePublic,
)
from yleum_api.services import max_content_images, orchestrator_client, project_cell_runtime
from yleum_api.services import repo as repo_svc
from yleum_api.services.deploy_attestation import ensure_current_release_proof
from yleum_api.services.generation.draft_preview_image import KEY as DRAFT_PREVIEW_IMAGE_KEY
from yleum_api.services.generation.draft_preview_image import preview_digest, read_draft_png
from yleum_api.services.generation_deployment_drain import lock_generation_admission_gate
from yleum_api.services.generation_runs import ACTIVE_GENERATION_STATUSES
from yleum_api.services.max_catalog_delivery import deliver_catalog_now, schedule_catalog_delivery
from yleum_api.services.max_content_delivery import (
    config_digest,
    public_business_config,
    validate_delivery_size,
)
from yleum_api.services.max_privacy_document import (
    approved_policy_page,
    has_public_release,
    saved_privacy_draft,
)
from yleum_api.services.max_project_kit import (
    MAX_MANAGED_KIT_VERSION,
    render_max_managed_files,
    render_max_managed_kit_update,
)
from yleum_api.services.project_versions import current_accepted_version, resolve_version
from yleum_api.services.usage_cost_summary import add_cost, cost_classification

router = APIRouter(prefix="/api/projects", tags=["max-studio"])
log = structlog.get_logger(__name__)


def _coerce_preview_expiry(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def _owned_max_project(
    session: SessionDep, project_id: UUID, owner_id: UUID, *, lock: bool = False
) -> Project:
    statement = select(Project).where(Project.id == project_id, Project.owner_id == owner_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    project = (await session.execute(statement)).scalar_one_or_none()
    if project is None:
        raise ApiError("not_found", "project not found", status.HTTP_404_NOT_FOUND)
    if project.template != "max_miniapp":
        raise ApiError(
            "max_project_required",
            "Настройки MAX доступны только для проекта MAX Mini App",
            status.HTTP_409_CONFLICT,
        )
    return project


async def _lock_owned_max_project(
    session: SessionDep, project_id: UUID, owner_id: UUID,
) -> Project:
    """Use one lock order and refresh the accepted head before reading its source."""
    await _owned_max_project(session, project_id, owner_id)
    await project_cell_runtime._try_preview_project_lock(session, project_id)
    return await _owned_max_project(session, project_id, owner_id, lock=True)


def _default_config(project: Project) -> MaxProjectConfigPayload:
    return MaxProjectConfigPayload.default_for(project.name)


def _config_payload(project: Project, record: MaxProjectConfig | None) -> MaxProjectConfigPayload:
    """Business comparisons do not need response metadata or expired ORM dates."""
    if record is None:
        return _default_config(project)
    return MaxProjectConfigPayload.model_validate(record.config)


def _public(project: Project, record: MaxProjectConfig | None) -> MaxProjectConfigPublic:
    if record is None:
        return MaxProjectConfigPublic(
            project_id=project.id,
            config_version=0,
            config=_config_payload(project, record),
        )
    return MaxProjectConfigPublic(
        project_id=project.id,
        config_version=record.config_version,
        config=_config_payload(project, record),
        synced_snapshot_id=record.synced_snapshot_id,
        updated_at=record.updated_at,
    )


async def _refresh_release_proof(session: SessionDep, project: Project) -> None:
    """Best-effort proof refresh; a failed proof remains deploy-blocking."""
    try:
        proof = await ensure_current_release_proof(session, project)
        log.info(
            "max.release_proof_refreshed",
            project_id=str(project.id),
            commit_sha=proof.commit_sha,
            passed=proof.passed,
            reason=proof.reason,
        )
    except Exception:
        log.warning(
            "max.release_proof_refresh_failed",
            project_id=str(project.id),
            exc_info=True,
        )


@router.post(
    "/{project_id}/max/content-image",
    response_model=MaxContentImagePublic,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_max_content_image)],
)
async def upload_max_content_image(
    project_id: UUID,
    request: Request,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> MaxContentImagePublic:
    """Store one catalog photo and hand back the URL to save in the item.

    The upload does not touch the project configuration: the owner still has to
    save the Content tab, so a picture chosen and then abandoned changes nothing
    about the app. Raw bytes, no multipart — the API intentionally runs without
    python-multipart.
    """
    await _owned_max_project(session, project_id, current_user.id)
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in max_content_images.CONTENT_IMAGE_TYPES:
        raise ApiError(
            "bad_request",
            "Подойдёт JPG, PNG, WebP или GIF",
            status.HTTP_400_BAD_REQUEST,
        )
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > max_content_images.MAX_CONTENT_IMAGE_BYTES:
            raise ApiError(
                "too_large",
                "Файл больше 8 МБ — уменьшите изображение",
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
    if not body:
        raise ApiError("bad_request", "Пустой файл", status.HTTP_400_BAD_REQUEST)
    try:
        url = await asyncio.to_thread(
            max_content_images.store_content_image, str(project_id), bytes(body), content_type
        )
    except max_content_images.ContentImageValidationError as exc:
        raise ApiError(
            "bad_request",
            "Файл повреждён, не соответствует формату или слишком велик после распаковки",
            status.HTTP_400_BAD_REQUEST,
        ) from exc
    except max_content_images.ContentImageError as exc:
        log.warning("max_content_image_upload_failed", project_id=str(project_id))
        raise ApiError(
            "upload_failed",
            "Хранилище изображений недоступно. Повторите попытку",
            status.HTTP_502_BAD_GATEWAY,
        ) from exc
    return MaxContentImagePublic(url=url)


@router.get("/{project_id}/max/config", response_model=MaxProjectConfigPublic)
async def get_max_config(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep
) -> MaxProjectConfigPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    record = await session.get(MaxProjectConfig, project_id)
    result = _public(project, record)
    selection = await project_cell_runtime.resolve_project_cell_public_selection(
        session,
        project,
        owner=current_user,
    )
    if selection.selected:
        result.application_mode = "runtime"
    return result


@router.get("/{project_id}/max/privacy-draft", response_model=MaxPrivacyDraft)
async def get_max_privacy_draft(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep, response: Response,
) -> MaxPrivacyDraft:
    project = await _owned_max_project(session, project_id, current_user.id)
    version = await current_accepted_version(session, project)
    if version is None:
        raise ApiError("project_empty", "Сначала дождитесь первой готовой сборки приложения", 409)
    state, snapshot = await resolve_version(session, version)
    if state not in {"ready", "unchanged"} or snapshot is None or snapshot.project_id != project.id:
        raise ApiError("conflict", "Версия приложения изменилась. Обновите страницу", 409)
    record = await session.get(MaxProjectConfig, project_id)
    if record is not None and record.owner_id != current_user.id:
        raise ApiError("not_found", "Проект не найден", 404)
    commit, config = snapshot.commit_sha, _config_payload(project, record)
    await session.rollback()  # Release the read transaction before fetching immutable source.
    try:
        draft = await asyncio.to_thread(saved_privacy_draft, project_id, commit, config)
    except (S3Error, RuntimeError, OSError, ValueError) as exc:
        raise ApiError(
            "unavailable", "Не удалось прочитать сохранённую версию приложения", 503,
        ) from exc
    response.headers["Cache-Control"] = "private, no-store"
    return draft


@router.get("/{project_id}/max/privacy-policy", response_class=HTMLResponse)
async def get_max_privacy_policy(
    project_id: UUID, session: SessionDep, current_user: OptionalUserDep,
) -> HTMLResponse:
    project = await session.get(Project, project_id)
    record = await session.get(MaxProjectConfig, project_id)
    missing = ApiError("not_found", "Документ не найден", 404)
    if project is None or project.template != "max_miniapp" or (
        record is None or record.owner_id != project.owner_id
    ):
        raise missing
    legal = _config_payload(project, record).legal
    if not legal.policy_text or legal.policy_url:
        raise missing
    if current_user is None or current_user.id != project.owner_id:
        await session.rollback()
        try:
            deployment = await orchestrator_client.get_deploy(project_id)
        except ApiError as exc:
            raise ApiError("unavailable", "Не удалось проверить публикацию", 503) from exc
        if not has_public_release(project_id, deployment):
            raise missing
    return approved_policy_page(legal.policy_text)


@router.post(
    "/{project_id}/max/preview-session",
    response_model=MaxPreviewSessionPublic,
)
async def create_max_preview_session(
    project_id: UUID,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
    working_run_id: UUID | None = None,
) -> MaxPreviewSessionPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    if working_run_id is None:
        cell_preview = await project_cell_runtime.create_project_cell_preview_session(
            session, project, owner=current_user,
        )
    else:
        from yleum_api.services.working_draft_preview import open_checkpoint_preview

        cell_preview = await open_checkpoint_preview(session, project, current_user, working_run_id)
    response.headers["Cache-Control"] = "no-store"
    if cell_preview is None:
        # The preview lives in the project's cell; the legacy dev-container
        # preview left with the site builder.
        raise ApiError(
            "runtime_unavailable",
            "У проекта нет своей ячейки — превью недоступно.",
            status.HTTP_409_CONFLICT,
        )
    return MaxPreviewSessionPublic(
        url=cell_preview.bootstrap_url,
        expires_at=_coerce_preview_expiry(cell_preview.expires_at),
    )


@router.get("/{project_id}/max/runs/{run_id}/preview-image", response_class=Response)
async def get_draft_preview_image(
    project_id: UUID, run_id: UUID, session: SessionDep, current_user: CurrentUserDep,
) -> Response:
    await _owned_max_project(session, project_id, current_user.id)
    run = await session.get(GenerationRun, run_id)
    missing = ApiError("not_found", "Снимок черновика недоступен", 404)
    if (run is None or run.project_id != project_id or run.user_id != current_user.id
            or run.status not in {"failed", "cancelled"}):
        raise missing
    digest = preview_digest(run)
    if digest is None:
        raise missing
    try:
        data = await asyncio.to_thread(read_draft_png, project_id, run_id, digest)
    except S3Error as exc:
        if exc.code in {"NoSuchKey", "NoSuchBucket"}:
            raise missing from exc
        raise ApiError("unavailable", "Снимок черновика временно недоступен", 503) from exc
    if data is None:
        raise missing
    headers = {
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }
    saved_view = run.agent_state[DRAFT_PREVIEW_IMAGE_KEY]
    if isinstance(saved_view, dict) and saved_view.get("limited") is True:
        headers["X-Yleum-Preview-Partial"] = "1"
        headers["Access-Control-Expose-Headers"] = "X-Yleum-Preview-Partial"
    return Response(data, media_type="image/png", headers=headers)


@router.patch(
    "/{project_id}/max/config/url-attached",
    response_model=MaxProjectConfigPublic,
)
async def patch_max_url_attached(
    project_id: UUID,
    payload: MaxUrlAttachedPayload,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> MaxProjectConfigPublic:
    """Persist the manual MAX-cabinet confirmation without changing app code."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:project_id))"),
        {"project_id": str(project_id)},
    )
    project = await _owned_max_project(session, project_id, current_user.id, lock=True)
    if payload.expected_bot_id is not None:
        integration = await session.scalar(
            select(MaxIntegration).where(MaxIntegration.project_id == project.id)
        )
        if (
            integration is None
            or integration.bot_id != payload.expected_bot_id
            or integration.status not in ("verified", "active")
        ):
            raise ApiError(
                "conflict",
                "Подключение MAX изменилось. Проверьте бота и подтвердите адрес заново.",
                status.HTTP_409_CONFLICT, details={"reason": "max_bot_binding_changed"},
            )
    record = await session.get(MaxProjectConfig, project_id)
    current = _config_payload(project, record)
    if current.max_url_attached == payload.attached:
        return _public(project, record)

    updated = current.model_copy(update={"max_url_attached": payload.attached})
    if record is None:
        record = MaxProjectConfig(
            project_id=project.id,
            owner_id=current_user.id,
            config=updated.model_dump(mode="json"),
            config_version=1,
        )
        session.add(record)
    else:
        record.config = updated.model_dump(mode="json")
        record.config_version += 1
    await session.commit()
    await session.refresh(record)
    return _public(project, record)


async def _validated_config(
    project: Project, session: SessionDep, payload: MaxProjectConfigPayload,
    x_max_config_version: int | None, legacy_orders_adoption: str | None = None,
) -> MaxProjectConfigPayload:
    record = await session.get(MaxProjectConfig, project.id)
    current_payload = _config_payload(project, record)
    payload = _prepare_config_change(
        current_payload, payload, current_version=record.config_version if record else 0,
        expected_version=x_max_config_version if isinstance(x_max_config_version, int) else None,
        legacy_orders_adoption=legacy_orders_adoption,
    )
    _check_content_version(
        current_payload.content, payload.content,
        current_version=record.config_version if record else 0,
        expected_version=x_max_config_version if isinstance(x_max_config_version, int) else None,
    )
    validate_delivery_size(payload, (record.config_version if record else 0) + 1, project.id)
    return payload


async def _release_edit_project(
    session: SessionDep, project_id: UUID, owner: CurrentUserDep,
) -> Project:
    """Only cell-backed metadata can be committed while runtime writes are fenced."""
    if owner.is_anon:
        raise ApiError("forbidden", "Войдите в аккаунт владельца проекта", 403)
    await lock_generation_admission_gate(session)
    if await session.get(DeploymentDrain, "generation", populate_existing=True) is None:
        # nginx and the durable barrier switch separately. Retry the original
        # versioned URL instead of running this handler outside maintenance.
        raise ApiError("generation_draining", "Обновление сервиса", 503)
    try:
        project = await _lock_owned_max_project(session, project_id, owner.id)
    except ApiError as exc:
        # A concurrent preview/save temporarily holds the same project lock.
        # No write has started, so the browser can safely resubmit its version.
        if exc.code == "orchestrator_unavailable":
            raise ApiError("generation_draining", "Обновление сервиса", 503) from exc
        raise
    selection = await _content_selection(project, session, owner)
    if not selection.selected:
        raise ApiError("generation_draining", "Обновление сервиса", 503)
    await _require_idle_project(session, project_id)
    return project


async def _require_idle_project(session: SessionDep, project_id: UUID) -> None:
    if await project_cell_runtime._active_generation(session, project_id) is not None:
        raise ApiError(
            "generation_active", "Дождитесь завершения сборки и сохраните данные ещё раз", 409,
        )


@router.put("/{project_id}/max/release-config", include_in_schema=False)
async def release_config(
    project_id: UUID, payload: MaxProjectConfigPayload, session: SessionDep,
    current_user: CurrentUserDep,
    version: int = Header(alias="X-Max-Config-Version", ge=0),
) -> MaxProjectConfigPublic:
    project = await _release_edit_project(session, project_id, current_user)
    payload = await _validated_config(project, session, payload, version)
    record = await _persist_business_config(project, payload, session)
    schedule_catalog_delivery(record)
    await session.flush()
    await session.refresh(record)
    result = _public(project, record)
    result.application_mode = "runtime"
    await session.commit()
    return result


@router.patch("/{project_id}/max/release-content", include_in_schema=False)
async def release_content(
    project_id: UUID, payload: MaxContentPatch, response: Response,
    session: SessionDep, current_user: CurrentUserDep,
) -> MaxContentPublic:
    project = await _release_edit_project(session, project_id, current_user)
    record = await session.get(MaxProjectConfig, project_id)
    desired = _catalog_change(project, record, payload)
    record = await _persist_business_config(project, desired, session, content_only=True)
    schedule_catalog_delivery(record)
    version = record.config_version
    result = MaxContentPublic(
        project_id=project_id, config_version=version, content=desired.content,
        saved=MaxContentSaved(config_version=version),
        public=MaxContentPublicDelivery(state="pending", desired_config_version=version),
        preview=MaxContentPreviewDelivery(state="deferred", desired_config_version=version),
    )
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.put("/{project_id}/max/config", response_model=MaxProjectConfigPublic)
async def put_max_config(
    project_id: UUID,
    payload: MaxProjectConfigPayload,
    session: SessionDep,
    current_user: CurrentUserDep,
    x_max_config_version: int | None = Header(default=None, alias="X-Max-Config-Version", ge=0),
) -> MaxProjectConfigPublic:
    return await _put_max_config(
        project_id, payload, session, current_user,
        x_max_config_version=x_max_config_version,
    )


async def _put_max_config(
    project_id: UUID,
    payload: MaxProjectConfigPayload,
    session: SessionDep,
    current_user: CurrentUserDep,
    *,
    x_max_config_version: int | None,
    legacy_orders_adoption: str | None = None,
) -> MaxProjectConfigPublic:
    # Same project serialization as generation, without waiting behind a cold
    # preview start until the request/DB timeout turns a busy state into a 500.
    project = await _lock_owned_max_project(session, project_id, current_user.id)
    payload = await _validated_config(
        project, session, payload, x_max_config_version, legacy_orders_adoption,
    )
    selection = await _content_selection(project, session, current_user)
    if selection.selected:
        return await _save_cell_business_config(project, payload, session, current_user, selection)
    active_generation = (
        await session.execute(
            select(GenerationRun.id).where(
                GenerationRun.project_id == project.id,
                GenerationRun.status.in_(ACTIVE_GENERATION_STATUSES),
            )
        )
    ).scalar_one_or_none()
    if active_generation is not None:
        raise ApiError(
            "generation_active",
            "Дождитесь завершения текущей сборки и сохраните настройки ещё раз",
            status.HTTP_409_CONFLICT,
        )
    try:
        deployment = await orchestrator_client.get_deploy(project.id)
    except Exception:
        deployment = {}
    if deployment.get("phase") in {"building", "pushing", "swapping", "cancelling"}:
        raise ApiError(
            "operation_conflict",
            "Дождитесь завершения публикации и сохраните настройки ещё раз",
            status.HTTP_409_CONFLICT,
            details={"reason": "publication_active"},
        )
    if project.current_snapshot_id is None:
        raise ApiError("project_empty", "У проекта нет исходного снимка", status.HTTP_409_CONFLICT)
    current = await session.get(Snapshot, project.current_snapshot_id)
    if current is None:
        raise ApiError(
            "project_empty",
            "Текущий снимок проекта не найден",
            status.HTTP_409_CONFLICT,
        )

    config_data = payload.model_dump(mode="json")
    record = await session.get(MaxProjectConfig, project_id)
    if (
        record is not None
        and record.config == config_data
        and record.synced_snapshot_id == project.current_snapshot_id
        and record.managed_kit_version == MAX_MANAGED_KIT_VERSION
    ):
        await _refresh_release_proof(session, project)
        return _public(project, record)

    files = render_max_managed_files(payload, project.id)
    commit_sha = await asyncio.to_thread(
        repo_svc.commit_files,
        project.id,
        render_max_managed_kit_update(payload, project.id),
        "Update MAX business configuration",
        current.commit_sha,
    )
    snapshot = Snapshot(
        project_id=project.id,
        commit_sha=commit_sha,
        prompt_text=None,
        model_id=None,
        parent_id=current.id,
    )
    session.add(snapshot)
    await session.flush()
    project.current_snapshot_id = snapshot.id
    if record is None:
        record = MaxProjectConfig(
            project_id=project.id,
            owner_id=current_user.id,
            config=config_data,
            config_version=1,
            managed_kit_version=MAX_MANAGED_KIT_VERSION,
        )
        session.add(record)
    else:
        record.config = config_data
        record.config_version += 1
        record.managed_kit_version = MAX_MANAGED_KIT_VERSION
    record.synced_snapshot_id = snapshot.id
    await session.commit()
    await session.refresh(record)

    # A stopped runtime will receive the canonical snapshot on the next start.
    # A live runtime can be updated immediately; a preview outage must not roll
    # back the safely persisted business configuration.
    try:
        runtime = await orchestrator_client.get_status(project.id)
        if runtime.get("state") == "running":
            await orchestrator_client.hot_reload(project.id, project.slug, files)
    except Exception:
        log.warning("max_config_live_sync_failed", project_id=str(project.id), exc_info=True)
    await _refresh_release_proof(session, project)
    return _public(project, record)


async def _save_cell_business_config(
    project: Project,
    payload: MaxProjectConfigPayload,
    session: SessionDep,
    current_user: CurrentUserDep,
    selection: project_cell_runtime.ProjectCellPublicSelection,
) -> MaxProjectConfigPublic:
    """Metadata has its own version, not a generation or source/build snapshot."""
    await _require_idle_project(session, project.id)
    config_data = payload.model_dump(mode="json")
    record = await _persist_business_config(project, payload, session)
    version = record.config_version
    record.synced_snapshot_id = None
    # A preview outage cannot erase entered data. An unconfirmed application
    # keeps synced_snapshot_id empty, and the next save reuses the same version.
    await session.commit()
    await session.refresh(record)
    if selection.workspace is not None and project.current_snapshot_id is not None:
        try:
            await orchestrator_client.configure_published_cell(
                project.id,
                {
                    "owner_id": str(current_user.id),
                    "business_config": public_business_config(payload, project.id),
                    "business_config_version": version,
                },
            )
            await project_cell_runtime._try_preview_project_lock(session, project.id)
            await session.refresh(record)
            if record.config_version != version or record.config != config_data:
                raise ApiError(
                    "conflict", "Данные изменены в другом окне. Обновите вкладку", 409,
                    details={"reason": "config_version_conflict"},
                )
            if await project_cell_runtime._active_generation(session, project.id) is not None:
                raise ApiError(
                    "generation_active", "Данные сохранены. Примените их после сборки", 409,
                    details={"saved": True},
                )
            applied = await orchestrator_client.project_cell_apply_business_config(
                selection.workspace.id,
                project_id=project.id,
                owner_id=current_user.id,
                version=version,
                config=public_business_config(payload, project.id),
            )
        except Exception as exc:
            if isinstance(exc, ApiError) and exc.status_code < 500:
                raise
            log.warning(
                "max_config_cell_sync_failed",
                project_id=str(project.id),
                version=version,
                error_type=type(exc).__name__,
            )
            raise ApiError(
                "orchestrator_unavailable",
                "Данные сохранены на сервере, но ещё не применены. "
                "Повторите сохранение — генерация не нужна.",
                503,
            ) from exc
        # A confirmed deferred write is durable in the controller and is replayed
        # on the next wake. Do not report the sleeping preview as already updated.
        record.synced_snapshot_id = project.current_snapshot_id if applied else None
        await session.commit()
        await session.refresh(record)
    result = _public(project, record)
    result.application_mode = "runtime"
    return result


def _prepare_config_change(
    current: MaxProjectConfigPayload, desired: MaxProjectConfigPayload, *,
    current_version: int, expected_version: int | None,
    legacy_orders_adoption: str | None = None,
) -> MaxProjectConfigPayload:
    # Older settings clients do not know this private field. Omission is never
    # an instruction to disable previously selected business modules.
    if "management_modules" not in desired.model_fields_set:
        desired = desired.model_copy(update={"management_modules": current.management_modules})
    if "legacy_orders_table" not in desired.model_fields_set:
        desired = desired.model_copy(update={"legacy_orders_table": current.legacy_orders_table})
    if "policy_text" not in desired.legal.model_fields_set and current.legal.policy_text:
        legal = desired.legal.model_copy(update={"policy_text": current.legal.policy_text})
        desired = desired.model_copy(update={"legal": legal})
    new_binding = (
        current.legacy_orders_table is None
        and legacy_orders_adoption is not None
        and desired.legacy_orders_table == legacy_orders_adoption
    )
    if (desired.legacy_orders_table != current.legacy_orders_table and not new_binding) or (
        current.legacy_orders_table is not None
        and "orders" not in (desired.management_modules or [])
    ):
        raise ApiError(
            "conflict", "Подключение старых заказов нельзя изменить в настройках", 409,
            details={"reason": "legacy_orders_binding_immutable"},
        )
    if current_version > 0 and current != desired and expected_version != current_version:
        raise ApiError(
            "conflict", "Данные изменились. Обновите настройки и повторите изменения", 409,
            details={"reason": "config_version_conflict"},
        )
    return desired


def _check_content_version(
    current: list[MaxContentItem], desired: list[MaxContentItem], *,
    current_version: int, expected_version: int | None,
) -> None:
    if current == desired:
        return
    if expected_version != current_version:
        raise ApiError(
            "conflict",
            "Данные изменились. Обновите каталог и повторите изменения", 409,
            details={"reason": "config_version_conflict"},
        )


async def _persist_business_config(
    project: Project, payload: MaxProjectConfigPayload, session: SessionDep,
    *, content_only: bool = False,
) -> MaxProjectConfig:
    record = await session.get(MaxProjectConfig, project.id)
    if record is not None and record.owner_id != project.owner_id:
        raise ApiError("conflict", "MAX configuration ownership mismatch", 409)
    if content_only and record is not None and (
        MaxProjectConfigPayload.model_validate(record.config).content == payload.content
    ):
        return record
    config_data = payload.model_dump(mode="json")
    if content_only and record is not None:
        config_data = {
            **record.config,
            "content": [item.model_dump(mode="json") for item in payload.content],
        }
    next_version = (record.config_version if record else 0) + 1
    validate_delivery_size(payload, next_version, project.id)
    if record is None:
        record = MaxProjectConfig(
            project_id=project.id, owner_id=project.owner_id, config=config_data,
            config_version=1, managed_kit_version=MAX_MANAGED_KIT_VERSION,
        )
        session.add(record)
    elif record.config != config_data:
        record.config = config_data
        record.config_version += 1
        record.synced_snapshot_id = None
    return record


async def _content_response(
    project: Project, record: MaxProjectConfig | None,
    selection: project_cell_runtime.ProjectCellPublicSelection,
    session: SessionDep,
) -> MaxContentPublic:
    if record is not None and record.owner_id != project.owner_id:
        raise ApiError("conflict", "MAX configuration ownership mismatch", 409)
    config = _config_payload(project, record)
    version = record.config_version if record else 0
    desired = {
        "owner_id": str(project.owner_id), "desired_config_version": version,
        "desired_config_digest": config_digest(public_business_config(config, project.id)),
    }
    reads = [orchestrator_client.published_cell_config_status(project.id, desired)]
    if selection.workspace is not None:
        reads.append(orchestrator_client.project_cell_business_config_status(
            selection.workspace.id, {**desired, "project_id": str(project.id)},
        ))
    results = await asyncio.gather(
        *(asyncio.wait_for(read, timeout=6) for read in reads), return_exceptions=True,
    )
    fallback = {"state": "unknown", "desired_config_version": version,
                "reason": "controller_unavailable"}
    try:
        public = MaxContentPublicDelivery.model_validate(results[0])
        if public.desired_config_version != version:
            raise ValueError("invalid configuration status version")
    except Exception:
        public = MaxContentPublicDelivery.model_validate(fallback)
    preview = MaxContentPreviewDelivery(
        state="not_created", desired_config_version=version,
    )
    if selection.workspace is not None:
        try:
            preview = MaxContentPreviewDelivery.model_validate(results[1])
            if preview.desired_config_version != version:
                raise ValueError("invalid configuration status version")
        except Exception:
            preview = MaxContentPreviewDelivery.model_validate(fallback)
    # Runtime observation takes time. Do not confirm an old platform version if a
    # second owner tab committed newer data during that readback.
    reason = None
    try:
        fresh = await session.get(MaxProjectConfig, project.id, populate_existing=True)
        if fresh is not None and fresh.owner_id != project.owner_id:
            raise ApiError("conflict", "MAX configuration ownership mismatch", 409)
        fresh_version = fresh.config_version if fresh else 0
        fresh_config = _config_payload(project, fresh)
        fresh_digest = config_digest(public_business_config(fresh_config, project.id))
        if (fresh_version != version
                or fresh_digest != desired["desired_config_digest"]):
            version, config = fresh_version, fresh_config
            reason = "configuration_changed"
    except ApiError:
        raise
    except Exception:
        reason = "platform_readback_unavailable"
    if reason:
        public = public.model_copy(update={
            "state": "unknown", "desired_config_version": version,
            "confirmed_config_version": None, "reason": reason,
        })
        preview = preview.model_copy(update={
            "state": "unknown", "desired_config_version": version,
            "confirmed_config_version": None, "reason": reason,
        })
    return MaxContentPublic(
        project_id=project.id, config_version=version, content=config.content,
        saved=MaxContentSaved(config_version=version), public=public, preview=preview,
    )


async def _content_selection(
    project: Project, session: SessionDep, current_user: CurrentUserDep,
) -> project_cell_runtime.ProjectCellPublicSelection:
    selection = await project_cell_runtime.resolve_project_cell_public_selection(
        session, project, owner=current_user, populate_existing=True,
    )
    workspace = selection.workspace
    if workspace is not None and (
        workspace.project_id != project.id or workspace.owner_id != current_user.id
        or workspace.owner_id != project.owner_id
    ):
        raise ApiError("conflict", "Project Cell workspace identity mismatch", 409)
    return selection


@router.get("/{project_id}/max/content", response_model=MaxContentPublic)
async def get_max_content(
    project_id: UUID, response: Response, session: SessionDep, current_user: CurrentUserDep,
) -> MaxContentPublic:
    if current_user.is_anon:
        raise ApiError("forbidden", "Войдите в аккаунт владельца проекта", 403)
    project = await _owned_max_project(session, project_id, current_user.id)
    selection = await _content_selection(project, session, current_user)
    record = await session.get(MaxProjectConfig, project.id, populate_existing=True)
    response.headers["Cache-Control"] = "no-store"
    return await _content_response(project, record, selection, session)


def _catalog_change(
    project: Project, record: MaxProjectConfig | None, payload: MaxContentPatch,
) -> MaxProjectConfigPayload:
    current_payload = _config_payload(project, record)
    current_version = record.config_version if record else 0
    _check_content_version(
        current_payload.content, payload.content, current_version=current_version,
        expected_version=payload.expected_config_version,
    )
    return current_payload.model_copy(update={"content": payload.content})


@router.patch("/{project_id}/max/content", response_model=MaxContentPublic)
async def patch_max_content(
    project_id: UUID, payload: MaxContentPatch, response: Response,
    session: SessionDep, current_user: CurrentUserDep,
) -> MaxContentPublic:
    if current_user.is_anon:
        raise ApiError("forbidden", "Войдите в аккаунт владельца проекта", 403)
    project = await _lock_owned_max_project(session, project_id, current_user.id)
    selection = await _content_selection(project, session, current_user)
    if await project_cell_runtime._active_generation(session, project.id) is not None:
        raise ApiError(
            "generation_active", "Дождитесь завершения сборки и сохраните каталог ещё раз", 409,
        )
    try:
        deployment = await orchestrator_client.get_deploy(project.id)
    except Exception:
        deployment = {}
    if deployment.get("phase") in {"building", "pushing", "swapping", "cancelling"}:
        raise ApiError(
            "operation_conflict", "Дождитесь завершения публикации", 409,
            details={"reason": "publication_active"},
        )
    record = await session.get(MaxProjectConfig, project.id)
    desired = _catalog_change(project, record, payload)
    if record is None and _default_config(project).content == payload.content:
        await session.commit()
        response.headers["Cache-Control"] = "no-store"
        return await _content_response(project, None, selection, session)
    record = await _persist_business_config(project, desired, session, content_only=True)
    workspace_id = selection.workspace.id if selection.workspace else None
    if selection.selected:
        schedule_catalog_delivery(record)
    await session.commit()
    await deliver_catalog_now(record, workspace_id, include_public=not selection.selected)
    response.headers["Cache-Control"] = "no-store"
    return await _content_response(project, record, selection, session)


@router.post("/{project_id}/max/sync-kit", response_model=MaxProjectConfigPublic)
async def sync_max_managed_kit(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> MaxProjectConfigPublic:
    """Sync configuration; Project Cell source upgrades use a generation lease.

    A runtime-mode response confirms metadata only. The generation seed refresh
    delivers the browser SDK before model execution and verified finalization.
    """
    project = await _owned_max_project(session, project_id, current_user.id)
    record = await session.get(MaxProjectConfig, project_id)
    payload = (
        MaxProjectConfigPayload.model_validate(record.config)
        if record is not None
        else _default_config(project)
    )
    selection = await project_cell_runtime.resolve_project_cell_public_selection(
        session,
        project,
        owner=current_user,
    )
    if selection.selected and record is None:
        result = _public(project, record)
        result.application_mode = "runtime"
        return result
    return await put_max_config(project_id, payload, session, current_user)


@router.get("/{project_id}/max/readiness", response_model=MaxReadinessPublic)
async def get_max_readiness(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep
) -> MaxReadinessPublic:
    project = await _owned_max_project(session, project_id, current_user.id)
    # Owner-edited configuration cannot prove a signed launch.
    binding = (
        await session.execute(
            select(MaxProjectConfig, MaxIntegration)
            .select_from(Project)
            .outerjoin(MaxProjectConfig, MaxProjectConfig.project_id == Project.id)
            .outerjoin(MaxIntegration, MaxIntegration.project_id == Project.id)
            .where(Project.id == project.id)
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    record, integration = binding if binding is not None else (None, None)
    config = MaxProjectConfigPayload.model_validate(record.config) if record else None
    try:
        deployment = await orchestrator_client.get_deploy(project.id)
    except Exception:
        deployment = {}
    current_snapshot = (
        await session.get(Snapshot, project.current_snapshot_id)
        if project.current_snapshot_id
        else None
    )
    selection = await project_cell_runtime.resolve_project_cell_public_selection(
        session, project, owner=current_user,
    )
    exact_version = selection.selected or project.source == "modules"
    build_ready = False
    if selection.selected and selection.workspace is not None:
        from yleum_api.services.cell_publication import load_publication_evidence

        try:
            await load_publication_evidence(session, project, selection.workspace)
            build_ready = True
        except ApiError:
            pass
    elif not exact_version:
        # Only legacy generator projects infer a build from a non-empty prompt.
        build_ready = await session.scalar(
            select(Snapshot.id).where(
                Snapshot.project_id == project.id,
                func.length(func.trim(Snapshot.prompt_text)) > 0,
            ).limit(1)
        ) is not None

    # A failed update can leave an older release active. An explicit null
    # supersedes the last attempt, including a historical success.
    has_active = "active_publication" in deployment
    live = (deployment.get("active_publication") or {}) if has_active else deployment
    live_url = str(live.get("prod_url") or "").rstrip("/")
    confirmed_bot = (
        integration.bot_id
        if integration and integration.status == "active" and integration.launch_verified_at
        and live_url and integration.app_url == live_url
        else None
    )
    published = False
    if current_snapshot and live.get("prod_url") and (has_active or live.get("phase") == "done"):
        if has_active or exact_version:
            published = (
                live.get("snapshot_id") == str(current_snapshot.id)
                and live.get("commit_sha") == current_snapshot.commit_sha
            )
        else:
            finished = live.get("finished_at")
            if isinstance(finished, str):
                try:
                    published = (
                        datetime.fromisoformat(finished.replace("Z", "+00:00"))
                        >= current_snapshot.created_at
                    )
                except (TypeError, ValueError):
                    pass
    migration = None
    if (
        deployment.get("phase") == "failed"
        and deployment.get("reason_code") == "migration_required"
    ):
        failed_snapshot = deployment.get("snapshot_id")
        current_id = str(current_snapshot.id) if current_snapshot else None
        # An explicitly older attempt cannot block a newer accepted snapshot.
        if not failed_snapshot or not current_id or failed_snapshot == current_id:
            revision = current_snapshot.commit_sha if current_snapshot else None
            valid_revision = isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{40}", revision)
            confirmed = bool(
                current_id
                and failed_snapshot == current_id
                and valid_revision
                and deployment.get("commit_sha") == revision
            )
            from yleum_api.services.publication_migrations import applied_to_snapshot, get_status

            operation = await get_status(project.id, project.owner_id) if confirmed else None
            if not applied_to_snapshot(
                operation, project.id, current_snapshot.id if current_snapshot else None,
            ):
                migration = MaxPublicationMigration(
                    status="verification_required" if confirmed else "identity_unconfirmed",
                    snapshot_id=current_snapshot.id if current_snapshot else None,
                    source_revision=revision if valid_revision else None,
                )
                build_ready = False
                published = False
    # No owner requisites are asked for anywhere: a Yleum account is an email and
    # a way to sign in; the business behind a bot is verified by MAX itself.
    items = [
        MaxReadinessItem(
            id="legal",
            label="Документы для пользователей",
            done=bool(config and config.legal.terms_accepted),
            action="Проверить и подтвердить документы",
        ),
        MaxReadinessItem(
            id="build",
            label="Рабочая версия приложения собрана",
            done=build_ready,
            action="Завершить сборку",
        ),
        MaxReadinessItem(
            id="bot",
            label="Безопасный доступ MAX подключён",
            done=bool(integration and integration.verified_at),
            action="Подключить безопасный вход",
        ),
        MaxReadinessItem(
            id="publish",
            label="Текущая версия доступна по HTTPS",
            done=published,
            action="Опубликовать",
        ),
        MaxReadinessItem(
            id="max_url",
            label="Приложение открывалось через MAX",
            done=bool(confirmed_bot),
            action="Открыть приложение в MAX",
        ),
    ]
    done = sum(item.done for item in items)
    return MaxReadinessPublic(
        ready_to_launch=done == len(items),
        progress=round(done / len(items) * 100),
        items=items,
        max_url_bot_id=confirmed_bot,
        publication_migration=migration,
    )


_USAGE_STAGE_LABELS = {
    "template": "Проверенный MAX-шаблон",
    "native_agent": "Точечная AI-доработка",
    "build_plan": "План приложения",
    "verification": "Проверка сборки",
    "media": "Изображения и видео",
    "other": "Прочие AI-операции",
}
_USAGE_STAGE_ORDER = tuple(_USAGE_STAGE_LABELS)


@router.get("/{project_id}/max/usage", response_model=MaxUsagePublic)
async def get_max_usage(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep
) -> MaxUsagePublic:
    """Stored customer usage and its price evidence, grouped by generation stage."""
    await _owned_max_project(session, project_id, current_user.id)
    latest_run = (
        await session.execute(
            select(GenerationRun)
            .where(GenerationRun.project_id == project_id)
            .order_by(GenerationRun.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    is_latest = (
        func.coalesce(Usage.run_id == latest_run.id, False) if latest_run else literal(False)
    )
    stage_key = case(
        (Usage.stage.in_(tuple(_USAGE_STAGE_LABELS)), Usage.stage), else_="other"
    )
    cost_kind = cost_classification()
    rows = (await session.execute(
        select(is_latest, stage_key, cost_kind, func.count(Usage.id),
               func.sum(Usage.cost_rub), func.sum(Usage.tokens_in), func.sum(Usage.tokens_out),
               func.sum(Usage.cache_read_tokens), func.sum(Usage.cache_write_tokens),
               func.sum(Usage.retry_count))
        .where(Usage.project_id == project_id)
        .group_by(is_latest, stage_key, cost_kind)
    )).all()
    total_breakdown, run_breakdown = UsageCostBreakdownPublic(), UsageCostBreakdownPublic()
    total_cost, run_cost = Decimal(0), Decimal(0)

    def empty_stage(stage: str) -> MaxUsageStagePublic:
        return MaxUsageStagePublic(
            id=stage, label=_USAGE_STAGE_LABELS[stage], cost_rub=0, calls=0,
            tokens_in=0, tokens_out=0, cache_read_tokens=0, cache_write_tokens=0, retries=0,
        )

    # The deterministic base is intentionally visible even though it has no LLM
    # ledger row: users can see that this stage adds zero provider usage.
    grouped = {"template": empty_stage("template")}
    stage_costs: dict[str, Decimal] = {}
    for current, stage, kind, calls, cost, tokens_in, tokens_out, reads, writes, retries in rows:
        saved_cost = Decimal(str(cost))
        total_cost += saved_cost
        add_cost(total_breakdown, kind, calls, saved_cost)
        if current:
            run_cost += saved_cost
            add_cost(run_breakdown, kind, calls, saved_cost)
        if latest_run is not None and not current:
            continue
        target = grouped.setdefault(stage, empty_stage(stage))
        stage_costs[stage] = stage_costs.get(stage, Decimal(0)) + saved_cost
        target.cost_rub = float(stage_costs[stage])
        target.calls += calls
        target.tokens_in += tokens_in
        target.tokens_out += tokens_out
        target.cache_read_tokens += reads
        target.cache_write_tokens += writes
        target.retries += retries
        add_cost(target.cost_breakdown, kind, calls, saved_cost)
    return MaxUsagePublic(
        total_cost_rub=round(float(total_cost), 4),
        run_cost_rub=round(float(run_cost), 4),
        run_id=latest_run.id if latest_run else None,
        run_status=latest_run.status if latest_run else None,
        stages=[grouped[stage] for stage in _USAGE_STAGE_ORDER if stage in grouped],
        total_cost_breakdown=total_breakdown,
        run_cost_breakdown=run_breakdown,
    )
