"""Stage deterministic module changes through exact code restoration."""

import asyncio
import hashlib
import json
import re
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.errors import ApiError
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project import Project
from yleum_api.models.project_cell import ProjectCellWorkspace
from yleum_api.models.restoration import Restoration
from yleum_api.models.snapshot import Snapshot
from yleum_api.schemas.max_module_apps import (
    ModuleComposition,
    ModuleInstallPlan,
    ModuleInterfaceDesign,
)
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.schemas.restoration import RestoreApplyRequest, RestoreOperation, RestoreRequest
from yleum_api.services import repo, restorations
from yleum_api.services.generation_deployment_drain import require_generation_admission
from yleum_api.services.max_management_contract import parse_management_contract
from yleum_api.services.max_module_composition import compile_module_project
from yleum_api.services.max_module_interface import (
    DESIGN_PATH,
    LAYOUT_FILES,
    design_overlay,
    read_design,
    renderer_dependencies,
)
from yleum_api.services.max_module_package import (
    APP_VIEW_FILES,
    MODULE_DOCUMENT_ROUTE,
    MODULE_OWNER_CONTRACT,
    MODULE_OWNER_ROUTE,
    assemble_module_sources,
    owner_rpc_handlers,
    render_module_owner_route,
)
from yleum_api.services.max_project_kit import (
    MAX_RETIRED_MANAGED_FILES,
    _template_file,
    render_portable_max_managed_files,
)
from yleum_api.services.project_versions import record_manual_version
from yleum_api.services.promotion_permit import workspace_revision_digest
from yleum_api.services.publication_migrations import assert_no_active_migration
from yleum_api.services.restoration_runtime import RestorationRuntime

UPDATE_LABEL = "Обновление интерфейса модульного приложения"
_UPDATE_PREFIX = "module-interface-v1:"
_DESIGN_PREFIX = restorations.MODULE_UPDATE_PREFIX + "interface:"
_MODULE_ROOT = "src/lib/modular/"
_COMPOSITION = _MODULE_ROOT + "composition.json"
_INTEGRATION_FILES = frozenset({"src/app/api/modules/catalog/import/route.ts", MODULE_OWNER_ROUTE})
_ADMIN_LINK_MIGRATION = "drizzle/0202_module_admin_links.sql"
# Direct and transitive platform SDK imports of the published owner HTTP boundary.
_OWNER_SDK = tuple(f"src/lib/omnia/management-{name}.ts" for name in (
    "config", "auth", "resources", "store",
))


def _read_composition(files: dict[str, str]) -> ModuleComposition:
    return ModuleInstallPlan.model_validate_json(files[_COMPOSITION]).composition


def extend_composition(
    installed: ModuleComposition, desired: ModuleComposition,
) -> None:
    if (
        installed.preset != desired.preset
        or not set(installed.modules) <= set(desired.modules)
        or not set(installed.integrations) <= set(desired.integrations)
    ):
        raise ValueError("Можно добавить модули и сервисы к текущему составу.")


# Upgrade only known platform shells. Preserve custom providers, metadata and scripts.
_PROVIDER = "src/components/MaxAppProvider.tsx"
_PRE_FOCUS_FIX_SHA256 = "08fc50604fe967e8fad6b13c45979daffc5320fbbabbbc50154ffaecb06c64a5"
_LAYOUT = "src/app/layout.tsx"
_LEGACY_LAYOUT_SHA256 = "a138893ed4a6400ec073a565496b41ea964acfad37d5c25a22005d83a4c3f142"


def _module_migrations(files: dict[str, str]) -> dict[str, str]:
    # The number orders migrations. Only the module namespace identifies their owner.
    migrations = {}
    for path, sql in files.items():
        if re.fullmatch(r"drizzle/[0-9]+_module_[a-z0-9_]+\.sql", path):
            migrations[path] = sql
        elif path.startswith("drizzle/01"):
            # Older versions reserved this entire range. Never silently adopt unknown SQL.
            raise ValueError("Неизвестный файл миграции в старом пакете.")
    return migrations


