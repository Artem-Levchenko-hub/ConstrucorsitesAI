"""Docker Project Cell resource manager over an injected backend."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID, uuid4

import structlog

from yleum_orchestrator.core.cell_resources import (
    CellFenceRejected,
    CellIdentityConflict,
    CellIndeterminateOperation,
    CellResourceError,
    CellResourceNames,
    CellResourceProfile,
    LifecycleMutation,
    identity_labels,
)
from yleum_orchestrator.core.config import get_settings
from yleum_orchestrator.core.workspace_provider import (
    ProjectCellLeaseObservation,
    ReleaseEnvironmentExpectation,
    WorkspaceSpec,
)
from yleum_orchestrator.services.cell_admission import CellAdmissionGate, DockerHostCapacityReader
from yleum_orchestrator.services.cell_lock import WorkspaceOperationLock
from yleum_orchestrator.services.cell_reservations import CellCapacityReservationStore
from yleum_orchestrator.services.cell_state import (
    CellCredentialStore,
    CellStateStore,
    CellWorkspaceState,
)
from yleum_orchestrator.services.machine_recovery_environment import (
    RecoveryReleaseRefused,
    require_recorded_release_capture,
)

_log = structlog.get_logger("yleum_orchestrator.cell_capacity")

# Живым считается не только running: контейнер в created или restarting — это
# ячейка, которая прямо сейчас поднимается, и место у неё отбирать нельзя.
_LIVE_CONTAINER_STATES = frozenset({"running", "created", "restarting", "paused"})
_INTERRUPTED_CONTROLLER_PHASE = "running phase recovered as indeterminate"


_ALLOWED_HELPER_KINDS = frozenset(
    {
        "postgres-ownership",
        "postgres-init",
        "postgres-maintenance",
        "volume-read",
        "volume-write",
        "volume-delete",
        "volume-promote",
        "volume-clear",
        "postgres-volume-probe",
    }
)
_VOLUME_HELPER_PURPOSES = frozenset(
    {
        "volume-read",
        "volume-write",
        "volume-delete",
        "volume-promote",
        "volume-clear",
        "postgres-volume-probe",
    }
)
_SENSITIVE_ENV_KEY_MARKERS = (
    "PASSWORD",
    "SECRET",
    "TOKEN",
    "PRIVATE_KEY",
    "ACCESS_KEY",
    "DATABASE_URL",
)
_DRAFT_RUNTIME_KIND = "draft-runtime"
_DRAFT_RUNTIME_PORT = "3000/tcp"
_DRAFT_ENV_PATH = ".omnia/draft-env.sh"
_DRAFT_PORT_REGISTRY_FILENAME = ".cell-port-registry.json"
_DRAFT_PORT_LOCKS: dict[str, asyncio.Lock] = {}


def _is_sensitive_env_key(key: str) -> bool:
    normalized = key.upper()
    return any(marker in normalized for marker in _SENSITIVE_ENV_KEY_MARKERS)


def _draft_port_lock(path: Path) -> asyncio.Lock:
    key = str(path)
    lock = _DRAFT_PORT_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _DRAFT_PORT_LOCKS[key] = lock
    return lock


def _load_draft_port_registry(path: Path) -> dict[str, int]:
    if path.exists() is False:
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CellResourceError("draft port registry is invalid") from exc
    if not isinstance(payload, dict):
        raise CellResourceError("draft port registry is invalid")
    registry: dict[str, int] = {}
    for key, value in payload.items():
        try:
            UUID(key)
        except (AttributeError, TypeError, ValueError) as exc:
            raise CellResourceError("draft port registry is invalid") from exc
        if type(value) is not int or not 1 <= value <= 65535:
            raise CellResourceError("draft port registry is invalid")
        registry[key] = value
    return registry


def _save_draft_port_registry(path: Path, registry: dict[str, int]) -> None:
    temporary_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary_path.open("w", encoding="utf-8") as registry_file:
            registry_file.write(json.dumps(registry, indent=2, sort_keys=True))
            registry_file.flush()
            os.fsync(registry_file.fileno())
        os.replace(temporary_path, path)
    except OSError as exc:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise CellResourceError("draft port registry could not be saved") from exc


@dataclass(frozen=True, slots=True)
class DockerResourceRecord:
    resource_id: str
    name: str
    labels: dict[str, str]


@dataclass(frozen=True, slots=True)
class DockerNetworkRecord(DockerResourceRecord):
    internal: bool


@dataclass(frozen=True, slots=True)
class DockerVolumeRecord(DockerResourceRecord):
    files: dict[str, bytes]


@dataclass(frozen=True, slots=True)
class DockerContainerRecord(DockerResourceRecord):
    image: str
    user: str
    cap_add: list[str]
    cap_drop: list[str]
    read_only: bool
    privileged: bool
    security_opt: list[str]
    ports: dict[str, str]
    env: dict[str, str]
    volumes: tuple[str, ...]
    mounts: tuple[str, ...]
    network_names: tuple[str, ...]
    state: str
    helper: bool
    removed_in_finally: bool = False
    tmpfs: tuple[str, ...] = ("/tmp", "/run")
    pids_limit: int = 128
    memory_limit_bytes: int = 0
    cpu_quota: float = 0.0
    network_ipv4: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DockerContainerSpec:
    name: str
    image: str
    labels: dict[str, str]
    user: str
    cap_add: list[str]
    cap_drop: list[str]
    read_only: bool
    privileged: bool
    security_opt: list[str]
    ports: dict[str, str]
    env: dict[str, str]
    volumes: tuple[str, ...]
    mounts: tuple[str, ...]
    network_names: tuple[str, ...]
    helper: bool
    tmpfs: tuple[str, ...] = ("/tmp", "/run")
    pids_limit: int = 128
    memory_limit_bytes: int = 0
    cpu_quota: float = 0.0


@dataclass(frozen=True, slots=True)
class DockerCommandResult:
    exit_code: int
    output: str
    timed_out: bool = False
    start_timed_out: bool = False
    product_test_deferred: bool = False


@dataclass(frozen=True, slots=True)
class CellBundleHandle:
    workspace_id: UUID
    provider_ref: str
    state: str
    fencing_epoch: int
    resource_names: CellResourceNames


@dataclass(frozen=True, slots=True)
class CellBundleObservation:
    state: str
    identity_valid: bool
    containers: dict[str, bool]
    networks: dict[str, bool]
    volumes: dict[str, bool]
    detail: str
    lease_observation: ProjectCellLeaseObservation | None = None


@dataclass(frozen=True, slots=True)
class CellInventorySnapshot:
    retained_volume_names: tuple[str, ...]
    helper_container_ids: tuple[str, ...]
    secret_staging_volume_ids: tuple[str, ...]
    persistent_container_env_secret_matches: tuple[str, ...]


class CellDockerBackend(Protocol):
    async def begin_operation(self, operation_id: UUID) -> None: ...

    async def get_volume(self, name: str) -> DockerVolumeRecord | None: ...

    async def source_volume_identity(self, name: str) -> str: ...

    async def create_volume(self, name: str, labels: dict[str, str]) -> DockerVolumeRecord: ...

    async def remove_volume(self, name: str) -> None: ...

    async def list_workspace_volumes(self, workspace_id: UUID) -> list[DockerVolumeRecord]: ...

    async def read_volume_files(self, name: str) -> dict[str, bytes]: ...

    async def probe_postgres_volume_after_legacy_cleanup(self, name: str) -> bool: ...

    async def read_workspace_source_files(self, name: str) -> dict[str, bytes]: ...

    async def write_volume_files(self, name: str, files: dict[str, bytes]) -> None: ...

    async def delete_volume_paths(self, name: str, paths: tuple[str, ...]) -> None: ...

    async def promote_volume_directory(
        self,
        name: str,
        staging_prefix: str,
        final_prefix: str,
    ) -> None: ...

    async def clear_volume(self, name: str) -> None: ...

    async def get_network(self, name: str) -> DockerNetworkRecord | None: ...

    async def create_network(
        self,
        name: str,
        labels: dict[str, str],
        *,
        internal: bool,
    ) -> DockerNetworkRecord: ...

    async def remove_network(self, name: str) -> None: ...

    async def list_workspace_networks(self, workspace_id: UUID) -> list[DockerNetworkRecord]: ...

    async def get_container(self, name: str) -> DockerContainerRecord | None: ...

    async def create_container(self, spec: DockerContainerSpec) -> DockerContainerRecord: ...

    async def start_container(self, name: str) -> DockerContainerRecord: ...

    async def stop_container(self, name: str) -> None: ...

    async def remove_container(self, name: str) -> None: ...

    async def list_workspace_containers(
        self, workspace_id: UUID
    ) -> list[DockerContainerRecord]: ...

    async def postgres_dump(self, container_name: str, password: str) -> bytes: ...

    async def postgres_restore(self, container_name: str, dump: bytes, password: str) -> None: ...

    async def postgres_smoke_query(self, container_name: str, password: str) -> bool: ...

    async def read_container_logs(self, name: str, *, tail: int = 200) -> str: ...

    async def run_workspace_command(
        self,
        *,
        workspace_volume_name: str,
        agent_home_volume_name: str,
        labels: dict[str, str],
        image: str,
        command: str,
        internal_network_name: str,
        egress_network_name: str,
        environment: dict[str, str],
        timeout_seconds: int,
    ) -> DockerCommandResult: ...


@dataclass(slots=True)
class DockerCellResourceManager:
    profile: CellResourceProfile
    docker: CellDockerBackend
    admission_gate: CellAdmissionGate
    capacity_reader: DockerHostCapacityReader
    credential_store: CellCredentialStore
    state_store: CellStateStore
    operation_lock: WorkspaceOperationLock
    capacity_lock: WorkspaceOperationLock | None = None
    capacity_reservations: CellCapacityReservationStore | None = None
    namespace: str = "prod"
    # Сколько бронь живёт без единого запущенного контейнера, прежде чем её
    # отпустят. Запас на идущую операцию: она бронирует до того, как поднимет
    # контейнеры, и отбирать у неё место нельзя.
    idle_reservation_grace_seconds: int = 600
    draft_port_registry_path: str | None = None
    machine_runtime: Any | None = None
    shared_capacity_guest: bool = False

    async def ensure(self, spec: WorkspaceSpec, mutation: LifecycleMutation) -> CellBundleHandle:
        return await self._upsert_bundle(spec, mutation, wake_only=False)

    async def wake(self, workspace_id: UUID, mutation: LifecycleMutation) -> CellBundleHandle:
        state = self._require_state(workspace_id, active_operation_id=mutation.operation_id)
        if state.bundle_state == "degraded":
            raise CellResourceError("degraded bundle cannot wake")
        spec = self._spec_from_state(state)
        return await self._upsert_bundle(spec, mutation, wake_only=True)

    async def inspect_draft_runtime(self, workspace_id: UUID) -> DockerContainerRecord | None:
        state = self.state_store.load(workspace_id)
        if state is None or state.resource_names is None:
            return None
        return await self.docker.get_container(state.resource_names.draft_container_name())

    async def acquire_draft_preview_port(self, workspace_id: UUID) -> int:
        registry_path = self._draft_port_registry()
        async with _draft_port_lock(registry_path):
            registry = _load_draft_port_registry(registry_path)
            key = str(workspace_id)
            if key in registry:
                return registry[key]
            taken = set(registry.values())
            if self.namespace == "test":
                port_min, port_max = 3200, 3999
            else:
                settings = get_settings()
                port_min = int(settings.cell_draft_port_range_min)
                port_max = int(settings.cell_draft_port_range_max)
            for port in range(port_min, port_max + 1):
                if port in taken:
                    continue
                registry[key] = port
                _save_draft_port_registry(registry_path, registry)
                return port
        raise CellResourceError("no free draft preview port")

    async def ensure_draft_runtime(self, workspace_id: UUID) -> DockerContainerRecord:
        state = self._require_state(workspace_id)
        names = state.resource_names
        if names is None:
            raise CellResourceError("resource names missing")
        spec = self._spec_from_state(state)
        port = await self.acquire_draft_preview_port(workspace_id)
        credentials = self.credential_store.load_or_create(workspace_id)
        await self.docker.write_volume_files(
            names.agent_home_volume,
            {
                _DRAFT_ENV_PATH: self._draft_env_file_content(
                    workspace_id=workspace_id,
                    project_id=spec.project_id,
                    postgres_container=names.postgres_container,
                    redis_container=names.redis_container,
                    postgres_password=credentials.postgres_password,
                ).encode("utf-8")
            },
        )
        existing = await self.docker.get_container(names.draft_container_name())
        if existing is not None:
            self._verify_draft_container_record(existing, state)
        await self._remove_container_if_present(names.draft_container_name())
        await self.docker.create_container(
            self._steady_draft_spec(
                spec,
                names,
                port=port,
            )
        )
        return await self.docker.start_container(names.draft_container_name())

    async def pause_services(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None = None,
    ) -> None:
        async with self.operation_lock.hold(workspace_id):
            await self._pause_services_locked(
                workspace_id,
                mutation,
                checkpoint_ref=checkpoint_ref,
                record_operation=True,
            )

    async def release_generation(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        generation_run_id: UUID,
        require_environment_proof: ReleaseEnvironmentExpectation | None = None,
    ) -> CellBundleHandle:
        async with self.operation_lock.hold(workspace_id):
            from yleum_orchestrator.services.adaptation_recovery_barrier import (
                require_candidate_writers_allowed,
            )
            require_candidate_writers_allowed(self.state_store.root, workspace_id, action="release")
            from yleum_orchestrator.services.source_write_journal import require_source_writes_clear
            require_source_writes_clear(self.state_store.root, workspace_id)
            if (
                require_environment_proof is not None and mutation.request_digest
                != require_environment_proof.release_request_digest(workspace_id, generation_run_id)
            ):
                raise RecoveryReleaseRefused("capture_unproved")
            replay = (
                self._begun_strict_release(workspace_id, mutation, generation_run_id)
                if require_environment_proof is not None else None
            )
            state = replay if replay is not None else self._require_state(workspace_id)
            if state.project_id is None or state.owner_id is None:
                raise CellResourceError("workspace state missing immutable identity")
            existing = state.operation(mutation.operation_id)
            if existing is not None and existing.replay_completed_same_envelope(
                mutation.request_digest,
                mutation.fencing_epoch,
            ):
                if require_environment_proof is not None:
                    if (self.machine_runtime is None or existing.kind != "release"
                            or existing.generation_run_id != generation_run_id):
                        raise RecoveryReleaseRefused("capture_unproved")
                    require_recorded_release_capture(
                        self.machine_runtime.root, state, mutation, generation_run_id,
                        require_environment_proof,
                    )
                return CellBundleHandle(
                    workspace_id=workspace_id,
                    provider_ref=state.provider_ref or self._provider_ref(workspace_id),
                    state=state.bundle_state,
                    fencing_epoch=mutation.fencing_epoch,
                    resource_names=state.resource_names
                    or CellResourceNames.for_workspace(
                        workspace_id,
                        namespace="test" if self.namespace == "test" else "prod",
                    ),
                )
            spec = WorkspaceSpec(
                workspace_id=workspace_id,
                project_id=state.project_id,
                owner_id=state.owner_id,
                profile_version=state.profile_version,
                generation_run_id=generation_run_id,
            )
            if require_environment_proof is not None and self.machine_runtime is None:
                raise RecoveryReleaseRefused("inventory_unavailable")
            names = state.resource_names
            if names is None:
                raise CellResourceError("resource names missing")
            if replay is None:
                self._reject_unless_allowed(
                    state, mutation, allow_reconcile=False, recovery_action="release",
                )
                if self.machine_runtime is not None:
                    if state.active_generation_run_id != generation_run_id:
                        raise CellIdentityConflict("generation release identity mismatch")
                    options = {"retain_trusted": True, "generation_release": mutation}
                    if require_environment_proof is not None:
                        options["require_environment_proof"] = require_environment_proof
                    await self.machine_runtime.halt(state, **options)
            if require_environment_proof is not None:
                assert self.machine_runtime is not None
                require_recorded_release_capture(
                    self.machine_runtime.root, state, mutation, generation_run_id,
                    require_environment_proof,
                )
            if replay is None:
                await self.stateful_begin_or_replay(
                    spec, mutation, kind="release", names=names,
                )
            else:
                self._assert_profile_version(state.profile_version)
            released = self.state_store.release_generation(
                workspace_id,
                mutation,
                generation_run_id=generation_run_id,
            )
            return CellBundleHandle(
                workspace_id=workspace_id,
                provider_ref=released.provider_ref or self._provider_ref(workspace_id),
                state=released.bundle_state,
                fencing_epoch=mutation.fencing_epoch,
                resource_names=names,
            )

    def _begun_strict_release(
        self, workspace_id: UUID, mutation: LifecycleMutation, run_id: UUID,
    ) -> CellWorkspaceState | None:
        state = self.state_store.load(workspace_id)
        if state is None or (
            state.last_operation_id, state.fencing_epoch, state.active_generation_run_id,
            state.active_generation_fencing_epoch,
        ) != (mutation.operation_id, mutation.fencing_epoch, run_id, mutation.fencing_epoch - 1):
            return None
        operation = state.operation(mutation.operation_id)
        if operation is None or (
            operation.kind, operation.request_digest, operation.fencing_epoch,
            operation.generation_run_id,
        ) != ("release", mutation.request_digest, mutation.fencing_epoch, run_id):
            return None
        if (operation.status, operation.phase) == ("running", "planned") or (
            (operation.status, operation.phase, operation.detail)
            == ("indeterminate", "indeterminate", _INTERRUPTED_CONTROLLER_PHASE)
        ):
            # The release only begins after halt, so validation of the original
            # capture is sufficient to commit its missing terminal transition.
            return state
        return None

    async def pause_services_without_lock(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None,
        record_operation: bool,
    ) -> None:
        await self._pause_services_locked(
            workspace_id,
            mutation,
            checkpoint_ref=checkpoint_ref,
            record_operation=record_operation,
        )

    async def destroy_compute(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None = None,
    ) -> None:
        async with self.operation_lock.hold(workspace_id):
            await self._destroy_compute_locked(
                workspace_id,
                mutation,
                checkpoint_ref=checkpoint_ref,
                record_operation=True,
            )

    async def destroy_compute_without_lock(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None,
        record_operation: bool,
        capture: bool = True,
    ) -> None:
        await self._destroy_compute_locked(
            workspace_id,
            mutation,
            checkpoint_ref=checkpoint_ref,
            record_operation=record_operation,
            capture=capture,
        )

    async def assert_uncreated_workspace(self, workspace_id: UUID) -> None:
        """Prove absence without fabricating controller identity or adopting resources."""
        if self.state_store.load(workspace_id) is not None:
            raise CellIdentityConflict("workspace controller state unexpectedly exists")
        if self._capacity_reservation_store().load(workspace_id) is not None:
            raise CellIdentityConflict("uncreated workspace retains capacity reservation")
        for records in (
            await self.docker.list_workspace_containers(workspace_id),
            await self.docker.list_workspace_volumes(workspace_id),
            await self.docker.list_workspace_networks(workspace_id),
        ):
            if records:
                raise CellIdentityConflict("workspace resources exist without controller identity")
        # Labels may be absent on a conflicting object. Check both known namespaces.
        for namespace in ("prod", "test"):
            names = CellResourceNames.for_workspace(workspace_id, namespace=namespace)
            stem = (
                "omnia-machine-test-" if namespace == "test" else "omnia-machine-"
            ) + workspace_id.hex
            for name in (
                names.workspace_volume,
                names.agent_home_volume,
                names.postgres_volume,
                names.redis_volume,
                names.checkpoint_volume,
                stem + "-app-postgres-data",
                stem + "-home",
                stem + "-logs",
            ):
                if await self.docker.get_volume(name) is not None:
                    raise CellIdentityConflict(
                        "named workspace volume exists without controller identity"
                    )
            for name in (
                names.postgres_container,
                names.redis_container,
                names.draft_container_name(),
                *[
                    stem + "-" + suffix
                    for suffix in (
                        "dev",
                        "project-postgres",
                        "guard",
                        "proxy",
                        "gateway",
                        "max-core",
                    )
                ],
            ):
                if await self.docker.get_container(name) is not None:
                    raise CellIdentityConflict(
                        "named workspace compute exists without controller identity"
                    )
            for name in (names.internal_network, names.egress_network, stem + "-public"):
                if await self.docker.get_network(name) is not None:
                    raise CellIdentityConflict(
                        "named workspace network exists without controller identity"
                    )
        if self.machine_runtime is not None and self.machine_runtime.exists(workspace_id):
            raise CellIdentityConflict("portable machine exists without controller identity")

    async def inspect_by_workspace(self, workspace_id: UUID) -> CellBundleObservation:
        state = self.state_store.load(workspace_id)
        if state is None or state.resource_names is None:
            return CellBundleObservation(
                state="retained",
                identity_valid=False,
                containers={},
                networks={},
                volumes={},
                detail="workspace state not found",
            )
        return await self._observe_state(state)

    async def inspect_by_project(self, project_id: UUID) -> CellBundleObservation:
        # An owner-only preview uses the same product identity at the app
        # boundary. Project-wide inspection must continue to select the owner cell.
        members = self.state_store.root.parent / "owner-checkpoint-members"
        state = next(
            (item for item in self.state_store.all_states() if item.project_id == project_id
             and not (members / f"{item.workspace_id}.json").exists()),
            None,
        )
        if state is None or state.resource_names is None:
            return CellBundleObservation(
                state="retained",
                identity_valid=False,
                containers={},
                networks={},
                volumes={},
                detail="workspace state not found",
            )
        return await self._observe_state(state)

    async def reconcile(
        self, workspace_id: UUID, mutation: LifecycleMutation
    ) -> CellBundleObservation:
        async with self.operation_lock.hold(workspace_id):
            state = self._prepared_state(workspace_id)
            if state is None:
                await self.recover_capacity_reservations(
                    now=datetime.now(UTC),
                    workspace_id=workspace_id,
                )
                return CellBundleObservation(
                    state="retained",
                    # No state is an uncreated cell, not a proven ownership
                    # conflict. A repair ensure still preflights every named
                    # Docker resource before it can create or adopt anything.
                    identity_valid=True,
                    containers={},
                    networks={},
                    volumes={},
                    detail="workspace state not found",
                )
            self._assert_profile_version(state.profile_version)
            self._reject_unless_allowed(state, mutation, allow_reconcile=True)
            reconcile_generation_run_id = self._reconcile_generation_run_id(state)
            capacity_lock = self.capacity_lock or self.operation_lock
            async with capacity_lock.hold_named("host-capacity-admission"):
                reservation = self._capacity_reservation_store().load(workspace_id)
                if reservation is not None:
                    self._capacity_reservation_store().rebind(workspace_id, mutation)
                elif state.bundle_state == "resources_ready":
                    self._capacity_reservation_store().reserve(
                        workspace_id,
                        mutation,
                        profile=self.profile,
                        snapshot=self.capacity_reader.read(),
                        admission_gate=self.admission_gate,
                        running_bundle=True,
                    )
            await self.stateful_begin_or_replay(
                self._spec_from_state(
                    state,
                    generation_run_id=reconcile_generation_run_id,
                ),
                mutation,
                kind="reconcile",
                names=state.resource_names,
            )
            observation = await self._observe_state(state)
            if observation.identity_valid is False:
                raise CellIdentityConflict(observation.detail)
            helpers_observed = any(
                item.helper for item in await self.docker.list_workspace_containers(workspace_id)
            )
            leaked_resources = await self._remove_leaked_ephemera(
                workspace_id, state.resource_names
            )
            detail = observation.detail
            if leaked_resources:
                detail = "leaked ephemera removed"
            if state.bundle_state == "resources_ready" and observation.state != "resources_ready":
                self.state_store.mark_degraded(
                    workspace_id,
                    mutation,
                    kind="reconcile",
                    detail=detail or "ready bundle missing compute",
                )
                async with capacity_lock.hold_named("host-capacity-admission"):
                    if self._observation_has_material_resources(observation):
                        self._confirm_or_restore_capacity(workspace_id, mutation)
                    else:
                        self._release_capacity(workspace_id, mutation)
                return CellBundleObservation(
                    state="degraded",
                    identity_valid=True,
                    containers=observation.containers,
                    networks=observation.networks,
                    volumes=observation.volumes,
                    detail=detail or "ready bundle missing compute",
                )
            self.state_store.complete(
                workspace_id,
                mutation,
                phase="completed",
                provider_ref=self._provider_ref(workspace_id),
                bundle_state=observation.state,
                detail=detail,
            )
            async with capacity_lock.hold_named("host-capacity-admission"):
                if observation.state == "resources_ready" or (
                    observation.state == "partial"
                    and self._observation_has_material_resources(observation)
                ):
                    self._confirm_or_restore_capacity(workspace_id, mutation)
                else:
                    self._release_capacity(workspace_id, mutation)
            from dataclasses import replace

            return replace(
                observation,
                lease_observation=await self._lease_observation_locked(
                    workspace_id, mutation, helpers_observed=helpers_observed
                ),
            )

    async def _lease_observation_locked(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        helpers_observed: bool,
    ) -> ProjectCellLeaseObservation | None:
        from yleum_orchestrator.services.source_write_journal import require_source_writes_clear

        state = self.state_store.load(workspace_id)
        if (
            state is None
            or state.project_id is None
            or state.owner_id is None
            or state.fencing_epoch != mutation.fencing_epoch
            or state.last_operation_id != mutation.operation_id
        ):
            return None
        quiescent = False
        if (
            not helpers_observed
            and state.active_generation_run_id is None
            and self.machine_runtime is not None
            and all(item.status in {"completed", "failed"} for item in state.operations)
        ):
            try:
                require_source_writes_clear(self.state_store.root, workspace_id)
                quiescent = await self.machine_runtime.lease_quiescent(state)
            except (CellResourceError, ValueError, OSError):
                quiescent = False
        if self.state_store.load(workspace_id) != state:
            raise CellIdentityConflict("lease observation changed")
        return ProjectCellLeaseObservation(
            version=1,
            workspace_id=workspace_id,
            project_id=state.project_id,
            owner_id=state.owner_id,
            operation_id=mutation.operation_id,
            request_digest=mutation.request_digest,
            fencing_epoch=mutation.fencing_epoch,
            active_generation_run_id=state.active_generation_run_id,
            active_generation_fencing_epoch=state.active_generation_fencing_epoch,
            quiescent=quiescent,
        )

    async def _upsert_bundle(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        *,
        wake_only: bool,
    ) -> CellBundleHandle:
        async with self.operation_lock.hold(spec.workspace_id):
            from yleum_orchestrator.services.adaptation_recovery_barrier import (
                require_candidate_writers_allowed,
            )
            require_candidate_writers_allowed(self.state_store.root, spec.workspace_id)
            from yleum_orchestrator.services.source_write_journal import require_source_writes_clear
            require_source_writes_clear(self.state_store.root, spec.workspace_id)
            capacity_lock = self.capacity_lock or self.operation_lock
            async with capacity_lock.hold_named("host-capacity-admission"):
                return await self._upsert_bundle_locked(spec, mutation, wake_only=wake_only)

    async def _upsert_bundle_locked(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        *,
        wake_only: bool,
    ) -> CellBundleHandle:
        from yleum_orchestrator.services.cell_deletion import require_workspace_not_deleted

        require_workspace_not_deleted(self.profile.state_path, spec.workspace_id)
        await self._recover_capacity_reservations_locked(now=datetime.now(UTC))
        self._assert_profile_version(spec.profile_version)
        state = self._prepared_state(
            spec.workspace_id,
            active_operation_id=mutation.operation_id,
        )
        if state is not None:
            self._verify_spec_matches_state(state, spec)
        names = self._resource_names_for_spec(spec, state)
        startup_contract = (
            not wake_only and spec.generation_run_id is not None
            and (state is None or not any(
                row.generation_run_id == spec.generation_run_id for row in state.operations
            ))
        )
        if startup_contract:
            from yleum_orchestrator.services.machine_startup import require_startup_history_clear

            if state is not None and (
                state.active_generation_run_id is not None
                or any(row.status not in {"completed", "failed"} for row in state.operations)
            ):
                raise CellIdentityConflict("startup predecessor remains unresolved")
            try:
                require_startup_history_clear(self.state_store.root, spec.workspace_id)
            except CellResourceError as exc:
                # This ensure has not started a mutation. A bound pre-effect
                # conflict keeps the existing hold out of capacity reconciliation.
                raise CellIdentityConflict(str(exc)) from exc
        await self._preflight_named_resources(spec, names)
        replay = None
        if state is not None:
            replay = self._replay_if_completed(state, mutation)
            if replay is None:
                self._reject_unless_allowed(state, mutation, allow_reconcile=False)
        existing_bundle = await self._bundle_exists(names)
        running_bundle = await self._bundle_running(names)
        reservation_store = self._capacity_reservation_store()
        reservation = reservation_store.load(spec.workspace_id)
        latest = state.operation(state.last_operation_id) if state is not None else None
        recovered_capacity = (
            not wake_only
            and state is not None
            and state.phase == "completed"
            and state.bundle_state in {"partial", "degraded"}
            and latest is not None
            and latest.kind == "reconcile"
            and latest.fencing_epoch == state.fencing_epoch
            and latest.generation_run_id == spec.generation_run_id
            and spec.generation_run_id is not None
            and reservation is not None
            and reservation.status == "confirmed"
            and reservation.fencing_epoch == state.fencing_epoch
        )
        if recovered_capacity:
            reservation_store.rebind(spec.workspace_id, mutation)
        else:
            reservation_store.reserve(
                spec.workspace_id,
                mutation,
                profile=self.profile,
                snapshot=self.capacity_reader.read(),
                admission_gate=self.admission_gate,
                running_bundle=running_bundle,
            )
        if replay is not None:
            return replay

        provider_ref = self._provider_ref(spec.workspace_id)
        try:
            credentials = self.credential_store.load_or_create(spec.workspace_id)
            if self.machine_runtime is not None and state is not None:
                await self.machine_runtime.halt(state)
            await self.stateful_begin_or_replay(
                spec, mutation, kind="wake" if wake_only else "ensure", names=names,
                startup_contract=startup_contract,
            )
            await self.docker.begin_operation(mutation.operation_id)
            await self._ensure_volumes(spec, mutation, names)
            await self._ensure_networks(spec, mutation, names)
            await self._ensure_postgres_initialized(
                spec, mutation, names, credentials.postgres_password
            )
            await self._ensure_sidecars(spec, mutation, names)
            if startup_contract:
                require_startup_history_clear(self.state_store.root, spec.workspace_id)
            completed = self.state_store.complete(
                spec.workspace_id,
                mutation,
                phase="completed",
                provider_ref=provider_ref,
                bundle_state="resources_ready",
            )
            self._capacity_reservation_store().confirm(spec.workspace_id, mutation)
            return CellBundleHandle(
                workspace_id=spec.workspace_id,
                provider_ref=provider_ref,
                state="resources_ready",
                fencing_epoch=mutation.fencing_epoch,
                resource_names=completed.resource_names or names,
            )
        except asyncio.CancelledError:
            if self.state_store.load(spec.workspace_id) is not None:
                self.state_store.mark_indeterminate(
                    spec.workspace_id,
                    mutation=mutation,
                    detail="bundle mutation cancelled",
                )
            elif not existing_bundle:
                self._capacity_reservation_store().release(spec.workspace_id, mutation)
            raise
        except Exception as exc:
            if self.state_store.load(spec.workspace_id) is not None:
                self.state_store.mark_indeterminate(
                    spec.workspace_id,
                    mutation=mutation,
                    detail=str(exc),
                )
            elif not existing_bundle:
                self._capacity_reservation_store().release(spec.workspace_id, mutation)
            raise

    async def stateful_begin_or_replay(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        *,
        kind: str,
        names: CellResourceNames | None = None,
        checkpoint_ref: str | None = None,
        startup_contract: bool = False,
    ) -> CellWorkspaceState:
        self._assert_profile_version(spec.profile_version)
        state = self._prepared_state(
            spec.workspace_id,
            active_operation_id=mutation.operation_id,
        )
        if state is not None:
            self._verify_spec_matches_state(state, spec)
            replay = self._replay_if_completed(state, mutation)
            if replay is not None:
                return state
        return self.state_store.begin(
            spec,
            mutation,
            kind=kind,
            phase="planned",
            resource_names=names
            or CellResourceNames.for_workspace(
                spec.workspace_id,
                namespace="test" if self.namespace == "test" else "prod",
            ),
            expected_resources=self._expected_resources(
                names
                or CellResourceNames.for_workspace(
                    spec.workspace_id,
                    namespace="test" if self.namespace == "test" else "prod",
                )
            ),
            checkpoint_ref=checkpoint_ref,
            startup_contract=startup_contract,
        )

    async def state_store_advance(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        phase: str,
        detail: str | None = None,
    ) -> CellWorkspaceState:
        state = self._require_state(workspace_id, active_operation_id=mutation.operation_id)
        names = state.resource_names
        return self.state_store.advance(
            workspace_id,
            mutation,
            phase=phase,
            observed_resources=self._expected_resources(names) if names is not None else None,
            bundle_state=state.bundle_state,
            detail=detail,
        )

    async def prepare_control_operation(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        kind: str,
        checkpoint_ref: str | None = None,
    ) -> CellWorkspaceState:
        state = self._require_state(
            workspace_id,
            active_operation_id=mutation.operation_id,
        )
        names = state.resource_names
        if names is None:
            raise CellResourceError("resource names missing")
        spec = self._spec_from_state(state)
        self._assert_profile_version(spec.profile_version)
        await self._preflight_named_resources(spec, names)
        self._reject_unless_allowed(state, mutation, allow_reconcile=False)
        capacity_lock = self.capacity_lock or self.operation_lock
        async with capacity_lock.hold_named("host-capacity-admission"):
            self._capacity_reservation_store().rebind(workspace_id, mutation)
        await self.stateful_begin_or_replay(
            spec,
            mutation,
            kind=kind,
            names=names,
            checkpoint_ref=checkpoint_ref,
        )
        return state

    def _capacity_reservation_store(self) -> CellCapacityReservationStore:
        if self.capacity_reservations is None:
            self.capacity_reservations = CellCapacityReservationStore(
                self.state_store.root.parent / f"{self.state_store.root.name}-capacity-reservations"
            )
        return self.capacity_reservations

    def _confirm_or_restore_capacity(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
    ) -> None:
        store = self._capacity_reservation_store()
        if store.load(workspace_id) is None:
            store.reserve(
                workspace_id,
                mutation,
                profile=self.profile,
                snapshot=self.capacity_reader.read(),
                admission_gate=self.admission_gate,
                running_bundle=True,
            )
            return
        store.confirm(workspace_id, mutation)

    async def recover_capacity_reservations(
        self,
        *,
        now: datetime | None = None,
        workspace_id: UUID | None = None,
    ) -> int:
        capacity_lock = self.capacity_lock or self.operation_lock
        async with capacity_lock.hold_named("host-capacity-admission"):
            return await self._recover_capacity_reservations_locked(
                now=now or datetime.now(UTC),
                workspace_id=workspace_id,
            )

    async def _recover_capacity_reservations_locked(
        self,
        *,
        now: datetime,
        workspace_id: UUID | None = None,
    ) -> int:
        recovered = 0
        store = self._capacity_reservation_store()
        # Only the primary controller may reclaim unowned reservations.
        expired = () if self.shared_capacity_guest else store.expired_provisionals(now=now)
        for reservation in expired:
            if workspace_id is not None and reservation.workspace_id != workspace_id:
                continue
            if self.state_store.load(reservation.workspace_id) is not None:
                continue
            marker = (
                Path(self.profile.state_path).parent
                / "cell-publications"
                / "identities"
                / f"{reservation.workspace_id}.json"
            )
            if marker.exists() or marker.is_symlink():
                continue
            containers = await self.docker.list_workspace_containers(reservation.workspace_id)
            if containers:
                continue
            store.release(reservation.workspace_id, reservation.mutation)
            recovered += 1
        recovered += await self._release_idle_reservations_locked(
            now=now, workspace_id=workspace_id
        )
        return recovered

    async def _release_idle_reservations_locked(
        self,
        *,
        now: datetime,
        workspace_id: UUID | None = None,
    ) -> int:
        """Отпустить бронь, за которой не стоит ни один живой контейнер.

        Пауза ячейки бронь отпускает — это есть в коде давно. Но если ячейка
        остановилась НЕ через паузу (упала операция, перезагрузили сервер), её
        запись остаётся, и хост считает занятыми ядра, которых никто не ест.
        26.09.2026 так и было: канарейка мониторинга стояла с 23.09 с отметкой
        «операция не удалась», контейнеры лежали, а 3.2 ядра числились за ней —
        и владелец не мог создать приложение на почти пустой машине.

        Отпускаем осторожно, только когда все условия сошлись:
          * бронь подтверждена и старше льготного срока (идущая операция могла
            ещё не поднять контейнеры — её трогать нельзя);
          * у ячейки нет НИ ОДНОГО контейнера в состоянии running;
          * последняя операция завершилась (или состояния нет вовсе): на
            промежуточной фазе ячейка как раз поднимается;
          * это не опубликованное приложение (у него своя отметка).

        Разбуженная ячейка проходит допуск заново — ровно как после паузы.
        """

        store = self._capacity_reservation_store()
        grace = timedelta(seconds=self.idle_reservation_grace_seconds)
        released = 0
        for reservation in store.all():
            if workspace_id is not None and reservation.workspace_id != workspace_id:
                continue
            if reservation.status != "confirmed":
                continue
            if reservation.workload != "runtime":
                # Проверочный кандидат (кандидат отката, адаптация) бронирует
                # место РАНЬШЕ, чем поднимает контейнеры, и несколько минут может
                # не иметь ни одного запущенного. Отобрать у него бронь — значит
                # уронить адаптацию отказом «не хватило ядер», который укажет не
                # туда. У него отдельный бюджет и свой путь освобождения, поэтому
                # сверка его не касается вовсе (предупреждение пришло со стороны
                # откатов, и оно про живой случай, а не про теорию).
                continue
            if now - reservation.created_at < grace:
                # Отсчёт идёт от создания брони, а не от последней записи о
                # состоянии: медленное поднятие контейнеров не должно выводить
                # ячейку за льготный срок.
                continue
            state = self.state_store.load(reservation.workspace_id)
            if self.shared_capacity_guest and state is None:
                continue
            if state is not None and state.phase not in ("completed", "failed"):
                continue
            marker = (
                Path(self.profile.state_path).parent
                / "cell-publications"
                / "identities"
                / f"{reservation.workspace_id}.json"
            )
            if marker.exists() or marker.is_symlink():
                continue
            containers = await self.docker.list_workspace_containers(reservation.workspace_id)
            if any(container.state in _LIVE_CONTAINER_STATES for container in containers):
                continue
            store.release(reservation.workspace_id, reservation.mutation)
            released += 1
            _log.info(
                "capacity.idle_reservation_released",
                workspace_id=str(reservation.workspace_id),
                cpu_cores=reservation.cpu_cores,
                memory_bytes=reservation.memory_bytes,
                reason="ни один контейнер ячейки не запущен",
            )
        return released

    def _release_capacity(self, workspace_id: UUID, mutation: LifecycleMutation) -> None:
        store = self._capacity_reservation_store()
        if store.load(workspace_id) is not None:
            store.release(workspace_id, mutation)

    async def _ensure_volumes(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        names: CellResourceNames,
    ) -> None:
        for kind, volume_name in (
            ("workspace", names.workspace_volume),
            ("agent-home", names.agent_home_volume),
            ("postgres", names.postgres_volume),
            ("redis", names.redis_volume),
            ("checkpoints", names.checkpoint_volume),
        ):
            await self._ensure_volume(volume_name, identity_labels(spec, kind))
        await self.state_store_advance(spec.workspace_id, mutation, phase="volumes_created")

    async def _ensure_networks(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        names: CellResourceNames,
    ) -> None:
        await self._ensure_network(
            names.internal_network, identity_labels(spec, "internal"), internal=True
        )
        await self._ensure_network(
            names.egress_network, identity_labels(spec, "egress"), internal=True
        )
        await self.state_store_advance(spec.workspace_id, mutation, phase="networks_created")

    async def _ensure_postgres_initialized(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        names: CellResourceNames,
        password: str,
    ) -> None:
        postgres_volume = await self._require_volume(names.postgres_volume)
        self._verify_volume_record(postgres_volume, identity_labels(spec, "postgres"))
        if await self.docker.probe_postgres_volume_after_legacy_cleanup(names.postgres_volume):
            await self.state_store_advance(
                spec.workspace_id, mutation, phase="postgres_initialized"
            )
            return

        temp_secret_volume = names.secret_staging_volume_name(
            mutation.operation_id, "postgres-init"
        )
        await self._ensure_volume(temp_secret_volume, identity_labels(spec, "secret-staging"))
        helper_names = [
            names.helper_container_name("postgres-ownership", mutation.operation_id),
            names.helper_container_name("postgres-init", mutation.operation_id),
        ]
        try:
            await self.docker.write_volume_files(
                temp_secret_volume, {"postgres-password.txt": password.encode("utf-8")}
            )
            await self.docker.create_container(
                DockerContainerSpec(
                    name=helper_names[0],
                    image=self.profile.postgres_image,
                    labels=identity_labels(spec, "postgres-ownership"),
                    user="0:0",
                    cap_add=["CHOWN"],
                    cap_drop=["ALL"],
                    read_only=True,
                    privileged=False,
                    security_opt=["no-new-privileges:true"],
                    ports={},
                    env={},
                    volumes=(names.postgres_volume,),
                    mounts=(),
                    network_names=(),
                    helper=True,
                )
            )
            await self.docker.create_container(
                DockerContainerSpec(
                    name=helper_names[1],
                    image=self.profile.postgres_image,
                    labels=identity_labels(spec, "postgres-init"),
                    user="postgres",
                    cap_add=[],
                    cap_drop=["ALL"],
                    read_only=True,
                    privileged=False,
                    security_opt=["no-new-privileges:true"],
                    ports={},
                    env={},
                    volumes=(names.postgres_volume, temp_secret_volume),
                    mounts=("/run/secrets/postgres-password.txt",),
                    network_names=(),
                    helper=True,
                )
            )
        finally:
            for helper_name in helper_names:
                await self._remove_container_if_present(helper_name)
            await self._remove_volume_if_present(temp_secret_volume)
        await self.state_store_advance(spec.workspace_id, mutation, phase="postgres_initialized")

    async def _ensure_sidecars(
        self,
        spec: WorkspaceSpec,
        mutation: LifecycleMutation,
        names: CellResourceNames,
    ) -> None:
        postgres = await self.docker.get_container(names.postgres_container)
        if postgres is None:
            await self.docker.create_container(
                self._steady_postgres_spec(spec, names),
            )
        else:
            self._verify_container_record(postgres, self._steady_postgres_spec(spec, names))
        redis = await self.docker.get_container(names.redis_container)
        if redis is None:
            await self.docker.create_container(
                self._steady_redis_spec(spec, names),
            )
        else:
            self._verify_container_record(redis, self._steady_redis_spec(spec, names))
        await self.docker.start_container(names.postgres_container)
        await self.docker.start_container(names.redis_container)
        if await self.docker.get_container(names.draft_container_name()) is not None:
            await self.ensure_draft_runtime(spec.workspace_id)
        await self.state_store_advance(spec.workspace_id, mutation, phase="sidecars_started")

    async def _observe_state(self, state: CellWorkspaceState) -> CellBundleObservation:
        names = state.resource_names
        if names is None:
            return CellBundleObservation(
                state="retained",
                identity_valid=False,
                containers={},
                networks={},
                volumes={},
                detail="resource names missing",
            )
        identity_valid = True
        identity_errors: list[str] = []
        volume_presence: dict[str, bool] = {}
        network_presence: dict[str, bool] = {}
        container_presence: dict[str, bool] = {}

        for kind, volume_name in (
            ("workspace", names.workspace_volume),
            ("agent-home", names.agent_home_volume),
            ("postgres", names.postgres_volume),
            ("redis", names.redis_volume),
            ("checkpoints", names.checkpoint_volume),
        ):
            volume_record = await self.docker.get_volume(volume_name)
            volume_presence[kind] = volume_record is not None
            if volume_record is not None:
                try:
                    self._verify_volume_record(volume_record, self._state_labels(state, kind))
                except CellIdentityConflict:
                    identity_valid = False
                    identity_errors.append(f"volume:{kind}")

        for kind, network_name in (
            ("internal", names.internal_network),
            ("egress", names.egress_network),
        ):
            network_record = await self.docker.get_network(network_name)
            network_presence[kind] = network_record is not None
            if network_record is not None:
                try:
                    self._verify_network_record(
                        network_record,
                        self._state_labels(state, kind),
                        internal=True,
                    )
                except CellIdentityConflict:
                    identity_valid = False
                    identity_errors.append(f"network:{kind}")

        for kind, container_name in (
            ("postgres", names.postgres_container),
            ("redis", names.redis_container),
        ):
            container_record = await self.docker.get_container(container_name)
            container_presence[kind] = (
                container_record is not None and container_record.state == "running"
            )
            if container_record is not None:
                expected = (
                    self._steady_postgres_spec(self._spec_from_state(state), names)
                    if kind == "postgres"
                    else self._steady_redis_spec(self._spec_from_state(state), names)
                )
                try:
                    self._verify_container_record(container_record, expected)
                except CellIdentityConflict as exc:
                    identity_valid = False
                    identity_errors.append(f"container:{kind}:{exc}")

        if identity_valid is False:
            return CellBundleObservation(
                state="partial",
                identity_valid=False,
                containers=container_presence,
                networks=network_presence,
                volumes=volume_presence,
                detail=(
                    "resource identity mismatch: " + ",".join(identity_errors)
                    if identity_errors
                    else "resource identity mismatch"
                ),
            )

        if (
            all(container_presence.values())
            and all(network_presence.values())
            and all(volume_presence.values())
        ):
            return CellBundleObservation(
                state="resources_ready",
                identity_valid=True,
                containers=container_presence,
                networks=network_presence,
                volumes=volume_presence,
                detail="bundle ready",
            )
        if all(volume_presence.values()) and not any(container_presence.values()):
            state_name = "retained" if not any(network_presence.values()) else "resources_paused"
            return CellBundleObservation(
                state=state_name,
                identity_valid=True,
                containers=container_presence,
                networks=network_presence,
                volumes=volume_presence,
                detail="compute missing or paused",
            )
        return CellBundleObservation(
            state="partial",
            identity_valid=True,
            containers=container_presence,
            networks=network_presence,
            volumes=volume_presence,
            detail="bundle partially materialized",
        )

    async def inventory_for_workspace(self, workspace_id: UUID) -> CellInventorySnapshot:
        volumes = await self.docker.list_workspace_volumes(workspace_id)
        containers = await self.docker.list_workspace_containers(workspace_id)
        helper_ids = tuple(
            item.resource_id
            for item in containers
            if item.helper and item.removed_in_finally is False
        )
        staging_ids = tuple(
            item.resource_id
            for item in volumes
            if item.labels.get("omnia.resource_kind") == "secret-staging"
        )
        env_secret_matches: list[str] = []
        for item in containers:
            if item.helper:
                continue
            for key in item.env:
                if _is_sensitive_env_key(key):
                    env_secret_matches.append(item.name)
                    break
        retained = tuple(
            item.name
            for item in volumes
            if item.labels.get("omnia.resource_kind")
            in {"workspace", "agent-home", "postgres", "redis", "checkpoints"}
        )
        return CellInventorySnapshot(
            retained_volume_names=retained,
            helper_container_ids=helper_ids,
            secret_staging_volume_ids=staging_ids,
            persistent_container_env_secret_matches=tuple(env_secret_matches),
        )

    async def _remove_leaked_ephemera(
        self,
        workspace_id: UUID,
        names: CellResourceNames | None,
    ) -> list[str]:
        removed: list[str] = []
        state = self.state_store.load(workspace_id)
        spec = (
            self._spec_from_state(state)
            if state is not None and state.project_id is not None and state.owner_id is not None
            else None
        )
        for record in await self.docker.list_workspace_containers(workspace_id):
            if not record.helper:
                continue
            if (
                spec is None
                or names is None
                or self._is_expected_helper_container(record, spec, names) is False
            ):
                continue
            await self.docker.remove_container(record.name)
            removed.append(record.name)
        for volume_record in await self.docker.list_workspace_volumes(workspace_id):
            if (
                spec is None
                or names is None
                or self._is_expected_secret_staging_volume(volume_record, spec, names) is False
            ):
                continue
            await self.docker.remove_volume(volume_record.name)
            removed.append(volume_record.name)
        return removed

    async def _bundle_exists(self, names: CellResourceNames) -> bool:
        targets = (
            list(names.retained_volumes)
            + list(names.networks)
            + [
                names.postgres_container,
                names.redis_container,
            ]
        )
        for name in targets:
            if await self.docker.get_volume(name) is not None:
                return True
            if await self.docker.get_network(name) is not None:
                return True
            if await self.docker.get_container(name) is not None:
                return True
        return False

    async def _bundle_running(self, names: CellResourceNames) -> bool:
        postgres = await self.docker.get_container(names.postgres_container)
        redis = await self.docker.get_container(names.redis_container)
        return bool(
            postgres is not None
            and redis is not None
            and postgres.state == "running"
            and redis.state == "running"
        )

    async def _ensure_volume(self, name: str, labels: dict[str, str]) -> DockerVolumeRecord:
        existing = await self.docker.get_volume(name)
        if existing is not None:
            self._verify_volume_record(existing, labels)
            return existing
        return await self.docker.create_volume(name, labels)

    async def _ensure_network(
        self,
        name: str,
        labels: dict[str, str],
        *,
        internal: bool,
    ) -> DockerNetworkRecord:
        existing = await self.docker.get_network(name)
        if existing is not None:
            self._verify_network_record(existing, labels, internal=internal)
            return existing
        return await self.docker.create_network(name, labels, internal=internal)

    async def _require_volume(self, name: str) -> DockerVolumeRecord:
        record = await self.docker.get_volume(name)
        if record is None:
            raise CellResourceError(f"missing volume: {name}")
        return record

    def _draft_port_registry(self) -> Path:
        if self.draft_port_registry_path:
            return Path(self.draft_port_registry_path)
        if self.namespace == "test":
            return self.state_store.root.parent / _DRAFT_PORT_REGISTRY_FILENAME
        return Path(get_settings().projects_root) / _DRAFT_PORT_REGISTRY_FILENAME

    async def _release_draft_preview_port(self, workspace_id: UUID) -> None:
        registry_path = self._draft_port_registry()
        async with _draft_port_lock(registry_path):
            registry = _load_draft_port_registry(registry_path)
            if registry.pop(str(workspace_id), None) is None:
                return
            _save_draft_port_registry(registry_path, registry)

    @staticmethod
    def _draft_auth_secret(postgres_password: str) -> str:
        return sha256(f"omnia-cell-draft-auth:{postgres_password}".encode()).hexdigest()

    def _draft_env_file_content(
        self,
        *,
        workspace_id: UUID,
        project_id: UUID,
        postgres_container: str,
        redis_container: str,
        postgres_password: str,
    ) -> str:
        _ = workspace_id
        database_url = (
            f"postgresql://postgres:{postgres_password}@{postgres_container}:5432/postgres"
        )
        payload = {
            "AUTH_SECRET": self._draft_auth_secret(postgres_password),
            "OMNIA_PROJECT_ID": str(project_id),
            "DATABASE_URL": database_url,
            "PGHOST": postgres_container,
            "PGPORT": "5432",
            "PGUSER": "postgres",
            "PGPASSWORD": postgres_password,
            "PGDATABASE": "postgres",
            "REDIS_URL": f"redis://{redis_container}:6379/0",
        }
        return "".join(f"export {key}={shlex.quote(value)}\n" for key, value in payload.items())

    async def _stop_if_present(self, name: str) -> None:
        if await self.docker.get_container(name) is not None:
            await self.docker.stop_container(name)

    async def _remove_container_if_present(self, name: str) -> None:
        if await self.docker.get_container(name) is not None:
            await self.docker.remove_container(name)

    async def _remove_volume_if_present(self, name: str) -> None:
        if await self.docker.get_volume(name) is not None:
            await self.docker.remove_volume(name)

    async def _remove_network_if_present(self, name: str) -> None:
        if await self.docker.get_network(name) is not None:
            await self.docker.remove_network(name)

    def _replay_if_completed(
        self,
        state: CellWorkspaceState,
        mutation: LifecycleMutation,
    ) -> CellBundleHandle | None:
        operation = state.operation(mutation.operation_id)
        if operation is None:
            return None
        if operation.status != "completed":
            return None
        if operation.replay_completed_same_envelope(
            mutation.request_digest, mutation.fencing_epoch
        ):
            names = state.resource_names
            if names is None:
                raise CellResourceError("completed operation missing resource names")
            return CellBundleHandle(
                workspace_id=state.workspace_id,
                provider_ref=state.provider_ref or self._provider_ref(state.workspace_id),
                state=state.bundle_state,
                fencing_epoch=state.fencing_epoch,
                resource_names=names,
            )
        raise CellFenceRejected("replay envelope mismatch")

    def _reject_unless_allowed(
        self,
        state: CellWorkspaceState,
        mutation: LifecycleMutation,
        *,
        allow_reconcile: bool,
        recovery_action: str | None = None,
    ) -> None:
        from yleum_orchestrator.services.adaptation_recovery_barrier import (
            require_candidate_writers_allowed,
        )
        require_candidate_writers_allowed(
            self.state_store.root, state.workspace_id, action=recovery_action,
        )
        from yleum_orchestrator.services.machine_identity import is_portable_workspace

        if self.machine_runtime is None and is_portable_workspace(
            self.state_store.root, state.workspace_id
        ):
            raise CellResourceError(
                "portable machine provider is unavailable; lifecycle transition is blocked"
            )
        if mutation.fencing_epoch < state.fencing_epoch:
            raise CellFenceRejected("stale fencing epoch")
        if state.phase == "indeterminate" and allow_reconcile is False:
            raise CellIndeterminateOperation("indeterminate operation requires reconcile")
        if (
            state.phase == "indeterminate"
            and allow_reconcile
            and mutation.fencing_epoch <= state.fencing_epoch
        ):
            raise CellFenceRejected("reconcile requires higher fencing epoch")
        if mutation.fencing_epoch == state.fencing_epoch and state.last_operation_id is not None:
            if mutation.operation_id != state.last_operation_id:
                raise CellFenceRejected("epoch already consumed by another operation")

    def _prepared_state(
        self,
        workspace_id: UUID,
        *,
        active_operation_id: UUID | None = None,
    ) -> CellWorkspaceState | None:
        state = self.state_store.load(workspace_id)
        if state is None:
            return None
        latest = (
            state.operation(state.last_operation_id)
            if state.last_operation_id is not None
            else None
        )
        if (
            latest is not None
            and latest.status == "running"
            and latest.operation_id == active_operation_id
        ):
            return state
        if latest is not None and latest.status == "running":
            return self.state_store.mark_indeterminate(
                workspace_id,
                detail=_INTERRUPTED_CONTROLLER_PHASE,
            )
        return state

    def _require_state(
        self,
        workspace_id: UUID,
        *,
        active_operation_id: UUID | None = None,
    ) -> CellWorkspaceState:
        state = self._prepared_state(
            workspace_id,
            active_operation_id=active_operation_id,
        )
        if state is None:
            raise CellResourceError(f"workspace state missing: {workspace_id}")
        return state

    def _expected_resources(self, names: CellResourceNames | None) -> dict[str, str] | None:
        if names is None:
            return None
        return {
            "internal_network": names.internal_network,
            "egress_network": names.egress_network,
            "workspace_volume": names.workspace_volume,
            "agent_home_volume": names.agent_home_volume,
            "postgres_volume": names.postgres_volume,
            "redis_volume": names.redis_volume,
            "checkpoint_volume": names.checkpoint_volume,
            "postgres_container": names.postgres_container,
            "redis_container": names.redis_container,
        }

    def _steady_postgres_spec(
        self,
        spec: WorkspaceSpec,
        names: CellResourceNames,
    ) -> DockerContainerSpec:
        return DockerContainerSpec(
            name=names.postgres_container,
            image=self.profile.postgres_image,
            labels=identity_labels(spec, "postgres"),
            user="postgres",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={},
            env={},
            volumes=(names.postgres_volume,),
            mounts=(),
            network_names=(names.internal_network,),
            helper=False,
            memory_limit_bytes=self.profile.postgres_memory_bytes,
            cpu_quota=self.profile.postgres_cpu_cores,
        )

    def _steady_redis_spec(
        self,
        spec: WorkspaceSpec,
        names: CellResourceNames,
    ) -> DockerContainerSpec:
        return DockerContainerSpec(
            name=names.redis_container,
            image=self.profile.redis_image,
            labels=identity_labels(spec, "redis"),
            user="redis",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={},
            env={},
            volumes=(names.redis_volume,),
            mounts=(),
            network_names=(names.internal_network,),
            helper=False,
            memory_limit_bytes=self.profile.redis_memory_bytes,
            cpu_quota=self.profile.redis_cpu_cores,
        )

    def _draft_runtime_memory_limit_bytes(self) -> int:
        return self.profile.draft_memory_bytes

    def _draft_runtime_cpu_quota(self) -> float:
        return self.profile.draft_cpu_cores

    def _steady_draft_spec(
        self,
        spec: WorkspaceSpec,
        names: CellResourceNames,
        *,
        port: int,
    ) -> DockerContainerSpec:
        return DockerContainerSpec(
            name=names.draft_container_name(),
            image="omnia-template-max-miniapp-nextjs:dev",
            labels=identity_labels(spec, _DRAFT_RUNTIME_KIND),
            user="0:0",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={_DRAFT_RUNTIME_PORT: f"127.0.0.1:{port}"},
            env={
                "HOME": "/root",
                "CI": "1",
                "NODE_ENV": "development",
                "HOSTNAME": "0.0.0.0",
                "PORT": "3000",
                "OMNIA_PROJECT_ID": str(spec.project_id),
                "OMNIA_DRAFT_ENV_FILE": f"/root/{_DRAFT_ENV_PATH}",
                "COREPACK_HOME": "/home/node/.cache/node/corepack",
                "COREPACK_ENABLE_NETWORK": "0",
            },
            volumes=(names.workspace_volume, names.agent_home_volume),
            mounts=(),
            network_names=(names.internal_network,),
            helper=False,
            tmpfs=("/tmp", "/run", "/work"),
            memory_limit_bytes=self._draft_runtime_memory_limit_bytes(),
            cpu_quota=self._draft_runtime_cpu_quota(),
        )

    def _provider_ref(self, workspace_id: UUID) -> str:
        return f"docker-owner-canary:{workspace_id}"

    def _verify_spec_matches_state(
        self,
        state: CellWorkspaceState,
        spec: WorkspaceSpec,
    ) -> None:
        self._assert_profile_version(state.profile_version)
        self._assert_profile_version(spec.profile_version)
        if state.matches_spec_identity(spec) is False:
            raise CellIdentityConflict("workspace immutable identity mismatch")

    def _resource_names_for_spec(
        self,
        spec: WorkspaceSpec,
        state: CellWorkspaceState | None,
    ) -> CellResourceNames:
        names = CellResourceNames.for_workspace(
            spec.workspace_id,
            namespace="test" if self.namespace == "test" else "prod",
        )
        if state is not None and state.resource_names is not None and state.resource_names != names:
            raise CellIdentityConflict("workspace resource_names mismatch")
        if state is not None and state.resource_names is not None:
            return state.resource_names
        return names

    def _spec_from_state(
        self,
        state: CellWorkspaceState,
        *,
        generation_run_id: UUID | None = None,
    ) -> WorkspaceSpec:
        if state.project_id is None or state.owner_id is None:
            raise CellResourceError("workspace state missing immutable identity")
        return WorkspaceSpec(
            workspace_id=state.workspace_id,
            project_id=state.project_id,
            owner_id=state.owner_id,
            profile_version=state.profile_version,
            generation_run_id=generation_run_id,
        )

    @staticmethod
    def _reconcile_generation_run_id(state: CellWorkspaceState) -> UUID | None:
        if state.active_generation_run_id is not None:
            return state.active_generation_run_id
        latest = state.operation(state.last_operation_id)
        if (
            state.phase == "indeterminate"
            and latest is not None
            and latest.status == "indeterminate"
            and latest.kind in {"ensure", "reconcile"}
        ):
            return latest.generation_run_id
        return None

    @staticmethod
    def _observation_has_material_resources(observation: CellBundleObservation) -> bool:
        return any(
            any(resources.values())
            for resources in (
                observation.containers,
                observation.networks,
                observation.volumes,
            )
        )

    def _state_labels(self, state: CellWorkspaceState, resource_kind: str) -> dict[str, str]:
        spec = self._spec_from_state(state)
        return identity_labels(spec, resource_kind)

    @staticmethod
    def _helper_labels(spec: WorkspaceSpec, resource_kind: str) -> dict[str, str]:
        labels = identity_labels(spec, resource_kind)
        labels["omnia.helper"] = "true"
        return labels

    async def _pause_services_locked(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None,
        record_operation: bool,
    ) -> None:
        state = self._prepared_state(
            workspace_id,
            active_operation_id=mutation.operation_id,
        )
        if state is None:
            return
        names = state.resource_names
        assert names is not None
        spec = self._spec_from_state(state)
        self._assert_profile_version(spec.profile_version)
        await self._preflight_named_resources(spec, names)
        self._reject_unless_allowed(state, mutation, allow_reconcile=False)
        capacity_lock = self.capacity_lock or self.operation_lock
        if record_operation:
            async with capacity_lock.hold_named("host-capacity-admission"):
                self._capacity_reservation_store().rebind(workspace_id, mutation)
            await self.stateful_begin_or_replay(
                spec,
                mutation,
                kind="pause",
                checkpoint_ref=checkpoint_ref,
            )
        try:
            if record_operation:
                await self.state_store_advance(workspace_id, mutation, phase="planned")
            if self.machine_runtime is not None:
                await self.machine_runtime.halt(state)
            await self._stop_if_present(names.draft_container_name())
            await self._stop_if_present(names.postgres_container)
            await self._stop_if_present(names.redis_container)
            if record_operation:
                self.state_store.complete(
                    workspace_id,
                    mutation,
                    phase="completed",
                    provider_ref=self._provider_ref(workspace_id),
                    bundle_state="resources_paused",
                )
            else:
                self.state_store.set_bundle_state(
                    workspace_id,
                    bundle_state="resources_paused",
                )
            async with capacity_lock.hold_named("host-capacity-admission"):
                self._release_capacity(workspace_id, mutation)
        except asyncio.CancelledError:
            if record_operation:
                self.state_store.mark_indeterminate(
                    workspace_id, mutation=mutation, detail="pause cancelled"
                )
            raise
        except Exception as exc:
            if record_operation:
                self.state_store.mark_indeterminate(
                    workspace_id, mutation=mutation, detail=str(exc)
                )
            raise

    async def _destroy_compute_locked(
        self,
        workspace_id: UUID,
        mutation: LifecycleMutation,
        *,
        checkpoint_ref: str | None,
        record_operation: bool,
        capture: bool = True,
    ) -> None:
        state = self._prepared_state(
            workspace_id,
            active_operation_id=mutation.operation_id,
        )
        if state is None:
            return
        spec = self._spec_from_state(state)
        self._assert_profile_version(spec.profile_version)
        self._reject_unless_allowed(
            state, mutation, allow_reconcile=False, recovery_action="destroy",
        )
        names = state.resource_names
        assert names is not None
        await self._preflight_named_resources(spec, names)
        capacity_lock = self.capacity_lock or self.operation_lock
        if record_operation:
            async with capacity_lock.hold_named("host-capacity-admission"):
                self._capacity_reservation_store().rebind(workspace_id, mutation)
            await self.stateful_begin_or_replay(
                spec,
                mutation,
                kind="destroy",
                checkpoint_ref=checkpoint_ref,
            )
        try:
            if record_operation:
                await self.state_store_advance(
                    workspace_id,
                    mutation,
                    phase="containers_removed",
                )
            if self.machine_runtime is not None:
                if capture:
                    await self.machine_runtime.halt(state, remove_network=True)
                else:
                    await self.machine_runtime.halt(state, remove_network=True, capture=False)
            await self._remove_container_if_present(names.draft_container_name())
            await self._remove_container_if_present(names.postgres_container)
            await self._remove_container_if_present(names.redis_container)
            if record_operation:
                await self.state_store_advance(
                    workspace_id,
                    mutation,
                    phase="networks_removed",
                )
            await self._remove_network_if_present(names.internal_network)
            await self._remove_network_if_present(names.egress_network)
            await self._release_draft_preview_port(workspace_id)
            if record_operation:
                self.state_store.complete(
                    workspace_id,
                    mutation,
                    phase="completed",
                    provider_ref=self._provider_ref(workspace_id),
                    bundle_state="retained",
                )
            else:
                self.state_store.set_bundle_state(
                    workspace_id,
                    bundle_state="retained",
                )
            async with capacity_lock.hold_named("host-capacity-admission"):
                self._release_capacity(workspace_id, mutation)
        except asyncio.CancelledError:
            if record_operation:
                self.state_store.mark_indeterminate(
                    workspace_id,
                    mutation=mutation,
                    detail="destroy cancelled",
                )
            raise
        except Exception as exc:
            if record_operation:
                self.state_store.mark_indeterminate(
                    workspace_id, mutation=mutation, detail=str(exc)
                )
            raise

    async def _preflight_named_resources(
        self,
        spec: WorkspaceSpec,
        names: CellResourceNames,
    ) -> None:
        for kind, volume_name in (
            ("workspace", names.workspace_volume),
            ("agent-home", names.agent_home_volume),
            ("postgres", names.postgres_volume),
            ("redis", names.redis_volume),
            ("checkpoints", names.checkpoint_volume),
        ):
            volume = await self.docker.get_volume(volume_name)
            if volume is not None:
                self._verify_volume_record(volume, identity_labels(spec, kind))
        for kind, network_name in (
            ("internal", names.internal_network),
            ("egress", names.egress_network),
        ):
            network = await self.docker.get_network(network_name)
            if network is not None:
                self._verify_network_record(
                    network,
                    identity_labels(spec, kind),
                    internal=True,
                )
        postgres = await self.docker.get_container(names.postgres_container)
        if postgres is not None:
            self._verify_container_record(postgres, self._steady_postgres_spec(spec, names))
        redis = await self.docker.get_container(names.redis_container)
        if redis is not None:
            self._verify_container_record(redis, self._steady_redis_spec(spec, names))
        draft = await self.docker.get_container(names.draft_container_name())
        if draft is not None:
            self._verify_draft_container_record(
                draft,
                self._require_state(spec.workspace_id),
            )

    def _verify_labels(self, actual: dict[str, str], expected: dict[str, str]) -> None:
        if not self._labels_match(actual, expected):
            raise CellIdentityConflict("resource identity mismatch")

    def _verify_volume_record(
        self,
        record: DockerVolumeRecord,
        labels: dict[str, str],
    ) -> None:
        self._verify_labels(record.labels, labels)

    def _verify_network_record(
        self,
        record: DockerNetworkRecord,
        labels: dict[str, str],
        *,
        internal: bool,
    ) -> None:
        self._verify_labels(record.labels, labels)
        if record.internal is not internal:
            raise CellIdentityConflict("resource identity mismatch")

    def _verify_container_record(
        self,
        record: DockerContainerRecord,
        expected: DockerContainerSpec,
    ) -> None:
        self._verify_labels(record.labels, expected.labels)
        if record.image != expected.image:
            raise CellIdentityConflict("resource identity mismatch:image")
        if record.user != expected.user:
            raise CellIdentityConflict("resource identity mismatch:user")
        if sorted(record.cap_add) != sorted(expected.cap_add):
            raise CellIdentityConflict("resource identity mismatch:cap_add")
        if sorted(record.cap_drop) != sorted(expected.cap_drop):
            raise CellIdentityConflict("resource identity mismatch:cap_drop")
        if record.read_only is not expected.read_only:
            raise CellIdentityConflict("resource identity mismatch:read_only")
        if record.privileged is not expected.privileged:
            raise CellIdentityConflict("resource identity mismatch:privileged")
        if sorted(record.security_opt) != sorted(expected.security_opt):
            raise CellIdentityConflict("resource identity mismatch:security_opt")
        if record.ports != expected.ports:
            raise CellIdentityConflict("resource identity mismatch:ports")
        if any(record.env.get(key) != value for key, value in expected.env.items()):
            raise CellIdentityConflict("resource identity mismatch:env")
        unexpected_sensitive_env = set(record.env) - set(expected.env)
        if any(_is_sensitive_env_key(key) for key in unexpected_sensitive_env):
            raise CellIdentityConflict("resource identity mismatch:env")
        if sorted(record.volumes) != sorted(expected.volumes):
            raise CellIdentityConflict("resource identity mismatch:volumes")
        # ``record.mounts`` contains host bind destinations only. Project Cell
        # resources are allowed named volumes and tmpfs, never host bind mounts.
        if record.mounts:
            raise CellIdentityConflict("resource identity mismatch:bind_mounts")
        if sorted(record.network_names) != sorted(expected.network_names):
            raise CellIdentityConflict("resource identity mismatch:network_names")
        if record.helper is not expected.helper:
            raise CellIdentityConflict("resource identity mismatch:helper")
        expected_tmpfs = set(expected.tmpfs)
        if expected.labels.get("omnia.resource_kind", "").startswith("postgres"):
            expected_tmpfs.update({"/var/run/postgresql", "/var/lib/postgresql/data"})
        if set(record.tmpfs) != expected_tmpfs:
            raise CellIdentityConflict("resource identity mismatch:tmpfs")
        if record.pids_limit != expected.pids_limit:
            raise CellIdentityConflict("resource identity mismatch:pids_limit")
        if record.memory_limit_bytes != expected.memory_limit_bytes:
            raise CellIdentityConflict("resource identity mismatch:memory_limit")
        if abs(record.cpu_quota - expected.cpu_quota) > 0.001:
            raise CellIdentityConflict("resource identity mismatch:cpu_quota")

    def _verify_draft_container_record(
        self,
        record: DockerContainerRecord,
        state: CellWorkspaceState,
    ) -> None:
        names = state.resource_names
        if names is None:
            raise CellIdentityConflict("resource identity mismatch:missing_names")
        expected = self._steady_draft_spec(
            self._spec_from_state(state),
            names,
            port=1,
        )
        self._verify_labels(record.labels, expected.labels)
        if record.image != expected.image:
            raise CellIdentityConflict("resource identity mismatch:image")
        if record.user != expected.user:
            raise CellIdentityConflict("resource identity mismatch:user")
        if sorted(record.cap_add) != sorted(expected.cap_add):
            raise CellIdentityConflict("resource identity mismatch:cap_add")
        if sorted(record.cap_drop) != sorted(expected.cap_drop):
            raise CellIdentityConflict("resource identity mismatch:cap_drop")
        if record.read_only is not expected.read_only:
            raise CellIdentityConflict("resource identity mismatch:read_only")
        if record.privileged is not expected.privileged:
            raise CellIdentityConflict("resource identity mismatch:privileged")
        if sorted(record.security_opt) != sorted(expected.security_opt):
            raise CellIdentityConflict("resource identity mismatch:security_opt")
        if record.ports.keys() != {_DRAFT_RUNTIME_PORT}:
            raise CellIdentityConflict("resource identity mismatch:ports")
        binding = record.ports.get(_DRAFT_RUNTIME_PORT, "")
        binding_port = binding.removeprefix("127.0.0.1:")
        if binding.startswith("127.0.0.1:") is False or binding_port.isdigit() is False:
            raise CellIdentityConflict("resource identity mismatch:ports")
        if any(record.env.get(key) != value for key, value in expected.env.items()):
            raise CellIdentityConflict("resource identity mismatch:env")
        if any(_is_sensitive_env_key(key) for key in (set(record.env) - set(expected.env))):
            raise CellIdentityConflict("resource identity mismatch:env")
        if sorted(record.volumes) != sorted(expected.volumes):
            raise CellIdentityConflict("resource identity mismatch:volumes")
        if record.mounts:
            raise CellIdentityConflict("resource identity mismatch:bind_mounts")
        if sorted(record.network_names) != sorted(expected.network_names):
            raise CellIdentityConflict("resource identity mismatch:network_names")
        if record.helper is not expected.helper:
            raise CellIdentityConflict("resource identity mismatch:helper")
        if set(record.tmpfs) != set(expected.tmpfs):
            raise CellIdentityConflict("resource identity mismatch:tmpfs")
        if record.pids_limit != expected.pids_limit:
            raise CellIdentityConflict("resource identity mismatch:pids_limit")
        if record.memory_limit_bytes != expected.memory_limit_bytes:
            raise CellIdentityConflict("resource identity mismatch:memory_limit")
        if abs(record.cpu_quota - expected.cpu_quota) > 0.001:
            raise CellIdentityConflict("resource identity mismatch:cpu_quota")

    def _assert_profile_version(self, profile_version: str) -> None:
        if profile_version != self.profile.profile_version:
            raise CellIdentityConflict("workspace profile version mismatch")

    def _is_expected_helper_container(
        self,
        record: DockerContainerRecord,
        spec: WorkspaceSpec,
        names: CellResourceNames,
    ) -> bool:
        kind = record.labels.get("omnia.resource_kind")
        if kind not in _ALLOWED_HELPER_KINDS:
            return False
        if self._labels_match(record.labels, self._helper_labels(spec, kind)) is False:
            return False
        stem = names.postgres_container.rsplit("-postgres", 1)[0]
        if kind in {"postgres-ownership", "postgres-init", "postgres-maintenance"}:
            return self._matches_operation_name(record.name, f"{stem}-{kind}-")
        for source_name in names.retained_volumes:
            prefix = source_name[:48].rstrip("-")
            helper_stem = f"{prefix}-{kind}"
            if record.name == helper_stem:
                return True
            # New volume helpers belong to individual requests. Retain support
            # for legacy fixed names, but accept only our exact UUID-hex suffix.
            request_prefix = f"{helper_stem}-"
            if record.name.startswith(request_prefix):
                suffix = record.name.removeprefix(request_prefix)
                if len(suffix) == 32 and all(char in "0123456789abcdef" for char in suffix):
                    return True
        return False

    def _is_expected_secret_staging_volume(
        self,
        record: DockerVolumeRecord,
        spec: WorkspaceSpec,
        names: CellResourceNames,
    ) -> bool:
        if self._labels_match(record.labels, identity_labels(spec, "secret-staging")) is False:
            return False
        stem = names.postgres_container.rsplit("-postgres", 1)[0]
        return self._matches_operation_name(record.name, f"{stem}-secret-")

    @staticmethod
    def _matches_operation_name(name: str, prefix: str) -> bool:
        if name.startswith(prefix) is False:
            return False
        suffix = name.rsplit("-", 1)[-1]
        return len(suffix) == 12 and all(char in "0123456789abcdef" for char in suffix)

    @staticmethod
    def _labels_match(actual: dict[str, str], expected: dict[str, str]) -> bool:
        return all(actual.get(key) == value for key, value in expected.items())
