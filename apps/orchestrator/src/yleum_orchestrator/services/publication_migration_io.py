"""Kubernetes publication migration IO; controller owns admission and journal locks."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from pglast import ast, enums, parse_sql
from pglast.stream import RawStream

from yleum_orchestrator.schemas.cell_publication import CellDeployRequest
from yleum_orchestrator.services.machine_environment import MachineEnvironmentStore
from yleum_orchestrator.services.project_database_roles import (
    PROJECT_OWNER_ROLE,
    PROJECT_RUNTIME_ROLE,
)
from yleum_orchestrator.services.project_database_schema_proof import legacy_schema_digest
from yleum_orchestrator.services.project_machine import machine_effect
from yleum_orchestrator.services.project_migrations import LEGACY_PATHS
from yleum_orchestrator.services.publication_additive_plan import (
    AdditivePlan,
    MigrationBinding,
    authorize_plan,
    plan_additive,
)
from yleum_orchestrator.services.publication_additive_resolver import (
    CatalogColumn,
    CatalogReceipt,
    CatalogTable,
    binding_digest,
    catalog_digest,
    resolve_additive,
)
from yleum_orchestrator.services.publication_identity import fingerprint_key
from yleum_orchestrator.services.publication_migration_backup import (
    DockerPG,
    PrivateBackup,
    RestoreSandbox,
    pack_backup,
    require_schema,
    restore_backup,
)
from yleum_orchestrator.services.publication_migration_pg import (
    LEDGER,
    MAX_DUMP,
    KubernetesPG,
    MigrationIOError,
    digest,
    identifier,
    pg_identity,
    read_catalog,
    read_public_schema_owner,
    require,
    row_proofs,
    validated_public_schema_owner,
    verify_ledger,
)
from yleum_orchestrator.services.publication_migration_schema import (
    read_schema_dump,
    require_schema_dump,
)
from yleum_orchestrator.services.publication_module_migrations import (
    ModulePublicationPlan,
    plan_module_publication,
)


def _prepared_public_schema_owner(prepared: dict[str, Any]) -> str:
    owner = validated_public_schema_owner(prepared.get("public_schema_owner"))
    aad = prepared.get("backup_aad")
    require(type(aad) is dict, "migration_public_schema_owner_binding_invalid")
    bound_owner = cast(dict[str, Any], aad).get("public_schema_owner")
    require(
        validated_public_schema_owner(bound_owner) == owner,
        "migration_public_schema_owner_binding_invalid",
    )
    return owner


def _require_public_schema_owner(session: Any, owner: str, *, standalone: bool = True) -> None:
    require(
        read_public_schema_owner(session, standalone=standalone) == owner,
        "migration_public_schema_owner_changed",
    )


def _begin_backup_snapshot(session: Any) -> None:
    # Wait BEFORE creating the repeatable-read snapshot, then hand ownership
    # to the transaction lock. Never rely on websocket close to release it.
    session.sql(
        "SELECT pg_catalog.pg_advisory_lock(pg_catalog.hashtext('omnia:project:roles:v1'));"
    )
    try:
        session.sql(
            "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY; "
            "SET LOCAL statement_timeout='45s'; SET LOCAL lock_timeout='5s'; "
            "SET LOCAL idle_in_transaction_session_timeout='180s'; "
            "SELECT pg_catalog.pg_advisory_xact_lock("
            "pg_catalog.hashtext('omnia:project:roles:v1'));"
        )
    except Exception:
        session.sql("ROLLBACK;")
        raise
    finally:
        require(session.json(
            "SELECT pg_catalog.to_json(pg_catalog.pg_advisory_unlock("
            "pg_catalog.hashtext('omnia:project:roles:v1')));"
        ) is True, "migration_owner_lock_release_unconfirmed")


def _pending_files(files: dict[str, str], applied: dict[str, str]) -> dict[str, str]:
    for path, checksum in applied.items():
        require(
            path in files and hashlib.sha256(files[path].encode()).hexdigest() == checksum,
            "migration_applied_source_changed",
        )
    pending = {
        p: s
        for p, s in sorted(files.items())
        if p.startswith("drizzle/") and p.endswith(".sql") and p not in applied
        and p not in LEGACY_PATHS
    }
    require(
        0 < len(pending) <= 64 and sum(len(s.encode()) for s in pending.values()) <= 65536,
        "migration_pending_source_budget",
    )
    require(
        all(re.fullmatch(r"drizzle/[^/\\]+\.sql", path) for path in pending),
        "migration_pending_source_path",
    )
    return pending


def verify_pending(
    files: dict[str, str], applied: dict[str, str], plan: AdditivePlan
) -> dict[str, str]:
    """The ordinary startup runner must replay nullable-column additions as no-ops."""
    try:
        pending = _pending_files(files, applied)
        normalized = []
        for sql in pending.values():
            for raw in parse_sql(sql):
                node = raw.stmt
                require(
                    isinstance(node, ast.AlterTableStmt) and bool(node.cmds),
                    "migration_pending_source_unsupported",
                )
                for command in cast(ast.AlterTableStmt, node).cmds or ():
                    require(
                        command.subtype == enums.AlterTableType.AT_AddColumn
                        and command.missing_ok is True,
                        "migration_pending_replay_unsafe",
                    )
                    command.missing_ok = False
                normalized.append(RawStream()(node))
        candidate = plan_additive(plan.binding, ";".join(normalized), dict(plan.catalog))
        require(candidate == plan, "migration_pending_effect_changed")
        return {p: hashlib.sha256(s.encode()).hexdigest() for p, s in pending.items()}
    except Exception:
        raise MigrationIOError("migration_pending_replay_unsupported") from None


def recovery_patch(
    status: str | None, *, precommit: bool, schema_matches: bool, xid: str | None = None
) -> dict[str, Any]:
    valid_xid = isinstance(xid, str) and re.fullmatch(r"[0-9]{1,20}", xid) is not None
    if status == "aborted" and valid_xid:
        return {
            "state": "failed",
            "effect_possible": False,
            "error_code": "publication_migration_aborted",
            "outcome_proof": {"kind": "xid_aborted", "xid": xid},
        }
    if status == "committed" and precommit and schema_matches and valid_xid:
        return {
            "state": "applied",
            "effect_possible": False,
            "postcommit_verified": True,
            "outcome_proof": {"kind": "xid_committed_verified", "xid": xid},
        }
    return {
        "state": "reconciling",
        "effect_possible": True,
        "error_code": "publication_migration_outcome_unconfirmed",
    }


def _receipt(
    binding: MigrationBinding, tables: tuple[CatalogTable, ...], kind: str
) -> CatalogReceipt:
    schema = binding.live_schema_sha256 if kind == "published" else binding.target_schema_sha256
    return CatalogReceipt(
        kind,
        binding_digest(binding),
        schema,
        binding.data_contract_sha256,
        catalog_digest(tables),
        tables,
        True,
    )


def _unpack_binding(saved: dict[str, Any]) -> MigrationBinding:
    values = dict(saved["binding"])
    for name in ("owner_id", "project_id", "snapshot_id", "pvc_uid"):
        values[name] = UUID(values[name])
    return MigrationBinding(**values)


def _unpack_plan(saved: dict[str, Any]) -> AdditivePlan:
    try:
        return AdditivePlan(
            _unpack_binding(saved),
            tuple(saved["statements"]),
            tuple((name, tuple(cols)) for name, cols in saved["catalog"]),
        )
    except Exception:
        raise MigrationIOError("migration_prepared_plan_invalid") from None


def _unpack_catalog(saved: list[dict[str, Any]]) -> tuple[CatalogTable, ...]:
    result = []
    for table in saved:
        row = dict(table)
        row["columns"] = tuple(CatalogColumn(**column) for column in row["columns"])
        result.append(CatalogTable(**row))
    return tuple(result)


def _source_binding(request: CellDeployRequest) -> dict[str, Any]:
    return {
        key: str(getattr(request, key))
        for key in (
            "owner_id",
            "project_id",
            "workspace_id",
            "snapshot_id",
            "candidate_id",
            "commit_sha",
            "source_revision",
            "fencing_epoch",
            "accepted_fencing_epoch",
            "proof_key",
            "schema_data_digest",
            "restoration_operation_id",
        )
    }


def _ledger(pg: Any) -> dict[str, str]:
    verify_ledger(pg, required=True)
    result = pg.json(
        "SELECT coalesce(json_object_agg(name,sha256),'{}'::json) "
        "FROM public.__omnia_project_migrations;"
    )
    require(
        isinstance(result, dict)
        and len(result) <= 256
        and all(
            isinstance(p, str)
            and re.fullmatch(r"drizzle/[^/\\]+\.sql", p)
            and isinstance(h, str)
            and re.fullmatch(r"[0-9a-f]{64}", h)
            for p, h in result.items()
        ),
        "migration_ledger_invalid",
    )
    return dict(result)


def _transition_sql(statements: tuple[str, ...], module: ModulePublicationPlan | None) -> str:
    sql = ";".join(statements) + ";"
    if module is None:
        return sql
    tables = ",".join("public." + identifier(name) for name in module.new_tables)
    # Apply the runtime privileges of a normal module installation explicitly.
    # The restored verification copy has no archived default ACLs.
    # Restore the catalog path so foreign keys are qualified as in the rehearsed snapshot.
    return (
        f"SET LOCAL ROLE {PROJECT_OWNER_ROLE}; SET LOCAL search_path=public,pg_catalog;"
        f"{sql} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {tables} "
        f"TO {PROJECT_RUNTIME_ROLE}; RESET ROLE; SET LOCAL search_path=pg_catalog;"
    )


def _record_module_migrations(
    session: Any, module: ModulePublicationPlan, applied: dict[str, str],
) -> None:
    # The paths and hashes come only from the compiled package allowlist.
    # Journal them in the DDL transaction so normal startup never repeats CREATE.
    tables = ",".join(f"'{name}'" for name in module.new_tables)
    privileges = " AND ".join(
        f"pg_catalog.has_table_privilege('{PROJECT_RUNTIME_ROLE}',c.oid,'{privilege}')"
        for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
    )
    require(
        session.json(
            f"SELECT to_json(count(*) = {len(module.new_tables)} AND bool_and("
            f"pg_catalog.pg_get_userbyid(c.relowner) = '{PROJECT_OWNER_ROLE}' AND "
            f"{privileges})) FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
            f"WHERE n.nspname='public' AND c.relname IN ({tables});"
        ) is True,
        "migration_module_runtime_grants_unconfirmed",
    )
    values = ",".join(f"('{path}','{checksum}')" for path, checksum in module.migrations)
    session.sql(f"INSERT INTO public.{LEDGER}(name,sha256) VALUES {values};")
    require(
        _ledger(session) == applied | dict(module.migrations),
        "migration_module_ledger_changed",
    )


class PublicationMigrationIO:
    def __init__(self, publication_service: Any) -> None:
        self.service = publication_service

    async def _source(
        self, request: CellDeployRequest, manager: Any
    ) -> tuple[Any, Any, dict[str, str], dict[str, Any] | None]:
        from yleum_orchestrator.core.project_machine import MachineManifest
        from yleum_orchestrator.routers.runtime import _workspace_revision
        from yleum_orchestrator.routers.workspace import _read_agent_workspace_files
        from yleum_orchestrator.services.cell_deletion import require_workspace_not_deleted

        require_workspace_not_deleted(manager.profile.state_path, request.workspace_id)
        state = manager.state_store.load(request.workspace_id)
        require(
            state is not None
            and state.owner_id == request.owner_id
            and state.project_id == request.project_id
            and state.fencing_epoch == request.fencing_epoch
            and state.active_generation_run_id is None
            and state.phase == "completed"
            and state.bundle_state == "resources_ready",
            "migration_source_changed",
        )
        adapter = manager.machine_runtime
        require(adapter is not None, "migration_source_unavailable")
        machine, source = adapter.parts(state)
        files = await _read_agent_workspace_files(manager, source.workspace_volume)
        require(_workspace_revision(files) == request.source_revision, "migration_source_changed")
        self.service._verify_restoration_source(request, source)
        if request.restoration_operation_id is not None:
            require(
                "src/lib/modular/composition.json" in files
                and (source._metadata().get("restoration_proof") or {}).get("database_strategy")
                == "preserve_current",
                "migration_module_activation_required",
            )
        manifest = MachineManifest.model_validate(machine.state()["manifest"])
        sealed = self.service._checkpoint_seal(request, source, adapter, manifest)
        if sealed is None:
            # Module restorations have an exact activation receipt but discard the
            # previous environment seal. Observe their current schema under this lock.
            require(
                request.restoration_operation_id is not None, "migration_accepted_seal_unavailable",
            )
        else:
            store = MachineEnvironmentStore(
                adapter.root / "artifacts", source.workspace_id, source, max_bytes=source.disk_bytes
            )
            await machine_effect(
                store.validate, sealed["reference"], manifest_digest=manifest.digest()
            )
        return source, manifest, files, sealed

    async def prepare(self, request: CellDeployRequest, operation_id: UUID) -> dict[str, Any]:
        manager = self.service._manager(request.workspace_id)
        async with manager.operation_lock.hold(request.workspace_id):
            source, manifest, files, sealed = await self._source(request, manager)
            return dict(
                await machine_effect(
                    self._prepare, request, operation_id, source, manifest, files, sealed
                )
            )

    def _target(
        self, request: CellDeployRequest | None = None, prepared: dict[str, Any] | None = None
    ) -> tuple[KubernetesPG, dict[str, Any]]:
        project = (
            request.project_id
            if request is not None
            else UUID(cast(dict[str, Any], prepared)["project_id"])
        )
        saved = self.service._read(project)
        active = saved.get("active_release") or {}
        require(
            active.get("placement", {}).get("backend") == "kubernetes"
            and not any(
                saved.get(k) for k in ("disabled", "recovery_required", "activation_pending")
            ),
            "migration_publication_target_unsupported",
        )
        if prepared is not None:
            require(
                active.get("release_id") == prepared["active_release_id"]
                and active.get("epoch") == prepared["active_epoch"],
                "migration_publication_changed",
            )
        return KubernetesPG(self.service._kubernetes().runtime, str(project)), active

    def _prepare(
        self,
        request: CellDeployRequest,
        operation: UUID,
        source: Any,
        manifest: Any,
        files: dict[str, str],
        sealed: dict[str, Any] | None,
    ) -> dict[str, Any]:
        from yleum_orchestrator.services.published_machine_backend import data_contract_digest

        target, active = self._target(request)
        storage = target.identify()
        configured_image = self.service.settings.cell_postgres_image
        require(
            isinstance(configured_image, str)
            and "@sha256:" in configured_image
            and storage["image"].split("@", 1)[1] == configured_image.split("@", 1)[1],
            "migration_verifier_image_untrusted",
        )
        contract = data_contract_digest(manifest)
        require(contract == active.get("data_contract_digest"), "migration_data_contract_changed")
        container = source._project_postgres()
        require(container is not None, "migration_source_database_stopped")
        source_pg = DockerPG(source.client, container)
        public_schema_owner = read_public_schema_owner(source_pg)
        source_dump = read_schema_dump(source_pg)
        source_schema = legacy_schema_digest(source_dump)
        if sealed is not None:
            require_schema(source_schema, sealed["schema_digest"])
        source_tables = read_catalog(source_pg)
        live_dump = read_schema_dump(target)
        live_schema = legacy_schema_digest(live_dump)
        require_schema(live_schema, self.service._accepted_schema_digest(active))
        globals_dump = target.globals()
        globals_hash = legacy_globals_hash(globals_dump)
        with target.session() as session:
            _begin_backup_snapshot(session)
            snapshot = session.json("SELECT to_json(pg_catalog.pg_export_snapshot());")
            _require_public_schema_owner(session, public_schema_owner, standalone=False)
            require(
                isinstance(snapshot, str) and re.fullmatch(r"[0-9A-F-]+", snapshot) is not None,
                "migration_snapshot_invalid",
            )
            live_tables = read_catalog(session)
            applied = _ledger(session)
            rows = row_proofs(session, live_tables)
            database_dump = target.command(
                [
                    "pg_dump",
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    "--snapshot=" + snapshot,
                    "-h",
                    "/tmp",
                    "-U",
                    "postgres",
                    "-d",
                    "postgres",
                ],
                max_bytes=MAX_DUMP - len(globals_dump) - 16,
            )
            require(target.identify() == storage, "migration_storage_changed")
            require(
                legacy_globals_hash(target.globals()) == globals_hash, "migration_globals_changed"
            )
            require_schema(target.full_schema(), live_schema)
            session.sql("COMMIT;")
        packed = pack_backup(globals_dump, database_dump)
        source_bound = _source_binding(request)
        aad = {
            "storage": storage,
            "source": source_bound,
            "live_schema": live_schema,
            "target_schema": source_schema,
            "contract": contract,
            "public_schema_owner": public_schema_owner,
        }
        backup = PrivateBackup(self.service.root, fingerprint_key(self.service.root))
        backup_receipt = backup.save(request.project_id, operation, packed, aad)
        # Read/authenticate durable ciphertext before relying on the backup.
        packed = backup.load(request.project_id, operation, backup_receipt, aad)
        binding = MigrationBinding(
            request.owner_id,
            request.project_id,
            request.snapshot_id,
            request.commit_sha,
            digest(
                {
                    "build": request.build_ref,
                    "proof": request.proof_key,
                    "verification": request.verification_ref,
                    **({"activation": source_bound} if request.restoration_operation_id else {}),
                }
            ),
            UUID(storage["pvc_uid"]),
            request.fencing_epoch,
            live_schema,
            source_schema,
            contract,
            backup_receipt["sha256"],
        )
        module = None
        sandbox = RestoreSandbox(source.client, request.project_id, operation, storage["image"])
        with sandbox as restored:
            restore_backup(restored, packed, public_schema_owner=public_schema_owner)
            require_schema_dump(read_schema_dump(restored), live_dump, stage="backup_restore")
            require(
                read_catalog(restored) == live_tables and row_proofs(restored, live_tables) == rows,
                "migration_backup_restore_mismatch",
            )
            if request.restoration_operation_id is not None:
                package_files = _pending_files(files, applied)
                module = plan_module_publication(binding, package_files, live_tables, source_tables)
                plan_sha256 = module.sha256
                pending = dict(module.migrations)
                statements = tuple(package_files.values())
                catalog: tuple[tuple[str, tuple[str, ...]], ...] = ()
                # The sandbox backup strips ownership and ACLs for old tables.
                # Reproduce only the ability of the project owner to add foreign keys.
                prior_tables = ",".join("public." + identifier(table.name) for table in live_tables)
                restored.sql(f"GRANT REFERENCES ON TABLE {prior_tables} TO {PROJECT_OWNER_ROLE};")
            else:
                plan = resolve_additive(
                    binding,
                    _receipt(binding, live_tables, "published"),
                    _receipt(binding, source_tables, "source"),
                    backup_verified=True,
                )
                plan_sha256 = plan.sha256
                pending = verify_pending(files, applied, plan)
                statements, catalog = plan.statements, plan.catalog
            restored.sql(
                "BEGIN; SET LOCAL statement_timeout='30s'; "
                + _transition_sql(statements, module)
                + "COMMIT;"
            )
            require_schema_dump(read_schema_dump(restored), source_dump, stage="trial_migration")
            require(
                read_catalog(restored) == source_tables
                and row_proofs(restored, live_tables) == rows,
                "migration_sandbox_effect_changed",
            )
            if module:
                _record_module_migrations(restored, module, applied)
        require(sandbox.cleaned, "migration_verifier_cleanup_unconfirmed")
        require(
            target.identify() == storage and legacy_globals_hash(target.globals()) == globals_hash,
            "migration_target_changed",
        )
        require_schema_dump(read_schema_dump(target), live_dump, stage="live_recheck")
        require_schema_dump(read_schema_dump(source_pg), source_dump, stage="source_recheck")
        _require_public_schema_owner(source_pg, public_schema_owner)
        with target.session() as session:
            _require_public_schema_owner(session, public_schema_owner)
        public_fields = [] if module else [
            {"table": old.name, "name": c.name, "type": c.sql_type}
            for old, new in zip(live_tables, source_tables, strict=True)
            for c in new.columns[len(old.columns) :]
        ]
        return {
            "version": 1,
            "operation_id": str(operation),
            "owner_id": str(request.owner_id),
            "project_id": str(request.project_id),
            "snapshot_id": str(request.snapshot_id),
            "source_binding": source_bound,
            "active_release_id": active["release_id"],
            "active_epoch": active["epoch"],
            "storage": storage,
            "globals_sha256": globals_hash,
            "binding": binding.projection(),
            "statements": [] if module else list(statements),
            "catalog": [[n, list(c)] for n, c in catalog],
            "plan_sha256": plan_sha256,
            **({"public_tables": list(module.new_tables)} if module else {}),
            "live_catalog": [asdict(t) for t in live_tables],
            "target_catalog": [asdict(t) for t in source_tables],
            "pending_migrations": pending,
            "backup": backup_receipt,
            "backup_aad": aad,
            "public_schema_owner": public_schema_owner,
            "backup_verified": True,
            "sandbox_before_sha256": live_schema,
            "sandbox_after_sha256": source_schema,
            "sandbox_cleanup_verified": True,
            "public_fields": public_fields,
            "expires_at": (datetime.now(UTC) + timedelta(minutes=15)).isoformat(),
            "effect_possible": False,
            "precommit_verified": False,
        }

    async def apply(
        self,
        request: CellDeployRequest,
        prepared: dict[str, Any],
        persist: Callable[[dict[str, Any]], None],
    ) -> dict[str, Any]:
        manager = self.service._manager(request.workspace_id)
        dispatched = False
        try:
            async with manager.operation_lock.hold(request.workspace_id):
                source, manifest, files, sealed = await self._source(request, manager)
                dispatched = True
                return dict(
                    await machine_effect(
                        self._apply, request, prepared, persist, source, manifest, files, sealed
                    )
                )
        except Exception:
            # Worker deadline/unlock can fail AFTER physical SQL and durable intent.
            # Only pre-dispatch failures prove absence of this call's effects.
            if dispatched or prepared.get("effect_possible") or prepared.get("intent_xid"):
                return recovery_patch(None, precommit=False, schema_matches=False)
            return {
                "state": "failed",
                "effect_possible": False,
                "error_code": "publication_migration_preflight_failed",
                "outcome_proof": {"kind": "preflight_no_dispatch"},
            }

    def _apply(
        self,
        request: CellDeployRequest,
        prepared: dict[str, Any],
        persist: Callable[[dict[str, Any]], None],
        source: Any,
        manifest: Any,
        files: dict[str, str],
        sealed: dict[str, Any] | None,
    ) -> dict[str, Any]:
        from yleum_orchestrator.services.published_machine_backend import data_contract_digest

        intent_sent = False
        context = dict(prepared)
        try:
            require(
                prepared.get("effect_possible") is False and prepared.get("intent_xid") is None,
                "migration_effect_already_possible",
            )
            public_schema_owner = _prepared_public_schema_owner(prepared)
            require(
                _source_binding(request) == prepared["source_binding"]
                and datetime.now(UTC) < datetime.fromisoformat(prepared["expires_at"]),
                "migration_prepared_stale",
            )
            live_tables = _unpack_catalog(prepared["live_catalog"])
            expected_tables = _unpack_catalog(prepared["target_catalog"])
            module = None
            if request.restoration_operation_id is not None:
                binding = _unpack_binding(prepared)
                pending = {path: files[path] for path in prepared["pending_migrations"]}
                module = plan_module_publication(binding, pending, live_tables, expected_tables)
                require(
                    module.sha256 == prepared["plan_sha256"]
                    and list(module.new_tables) == prepared["public_tables"]
                    and dict(module.migrations) == prepared["pending_migrations"]
                    and binding.owner_id == request.owner_id
                    and binding.project_id == request.project_id
                    and binding.snapshot_id == request.snapshot_id,
                    "migration_module_plan_changed",
                )
                statements = tuple(pending[path] for path, _ in module.migrations)
            else:
                plan = _unpack_plan(prepared)
                binding = plan.binding
                statements = authorize_plan(
                    plan,
                    current=binding,
                    owner_id=request.owner_id,
                    project_id=request.project_id,
                    snapshot_id=request.snapshot_id,
                    acknowledged_plan_sha256=prepared["plan_sha256"],
                    explicit_migration_intent=True,
                )
            require(
                prepared["backup_verified"] is True
                and prepared["sandbox_cleanup_verified"] is True
                and prepared["sandbox_before_sha256"] == binding.live_schema_sha256
                and prepared["sandbox_after_sha256"] == binding.target_schema_sha256,
                "migration_backup_proof_missing",
            )
            PrivateBackup(self.service.root, fingerprint_key(self.service.root)).load(
                request.project_id,
                UUID(prepared["operation_id"]),
                prepared["backup"],
                prepared["backup_aad"],
            )
            require(
                data_contract_digest(manifest) == binding.data_contract_sha256,
                "migration_data_contract_changed",
            )
            source_pg = DockerPG(source.client, source._project_postgres())
            _require_public_schema_owner(source_pg, public_schema_owner)
            require_schema(source_pg.full_schema(), binding.target_schema_sha256)
            if sealed is not None:
                require_schema(sealed["schema_digest"], binding.target_schema_sha256)
            target, _ = self._target(request, prepared)
            require(target.identify() == prepared["storage"], "migration_storage_changed")
            require_schema(target.full_schema(), binding.live_schema_sha256)
            with target.session() as session:
                _require_public_schema_owner(session, public_schema_owner)
            require(
                legacy_globals_hash(target.globals()) == prepared["globals_sha256"],
                "migration_globals_changed",
            )
            with target.session() as session:
                session.sql(
                    "BEGIN; SET LOCAL statement_timeout='30s'; SET LOCAL lock_timeout='5s'; "
                    "SET LOCAL idle_in_transaction_session_timeout='60s'; "
                    "SET LOCAL synchronous_commit=on; "
                    "SELECT pg_catalog.pg_advisory_xact_lock(hashtext('omnia:project:roles:v1')); "
                    "SELECT pg_catalog.pg_advisory_xact_lock("
                    "hashtext('omnia:project:migrations:v1'));"
                )
                _require_public_schema_owner(session, public_schema_owner, standalone=False)
                lock_tables = sorted([t.name for t in live_tables] + [LEDGER])
                session.sql(
                    "LOCK TABLE "
                    + ",".join("public." + identifier(n, ledger=True) for n in lock_tables)
                    + " IN ACCESS EXCLUSIVE MODE;"
                )
                require(read_catalog(session) == live_tables, "migration_live_catalog_changed")
                before_rows = row_proofs(session, live_tables)
                applied = _ledger(session)
                if module:
                    unchanged = _pending_files(files, applied) == pending
                else:
                    unchanged = (
                        verify_pending(files, applied, plan) == prepared["pending_migrations"]
                    )
                require(unchanged, "migration_pending_source_changed")
                current_identity = pg_identity(session)
                require(
                    all(prepared["storage"].get(k) == v for k, v in current_identity.items()),
                    "migration_database_identity_changed",
                )
                identity = session.json(
                    "SELECT json_build_object('xid',pg_current_xact_id()::text,"
                    "'pid',pg_backend_pid(),'start',(SELECT backend_start::text FROM "
                    "pg_catalog.pg_stat_activity WHERE pid=pg_backend_pid()));"
                )
                require(
                    re.fullmatch(r"[0-9]{1,20}", identity["xid"]) is not None,
                    "migration_xid_unavailable",
                )
                require(
                    isinstance(getattr(session, "pod_uid", None), str) and bool(session.pod_uid),
                    "migration_session_identity_unavailable",
                )
                identity["pod_uid"] = session.pod_uid
                patch = {
                    "intent_xid": identity["xid"],
                    "session_identity": identity,
                    "effect_possible": True,
                    "precommit_verified": False,
                    "intent_at": datetime.now(UTC).isoformat(),
                }
                persist(patch)  # Durable exact xid BEFORE any DDL.
                context.update(patch)
                intent_sent = True
                session.sql(_transition_sql(statements, module))
                require(
                    read_catalog(session) == expected_tables
                    and row_proofs(session, live_tables) == before_rows,
                    "migration_transaction_postcondition_failed",
                )
                if module:
                    _record_module_migrations(session, module, applied)
                _require_public_schema_owner(session, public_schema_owner, standalone=False)
                patch = {
                    "precommit_verified": True,
                    "precommit_rows_sha256": digest(before_rows),
                    "precommit_plan_sha256": prepared["plan_sha256"],
                }
                persist(patch)  # Durable validated postconditions BEFORE COMMIT.
                context.update(patch)
                session.sql("COMMIT;")
            return self._reconcile(context)
        except Exception:
            if intent_sent:
                return self._reconcile(context)
            return {
                "state": "failed",
                "effect_possible": False,
                "error_code": "publication_migration_preflight_failed",
                "outcome_proof": {"kind": "preflight_no_dispatch"},
            }

    async def reconcile(self, prepared: dict[str, Any]) -> dict[str, Any]:
        return dict(await machine_effect(self._reconcile, prepared))

    def _reconcile(self, prepared: dict[str, Any]) -> dict[str, Any]:
        unknown = recovery_patch(None, precommit=False, schema_matches=False)
        try:
            xid = prepared.get("intent_xid")
            require(
                isinstance(xid, str) and re.fullmatch(r"[0-9]{1,20}", xid) is not None,
                "migration_xid_unavailable",
            )
            require(
                datetime.now(UTC) - datetime.fromisoformat(prepared["intent_at"])
                < timedelta(hours=1),
                "migration_xid_evidence_expired",
            )
            target, _ = self._target(prepared=prepared)
            require(target.identify() == prepared["storage"], "migration_recovery_identity_changed")
            with target.session() as session:
                session.sql(
                    "BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY; "
                    "SELECT pg_catalog.pg_advisory_xact_lock("
                    "pg_catalog.hashtext('omnia:project:roles:v1'));"
                )
                status = session.json(
                    "SELECT to_json(pg_catalog.pg_xact_status('" + cast(str, xid) + "'::xid8));"
                )
                if status == "committed":
                    _require_public_schema_owner(
                        session, _prepared_public_schema_owner(prepared), standalone=False,
                    )
                    if prepared.get("public_tables"):
                        applied = _ledger(session)
                        require(
                            all(
                                applied.get(path) == checksum
                                for path, checksum in prepared["pending_migrations"].items()
                            ),
                            "migration_module_ledger_changed",
                        )
                # Keep the roles lock until the no-owner schema observation finishes.
                matches = (
                    status == "committed"
                    and target.full_schema() == prepared["binding"]["target_schema_sha256"]
                )
                session.sql("ROLLBACK;")
            precommit = (
                prepared.get("precommit_verified") is True
                and prepared.get("precommit_plan_sha256") == prepared["plan_sha256"]
            )
            return recovery_patch(
                status, precommit=precommit, schema_matches=matches, xid=cast(str, xid)
            )
        except Exception:
            return unknown


def legacy_globals_hash(data: bytes) -> str:
    return legacy_schema_digest(data.decode("utf-8"))