def _previous_owner_route(starter: str, handlers: list[tuple[str, str]]) -> str:
    # Released modular packages dispatched optional handlers before the stock parser.
    # Compare complete original bytes; an unrecognized owner/auth route stays untouched.
    anchor = "    const value = object(parseManagementBody(raw), ["
    dispatch = "".join(
        "    {\n"
        f'      const {{ {handler} }} = await import("@/lib/modular/{path}");\n'
        f"      const reply = await {handler}(parseManagementBody(raw));\n"
        "      if (reply) return reply;\n"
        "    }\n"
        for path, handler in handlers
    )
    return starter.replace(anchor, dispatch + anchor)


def _owner_upgrade_dependencies(installed: dict[str, str], packaged: dict[str, str]) -> set[str]:
    if _ADMIN_LINK_MIGRATION not in packaged:
        return set()
    existing = installed.get(MODULE_OWNER_ROUTE)
    if existing is not None and existing != packaged[MODULE_OWNER_ROUTE]:
        starter = _template_file(MODULE_OWNER_ROUTE)
        handlers = owner_rpc_handlers(compile_module_project(_read_composition(installed)))
        supported = (
            _previous_owner_route(starter, handlers), render_module_owner_route(starter, handlers),
        )
        if existing.replace("\r\n", "\n") not in supported:
            raise ValueError("Маршрут управления изменён вручную. Исходный код сохранён.")

    if MODULE_OWNER_CONTRACT in installed:
        # Keep the existing contract and never silently grant new resource access.
        parse_management_contract(json.loads(installed[MODULE_OWNER_CONTRACT]))
    for path in _OWNER_SDK:
        if path in installed and installed[path].replace("\r\n", "\n") != packaged[path]:
            raise ValueError("Код проверки доступа изменён вручную. Исходный код сохранён.")
    return {path for path in _OWNER_SDK if path not in installed}


def _updated_sources(
    installed: dict[str, str], packaged: dict[str, str], *, composition: bool,
) -> dict[str, str]:
    paths = set(APP_VIEW_FILES)
    for path, digest in ((_LAYOUT, _LEGACY_LAYOUT_SHA256), (_PROVIDER, _PRE_FOCUS_FIX_SHA256)):
        source = installed.get(path, "").replace("\r\n", "\n")
        if hashlib.sha256(source.encode()).hexdigest() == digest:
            paths.add(path)
    if composition:
        paths.update(_INTEGRATION_FILES)
        paths.update(_owner_upgrade_dependencies(installed, packaged))
        paths.update(_module_migrations(packaged))
        paths.add(MODULE_DOCUMENT_ROUTE)
        if MODULE_OWNER_CONTRACT not in installed:
            paths.add(MODULE_OWNER_CONTRACT)

    changes = {
        path: content for path, content in packaged.items()
        if (path in paths or path.startswith(_MODULE_ROOT))
        and (composition or path != _COMPOSITION)
        and (path != DESIGN_PATH or path not in installed)
        and installed.get(path) != content
    }
    if any(path in changes for path in LAYOUT_FILES):
        changes.update(renderer_dependencies(installed))
    return changes


def composition_overlay(
    installed: dict[str, str], packaged: dict[str, str],
) -> dict[str, str]:
    extend_composition(_read_composition(installed), _read_composition(packaged))
    if installed.get(".omnia/cell.json") != packaged.get(".omnia/cell.json"):
        raise ValueError("Изменилась среда приложения.")
    if any(packaged.get(path) != sql for path, sql in _module_migrations(installed).items()):
        raise ValueError("Обновление изменило бы сохранённые миграции.")
    if any(path.startswith(_MODULE_ROOT) and path not in packaged for path in installed):
        raise ValueError("Предыдущий пакет содержит неизвестные файлы модулей.")
    return _updated_sources(installed, packaged, composition=True)


def _observed_revision(operation: Restoration) -> str | None:
    observation = (operation.runtime_result or {}).get("observed")
    if isinstance(observation, dict) and observation.get("applied") is True:
        result = observation.get("source_revision")
        return result if isinstance(result, str) else None
    return None


