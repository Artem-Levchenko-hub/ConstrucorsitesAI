"""Docker implementation of the project-owned persistent development machine.

All Docker identities/options come from the controller. Only argv, guest cwd,
service ports and named project volume requests come from the manifest.
"""

from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import os
import re
import shlex
import socket
import tarfile
import tempfile
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import quote
from uuid import UUID, uuid4

import docker  # type: ignore[import-untyped]

from yleum_orchestrator.core.cell_resources import (
    PINNED_MACHINE_IMAGE,
    CellIdentityConflict,
    CellResourceError,
)
from yleum_orchestrator.core.project_machine import MachineManifest, MachineService
from yleum_orchestrator.services.generation_reader_inventory import (
    dispatch_command_start,
    reader_dispatch,
    require_if_configured,
)
from yleum_orchestrator.services.machine_egress import GuardPolicy
from yleum_orchestrator.services.machine_environment import MachineEnvironmentRef
from yleum_orchestrator.services.machine_network_allocation import (
    choose_subnet,
    create_pool_network,
)
from yleum_orchestrator.services.machine_npm_seed import npm_seed_directory
from yleum_orchestrator.services.machine_pnpm_install import pnpm_install_command
from yleum_orchestrator.services.machine_startup import (
    EnvironmentIdentity,
    MachineInventoryUnavailable,
    StartupJournal,
    require_restoration_startup_clear,
    restoration_recovery_completion,
    startup_incarnation,
)
from yleum_orchestrator.services.project_database_credentials import ProjectDatabaseCredentials
from yleum_orchestrator.services.project_machine import (
    machine_remaining_seconds,
    sync_controller_parent_chain,
    write_controller_json,
)
from yleum_orchestrator.services.studio_origins import platform_api_url

_PIN = PINNED_MACHINE_IMAGE
_PROJECT_POSTGRES_HOST = "127.0.0.1"
_PROJECT_POSTGRES_PORT = 5432
_PROJECT_POSTGRES_DB = "postgres"
_PROJECT_POSTGRES_USER = "postgres"
_PROJECT_POSTGRES_DATA = "/var/lib/postgresql/data"
_USERLAND_CAPS = [
    "CHOWN",
    "DAC_OVERRIDE",
    "FOWNER",
    "FSETID",
    "SETUID",
    "SETGID",
    "SETFCAP",
    "KILL",
    "NET_BIND_SERVICE",
    "SYS_CHROOT",
]
_LOG_LIMIT = 24000
_ENVIRONMENT_INVENTORY_LIMIT = 1024 * 1024
_ENVIRONMENT_REVISION = "project-machine-environment-v4-disk-temp"

_ENVIRONMENT_INVENTORY_SCRIPT = r"""
import json,subprocess
commands=[
 ["dpkg-query","-W","-f=${Package}=${Version}\\n"],
 ["python3","-m","pip","freeze","--all"],
 ["node","--version"],
 ["corepack","--version"],
 ["pnpm","--version"],
]
rows=[]
for command in commands:
 try:
  result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                        text=True,timeout=30,check=False)
  output="\\n".join(sorted(line.strip() for line in result.stdout.splitlines() if line.strip()))
  rows.append({"command":command,"exit_code":result.returncode,"output":output})
 except Exception as exc:
  rows.append({"command":command,"error":type(exc).__name__})
print(json.dumps(rows,sort_keys=True,separators=(",",":")))
"""

# A Docker exec survives the HTTP request. Output is drained continuously but
# only a bounded tail is retained; long-running descendants remain in the same
# container cgroup and cannot survive remove/lease transfer.
_PROCESS_ENVIRONMENT = r"""
def process_environment(home='/root'):
    env=os.environ.copy()
    default=home+'/.cache/yleum/tmp'
    selected=env.get('TMPDIR')
    if (selected and selected!=default) or (not selected and (env.get('TMP') or env.get('TEMP'))):
        return env
    # The home is an existing project-owned disk volume. Do not use the small
    # RAM-backed /tmp for package/browser archives, or follow guest symlinks.
    fd=os.open(home,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        for part in ('.cache','yleum','tmp'):
            try:os.mkdir(part,mode=0o700,dir_fd=fd)
            except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd)
            fd=child
    finally:os.close(fd)
    env['TMPDIR']=default
    return env
"""

_EXEC_WRAPPER = "import json,os,subprocess,sys\n" + _PROCESS_ENVIRONMENT + r"""
argv,cwd,log,pidfile=json.loads(sys.argv[1])
env=process_environment()
open(log,'wb').close()
p=subprocess.Popen(argv,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                   start_new_session=True,env=env)
with open(pidfile,'w') as f: f.write(str(p.pid))
tail=b''
while True:
    chunk=p.stdout.read1(8192)
    if not chunk: break
    tail=(tail+chunk)[-24000:]
    with open(log,'wb') as f: f.write(tail)
sys.exit(p.wait())
"""

_SERVICE_WRAPPER = "import json,os,subprocess,sys,time\n" + _PROCESS_ENVIRONMENT + r"""
argv,cwd,log,restart=json.loads(sys.argv[1])
env=process_environment()
open(log,'wb').close()
attempt=0
while True:
    p=subprocess.Popen(argv,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=env)
    tail=b''
    while True:
        chunk=p.stdout.read1(8192)
        if not chunk: break
        tail=(tail+chunk)[-24000:]
        with open(log,'wb') as f: f.write(tail)
    code=p.wait()
    if restart=='never' or (restart=='on-failure' and code==0) or attempt>=5: sys.exit(code)
    attempt+=1
    time.sleep(min(2**attempt,30))
"""


