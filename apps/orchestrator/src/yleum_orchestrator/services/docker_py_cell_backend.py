"""docker-py adapter for Project Cell resource management."""

from __future__ import annotations

import asyncio
import contextlib
import io
import posixpath
import shlex
import tarfile
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from math import ceil
from pathlib import PurePosixPath
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import docker  # type: ignore[import-untyped]
import requests

from yleum_orchestrator.core.cell_resources import (
    CellIdentityConflict,
    CellResourceError,
    CellResourceNames,
    validate_checkpoint_ref,
)
from yleum_orchestrator.core.labels import with_both
from yleum_orchestrator.core.workspace_provider import WorkspaceProviderUnavailable
from yleum_orchestrator.services.docker_cell_resources import (
    DockerCommandResult,
    DockerContainerRecord,
    DockerContainerSpec,
    DockerNetworkRecord,
    DockerVolumeRecord,
)
from yleum_orchestrator.services.generation_reader_inventory import (
    ShellStartDeadlineExceeded,
    dispatch_command_start,
    reader_dispatch,
    remaining_shell_work,
    require_if_configured,
)
from yleum_orchestrator.services.project_machine import machine_budget, machine_effect
from yleum_orchestrator.services.source_write_journal import (
    expected_source_volume_identity,
    plan_source_helper,
)
from yleum_orchestrator.services.volume_source_write import (
    SOURCE_FILE_LIMIT,
    TOTAL_LIMIT,
    writer_program,
)

_VOLUME_ROOT = "/volume"
_POSTGRES_ROOT = "/var/lib/postgresql"
_POSTGRES_DATA = "/var/lib/postgresql/PGDATA"
_POSTGRES_PASSWORD_FILE = "/run/secrets/postgres-password.txt"
_POSTGRES_CELL_HBA_RULE = "host all all samenet scram-sha-256"
# Остановленную базу поднимают только на время чтения дампа: postgres
# открывается за секунды, и ждать его дольше половины минуты незачем.
_POSTGRES_WAKE_ATTEMPTS = 30
_POSTGRES_WAKE_INTERVAL_SECONDS = 1.0
_REDIS_DATA = "/data"
_WORKSPACE_SOURCE = "/workspace-src"
_WORKSPACE_RUN_ROOT = "/work"
_AGENT_HOME_ROOT = "/root"
# A file helper must not run forever if its owning orchestrator process dies.
# This exceeds the SDK's per-call timeout; it is not an agent execution limit.
_HELPER_SLEEP = ["sleep", "300"]
_HELPER_TMPFS = {
    "/tmp": "rw,nosuid,nodev,noexec,size=32m",
    "/run": "rw,nosuid,nodev,noexec,size=16m",
}
_DEFAULT_TMPFS = {
    "/tmp": "rw,nosuid,nodev,noexec,size=64m",
    "/run": "rw,nosuid,nodev,noexec,size=16m",
}
_POSTGRES_TMPFS = {
    **_DEFAULT_TMPFS,
    "/var/run/postgresql": "rw,nosuid,nodev,noexec,size=16m",
    # Mask the image-declared VOLUME. PGDATA lives in the explicitly managed
    # retained volume at /var/lib/postgresql/PGDATA; without this override
    # Docker creates an unlabeled anonymous volume for every cell.
    "/var/lib/postgresql/data": "rw,nosuid,nodev,noexec,size=1m",
}
_CPU_PERIOD = 100_000
_HELPER_MEMORY_LIMIT_BYTES = 256 * 1024 * 1024
_HELPER_PIDS_LIMIT = 64
_ARCHIVE_LIMIT_BYTES = 128 * 1024 * 1024
_VOLUME_ARCHIVE_SOCKET_TIMEOUT_SECONDS = 60.0
_POSTGRES_VOLUME_PROBE_TIMEOUT_SECONDS = 30.0
_WORKSPACE_SOURCE_STREAM_TIMEOUT_SECONDS = 60.0
_WORKSPACE_SOURCE_STDERR_LIMIT_BYTES = 64 * 1024
_ONE_SHOT_HELPERS = frozenset({"postgres-ownership", "postgres-init"})
_WORKSPACE_SYNC_PRESERVE_PATTERNS = (
    "node_modules",
    ".next",
    ".pnpm-store",
    ".git",
    "dist",
    "build",
    ".venv",
    "vendor",
    "__pycache__",
    ".env",
    ".env.*",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
)
_WORKSPACE_SYNC_EXCLUDES = (
    *(f"./{item}" for item in _WORKSPACE_SYNC_PRESERVE_PATTERNS),
    "*/.env",
    "*/.env.*",
    "*/secrets.json",
    "*/secrets.yaml",
    "*/secrets.yml",
)
_WORKSPACE_SOURCE_ARCHIVE_EXCLUDES = tuple(
    dict.fromkeys(
        (
            *(f"./{item}" for item in _WORKSPACE_SYNC_PRESERVE_PATTERNS),
            *(f"*/{item}" for item in _WORKSPACE_SYNC_PRESERVE_PATTERNS),
            # TypeScript writes this cache during checks. Keep it on disk,
            # outside source snapshots and their bounded payload budget.
            "*.tsbuildinfo",
        )
    )
)


def _normalize_volume_path(path: str) -> str:
    candidate = PurePosixPath(str(path))
    normalized = posixpath.normpath(candidate.as_posix()).lstrip("/")
    normalized_path = PurePosixPath(normalized)
    if (
        normalized in {"", "."}
        or normalized_path.is_absolute()
        or ".." in normalized_path.parts
    ):
        raise CellResourceError(f"invalid volume path: {path}")
    return normalized_path.as_posix()


def _read_archive_bytes(
    chunks: Iterable[bytes | bytearray],
    *,
    label: str,
    max_bytes: int = _ARCHIVE_LIMIT_BYTES,
) -> bytes:
    parts: list[bytes] = []
    total = 0
    for chunk in chunks:
        if not isinstance(chunk, (bytes, bytearray)):
            raise CellResourceError(f"{label} returned invalid archive chunk")
        data = bytes(chunk)
        total += len(data)
        if total > max_bytes:
            raise CellResourceError(f"{label} archive exceeds {max_bytes} bytes")
        parts.append(data)
    return b"".join(parts)


def _read_source_exec_frames(channel: Any, *, max_bytes: int) -> bytes:
    """Read Docker's non-TTY binary frames with a finite overall deadline.

    docker-py7's frame iterator waits in an unbounded poll and treats partial
    headers/bodies as EOF. This bounded reader must reject either truncation.
    """
    deadline = time.monotonic() + _WORKSPACE_SOURCE_STREAM_TIMEOUT_SECONDS
    output = bytearray()
    stderr_bytes = 0

    def receive(size: int, *, allow_eof: bool = False) -> bytes:
        data = bytearray()
        while len(data) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CellResourceError("workspace source archive stream timed out")
            channel.settimeout(remaining)
            chunk = channel.recv(min(size - len(data), 65536))
            if not isinstance(chunk, bytes) or len(chunk) > size - len(data):
                raise CellResourceError("workspace source archive returned invalid stream bytes")
            if not chunk:
                if allow_eof and not data:
                    return b""
                raise CellResourceError("workspace source archive stream was truncated")
            data.extend(chunk)
        return bytes(data)

    while header := receive(8, allow_eof=True):
        stream = header[0]
        if stream not in {1, 2} or header[1:4] != b"\0\0\0":
            raise CellResourceError("workspace source archive returned invalid stream header")
        size = int.from_bytes(header[4:], "big")
        if stream == 1:
            if len(output) + size > max_bytes:
                raise CellResourceError(f"workspace source archive exceeds {max_bytes} bytes")
        else:
            stderr_bytes += size
            if stderr_bytes > _WORKSPACE_SOURCE_STDERR_LIMIT_BYTES:
                raise CellResourceError("workspace source archive stderr exceeds budget")
            # Keep diagnostics out of binary source and public exceptions. Tar's
            # exit status, checked separately, decides whether warnings are fatal.
        while size:
            chunk = receive(min(size, 65536))
            size -= len(chunk)
            if stream == 1:
                output.extend(chunk)
    return bytes(output)