async def _verify_current_package(
    session: AsyncSession, record: MaxModuleProject, base: Snapshot, files: dict[str, str],
) -> None:
    revision = workspace_revision_digest(files)
    if record.snapshot_id == base.id and record.source_revision == revision:
        return
    proof = await session.scalar(select(Restoration).where(
        Restoration.project_id == base.project_id,
        Restoration.owner_id == record.owner_id,
        Restoration.workspace_id == record.workspace_id,
        Restoration.state == "completed",
        Restoration.applied_snapshot_id == base.id,
        Restoration.planned_commit_sha == base.commit_sha,
    ))
    if (
        proof is None or _observed_revision(proof) != revision
        or (proof.source_binding or {}).get("database_strategy") != "preserve_current"
        or not (proof.idempotency_key.startswith(_UPDATE_PREFIX)
                or proof.request_payload.get("module_update") is True)
    ):
        raise ApiError("conflict", "Исходный пакет не совпадает с проверенной версией", 409)


async def finish_module_update(
    session: AsyncSession, project: Project, operation: Restoration, snapshot: Snapshot,
) -> None:
    record = await session.get(MaxModuleProject, project.id, with_for_update=True)
    if (
        record is None or record.owner_id != operation.owner_id
        or record.workspace_id != operation.workspace_id
    ):
        raise ValueError("module update is not attached to its owner workspace")
    files = await asyncio.to_thread(repo.read_files, project.id, snapshot.commit_sha)
    if _observed_revision(operation) != workspace_revision_digest(files):
        raise ValueError("module update controller source does not match the activated snapshot")
    desired = _read_composition(files)
    extend_composition(ModuleComposition.model_validate(record.composition), desired)
    # Keep the immutable installation receipt available for older versions.
    # The observed restoration receipt binds the active snapshot and source.
    record.composition = desired.model_dump(mode="json")


def interface_overlay(
    installed: dict[str, str], packaged: dict[str, str]
) -> dict[str, str]:
    """Preserve custom shells, storage definitions and dependencies."""
    for path in (_COMPOSITION, ".omnia/cell.json"):
        if path not in installed or json.loads(installed[path]) != json.loads(packaged[path]):
            raise ValueError(f"module update changes the project contract: {path}")
    installed_migrations = _module_migrations(installed)
    if not installed_migrations or installed_migrations != _module_migrations(packaged):
        raise ValueError("module update changes the project schema")
    if any(path.startswith(_MODULE_ROOT) and path not in packaged for path in installed):
        raise ValueError("module update would leave unknown module source files")
    return _updated_sources(installed, packaged, composition=False)


