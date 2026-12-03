"""Read-only catalog preview for an owner-bound modular Project Cell."""

import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Header, Response

from yleum_orchestrator.core.cell_resources import CellIdentityConflict, CellResourceError
from yleum_orchestrator.core.errors import OrchestratorError
from yleum_orchestrator.core.internal_auth import verify_internal_token
from yleum_orchestrator.routers import workspace as ws
from yleum_orchestrator.services.module_catalog_preview import (
    ModuleCatalogPage,
    read_module_catalog,
)

router = APIRouter(prefix="/internal", tags=["module-catalog"])


@router.get(
    "/workspaces/{workspace_id}/draft/catalog",
    response_model=ModuleCatalogPage, response_model_exclude_unset=True,
)
async def workspace_module_catalog(
    workspace_id: UUID,
    project_id: UUID,
    owner_id: UUID,
    response: Response,
    after: UUID | None = None,
    details: bool = False,
    x_internal_token: Annotated[str | None, Header()] = None,
) -> ModuleCatalogPage:
    verify_internal_token(x_internal_token)
    manager = ws._require_docker_resource_manager(ws._workspace_provider(workspace_id))
    try:
        async with manager.operation_lock.hold(workspace_id):
            state, _ = await ws._workspace_volume_identity(manager, workspace_id)
            if (state.project_id, state.owner_id) != (project_id, owner_id):
                raise CellIdentityConflict("workspace owner identity mismatch")
            if not ws._portable_active(manager, workspace_id) or state.active_generation_run_id:
                raise CellResourceError("catalog database is unavailable")
            runtime = ws._require_portable_runtime(manager)
            _, backend = await asyncio.to_thread(runtime.parts, state, readonly=True)
            catalog = await asyncio.to_thread(read_module_catalog, backend, after, details=details)
    except CellIdentityConflict:
        raise OrchestratorError(
            code="conflict", message="workspace owner identity mismatch", status_code=409,
        ) from None
    except OrchestratorError:
        raise
    except Exception:
        # Docker/SQL diagnostics must not echo any project rows to the caller.
        raise OrchestratorError(
            code="container_failure", message="catalog database is unavailable", status_code=503,
        ) from None
    response.headers["Cache-Control"] = "no-store"
    return catalog
