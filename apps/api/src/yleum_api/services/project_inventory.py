"""One owner inventory for both MAX workspaces."""

from uuid import UUID

from sqlalchemy import Select, exists, select

from yleum_api.models.project import Project
from yleum_api.models.project_cell import ProjectCellWorkspace


def visible_projects(owner: UUID) -> Select[tuple[Project]]:
    # A committed deletion is removed from the owner list while the worker
    # retains the project and its workspace for verified physical cleanup.
    deleting = exists().where(
        ProjectCellWorkspace.project_id == Project.id,
        ProjectCellWorkspace.owner_id == Project.owner_id,
        ProjectCellWorkspace.deleted_at.is_not(None),
    )
    return select(Project).where(
        Project.owner_id == owner, Project.source != "studio_archived", ~deleting
    )