async def prepare_module_update(
    session: AsyncSession,
    project_id: UUID,
    owner_id: UUID,
    expected_snapshot_id: UUID,
    runtime: RestorationRuntime,
    *,
    desired: ModuleComposition | None = None,
    design: ModuleInterfaceDesign | None = None,
    request_id: UUID | None = None,
) -> RestoreOperation:
    await require_generation_admission(session)
    requested_update = desired is not None or design is not None
    if requested_update != (request_id is not None) or (desired is not None and design is not None):
        raise ValueError("Invalid module update intent")
    prefix = _DESIGN_PREFIX if design is not None else restorations.MODULE_UPDATE_PREFIX
    key = f"{prefix}{request_id}" if request_id is not None else None
    existing = await _find_update(session, project_id, owner_id, key) if key else None
    if existing is not None:
        source = await session.get(Snapshot, existing.source_snapshot_id)
        if (
            expected_snapshot_id != existing.base_draft_snapshot_id
            or source is None or source.project_id != project_id
        ):
            raise ApiError("conflict", "Запрос обновления уже использован", 409)
        files = await asyncio.to_thread(repo.read_files, project_id, source.commit_sha)
        if (
            (
                desired is not None
                and compile_module_project(desired).composition != _read_composition(files)
            )
            or (design is not None and design != read_design(files))
        ):
            raise ApiError("conflict", "Запрос обновления уже использован", 409)
        return await restorations.get_restoration(session, project_id, owner_id, existing.id)
    project = await restorations.lock_restoration_admission(session, project_id, owner_id)
    await assert_no_active_migration(session, project.id)
    record = await session.get(MaxModuleProject, project.id)
    config = await session.get(MaxProjectConfig, project.id)
    base = await session.get(Snapshot, expected_snapshot_id)
    workspace = await session.get(ProjectCellWorkspace, record.workspace_id) if record else None
    if (
        project.source != "modules" or project.template != "max_miniapp"
        or record is None or config is None or workspace is None or base is None
        or not (record.owner_id == config.owner_id == workspace.owner_id == owner_id)
        or base.project_id != project.id or workspace.project_id != project.id
        or project.current_snapshot_id != base.id
        or workspace.state not in {"ready", "stopped"} or workspace.deleted_at is not None
    ):
        raise ApiError("conflict", "Исходная установка модулей изменилась", 409)

    installed = await asyncio.to_thread(repo.read_files, project.id, base.commit_sha)
    await _verify_current_package(session, record, base, installed)
    composition = ModuleComposition.model_validate(record.composition)
    if not requested_update and composition.integrations:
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
    composition_changed = False
    try:
        if requested_update and _read_composition(installed) != composition:
            raise ValueError("Состав приложения изменился. Обновите настройки.")
        if design is not None:
            changes = design_overlay(installed, design, composition)
        else:
            package = assemble_module_sources(project.id, settings, desired or composition)
            if desired is not None:
                composition_changed = package.plan.composition != composition
                changes = composition_overlay(installed, package.files)
            else:
                changes = interface_overlay(installed, package.files)
    except (ValueError, KeyError) as exc:
        raise ApiError("conflict", str(exc), 409) from exc
    if not changes:
        message = (
            "Установленные модули уже обновлены"
            if desired is not None else "Интерфейс уже соответствует текущему пакету"
        )
        raise ApiError("conflict", message, 409)

    key = key or _UPDATE_PREFIX + workspace_revision_digest(changes)
    label = UPDATE_LABEL
    if desired is not None:
        label = (
            "Обновление состава модульного приложения"
            if composition_changed
            else "Обновление пакетов модульного приложения"
        )
    target_id = uuid5(base.id, key)
    target = await session.get(Snapshot, target_id)
    if target is None:
        prepared = await asyncio.to_thread(
            repo.prepare_restore_commit, project.id, base.commit_sha, base.commit_sha,
            target_id, overrides=changes,
        )
        target = Snapshot(
            id=target_id, project_id=project.id, parent_id=base.id,
            commit_sha=prepared["commit_sha"], prompt_text=label,
        )
        session.add(target)
        await session.flush()
    elif target.project_id != project.id or target.parent_id != base.id:
        raise ApiError("conflict", "Черновик версии не совпадает с исходным проектом", 409)
    elif requested_update and (
        await asyncio.to_thread(repo.read_files, project.id, target.commit_sha)
    ) != installed | changes:
        raise ApiError("conflict", "Запрос обновления уже использован", 409)
    version = await record_manual_version(session, project, target, label=label)
    request = RestoreRequest(
        target_version_id=version.id, expected_draft_snapshot_id=base.id, idempotency_key=key,
    )
    # Preparation dispatch rechecks admission and the base snapshot. Keep the
    # immutable candidate reachable independently of its operation.
    await session.commit()
    return await restorations.create_restoration(
        session, project_id, owner_id, request, runtime, module_update=requested_update,
    )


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
    if (operation.request_payload or {}).get("module_update") is not True:
        # Older module refreshes do not carry the controller's module-update marker.
        await assert_no_active_migration(session, project_id)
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
        or not operation.idempotency_key.startswith(
            (_UPDATE_PREFIX, restorations.MODULE_UPDATE_PREFIX)
        )
    ):
        raise ApiError("not_found", "Обновление модульного приложения не найдено", 404)
    return operation


async def _find_update(
    session: AsyncSession, project_id: UUID, owner_id: UUID, key: str,
) -> Restoration | None:
    updates = await session.scalars(select(Restoration).where(
        Restoration.project_id == project_id, Restoration.owner_id == owner_id,
        Restoration.idempotency_key == key,
    ))
    return updates.one_or_none()


async def latest_module_update(
    session: AsyncSession, project_id: UUID, owner_id: UUID, *, interface: bool = False,
) -> RestoreOperation | None:
    layout = Restoration.idempotency_key.startswith(_DESIGN_PREFIX)
    identifier = await session.scalar(select(Restoration.id).where(
        Restoration.project_id == project_id, Restoration.owner_id == owner_id,
        Restoration.idempotency_key.startswith(restorations.MODULE_UPDATE_PREFIX),
        layout if interface else ~layout,
    ).order_by(Restoration.created_at.desc(), Restoration.id.desc()).limit(1))
    if identifier is None:
        return None
    return await restorations.get_restoration(session, project_id, owner_id, identifier)