def _archive_file(name: str, content: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        entry = tarfile.TarInfo(name)
        entry.size = len(content)
        entry.mode = 0o600
        archive.addfile(entry, io.BytesIO(content))
    return buffer.getvalue()


@dataclass
class DockerMachineBackend:
    development_npm_bootstrap: ClassVar[bool] = True

    client: Any
    workspace_id: UUID
    project_id: UUID
    owner_id: UUID
    root: Path
    internal_network: str
    workspace_volume: str
    base_image: str
    guard_image: str
    postgres_image: str
    project_postgres_password: str
    project_postgres_memory_bytes: int
    project_postgres_cpu_cores: float
    network_pool: str
    denied_cidrs: tuple[str, ...]
    cpu_cores: float
    memory_bytes: int
    disk_bytes: int
    pids: int
    resource_profile_version: str = "docker-owner-cell-resources-v1"
    namespace: str = "prod"
    project_credentials: ProjectDatabaseCredentials | None = None

    def __post_init__(self) -> None:
        if (
            not _PIN.fullmatch(self.base_image)
            or not _PIN.fullmatch(self.guard_image)
            or not _PIN.fullmatch(self.postgres_image)
        ):
            raise ValueError("machine, guard and postgres images must be digest pinned")
        if not self.denied_cidrs:
            raise ValueError("machine public host/platform destination denies are required")
        if not self.project_postgres_password:
            raise ValueError("project postgres password is required")
        if self.project_postgres_memory_bytes <= 0 or self.project_postgres_cpu_cores <= 0:
            raise ValueError("project postgres resource limits must be positive")
        for cidr in self.denied_cidrs:
            ipaddress.ip_network(cidr)
        choose_subnet(self.network_pool, [], str(self.workspace_id))

    @property
    def stem(self) -> str:
        prefix = "omnia-machine-test" if self.namespace == "test" else "omnia-machine"
        return f"{prefix}-{self.workspace_id.hex}"

    @property
    def machine_name(self) -> str:
        return self.stem + "-dev"

    @property
    def project_postgres_name(self) -> str:
        return self.stem + "-project-postgres"

    @property
    def project_postgres_volume(self) -> str:
        legacy = self.stem + "-app-postgres-data"
        if getattr(self, "_resolving_database_volume", False):
            return legacy
        self._resolving_database_volume = True
        try:
            active = self._metadata().get("active_database_volume")
        finally:
            self._resolving_database_volume = False
        if active is None:
            return legacy
        if active == legacy:
            return legacy
        if (
            not isinstance(active, str)
            or re.fullmatch(re.escape(self.stem) + r"-db-[0-9a-f]{32}", active) is None
        ):
            raise CellIdentityConflict("invalid active database volume identity")
        return active

    @property
    def pnpm_cache_volume(self) -> str:
        return self.stem + "-data-omnia-pnpm-store"

    @property
    def corepack_cache_volume(self) -> str:
        return self.stem + "-data-omnia-corepack"

    @property
    def next_cache_volume(self) -> str:
        cache_key = self._metadata().get("next_cache_key")
        if not isinstance(cache_key, str) or re.fullmatch(r"[0-9a-f]{24}", cache_key) is None:
            cache_key = hashlib.sha256(
                f"{self.base_image}:{self.resource_profile_version}".encode()
            ).hexdigest()[:24]
        return self.stem + "-data-omnia-next-" + cache_key

    def configure_cache_identity(
        self,
        *,
        dependency_digest: str,
        build_config_digest: str,
        manifest_digest: str,
    ) -> None:
        values = (dependency_digest, build_config_digest, manifest_digest)
        if any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in values):
            raise ValueError("cache identity requires lowercase sha256 digests")
        cache_key = hashlib.sha256(
            json.dumps(
                {
                    "base_image": self.base_image,
                    "build_config": build_config_digest,
                    "dependencies": dependency_digest,
                    "manifest": manifest_digest,
                    "profile": self.resource_profile_version,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()[:24]
        metadata = self._metadata()
        metadata["next_cache_key"] = cache_key
        write_controller_json(self.metadata_path, metadata)

    @property
    def metadata_path(self) -> Path:
        return self.root / str(self.workspace_id) / "docker.json"

    def _metadata(self) -> dict[str, Any]:
        from yleum_orchestrator.services.cell_state import _read_plain_json_file

        if not self.metadata_path.exists():
            return {"services": {}, "exec_logs": {}, "exec_pids": {}}
        payload = _read_plain_json_file(self.metadata_path)
        payload.setdefault("services", {})
        payload.setdefault("exec_logs", {})
        payload.setdefault("exec_pids", {})
        return payload

    def labels(self, kind: str) -> dict[str, str]:
        return {
            "omnia.managed": "true",
            "omnia.project_machine": "true",
            "omnia.workspace_id": str(self.workspace_id),
            "omnia.project_id": str(self.project_id),
            "omnia.owner_id": str(self.owner_id),
            "omnia.resource_kind": kind,
            "omnia.namespace": self.namespace,
        }

    def _lookup(self, collection: Any, name: str, kind: str) -> Any | None:
        try:
            resource = collection.get(name)
        except docker.errors.NotFound:
            return None
        labels = (
            resource.attrs.get("Config", {}).get("Labels") or resource.attrs.get("Labels") or {}
        )
        if any(labels.get(key) != value for key, value in self.labels(kind).items()):
            raise CellIdentityConflict(f"machine {kind} identity mismatch")
        return resource

    def _container(self) -> Any | None:
        return self._lookup(self.client.containers, self.machine_name, "development")

    def _project_postgres(self) -> Any | None:
        return self._lookup(self.client.containers, self.project_postgres_name, "project-postgres")

    def _network(self, name: str, *, internal: bool) -> Any:
        found = self._lookup(self.client.networks, name, "public-egress")
        if found is not None:
            if found.attrs.get("Internal") is not internal:
                raise CellIdentityConflict("machine network policy mismatch")
            return found
        return create_pool_network(
            self.client,
            self.network_pool,
            name,
            driver="bridge",
            internal=internal,
            enable_ipv6=False,
            labels=self.labels("public-egress"),
        )

    def _volume(self, name: str) -> Any:
        found = self._lookup(self.client.volumes, name, "project-volume")
        if found is not None:
            return found
        return reader_dispatch(
            self.client.volumes.create, name=name, labels=self.labels("project-volume")
        )

    def volume_mapping(self, manifest: MachineManifest) -> dict[str, dict[str, str]]:
        volumes = {
            self.workspace_volume: {"bind": "/workspace", "mode": "rw"},
            self.stem + "-home": {"bind": "/root", "mode": "rw"},
            self.pnpm_cache_volume: {"bind": "/pnpm/store", "mode": "rw"},
            self.corepack_cache_volume: {
                "bind": "/root/.cache/node/corepack",
                "mode": "rw",
            },
            self.next_cache_volume: {"bind": "/workspace/.next/cache", "mode": "rw"},
        }
        for service in manifest.services:
            for mount in service.mounts:
                name = self.stem + "-data-" + mount.volume
                if name in volumes and volumes[name]["bind"] != mount.target:
                    raise ValueError("one volume cannot use multiple guest targets in one machine")
                volumes[name] = {"bind": mount.target, "mode": "rw"}
        return volumes

    @property
    def app_config_directory(self) -> Path:
        # Outside named data/source volumes and sanitized environment artifacts.
        return self.root / "app-business-config" / str(self.workspace_id)

    def environment_volume_names(self, manifest: MachineManifest) -> tuple[str, ...]:
        return (*self.volume_mapping(manifest), self.project_postgres_volume)

    def _bound_next_cache_volume(self) -> str:
        """Checkpoint the cache mounted by the old machine, not a pending cache key."""
        machine = self._container()
        pattern = re.escape(self.stem) + r"-data-omnia-next-[0-9a-f]{24}"
        if machine is not None:
            mounts = [
                item for item in machine.attrs.get("Mounts", [])
                if item.get("Destination") == "/workspace/.next/cache"
            ]
            if len(mounts) != 1 or mounts[0].get("Type") != "volume":
                raise CellIdentityConflict("machine cache mount identity is unavailable")
            name = mounts[0].get("Name")
            if not isinstance(name, str) or re.fullmatch(pattern, name) is None:
                raise CellIdentityConflict("machine cache volume identity mismatch")
            return name
        reference = self._metadata().get("environment_ref") or {}
        names: list[str] = [
            item.get("name") for item in reference.get("volumes", [])
            if isinstance(item.get("name"), str)
            and re.fullmatch(pattern, item["name"]) is not None
        ]
        if len(names) > 1:
            raise CellIdentityConflict("environment cache volume identity is ambiguous")
        return names[0] if names else self.next_cache_volume

    def snapshot_volume_names(self, manifest: MachineManifest) -> tuple[str, ...]:
        bound_cache = self._bound_next_cache_volume()
        volumes = tuple(
            bound_cache if name == self.next_cache_volume else name
            for name in self.volume_mapping(manifest)
        )
        # A machine created before dedicated PostgreSQL has no database volume.
        # Keep its last snapshot restorable; every post-upgrade ensure creates
        # the volume, so subsequent captures include it.
        if (
            self._lookup(self.client.volumes, self.project_postgres_volume, "project-volume")
            is None
        ):
            return volumes
        return (*volumes, self.project_postgres_volume)

    def project_database_env(self) -> dict[str, str]:
        from yleum_orchestrator.services.project_database_roles import PROJECT_RUNTIME_ROLE

        credentials = self.database_credentials()
        database_url = (
            "postgresql://"
            + PROJECT_RUNTIME_ROLE
            + ":"
            + quote(credentials.runtime_password, safe="")
            + "@"
            + _PROJECT_POSTGRES_HOST
            + ":"
            + str(_PROJECT_POSTGRES_PORT)
            + "/"
            + _PROJECT_POSTGRES_DB
        )
        return {
            "DATABASE_URL": database_url,
            "PGHOST": _PROJECT_POSTGRES_HOST,
            "PGPORT": str(_PROJECT_POSTGRES_PORT),
            "PGUSER": PROJECT_RUNTIME_ROLE,
            "PGPASSWORD": credentials.runtime_password,
            "PGDATABASE": _PROJECT_POSTGRES_DB,
        }

    def database_credentials(self) -> ProjectDatabaseCredentials:
        from yleum_orchestrator.services.project_database_credentials import (
            ProjectDatabaseCredentialStore,
        )

        if self.project_credentials is not None:
            return self.project_credentials
        store = ProjectDatabaseCredentialStore(self.root / "project-db-credentials")
        if self._metadata().get("project_database_role_protocol") == 1:
            return store.load(self.workspace_id)
        return store.load_or_create(self.workspace_id)

    def bootstrap_project_database_roles(self) -> None:
        """Trusted reconciliation before activation and after limited user migrations."""
        from yleum_orchestrator.services.project_database_roles import bootstrap_project_roles_sql
        from yleum_orchestrator.services.restoration_database import admin_sql

        credentials = self.database_credentials()
        try:
            self._install_project_role_hba()
            if admin_sql(self, "SELECT pg_catalog.pg_reload_conf();", max_bytes=32,
                         lifetime_seconds=5).strip() != b"t":
                raise CellResourceError("project database HBA reload failed")
            admin_sql(self, bootstrap_project_roles_sql(
                credentials.runtime_password, credentials.migrator_password,
                admin_password=credentials.admin_password,
            ), max_bytes=8192, lifetime_seconds=35)
        except Exception:
            self.stop_machine()
            raise CellResourceError(
                "project database role reconciliation failed; activation fenced"
            ) from None
        metadata = self._metadata()
        metadata["project_database_role_protocol"] = 1
        write_controller_json(self.metadata_path, metadata)

    def _install_project_role_hba(self) -> None:
        from yleum_orchestrator.services.project_database_roles import project_role_hba

        postgres = self._project_postgres()
        if postgres is None:
            raise CellResourceError("project database is not running")
        result = reader_dispatch(postgres.exec_run,
            ["sh", "-eu", "-c", "umask 077; printf '%s' " + shlex.quote(project_role_hba())
             + " > " + shlex.quote(_PROJECT_POSTGRES_DATA + "/pg_hba.conf")],
            user="postgres",
        )
        if result.exit_code != 0:
            raise CellResourceError("project database HBA reconciliation failed")

    def prepare_project_database_migrations(self, epoch: int) -> None:
        """A lease-owned build stops all product descendants; only idle PID1 resumes.

        The controller starts services again after migration reconciliation and
        the full build. The database and every code/data/cache volume remain.
        """
        self._require_recovery_access("exec")
        machine = self._container()
        if machine is None:
            raise CellResourceError("migration requires an owned development machine")
        machine.reload()
        metadata = self._metadata()
        postgres = self._project_postgres()
        if (int(machine.labels.get("omnia.fencing_epoch", "0")) != epoch
                or metadata.get("epoch") != epoch
                or postgres is None
                or int(postgres.labels.get("omnia.fencing_epoch", "0")) != epoch):
            raise CellIdentityConflict("migration quiesce epoch does not own the environment")
        # An empty service registry says nothing about arbitrary exec children
        # or daemonized descendants. Prove the whole PID namespace stopped.
        if any(record.get("epoch") != epoch for record in metadata["services"].values()):
            raise CellIdentityConflict("migration quiesce service epoch changed")
        pair = metadata.get("module_install_pair")
        tracked = pair is not None and pair["epoch"] == epoch
        if pair is not None and tracked and (
            machine.id != pair["container"]
            or machine.attrs["State"]["StartedAt"] != pair["started"]
            or postgres.id != pair["database"]["container_id"]
        ):
            raise CellIdentityConflict("module migration pair changed")
        self.prepare_capture()
        if machine.status == "running":
            machine.stop(timeout=10)
        machine.reload()
        if machine.status != "exited":
            raise CellResourceError("migration quiesce product stop was not confirmed")
        metadata = self._metadata()
        metadata.update(services={}, exec_logs={}, exec_pids={}, quiesce_state=None)
        if tracked:
            metadata["module_install_restart"] = machine.id
        write_controller_json(self.metadata_path, metadata, durable=tracked)
        if tracked:
            self.resume_module_migration(machine)
        else:
            reader_dispatch(machine.start)

    def resume_module_migration(self, machine: Any) -> None:
        """Only restart the exact idle container stopped by this migration."""
        self._require_recovery_access("exec")
        metadata = self._metadata()
        pair = metadata["module_install_pair"]
        reader_dispatch(machine.reload)
        if (
            metadata.get("module_install_restart") != machine.id
            or pair["container"] != machine.id or pair["epoch"] != metadata["epoch"]
            or machine.attrs["State"]["StartedAt"] != pair["started"]
            or machine.status != "exited"
        ):
            raise CellIdentityConflict("module migration restart changed")
        reader_dispatch(machine.start)
        startup_incarnation(machine)
        pair["started"] = machine.attrs["State"]["StartedAt"]
        del metadata["module_install_restart"]
        write_controller_json(self.metadata_path, metadata, durable=True)

    def environment_digest(self) -> str:
        return self.environment_identity().digest

    def environment_identity(self) -> EnvironmentIdentity:
        """Bind fresh package inventory to one actual running Docker incarnation."""
        return self._read_environment_identity()[0]

    def environment_recovery_identity(
        self, previous_image_id: str,
    ) -> tuple[EnvironmentIdentity, str]:
        """Compare an already attested image's inventory without rewriting live identity."""
        if re.fullmatch(r"sha256:[0-9a-f]{64}", previous_image_id) is None:
            raise CellIdentityConflict("previous environment image identity is invalid")
        identity, comparison = self._read_environment_identity(previous_image_id)
        assert comparison is not None
        return identity, comparison

    def _read_environment_identity(
        self, previous_image_id: str | None = None,
    ) -> tuple[EnvironmentIdentity, str | None]:
        try:
            if "startup_recovery_barrier" in self._metadata():
                raise CellResourceError("startup recovery hold is active")
            metadata = self._metadata()
            arguments = ({"recovery": metadata["startup_recovery_completed"]}
                         if "startup_recovery_completed" in metadata else {})
            require_restoration_startup_clear(
                self.root / str(self.workspace_id) / "machine.json", **arguments,
            )
        except CellResourceError as error:
            raise MachineInventoryUnavailable("unavailable") from error
        machine = self._container()
        if machine is None:
            raise MachineInventoryUnavailable("missing")
        incarnation = startup_incarnation(machine)
        image = machine.attrs.get("Image")
        if not isinstance(image, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", image) is None:
            raise CellIdentityConflict("machine environment image identity is unavailable")
        result = reader_dispatch(machine.exec_run,
            ["python3", "-I", "-S", "-c", _ENVIRONMENT_INVENTORY_SCRIPT],
            user="0:0",
            workdir="/workspace",
        )
        if isinstance(result, tuple):
            exit_code, output = int(result[0]), result[1]
        else:
            exit_code = int(getattr(result, "exit_code", 1))
            output = getattr(result, "output", b"")
        raw = output.encode("utf-8") if isinstance(output, str) else bytes(output)
        if exit_code != 0 or len(raw) > _ENVIRONMENT_INVENTORY_LIMIT:
            raise CellResourceError("machine environment inventory is unavailable or unbounded")
        try:
            inventory = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CellResourceError("machine environment inventory is invalid") from exc
        if startup_incarnation(machine) != incarnation or machine.attrs.get("Image") != image:
            raise CellIdentityConflict("machine startup incarnation changed during inventory")
        def content_digest(image_id: str) -> str:
            canonical = json.dumps(
                {
                    "base_image": self.base_image,
                    "controller_revision": _ENVIRONMENT_REVISION,
                    "image_id": image_id,
                    "inventory": inventory,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            return hashlib.sha256(canonical).hexdigest()

        identity = EnvironmentIdentity(content_digest(image), incarnation)
        metadata = self._metadata()
        metadata["environment_digest"] = identity.digest
        write_controller_json(self.metadata_path, metadata)
        comparison = content_digest(previous_image_id) if previous_image_id is not None else None
        return identity, comparison

    def startup_incarnation(self) -> str:
        machine = self._container()
        if machine is None:
            raise MachineInventoryUnavailable("missing")
        return startup_incarnation(machine)

    def container_options(
        self, manifest: MachineManifest, namespace_id: str, epoch: int
    ) -> dict[str, Any]:
        requested = manifest.resource_request()
        if (
            requested.cpu_cores > self.cpu_cores
            or requested.memory_bytes > self.memory_bytes
            or requested.disk_bytes > self.disk_bytes
            or requested.pids > self.pids
        ):
            raise ValueError("machine service resource request exceeds admitted bundle budget")
        metadata = self._metadata()
        proxy_ip = metadata.get("proxy_ip", "127.0.0.1")
        app_mount: dict[str, dict[str, str]] = {}
        app_env: dict[str, str] = {}
        if manifest.app_config_protocol == 1:
            from yleum_orchestrator.services.app_business_config import (
                APP_CONFIG_DIRECTORY,
                APP_CONFIG_PATH,
                write_app_config,
            )
            if self.app_config_directory.is_symlink():
                raise CellIdentityConflict("unsafe application configuration directory")
            self.app_config_directory.mkdir(parents=True, exist_ok=True, mode=0o755)
            desired = self.root / str(self.workspace_id) / "business-config.json"
            if desired.is_symlink():
                raise CellIdentityConflict("unsafe owner configuration")
            if desired.exists():
                saved = json.loads(desired.read_text(encoding="utf-8"))
                if (saved.get("project_id") != str(self.project_id)
                        or saved.get("owner_id") != str(self.owner_id)):
                    raise CellIdentityConflict("owner configuration identity mismatch")
                write_app_config(self.app_config_directory, saved["config"], saved["version"])
            app_mount[str(self.app_config_directory)] = {"bind": APP_CONFIG_DIRECTORY, "mode": "ro"}
            app_env["YLEUM_APP_CONFIG_PATH"] = APP_CONFIG_PATH
        return {
            "name": self.machine_name,
            "detach": True,
            "user": "0:0",
            "labels": {**self.labels("development"), "omnia.fencing_epoch": str(epoch),
                       "omnia.project_database_role_protocol": "1"},
            "entrypoint": ["python3", "-c"],
            # PID1 ignores default SIGTERM. Explicit exit lets Docker tear down
            # the PID namespace after quiesce instead of waiting for SIGKILL.
            "command": [
                "import signal,sys; "
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0)); signal.pause()"
            ],
            "working_dir": "/workspace",
            "network_mode": "container:" + namespace_id,
            "privileged": False,
            "cap_drop": ["ALL"],
            "cap_add": list(_USERLAND_CAPS),
            "security_opt": ["no-new-privileges:true"],
            "ports": {},
            "read_only": False,
            "mem_limit": self.memory_bytes,
            "memswap_limit": self.memory_bytes,
            "nano_cpus": int(self.cpu_cores * 1_000_000_000),
            "pids_limit": self.pids,
            "volumes": {
                **self.volume_mapping(manifest),
                self.stem + "-logs": {"bind": "/run/omnia-logs", "mode": "rw"},
                **app_mount,
            },
            "tmpfs": {"/run": "rw,nosuid,nodev,size=32m", "/tmp": "rw,nosuid,nodev,size=128m"},
            "environment": {
                "OMNIA_PROJECT_ID": str(self.project_id),
                "HOME": "/root",
                "CI": "1",
                "PYTHONUNBUFFERED": "1",
                # pnpm9 subtracts PNPM_WORKERS from host parallelism. Reduce its
                # tarball worker pool to one even on a many-core Docker host.
                "PNPM_WORKERS": str(os.cpu_count() or 1024),
                "npm_config_child_concurrency": "1",
                # Keep cold installs fast enough for the two-core cell, while
                # avoiding bursty proxy traffic. Transient registry resets get
                # bounded exponential retries instead of failing generation.
                "npm_config_network_concurrency": "2",
                "npm_config_fetch_retries": "5",
                "npm_config_fetch_retry_factor": "2",
                "npm_config_fetch_retry_mintimeout": "2000",
                "npm_config_fetch_retry_maxtimeout": "20000",
                "npm_config_fetch_timeout": "120000",
                "npm_config_store_dir": "/pnpm/store",
                "COREPACK_HOME": "/root/.cache/node/corepack",
                "NODE_OPTIONS": "--max-old-space-size="
                + str(
                    1280
                    if self.resource_profile_version == "docker-owner-cell-resources-v2"
                    else min(512, max(128, self.memory_bytes // 1024**2 * 3 // 5))
                ),
                "NEXT_TELEMETRY_DISABLED": "1",
                "YLEUM_BUSINESS_ANALYTICS_RELAY": f"http://{proxy_ip}:3128/__yleum/business-analytics",
                "HTTP_PROXY": f"http://{proxy_ip}:3128",
                "HTTPS_PROXY": f"http://{proxy_ip}:3128",
                "http_proxy": f"http://{proxy_ip}:3128",
                "https_proxy": f"http://{proxy_ip}:3128",
                "NO_PROXY": "127.0.0.1,localhost",
                "no_proxy": "127.0.0.1,localhost",
                **self.project_database_env(),
                **app_env,
            },
            "log_config": docker.types.LogConfig(
                type="json-file", config={"max-size": "1m", "max-file": "2"}
            ),
        }

    def ensure(self, manifest: MachineManifest, epoch: int) -> None:
        self._require_recovery_access("ensure")
        self.invalidate_retained_preview()
        if self._metadata().get("restore_in_progress"):
            raise CellResourceError("environment restore is incomplete; startup is fenced")
        if self._metadata().get("quiesce_state") in {"pending", "failed"}:
            raise CellResourceError("quiesce is incomplete; restore a known complete checkpoint")
        # Validate resource contract before the first Docker mutation.
        self.container_options(manifest, "pending", epoch)
        existing = self._container()
        reuse_existing = False
        preserve_exec_state = False
        if existing is not None:
            physical_epoch = int(existing.labels.get("omnia.fencing_epoch", "0"))
            if physical_epoch > epoch:
                raise CellIdentityConflict("a newer physical machine already exists")
            project_postgres = self._project_postgres()
            if project_postgres is not None and not self._postgres_epoch_compatible(
                physical_epoch, int(project_postgres.labels.get("omnia.fencing_epoch", "0"))
            ):
                raise CellIdentityConflict("machine and project postgres epochs differ")
            metadata = self._metadata()
            previous_manifest = MachineManifest.model_validate(metadata["manifest"])
            expected_env = self.project_database_env()
            actual_env = dict(item.split("=", 1) for item in
                              (existing.attrs.get("Config", {}).get("Env") or []) if "=" in item)
            unsafe_credentials = any(actual_env.get(key) != value
                                     for key, value in expected_env.items())
            if (physical_epoch != epoch or previous_manifest.digest() != manifest.digest()
                    or unsafe_credentials
                    or self._bound_next_cache_volume() != self.next_cache_volume):
                self._checkpoint_for_recreate(previous_manifest)
                self.remove(expected_epoch=physical_epoch)
            else:
                existing.reload()
                if metadata.get("epoch") != epoch:
                    raise CellIdentityConflict("reused machine metadata epoch changed")
                missing_service_exec = False
                if existing.status == "running":
                    for record in metadata["services"].values():
                        if record.get("epoch") != epoch:
                            raise CellIdentityConflict("reused service epoch changed")
                        try:
                            inspected = self.client.api.exec_inspect(record["exec_id"])
                        except docker.errors.NotFound:
                            missing_service_exec = True
                            continue
                        if inspected.get("ContainerID") != existing.id:
                            raise CellIdentityConflict("reused service container changed")
                    if missing_service_exec:
                        if manifest.data_stores:
                            # Embedded stores require their explicit quiesce flow;
                            # a lost exec cannot authorize killing their writers.
                            raise CellResourceError("data-store service recovery requires quiesce")
                        # Docker may forget an exec whose web descendants are still
                        # alive. Only stopping the whole owned product container
                        # proves that a replacement cannot duplicate those writers.
                        existing.stop(timeout=10)
                        existing.reload()
                        if existing.status != "exited":
                            raise CellResourceError("service recovery stop was not confirmed")
                    else:
                        preserve_exec_state = True
                if existing.status != "running":
                    metadata.update(quiesce_state=None, services={}, exec_logs={}, exec_pids={})
                    write_controller_json(self.metadata_path, metadata)
                    reader_dispatch(existing.start)
                reuse_existing = True
        internal = self.client.networks.get(self.internal_network)
        if not internal.attrs.get("Internal"):
            raise CellIdentityConflict("project data network must stay internal")
        network_labels = internal.attrs.get("Labels") or {}
        if network_labels.get("omnia.workspace_id") != str(self.workspace_id):
            raise CellIdentityConflict("project internal network owner mismatch")
        proxy_ip = self._ensure_egress_proxy(internal)
        policy = GuardPolicy(workspace_id=str(self.workspace_id), proxy_ip=proxy_ip)
        self._volume(self.stem + "-logs")
        guard = self._ensure_namespace_guard(policy)
        if reuse_existing and existing is not None:
            existing.reload()
            network_mode = (existing.attrs.get("HostConfig") or {}).get("NetworkMode")
            if network_mode != "container:" + guard.id:
                # The guard was replaced (its policy went stale — see
                # _ensure_namespace_guard): a product container still joined to the
                # old namespace would never regain networking. Recreate it on the new
                # guard; every volume, and therefore every record, stays in place.
                self.remove(expected_epoch=physical_epoch)
                reuse_existing = False
                preserve_exec_state = False
        for name in self.volume_mapping(manifest):
            if name != self.workspace_volume:
                self._volume(name)
        self._ensure_project_postgres(guard.id, epoch)
        self.bootstrap_project_database_roles()
        metadata = self._metadata()
        metadata.update(
            proxy_ip=proxy_ip,
            guard_id=guard.id,
            manifest=manifest.model_dump(mode="json"),
            epoch=epoch,
            services=metadata["services"] if preserve_exec_state else {},
            exec_logs=metadata["exec_logs"] if preserve_exec_state else {},
            exec_pids=metadata["exec_pids"] if preserve_exec_state else {},
            quiesce_state=None,
        )
        write_controller_json(self.metadata_path, metadata)
        if reuse_existing:
            return
        image = metadata.get("restored_image", self.base_image)
        machine = reader_dispatch(self.client.containers.create,
            image,
            **self.container_options(manifest, guard.id, epoch),
        )
        reader_dispatch(machine.start)

    def _egress_proxy_command(self, cache_directory: Path | None = None) -> list[str]:
        return [
            "python3",
            "-c",
            Path(__file__).with_name("machine_egress.py").read_text(encoding="utf-8"),
            "--bind",
            "0.0.0.0",
            "--analytics-project",
            str(self.project_id),
            "--analytics-origin",
            platform_api_url(),
            *(["--npm-tarball-cache", "/opt/yleum/npm-tarballs"] if cache_directory else []),
            *[arg for cidr in self.denied_cidrs for arg in ("--deny", cidr)],
        ]

    def _ensure_egress_proxy(self, internal: Any) -> str:
        cache_directory = npm_seed_directory() if self.development_npm_bootstrap else None
        command = self._egress_proxy_command(cache_directory)
        # The argv stays identical when the host publishes a new immutable seed.
        # Keep the mounted generation in the proxy identity so the old bind is retired.
        identity = [*command, str(cache_directory)] if cache_directory else command
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        outward = self._network(self.stem + "-public", internal=False)
        proxy = self._lookup(self.client.containers, self.stem + "-proxy", "egress-proxy")
        fixed_ip = None
        if proxy is not None and proxy.labels.get("omnia.relay_digest") != digest:
            proxy.reload()
            fixed_ip = proxy.attrs["NetworkSettings"]["Networks"][self.internal_network][
                "IPAddress"
            ]
            if not fixed_ip:
                raise CellIdentityConflict("proxy internal address missing")
            # Keep the enforced namespace destination stable. This retires only
            # the stateless trusted proxy, never product compute or data volumes.
            reader_dispatch(proxy.remove, force=True)
            proxy = None
        if proxy is None:
            proxy = reader_dispatch(self.client.containers.create,
                self.guard_image,
                command,
                name=self.stem + "-proxy",
                labels={**self.labels("egress-proxy"), "omnia.relay_digest": digest},
                detach=True,
                network=outward.name,
                user="65534:65534",
                cap_drop=["ALL"],
                privileged=False,
                security_opt=["no-new-privileges:true"],
                read_only=True,
                mem_limit=64 * 1024**2,
                memswap_limit=64 * 1024**2,
                nano_cpus=100_000_000,
                pids_limit=64,
                tmpfs={"/tmp": "size=8m"},
                volumes=({str(cache_directory): {"bind": "/opt/yleum/npm-tarballs", "mode": "ro"}}
                         if cache_directory else {}),
            )
            reader_dispatch(
                internal.connect, proxy, **({"ipv4_address": fixed_ip} if fixed_ip else {})
            )
            reader_dispatch(proxy.start)
        proxy.reload()
        if proxy.status != "running":
            reader_dispatch(proxy.start)
            proxy.reload()
        proxy_ip = proxy.attrs["NetworkSettings"]["Networks"][self.internal_network]["IPAddress"]
        if not isinstance(proxy_ip, str) or not proxy_ip:
            raise CellIdentityConflict("proxy internal address missing")
        self._wait_proxy_ready(proxy, proxy_ip)
        return proxy_ip

    def _ensure_namespace_guard(self, policy: GuardPolicy) -> Any:
        """The running guard whose policy matches ``policy`` — started or recreated as needed.

        Two ways a machine could never wake again after a host reboot (commerce,
        25.09.2026): the guard has no restart policy on purpose, so it was merely
        *exited* — but only a *missing* guard was ever created and started, and an
        exited one made readiness fail at once; and the guard bakes the proxy
        address into its argv and readiness digest, so a proxy recreated with
        another internal address left the old guard verifying a policy that could
        never match. The guard holds no state: a stale one is replaced, an exited
        one is started.
        """
        digest = policy.digest()
        guard = self._lookup(self.client.containers, self.stem + "-guard", "namespace-guard")
        if guard is not None:
            guard.reload()
            if guard.labels.get("omnia.policy_digest") != digest:
                guard.remove(force=True)
                guard = None
            elif guard.status != "running":
                reader_dispatch(guard.start)
        if guard is None:
            guard = reader_dispatch(self.client.containers.create,
                self.guard_image,
                [
                    "python3",
                    "/opt/omnia/project_machine_namespace_guard.py",
                    json.dumps(asdict(policy), sort_keys=True),
                ],
                name=self.stem + "-guard",
                labels={**self.labels("namespace-guard"), "omnia.policy_digest": digest},
                detach=True,
                network=self.internal_network,
                user="0:0",
                cap_drop=["ALL"],
                cap_add=["NET_ADMIN"],
                privileged=False,
                read_only=True,
                security_opt=["no-new-privileges:true"],
                pids_limit=32,
                mem_limit=32 * 1024**2,
                memswap_limit=32 * 1024**2,
                nano_cpus=50_000_000,
                volumes={self.stem + "-logs": {"bind": "/run/omnia-logs", "mode": "ro"}},
            )
            reader_dispatch(guard.start)
        deadline = time.monotonic() + machine_remaining_seconds(30)
        while time.monotonic() < deadline:
            guard.reload()
            if guard.status != "running":
                raise CellResourceError("namespace guard failed before machine attachment")
            if f"POLICY_READY={digest}".encode() in guard.logs(tail=5):
                break
            time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        else:
            machine_remaining_seconds(30)
            raise CellResourceError("namespace guard readiness is unverified")
        if guard.labels.get("omnia.policy_digest") != digest:
            raise CellIdentityConflict("namespace guard policy changed")
        return guard

    def _project_postgres_options(self, namespace_id: str, epoch: int) -> dict[str, Any]:
        return {
            "name": self.project_postgres_name,
            "detach": True,
            "labels": {
                **self.labels("project-postgres"),
                "omnia.fencing_epoch": str(epoch),
                "omnia.image_ref": self.postgres_image,
                "omnia.project_database_role_protocol": "1",
            },
            "entrypoint": [],
            "command": [
                "postgres",
                "-D",
                _PROJECT_POSTGRES_DATA,
                "-c",
                f"listen_addresses={_PROJECT_POSTGRES_HOST}",
                "-c",
                "unix_socket_directories=/tmp",
                "-c",
                "hba_file=" + _PROJECT_POSTGRES_DATA + "/pg_hba.conf",
            ],
            "network_mode": "container:" + namespace_id,
            "user": _PROJECT_POSTGRES_USER,
            "cap_drop": ["ALL"],
            "cap_add": [],
            "privileged": False,
            "security_opt": ["no-new-privileges:true"],
            "ports": {},
            "read_only": True,
            "mem_limit": self.project_postgres_memory_bytes,
            "memswap_limit": self.project_postgres_memory_bytes,
            "nano_cpus": int(self.project_postgres_cpu_cores * 1_000_000_000),
            "pids_limit": 128,
            "volumes": {
                self.project_postgres_volume: {
                    "bind": _PROJECT_POSTGRES_DATA,
                    "mode": "rw",
                }
            },
            "tmpfs": {
                "/tmp": "rw,nosuid,nodev,size=32m",
            },
            "environment": {"PGDATA": _PROJECT_POSTGRES_DATA},
            "log_config": docker.types.LogConfig(
                type="json-file", config={"max-size": "1m", "max-file": "2"}
            ),
        }

    def _prepare_project_postgres_volume(self) -> None:
        self._volume(self.project_postgres_volume)
        self._ensure_project_postgres_permissions()
        self._initialize_project_postgres_volume()

    def _ensure_project_postgres_permissions(self) -> None:
        helper_name = self.stem + "-project-postgres-prepare"
        helper = self._lookup(self.client.containers, helper_name, "project-postgres-prepare")
        if helper is not None:
            helper.remove(force=True)
        helper = reader_dispatch(self.client.containers.create,
            self.postgres_image,
            [
                "sh",
                "-eu",
                "-c",
                f"mkdir -p {_PROJECT_POSTGRES_DATA} "
                f"&& chown -R postgres:postgres {_PROJECT_POSTGRES_DATA}",
            ],
            name=helper_name,
            labels=self.labels("project-postgres-prepare"),
            detach=True,
            entrypoint=[],
            network_mode="none",
            user="0:0",
            cap_drop=["ALL"],
            # CHOWN authorizes ownership changes; DAC_OVERRIDE is separately
            # required to traverse restored PGDATA (postgres-owned, mode 0700).
            cap_add=["CHOWN", "DAC_OVERRIDE"],
            privileged=False,
            security_opt=["no-new-privileges:true"],
            read_only=True,
            volumes={
                self.project_postgres_volume: {
                    "bind": _PROJECT_POSTGRES_DATA,
                    "mode": "rw",
                }
            },
            tmpfs={"/tmp": "rw,nosuid,nodev,size=8m"},
            mem_limit=32 * 1024**2,
            memswap_limit=32 * 1024**2,
            nano_cpus=50_000_000,
            pids_limit=32,
            log_config=docker.types.LogConfig(
                type="json-file", config={"max-size": "256k", "max-file": "1"}
            ),
        )
        try:
            reader_dispatch(helper.start)
            outcome = helper.wait(timeout=machine_remaining_seconds(30))
            if outcome.get("StatusCode") != 0:
                raise CellResourceError("project postgres volume ownership setup failed")
        finally:
            if (
                self._lookup(self.client.containers, helper_name, "project-postgres-prepare")
                is not None
            ):
                helper.remove(force=True)

    def _initialize_project_postgres_volume(self) -> None:
        from yleum_orchestrator.services.project_database_roles import project_role_hba

        helper_name = self.stem + "-project-postgres-init"
        helper = self._lookup(self.client.containers, helper_name, "project-postgres-init")
        if helper is not None:
            helper.remove(force=True)
        script = " ".join(
            [
                # Docker put_archive preserves entries but can leave a newly
                # mounted volume root at 0755. PostgreSQL requires 0700/0750;
                # repair only PGDATA as its owner, including an existing seed.
                'chmod 0700 "$PGDATA";',
                'if [ ! -f "$PGDATA/PG_VERSION" ]; then',
                "umask 077;",
                "printf '%s' \"$POSTGRES_PASSWORD\" > /tmp/postgres-password;",
                "initdb --username=postgres --auth-host=scram-sha-256",
                '--pwfile=/tmp/postgres-password -D "$PGDATA";',
                "rm -f /tmp/postgres-password;",
                "fi;",
                "umask 077; printf '%s' " + shlex.quote(project_role_hba())
                + ' > "$PGDATA/pg_hba.conf";',
            ]
        )
        helper = reader_dispatch(self.client.containers.create,
            self.postgres_image,
            ["sh", "-eu", "-c", script],
            name=helper_name,
            labels=self.labels("project-postgres-init"),
            detach=True,
            entrypoint=[],
            network_mode="none",
            user=_PROJECT_POSTGRES_USER,
            cap_drop=["ALL"],
            cap_add=[],
            privileged=False,
            security_opt=["no-new-privileges:true"],
            read_only=True,
            volumes={
                self.project_postgres_volume: {
                    "bind": _PROJECT_POSTGRES_DATA,
                    "mode": "rw",
                }
            },
            tmpfs={"/tmp": "rw,nosuid,nodev,size=8m"},
            environment={
                "PGDATA": _PROJECT_POSTGRES_DATA,
                "POSTGRES_PASSWORD": self.project_postgres_password,
            },
            mem_limit=128 * 1024**2,
            memswap_limit=128 * 1024**2,
            nano_cpus=100_000_000,
            pids_limit=64,
            log_config=docker.types.LogConfig(
                type="json-file", config={"max-size": "256k", "max-file": "1"}
            ),
        )
        try:
            reader_dispatch(helper.start)
            outcome = helper.wait(timeout=machine_remaining_seconds(60))
            if outcome.get("StatusCode") != 0:
                raise CellResourceError("project postgres initialization failed")
        finally:
            if (
                self._lookup(self.client.containers, helper_name, "project-postgres-init")
                is not None
            ):
                helper.remove(force=True)

    def _postgres_epoch_compatible(self, machine_epoch: int, postgres_epoch: int) -> bool:
        """Development machines fence the database with the machine epoch."""
        return machine_epoch == postgres_epoch

    def _project_postgres_current(self, postgres: Any, namespace_id: str, epoch: int) -> bool:
        physical_epoch = int(postgres.labels.get("omnia.fencing_epoch", "0"))
        return physical_epoch == epoch and self._project_postgres_matches(
            postgres, namespace_id, epoch
        )

    def _ensure_project_postgres(self, namespace_id: str, epoch: int) -> None:
        postgres = self._project_postgres()
        if postgres is not None:
            physical_epoch = int(postgres.labels.get("omnia.fencing_epoch", "0"))
            if physical_epoch > epoch:
                raise CellIdentityConflict("a newer project postgres already exists")
            if not self._project_postgres_current(postgres, namespace_id, epoch):
                postgres.remove(force=True)
                postgres = None
        if postgres is None:
            self._prepare_project_postgres_volume()
            postgres = reader_dispatch(self.client.containers.create,
                self.postgres_image,
                **self._project_postgres_options(namespace_id, epoch),
            )
        postgres.reload()
        if postgres.status != "running":
            reader_dispatch(postgres.start)
        self._wait_project_postgres_ready(postgres)

    def _project_postgres_matches(self, postgres: Any, namespace_id: str, epoch: int) -> bool:
        postgres.reload()
        attrs = postgres.attrs
        config = attrs.get("Config", {})
        labels = config.get("Labels") or postgres.labels
        host = attrs.get("HostConfig", {})
        mounts = attrs.get("Mounts") or []
        expected = self._project_postgres_options(namespace_id, epoch)
        volume_matches = any(
            item.get("Name") == self.project_postgres_volume
            and item.get("Destination") == _PROJECT_POSTGRES_DATA
            and item.get("RW") is True
            for item in mounts
        )
        return bool(
            labels.get("omnia.fencing_epoch") == str(epoch)
            and labels.get("omnia.image_ref") == self.postgres_image
            and config.get("User") == _PROJECT_POSTGRES_USER
            and not (config.get("Entrypoint") or [])
            and config.get("Cmd") == expected["command"]
            and host.get("NetworkMode") == "container:" + namespace_id
            and host.get("Privileged") is False
            and host.get("ReadonlyRootfs") is True
            and not (host.get("CapAdd") or [])
            and "ALL" in (host.get("CapDrop") or [])
            and not (host.get("PortBindings") or {})
            and "no-new-privileges:true" in (host.get("SecurityOpt") or [])
            and "/tmp" in (host.get("Tmpfs") or {})
            and host.get("Memory") == self.project_postgres_memory_bytes
            and host.get("MemorySwap") == self.project_postgres_memory_bytes
            and host.get("NanoCpus") == int(self.project_postgres_cpu_cores * 1_000_000_000)
            and host.get("PidsLimit") == 128
            and volume_matches
        )

    def _wait_project_postgres_ready(self, postgres: Any) -> None:
        deadline = time.monotonic() + machine_remaining_seconds(60)
        while time.monotonic() < deadline:
            postgres.reload()
            if postgres.status != "running":
                raise CellResourceError("project postgres stopped during startup")
            result = reader_dispatch(postgres.exec_run,
                [
                    "pg_isready",
                    "-h",
                    "/tmp",
                    "-U",
                    _PROJECT_POSTGRES_USER,
                    "-d",
                    _PROJECT_POSTGRES_DB,
                ],
                environment={},
                user=_PROJECT_POSTGRES_USER,
            )
            if result.exit_code == 0:
                return
            time.sleep(max(0, min(0.2, deadline - time.monotonic())))
        machine_remaining_seconds(60)
        raise CellResourceError("project postgres readiness is unverified")

    def _wait_proxy_ready(self, proxy: Any, address: str) -> None:
        deadline = time.monotonic() + machine_remaining_seconds(30)
        while time.monotonic() < deadline:
            proxy.reload()
            if proxy.status != "running":
                raise CellResourceError("public egress proxy failed before machine attachment")
            try:
                with socket.create_connection(
                    (address, 3128), timeout=machine_remaining_seconds(1)
                ):
                    return
            except OSError:
                time.sleep(max(0, min(0.1, deadline - time.monotonic())))
        machine_remaining_seconds(30)
        raise CellResourceError("public egress proxy readiness is unverified")

    def _checkpoint_for_recreate(self, manifest: MachineManifest) -> None:
        from yleum_orchestrator.services.machine_environment import MachineEnvironmentStore

        store = MachineEnvironmentStore(
            self.root / "artifacts", self.workspace_id, self, max_bytes=self.disk_bytes
        )
        saved_ref = self._metadata().get("environment_ref")
        reference = store.capture(
            manifest_digest=manifest.digest(),
            base_image=self.base_image,
            volumes=self.snapshot_volume_names(manifest),
            manifest=manifest,
            previous=MachineEnvironmentRef.model_validate(saved_ref) if saved_ref else None,
        )
        metadata = self._metadata()
        metadata.update(
            environment_ref=reference.model_dump(mode="json"), restored_image=reference.image_id
        )
        write_controller_json(self.metadata_path, metadata)

    def exec_start(self, argv: list[str], cwd: str, operation_id: str) -> str:
        self._require_recovery_access("exec")
        self.invalidate_retained_preview()
        machine = self._container()
        if machine is None:
            raise CellResourceError("machine is missing")
        command_path = "/run/omnia-logs/command-" + str(UUID(operation_id))
        log, pidfile = command_path + ".log", command_path + ".pid"
        # This works on existing machines too: ensure() records the current proxy
        # address on the controller, independently of the product environment.
        if self.development_npm_bootstrap and argv[:1] in (["pnpm"], ["sh"]):
            argv = pnpm_install_command(argv, self._metadata().get("proxy_ip"))
        response = reader_dispatch(self.client.api.exec_create,
            machine.id,
            [
                "python3",
                "-c",
                _EXEC_WRAPPER,
                json.dumps(
                    [
                        argv,
                        "/workspace" + ("/" + cwd if cwd != "." else ""),
                        log,
                        pidfile,
                    ]
                ),
            ],
            user="0:0",
            workdir="/workspace",
            stdout=False,
            stderr=False,
        )
        exec_id = response["Id"]
        metadata = self._metadata()
        metadata["exec_logs"][exec_id] = log
        metadata["exec_pids"][exec_id] = pidfile
        write_controller_json(self.metadata_path, metadata)
        dispatch_command_start(self.client.api.exec_start, exec_id, detach=True)
        return str(exec_id)

    def _read_log(self, path: str) -> str:
        guard = self._lookup(self.client.containers, self.stem + "-guard", "namespace-guard")
        if guard is None:
            return "command log reader is stopped or removed"
        # Docker29's containerd archive API does not observe live /run tmpfs.
        # Read through exec with a hard byte bound, no shell and no symlink follow.
        if not re.fullmatch(r"/run/omnia-logs/[a-zA-Z0-9_-]+\.log", path):
            raise CellIdentityConflict("invalid command log reference")
        script = (
            "import os,stat,sys,signal; signal.alarm(2); p=sys.argv[1]; "
            'exec("try:\\n fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)\\n '
            "assert stat.S_ISREG(os.fstat(fd).st_mode)\\n "
            "os.lseek(fd,max(0,os.fstat(fd).st_size-24000),0)\\n "
            "sys.stdout.buffer.write(os.read(fd,24000))\\n os.close(fd)\\n"
            'except FileNotFoundError: pass")'
        )
        # Fixed bounded read of an owned exec log remains available while
        # admission is inhibited; it cannot start a new workspace command.
        result = guard.exec_run(["python3", "-I", "-S", "-c", script, path], user="0:0")
        if result.exit_code:
            return "command log is unavailable (bounded read failed)"
        return bytes(result.output)[-_LOG_LIMIT:].decode("utf-8", "replace")

    def _inspect_owned_exec(self, exec_id: str) -> tuple[dict[str, Any], str]:
        metadata = self._metadata()
        if exec_id not in metadata["exec_logs"]:
            raise CellIdentityConflict("unknown machine command")
        status = self.client.api.exec_inspect(exec_id)
        machine = self._container()
        if (
            not isinstance(status, dict) or machine is None
            or status.get("ContainerID") != machine.id
        ):
            raise CellIdentityConflict("command container identity changed")
        return status, metadata["exec_logs"][exec_id]

    def exec_status(self, exec_id: str) -> dict[str, Any]:
        status, log = self._inspect_owned_exec(exec_id)
        return {
            "running": bool(status["Running"]),
            "exit_code": status.get("ExitCode"),
            "output": self._read_log(log),
        }

    def inspect_exec_outcome(self, exec_id: str) -> tuple[bool, int | None]:
        """Read Docker's owned command status without starting a log reader."""
        try:
            status, _log = self._inspect_owned_exec(exec_id)
        except (docker.errors.DockerException, OSError) as exc:
            raise CellResourceError("command exec observation unavailable") from exc
        running = status.get("Running")
        if status.get("ID") != exec_id or type(running) is not bool:
            raise CellIdentityConflict("command exec observation identity is invalid")
        exit_code = status.get("ExitCode")
        return running, exit_code if not running and type(exit_code) is int else None

    def terminate_exec(self, exec_id: str, grace_seconds: int) -> None:
        """Send SIGTERM, then SIGKILL only if this command remains alive."""
        metadata = self._metadata()
        pidfile = metadata["exec_pids"].get(exec_id)
        machine = self._container()
        if machine is None or not pidfile:
            raise CellIdentityConflict("unknown machine command process")
        inspected = self.client.api.exec_inspect(exec_id)
        if inspected.get("ContainerID") != machine.id:
            raise CellIdentityConflict("command container identity changed")
        script = (
            "import os,signal,sys,time; p=sys.argv[1]; grace=float(sys.argv[2]); "
            "pid=int(open(p).read()); os.killpg(pid,signal.SIGTERM); "
            "deadline=time.monotonic()+grace; "
            'exec("while time.monotonic()<deadline:\\n'
            " try: os.kill(pid,0)\\n"
            " except ProcessLookupError: break\\n"
            " time.sleep(.1)\\n"
            'else:\\n os.killpg(pid,signal.SIGKILL)")'
        )
        # ProjectMachine already checks the current lease/operation fence;
        # metadata + Docker ContainerID above bind this stop to its old exec.
        # Positive reader readiness must not prevent draining that writer.
        result = machine.exec_run(
            ["python3", "-I", "-S", "-c", script, pidfile, str(grace_seconds)],
            user="0:0",
        )
        if result.exit_code:
            raise CellResourceError("command termination could not be confirmed")

    def start_service(self, service: MachineService, epoch: int) -> None:
        self._require_recovery_access("service")
        machine = self._container()
        if machine is None:
            raise CellResourceError("machine is missing")
        metadata = self._metadata()
        previous = metadata["services"].get(service.name)
        if previous:
            try:
                info = self.client.api.exec_inspect(previous["exec_id"])
            except docker.errors.NotFound as exc:
                # No service PID receipt exists; the old child may still be alive.
                raise CellResourceError("service exec missing; fenced recovery required") from exc
            if info["Running"]:
                return
        log = f"/run/omnia-logs/service-{service.name}-{epoch}.log"
        response = reader_dispatch(self.client.api.exec_create,
            machine.id,
            [
                "python3",
                "-c",
                _SERVICE_WRAPPER,
                json.dumps([service.argv, "/workspace/" + service.cwd, log, service.restart]),
            ],
            user="0:0",
            workdir="/workspace",
            stdout=False,
            stderr=False,
        )
        metadata["services"][service.name] = {"exec_id": response["Id"], "log": log, "epoch": epoch}
        write_controller_json(self.metadata_path, metadata)
        reader_dispatch(self.client.api.exec_start, response["Id"], detach=True)

    def service_status(
        self,
        service: MachineService,
        epoch: int,
        *,
        include_logs: bool = True,
    ) -> dict[str, Any]:
        metadata = self._metadata()
        record = metadata["services"].get(service.name)
        if record is None or record["epoch"] != epoch:
            return {"name": service.name, "state": "missing", "ready": False, "log_tail": ""}
        ready = False
        deadline = time.monotonic() + machine_remaining_seconds(
            service.readiness.timeout_seconds if service.readiness else 0
        )
        while True:
            machine_remaining_seconds(1)
            try:
                info = self.client.api.exec_inspect(record["exec_id"])
            except docker.errors.NotFound:
                return {"name": service.name, "state": "missing", "ready": False, "log_tail": ""}
            running = bool(info["Running"])
            if not running:
                break
            if service.readiness is None:
                ready = True
                break
            # Controller-side HTTP proof, never a generated readiness script.
            import http.client

            connection = http.client.HTTPConnection(
                self.address(), service.readiness.port, timeout=machine_remaining_seconds(2)
            )
            try:
                connection.request("GET", service.readiness.path)
                response = connection.getresponse()
                ready = 200 <= response.status < 400
                response.read(4096)
            except OSError:
                ready = False
            finally:
                connection.close()
            if ready or time.monotonic() >= deadline:
                break
            time.sleep(max(0, min(0.2, deadline - time.monotonic())))
        machine_remaining_seconds(1)
        return {
            "name": service.name,
            "state": "running" if running else "failed",
            "ready": ready,
            "log_tail": self._read_log(record["log"]) if include_logs or not ready else "",
        }

    def address(self) -> str:
        guard = self._lookup(self.client.containers, self.stem + "-guard", "namespace-guard")
        if guard is None:
            raise CellResourceError("namespace guard is missing")
        guard.reload()
        return str(guard.attrs["NetworkSettings"]["Networks"][self.internal_network]["IPAddress"])

    def stop_services(self) -> None:
        # Stop the whole container so daemonized descendants cannot keep writing.
        self._require_recovery_access("quiesce")
        self.stop()

    def stop(self) -> None:
        self._require_recovery_access("quiesce")
        self.stop_machine()
        project_postgres = self._project_postgres()
        if project_postgres is not None:
            project_postgres.stop(timeout=10)

    def stop_machine(self, *, expected_epoch: int | None = None) -> None:
        """Stop only the product container; the project database keeps running."""
        self._require_recovery_access("quiesce")
        machine = self._container()
        if machine is not None:
            if expected_epoch is not None:
                machine.reload()
                if machine.labels.get("omnia.fencing_epoch") != str(expected_epoch):
                    raise CellIdentityConflict("product stop epoch no longer owns the machine")
            machine.stop(timeout=10)

    def stop_failed_restoration(self, operation_id: UUID, fencing_epoch: int) -> None:
        """Persist the recovery hold before any intentionally failed product stop."""
        self._require_recovery_access("quiesce")
        if (not isinstance(operation_id, UUID)
                or type(fencing_epoch) is not int or fencing_epoch < 1):
            raise CellIdentityConflict("failed restoration startup identity is invalid")
        try:
            metadata = self._metadata()
            if "startup_recovery_barrier" not in metadata:
                metadata["startup_recovery_barrier"] = {
                    "version": 1, "workspace_id": str(self.workspace_id),
                    "project_id": str(self.project_id), "owner_id": str(self.owner_id),
                    "operation_id": str(operation_id), "fencing_epoch": fencing_epoch,
                    "reason": "restore_runtime_failed",
                }
                write_controller_json(self.metadata_path, metadata, durable=True)
            else:
                sync_controller_parent_chain(self.metadata_path)
        finally:
            # Disk failure never leaves a partially restored product running.
            # The earlier immutable request startup_role remains a startup hold.
            self.stop_machine(expected_epoch=fencing_epoch)

    def remove_machine(self) -> None:
        """Retire only the product container (P09); volumes, guard, proxy and the
        project database are environment resources, not part of one release."""
        require_if_configured()
        self._require_recovery_access("remove")
        machine = self._container()
        if machine is None:
            return
        machine.remove(force=True)
        if self._container() is not None:
            raise CellResourceError("machine removal was not confirmed")

    def remove(self, expected_epoch: int | None = None) -> None:
        require_if_configured()
        self._require_recovery_access("remove")
        machine = self._container()
        project_postgres = self._project_postgres()
        resources = tuple(item for item in (machine, project_postgres) if item is not None)
        if expected_epoch is not None and any(
            item.labels.get("omnia.fencing_epoch") != str(expected_epoch) for item in resources
        ):
            return
        for item in resources:
            item.remove(force=True)
        if machine is not None and self._container() is not None:
            raise CellResourceError("machine removal was not confirmed")
        if project_postgres is not None and self._project_postgres() is not None:
            raise CellResourceError("project postgres removal was not confirmed")

    def is_running(self) -> bool:
        machine = self._container()
        if machine is not None:
            machine.reload()
            if machine.status == "running":
                return True
        project_postgres = self._project_postgres()
        if project_postgres is None:
            return False
        project_postgres.reload()
        return bool(project_postgres.status == "running")

    def invalidate_retained_preview(self) -> None:
        self._require_recovery_access("quiesce")
        metadata = self._metadata()
        if "retained_preview_receipt" in metadata:
            metadata.pop("retained_preview_receipt")
            write_controller_json(self.metadata_path, metadata)

    def _retained_volume_stats(
        self, names: list[str], *, birth: bool = False,
    ) -> list[list[int]] | None:
        # One networkless helper reads inode identities only. The controller
        # need not have host filesystem access to Docker's volume directory.
        name = self.stem + "-retained-proof"
        helper = self._lookup(self.client.containers, name, "retained-proof")
        if helper is not None:
            helper.remove(force=True)
            if self._lookup(self.client.containers, name, "retained-proof") is not None:
                raise CellResourceError("retained proof helper removal was not confirmed")
        command = (
            "import json,os,stat; "
            f"s=[os.stat('/proof/'+str(i)) for i in range({len(names)})]; "
            "assert all(stat.S_ISDIR(x.st_mode) for x in s); "
            "print(json.dumps([[x.st_dev,x.st_ino,x.st_ctime_ns] for x in s]))"
        )
        if birth:
            from yleum_orchestrator.services.source_volume_identity import VOLUME_STATX_SCRIPT
            command = ("import sys\n" +
                       f"for i in range({len(names)}):\n" +
                       "    sys.argv = ['statx', '/proof/' + str(i)]\n" +
                       f"    exec({VOLUME_STATX_SCRIPT!r})\n")
        helper = reader_dispatch(self.client.containers.create,
            self.base_image,
            ["python3", "-I", "-S", "-c", command],
            name=name,
            labels=self.labels("retained-proof"),
            entrypoint=[],
            network_mode="none",
            cap_drop=["ALL"],
            privileged=False,
            read_only=True,
            security_opt=["no-new-privileges:true"],
            user="0:0",
            pids_limit=16,
            mem_limit=64 * 1024**2,
            memswap_limit=64 * 1024**2,
            nano_cpus=100_000_000,
            volumes={
                volume: {"bind": f"/proof/{index}", "mode": "ro"}
                for index, volume in enumerate(names)
            },
        )
        try:
            reader_dispatch(helper.start)
            if helper.wait(timeout=machine_remaining_seconds(15)).get("StatusCode") != 0:
                return None
            output = helper.logs(stdout=True, stderr=False)
            if len(output) > 16384:
                return None
            try:
                values = ([json.loads(line) for line in output.splitlines()]
                          if birth else json.loads(output))
            except (ValueError, TypeError):
                return None
            if (
                not isinstance(values, list)
                or len(values) != len(names)
                or any(
                    not isinstance(item, list)
                    or len(item) != (4 if birth else 3)
                    or any(type(value) is not int or value < 0 for value in item)
                    for item in values
                )
            ):
                return None
            return values
        finally:
            helper.remove(force=True)
            if self._lookup(self.client.containers, name, "retained-proof") is not None:
                raise CellResourceError("retained proof helper removal was not confirmed")

    def trusted_container_identity(self, container: Any, kind: str) -> dict[str, str] | None:
        """Bind controller-owned runtime configuration without persisting secrets."""
        container.reload()
        attrs = container.attrs
        labels = attrs.get("Config", {}).get("Labels") or {}
        if any(labels.get(key) != value for key, value in self.labels(kind).items()):
            raise CellIdentityConflict("trusted runtime ownership identity mismatch")
        started = attrs.get("State", {}).get("StartedAt")
        image = attrs.get("Image")
        if (
            container.status != "running"
            or not container.id
            or not isinstance(started, str)
            or not started
            or not isinstance(image, str)
            or not _PIN.fullmatch(image)
            or not isinstance(attrs.get("Config"), dict)
            or not isinstance(attrs.get("HostConfig"), dict)
            or not isinstance(attrs.get("NetworkSettings"), dict)
            or not isinstance(attrs.get("Mounts"), list)
            or attrs["HostConfig"].get("Privileged") is not False
        ):
            return None
        # Docker does not promise a stable order for the inspect ``Mounts``
        # array.  The order has no runtime meaning, but every mount field does:
        # canonicalize the set while keeping the complete records in the proof.
        mounts = sorted(
            attrs["Mounts"],
            key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")),
        )
        fingerprint = {
            **{key: attrs[key] for key in ("Config", "HostConfig", "NetworkSettings")},
            "Mounts": mounts,
        }
        return {
            "id": container.id,
            "started_at": started,
            "image": image,
            "configuration_digest": hashlib.sha256(
                json.dumps(fingerprint, sort_keys=True).encode(),
            ).hexdigest(),
        }

    def _retained_preview_proof(
        self,
        reference: MachineEnvironmentRef,
        *,
        epoch: int,
        retain_trusted: bool = False,
    ) -> dict[str, Any] | None:
        self.validate_restore_reference(reference)
        metadata = self._metadata()
        if (
            type(epoch) is not int
            or epoch <= 0
            or metadata.get("epoch") != epoch
            or metadata.get("environment_ref") != reference.model_dump(mode="json")
            or metadata.get("restored_image") != reference.image_id
            or metadata.get("restore_in_progress")
            or metadata.get("restore_target")
            or metadata.get("pending_image")
            or metadata.get("quiesce_state") in {"pending", "failed"}
            or reference.manifest is None
            or metadata.get("manifest") != reference.manifest.model_dump(mode="json")
            or reference.manifest.digest() != reference.manifest_digest
            or {item.name for item in reference.volumes}
            != set(self.environment_volume_names(reference.manifest))
        ):
            return None
        try:
            trusted = {}
            for suffix, kind in (
                ("dev", "development"),
                ("project-postgres", "project-postgres"),
                ("gateway", "max-gateway"),
                ("max-core", "managed-max-core"),
                ("guard", "namespace-guard"),
                ("proxy", "egress-proxy"),
            ):
                container = self._lookup(self.client.containers, self.stem + "-" + suffix, kind)
                if container is not None:
                    if not retain_trusted or suffix in {"dev", "project-postgres"}:
                        return None
                    trusted_identity = self.trusted_container_identity(container, kind)
                    if trusted_identity is None:
                        return None
                    trusted[suffix] = trusted_identity
            image = self.client.images.get(reference.image_id)
            config = image.attrs.get("Config", {})
            labels = config.get("Labels") or {}
            if image.id != reference.image_id or any(
                labels.get(key) != value for key, value in self.labels("environment").items()
            ):
                raise CellIdentityConflict("environment image project identity mismatch")
            if config.get("Env") or config.get("Entrypoint") or config.get("Cmd"):
                raise CellIdentityConflict(
                    "environment image contains unexpected runtime configuration"
                )
            daemon_id = self.client.info().get("ID")
            if not isinstance(daemon_id, str) or not daemon_id:
                return None
            identities = {}
            for item in reference.volumes:
                volume = self.client.volumes.get(item.name)
                attrs = volume.attrs
                expected = self._recovery_volume_labels(item.name)
                labels = attrs.get("Labels") or {}
                if any(labels.get(key) != value for key, value in expected.items()):
                    raise CellIdentityConflict("retained volume ownership identity mismatch")
                identity = {
                    key: attrs.get(key) for key in ("Name", "CreatedAt", "Driver", "Mountpoint")
                }
                if (
                    not all(isinstance(value, str) and value for value in identity.values())
                    or identity["Name"] != item.name
                    or identity["Driver"] != "local"
                    or attrs.get("Options")
                    or attrs.get("Scope") != "local"
                ):
                    return None
                if self.client.containers.list(all=True, filters={"volume": item.name}):
                    return None
                identities[item.name] = {**identity, "labels": labels}
            stats = self._retained_volume_stats(list(identities))
            if stats is None:
                return None
            for identity, inode in zip(identities.values(), stats, strict=True):
                identity["inode"] = inode
            return {
                "version": 2,
                "epoch": epoch,
                "daemon_id": daemon_id,
                "volumes": identities,
                "trusted": trusted,
                "reference_digest": hashlib.sha256(
                    reference.model_dump_json().encode()
                ).hexdigest(),
            }
        except TimeoutError:
            raise
        except (docker.errors.APIError, OSError):
            return None

    def _require_recovery_access(self, action: str) -> None:
        from yleum_orchestrator.services.adaptation_recovery_barrier import (
            require_machine_writers_allowed,
        )

        require_machine_writers_allowed(
            self.root / str(self.workspace_id) / "machine.json", action=action
        )
        if action in {"ensure", "exec", "service"} and (
            "startup_recovery_barrier" in self._metadata()
        ):
            # Presence, including corrupt/unknown versions, is authoritative.
            raise CellResourceError("startup recovery requires an explicit complete restoration")
        if action in {"ensure", "exec", "service"}:
            metadata = self._metadata()
            arguments = ({"recovery": metadata["startup_recovery_completed"]}
                         if "startup_recovery_completed" in metadata else {})
            require_restoration_startup_clear(
                self.root / str(self.workspace_id) / "machine.json", **arguments,
            )

    def _recovery_volume_labels(self, name: str) -> dict[str, str]:
        restored_code = re.fullmatch(re.escape(self.stem) + r"-code-[0-9a-f]{32}", name)
        if name != self.workspace_volume or restored_code is not None:
            return self.labels("project-volume")
        return {
            "omnia.managed": "true",
            "omnia.project_cell": "true",
            "omnia.workspace_id": str(self.workspace_id),
            "omnia.project_id": str(self.project_id),
            "omnia.owner_id": str(self.owner_id),
            "omnia.provider": "docker_owner_canary",
            "omnia.resource_kind": "workspace",
            "omnia.profile_version": self.resource_profile_version,
        }

    def recovery_runtime_proof(
        self, reference: MachineEnvironmentRef, *, epoch: int
    ) -> dict[str, Any]:
        metadata = self._metadata()
        if (
            metadata.get("epoch") != epoch
            or metadata.get("restore_in_progress")
            or metadata.get("restore_target")
            or metadata.get("pending_image")
            or metadata.get("quiesce_state") in {"pending", "failed"}
            or metadata.get("restored_image") != reference.image_id
            or metadata.get("environment_ref") != reference.model_dump(mode="json")
        ):
            raise CellIdentityConflict("resumed candidate environment changed")
        identities = {}
        containers = {}
        for kind, container in (
            ("development", self._container()),
            ("project-postgres", self._project_postgres()),
        ):
            if container is None:
                raise CellIdentityConflict("resumed candidate runtime is missing")
            container.reload()
            labels = container.attrs.get("Config", {}).get("Labels") or {}
            if (
                container.status != "running"
                or not container.id
                or labels.get("omnia.fencing_epoch") != str(epoch)
                or any(labels.get(k) != v for k, v in self.labels(kind).items())
                or (kind == "development" and container.attrs.get("Image") != reference.image_id)
            ):
                raise CellIdentityConflict("resumed candidate runtime ownership changed")
            identities[kind] = {"id": container.id, "image": container.attrs.get("Image")}
            containers[kind] = container
        development = containers["development"]
        postgres = containers["project-postgres"]
        namespace = (development.attrs.get("HostConfig") or {}).get("NetworkMode", "")
        if (
            not namespace.startswith("container:")
            or not self._project_postgres_matches(
                postgres, namespace.removeprefix("container:"), epoch
            )
            or postgres.attrs.get("Image") != self.client.images.get(self.postgres_image).id
            or reference.manifest is None
        ):
            raise CellIdentityConflict("resumed candidate database binding changed")
        expected_mounts = {
            **self.volume_mapping(reference.manifest),
            self.stem + "-logs": {"bind": "/run/omnia-logs", "mode": "rw"},
        }
        actual_mounts = {
            item.get("Name"): {
                "bind": item.get("Destination"), "mode": "rw" if item.get("RW") else "ro"
            }
            for item in development.attrs.get("Mounts", []) if item.get("Type") == "volume"
        }
        if actual_mounts != expected_mounts or any(
            item.get("Type") not in {"volume", "tmpfs"}
            for item in development.attrs.get("Mounts", [])
        ):
            raise CellIdentityConflict("resumed candidate source mounts changed")
        own_ids = {item["id"] for item in identities.values()}
        for volume in reference.volumes:
            if any(
                item.id not in own_ids
                for item in self.client.containers.list(all=True, filters={"volume": volume.name})
            ):
                raise CellIdentityConflict("resumed candidate has an unknown volume writer")
        return {
            "epoch": epoch,
            "containers": identities,
            "reference": reference.model_dump(mode="json"),
        }

    def recovery_volume_identity(self, reference: MachineEnvironmentRef) -> str:
        """Current controller-owned volume incarnations, including the candidate DB."""
        from yleum_orchestrator.services.restoration_binding import canonical_digest
        from yleum_orchestrator.services.source_volume_identity import volume_incarnation

        self.validate_restore_reference(reference)
        if reference.manifest is None or set(item.name for item in reference.volumes) != set(
            self.environment_volume_names(reference.manifest)
        ):
            raise CellIdentityConflict("recovery volume scope changed")
        snapshots: dict[str, dict[str, Any]] = {}
        for item in reference.volumes:
            attrs = self.client.volumes.get(item.name).attrs
            labels = attrs.get("Labels") or {}
            if any(labels.get(k) != v for k, v in self._recovery_volume_labels(item.name).items()):
                raise CellIdentityConflict("recovery volume ownership changed")
            snapshots[item.name] = json.loads(json.dumps(attrs))
        stats = self._retained_volume_stats(list(snapshots), birth=True)
        if stats is None or len(stats) != len(snapshots):
            raise CellResourceError("recovery volume birth identity unavailable")
        daemon = self.client.info().get("ID")
        identities = {}
        for (name, attrs), stat_values in zip(snapshots.items(), stats, strict=True):
            if self.client.volumes.get(name).attrs != attrs:
                raise CellIdentityConflict("recovery volume changed during probe")
            identities[name] = volume_incarnation(
                daemon_id=daemon,
                name=name,
                metadata=attrs,
                labels=attrs["Labels"],
                stat_output=json.dumps(stat_values).encode(),
            )
        return canonical_digest(identities)

    def record_retained_preview(
        self,
        reference: MachineEnvironmentRef,
        *,
        epoch: int,
        retain_trusted: bool = False,
    ) -> bool:
        self.invalidate_retained_preview()
        proof = self._retained_preview_proof(reference, epoch=epoch, retain_trusted=retain_trusted)
        if proof is None:
            return False
        metadata = self._metadata()
        metadata["retained_preview_receipt"] = proof
        write_controller_json(self.metadata_path, metadata)
        return True

    def consume_retained_preview(self, reference: MachineEnvironmentRef, *, epoch: int) -> bool:
        self._require_recovery_access("restore")
        receipt = self._metadata().get("retained_preview_receipt")
        # Consume before examining Docker, so failure/interruption cannot leave
        # a usable receipt after a new execution or partially restored volume.
        self.invalidate_retained_preview()
        if not isinstance(receipt, dict):
            return False
        return (
            self._retained_preview_proof(
                reference,
                epoch=epoch,
                retain_trusted=bool(receipt.get("trusted")),
            )
            == receipt
        )

    def can_reuse_image(self, reference: MachineEnvironmentRef) -> bool:
        if reference.workspace_id != self.workspace_id:
            raise CellIdentityConflict("environment workspace identity mismatch")
        if reference.base_image != self.base_image:
            return False
        try:
            machine = self._container()
            if machine is None:
                return False
            machine.reload()
            labels = machine.attrs.get("Config", {}).get("Labels") or {}
            if any(labels.get(key) != value for key, value in self.labels("development").items()):
                raise CellIdentityConflict("machine development identity mismatch")
            if machine.status != "exited" or machine.attrs.get("Image") != reference.image_id:
                return False
            image = self.client.images.get(reference.image_id)
            config = image.attrs.get("Config", {})
            labels = config.get("Labels") or {}
            if image.id != reference.image_id or any(
                labels.get(key) != value for key, value in self.labels("environment").items()
            ):
                raise CellIdentityConflict("environment image project identity mismatch")
            if config.get("Env") or config.get("Entrypoint") or config.get("Cmd"):
                raise CellIdentityConflict(
                    "environment image contains unexpected runtime configuration"
                )
            machine_remaining_seconds(1)
            # Docker encodes an empty Go slice as either [] or null. SDK 7.1
            # returns the decoded JSON only after checking HTTP success.
            changes = machine.diff()
            return changes is None or (isinstance(changes, list) and changes == [])
        except TimeoutError:
            raise
        except (docker.errors.APIError, OSError):
            return False

    def export_image(self) -> tuple[str, Iterable[bytes]]:
        self._require_recovery_access("capture")
        machine = self._container()
        if machine is None:
            raise CellResourceError("cannot snapshot a missing machine")
        machine.reload()
        if machine.status == "running":
            raise CellResourceError("mutable machine cannot be snapshotted")
        # Docker commit merges empty arrays with inherited runtime configuration.
        # Export/import rootfs instead, with *only* trusted ownership labels.
        # Named volumes, tmpfs and public config bind mounts are absent from rootfs export.
        with tempfile.TemporaryFile(dir=self.root) as rootfs:
            size = 0
            for chunk in machine.export():
                machine_remaining_seconds(1)
                size += len(chunk)
                if size > self.disk_bytes:
                    raise CellResourceError("rootfs export exceeds admitted disk budget")
                rootfs.write(chunk)
            rootfs.seek(0)
            machine_remaining_seconds(1)
            response = self.client.api.import_image(
                src=rootfs,
                changes=[
                    f"LABEL {key}={value}" for key, value in self.labels("environment").items()
                ],
            )
        if isinstance(response, bytes):
            response = response.decode("utf-8")
        records = [json.loads(line) for line in response.splitlines() if line.strip()]
        image_id = next(
            (
                item.get("status", "")
                for item in records
                if re.fullmatch(r"sha256:[0-9a-f]{64}", item.get("status", ""))
            ),
            None,
        )
        if image_id is None or any("error" in item for item in records):
            raise CellResourceError("sanitized rootfs import failed")
        image = self.client.images.get(image_id)
        return image.id, image.save(named=False)

    def prepare_capture(self) -> None:
        self._require_recovery_access("capture")
        metadata = self._metadata()
        if metadata.get("restore_in_progress"):
            raise CellResourceError("incomplete restore cannot be captured")
        if metadata.get("quiesce_state") in {"pending", "failed"}:
            raise CellResourceError("quiesce is incomplete; restore a known complete checkpoint")
        machine = self._container()
        if machine is None:
            return
        machine.reload()
        manifest = MachineManifest.model_validate(metadata["manifest"])
        if not manifest.data_stores:
            return
        if machine.status != "running":
            if (
                metadata.get("quiesce_container") != machine.id
                or metadata.get("quiesce_state") != "complete"
            ):
                raise CellResourceError("stopped data store has no successful quiesce proof")
            return
        metadata.update(quiesce_state="pending", quiesce_container=machine.id)
        write_controller_json(self.metadata_path, metadata)
        tasks = {task.name: task for task in manifest.tasks}
        try:
            for name in dict.fromkeys(store.quiesce_task for store in manifest.data_stores):
                task = tasks[name]
                operation = self.exec_start(task.argv, task.cwd, str(uuid4()))
                deadline = time.monotonic() + machine_remaining_seconds(task.timeout_seconds)
                while time.monotonic() < deadline:
                    result = self.exec_status(operation)
                    if not result["running"]:
                        if result["exit_code"] != 0:
                            raise CellResourceError(
                                f"quiesce task {name} failed: {result['output']}"
                            )
                        break
                    time.sleep(max(0, min(0.2, deadline - time.monotonic())))
                else:
                    machine_remaining_seconds(1)
                    raise CellResourceError(f"quiesce task {name} timed out")
        except BaseException:
            metadata = self._metadata()
            metadata["quiesce_state"] = "failed"
            write_controller_json(self.metadata_path, metadata)
            try:
                self.stop()
            finally:
                raise
        metadata = self._metadata()
        metadata["quiesce_state"] = "complete"
        write_controller_json(self.metadata_path, metadata)

    def _reconcile_recovery_helpers(self) -> None:
        # Names/labels are durable Docker identity even if the controller died
        # after create but before recording the returned id. Reconcile legacy
        # random-name helpers as well as the current deterministic names.
        selector = [
            f"{key}={value}"
            for key, value in self.labels("restore-check").items()
            if key != "omnia.resource_kind"
        ]
        for helper in self.client.containers.list(all=True, filters={"label": selector}):
            labels = helper.attrs.get("Config", {}).get("Labels") or {}
            kind = labels.get("omnia.resource_kind")
            if kind not in {
                "restore-check",
                "archive",
                "project-postgres-prepare",
                "project-postgres-init",
                "project-postgres-restore",
                "retained-proof",
            }:
                continue
            if any(labels.get(key) != value for key, value in self.labels(kind).items()):
                raise CellIdentityConflict("recovery helper identity mismatch")
            helper.remove(force=True)
            try:
                self.client.containers.get(helper.id)
            except docker.errors.NotFound:
                continue
            raise CellResourceError("recovery helper process death is unverified")

    def validate_restore(self, reference: MachineEnvironmentRef) -> None:
        self._reconcile_recovery_helpers()
        self._prepare_project_postgres_volume()
        helper_name = self.stem + "-project-postgres-restore-check"
        helper = self._lookup(self.client.containers, helper_name, "project-postgres-restore")
        if helper is not None:
            helper.remove(force=True)
        helper = reader_dispatch(self.client.containers.create,
            self.postgres_image,
            [
                "postgres",
                "-D",
                _PROJECT_POSTGRES_DATA,
                "-c",
                f"listen_addresses={_PROJECT_POSTGRES_HOST}",
                "-c",
                "unix_socket_directories=/tmp",
                "-c",
                "hba_file=" + _PROJECT_POSTGRES_DATA + "/pg_hba.conf",
            ],
            name=helper_name,
            labels=self.labels("project-postgres-restore"),
            detach=True,
            entrypoint=[],
            network_mode="none",
            user=_PROJECT_POSTGRES_USER,
            cap_drop=["ALL"],
            privileged=False,
            security_opt=["no-new-privileges:true"],
            read_only=True,
            mem_limit=self.project_postgres_memory_bytes,
            memswap_limit=self.project_postgres_memory_bytes,
            nano_cpus=int(self.project_postgres_cpu_cores * 1_000_000_000),
            pids_limit=128,
            volumes={
                self.project_postgres_volume: {
                    "bind": _PROJECT_POSTGRES_DATA,
                    "mode": "rw",
                }
            },
            tmpfs={
                "/tmp": "size=32m",
            },
            environment={"PGDATA": _PROJECT_POSTGRES_DATA},
            log_config=docker.types.LogConfig(
                type="json-file", config={"max-size": "1m", "max-file": "1"}
            ),
        )
        try:
            reader_dispatch(helper.start)
            self._wait_project_postgres_ready(helper)
            smoke = reader_dispatch(helper.exec_run,
                [
                    "psql",
                    "-h",
                    "/tmp",
                    "-U",
                    _PROJECT_POSTGRES_USER,
                    "-d",
                    _PROJECT_POSTGRES_DB,
                    "-Atc",
                    "select 1",
                ],
                environment={},
                user=_PROJECT_POSTGRES_USER,
            )
            output = smoke.output if isinstance(smoke.output, bytes) else str(smoke.output).encode()
            if smoke.exit_code != 0 or output.strip() != b"1":
                raise CellResourceError("project postgres restore smoke failed")
        finally:
            if (
                self._lookup(self.client.containers, helper_name, "project-postgres-restore")
                is not None
            ):
                helper.remove(force=True)
        manifest = reference.manifest
        if manifest is None:
            # Older environment artifacts had no declared data-store checks.
            if MachineManifest.model_validate(self._metadata()["manifest"]).data_stores:
                raise CellResourceError("data-store restore requires its captured manifest")
            return
        tasks = {task.name: task for task in manifest.tasks}
        for name in dict.fromkeys(store.restore_check_task for store in manifest.data_stores):
            task = tasks[name]
            helper = reader_dispatch(self.client.containers.create,
                self._metadata()["pending_image"],
                task.argv,
                entrypoint=[],
                detach=True,
                name=self.stem + "-restore-check",
                labels=self.labels("restore-check"),
                working_dir="/workspace/" + task.cwd,
                network_mode="none",
                cap_drop=["ALL"],
                cap_add=list(_USERLAND_CAPS),
                privileged=False,
                security_opt=["no-new-privileges:true"],
                user="0:0",
                volumes=self.volume_mapping(manifest),
                mem_limit=self.memory_bytes,
                memswap_limit=self.memory_bytes,
                nano_cpus=int(self.cpu_cores * 1_000_000_000),
                pids_limit=self.pids,
                tmpfs={"/tmp": "size=128m", "/run": "size=32m"},
                log_config=docker.types.LogConfig(
                    type="json-file", config={"max-size": "1m", "max-file": "1"}
                ),
            )
            try:
                reader_dispatch(helper.start)
                outcome = helper.wait(timeout=machine_remaining_seconds(task.timeout_seconds))
                if outcome.get("StatusCode") != 0:
                    raise CellResourceError(f"restore check {name} failed")
            finally:
                self._reconcile_recovery_helpers()

    def import_image(self, path: Path, image_id: str) -> None:
        self._require_recovery_access("restore")
        with path.open("rb") as handle:
            loaded = self.client.images.load(handle)
        if len(loaded) != 1 or loaded[0].id != image_id:
            raise CellIdentityConflict("environment image identity mismatch")
        config = loaded[0].attrs.get("Config", {})
        if config.get("Env") or config.get("Entrypoint") or config.get("Cmd"):
            raise CellIdentityConflict(
                "environment image contains unexpected runtime configuration"
            )
        labels = config.get("Labels") or {}
        if any(labels.get(key) != value for key, value in self.labels("environment").items()):
            raise CellIdentityConflict("environment image project identity mismatch")
        metadata = self._metadata()
        if not metadata.get("restore_in_progress"):
            raise CellResourceError("image import requires a durable restore barrier")
        metadata["pending_image"] = image_id
        write_controller_json(self.metadata_path, metadata)

    def _reference_cache_volume(self, reference: MachineEnvironmentRef) -> str | None:
        if reference.manifest is None:
            return None
        pattern = re.escape(self.stem) + r"-data-omnia-next-[0-9a-f]{24}"
        caches = [item.name for item in reference.volumes if re.fullmatch(pattern, item.name)]
        if len(caches) != 1:
            raise CellIdentityConflict("environment cache volume identity is ambiguous")
        return caches[0]

    def validate_restore_reference(self, reference: MachineEnvironmentRef) -> None:
        if reference.workspace_id != self.workspace_id or reference.base_image != self.base_image:
            raise CellIdentityConflict("environment restore identity mismatch")
        if reference.manifest is not None:
            actual = {volume.name for volume in reference.volumes}
            captured_cache = self._reference_cache_volume(reference)
            current = {
                captured_cache if name == self.next_cache_volume else name
                for name in self.environment_volume_names(reference.manifest)
            }
            legacy = current - {self.project_postgres_volume}
            if len(actual) != len(reference.volumes) or actual not in (current, legacy):
                raise CellIdentityConflict("environment volume set differs from captured manifest")
        allowed_prefix = self.stem + "-data-"
        if any(
            volume.name
            not in (self.workspace_volume, self.stem + "-home", self.project_postgres_volume)
            and not re.fullmatch(re.escape(allowed_prefix) + r"[a-z][a-z0-9_-]{0,62}", volume.name)
            for volume in reference.volumes
        ):
            raise CellIdentityConflict("environment volume identity mismatch")

    def begin_restore(self, reference: MachineEnvironmentRef) -> None:
        self._require_recovery_access("restore")
        self.invalidate_retained_preview()
        self.validate_restore_reference(reference)
        metadata = self._metadata()
        self._reconcile_recovery_helpers()
        if not metadata.get("restore_in_progress"):
            if self._container() is not None and metadata.get("quiesce_state") not in {
                "pending",
                "failed",
            }:
                # Keep the previous complete data/rootfs pair recoverable if any
                # new volume import fails. These private immutable artifacts are
                # retained until an operator chooses a recovery revision.
                self._checkpoint_for_recreate(MachineManifest.model_validate(metadata["manifest"]))
                metadata = self._metadata()
            metadata["rollback_ref"] = metadata.get("environment_ref")
            metadata["restore_in_progress"] = True
            write_controller_json(self.metadata_path, metadata)
        metadata["restore_target"] = reference.model_dump(mode="json")
        metadata.pop("pending_image", None)
        captured_cache = self._reference_cache_volume(reference)
        if captured_cache is not None:
            # Bind restore checks and the eventual runtime to the checkpoint cache,
            # even if a newer requested identity was persisted before interruption.
            self._volume(captured_cache)
            metadata["next_cache_key"] = captured_cache.rsplit("-", 1)[1]
        write_controller_json(self.metadata_path, metadata)
        self.remove()
        if self.project_postgres_volume not in {item.name for item in reference.volumes}:
            self._reset_project_postgres_volume()

    def _reset_project_postgres_volume(self) -> None:
        volume = self._lookup(self.client.volumes, self.project_postgres_volume, "project-volume")
        if volume is not None:
            volume.remove()
            if (
                self._lookup(self.client.volumes, self.project_postgres_volume, "project-volume")
                is not None
            ):
                raise CellResourceError("project postgres volume removal was not confirmed")
        self._volume(self.project_postgres_volume)

    def finish_restore(self) -> None:
        self._require_recovery_access("restore")
        self._reconcile_recovery_helpers()
        metadata = self._metadata()
        if not metadata.get("restore_in_progress") or not metadata.get("pending_image"):
            raise CellResourceError("restore cannot activate an incomplete environment")
        reference = MachineEnvironmentRef.model_validate(metadata["restore_target"])
        self.validate_restore_reference(reference)
        if metadata["pending_image"] != reference.image_id:
            raise CellIdentityConflict("restore activation image changed")
        completion = restoration_recovery_completion(
            self.root / str(self.workspace_id) / "machine.json", reference.sha256,
        )
        StartupJournal(self.root, self.workspace_id).resolve_by_restoration(reference.sha256)
        metadata["restored_image"] = metadata.pop("pending_image")
        metadata["environment_ref"] = metadata.pop("restore_target")
        metadata["restore_in_progress"] = False
        metadata["quiesce_state"] = None
        # Only MachineEnvironmentStore's verified full restore reaches this
        # completion boundary; a new lease, source edit or ensure never clears it.
        metadata.pop("startup_recovery_barrier", None)
        metadata["startup_recovery_completed"] = completion
        metadata.pop("quiesce_container", None)
        metadata["services"] = {}
        write_controller_json(self.metadata_path, metadata)
        from yleum_orchestrator.services.source_write_journal import _sync_directory

        _sync_directory(self.metadata_path.parent)

    @staticmethod
    def _restoration_identity_labels(
        operation_id: UUID,
        *,
        purpose: str,
        binding_digest: str,
        artifact_digest: str,
    ) -> dict[str, str]:
        if (
            not isinstance(operation_id, UUID)
            or purpose not in {"code", "database"}
            or re.fullmatch(r"[0-9a-f]{64}", binding_digest) is None
            or re.fullmatch(r"[0-9a-f]{64}", artifact_digest) is None
        ):
            raise CellIdentityConflict("restoration volume identity is invalid")
        return {
            "omnia.restoration_operation_id": str(operation_id),
            "omnia.restoration_purpose": purpose,
            "omnia.restoration_binding_digest": binding_digest,
            "omnia.restoration_artifact_digest": artifact_digest,
        }

    def restoration_volume_labels(
        self,
        operation_id: UUID,
        *,
        purpose: str,
        binding_digest: str,
        artifact_digest: str,
    ) -> dict[str, str]:
        return self._restoration_identity_labels(
            operation_id,
            purpose=purpose,
            binding_digest=binding_digest,
            artifact_digest=artifact_digest,
        )

    def _restoration_volume(
        self,
        operation_id: UUID,
        *,
        purpose: str,
        binding_digest: str,
        artifact_digest: str,
        allow_missing: bool,
    ) -> tuple[str, Any | None, dict[str, str]]:
        suffix = "code" if purpose == "code" else "db"
        name = f"{self.stem}-{suffix}-{operation_id.hex}"
        immutable = self._restoration_identity_labels(
            operation_id,
            purpose=purpose,
            binding_digest=binding_digest,
            artifact_digest=artifact_digest,
        )
        volume = self._lookup(self.client.volumes, name, "project-volume")
        if volume is None:
            if allow_missing:
                return name, None, immutable
            raise CellIdentityConflict("restoration volume is missing")
        attrs = volume.attrs or {}
        labels = attrs.get("Labels") or {}
        if attrs.get("Name") != name or any(
            labels.get(key) != value for key, value in immutable.items()
        ):
            raise CellIdentityConflict("restoration volume identity mismatch")
        return name, volume, immutable

    def _require_restoration_volume_detached(self, name: str, *, purpose: str) -> None:
        metadata = self._metadata()
        if purpose == "database" and name == self.project_postgres_volume:
            raise CellIdentityConflict("active restoration database cannot be imported or removed")
        active_code = metadata.get("active_code_volume", self.workspace_volume)
        if purpose == "code" and name in {self.workspace_volume, active_code}:
            raise CellIdentityConflict("active restoration code cannot be removed")
        if self.client.containers.list(all=True, filters={"volume": name}):
            raise CellIdentityConflict("attached restoration volume cannot be imported or removed")

    @staticmethod
    def _archive_digest(path: Path) -> str:
        if path.is_symlink() or not path.is_file():
            raise CellIdentityConflict("restoration database archive is unavailable")
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _archive_helper(
        self,
        volume: str,
        *,
        writable: bool,
        restoration_identity: dict[str, str] | None = None,
    ) -> Any:
        if restoration_identity is None:
            metadata = self._metadata()
            manifest = MachineManifest.model_validate(metadata["manifest"])
            allowed: dict[str, dict[str, str]] = {
                name: {} for name in self.environment_volume_names(manifest)
            }
            if not writable and volume not in allowed:
                allowed[self._bound_next_cache_volume()] = {}
            if metadata.get("restore_in_progress"):
                allowed = {item["name"]: {} for item in metadata["restore_target"]["volumes"]}
        else:
            allowed = {}
            if not writable:
                raise CellIdentityConflict("restoration archive authorization is invalid")
            resource = self._lookup(self.client.volumes, volume, "project-volume")
            labels = (resource.attrs.get("Labels") or {}) if resource is not None else {}
            if resource is None or any(
                labels.get(key) != value for key, value in restoration_identity.items()
            ):
                raise CellIdentityConflict("restoration archive identity mismatch")
            allowed[volume] = {}
        if volume not in allowed:
            raise CellIdentityConflict("volume is not owned by this machine")
        if not writable:
            # A read-only Docker named-volume mount still creates a missing volume.
            # Validate its existence and full ownership before creating the helper.
            if volume == self.workspace_volume and not re.fullmatch(
                re.escape(self.stem) + r"-code-[0-9a-f]{32}", volume
            ):
                try:
                    resource = self.client.volumes.get(volume)
                except docker.errors.NotFound as exc:
                    raise CellIdentityConflict("archive source volume is missing") from exc
                expected = {
                    "omnia.managed": "true", "omnia.project_cell": "true",
                    "omnia.workspace_id": str(self.workspace_id),
                    "omnia.project_id": str(self.project_id),
                    "omnia.owner_id": str(self.owner_id),
                    "omnia.provider": "docker_owner_canary", "omnia.resource_kind": "workspace",
                    "omnia.profile_version": self.resource_profile_version,
                }
                labels = resource.attrs.get("Labels") or {}
                if any(labels.get(key) != value for key, value in expected.items()):
                    raise CellIdentityConflict("archive source volume identity mismatch")
            elif self._lookup(self.client.volumes, volume, "project-volume") is None:
                raise CellIdentityConflict("archive source volume is missing")
        return reader_dispatch(self.client.containers.create,
            self.base_image,
            ["python3", "-c", "import signal; signal.pause()"],
            entrypoint=[],
            name=self.stem + "-archive",
            labels=self.labels("archive"),
            network_mode="none",
            cap_drop=["ALL"],
            # PostgreSQL owns PGDATA as uid 70 with mode 0700.  The restore
            # helper is root but, after cap_drop=ALL, root cannot traverse or
            # clear that directory.  Grant the one filesystem capability only
            # to writable restore helpers; they remain networkless and receive
            # exactly one controller-owned volume.
            cap_add=["DAC_OVERRIDE"] if writable else [],
            privileged=False,
            read_only=True,
            security_opt=["no-new-privileges:true"],
            user="0:0",
            pids_limit=16,
            mem_limit=64 * 1024**2,
            volumes={volume: {"bind": "/volume", "mode": "rw" if writable else "ro"}},
        )

    def export_volume(self, name: str) -> Iterable[bytes]:
        self._require_recovery_access("capture")
        self._reconcile_recovery_helpers()
        helper = self._archive_helper(name, writable=False)
        try:
            chunks, _stat = helper.get_archive("/volume/.")
            yield from chunks
        finally:
            helper.remove(force=True)

    def import_volume(self, name: str, path: Path) -> None:
        self._require_recovery_access("restore")
        self._reconcile_recovery_helpers()
        helper = self._archive_helper(name, writable=True)
        try:
            # Import into a new/empty named volume; never merge an old revision.
            reader_dispatch(helper.start)
            result = reader_dispatch(helper.exec_run,
                [
                    "python3",
                    "-c",
                    "import os,shutil; "
                    "[(shutil.rmtree('/volume/'+p) if os.path.isdir('/volume/'+p) "
                    "and not os.path.islink('/volume/'+p) else "
                    "os.unlink('/volume/'+p)) for p in os.listdir('/volume')]",
                ]
            )
            if result.exit_code != 0:
                raise CellResourceError("cannot clear owned volume for restore")
            with path.open("rb") as handle:
                if not reader_dispatch(helper.put_archive, "/volume", handle):
                    raise CellResourceError("volume archive restore failed")
        finally:
            helper.remove(force=True)

    def import_restoration_database(
        self,
        operation_id: UUID,
        path: Path,
        *,
        binding_digest: str,
        artifact_digest: str,
    ) -> None:
        """Import one bound empty-restoration DB without authorizing arbitrary volumes."""
        self._require_recovery_access("restore")
        self._reconcile_recovery_helpers()
        name, _volume, immutable = self._restoration_volume(
            operation_id,
            purpose="database",
            binding_digest=binding_digest,
            artifact_digest=artifact_digest,
            allow_missing=False,
        )
        self._require_restoration_volume_detached(name, purpose="database")
        if self._archive_digest(path) != artifact_digest:
            raise CellIdentityConflict("restoration database artifact changed")
        helper = self._archive_helper(
            name,
            writable=True,
            restoration_identity=immutable,
        )
        try:
            reader_dispatch(helper.start)
            result = reader_dispatch(helper.exec_run,
                [
                    "python3",
                    "-c",
                    "import os,shutil; "
                    "[(shutil.rmtree('/volume/'+p) if os.path.isdir('/volume/'+p) "
                    "and not os.path.islink('/volume/'+p) else "
                    "os.unlink('/volume/'+p)) for p in os.listdir('/volume')]",
                ]
            )
            if result.exit_code != 0:
                raise CellResourceError("cannot clear owned restoration database")
            with path.open("rb") as handle:
                if not reader_dispatch(helper.put_archive, "/volume", handle):
                    raise CellResourceError("restoration database archive restore failed")
        finally:
            helper.remove(force=True)

    def cleanup_reverted_restoration(
        self,
        operation_id: UUID,
        *,
        binding_digest: str,
        code_artifact_digest: str,
        database_artifact_digest: str,
    ) -> None:
        """Remove only the detached, exactly-bound pair of a reverted operation."""
        require_if_configured()
        self._require_recovery_access("remove")
        self._reconcile_recovery_helpers()
        candidates: list[tuple[str, Any, str]] = []
        for purpose, artifact_digest in (
            ("code", code_artifact_digest),
            ("database", database_artifact_digest),
        ):
            name, volume, _immutable = self._restoration_volume(
                operation_id,
                purpose=purpose,
                binding_digest=binding_digest,
                artifact_digest=artifact_digest,
                allow_missing=True,
            )
            if volume is None:
                continue
            self._require_restoration_volume_detached(name, purpose=purpose)
            candidates.append((name, volume, purpose))
        for name, volume, _purpose in candidates:
            try:
                volume.remove()
            except docker.errors.NotFound:
                continue
            if self._lookup(self.client.volumes, name, "project-volume") is not None:
                raise CellResourceError("reverted restoration volume removal was not confirmed")