def _source_archive_to_files(raw: bytes) -> dict[str, bytes]:
    """Accept a complete uncompressed source tar, including its EOF blocks."""
    try:
        if len(raw) % 512:
            raise ValueError("partial tar block")
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            end = 0
            for member in archive.getmembers():
                end = member.offset_data + ((member.size + 511) // 512) * 512
            padding = raw[end:]
            if len(padding) < 1024 or any(padding):
                raise ValueError("missing EOF or unexpected trailing data")
        return _archive_to_files(raw, root_prefix="")
    except (tarfile.TarError, ValueError, OSError) as exc:
        raise CellResourceError("workspace source archive payload is invalid") from exc


def _archive_to_files(raw: bytes, *, root_prefix: str) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
        for member in archive.getmembers():
            if member.isfile() is False:
                continue
            normalized = posixpath.normpath(member.name).lstrip("/")
            parts = [part for part in normalized.split("/") if part not in {"", "."}]
            if parts and parts[0] == root_prefix:
                parts = parts[1:]
            if not parts or any(part == ".." for part in parts):
                continue
            payload = archive.extractfile(member)
            if payload is None:
                continue
            result["/".join(parts)] = payload.read()
    return result


def _private_checkpoint_volume(name: str, labels: dict[str, str]) -> bool:
    if (labels.get("omnia.resource_kind") != "checkpoints"
            or labels.get("omnia.managed") != "true"
            or labels.get("omnia.project_cell") != "true"):
        return False
    try:
        workspace = UUID(labels["omnia.workspace_id"])
    except (KeyError, ValueError):
        return False
    return name in (
        CellResourceNames.for_workspace(workspace).checkpoint_volume,
        CellResourceNames.for_workspace(workspace, namespace="test").checkpoint_volume,
    )


def _checkpoint_files(files: dict[str, bytes]) -> tuple[str, ...]:
    """Identify large artifacts only in a complete batch. The manifest stays source-sized."""
    stage = next(iter(files), "").partition("/")[0]
    ref, _, operation = stage.rpartition(".tmp-")
    try:
        validate_checkpoint_ref(ref)
        if str(UUID(operation)) != operation:
            return ()
    except ValueError:
        return ()
    artifacts = {f"{stage}/{leaf}" for leaf in ("workspace.tar", "agent-home.tar", "postgres.dump")}
    if f"{stage}/machine.json" in files:
        artifacts.add(f"{stage}/machine.json")
    if set(files) != artifacts | {f"{stage}/manifest.json"}:
        return ()
    return tuple(sorted(artifacts))


def _files_to_archive(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        seen_dirs: set[str] = set()
        for raw_path, payload in sorted(files.items()):
            normalized = _normalize_volume_path(raw_path)
            parts = normalized.split("/")
            for index in range(1, len(parts)):
                directory = "/".join(parts[:index])
                if directory in seen_dirs:
                    continue
                info = tarfile.TarInfo(name=directory)
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                info.mtime = 0
                archive.addfile(info)
                seen_dirs.add(directory)
            info = tarfile.TarInfo(name=normalized)
            info.size = len(payload)
            info.mode = 0o644
            info.mtime = 0
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


@dataclass(slots=True)
class DockerPyCellBackend:
    docker_host: str
    helper_image: str
    client_factory: Callable[[str], Any] | None = None
    archive_limit_bytes: int = _ARCHIVE_LIMIT_BYTES
    exec_memory_limit_bytes: int = 1024 * 1024 * 1024
    exec_cpu_cores: float = 0.5
    network_pool: str = ""
    write_helper_image: str | None = None
    base_url: str = field(init=False)
    api: Any = field(init=False, repr=False)
    _client: Any | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.exec_memory_limit_bytes <= 0 or self.exec_cpu_cores < 0.01:
            raise ValueError("project cell executor requires a positive reserved resource budget")
        self.base_url = self.docker_host
        self.api = SimpleNamespace(base_url=self.docker_host)

    async def begin_operation(self, operation_id: UUID) -> None:
        _ = operation_id
        await asyncio.to_thread(self._ping_client)

    async def get_volume(self, name: str) -> DockerVolumeRecord | None:
        """Inspect identity without mounting or archiving a live application volume."""
        volume = await self._get_volume_obj(name)
        if volume is None:
            return None
        return DockerVolumeRecord(
            resource_id=self._resource_id(volume),
            name=name,
            labels=self._labels(volume),
            files={},
        )

    async def create_volume(self, name: str, labels: dict[str, str]) -> DockerVolumeRecord:
        self._require_identity_labels(labels)
        # Метку нельзя поменять у существующего ресурса, поэтому второе имя
        # добавляется только здесь, в момент создания. Ожидаемый набор меток
        # (identity_labels) при этом не меняется — иначе сверка личности начала
        # бы отвергать все ресурсы, созданные до ребрендинга.
        written = with_both(labels)

        def _create() -> Any:
            return reader_dispatch(
                self._client_obj().volumes.create, name=name, driver="local", labels=written
            )

        volume = await asyncio.to_thread(_create)
        return DockerVolumeRecord(
            resource_id=self._resource_id(volume),
            name=name,
            labels=dict(written),
            files={},
        )

    async def source_volume_identity(self, name: str) -> str:
        """Inspect a pinned readonly root, never guest code or source bytes."""
        if self.write_helper_image is None:
            raise CellResourceError("tracked source identity requires trusted probe runtime")
        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError("source volume is missing")
        labels = self._labels(volume)
        helper = await self._start_helper_container(
            name=self._helper_name("volume-identity", name),
            labels=self._source_helper_labels(name, labels, "volume-read"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "ro"}},
            image=self.write_helper_image,
        )
        try:
            return cast(str, await self._run_source_helper(
                helper, self._mounted_volume_identity, helper, name, labels,
            ))
        finally:
            await self._remove_container_object(helper)

    def _mounted_volume_identity(
        self, container: Any, name: str, labels: dict[str, str],
    ) -> str:
        from yleum_orchestrator.services.source_volume_identity import (
            VOLUME_STATX_SCRIPT,
            volume_incarnation,
        )

        container.reload()
        mounts = [m for m in container.attrs.get("Mounts", []) if m.get("Type") != "tmpfs"]
        if (len(mounts) != 1 or mounts[0].get("Type") != "volume"
                or mounts[0].get("Name") != name or mounts[0].get("Destination") != _VOLUME_ROOT):
            raise CellResourceError("source helper physical mount mismatch")
        client = self._client_obj()
        volume = client.volumes.get(name)
        before = dict(volume.attrs)
        result = reader_dispatch(container.exec_run,
            ["python3", "-I", "-S", "-c", VOLUME_STATX_SCRIPT, _VOLUME_ROOT],
            demux=False, user="0:0",
        )
        code, output = self._exec_result_parts(result)
        if code != 0:
            raise CellResourceError("source volume birth identity probe unavailable")
        volume.reload()
        if volume.attrs != before:
            raise CellResourceError("source volume changed during identity probe")
        return volume_incarnation(
            daemon_id=client.info().get("ID"), name=name,
            metadata=volume.attrs, labels=labels, stat_output=output,
        )

    async def _require_source_incarnation(
        self, name: str, expected: str | None, *, helper: Any = None,
        labels: dict[str, str] | None = None,
    ) -> None:
        if expected is None:
            return
        if helper is None:
            actual = await self.source_volume_identity(name)
        else:
            assert labels is not None
            actual = await self._run_source_helper(
                helper, self._mounted_volume_identity, helper, name, labels,
            )
        if actual != expected:
            raise CellResourceError("source volume incarnation changed")

    async def remove_volume(self, name: str) -> None:
        require_if_configured()
        volume = await self._get_volume_obj(name)
        if volume is None:
            return

        def _remove() -> None:
            reader_dispatch(volume.remove, force=True)

        await asyncio.to_thread(_remove)

    async def list_workspace_volumes(self, workspace_id: UUID) -> list[DockerVolumeRecord]:
        volumes = await asyncio.to_thread(
            lambda: self._client_obj().volumes.list(
                filters={"label": f"omnia.workspace_id={workspace_id}"}
            )
        )
        return [
            DockerVolumeRecord(
                resource_id=self._resource_id(volume),
                name=str(getattr(volume, "name", "")),
                labels=self._labels(volume),
                files={},
            )
            for volume in volumes
        ]

    async def read_volume_files(self, name: str) -> dict[str, bytes]:
        volume = await self._get_volume_obj(name)
        if volume is None:
            return {}
        labels = self._labels(volume)
        expected_identity = self._source_identity(name)
        container = await self._start_helper_container(
            name=self._helper_name("volume-read", name),
            labels=self._source_helper_labels(name, labels, "volume-read"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "ro"}},
            image=self.write_helper_image if expected_identity is not None else None,
        )
        try:
            await self._require_source_incarnation(
                name, expected_identity, helper=container, labels=labels,
            )
            raw = await machine_effect(self._get_archive_bytes, container, _VOLUME_ROOT, name)
            return _archive_to_files(raw, root_prefix=PurePosixPath(_VOLUME_ROOT).name)
        finally:
            await self._remove_container_object(container)

    async def probe_postgres_volume_after_legacy_cleanup(self, name: str) -> bool:
        """Remove the legacy regular secret and report whether regular data remains."""

        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError(f"missing volume: {name}")
        labels = self._labels(volume)
        self._require_identity_labels(labels)
        container = await self._start_helper_container(
            name=self._helper_name("postgres-volume-probe", name),
            labels=self._helper_labels(labels, "postgres-volume-probe"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "rw"}},
        )
        command = [
            "sh",
            "-eu",
            "-c",
            """
root=/volume
pgdata="$root/PGDATA"
if [ -L "$pgdata" ]; then
  printf '%s\n' 'unsafe PGDATA symlink' >&2
  exit 41
fi
legacy="$pgdata/postgres-password.txt"
if [ -e "$legacy" ] || [ -L "$legacy" ]; then
  if [ ! -f "$legacy" ] || [ -L "$legacy" ]; then
    printf '%s\n' 'unsafe legacy object' >&2
    exit 42
  fi
  rm -f -- "$legacy"
fi
if ! first_regular="$(find "$root" -xdev -type f -print -quit 2>/dev/null)"; then
  printf '%s\n' 'regular-file scan failed' >&2
  exit 44
fi
if [ -n "$first_regular" ]; then
  printf '%s\n' 'nonempty'
  exit 0
fi
if ! unexpected="$(find "$root" -xdev -mindepth 1 ! -type d -print -quit 2>/dev/null)"; then
  printf '%s\n' 'non-regular scan failed' >&2
  exit 45
fi
if [ -n "$unexpected" ]; then
  printf '%s\n' 'unsupported non-regular object' >&2
  exit 43
fi
printf '%s\n' 'empty'
""".strip(),
        ]
        try:
            try:
                async with asyncio.timeout(_POSTGRES_VOLUME_PROBE_TIMEOUT_SECONDS):
                    owner_output = await asyncio.to_thread(
                        self._exec_checked,
                        container,
                        ["stat", "-c", "%u:%g", "--", _VOLUME_ROOT],
                        f"inspect postgres volume owner {name}",
                    )
                    try:
                        if not owner_output.endswith(b"\n") or owner_output.count(b"\n") != 1:
                            raise ValueError("owner metadata must be one terminated line")
                        owner = owner_output[:-1].decode("ascii", "strict")
                        uid, gid = owner.split(":", 1)
                    except (UnicodeDecodeError, ValueError) as exc:
                        raise CellResourceError("malformed postgres volume owner response") from exc
                    if (
                        len(owner_output) > 24
                        or not uid.isascii()
                        or not uid.isdecimal()
                        or not gid.isascii()
                        or not gid.isdecimal()
                        or int(uid) > 4_294_967_294
                        or int(gid) > 4_294_967_294
                    ):
                        raise CellResourceError("malformed postgres volume owner response")
                    output = await asyncio.to_thread(
                        self._exec_checked,
                        container,
                        command,
                        f"probe postgres volume {name}",
                        None,
                        owner,
                    )
            except TimeoutError as exc:
                raise CellResourceError(f"postgres volume probe timed out: {name}") from exc
            if output == b"nonempty\n":
                return True
            if output == b"empty\n":
                return False
            raise CellResourceError("malformed postgres volume probe response")
        finally:
            await self._remove_container_object(container)

    async def read_workspace_source_files(self, name: str) -> dict[str, bytes]:
        """Read bounded project source without package/build/cache payloads."""
        volume = await self._get_volume_obj(name)
        if volume is None:
            return {}
        labels = self._labels(volume)
        expected_identity = self._source_identity(name)
        container = await self._start_helper_container(
            name=self._helper_name("workspace-source-read", name),
            labels=self._source_helper_labels(name, labels, "workspace-source-read"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "ro"}},
            image=self.write_helper_image if expected_identity is not None else None,
        )
        try:
            await self._require_source_incarnation(
                name, expected_identity, helper=container, labels=labels,
            )
            archive_command = [
                "tar",
                "-C",
                _VOLUME_ROOT,
                *(f"--exclude={item}" for item in _WORKSPACE_SOURCE_ARCHIVE_EXCLUDES),
                "-cf",
                "-",
                ".",
            ]
            raw = await self._run_source_helper(
                container, self._stream_workspace_source_archive, container, archive_command,
            )
            return _source_archive_to_files(raw)
        finally:
            await self._remove_container_object(container)

    def _stream_workspace_source_archive(self, container: Any, command: list[str]) -> bytes:
        """Stream trusted tar stdout without tmpfs copying or merged stderr."""
        api = self._client_obj().api
        # SDK create/start/inspect requests must also have a finite timeout. Do
        # not temporarily mutate the shared client's timeout across concurrent IO.
        timeout = getattr(api, "timeout", None)
        if (
            not isinstance(timeout, (int, float)) or isinstance(timeout, bool)
            or not 0 < timeout <= 60
        ):
            raise CellResourceError("workspace source archive API timeout is invalid")
        try:
            execution = reader_dispatch(
                api.exec_create, container.id, command,
                stdin=False, stdout=True, stderr=True, tty=False, user="0:0",
            )
            execution_id = execution.get("Id") if isinstance(execution, dict) else None
            if not isinstance(execution_id, str) or not execution_id:
                raise CellResourceError("workspace source archive exec identity is invalid")
            stream = reader_dispatch(api.exec_start, execution_id, socket=True, tty=False)
            source_deadline = time.monotonic() + _WORKSPACE_SOURCE_STREAM_TIMEOUT_SECONDS
            try:
                channel = getattr(stream, "_sock", stream)
                raw = _read_source_exec_frames(
                    channel, max_bytes=min(self.archive_limit_bytes, _ARCHIVE_LIMIT_BYTES),
                )
            finally:
                stream.close()
            if time.monotonic() >= source_deadline:
                raise CellResourceError("workspace source archive stream timed out")
            status = reader_dispatch(api.exec_inspect, execution_id)
            if time.monotonic() >= source_deadline:
                raise CellResourceError("workspace source archive confirmation timed out")
            if (
                not isinstance(status, dict) or status.get("ID") != execution_id
                or status.get("Running") is not False
                or type(status.get("ExitCode")) is not int or status["ExitCode"] != 0
            ):
                raise CellResourceError("workspace source archive exec did not confirm success")
            return raw
        except (docker.errors.DockerException, requests.RequestException, OSError) as exc:
            raise CellResourceError("workspace source archive stream unavailable") from exc

    async def write_volume_files(self, name: str, files: dict[str, bytes]) -> None:
        if not files:
            return
        if self.write_helper_image is not None and (
            len(files) > 5000 or sum(map(len, files.values())) > TOTAL_LIMIT
            or any(len(path) > 1024 for path in files)
        ):
            raise CellResourceError("source write payload exceeds budget")
        checkpoint_files: tuple[str, ...] = ()
        if self.write_helper_image is not None:
            oversized = {path for path, data in files.items() if len(data) > SOURCE_FILE_LIMIT}
            if oversized:
                checkpoint_files = _checkpoint_files(files)
                if oversized.difference(checkpoint_files):
                    raise CellResourceError("source write payload exceeds budget")
        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError(f"missing volume: {name}")
        labels = self._labels(volume)
        if checkpoint_files and not _private_checkpoint_volume(name, labels):
            raise CellResourceError("source write payload exceeds budget")
        archive = _files_to_archive(files)
        expected_identity = self._source_identity(name)
        await self._require_source_incarnation(name, expected_identity)
        exact_name, helper_labels = plan_source_helper(
            self._helper_name("volume-write", name),
            self._source_helper_labels(name, labels, "volume-write"), name,
        )
        container = await self._start_helper_container(
            name=self._helper_name("volume-write", name), exact_name=exact_name,
            labels=helper_labels,
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "rw"}},
            image=self.write_helper_image,
            tmpfs=(
                {**_HELPER_TMPFS, "/tmp": "rw,nosuid,nodev,noexec,size=128m"}
                if self.write_helper_image is not None else None
            ),
        )
        try:
            await self._require_source_incarnation(
                name, expected_identity, helper=container, labels=labels,
            )
            if self.write_helper_image is not None:
                await self._run_source_helper(
                    container, self._guarded_source_write, container, archive, checkpoint_files,
                )
                return

            def _put() -> bool:
                return bool(reader_dispatch(container.put_archive, path=_VOLUME_ROOT, data=archive))

            ok = await self._run_source_helper(container, _put)
            if ok is False:
                raise CellResourceError(f"put_archive returned False for {name}")
        finally:
            await self._remove_container_object(container)

    async def _run_source_helper(self, container: Any, call: Callable[..., Any], *args: Any) -> Any:
        """Stop this helper on cancellation, then drain the thread before unlocking."""
        work = asyncio.create_task(machine_effect(call, *args))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            cleanup = asyncio.create_task(self._remove_container_object(container))
            for pending in (cleanup, work):
                while not pending.done():
                    try:
                        await asyncio.shield(pending)
                    except asyncio.CancelledError:
                        continue
                    except Exception:
                        break
                if not pending.cancelled():
                    # Retrieve failures without changing cancellation into success.
                    pending.exception()
            raise

    def _guarded_source_write(
        self, container: Any, archive: bytes, checkpoint_files: tuple[str, ...],
    ) -> None:
        if len(archive) > min(self.archive_limit_bytes, 128 * 1024 * 1024):
            raise CellResourceError("source write archive exceeds budget")
        api = self._client_obj().api
        try:
            execution = reader_dispatch(api.exec_create,
                container.id,
                ["python3", "-I", "-S", "-c", writer_program(checkpoint_files), _VOLUME_ROOT,
                 "/tmp/source-" + uuid4().hex + ".tar", str(len(archive))],
                stdin=True, stdout=True, stderr=True, user="0:0",
            )
            stream = reader_dispatch(api.exec_start, execution["Id"], socket=True)
            try:
                # docker-py7 exposes a SocketIO wrapper; the raw socket supports sendall.
                channel = getattr(stream, "_sock", stream)
                channel.settimeout(60)
                channel.sendall(archive)
                while channel.recv(65536):
                    pass  # The trusted helper emits only a static rejection, no payload.
            finally:
                stream.close()
            status = api.exec_inspect(execution["Id"])
            if status.get("Running") or status.get("ExitCode") != 0:
                raise CellResourceError("guarded source write rejected")
        except (docker.errors.DockerException, OSError) as exc:
            raise CellResourceError("guarded source write unavailable") from exc

    async def delete_volume_paths(self, name: str, paths: tuple[str, ...]) -> None:
        if not paths:
            return
        normalized = tuple(_normalize_volume_path(path) for path in paths)
        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError(f"missing volume: {name}")
        labels = self._labels(volume)
        expected_identity = self._source_identity(name)
        await self._require_source_incarnation(name, expected_identity)
        exact_name, helper_labels = plan_source_helper(
            self._helper_name("volume-delete", name),
            self._source_helper_labels(name, labels, "volume-delete"), name,
        )
        container = await self._start_helper_container(
            name=self._helper_name("volume-delete", name), exact_name=exact_name,
            labels=helper_labels,
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "rw"}},
            image=self.write_helper_image if expected_identity is not None else None,
        )
        try:
            await self._require_source_incarnation(
                name, expected_identity, helper=container, labels=labels,
            )
            joined = " ".join(shlex.quote(path) for path in normalized)
            command = ["sh", "-eu", "-c", f"cd {_VOLUME_ROOT} && rm -rf -- {joined}"]
            await self._run_source_helper(
                container, self._exec_checked,
                container,
                command,
                f"delete volume paths {name}",
            )
        finally:
            await self._remove_container_object(container)

    async def promote_volume_directory(
        self,
        name: str,
        staging_prefix: str,
        final_prefix: str,
    ) -> None:
        stage = _normalize_volume_path(staging_prefix)
        final = _normalize_volume_path(final_prefix)
        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError(f"missing volume: {name}")
        labels = self._labels(volume)
        container = await self._start_helper_container(
            name=self._helper_name("volume-promote", name),
            labels=self._helper_labels(labels, "volume-promote"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "rw"}},
        )
        try:
            parent = posixpath.dirname(final) or "."
            script = " && ".join(
                [
                    f"cd {_VOLUME_ROOT}",
                    f"test -e {shlex.quote(stage)}",
                    f"test ! -e {shlex.quote(final)}",
                    f"mkdir -p -- {shlex.quote(parent)}",
                    f"mv -- {shlex.quote(stage)} {shlex.quote(final)}",
                ]
            )
            await asyncio.to_thread(
                self._exec_checked,
                container,
                ["sh", "-eu", "-c", script],
                f"promote volume directory {name}",
            )
        finally:
            await self._remove_container_object(container)

    async def clear_volume(self, name: str) -> None:
        volume = await self._get_volume_obj(name)
        if volume is None:
            raise CellResourceError(f"missing volume: {name}")
        labels = self._labels(volume)
        container = await self._start_helper_container(
            name=self._helper_name("volume-clear", name),
            labels=self._helper_labels(labels, "volume-clear"),
            volumes={name: {"bind": _VOLUME_ROOT, "mode": "rw"}},
        )
        try:
            await asyncio.to_thread(
                self._exec_checked,
                container,
                ["sh", "-eu", "-c", f"find {_VOLUME_ROOT} -mindepth 1 -exec rm -rf -- {{}} \\;"],
                f"clear volume {name}",
            )
        finally:
            await self._remove_container_object(container)

    async def get_network(self, name: str) -> DockerNetworkRecord | None:
        network = await self._get_network_obj(name)
        if network is None:
            return None
        return DockerNetworkRecord(
            resource_id=self._resource_id(network),
            name=name,
            labels=self._labels(network),
            internal=bool((getattr(network, "attrs", {}) or {}).get("Internal", False)),
        )

    async def create_network(
        self,
        name: str,
        labels: dict[str, str],
        *,
        internal: bool,
    ) -> DockerNetworkRecord:
        self._require_identity_labels(labels)
        labels = with_both(labels)

        def _create() -> Any:
            if self.network_pool:
                from yleum_orchestrator.services.machine_network_allocation import (
                    create_pool_network,
                )

                return create_pool_network(
                    self._client_obj(),
                    self.network_pool,
                    name,
                    driver="bridge",
                    check_duplicate=True,
                    internal=internal,
                    labels=labels,
                )
            return reader_dispatch(self._client_obj().networks.create,
                name,
                driver="bridge",
                check_duplicate=True,
                internal=internal,
                labels=labels,
            )

        network = await asyncio.to_thread(_create)
        return DockerNetworkRecord(
            resource_id=self._resource_id(network),
            name=name,
            labels=dict(labels),
            internal=internal,
        )

    async def remove_network(self, name: str) -> None:
        require_if_configured()
        network = await self._get_network_obj(name)
        if network is None:
            return
        await asyncio.to_thread(reader_dispatch, network.remove)

    async def list_workspace_networks(self, workspace_id: UUID) -> list[DockerNetworkRecord]:
        networks = await asyncio.to_thread(
            lambda: self._client_obj().networks.list(
                filters={"label": f"omnia.workspace_id={workspace_id}"}
            )
        )
        return [
            DockerNetworkRecord(
                resource_id=self._resource_id(network),
                name=str(getattr(network, "name", "")),
                labels=self._labels(network),
                internal=bool((getattr(network, "attrs", {}) or {}).get("Internal", False)),
            )
            for network in networks
        ]

    async def get_container(self, name: str) -> DockerContainerRecord | None:
        container = await self._get_container_obj(name)
        if container is None:
            return None
        return self._container_record(container)

    async def read_container_logs(self, name: str, *, tail: int = 200) -> str:
        container = await self._get_container_obj(name)
        if container is None:
            return ""
        logs = await asyncio.to_thread(container.logs, tail=tail)
        if isinstance(logs, (bytes, bytearray)):
            return bytes(logs).decode("utf-8", "ignore")
        if logs is None:
            return ""
        return str(logs)

    async def create_container(self, spec: DockerContainerSpec) -> DockerContainerRecord:
        self._validate_container_spec(spec)
        labels = dict(spec.labels)
        if spec.helper:
            labels["omnia.helper"] = "true"
        kind = labels["omnia.resource_kind"]
        volumes = self._container_volumes(spec)
        environment = self._container_environment(spec)
        command = self._container_command(spec)
        tmpfs = self._container_tmpfs(spec)
        kwargs: dict[str, object] = {
            "name": spec.name,
            "detach": True,
            "labels": with_both(labels),
            "user": spec.user,
            "cap_add": list(spec.cap_add),
            "cap_drop": list(spec.cap_drop),
            "read_only": spec.read_only,
            "privileged": spec.privileged,
            "security_opt": list(spec.security_opt),
            "ports": self._container_ports(spec),
            "environment": environment,
            "volumes": volumes,
            "tmpfs": tmpfs,
            "pids_limit": spec.pids_limit,
        }
        if spec.memory_limit_bytes > 0:
            kwargs["mem_limit"] = spec.memory_limit_bytes
        if spec.cpu_quota > 0:
            kwargs["cpu_period"] = _CPU_PERIOD
            kwargs["cpu_quota"] = max(1, int(spec.cpu_quota * _CPU_PERIOD))
        if spec.network_names:
            kwargs["network"] = spec.network_names[0]
        else:
            kwargs["network"] = "none"

        def _create() -> Any:
            return reader_dispatch(
                self._client_obj().containers.create, spec.image, command=command, **kwargs
            )

        container = await asyncio.to_thread(_create)
        for network_name in spec.network_names[1:]:
            def _connect(current: str = network_name) -> None:
                self._client_obj().networks.get(current).connect(container)

            await asyncio.to_thread(_connect)
        if kind in _ONE_SHOT_HELPERS:
            await self.start_container(spec.name)
            await asyncio.to_thread(
                self._wait_checked, container, f"run helper {spec.name}", timeout_seconds=30
            )
            if hasattr(container, "reload"):
                await asyncio.to_thread(container.reload)
        return self._container_record(container)

    async def start_container(self, name: str) -> DockerContainerRecord:
        container = await self._require_container_obj(name)

        def _start() -> None:
            current = str(getattr(container, "status", ""))
            if current == "paused" and hasattr(container, "unpause"):
                reader_dispatch(container.unpause)
                return
            if current != "running":
                reader_dispatch(container.start)
            if hasattr(container, "reload"):
                container.reload()

        await asyncio.to_thread(_start)
        return self._container_record(container)

    async def stop_container(self, name: str) -> None:
        container = await self._get_container_obj(name)
        if container is None:
            return
        await asyncio.to_thread(lambda: container.stop(timeout=10))

    async def remove_container(self, name: str) -> None:
        require_if_configured()
        container = await self._get_container_obj(name)
        if container is None:
            return
        await self._remove_container_object(container, require_readiness=True)

    async def list_workspace_containers(self, workspace_id: UUID) -> list[DockerContainerRecord]:
        containers = await asyncio.to_thread(
            lambda: self._client_obj().containers.list(
                all=True,
                filters={"label": f"omnia.workspace_id={workspace_id}"},
            )
        )
        return [self._container_record(container) for container in containers]

    async def postgres_dump(self, container_name: str, password: str) -> bytes:
        container = await self._require_container_obj(container_name)
        env = {"PGPASSWORD": password}
        woken = await self._wake_database_for_reading(container_name, password)
        try:
            payload = await asyncio.to_thread(
                self._exec_checked,
                container,
                ["pg_dump", "-Fc", "-U", "postgres", "-d", "postgres"],
                f"postgres dump {container_name}",
                env,
            )
        finally:
            if woken:
                await self.stop_container(container_name)
        if not payload:
            raise CellResourceError("postgres dump returned an empty payload")
        if len(payload) > self.archive_limit_bytes:
            raise CellResourceError(
                f"postgres dump exceeds {self.archive_limit_bytes} bytes"
            )
        return payload

    async def _wake_database_for_reading(self, container_name: str, password: str) -> bool:
        """Поднять остановленную базу ячейки на время чтения и сказать, поднимали ли.

        Дамп снимается через exec, а в неработающий контейнер Docker с exec не
        пускает — отвечает 409 «is not running». Из-за этого снос остановленной
        ячейки падал, операция оставалась неопределённой, и ячейка навсегда
        застревала в состоянии «удаляется» (живой случай: a0710ef0 на commerce,
        26.09.2026). Просто пропустить дамп нельзя: снимок сноса без базы — это
        молчаливая потеря данных владельца, которую заметят только при попытке
        восстановления. Данные лежат на томе, поэтому базу поднимают ровно для
        чтения и гасят обратно.
        """

        container = await self._require_container_obj(container_name)
        await asyncio.to_thread(container.reload)
        if str(getattr(container, "status", "")) == "running":
            return False
        await self.start_container(container_name)
        for _ in range(_POSTGRES_WAKE_ATTEMPTS):
            if await self.postgres_smoke_query(container_name, password):
                return True
            await asyncio.sleep(_POSTGRES_WAKE_INTERVAL_SECONDS)
        await self.stop_container(container_name)
        raise CellResourceError(
            f"postgres dump {container_name} could not wake its stopped database"
        )

    async def postgres_restore(self, container_name: str, dump: bytes, password: str) -> None:
        container = await self._require_container_obj(container_name)
        dump_name = "project-cell.dump"
        # Docker's archive API writes below tmpfs mounts, so a file uploaded to
        # /tmp is hidden from exec inside the container. The maintenance helper
        # has a short-lived writable rootfs specifically for this restore file.
        dump_path = f"/{dump_name}"
        env = {"PGPASSWORD": password}
        archive = _files_to_archive({dump_name: dump})
        try:
            ok = await asyncio.to_thread(
                lambda: bool(reader_dispatch(container.put_archive, path="/", data=archive))
            )
            if ok is False:
                raise CellResourceError("postgres restore archive upload failed")
            await asyncio.to_thread(
                self._exec_checked,
                container,
                [
                    "pg_restore",
                    "--clean",
                    "--if-exists",
                    "-U",
                    "postgres",
                    "-d",
                    "postgres",
                    dump_path,
                ],
                f"postgres restore {container_name}",
                env,
            )
        finally:
            await asyncio.to_thread(
                self._exec_best_effort,
                container,
                ["rm", "-f", dump_path],
                env,
            )

    async def postgres_smoke_query(self, container_name: str, password: str) -> bool:
        container = await self._get_container_obj(container_name)
        if container is None:
            return False
        result = await asyncio.to_thread(
            lambda: reader_dispatch(container.exec_run,
                ["psql", "-U", "postgres", "-d", "postgres", "-tAc", "select 1"],
                environment={"PGPASSWORD": password},
                demux=False,
            )
        )
        exit_code, output = self._exec_result_parts(result)
        return exit_code == 0 and output.strip() == b"1"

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
    ) -> DockerCommandResult:
        if not command.strip():
            raise CellResourceError("workspace command is empty")
        if timeout_seconds <= 0:
            raise CellResourceError("workspace command timeout must be positive")
        self._require_identity_labels(labels)
        if await self._get_volume_obj(workspace_volume_name) is None:
            raise CellResourceError(f"missing volume: {workspace_volume_name}")
        if await self._get_volume_obj(agent_home_volume_name) is None:
            raise CellResourceError(f"missing volume: {agent_home_volume_name}")
        if await self._get_network_obj(internal_network_name) is None:
            raise CellResourceError(f"missing network: {internal_network_name}")
        if await self._get_network_obj(egress_network_name) is None:
            raise CellResourceError(f"missing network: {egress_network_name}")
        merged_labels = self._helper_labels(labels, "agent-exec")
        container_name = self._helper_name("agent-exec", workspace_volume_name)
        existing = await self._get_container_obj(container_name)
        if existing is not None:
            if self._labels_match(self._labels(existing), merged_labels) is False:
                raise CellIdentityConflict("helper container identity mismatch")
            await self._remove_container_object(existing)
        sync_excludes = " ".join(
            f"--exclude={shlex.quote(item)}" for item in _WORKSPACE_SYNC_EXCLUDES
        )
        preserve_case = "|".join(_WORKSPACE_SYNC_PRESERVE_PATTERNS)
        script = "\n".join(
            [
                "set -eu",
                "clear_sync_targets() {",
                f"  mkdir -p {_WORKSPACE_SOURCE}",
                (
                    f"  for path in {_WORKSPACE_SOURCE}/* {_WORKSPACE_SOURCE}/.[!.]* "
                    f"{_WORKSPACE_SOURCE}/..?*; do"
                ),
                '    [ -e "$path" ] || continue',
                '    name="${path##*/}"',
                f'    case "$name" in {preserve_case}) continue ;; esac',
                '    rm -rf -- "$path"',
                "  done",
                "}",
                "sync_back() {",
                "  clear_sync_targets",
                (
                    f"  tar -C {_WORKSPACE_RUN_ROOT} {sync_excludes} -cf - . "
                    f"| tar -C {_WORKSPACE_SOURCE} -xf -"
                ),
                "}",
                "term_handler() {",
                "  set +e",
                "  sync_back",
                "  exit 124",
                "}",
                "trap 'term_handler' TERM INT",
                f"mkdir -p {_WORKSPACE_RUN_ROOT} {_WORKSPACE_SOURCE}",
                f"cp -a {_WORKSPACE_SOURCE}/. {_WORKSPACE_RUN_ROOT}/ 2>/dev/null || true",
                (
                    f"if [ ! -e {_WORKSPACE_RUN_ROOT}/node_modules ] "
                    f"&& [ -e /app/node_modules ]; then "
                    f"ln -s /app/node_modules {_WORKSPACE_RUN_ROOT}/node_modules; fi"
                ),
                f"cd {_WORKSPACE_RUN_ROOT}",
                "status=0",
                'sh -lc "$OMNIA_CELL_CMD" || status=$?',
                "sync_back",
                'exit "$status"',
            ]
        )
        container = await asyncio.to_thread(
            reader_dispatch, self._client_obj().containers.create,
            image,
            ["sh", "-eu", "-c", script],
            name=container_name,
            detach=True,
            # Сравнение с уже существующим контейнером выше идёт по merged_labels
            # без второго имени: у контейнера, созданного до ребрендинга, его нет.
            labels=with_both(merged_labels),
            user="0:0",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=False,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={},
            environment={"OMNIA_CELL_CMD": command, **environment},
            volumes={
                workspace_volume_name: {"bind": _WORKSPACE_SOURCE, "mode": "rw"},
                agent_home_volume_name: {"bind": _AGENT_HOME_ROOT, "mode": "rw"},
            },
            tmpfs=dict(_DEFAULT_TMPFS),
            pids_limit=_HELPER_PIDS_LIMIT,
            mem_limit=self.exec_memory_limit_bytes,
            memswap_limit=self.exec_memory_limit_bytes,
            cpu_period=_CPU_PERIOD,
            cpu_quota=int(self.exec_cpu_cores * _CPU_PERIOD),
            network=internal_network_name,
        )
        timed_out = False
        exit_code = 0
        output = ""
        try:
            await asyncio.to_thread(
                self._client_obj().networks.get(egress_network_name).connect,
                container,
            )
            try:
                await asyncio.to_thread(dispatch_command_start, container.start)
            except ShellStartDeadlineExceeded as exc:
                return DockerCommandResult(
                    exit_code=124, output=str(exc), timed_out=True, start_timed_out=True,
                )
            if hasattr(container, "reload"):
                await asyncio.to_thread(container.reload)
            try:
                exit_code = await asyncio.to_thread(
                    self._wait_status,
                    container,
                    f"run workspace command {container_name}",
                    timeout_seconds=max(1, ceil(remaining_shell_work(timeout_seconds))),
                )
            except requests.exceptions.ReadTimeout:
                timed_out = True
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(container.stop, timeout=10)
                exit_code = await asyncio.to_thread(
                    self._wait_status,
                    container,
                    f"stop workspace command {container_name}",
                    timeout_seconds=15,
                )
            logs = await asyncio.to_thread(container.logs, tail=500)
            if isinstance(logs, (bytes, bytearray)):
                output = bytes(logs).decode("utf-8", "ignore")
            elif logs is not None:
                output = str(logs)
        finally:
            await self._remove_container_object(container)
        return DockerCommandResult(
            exit_code=124 if timed_out and exit_code == 0 else exit_code,
            output=output,
            timed_out=timed_out,
        )

    def info(self) -> dict[str, object]:
        return cast(dict[str, object], self._client_obj().info())

    def _client_obj(self) -> Any:
        if self._client is None:
            factory = self.client_factory or (lambda host: docker.DockerClient(base_url=host))
            try:
                self._client = factory(self.docker_host)
            except Exception as exc:  # pragma: no cover - trivial wrapper
                raise WorkspaceProviderUnavailable(f"cannot reach docker daemon: {exc}") from exc
        return self._client

    def _ping_client(self) -> None:
        try:
            self._client_obj().ping()
        except (docker.errors.DockerException, requests.RequestException, OSError) as exc:
            raise WorkspaceProviderUnavailable(f"cannot reach docker daemon: {exc}") from exc

    async def _get_volume_obj(self, name: str) -> Any | None:
        return await asyncio.to_thread(lambda: self._lookup_named(self._client_obj().volumes, name))

    async def _get_network_obj(self, name: str) -> Any | None:
        return await asyncio.to_thread(
            lambda: self._lookup_named(self._client_obj().networks, name)
        )

    async def _get_container_obj(self, name: str) -> Any | None:
        return await asyncio.to_thread(
            lambda: self._lookup_named(self._client_obj().containers, name)
        )

    async def _require_container_obj(self, name: str) -> Any:
        container = await self._get_container_obj(name)
        if container is None:
            raise CellResourceError(f"missing container: {name}")
        return container

    @staticmethod
    def _lookup_named(collection: Any, name: str) -> Any | None:
        try:
            return collection.get(name)
        except docker.errors.NotFound:
            return None

    @staticmethod
    def _resource_id(resource: Any) -> str:
        for candidate in (
            getattr(resource, "id", None),
            getattr(resource, "short_id", None),
            getattr(resource, "name", None),
        ):
            if isinstance(candidate, str) and candidate:
                return candidate
        attrs = getattr(resource, "attrs", {}) or {}
        return str(attrs.get("Name") or attrs.get("Id") or "")

    @staticmethod
    def _labels(resource: Any) -> dict[str, str]:
        attrs = getattr(resource, "attrs", {}) or {}
        raw = attrs.get("Labels")
        if not isinstance(raw, dict):
            config = attrs.get("Config") or {}
            raw = config.get("Labels") if isinstance(config, dict) else {}
        if isinstance(raw, dict):
            return {str(key): str(value) for key, value in raw.items()}
        return {}

    def _container_record(self, container: Any) -> DockerContainerRecord:
        attrs = cast(dict[str, Any], getattr(container, "attrs", {}) or {})
        config = cast(dict[str, Any], attrs.get("Config") or {})
        host_config = cast(dict[str, Any], attrs.get("HostConfig") or {})
        mounts = cast(list[dict[str, Any]], attrs.get("Mounts") or [])
        network_settings = cast(dict[str, Any], attrs.get("NetworkSettings") or {})
        networks = cast(dict[str, Any], network_settings.get("Networks") or {})
        port_bindings = cast(dict[str, Any], host_config.get("PortBindings") or {})
        env_items = cast(list[str], config.get("Env") or [])
        cpu_quota_raw = host_config.get("CpuQuota")
        cpu_period_raw = host_config.get("CpuPeriod")
        cpu_quota = 0.0
        if (
            isinstance(cpu_quota_raw, int)
            and isinstance(cpu_period_raw, int)
            and cpu_period_raw > 0
        ):
            cpu_quota = cpu_quota_raw / cpu_period_raw
        return DockerContainerRecord(
            resource_id=self._resource_id(container),
            name=str(getattr(container, "name", "")),
            image=str(config.get("Image") or ""),
            labels=self._labels(container),
            user=str(config.get("User") or ""),
            cap_add=[str(item) for item in host_config.get("CapAdd") or []],
            cap_drop=[str(item) for item in host_config.get("CapDrop") or []],
            read_only=bool(host_config.get("ReadonlyRootfs", False)),
            privileged=bool(host_config.get("Privileged", False)),
            security_opt=[str(item) for item in host_config.get("SecurityOpt") or []],
            ports=self._normalize_port_bindings(port_bindings),
            env=self._env_dict(env_items),
            volumes=tuple(
                str(item.get("Name"))
                for item in mounts
                if item.get("Type") == "volume" and item.get("Name")
            ),
            mounts=tuple(
                str(item.get("Destination"))
                for item in mounts
                if item.get("Type") == "bind"
                and isinstance(item.get("Destination"), str)
                and item.get("Destination")
            ),
            network_names=tuple(str(name) for name in networks.keys()),
            network_ipv4={
                str(name): str(endpoint["IPAddress"])
                for name, endpoint in networks.items()
                if isinstance(endpoint, dict) and endpoint.get("IPAddress")
            },
            state=str(getattr(container, "status", "") or ""),
            helper=bool(self._labels(container).get("omnia.helper") == "true"),
            tmpfs=tuple(str(item) for item in (host_config.get("Tmpfs") or {}).keys()),
            pids_limit=int(host_config.get("PidsLimit") or 0),
            memory_limit_bytes=int(host_config.get("Memory") or 0),
            cpu_quota=cpu_quota,
        )

    @staticmethod
    def _env_dict(items: list[str]) -> dict[str, str]:
        result: dict[str, str] = {}
        for item in items:
            if "=" not in item:
                continue
            key, value = item.split("=", 1)
            result[key] = value
        return result

    def _validate_container_spec(self, spec: DockerContainerSpec) -> None:
        labels = dict(spec.labels)
        self._require_identity_labels(labels)
        kind = labels["omnia.resource_kind"]
        if not spec.name:
            raise CellResourceError("container name is required")
        if spec.privileged:
            raise CellResourceError("privileged containers are forbidden")
        if spec.ports and kind != "draft-runtime":
            raise CellResourceError("host port publication is forbidden")
        if kind == "draft-runtime":
            if set(spec.ports) != {"3000/tcp"}:
                raise CellResourceError("draft runtime requires only 3000/tcp loopback publish")
            binding = spec.ports["3000/tcp"]
            if (
                binding.startswith("127.0.0.1:") is False
                or binding.removeprefix("127.0.0.1:").isdigit() is False
            ):
                raise CellResourceError("draft runtime requires 127.0.0.1 host binding")
        if "no-new-privileges:true" not in spec.security_opt:
            raise CellResourceError("no-new-privileges is required")
        if spec.helper is False and spec.read_only is False:
            raise CellResourceError("steady containers must use read-only rootfs")
        if (
            kind in {"postgres", "redis", "postgres-init", "postgres-maintenance"}
            and spec.user == ""
        ):
            raise CellResourceError("fixed user is required")
        if kind == "postgres-ownership" and spec.cap_add != ["CHOWN"]:
            raise CellResourceError("postgres ownership helper must add only CHOWN")
        if kind != "postgres-ownership" and spec.cap_add:
            raise CellResourceError("unexpected capability add")
        if "ALL" not in spec.cap_drop:
            raise CellResourceError("cap_drop=ALL is required")

    @staticmethod
    def _require_identity_labels(labels: dict[str, str]) -> None:
        required = {
            "omnia.managed",
            "omnia.project_cell",
            "omnia.workspace_id",
            "omnia.project_id",
            "omnia.owner_id",
            "omnia.provider",
            "omnia.profile_version",
            "omnia.resource_kind",
        }
        if any(not labels.get(key) for key in required):
            missing = sorted(key for key in required if not labels.get(key))
            raise CellResourceError(f"missing identity labels: {', '.join(missing)}")
        if labels.get("omnia.provider") != "docker_owner_canary":
            raise CellResourceError("unexpected workspace provider label")

    def _container_environment(self, spec: DockerContainerSpec) -> dict[str, str]:
        kind = spec.labels["omnia.resource_kind"]
        env = dict(spec.env)
        if kind.startswith("postgres"):
            env["PGDATA"] = _POSTGRES_DATA
        return env

    def _container_command(self, spec: DockerContainerSpec) -> list[str] | None:
        kind = spec.labels["omnia.resource_kind"]
        if kind == "postgres-ownership":
            return [
                "sh",
                "-eu",
                "-c",
                f"mkdir -p {_POSTGRES_DATA} && chown -R postgres:postgres {_POSTGRES_ROOT}",
            ]
        if kind == "postgres-init":
            return [
                "sh",
                "-eu",
                "-c",
                " ".join(
                    [
                        f"test -s {shlex.quote(_POSTGRES_PASSWORD_FILE)}",
                        "&&",
                        f"mkdir -p {shlex.quote(_POSTGRES_DATA)}",
                        "&&",
                        f"if [ ! -f {shlex.quote(_POSTGRES_DATA + '/PG_VERSION')} ]; then",
                        "initdb",
                        "--username=postgres",
                        "--auth-local=scram-sha-256",
                        "--auth-host=scram-sha-256",
                        f"--pwfile={shlex.quote(_POSTGRES_PASSWORD_FILE)}",
                        f"-D {shlex.quote(_POSTGRES_DATA)}",
                        "; fi",
                        "&&",
                        "if ! grep -Fqx",
                        shlex.quote(_POSTGRES_CELL_HBA_RULE),
                        shlex.quote(_POSTGRES_DATA + "/pg_hba.conf"),
                        "; then printf '%s\\n'",
                        shlex.quote(_POSTGRES_CELL_HBA_RULE),
                        ">>",
                        shlex.quote(_POSTGRES_DATA + "/pg_hba.conf"),
                        "; fi",
                    ]
                ),
            ]
        if kind == "postgres-maintenance":
            # Network remains `none`; the trusted role-bootstrap container can
            # join only this exact namespace and authenticate over its loopback.
            return ["postgres", "-c", "listen_addresses=127.0.0.1"]
        if kind == "draft-runtime":
            return [
                "sh",
                "-eu",
                "-c",
                "\n".join(
                    [
                        'env_file="${OMNIA_DRAFT_ENV_FILE:-/root/.omnia/draft-env.sh}"',
                        '[ -f "$env_file" ]',
                        '. "$env_file"',
                        "sync_lockfile() {",
                        f"  mkdir -p {_WORKSPACE_SOURCE}",
                        (
                            f"  if [ -f {_WORKSPACE_RUN_ROOT}/pnpm-lock.yaml ]; then "
                            f"cp {_WORKSPACE_RUN_ROOT}/pnpm-lock.yaml "
                            f"{_WORKSPACE_SOURCE}/pnpm-lock.yaml; fi"
                        ),
                        "}",
                        "term_handler() {",
                        "  set +e",
                        "  sync_lockfile",
                        (
                            '  if [ -n "${draft_pid:-}" ]; then '
                            'kill -TERM "$draft_pid" 2>/dev/null || true; fi'
                        ),
                        (
                            '  if [ -n "${draft_pid:-}" ]; then '
                            'wait "$draft_pid" 2>/dev/null || true; fi'
                        ),
                        (
                            '  if [ -n "${sync_pid:-}" ]; then '
                            'kill -TERM "$sync_pid" 2>/dev/null || true; fi'
                        ),
                        (
                            '  if [ -n "${sync_pid:-}" ]; then '
                            'wait "$sync_pid" 2>/dev/null || true; fi'
                        ),
                        "  exit 0",
                        "}",
                        "trap 'term_handler' TERM INT",
                        f"mkdir -p {_WORKSPACE_RUN_ROOT} {_WORKSPACE_SOURCE}",
                        f"cp -a {_WORKSPACE_SOURCE}/. {_WORKSPACE_RUN_ROOT}/ 2>/dev/null || true",
                        (
                            f"if [ ! -e {_WORKSPACE_RUN_ROOT}/node_modules ] "
                            f"&& [ -e /app/node_modules ]; then "
                            f"ln -s /app/node_modules {_WORKSPACE_RUN_ROOT}/node_modules; fi"
                        ),
                        "lock_sync_loop() {",
                        "  while :; do",
                        "    sleep 2",
                        "    sync_lockfile",
                        "  done",
                        "}",
                        "lock_sync_loop &",
                        "sync_pid=$!",
                        f"cd {_WORKSPACE_RUN_ROOT}",
                        # Next 15's Turbopack rejects the immutable dependency
                        # symlink from /work to /app. Use its default Webpack
                        # dev server without changing the generated manifest
                        # or widening the cell filesystem boundary.
                        (
                            "node /app/node_modules/next/dist/bin/next dev "
                            "--port 3000 --hostname 0.0.0.0 &"
                        ),
                        "draft_pid=$!",
                        'wait "$draft_pid"',
                        "status=$?",
                        'kill -TERM "$sync_pid" 2>/dev/null || true',
                        'wait "$sync_pid" 2>/dev/null || true',
                        "sync_lockfile",
                        'exit "$status"',
                    ]
                ),
            ]
        return None

    def _container_volumes(self, spec: DockerContainerSpec) -> dict[str, dict[str, str]]:
        kind = spec.labels["omnia.resource_kind"]
        volume_names = tuple(spec.volumes)
        if kind == "postgres":
            return self._postgres_volume_mapping(volume_names)
        if kind == "postgres-ownership":
            return self._postgres_volume_mapping(volume_names)
        if kind == "postgres-maintenance":
            return self._postgres_volume_mapping(volume_names)
        if kind == "postgres-init":
            if volume_names[:1] == ():
                raise CellResourceError("postgres init helper requires postgres volume")
            if spec.mounts != (_POSTGRES_PASSWORD_FILE,):
                raise CellResourceError("postgres init helper requires mounted password file")
            mapping = self._postgres_volume_mapping((volume_names[0],))
            if len(volume_names) != 2:
                raise CellResourceError("postgres init helper requires secret staging volume")
            mapping[volume_names[1]] = {"bind": "/run/secrets", "mode": "ro"}
            return mapping
        if kind == "redis":
            if len(volume_names) != 1:
                raise CellResourceError("redis requires exactly one retained volume")
            return {volume_names[0]: {"bind": _REDIS_DATA, "mode": "rw"}}
        if kind == "draft-runtime":
            if len(volume_names) != 2:
                raise CellResourceError("draft runtime requires workspace and agent-home volumes")
            return {
                volume_names[0]: {"bind": _WORKSPACE_SOURCE, "mode": "rw"},
                volume_names[1]: {"bind": _AGENT_HOME_ROOT, "mode": "rw"},
            }
        if volume_names:
            raise CellResourceError(f"unexpected volume attachment for {kind}")
        return {}

    @staticmethod
    def _postgres_volume_mapping(volume_names: tuple[str, ...]) -> dict[str, dict[str, str]]:
        if len(volume_names) != 1:
            raise CellResourceError("postgres container requires exactly one retained volume")
        return {volume_names[0]: {"bind": _POSTGRES_ROOT, "mode": "rw"}}

    def _container_tmpfs(self, spec: DockerContainerSpec) -> dict[str, str]:
        if spec.labels["omnia.resource_kind"].startswith("postgres"):
            return dict(_POSTGRES_TMPFS)
        if spec.labels["omnia.resource_kind"] == "draft-runtime":
            tmpfs = dict(_DEFAULT_TMPFS)
            tmpfs[_WORKSPACE_RUN_ROOT] = "rw,nosuid,nodev,size=256m"
            return tmpfs
        return dict(_HELPER_TMPFS if spec.helper else _DEFAULT_TMPFS)

    def _container_ports(self, spec: DockerContainerSpec) -> dict[str, object]:
        kind = spec.labels["omnia.resource_kind"]
        if kind != "draft-runtime":
            return {}
        binding = spec.ports["3000/tcp"]
        host_ip, host_port = binding.rsplit(":", 1)
        return {"3000/tcp": (host_ip, int(host_port))}

    def _normalize_port_bindings(self, port_bindings: dict[str, Any]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for key, raw_value in port_bindings.items():
            normalized[str(key)] = self._normalize_port_binding_value(raw_value)
        return normalized

    def _normalize_port_binding_value(self, value: Any) -> str:
        if isinstance(value, tuple) and len(value) == 2:
            return f"{value[0]}:{value[1]}"
        if isinstance(value, list) and value:
            first = value[0]
            if isinstance(first, dict):
                host_ip = str(first.get("HostIp") or "")
                host_port = str(first.get("HostPort") or "")
                return f"{host_ip}:{host_port}".strip(":")
            return self._normalize_port_binding_value(first)
        if isinstance(value, dict):
            host_ip = str(value.get("HostIp") or "")
            host_port = str(value.get("HostPort") or "")
            return f"{host_ip}:{host_port}".strip(":")
        return str(value)

    def _source_helper_labels(
        self, name: str, labels: dict[str, str], resource_kind: str,
    ) -> dict[str, str]:
        from yleum_orchestrator.services.active_source_volume import active_source_helper_labels
        return self._helper_labels(active_source_helper_labels(name, labels), resource_kind)

    @staticmethod
    def _source_identity(name: str) -> str | None:
        from yleum_orchestrator.services.active_source_volume import active_source_identity
        scoped = active_source_identity(name)
        tracked = expected_source_volume_identity(name)
        if scoped is not None and tracked is not None and scoped != tracked:
            raise CellIdentityConflict("active source differs from tracked operation")
        return tracked if tracked is not None else scoped

    def _helper_labels(self, labels: dict[str, str], resource_kind: str) -> dict[str, str]:
        merged = dict(labels)
        merged["omnia.resource_kind"] = resource_kind
        merged["omnia.helper"] = "true"
        return merged

    def _helper_name(self, purpose: str, source_name: str) -> str:
        prefix = source_name[:48].rstrip("-")
        return f"{prefix}-{purpose}"

    async def _start_helper_container(
        self,
        *,
        name: str,
        labels: dict[str, str],
        volumes: dict[str, dict[str, str]],
        tmpfs: dict[str, str] | None = None,
        image: str | None = None,
        exact_name: str | None = None,
    ) -> Any:
        self._require_identity_labels(labels)

        def _create() -> Any:
            return reader_dispatch(self._client_obj().containers.create,
                self.helper_image if image is None else image,
                command=_HELPER_SLEEP,
                # Helpers belong to a single call, not to the shared volume.
                # Never remove a namesake: it may be serving another request.
                name=exact_name or f"{name}-{uuid4().hex}",
                detach=True,
                auto_remove=True,
                labels=labels,
                user="0:0",
                cap_add=[],
                cap_drop=["ALL"],
                read_only=True,
                privileged=False,
                security_opt=["no-new-privileges:true"],
                ports={},
                environment={},
                volumes=volumes,
                tmpfs=dict(_HELPER_TMPFS if tmpfs is None else tmpfs),
                pids_limit=_HELPER_PIDS_LIMIT,
                mem_limit=_HELPER_MEMORY_LIMIT_BYTES,
                network="none",
            )

        def _create_and_start() -> Any:
            for attempt in range(3):
                try:
                    container = _create()
                    break
                except docker.errors.APIError as exc:
                    detail = str(getattr(exc, "explanation", "") or "").lower()
                    if not (
                        exact_name is None
                        and attempt < 2
                        and exc.status_code == 409
                        and "container name" in detail
                        and "already in use" in detail
                    ):
                        raise
                    # Creation was rejected, so retry only allocation under a
                    # fresh name. Never replay a file write or shell command.
            try:
                reader_dispatch(container.start)
                if hasattr(container, "reload"):
                    container.reload()
                return container
            except BaseException:
                with contextlib.suppress(Exception):
                    container.remove(force=True)
                raise

        startup = asyncio.create_task(asyncio.to_thread(_create_and_start))
        try:
            return await asyncio.shield(startup)
        except asyncio.CancelledError:
            # A cancelled await does not stop docker-py's worker thread. Wait
            # for its result so a late-created helper cannot escape cleanup.
            while not startup.done():
                try:
                    await asyncio.shield(startup)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not startup.cancelled() and startup.exception() is None:
                await self._remove_container_object(startup.result())
            raise

    async def _remove_container_object(
        self, container: Any, *, require_readiness: bool = False,
    ) -> None:
        # Private default callers drain their own already-dispatched helper on
        # cancellation. Public deletion must recheck after lookup/queue waits.
        def remove() -> None:
            if require_readiness:
                reader_dispatch(container.remove, force=True)
            else:
                container.remove(force=True)

        try:
            with machine_budget(None):
                await machine_effect(remove)
        except docker.errors.NotFound:
            return
        except docker.errors.APIError as exc:
            detail = f"{getattr(exc, 'explanation', '') or ''} {exc}".lower()
            if exc.status_code == 404 or (
                exc.status_code == 409
                and "removal of container" in detail
                and "already in progress" in detail
            ):
                return
            raise

    def _get_archive_bytes(self, container: Any, path: str, label: str) -> bytes:
        api = self._client_obj().api
        try:
            # The SDK's get_archive iterator disables socket timeouts and
            # does not close its HTTP response when iteration stops early.
            # Docker keeps the container locked until that response is closed.
            response = api._get(
                api._url("/containers/{0}/archive", container.id),
                params={"path": path}, stream=True, headers={"Accept-Encoding": "identity"},
                timeout=_VOLUME_ARCHIVE_SOCKET_TIMEOUT_SECONDS,
            )
            with contextlib.closing(response):
                api._raise_for_status(response)
                return _read_archive_bytes(
                    response.iter_content(chunk_size=65536),
                    label=label, max_bytes=self.archive_limit_bytes,
                )
        except docker.errors.APIError:
            raise
        except requests.RequestException as exc:
            raise CellResourceError("volume archive transport failed") from exc

    def _exec_checked(
        self,
        container: Any,
        command: list[str],
        label: str,
        environment: dict[str, str] | None = None,
        user: str | None = None,
    ) -> bytes:
        kwargs: dict[str, object] = {"environment": environment, "demux": False}
        if user is not None:
            kwargs["user"] = user
        result = reader_dispatch(container.exec_run, command, **kwargs)
        exit_code, output = self._exec_result_parts(result)
        if exit_code != 0:
            detail = output.decode("utf-8", "ignore")
            raise CellResourceError(f"{label} failed with exit code {exit_code}: {detail}")
        return output

    @staticmethod
    def _exec_best_effort(
        container: Any,
        command: list[str],
        environment: dict[str, str] | None = None,
    ) -> None:
        try:
            reader_dispatch(container.exec_run, command, environment=environment, demux=False)
        except Exception:
            return

    def _wait_checked(self, container: Any, label: str, *, timeout_seconds: int) -> None:
        status_code = self._wait_status(container, label, timeout_seconds=timeout_seconds)
        if status_code != 0:
            logs = b""
            with contextlib.suppress(Exception):
                logs = cast(bytes, container.logs(tail=50))
            detail = logs.decode("utf-8", "ignore") if isinstance(logs, (bytes, bytearray)) else ""
            raise CellResourceError(f"{label} exited {status_code}: {detail}")

    @staticmethod
    def _wait_status(container: Any, label: str, *, timeout_seconds: int) -> int:
        result = container.wait(timeout=timeout_seconds)
        status = result.get("StatusCode") if isinstance(result, dict) else result
        if not isinstance(status, (int, str)):
            raise CellResourceError(f"{label} returned invalid wait result")
        try:
            return int(status)
        except ValueError as exc:
            raise CellResourceError(f"{label} returned invalid wait result") from exc

    @staticmethod
    def _exec_result_parts(result: Any) -> tuple[int, bytes]:
        if isinstance(result, tuple) and len(result) == 2:
            exit_code, output = result
        else:
            exit_code = getattr(result, "exit_code", None)
            output = getattr(result, "output", b"")
        if isinstance(output, tuple):
            output = b"".join(part for part in output if isinstance(part, (bytes, bytearray)))
        if not isinstance(output, (bytes, bytearray)):
            output = str(output).encode("utf-8")
        if exit_code is None:
            exit_code = 0
        return int(exit_code), bytes(output)

    @staticmethod
    def _labels_match(actual: dict[str, str], expected: dict[str, str]) -> bool:
        return all(actual.get(key) == value for key, value in expected.items())
