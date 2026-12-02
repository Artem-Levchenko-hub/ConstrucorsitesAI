"""Stage a deterministic module interface update for exact code restoration."""

import asyncio
import json
from uuid import UUID, uuid5

from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project_cell import ProjectCellWorkspace
from yleum_api.models.restoration import Restoration
from yleum_api.models.snapshot import Snapshot
from yleum_api.schemas.max_module_apps import ModuleComposition
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.schemas.restoration import RestoreApplyRequest, RestoreOperation, RestoreRequest
from yleum_api.services import repo, restorations
from yleum_api.services.generation_deployment_drain import require_generation_admission
from yleum_api.services.max_module_package import assemble_module_sources
from yleum_api.services.max_project_kit import (
    MAX_RETIRED_MANAGED_FILES,
    render_portable_max_managed_files,
)
from yleum_api.services.project_versions import record_manual_version
from yleum_api.services.promotion_permit import workspace_revision_digest
from yleum_api.services.publication_migrations import assert_no_active_migration
from yleum_api.services.restoration_runtime import RestorationRuntime

UPDATE_LABEL = "Обновление интерфейса модульного приложения"
_UPDATE_PREFIX = "module-interface-v1:"
_APP_VIEW_FILES = frozenset({"src/app/page.tsx", "src/app/module-app.module.css"})
_MODULE_ROOT = "src/lib/modular/"
_COMPOSITION = _MODULE_ROOT + "composition.json"


def interface_overlay(
    installed: dict[str, str], packaged: dict[str, str]
) -> dict[str, str]:
    """Keep the original project shell, storage definitions and dependencies."""
    for path in (_COMPOSITION, ".omnia/cell.json"):
        if path not in installed or json.loads(installed[path]) != json.loads(packaged[path]):
            raise ValueError(f"module update changes the project contract: {path}")
    def module_migrations(files: dict[str, str]) -> dict[str, str]:
        return {
            path: value for path, value in files.items()
            if path.startswith("drizzle/01") and path.endswith(".sql")
        }

    installed_migrations = module_migrations(installed)
    if not installed_migrations or installed_migrations != module_migrations(packaged):
        raise ValueError("module update changes the project schema")
    if any(path.startswith(_MODULE_ROOT) and path not in packaged for path in installed):
        raise ValueError("module update would leave unknown module source files")
    return {
        path: content
        for path, content in packaged.items()
        if (path in _APP_VIEW_FILES or path.startswith(_MODULE_ROOT))
        and path != _COMPOSITION
        and installed.get(path) != content
    }


async def prepare_module_update(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    expected_snapshot_id: UUID,
    runtime: RestorationRuntime,
) -> RestoreOperation:
    await require_generation_admission(session)
    await assert_no_active_migration(session, project_id)
    project = await restorations.lock_restoration_admission(session, project_id, owner_id)
    record = await session.get(MaxModuleProject, project.id)
    config = await session.get(MaxProjectConfig, project.id)
    base = await session.get(Snapshot, expected_snapshot_id)
    workspace = await session.get(ProjectCellWorkspace, record.workspace_id) if record else None
    if (
        project.source != "modules" or project.template != "max_miniapp"
        or record is None or config is None or workspace is None or base is None
        or not (record.owner_id == config.owner_id == workspace.owner_id == owner_id)
        or base.project_id != project.id or workspace.project_id != project.id
        or project.current_snapshot_id != base.id or record.snapshot_id != base.id
        or workspace.state not in {"ready", "stopped"} or workspace.deleted_at is not None
    ):
        raise ApiError("conflict", "Исходная установка модулей изменилась", 409)

    installed = await asyncio.to_thread(repo.read_files, project.id, base.commit_sha)
    if workspace_revision_digest(installed) != record.source_revision:
        raise ApiError("conflict", "Исходный пакет не совпадает с установкой", 409)
    composition = ModuleComposition.model_validate(record.composition)
    if composition.integrations:
        raise ApiError(
            "conflict", "Обновление пакетов с интеграциями требует отдельной проверки", 409,
        )
    settings = MaxProjectConfigPayload.model_validate(config.config)
    managed = render_portable_max_managed_files(settings, project.id)
    if any(path.startswith("drizzle/") and installed.get(path) != value
           for path, value in managed.items()) or any(
        path.startswith("drizzle/") and path in installed for path in MAX_RETIRED_MANAGED_FILES
    ):
        raise ApiError("conflict", "Восстановление изменило бы сохранённые миграции", 409)
    package = assemble_module_sources(
        project.id,
        settings,
        composition,
    )
    try:
        changes = interface_overlay(installed, package.files)
    except ValueError as exc:
        raise ApiError("conflict", str(exc), 409) from exc
    if not changes:
        raise ApiError("conflict", "Интерфейс уже соответствует текущему пакету", 409)

    key = _UPDATE_PREFIX + workspace_revision_digest(changes)
    target_id = uuid5(base.id, key)
    target = await session.get(Snapshot, target_id)
    if target is None:
        prepared = await asyncio.to_thread(
            repo.prepare_restore_commit, project.id, base.commit_sha, base.commit_sha,
            target_id, overrides=changes,
        )
        target = Snapshot(
            id=target_id, project_id=project.id, parent_id=base.id,
            commit_sha=prepared["commit_sha"], prompt_text=UPDATE_LABEL,
        )
        session.add(target)
        await session.flush()
    elif target.project_id != project.id or target.parent_id != base.id:
        raise ApiError("conflict", "Черновик версии не совпадает с исходным проектом", 409)
    version = await record_manual_version(session, project, target, label=UPDATE_LABEL)
    request = RestoreRequest(
        target_version_id=version.id, expected_draft_snapshot_id=base.id, idempotency_key=key,
    )
    # Preparation dispatch rechecks admission and the base snapshot. Keep the
    # immutable candidate reachable independently of its operation.
    await session.commit()
    return await restorations.create_restoration(session, project_id, owner_id, request, runtime)


async def apply_module_update(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    operation_id: UUID,
    expected_snapshot_id: UUID,
    report_revision: int,
    runtime: RestorationRuntime,
) -> RestoreOperation:
    await require_generation_admission(session)
    await assert_no_active_migration(session, project_id)
    operation = await owned_update(session, project_id, owner_id, operation_id)
    if (
        operation.base_draft_snapshot_id != expected_snapshot_id
        or not operation.source_binding
        or operation.source_binding.get("database_strategy") != "preserve_current"
        or operation.execution_policy != "manual"
        or operation.adaptation_run_id is not None
        or operation.selected_branch not in {None, "exact"}
    ):
        raise ApiError("conflict", "Не подтверждено обновление с сохранением рабочей базы", 409)
    return await restorations.apply_restoration(
        session, project_id, owner_id, operation_id,
        RestoreApplyRequest(
            report_revision=report_revision,
            expected_draft_snapshot_id=expected_snapshot_id,
            idempotency_key=f"{_UPDATE_PREFIX}{operation_id}",
        ),
        runtime,
    )


async def owned_update(
    session: AsyncSession, project_id: UUID, owner_id: UUID, operation_id: UUID,
) -> Restoration:
    operation = await session.get(Restoration, operation_id)
    if (
        operation is None or operation.project_id != project_id or operation.owner_id != owner_id
        or not operation.idempotency_key.startswith(_UPDATE_PREFIX)
    ):
        raise ApiError("not_found", "Обновление модульного приложения не найдено", 404)
    return operation
