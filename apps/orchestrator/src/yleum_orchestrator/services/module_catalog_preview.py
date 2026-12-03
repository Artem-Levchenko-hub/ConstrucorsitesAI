"""Read visible catalog rows from the same project database as the module app."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from yleum_orchestrator.services.project_database_roles import PROJECT_RUNTIME_ROLE
from yleum_orchestrator.services.restoration_database import admin_sql

if TYPE_CHECKING:
    from yleum_orchestrator.services.docker_machine_backend import DockerMachineBackend

_PAGE_SIZE = 30


class ModuleCatalogItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(max_length=1200)
    price_minor: int = Field(ge=0, le=1_000_000_000)
    in_stock: int = Field(ge=0, le=1_000_000)


class ModuleCatalogPage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[ModuleCatalogItem] = Field(max_length=_PAGE_SIZE)
    next_cursor: UUID | None = None


def read_module_catalog(
    backend: DockerMachineBackend, after: UUID | None,
) -> ModuleCatalogPage:
    # UUID hex is the only interpolated data. The relation and column projection
    # are fixed, and the query runs under the same restricted role as the app.
    cursor = "" if after is None else f"AND id > '{after.hex}'::pg_catalog.uuid"
    raw = admin_sql(
        backend,
        f"""
        BEGIN READ ONLY;
        SET LOCAL statement_timeout = '2s';
        SET LOCAL lock_timeout = '500ms';
        SET LOCAL search_path = pg_catalog;
        SET LOCAL ROLE {PROJECT_RUNTIME_ROLE};
        SELECT coalesce(json_agg(items ORDER BY items.id), '[]'::json)
        FROM (
            SELECT id, name, description, price_minor, in_stock
            FROM public.module_catalog_items
            WHERE visible {cursor}
            ORDER BY id LIMIT {_PAGE_SIZE + 1}
        ) AS items;
        ROLLBACK;
        """,
        max_bytes=300 * 1024,
        lifetime_seconds=4,
    )
    rows = json.loads(raw)
    items = [ModuleCatalogItem.model_validate(row) for row in rows[:_PAGE_SIZE]]
    return ModuleCatalogPage(
        items=items, next_cursor=items[-1].id if len(rows) > _PAGE_SIZE else None,
    )
