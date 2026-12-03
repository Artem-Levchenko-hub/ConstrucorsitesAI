"""Owner API for projects assembled from deterministic module source packages."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import ValidationError
from sqlalchemy import select, text

from yleum_api.core.crypto import encrypt_strong
from yleum_api.core.deps import CurrentUserDep, SessionDep
from yleum_api.core.errors import ApiError
from yleum_api.core.ratelimit import rate_limit_chat_question
from yleum_api.core.redis import get_redis
from yleum_api.models.max_module_project import MaxModuleProject
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project import Project
from yleum_api.models.project_cell import ProjectCellWorkspace
from yleum_api.models.snapshot import Snapshot
from yleum_api.routers.integration_runtime import _request_gateway_ai
from yleum_api.routers.max_studio import _save_cell_business_config
from yleum_api.routers.projects import attach_first_snapshot, prepare_new_project
from yleum_api.schemas.integration_runtime import RuntimeAIPublic, RuntimeAIRequest
from yleum_api.schemas.max_module_apps import (
    MODULE_THEME_PREFIX,
    ApplyModuleUpdate,
    AssistantProfile,
    AssistantSettings,
    AssistantSettingsUpdate,
    CreateModuleProject,
    ModuleCatalogPage,
    ModuleComposition,
    ModuleInstallBinding,
    ModuleInstallState,
    ModuleInterfaceDesign,
    ModuleInterfaceState,
    ModuleProjectPublic,
    ModuleTheme,
    ModuleThemeState,
    PrepareModuleInterface,
    PrepareModuleUpdate,
    SuggestModuleInterface,
    SuggestModuleTheme,
)
from yleum_api.schemas.max_studio import MaxPreviewSessionPublic, MaxProjectConfigPayload
from yleum_api.schemas.project import ProjectCreate
from yleum_api.schemas.restoration import RestoreOperation
from yleum_api.services import max_module_update, project_cell_runtime, repo, restorations
from yleum_api.services import orchestrator_client as orch
from yleum_api.services.generation_deployment_drain import require_generation_admission
from yleum_api.services.max_module_composition import THEMES, compile_module_project
from yleum_api.services.max_module_interface import (
    apply_design_patch,
    available_sections,
    has_design_renderer,
    parse_design_suggestion,
    read_design,
    validate_design,
)
from yleum_api.services.max_module_package import assemble_module_sources
from yleum_api.services.phone_verification import (
    phone_verification_required,
    require_verified_phone,
)
from yleum_api.services.project_cells import get_or_create_workspace
from yleum_api.services.promotion_permit import workspace_revision_digest
from yleum_api.services.restoration_runtime import HttpRestorationRuntime
from yleum_api.services.runtime_ai_idempotency import reserve_runtime_ai

router = APIRouter(prefix="/api/max/module-projects", tags=["max-module-projects"])
async def _suggest_appearance[Suggestion: (ModuleTheme, ModuleInterfaceDesign)](
    session: SessionDep,
    project_id: UUID,
    owner: UUID,
    request: RuntimeAIRequest,
    prompt: str,
    parse: Callable[[str], Suggestion],
    invalid_message: str,
    *,
    parse_cached: Callable[[str], Suggestion] | None = None,
) -> Suggestion:
    await session.rollback()
    reservation = await reserve_runtime_ai(
        get_redis, project_id=project_id, max_user_id=owner.int, payload=request,
    )
    try:
        if isinstance(reservation, RuntimeAIPublic):
            return (parse_cached or parse)(reservation.answer)
        answer = await _request_gateway_ai(
            owner_id=owner, project_id=project_id, system_prompt=prompt,
            user_message=request.message,
        )
        result = parse(answer.answer)
    except ValueError as exc:
        error = ApiError("integration_response_invalid", invalid_message, 502)
        if not isinstance(reservation, RuntimeAIPublic):
            await reservation.record_outcome(error)
        raise error from exc
    except ApiError as exc:
        if not isinstance(reservation, RuntimeAIPublic):
            await reservation.record_outcome(exc)
        raise
    await reservation.record_outcome(
        RuntimeAIPublic(answer=result.model_dump_json(), model=answer.model)
    )
    return result


def _current_theme(config: MaxProjectConfigPayload, record: MaxModuleProject) -> ModuleTheme:
    if config.brand_colors.startswith(MODULE_THEME_PREFIX):
        try:
            return ModuleTheme.model_validate_json(
                config.brand_colors.removeprefix(MODULE_THEME_PREFIX)
            )
        except ValidationError:
            pass
    return THEMES[ModuleComposition.model_validate(record.composition).preset]


async def _style_config(session: SessionDep, project: Project) -> MaxProjectConfig:
    config = await session.get(MaxProjectConfig, project.id)
    if config is None or config.owner_id != project.owner_id:
        raise ApiError("conflict", "Настройки проекта недоступны", 409)
    return config


@router.get("/{project_id}/theme", response_model=ModuleThemeState)
async def get_module_theme(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
    response: Response,
) -> ModuleThemeState:
    project, record, _ = await _owned(session, project_id, current_user.id)
    config = await _style_config(session, project)
    response.headers["Cache-Control"] = "no-store"
    return ModuleThemeState(
        theme=_current_theme(MaxProjectConfigPayload.model_validate(config.config), record),
        version=config.config_version,
    )


@router.put("/{project_id}/theme", response_model=ModuleThemeState)
async def save_module_theme(
    project_id: UUID,
    payload: ModuleThemeState,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> ModuleThemeState:
    project, _, workspace = await _owned(session, project_id, current_user.id)
    if workspace.state not in {"ready", "stopped"}:
        raise ApiError("conflict", "Сначала завершите установку модулей", 409)
    await project_cell_runtime._try_preview_project_lock(session, project.id)
    config = await _style_config(session, project)
    current = MaxProjectConfigPayload.model_validate(config.config)
    brand = MODULE_THEME_PREFIX + payload.theme.model_dump_json()
    if config.config_version != payload.version and current.brand_colors != brand:
        raise ApiError("revision_conflict", "Оформление изменилось. Обновите настройки", 409)
    desired = current.model_copy(update={"brand_colors": brand})
    selection = await project_cell_runtime.resolve_project_cell_public_selection(
        session, project, owner=current_user
    )
    result = await _save_cell_business_config(project, desired, session, current_user, selection)
    return ModuleThemeState(theme=payload.theme, version=result.config_version)


@router.post(
    "/{project_id}/theme/suggest",
    response_model=ModuleTheme,
    dependencies=[Depends(rate_limit_chat_question)],
)
async def suggest_module_theme(
    project_id: UUID,
    payload: SuggestModuleTheme,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> ModuleTheme:
    project, _, _ = await _owned(session, project_id, current_user.id)
    owner = project.owner_id
    request = RuntimeAIRequest(
        message=payload.brief,
        context={"task": "module_theme_v1"},
        idempotency_key=str(payload.request_id),
        json_mode=True,
    )
    return await _suggest_appearance(
        session, project_id, owner, request,
        (
            "Верни только JSON с четырьмя полями: accent и surface (цвета #RRGGBB), "
            "radius (4, 8, 12, 16 или 20), font (system, sans или serif). "
            "На accent должен читаться белый текст, на surface — текст #17201d. "
            "Контраст обоих сочетаний не ниже 4.5:1. Учитывай только пожелания к оформлению."
        ),
        ModuleTheme.model_validate_json,
        "Не удалось получить подходящую палитру",
    )


async def _interface_state(
    session: SessionDep, project: Project, workspace: ProjectCellWorkspace,
) -> ModuleInterfaceState:
    snapshot_id = project.current_snapshot_id
    snapshot = await session.get(Snapshot, snapshot_id) if snapshot_id else None
    if snapshot is None or snapshot.project_id != project.id:
        raise ApiError("conflict", "Сначала завершите установку приложения", 409)
    files = await asyncio.to_thread(repo.read_files, project.id, snapshot.commit_sha)
    try:
        design = read_design(files)
    except ValueError as exc:
        raise ApiError("conflict", "Не удалось прочитать текущие настройки экранов", 409) from exc
    requires_update = not has_design_renderer(files)
    return ModuleInterfaceState(
        snapshot_id=snapshot.id, design=design,
        editable=not requires_update and workspace.state in {"ready", "stopped"},
        requires_module_update=requires_update,
    )


@router.get("/{project_id}/interface", response_model=ModuleInterfaceState)
async def get_module_interface(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep, response: Response,
) -> ModuleInterfaceState:
    project, _, workspace = await _owned(session, project_id, current_user.id)
    response.headers["Cache-Control"] = "no-store"
    state = await _interface_state(session, project, workspace)
    latest = await max_module_update.latest_module_update(
        session, project_id, current_user.id, interface=True,
    )
    if latest and latest.base_draft_snapshot_id == state.snapshot_id and latest.state in {
        "preparing", "checking", "reconciling", "ready", "needs_changes", "applying",
    }:
        candidate = await session.get(Snapshot, latest.source_snapshot_id)
        if candidate is not None and candidate.project_id == project_id:
            files = await asyncio.to_thread(repo.read_files, project_id, candidate.commit_sha)
            state.prepared_design = read_design(files)
    return state


@router.post(
    "/{project_id}/interface/suggest",
    response_model=ModuleInterfaceDesign,
    dependencies=[Depends(rate_limit_chat_question)],
)
async def suggest_module_interface(
    project_id: UUID, payload: SuggestModuleInterface,
    session: SessionDep, current_user: CurrentUserDep,
) -> ModuleInterfaceDesign:
    project, record, workspace = await _owned(session, project_id, current_user.id)
    owner = project.owner_id
    state = await _interface_state(session, project, workspace)
    if state.requires_module_update:
        raise ApiError("conflict", "Сначала обновите установленные модули приложения", 409)
    if not state.editable or state.snapshot_id != payload.expected_snapshot_id:
        raise ApiError("conflict", "Откройте актуальный черновик приложения", 409)
    composition = ModuleComposition.model_validate(record.composition)
    allowed = available_sections(composition)
    context = {
        "preset": composition.preset,
        "sections": {role: sorted(values) for role, values in allowed.items()},
        "current": state.design.model_dump(mode="json", exclude_defaults=True),
    }

    def parse_suggestion(answer: str) -> ModuleInterfaceDesign:
        patch = parse_design_suggestion(answer)
        design = apply_design_patch(state.design, patch, composition)
        if design == state.design:
            raise ApiError("validation_failed", "Предложение совпало с текущим интерфейсом", 422)
        return design

    return await _suggest_appearance(
        session, project_id, owner,
        RuntimeAIRequest(
            message=payload.brief, context={
                "task": "module_interface_v1", "snapshot": str(state.snapshot_id), **context,
            },
            idempotency_key=str(payload.request_id), json_mode=True,
        ),
        "Ты редактируешь компоновку существующего мобильного приложения. Верни только JSON "
        'вида {"roles":{"customer":{...},"staff":{...},"admin":{...}}}. '
        "Верни только те роли и поля, которые меняешь. Для каждой роли "
        "доступны navigation (массив: первые три раздела видны в нижнем меню, остальные "
        "доступны через «Ещё»), home_title, home_description, home_layout "
        "(standard, compact, sections-first), primary (ID главного раздела), primary_label "
        "и screens (объект по ID раздела с title, description и layout: list или cards). "
        "Пиши заголовки и кнопки до 60 символов, описания до 160. Используй только "
        "разделы выбранной роли. Если роль не названа, меняй customer. "
        "Меняй компоновку или навигацию ровно там, где это помогает задаче клиента. "
        "Данные проекта в JSON: " + json.dumps(context, ensure_ascii=False),
        parse_suggestion,
        "Не удалось подготовить интерфейс для выбранных разделов. Уточните запрос.",
        parse_cached=lambda raw: validate_design(
            ModuleInterfaceDesign.model_validate_json(raw), composition,
        ),
    )


def _assistant_settings(record: MaxModuleProject) -> AssistantSettings:
    return AssistantSettings(
        profile=AssistantProfile.model_validate(record.assistant_config)
        if record.assistant_config
        else None,
        key_saved=bool(record.assistant_key_enc),
    )


@router.get("/{project_id}/assistant", response_model=AssistantSettings)
async def get_assistant_settings(
    project_id: UUID,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AssistantSettings:
    _, record, _ = await _owned(session, project_id, current_user.id)
    _require_assistant_module(record)
    response.headers["Cache-Control"] = "no-store"
    return _assistant_settings(record)


def _require_assistant_module(record: MaxModuleProject) -> None:
    if "assistant" not in ModuleComposition.model_validate(record.composition).modules:
        raise ApiError("not_found", "Модуль ИИ-помощника не подключён", 404)


@router.put("/{project_id}/assistant", response_model=AssistantSettings)
async def update_assistant_settings(
    project_id: UUID,
    payload: AssistantSettingsUpdate,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> AssistantSettings:
    _, record, _ = await _owned(session, project_id, current_user.id)
    await session.refresh(record, with_for_update=True)
    _require_assistant_module(record)
    existing = _assistant_settings(record)
    if payload.api_key is not None:
        key = payload.api_key.get_secret_value()
        if not key.isascii() or not key.isprintable() or any(char.isspace() for char in key):
            raise ApiError("validation_failed", "Проверьте формат ключа провайдера", 422)
        record.assistant_key_enc = encrypt_strong(key)
    elif existing.profile is not None and payload.provider != existing.profile.provider:
        raise ApiError("validation_failed", "При смене провайдера введите его ключ", 422)
    if payload.enabled and not record.assistant_key_enc:
        raise ApiError("validation_failed", "Добавьте ключ провайдера", 422)
    record.assistant_config = payload.model_dump(mode="json", exclude={"api_key"})
    await session.commit()
    response.headers["Cache-Control"] = "no-store"
    return _assistant_settings(record)


def _view(
    project: Project, record: MaxModuleProject, state: ModuleInstallState
) -> ModuleProjectPublic:
    return ModuleProjectPublic(
        id=project.id,
        name=project.name,
        state=state,
        snapshot_id=project.current_snapshot_id,
        composition=ModuleComposition.model_validate(record.composition),
    )


async def _owned(
    session: SessionDep,
    project_id: UUID,
    owner_id: UUID,
) -> tuple[Project, MaxModuleProject, ProjectCellWorkspace]:
    row = (
        await session.execute(
            select(Project, MaxModuleProject, ProjectCellWorkspace)
            .join(MaxModuleProject, MaxModuleProject.project_id == Project.id)
            .join(ProjectCellWorkspace, ProjectCellWorkspace.id == MaxModuleProject.workspace_id)
            .where(
                Project.id == project_id,
                Project.owner_id == owner_id,
                Project.source == "modules",
                MaxModuleProject.owner_id == owner_id,
                ProjectCellWorkspace.project_id == project_id,
                ProjectCellWorkspace.owner_id == owner_id,
                ProjectCellWorkspace.deleted_at.is_(None),
                ProjectCellWorkspace.state.not_in(("deleting", "deleted")),
            )
        )
    ).one_or_none()
    if row is None:
        raise ApiError("not_found", "Модульный проект не найден", 404)
    return row._t


@router.post("", response_model=ModuleProjectPublic, status_code=201)
async def create_module_project(
    payload: CreateModuleProject,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> ModuleProjectPublic:
    owner = current_user.id
    canonical = compile_module_project(payload.composition).composition
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {
            "key": f"module-project:{owner}:{payload.request_id}",
        },
    )
    prior = await session.scalar(
        select(MaxModuleProject).where(
            MaxModuleProject.owner_id == owner,
            MaxModuleProject.request_id == payload.request_id,
        )
    )
    if prior is not None:
        project, record, workspace = await _owned(session, prior.project_id, owner)
        if (
            record.initial_name != payload.name
            or canonical.model_dump(mode="json") != record.composition
        ):
            raise ApiError(
                "idempotency_conflict", "Идентификатор уже использован для другого проекта", 409
            )
        return _view(
            project, record, "ready" if workspace.state in {"ready", "stopped"} else "pending"
        )

    source: dict[str, str] = {}

    def make_source(project_id: UUID, config: MaxProjectConfigPayload) -> dict[str, str]:
        source.update(assemble_module_sources(project_id, config, canonical).files)
        return source

    project, commit = await prepare_new_project(
        ProjectCreate(name=payload.name),
        session,
        current_user,
        module_sources=make_source,
    )
    snapshot = await attach_first_snapshot(session, project, commit)
    workspace, created = await get_or_create_workspace(
        session, project=project, user=current_user, run=None
    )
    if not created:
        raise RuntimeError("new module project already has a workspace")
    record = MaxModuleProject(
        project_id=project.id,
        owner_id=owner,
        request_id=payload.request_id,
        workspace_id=workspace.id,
        snapshot_id=snapshot.id,
        initial_name=payload.name,
        source_revision=workspace_revision_digest(source),
        composition=canonical.model_dump(mode="json"),
    )
    session.add(record)
    await session.commit()
    return _view(project, record, "pending")


async def _installation(
    session: SessionDep,
    project_id: UUID,
    owner: UUID,
    *,
    start: bool,
) -> ModuleProjectPublic:
    project, record, workspace = await _owned(session, project_id, owner)
    if workspace.state in {"ready", "stopped"}:
        return _view(project, record, "ready")
    snapshot = await session.get(Snapshot, record.snapshot_id)
    if (
        snapshot is None
        or snapshot.project_id != project.id
        or project.current_snapshot_id != snapshot.id
    ):
        raise ApiError("conflict", "Исходный снимок установки изменился", 409)
    binding = ModuleInstallBinding(
        project_id=project.id,
        owner_id=owner,
        workspace_id=workspace.id,
        source_revision=record.source_revision,
        snapshot_id=snapshot.id,
        commit_sha=snapshot.commit_sha,
    )
    files = None
    if start:
        await require_generation_admission(session)
        files = await asyncio.to_thread(repo.read_files, project.id, snapshot.commit_sha)
        if workspace_revision_digest(files) != binding.source_revision:
            raise ApiError("conflict", "Состав сохранённого пакета изменился", 409)
    try:
        receipt = await orch.project_cell_module_install(
            binding, host=workspace.orchestrator, files=files
        )
    except (orch.OrchestratorUnavailable, orch.OrchestratorBadRequest) as exc:
        raise ApiError("unavailable", "Среда установки временно недоступна", 503) from exc
    if receipt.state == "ready":
        assert receipt.fencing_epoch is not None
        locked = await session.scalar(
            select(ProjectCellWorkspace)
            .where(
                ProjectCellWorkspace.id == workspace.id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if (
            locked is None
            or locked.deleted_at is not None
            or locked.state in {"deleting", "deleted"}
        ):
            raise ApiError("conflict", "Проект удаляется", 409)
        if locked.state == "provisioning" and locked.generation_run_id is None:
            locked.state = "ready"
            locked.provider_ref = receipt.provider_ref
            locked.fencing_epoch = receipt.fencing_epoch
            locked.ready_at = datetime.now(UTC)
            await session.commit()
        elif locked.state not in {"ready", "stopped"}:
            raise ApiError("conflict", "В среде проекта идёт другая операция", 409)
    return _view(project, record, receipt.state)


@router.get("/{project_id}", response_model=ModuleProjectPublic)
async def get_module_project(
    project_id: UUID,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> ModuleProjectPublic:
    response.headers["Cache-Control"] = "no-store"
    return await _installation(session, project_id, current_user.id, start=False)


@router.post("/{project_id}/install", response_model=ModuleProjectPublic)
async def install_module_project(
    project_id: UUID,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> ModuleProjectPublic:
    return await _installation(session, project_id, current_user.id, start=True)


@router.get("/{project_id}/updates/latest", response_model=RestoreOperation | None)
async def get_latest_module_update(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep, response: Response,
) -> RestoreOperation | None:
    await _owned(session, project_id, current_user.id)
    response.headers["Cache-Control"] = "no-store"
    return await max_module_update.latest_module_update(session, project_id, current_user.id)


@router.post("/{project_id}/updates", response_model=RestoreOperation)
async def prepare_module_update(
    project_id: UUID,
    payload: PrepareModuleUpdate,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> RestoreOperation:
    await _owned(session, project_id, current_user.id)
    if phone_verification_required(current_user):
        require_verified_phone(current_user)
    return await max_module_update.prepare_module_update(
        session, project_id, current_user.id, payload.expected_snapshot_id,
        HttpRestorationRuntime(),
        desired=payload.composition, request_id=payload.request_id,
    )


@router.get("/{project_id}/interface/update", response_model=RestoreOperation | None)
async def get_module_interface_update(
    project_id: UUID, session: SessionDep, current_user: CurrentUserDep, response: Response,
) -> RestoreOperation | None:
    await _owned(session, project_id, current_user.id)
    response.headers["Cache-Control"] = "no-store"
    return await max_module_update.latest_module_update(
        session, project_id, current_user.id, interface=True,
    )


@router.post("/{project_id}/interface/prepare", response_model=RestoreOperation)
async def prepare_module_interface(
    project_id: UUID, payload: PrepareModuleInterface,
    session: SessionDep, current_user: CurrentUserDep,
) -> RestoreOperation:
    await _owned(session, project_id, current_user.id)
    if phone_verification_required(current_user):
        require_verified_phone(current_user)
    return await max_module_update.prepare_module_update(
        session, project_id, current_user.id, payload.expected_snapshot_id,
        HttpRestorationRuntime(), design=payload.design, request_id=payload.request_id,
    )


@router.post("/{project_id}/updates/{operation_id}/apply", response_model=RestoreOperation)
async def apply_module_update(
    project_id: UUID, operation_id: UUID, payload: ApplyModuleUpdate, session: SessionDep,
    current_user: CurrentUserDep,
) -> RestoreOperation:
    await _owned(session, project_id, current_user.id)
    if phone_verification_required(current_user):
        require_verified_phone(current_user)
    return await max_module_update.apply_module_update(
        session, project_id, current_user.id, operation_id, payload.expected_snapshot_id,
        payload.report_revision, HttpRestorationRuntime(),
    )


@router.post("/{project_id}/updates/{operation_id}/cancel", response_model=RestoreOperation)
async def cancel_module_update(
    project_id: UUID, operation_id: UUID, session: SessionDep, current_user: CurrentUserDep,
) -> RestoreOperation:
    await _owned(session, project_id, current_user.id)
    await max_module_update.owned_update(session, project_id, current_user.id, operation_id)
    return await restorations.cancel_restoration(
        session, project_id, current_user.id, operation_id, HttpRestorationRuntime(),
    )


@router.post("/{project_id}/preview", response_model=MaxPreviewSessionPublic)
async def preview_module_project(
    project_id: UUID,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
) -> MaxPreviewSessionPublic:
    response.headers["Cache-Control"] = "no-store"
    project, _, workspace = await _owned(session, project_id, current_user.id)
    if workspace.state not in {"ready", "stopped"}:
        raise ApiError("conflict", "Сначала завершите установку модулей", 409)
    await project_cell_runtime.start_project_cell_runtime(session, project, owner=current_user)
    preview = await project_cell_runtime.create_project_cell_preview_session(
        session, project, owner=current_user
    )
    if preview is None:
        raise ApiError("unavailable", "Предпросмотр недоступен", 503)
    return MaxPreviewSessionPublic(
        url=preview.bootstrap_url, expires_at=datetime.fromisoformat(preview.expires_at)
    )


@router.get("/{project_id}/catalog", response_model=ModuleCatalogPage)
async def get_module_catalog(
    project_id: UUID,
    response: Response,
    session: SessionDep,
    current_user: CurrentUserDep,
    after: UUID | None = None,
) -> ModuleCatalogPage:
    response.headers["Cache-Control"] = "no-store"
    project, record, workspace = await _owned(session, project_id, current_user.id)
    composition = ModuleComposition.model_validate(record.composition)
    if workspace.state not in {"ready", "stopped"} or "catalog" not in composition.modules:
        raise ApiError("conflict", "Каталог пока недоступен", 409)
    binding = (workspace.id, project.id, current_user.id, after)
    host = workspace.orchestrator
    await session.rollback()
    return await orch.project_cell_module_catalog(*binding, host=host)
