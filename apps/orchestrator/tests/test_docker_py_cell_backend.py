from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import tarfile
import threading
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import docker  # type: ignore[import-untyped]
import pytest

import yleum_orchestrator.services.docker_py_cell_backend as docker_py_cell_backend
from yleum_orchestrator.core.cell_resources import CellResourceError
from yleum_orchestrator.services.docker_cell_resources import DockerContainerSpec
from yleum_orchestrator.services.docker_py_cell_backend import (
    _WORKSPACE_SOURCE_ARCHIVE_EXCLUDES,
    DockerPyCellBackend,
)


@pytest.mark.skipif(os.environ.get("YLEUM_TEST_LOCAL_DOCKER") != "1",
                    reason="explicit disposable local Docker fixtures only")
async def test_guarded_source_write_real_volume_links_and_missing_runtime():
    """Real daemon, unchanged helper restrictions; no production or shared volumes."""
    client = docker.DockerClient(base_url="unix:///var/run/docker.sock")
    labels = {**_labels("workspace"), "task6.disposable": "true"}
    name = "task6-write-" + uuid4().hex
    volume = client.volumes.create(name=name, labels=labels)
    observed = []

    class ObservedBackend(DockerPyCellBackend):
        async def _start_helper_container(self, **kwargs):
            container = await super()._start_helper_container(**kwargs)
            if kwargs["labels"]["omnia.resource_kind"] == "volume-write":
                setup = container.exec_run([
                    "sh", "-eu", "-c", "mkdir -p /tmp/task6-outside; "
                    "printf outside >/tmp/task6-outside/sentinel",
                ])
                assert setup.exit_code == 0, setup.output
            return container

        async def _remove_container_object(self, container):
            try:
                if self._labels(container).get("omnia.resource_kind") == "volume-write":
                    result = container.exec_run(["cat", "/tmp/task6-outside/sentinel"])
                    assert result.exit_code == 0
                    observed.append(result.output)
            finally:
                await super()._remove_container_object(container)

    backend = ObservedBackend(
        "unix:///var/run/docker.sock", "alpine:3.20",
        write_helper_image="ghcr.io/astral-sh/uv:python3.12-bookworm-slim",
    )
    try:
        await backend.write_volume_files(name, {"src/control.txt": b"ordinary"})
        assert (await backend.read_volume_files(name))["src/control.txt"] == b"ordinary"
        setup = await backend._start_helper_container(
            name="task6-fixture", labels=labels,
            volumes={name: {"bind": "/volume", "mode": "rw"}},
        )
        try:
            prepared = setup.exec_run([
                "sh", "-eu", "-c",
                "mkdir -p /volume/outside; printf sentinel >/volume/outside/sentinel; "
                "ln -s ../outside/sentinel /volume/src/leaf; "
                "ln -s ../outside /volume/src/ancestor; "
                "ln -s /tmp/task6-outside/sentinel /volume/src/external-leaf; "
                "ln -s /tmp/task6-outside /volume/src/external-ancestor; "
                "ln /volume/outside/sentinel /volume/src/hardlink",
            ])
            assert prepared.exit_code == 0, prepared.output
            owned = io.BytesIO()
            with tarfile.open(fileobj=owned, mode="w") as archive:
                for uid in (1000, 10001):
                    directory = tarfile.TarInfo(f"foreign-{uid}")
                    directory.uid = directory.gid = uid
                    directory.mode, directory.type = 0o755, tarfile.DIRTYPE
                    archive.addfile(directory)
                    source = tarfile.TarInfo(f"foreign-{uid}/source.txt")
                    source.uid = source.gid = uid
                    source.mode, source.size = 0o644, len(b"guest-owned")
                    archive.addfile(source, io.BytesIO(b"guest-owned"))
            assert setup.put_archive(path="/volume", data=owned.getvalue())
        finally:
            await backend._remove_container_object(setup)
        for path in ("src/leaf", "src/ancestor/sentinel", "../escape",
                     "src/external-leaf", "src/external-ancestor/sentinel"):
            with pytest.raises(CellResourceError):
                await backend.write_volume_files(name, {path: b"CHANGED"})
        await backend.write_volume_files(name, {"src/hardlink": b"new inode"})
        files = await backend.read_volume_files(name)
        assert files["outside/sentinel"] == b"sentinel"
        assert files["src/hardlink"] == b"new inode"
        assert files["src/control.txt"] == b"ordinary"
        for uid in (1000, 10001):
            with pytest.raises(CellResourceError):
                await backend.write_volume_files(name, {f"foreign-{uid}/source.txt": b"changed"})
            preserved = await backend.read_volume_files(name)
            assert preserved[f"foreign-{uid}/source.txt"] == b"guest-owned"
        # A selected guarded runtime lacking Python must fail, not extract into volume.
        backend.write_helper_image = "alpine:3.20"
        with pytest.raises(CellResourceError):
            await backend.write_volume_files(name, {"src/control.txt": b"unsafe fallback"})
        assert (await backend.read_volume_files(name))["src/control.txt"] == b"ordinary"
        assert observed and all(value == b"outside" for value in observed)
    finally:
        volume.remove()
        client.close()


@pytest.mark.parametrize("failure", ["send", "receive", "running", "exit", "success"])
async def test_guarded_transfer_has_one_attempt_bounded_socket_and_cleanup(failure):
    from types import SimpleNamespace

    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"source": b"unchanged"},
    )
    sent, started, closed, timeouts = [], [], [], []

    class Stream:
        def settimeout(self, value):
            timeouts.append(value)

        def sendall(self, data):
            sent.append(data)
            if failure == "send":
                raise BrokenPipeError("partial transfer")

        def recv(self, size):
            if failure == "receive":
                raise TimeoutError("hung helper")
            return b""

        def close(self):
            closed.append(True)

    client.api = SimpleNamespace(
        exec_create=lambda *args, **kw: {"Id": "owned"},
        exec_start=lambda *args, **kw: started.append(kw) or Stream(),
        exec_inspect=lambda _: {"Running": failure == "running",
                                "ExitCode": 1 if failure == "exit" else 0},
    )
    backend = _backend(client)
    backend.write_helper_image = "guard@sha256:" + "1" * 64
    if failure == "success":
        await backend.write_volume_files("workspace-vol", {"source": b"new"})
    else:
        with pytest.raises(CellResourceError):
            await backend.write_volume_files("workspace-vol", {"source": b"new"})
    assert len(sent) == len(started) == len(closed) == 1
    assert timeouts == [60]
    assert client.volumes.items["workspace-vol"].files == {"source": b"unchanged"}
    assert not client.containers.items  # No fallback extraction; every helper retired.


async def test_cancel_during_guarded_transfer_retires_helper_without_replay():
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"source": b"unchanged"},
    )
    started, retired = threading.Event(), threading.Event()
    attempts = []

    class BlockingBackend(DockerPyCellBackend):
        def _guarded_source_write(self, container, archive, checkpoint_files):
            attempts.append(container.id)
            started.set()
            assert retired.wait(5), "cancel did not retire the owning helper"

        async def _remove_container_object(self, container):
            await super()._remove_container_object(container)
            retired.set()

    backend = BlockingBackend(
        "unix:///var/run/docker.sock", "backup", client_factory=lambda _: client,
        write_helper_image="guard@sha256:" + "1" * 64,
    )
    task = asyncio.create_task(backend.write_volume_files("workspace-vol", {"source": b"new"}))
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert retired.is_set() and len(attempts) == 1
    assert not client.containers.items
    assert client.volumes.items["workspace-vol"].files == {"source": b"unchanged"}


async def test_guarded_payload_limit_rejects_before_starting_helper():
    backend = DockerPyCellBackend("unused", "unused", write_helper_image="guard")
    # No client is installed: validation must precede every Docker/API operation.
    with pytest.raises(CellResourceError, match="exceeds budget"):
        await backend.write_volume_files("unused", {"too-large": b"x" * (2 * 1024 * 1024 + 1)})


def test_source_archive_ignores_compiler_outputs_but_keeps_application_source(
    tmp_path: Path,
) -> None:
    root = tmp_path / "workspace"
    root.mkdir()
    entries = {
        "tsconfig.tsbuildinfo": "incremental compiler cache",
        "next-env.d.ts": "generated Next declarations",
        "nested/build.tsbuildinfo": "nested cache",
        "nested/next-env.d.ts": "nested generated declarations",
        "src/app/page.tsx": "export default function Page() {}",
        "src/env.d.ts": "declare const application: string",
    }
    for path, content in entries.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    archive_path = tmp_path / "source.tar"
    subprocess.run([
        "tar", "-C", str(root),
        *(f"--exclude={item}" for item in _WORKSPACE_SOURCE_ARCHIVE_EXCLUDES),
        "-cf", str(archive_path), ".",
    ], check=True, env={**os.environ, "COPYFILE_DISABLE": "1"})
    with tarfile.open(archive_path) as archive:
        names = {member.name.removeprefix("./") for member in archive if member.isfile()}
    # Next declarations must remain available in a cold restored workspace.
    assert names == {
        "src/app/page.tsx", "src/env.d.ts", "next-env.d.ts", "nested/next-env.d.ts",
    }


def _labels(kind: str) -> dict[str, str]:
    return {
        "omnia.managed": "true",
        "omnia.project_cell": "true",
        "omnia.workspace_id": "00000000-0000-0000-0000-000000000001",
        "omnia.project_id": "00000000-0000-0000-0000-000000000002",
        "omnia.owner_id": "00000000-0000-0000-0000-000000000003",
        "omnia.provider": "docker_owner_canary",
        "omnia.profile_version": "docker-owner-cell-resources-v1",
        "omnia.resource_kind": kind,
    }


def _archive(files: dict[str, bytes], *, root: str) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for path, payload in sorted(files.items()):
            info = tarfile.TarInfo(name=f"{root}/{path}")
            info.size = len(payload)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


def _docker_file_archive(name: str, payload: bytes, *, kind: bytes = tarfile.REGTYPE) -> bytes:
    """Docker file export wraps one basename, not basename/basename."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        member = tarfile.TarInfo(name)
        member.type = kind
        member.mode = 0o644
        member.size = len(payload) if kind == tarfile.REGTYPE else 0
        if kind in {tarfile.SYMTYPE, tarfile.LNKTYPE}:
            member.linkname = "other"
        archive.addfile(member, io.BytesIO(payload) if kind == tarfile.REGTYPE else None)
    # Go archive/tar writes two EOF blocks without Python's record padding.
    end = 512 + ((member.size + 511) // 512) * 512
    return buffer.getvalue()[:end + 1024]


def _extract(data: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as archive:
        for member in archive.getmembers():
            if member.isfile() is False:
                continue
            extracted = archive.extractfile(member)
            assert extracted is not None
            files[PurePosixPath(member.name).as_posix()] = extracted.read()
    return files


def _sync_preserves_top_level(path: str) -> bool:
    top = PurePosixPath(path).parts[0]
    return top in {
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
        "secrets.json",
        "secrets.yaml",
        "secrets.yml",
    } or top.startswith(".env.")


def _sync_excludes_path(path: str, script: str) -> bool:
    def _has_exclude(pattern: str) -> bool:
        return f"--exclude={pattern}" in script or f"--exclude='{pattern}'" in script

    pure = PurePosixPath(path)
    name = pure.name
    skipped_directories = {
        "node_modules",
        ".next",
        ".pnpm-store",
        ".git",
        "dist",
        "build",
        ".venv",
        "vendor",
        "__pycache__",
    }
    skipped = next((part for part in pure.parts if part in skipped_directories), None)
    if skipped is not None:
        return _has_exclude(f"./{skipped}") or _has_exclude(f"*/{skipped}")
    if name == ".env" or name.startswith(".env."):
        return _has_exclude("./.env") and _has_exclude("*/.env.*")
    if name in {"secrets.json", "secrets.yaml", "secrets.yml"}:
        return _has_exclude(f"./{name}") and _has_exclude(f"*/{name}")
    return False


class _FakeExecResult:
    def __init__(self, exit_code: int = 0, output: bytes = b"") -> None:
        self.exit_code = exit_code
        self.output = output


class _FakeVolume:
    def __init__(
        self,
        name: str,
        labels: dict[str, str],
        *,
        files: dict[str, bytes] | None = None,
    ) -> None:
        self.id = f"vol-{name}"
        self.name = name
        self.files = dict(files or {})
        self.attrs = {"Labels": dict(labels)}
        self.removed = False

    def remove(self, force: bool = False) -> None:
        _ = force
        self.removed = True


class _FakeVolumes:
    def __init__(self) -> None:
        self.items: dict[str, _FakeVolume] = {}
        self.create_calls: list[dict[str, Any]] = []
        self.list_calls: list[dict[str, Any] | None] = []

    def get(self, name: str) -> _FakeVolume:
        if name not in self.items:
            raise docker.errors.NotFound(name)
        return self.items[name]

    def create(self, *, name: str, driver: str, labels: dict[str, str]) -> _FakeVolume:
        self.create_calls.append({"name": name, "driver": driver, "labels": dict(labels)})
        volume = _FakeVolume(name, labels)
        self.items[name] = volume
        return volume

    def list(self, *, filters: dict[str, str] | None = None) -> list[_FakeVolume]:
        self.list_calls.append(filters)
        if not filters or "label" not in filters:
            return list(self.items.values())
        key, expected = str(filters["label"]).split("=", 1)
        return [item for item in self.items.values() if item.attrs["Labels"].get(key) == expected]


class _FakeNetwork:
    def __init__(self, name: str, labels: dict[str, str], *, internal: bool) -> None:
        self.id = f"net-{name}"
        self.name = name
        self.attrs: dict[str, Any] = {"Labels": dict(labels), "Internal": internal}
        self.removed = False
        self.connections: list[str] = []
        self.event_log: list[str] | None = None

    def remove(self) -> None:
        if self.live_endpoints():
            # Настоящий Docker: 403 "network has active endpoints".
            raise _docker_api_error(403, f"error while removing network {self.name}")
        self.removed = True

    def live_endpoints(self) -> list[str]:
        client = getattr(self, "client", None)
        if client is None:
            return []
        return [name for name in self.connections if name in client.containers.items]

    def connect(self, container: Any) -> None:
        self.connections.append(str(getattr(container, "name", "")))
        event_log = getattr(self, "event_log", None)
        if isinstance(event_log, list):
            event_log.append(f"connect:{getattr(container, 'name', '')}")


class _FakeNetworks:
    def __init__(self, client: _FakeClient) -> None:
        self.client = client
        self.items: dict[str, _FakeNetwork] = {}
        self.create_calls: list[dict[str, Any]] = []
        self.list_calls: list[dict[str, Any] | None] = []

    def get(self, name: str) -> _FakeNetwork:
        if name not in self.items:
            raise docker.errors.NotFound(name)
        network = self.items[name]
        # Сеть должна видеть контейнеры, чтобы отказать в удалении при живых
        # подключениях — как настоящий Docker.
        network.client = self.client
        return network

    def create(
        self,
        name: str,
        *,
        driver: str,
        check_duplicate: bool,
        internal: bool,
        labels: dict[str, str],
    ) -> _FakeNetwork:
        self.create_calls.append(
            {
                "name": name,
                "driver": driver,
                "check_duplicate": check_duplicate,
                "internal": internal,
                "labels": dict(labels),
            }
        )
        network = _FakeNetwork(name, labels, internal=internal)
        network.event_log = self.client.events
        self.items[name] = network
        return network

    def list(self, *, filters: dict[str, str] | None = None) -> list[_FakeNetwork]:
        self.list_calls.append(filters)
        if not filters or "label" not in filters:
            return list(self.items.values())
        key, expected = str(filters["label"]).split("=", 1)
        return [
            item
            for item in self.items.values()
            if cast(dict[str, str], item.attrs["Labels"]).get(key) == expected
        ]


class _FakeContainer:
    def __init__(
        self,
        manager: _FakeContainers,
        image: str,
        command: list[str] | None,
        kwargs: dict[str, Any],
    ) -> None:
        self.manager = manager
        self.id = f"ctr-{len(manager.items) + 1}"
        self.name = str(kwargs["name"])
        self.image = image
        self.command = command
        self.kwargs = kwargs
        self.labels = dict(kwargs["labels"])
        self.status = "created"
        self.wait_calls: list[int] = []
        self.stop_calls: list[int] = []
        self.remove_calls: list[bool] = []
        self.exec_calls: list[dict[str, Any]] = []
        self.get_archive_calls: list[str] = []
        self.put_archive_calls: list[tuple[str, bytes]] = []
        self.logs_output = b""
        self.temp_files: dict[str, bytes] = {}
        self.attrs = {
            "Config": {
                "Image": image,
                "Labels": dict(self.labels),
                "User": kwargs.get("user", ""),
                "Env": [
                    f"{key}={value}"
                    for key, value in (kwargs.get("environment") or {}).items()
                ],
            },
            "HostConfig": {
                "CapAdd": list(kwargs.get("cap_add") or []),
                "CapDrop": list(kwargs.get("cap_drop") or []),
                "ReadonlyRootfs": bool(kwargs.get("read_only", False)),
                "Privileged": bool(kwargs.get("privileged", False)),
                "SecurityOpt": list(kwargs.get("security_opt") or []),
                "PortBindings": dict(kwargs.get("ports") or {}),
                "Tmpfs": dict(kwargs.get("tmpfs") or {}),
                "PidsLimit": int(kwargs.get("pids_limit") or 0),
                "Memory": int(kwargs.get("mem_limit") or 0),
                "CpuQuota": int(kwargs.get("cpu_quota") or 0),
                "CpuPeriod": int(kwargs.get("cpu_period") or 0),
            },
            "Mounts": [
                {
                    "Type": "volume",
                    "Name": volume_name,
                    "Destination": mount["bind"],
                }
                for volume_name, mount in (kwargs.get("volumes") or {}).items()
            ],
            "NetworkSettings": {
                "Networks": ({str(kwargs["network"]): {}} if kwargs.get("network") else {})
            },
        }

    def reload(self) -> None:
        return

    def start(self) -> None:
        self.status = "running"
        self.manager.client.events.append(f"start:{self.name}")

    def unpause(self) -> None:
        self.status = "running"

    def wait(self, timeout: int) -> dict[str, int]:
        self.wait_calls.append(timeout)
        exit_code = self._simulate_workspace_command_status()
        self.status = "exited"
        return {"StatusCode": exit_code}

    def stop(self, timeout: int) -> None:
        self.stop_calls.append(timeout)
        self.status = "exited"

    def remove(self, force: bool = False) -> None:
        self.remove_calls.append(force)
        if not force and self.status == "running":
            # Настоящий Docker: 409 "You cannot remove a running container".
            raise _docker_api_error(
                409, f"You cannot remove a running container {self.id}"
            )
        self.manager.items.pop(self.name, None)
        self.status = "removed"

    def _rootfs_is_read_only(self, path: str) -> bool:
        """Запись отвергается только в собственный корень — тома и tmpfs пишутся."""
        if not self.kwargs.get("read_only", False):
            return False
        target = PurePosixPath(path if path.startswith("/") else "/" + path)
        mounted = [
            PurePosixPath(str(mount["bind"]))
            for mount in (self.kwargs.get("volumes") or {}).values()
        ] + [PurePosixPath(str(name)) for name in (self.kwargs.get("tmpfs") or {})]
        return not any(target == point or point in target.parents for point in mounted)

    def logs(self, tail: int = 50) -> bytes:
        _ = tail
        return self.logs_output

    def get_archive(self, path: str) -> tuple[list[bytes], dict[str, object]]:
        self.get_archive_calls.append(path)
        if path == "/volume":
            mounted_name = next(iter((self.kwargs.get("volumes") or {}).keys()))
            payload = _archive(self.manager.client.volumes.items[mounted_name].files, root="volume")
            return [payload], {}
        payload = self.temp_files.get(path, b"")
        name = PurePosixPath(path).name
        # The daemon stat uses Go FileMode permission bits for regular files;
        # adding POSIX S_IFREG here would hide a production compatibility bug.
        return [_docker_file_archive(name, payload)], {
            "name": name, "size": len(payload), "mode": 0o644,
            "mtime": "2026-11-06T00:00:00Z", "linkTarget": "",
        }

    def put_archive(self, *, path: str, data: bytes) -> bool:
        self.put_archive_calls.append((path, data))
        if self._rootfs_is_read_only(path):
            # Проверено на живом демоне 26.09.2026: 400 Bad Request,
            # "container rootfs is marked read-only" — и в остановленном
            # контейнере, и в запущенном. Стенд разрешал такую запись, то есть
            # был мягче мира: сделай обслуживающий контейнер неизменяемым, и
            # восстановление из снимка сломалось бы только на проде.
            raise _docker_api_error(400, "container rootfs is marked read-only")
        extracted = _extract(data)
        if path == "/volume":
            mounted_name = next(iter((self.kwargs.get("volumes") or {}).keys()))
            volume = self.manager.client.volumes.items[mounted_name]
            for raw_path, payload in extracted.items():
                volume.files[PurePosixPath(raw_path).as_posix()] = payload
            return True
        for raw_path, payload in extracted.items():
            self.temp_files[f"{path}/{PurePosixPath(raw_path).name}"] = payload
        return True

    def exec_run(
        self,
        command: list[str],
        *,
        environment: dict[str, str] | None = None,
        demux: bool = False,
        user: str | None = None,
    ) -> _FakeExecResult:
        if self.status != "running":
            # Настоящий Docker не пускает exec в неработающий контейнер, а
            # стенд пускал — из-за этого снос остановленной ячейки падал на
            # проде (409 на pg_dump), а здесь проходил. Стенд без этой строки
            # слеп к целому классу отказов.
            raise _docker_api_error(409, f"container {self.id} is not running")
        self.exec_calls.append(
            {
                "command": list(command),
                "environment": environment,
                "demux": demux,
                "user": user,
            }
        )
        if command[:2] == ["pg_dump", "-Fc"]:
            return _FakeExecResult(output=b"pg-dump-bytes")
        if command[:1] == ["pg_restore"]:
            return _FakeExecResult()
        if command[:1] == ["psql"]:
            return _FakeExecResult(output=b"1\n")
        if command[:2] == ["rm", "-f"]:
            for path in command[2:]:
                self.temp_files.pop(path, None)
            return _FakeExecResult()
        if command[:3] == ["tar", "-C", "/volume"]:
            mounted_name = next(iter((self.kwargs.get("volumes") or {}).keys()))
            volume = self.manager.client.volumes.items[mounted_name]
            script = " ".join(command)
            source_files = {
                path: payload
                for path, payload in volume.files.items()
                if not _sync_excludes_path(path, script)
            }
            archive_path = command[command.index("-cf") + 1]
            if archive_path == "-":
                return _FakeExecResult(output=_archive(source_files, root="."))
            self.temp_files[archive_path] = _archive(source_files, root=".")
            return _FakeExecResult()
        if command[:3] == ["stat", "-c", "%s"]:
            payload = self.temp_files.get(command[3], b"")
            return _FakeExecResult(output=f"{len(payload)}\n".encode())
        if command[:1] == ["cat"]:
            return _FakeExecResult(output=self.temp_files.get(command[1], b""))
        if command[:3] != ["sh", "-eu", "-c"]:
            return _FakeExecResult()
        script = command[3]
        mounted_name = next(iter((self.kwargs.get("volumes") or {}).keys()))
        volume = self.manager.client.volumes.items[mounted_name]
        if script.startswith("cd /volume && rm -rf -- "):
            raw_paths = script.removeprefix("cd /volume && rm -rf -- ").split(" ")
            for raw_path in raw_paths:
                path = raw_path.strip("'")
                volume.files.pop(path, None)
            return _FakeExecResult()
        if "mv --" in script:
            if "test -e " in script:
                stage = script.split("test -e ", 1)[1].split(" && ", 1)[0].strip("'")
                has_stage = any(
                    key == stage or key.startswith(f"{stage}/") for key in volume.files
                )
                if not has_stage:
                    return _FakeExecResult(exit_code=1, output=b"stage missing")
            if "test ! -e " in script:
                final_probe = script.split("test ! -e ", 1)[1].split(" && ", 1)[0].strip("'")
                has_final = any(
                    key == final_probe or key.startswith(f"{final_probe}/")
                    for key in volume.files
                )
                if has_final:
                    return _FakeExecResult(exit_code=1, output=b"final exists")
            stage = script.split("mv -- ", 1)[1].split(" ", 1)[0].strip("'")
            final = script.rsplit(" ", 1)[-1].strip("'")
            moved: dict[str, bytes] = {}
            for key, payload in list(volume.files.items()):
                if key == stage:
                    moved[final] = payload
                    del volume.files[key]
                    continue
                prefix = f"{stage}/"
                if key.startswith(prefix):
                    moved[f"{final}/{key.removeprefix(prefix)}"] = payload
                    del volume.files[key]
            volume.files.update(moved)
            return _FakeExecResult()
        if script.startswith("find /volume -mindepth 1"):
            volume.files.clear()
            return _FakeExecResult()
        return _FakeExecResult()

    def _simulate_workspace_command_status(self) -> int:
        if self.command is None or self.command[:3] != ["sh", "-eu", "-c"]:
            return 0
        script = self.command[3]
        environment = self.kwargs.get("environment") or {}
        command = str(environment.get("OMNIA_CELL_CMD", ""))
        mounted = self.kwargs.get("volumes") or {}
        if mounted:
            mounted_name = next(iter(mounted.keys()))
            volume = self.manager.client.volumes.items[mounted_name]
            self._simulate_workspace_sync(volume, script, command)
        if command == "false":
            return 1 if 'sh -lc "$OMNIA_CELL_CMD" || status=$?' in script else 0
        if command == "exit 7":
            return 7 if 'sh -lc "$OMNIA_CELL_CMD" || status=$?' in script else 0
        return 0

    def _simulate_workspace_sync(
        self,
        volume: _FakeVolume,
        script: str,
        command: str,
    ) -> None:
        if "sync_back" not in script:
            return
        run_root_files = dict(volume.files)
        if command == "simulate-sync":
            run_root_files.pop("stale.txt", None)
            run_root_files["app.txt"] = b"after"
            run_root_files["nested/.env.local"] = b"secret"
        source_files = dict(volume.files)
        if "find /workspace-src -mindepth 1 -exec rm -rf -- {} +" in script:
            source_files.clear()
        else:
            source_files = {
                path: payload
                for path, payload in source_files.items()
                if _sync_preserves_top_level(path)
            }
        for path, payload in run_root_files.items():
            if _sync_excludes_path(path, script):
                continue
            source_files[path] = payload
        volume.files = source_files


class _FakeContainers:
    def __init__(self, client: _FakeClient) -> None:
        self.client = client
        self.items: dict[str, _FakeContainer] = {}
        self.create_calls: list[dict[str, Any]] = []
        self.list_calls: list[dict[str, Any]] = []

    def get(self, name: str) -> _FakeContainer:
        if name not in self.items:
            raise docker.errors.NotFound(name)
        return self.items[name]

    def create(self, image: str, command: list[str] | None = None, **kwargs: Any) -> _FakeContainer:
        self.create_calls.append({"image": image, "command": command, "kwargs": dict(kwargs)})
        container = _FakeContainer(self, image, command, kwargs)
        self.items[container.name] = container
        return container

    def list(self, *, all: bool, filters: dict[str, str] | None = None) -> list[_FakeContainer]:
        _ = all
        self.list_calls.append({"all": all, "filters": filters})
        if not filters or "label" not in filters:
            return list(self.items.values())
        key, expected = str(filters["label"]).split("=", 1)
        return [item for item in self.items.values() if item.labels.get(key) == expected]


def _exec_frame(payload: bytes, stream: int = 1) -> bytes:
    return bytes((stream, 0, 0, 0)) + len(payload).to_bytes(4, "big") + payload


class _FakeBinaryStream:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.closed = False
        self.timeouts: list[float] = []

    def settimeout(self, value: float) -> None:
        self.timeouts.append(value)

    def recv(self, size: int) -> bytes:
        size = min(size, 517)  # Exercise partial headers and payload boundaries.
        result, self.payload = self.payload[:size], self.payload[size:]
        return result

    def close(self) -> None:
        self.closed = True


class _FakeExecAPI:
    base_url = "unix:///var/run/docker.sock"
    timeout = 60

    def __init__(self, client: _FakeClient) -> None:
        self.client = client
        self.executions: dict[str, dict[str, Any]] = {}
        self.streams: list[_FakeBinaryStream] = []

    def exec_create(self, container_id: str, command: list[str], **kwargs: Any) -> dict[str, str]:
        container = next(c for c in self.client.containers.items.values() if c.id == container_id)
        execution_id = "fixture-exec-" + str(len(self.executions))
        self.executions[execution_id] = {"container": container, "command": command,
                                         "options": kwargs}
        return {"Id": execution_id}

    def exec_start(self, execution_id: str, **kwargs: Any) -> _FakeBinaryStream:
        assert kwargs == {"socket": True, "tty": False}
        item = self.executions[execution_id]
        result = item["container"].exec_run(item["command"])
        item["result"] = result
        stream = _FakeBinaryStream(_exec_frame(result.output))
        self.streams.append(stream)
        return stream

    def exec_inspect(self, execution_id: str) -> dict[str, Any]:
        return {"ID": execution_id, "Running": False,
                "ExitCode": self.executions[execution_id]["result"].exit_code}


class _FakeClient:
    def __init__(self) -> None:
        self.api = _FakeExecAPI(self)
        self.ping_calls = 0
        self.events: list[str] = []
        self.volumes = _FakeVolumes()
        self.networks = _FakeNetworks(self)
        self.containers = _FakeContainers(self)
        self.api._get = self._archive_response
        self.api._url = lambda route, item: route.format(item)
        self.api._raise_for_status = lambda _: None

    def _archive_response(self, url: str, *, params: dict, **_options: Any) -> Any:
        container_id = url.split("/")[-2]
        container = next(item for item in self.containers.items.values() if item.id == container_id)
        chunks, _ = container.get_archive(params["path"])
        return SimpleNamespace(iter_content=lambda **_: iter(chunks), close=lambda: None)

    def ping(self) -> None:
        self.ping_calls += 1

    def info(self) -> dict[str, object]:
        return {
            "ID": "daemon-id",
            "DockerRootDir": "/var/lib/docker",
            "Name": "daemon",
            "OperatingSystem": "Linux",
        }


def _backend(client: _FakeClient) -> DockerPyCellBackend:
    return DockerPyCellBackend(
        docker_host="unix:///var/run/docker.sock",
        helper_image="alpine@sha256:" + "9" * 64,
        client_factory=lambda _host: client,
    )


def _maintenance_spec(name: str) -> DockerContainerSpec:
    """Обслуживающий контейнер так, как его создаёт cell_checkpoint: корень записываемый."""
    return DockerContainerSpec(
        name=name,
        image="postgres@sha256:" + "1" * 64,
        labels=_labels("postgres-maintenance"),
        user="postgres",
        cap_add=[],
        cap_drop=["ALL"],
        read_only=False,
        privileged=False,
        security_opt=["no-new-privileges:true"],
        ports={},
        env={},
        volumes=("pg-vol",),
        mounts=(),
        network_names=(),
        helper=True,
        pids_limit=128,
        memory_limit_bytes=512 * 1024 * 1024,
        cpu_quota=1.5,
    )


def _docker_api_error(status_code: int, explanation: str) -> docker.errors.APIError:
    response = SimpleNamespace(
        status_code=status_code,
        url="http+docker://localhost/v1.51/containers/helper",
        reason={400: "Bad Request", 403: "Forbidden", 409: "Conflict"}.get(
            status_code, "Not Found"
        ),
    )
    return docker.errors.APIError(
        explanation,
        response=response,
        explanation=explanation,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("output", "expected_nonempty"), [(b"empty\n", False), (b"nonempty\n", True)]
)
async def test_postgres_volume_probe_decodes_result_with_isolated_helper(
    monkeypatch: pytest.MonkeyPatch,
    output: bytes,
    expected_nonempty: bool,
) -> None:
    client = _FakeClient()
    client.volumes.items["postgres-vol"] = _FakeVolume("postgres-vol", _labels("postgres"))
    commands: list[list[str]] = []

    def execute_probe(
        container: _FakeContainer,
        command: list[str],
        *,
        environment: dict[str, str] | None = None,
        demux: bool = False,
        user: str | None = None,
    ) -> _FakeExecResult:
        _ = environment, demux, user
        commands.append(list(command))
        if command[:2] == ["stat", "-c"]:
            return _FakeExecResult(output=b"0:0\n")
        return _FakeExecResult(output=output)

    monkeypatch.setattr(_FakeContainer, "exec_run", execute_probe)

    assert (
        await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
        is expected_nonempty
    )
    assert len(commands) == 2
    create_call = client.containers.create_calls[0]
    assert create_call["kwargs"]["network"] == "none"
    assert create_call["kwargs"]["cap_add"] == []
    assert create_call["kwargs"]["cap_drop"] == ["ALL"]
    assert create_call["kwargs"]["security_opt"] == ["no-new-privileges:true"]
    assert create_call["kwargs"]["volumes"] == {"postgres-vol": {"bind": "/volume", "mode": "rw"}}
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_postgres_volume_probe_scans_as_the_mounted_volume_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["postgres-vol"] = _FakeVolume(
        "postgres-vol", _labels("postgres"), files={"PGDATA/PG_VERSION": b"16\n"}
    )
    calls: list[tuple[list[str], str | None]] = []

    def owner_aware_probe(
        _container: _FakeContainer,
        command: list[str],
        *,
        environment: dict[str, str] | None = None,
        demux: bool = False,
        user: str | None = None,
    ) -> _FakeExecResult:
        _ = environment, demux
        calls.append((list(command), user))
        if command[:2] == ["stat", "-c"]:
            return _FakeExecResult(output=b"70:70\n")
        if user != "70:70":
            return _FakeExecResult(exit_code=44, output=b"permission denied\n")
        return _FakeExecResult(output=b"nonempty\n")

    monkeypatch.setattr(_FakeContainer, "exec_run", owner_aware_probe)

    assert await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
    assert calls[0] == (["stat", "-c", "%u:%g", "--", "/volume"], None)
    assert calls[1][1] == "70:70"
    assert client.containers.items == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exit_code", "output", "match"),
    [
        (0, b"ambiguous\n", "malformed postgres volume probe response"),
        (42, b"unsafe legacy object\n", "failed with exit code 42"),
    ],
)
async def test_postgres_volume_probe_fails_closed_on_bad_helper_result(
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    output: bytes,
    match: str,
) -> None:
    client = _FakeClient()
    client.volumes.items["postgres-vol"] = _FakeVolume("postgres-vol", _labels("postgres"))

    def bad_result(_container: Any, command: list[str], **_kwargs: Any) -> _FakeExecResult:
        if command[:2] == ["stat", "-c"]:
            return _FakeExecResult(output=b"0:0\n")
        return _FakeExecResult(exit_code=exit_code, output=output)

    monkeypatch.setattr(_FakeContainer, "exec_run", bad_result)

    with pytest.raises(CellResourceError, match=match):
        await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_postgres_volume_probe_missing_volume_fails_without_helper() -> None:
    client = _FakeClient()

    with pytest.raises(CellResourceError, match="missing volume"):
        await _backend(client).probe_postgres_volume_after_legacy_cleanup("missing")
    assert client.containers.create_calls == []


@pytest.mark.asyncio
async def test_postgres_volume_probe_rejects_unowned_volume_without_helper() -> None:
    client = _FakeClient()
    labels = _labels("postgres")
    labels.pop("omnia.owner_id")
    client.volumes.items["postgres-vol"] = _FakeVolume("postgres-vol", labels)

    with pytest.raises(CellResourceError, match="missing identity labels"):
        await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
    assert client.containers.create_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "owner_output",
    [b"postgres:postgres\n", b" 70:70\n", b"70:70", b"70:70\n\n", b"\xff:70\n"],
)
async def test_postgres_volume_probe_rejects_malformed_owner_metadata(
    monkeypatch: pytest.MonkeyPatch,
    owner_output: bytes,
) -> None:
    client = _FakeClient()
    client.volumes.items["postgres-vol"] = _FakeVolume("postgres-vol", _labels("postgres"))

    def malformed_owner(_container: Any, command: list[str], **_kwargs: Any) -> _FakeExecResult:
        if command[:2] != ["stat", "-c"]:
            pytest.fail("malformed owner must not authorize a filesystem scan")
        return _FakeExecResult(output=owner_output)

    monkeypatch.setattr(_FakeContainer, "exec_run", malformed_owner)

    with pytest.raises(CellResourceError, match="malformed postgres volume owner response"):
        await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_postgres_volume_probe_timeout_fails_closed_and_removes_helper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["postgres-vol"] = _FakeVolume("postgres-vol", _labels("postgres"))
    entered = threading.Event()
    release = threading.Event()

    def blocked(*_args: Any, **_kwargs: Any) -> _FakeExecResult:
        entered.set()
        release.wait(timeout=2)
        return _FakeExecResult(output=b"empty\n")

    monkeypatch.setattr(_FakeContainer, "exec_run", blocked)
    monkeypatch.setattr(docker_py_cell_backend, "_POSTGRES_VOLUME_PROBE_TIMEOUT_SECONDS", 0.01)
    try:
        with pytest.raises(CellResourceError, match="postgres volume probe timed out"):
            await _backend(client).probe_postgres_volume_after_legacy_cleanup("postgres-vol")
        assert entered.is_set()
        assert client.containers.items == {}
    finally:
        release.set()


@pytest.mark.asyncio
async def test_volume_inspection_reads_only_metadata() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"large.db": b"private"}
    )
    record = await _backend(client).get_volume("workspace-vol")
    assert record is not None
    assert record.name == "workspace-vol"
    assert record.labels == _labels("workspace")
    assert record.files == {}
    assert client.containers.create_calls == []
    assert await _backend(client).get_volume("missing") is None


@pytest.mark.asyncio
async def test_parallel_volume_readers_have_independent_helpers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"proof.txt": b"retained"}
    )
    readers = 6
    barrier = threading.Barrier(readers)
    create_lock = threading.Lock()
    original_create = client.containers.create
    original_archive = _FakeContainer.get_archive

    def create(image: str, command: list[str] | None = None, **kwargs: Any) -> _FakeContainer:
        with create_lock:
            if kwargs["name"] in client.containers.items:
                raise _docker_api_error(409, "The container name is already in use")
            return original_create(image, command, **kwargs)

    def read(container: _FakeContainer, path: str) -> tuple[list[bytes], dict[str, object]]:
        barrier.wait(timeout=5)
        assert container.status == "running"
        return original_archive(container, path)

    monkeypatch.setattr(client.containers, "create", create)
    monkeypatch.setattr(_FakeContainer, "get_archive", read)
    # Separate backend objects also model requests handled by different workers.
    results = await asyncio.gather(
        *(_backend(client).read_volume_files("workspace-vol") for _ in range(readers))
    )
    assert results == [{"proof.txt": b"retained"}] * readers
    names = [call["kwargs"]["name"] for call in client.containers.create_calls]
    assert len(set(names)) == readers
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_volume_read_does_not_remove_another_requests_helper() -> None:
    client = _FakeClient()
    backend = _backend(client)
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    existing = client.containers.create(
        backend.helper_image,
        name="workspace-vol-volume-read",
        labels=backend._helper_labels(_labels("workspace"), "volume-read"),
    )
    existing.start()
    await backend.read_volume_files("workspace-vol")
    assert existing.status == "running"
    assert existing.remove_calls == []
    assert list(client.containers.items.values()) == [existing]


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["start", "reload"])
async def test_volume_helper_startup_failure_cleans_only_its_container(
    monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))

    def fail(_container: _FakeContainer) -> None:
        raise _docker_api_error(500, "startup failed")

    monkeypatch.setattr(_FakeContainer, stage, fail)
    with pytest.raises(docker.errors.APIError, match="startup failed"):
        await _backend(client).read_volume_files("workspace-vol")
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].removed is False


@pytest.mark.asyncio
async def test_helper_name_conflict_retries_allocation_without_replaying_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    original_create = client.containers.create
    attempted_names: list[str] = []

    def create(image: str, command: list[str] | None = None, **kwargs: Any) -> _FakeContainer:
        attempted_names.append(kwargs["name"])
        if len(attempted_names) < 3:
            raise _docker_api_error(409, "The container name is already in use")
        return original_create(image, command, **kwargs)

    monkeypatch.setattr(client.containers, "create", create)
    await _backend(client).write_volume_files("workspace-vol", {"proof.txt": b"once"})
    assert len(set(attempted_names)) == 3
    assert len(client.containers.create_calls) == 1
    assert client.volumes.items["workspace-vol"].files == {"proof.txt": b"once"}
    assert client.containers.items == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "detail", "expected_attempts"),
    [
        (409, "The container name is already in use", 3),
        (409, "container is paused by another operation", 1),
        (500, "daemon unavailable", 1),
    ],
)
async def test_helper_allocation_retry_is_bounded_and_specific(
    monkeypatch: pytest.MonkeyPatch, status: int, detail: str, expected_attempts: int,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    attempts = 0

    def fail(*_args: Any, **_kwargs: Any) -> _FakeContainer:
        nonlocal attempts
        attempts += 1
        raise _docker_api_error(status, detail)

    monkeypatch.setattr(client.containers, "create", fail)
    with pytest.raises(docker.errors.APIError, match=detail):
        await _backend(client).read_volume_files("workspace-vol")
    assert attempts == expected_attempts
    assert client.containers.items == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("stage", ["create", "start", "reload"])
async def test_cancelled_helper_startup_waits_for_late_container_cleanup(
    monkeypatch: pytest.MonkeyPatch, stage: str,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    entered = threading.Event()
    release = threading.Event()
    target = client.containers if stage == "create" else _FakeContainer
    original = getattr(target, stage)

    def delayed(*args: Any, **kwargs: Any) -> Any:
        entered.set()
        assert release.wait(timeout=5)
        return original(*args, **kwargs)

    monkeypatch.setattr(target, stage, delayed)
    task = asyncio.create_task(_backend(client).read_volume_files("workspace-vol"))
    try:
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()  # Repeated disconnect/shutdown cancellation must not orphan it.
        await asyncio.sleep(0)
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert len(client.containers.create_calls) == 1
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].removed is False


@pytest.mark.asyncio
async def test_failed_volume_read_removes_helper_and_keeps_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"proof.txt": b"keep"}
    )

    def fail(_container: _FakeContainer, _path: str) -> Any:
        raise _docker_api_error(500, "archive failed")

    monkeypatch.setattr(_FakeContainer, "get_archive", fail)
    with pytest.raises(docker.errors.APIError, match="archive failed"):
        await _backend(client).read_volume_files("workspace-vol")
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == {"proof.txt": b"keep"}


@pytest.mark.parametrize("fault", ["oversized", "interrupted", "cancelled", "success"])
async def test_volume_archive_releases_http_response_before_helper_cleanup(monkeypatch, fault):
    import requests

    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"proof.txt": b"keep"},
    )
    order = []
    entered = threading.Event()
    finish = threading.Event()
    backend = _backend(client)
    backend.archive_limit_bytes = 20 * 1024
    remove = DockerPyCellBackend._remove_container_object

    class Response:
        def iter_content(self, chunk_size):
            assert chunk_size <= 65536
            if fault == "oversized":
                yield b"x" * (backend.archive_limit_bytes + 1)
            elif fault == "interrupted":
                raise requests.ReadTimeout("fixture-only archive timeout")
            else:
                if fault == "cancelled":
                    entered.set()
                    assert finish.wait(3)
                raw = io.BytesIO()
                with tarfile.open(fileobj=raw, mode="w") as archive:
                    entry = tarfile.TarInfo("volume/proof.txt")
                    entry.size = 4
                    archive.addfile(entry, io.BytesIO(b"keep"))
                yield raw.getvalue()

        def close(self):
            order.append("close-response")

    def get(url, **kwargs):
        assert url.endswith("/archive") and kwargs["stream"] is True
        assert 0 < kwargs["timeout"] <= 60
        return Response()

    def open_archive(_self, _path):
        # This models docker-py's public get_archive: closing its generator
        # does not close the HTTP response when iteration stops early.
        return Response().iter_content(65536), {}

    async def remove_helper(self, helper, **kwargs):
        order.append("remove-helper")
        await remove(self, helper, **kwargs)

    monkeypatch.setattr(_FakeContainer, "get_archive", open_archive)
    monkeypatch.setattr(client.api, "_get", get, raising=False)
    monkeypatch.setattr(client.api, "_url", lambda route, item: route.format(item), raising=False)
    monkeypatch.setattr(client.api, "_raise_for_status", lambda _: None, raising=False)
    monkeypatch.setattr(DockerPyCellBackend, "_remove_container_object", remove_helper)
    if fault == "success":
        assert await backend.read_volume_files("workspace-vol") == {"proof.txt": b"keep"}
    elif fault == "cancelled":
        task = asyncio.create_task(backend.read_volume_files("workspace-vol"))
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert order == []
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(CellResourceError):
            await backend.read_volume_files("workspace-vol")
    assert order == ["close-response", "remove-helper"]
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == {"proof.txt": b"keep"}


@pytest.mark.asyncio
async def test_helper_container_removal_is_idempotent_during_concurrent_cleanup() -> None:
    backend = _backend(_FakeClient())
    barrier = threading.Barrier(2)
    attempt_lock = threading.Lock()
    attempts = 0

    class ConcurrentlyRemovedContainer:
        def remove(self, *, force: bool) -> None:
            nonlocal attempts
            assert force is True
            with attempt_lock:
                attempts += 1
                attempt = attempts
            barrier.wait(timeout=2)
            if attempt == 2:
                raise _docker_api_error(
                    409,
                    "removal of container helper is already in progress",
                )

    removing = ConcurrentlyRemovedContainer()
    await asyncio.gather(
        backend._remove_container_object(removing),
        backend._remove_container_object(removing),
    )

    class MissingContainer:
        def remove(self, *, force: bool) -> None:
            assert force is True
            raise docker.errors.NotFound("helper is already gone")

    await backend._remove_container_object(MissingContainer())

    class ConflictedContainer:
        def remove(self, *, force: bool) -> None:
            assert force is True
            raise _docker_api_error(409, "container is paused by another operation")

    with pytest.raises(docker.errors.APIError, match="paused by another operation"):
        await backend._remove_container_object(ConflictedContainer())


@pytest.mark.asyncio
async def test_create_container_uses_fail_closed_kwargs_for_postgres_init() -> None:
    client = _FakeClient()
    client.volumes.items["pg-vol"] = _FakeVolume("pg-vol", _labels("postgres"))
    client.volumes.items["secret-vol"] = _FakeVolume("secret-vol", _labels("secret-staging"))
    backend = _backend(client)

    record = await backend.create_container(
        DockerContainerSpec(
            name="omnia-cell-test-init",
            image="postgres@sha256:" + "1" * 64,
            labels=_labels("postgres-init"),
            user="postgres",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={},
            env={},
            volumes=("pg-vol", "secret-vol"),
            mounts=("/run/secrets/postgres-password.txt",),
            network_names=(),
            helper=True,
            pids_limit=32,
            memory_limit_bytes=123_456_789,
            cpu_quota=0.5,
        )
    )

    create_call = client.containers.create_calls[0]
    kwargs = create_call["kwargs"]

    assert create_call["image"] == "postgres@sha256:" + "1" * 64
    assert kwargs["network"] == "none"
    assert kwargs["privileged"] is False
    assert kwargs["read_only"] is True
    assert kwargs["cap_add"] == []
    assert kwargs["cap_drop"] == ["ALL"]
    assert kwargs["security_opt"] == ["no-new-privileges:true"]
    assert kwargs["ports"] == {}
    assert kwargs["environment"] == {"PGDATA": "/var/lib/postgresql/PGDATA"}
    assert kwargs["volumes"] == {
        "pg-vol": {"bind": "/var/lib/postgresql", "mode": "rw"},
        "secret-vol": {"bind": "/run/secrets", "mode": "ro"},
    }
    assert kwargs["tmpfs"]["/var/run/postgresql"].startswith("rw,")
    assert kwargs["cpu_period"] == 100_000
    assert kwargs["cpu_quota"] == 50_000
    init_command = " ".join(create_call["command"] or [])
    assert "initdb" in init_command
    assert "host all all samenet scram-sha-256" in init_command
    assert "grep -Fqx" in init_command
    assert "trust" not in init_command
    assert record.state == "exited"
    container = client.containers.items["omnia-cell-test-init"]
    assert container.wait_calls == [30]


@pytest.mark.asyncio
async def test_create_container_uses_loopback_bind_and_work_copy_for_draft_runtime() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    client.volumes.items["agent-home-vol"] = _FakeVolume("agent-home-vol", _labels("agent-home"))
    client.networks.items["omnia-cell-test-internal"] = _FakeNetwork(
        "omnia-cell-test-internal",
        _labels("internal-network"),
        internal=True,
    )
    backend = _backend(client)

    record = await backend.create_container(
        DockerContainerSpec(
            name="omnia-cell-test-draft",
            image="omnia-template-max-miniapp-nextjs:dev",
            labels=_labels("draft-runtime"),
            user="0:0",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={"3000/tcp": "127.0.0.1:34567"},
            env={
                "HOME": "/root",
                "CI": "1",
                "NODE_ENV": "development",
                "HOSTNAME": "0.0.0.0",
                "PORT": "3000",
                "OMNIA_PROJECT_ID": "00000000-0000-0000-0000-000000000002",
                "OMNIA_DRAFT_ENV_FILE": "/root/.omnia/draft-env.sh",
                "COREPACK_HOME": "/home/node/.cache/node/corepack",
                "COREPACK_ENABLE_NETWORK": "0",
            },
            volumes=("workspace-vol", "agent-home-vol"),
            mounts=(),
            network_names=("omnia-cell-test-internal",),
            helper=False,
            tmpfs=("/tmp", "/run", "/work"),
            pids_limit=128,
            memory_limit_bytes=512 * 1024 * 1024,
            cpu_quota=0.75,
        )
    )

    create_call = client.containers.create_calls[0]
    kwargs = create_call["kwargs"]
    command = create_call["command"][3]

    assert kwargs["network"] == "omnia-cell-test-internal"
    assert kwargs["ports"] == {"3000/tcp": ("127.0.0.1", 34567)}
    assert kwargs["volumes"] == {
        "workspace-vol": {"bind": "/workspace-src", "mode": "rw"},
        "agent-home-vol": {"bind": "/root", "mode": "rw"},
    }
    assert "/work" in kwargs["tmpfs"]
    assert '. "$env_file"' in command
    assert "node /app/node_modules/next/dist/bin/next dev " in command
    assert "--port 3000 --hostname 0.0.0.0 &" in command
    assert "--turbopack" not in command
    assert "pnpm dev &" not in command
    assert "cp -a /workspace-src/. /work/" in command
    assert "cp /work/pnpm-lock.yaml /workspace-src/pnpm-lock.yaml" in command
    assert record.ports == {"3000/tcp": "127.0.0.1:34567"}


@pytest.mark.asyncio
async def test_volume_helpers_use_named_volume_and_cleanup_temp_container() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol",
        _labels("workspace"),
        files={"stage/proof.txt": b"accepted", "stale.txt": b"old"},
    )
    backend = _backend(client)

    read_back = await backend.read_volume_files("workspace-vol")
    await backend.write_volume_files("workspace-vol", {"nested/new.txt": b"new"})
    await backend.delete_volume_paths("workspace-vol", ("stale.txt",))
    await backend.promote_volume_directory("workspace-vol", "stage", "accepted")
    await backend.clear_volume("workspace-vol")

    helper_calls = client.containers.create_calls

    assert read_back == {"stage/proof.txt": b"accepted", "stale.txt": b"old"}
    assert helper_calls[0]["kwargs"]["volumes"] == {
        "workspace-vol": {"bind": "/volume", "mode": "ro"}
    }
    assert helper_calls[0]["kwargs"]["network"] == "none"
    assert all(call["kwargs"]["auto_remove"] is True for call in helper_calls)
    assert all(call["command"] == ["sleep", "300"] for call in helper_calls)
    assert helper_calls[0]["kwargs"]["labels"]["omnia.resource_kind"] == "volume-read"
    assert helper_calls[1]["kwargs"]["labels"]["omnia.resource_kind"] == "volume-write"
    assert helper_calls[2]["kwargs"]["labels"]["omnia.resource_kind"] == "volume-delete"
    assert helper_calls[3]["kwargs"]["labels"]["omnia.resource_kind"] == "volume-promote"
    assert helper_calls[4]["kwargs"]["labels"]["omnia.resource_kind"] == "volume-clear"
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == {}


@pytest.mark.asyncio
async def test_workspace_source_read_excludes_runtime_caches_and_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol",
        _labels("workspace"),
        files={
            "package.json": b"{}",
            "src/app/page.tsx": b"export default 1",
            "node_modules/pkg/index.js": b"vendored",
            ".next/cache/data": b"generated",
            ".pnpm-store/v3/files/pkg": b"cached",
            "nested/node_modules/pkg/index.js": b"nested vendored",
            ".env.local": b"secret",
            "nested/secrets.json": b"secret",
        },
    )
    backend = _backend(client)
    commands: list[list[str]] = []
    original_exec_run = _FakeContainer.exec_run

    def capture_exec(
        container: _FakeContainer,
        command: list[str],
        *,
        environment: dict[str, str] | None = None,
        demux: bool = False,
    ) -> _FakeExecResult:
        commands.append(command)
        return original_exec_run(
            container,
            command,
            environment=environment,
            demux=demux,
        )

    monkeypatch.setattr(_FakeContainer, "exec_run", capture_exec)

    files = await backend.read_workspace_source_files("workspace-vol")

    assert files == {
        "package.json": b"{}",
        "src/app/page.tsx": b"export default 1",
    }
    helper = client.containers.create_calls[0]
    command = commands[0]
    assert "--exclude=./node_modules" in command
    assert "--exclude=*/node_modules" in command
    assert "--exclude=./.next" in command
    assert "--exclude=./.pnpm-store" in command
    assert helper["kwargs"]["labels"]["omnia.resource_kind"] == "workspace-source-read"
    assert len(commands) == 1  # No numeric stat or binary cat over exec stdout.
    assert commands[0][-3:] == ["-cf", "-", "."]
    assert all(not item["container"].get_archive_calls for item in client.api.executions.values())
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_workspace_source_read_rejects_oversize_archive_and_cleans_helper() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol",
        _labels("workspace"),
        files={"src/app/page.tsx": b"x" * 2048},
    )
    backend = _backend(client)
    backend.archive_limit_bytes = 1024

    with pytest.raises(CellResourceError, match="source archive exceeds 1024 bytes"):
        await backend.read_workspace_source_files("workspace-vol")

    assert client.containers.items == {}


@pytest.mark.parametrize("fault", [
    None, "stderr", "empty_tar", "oversize", "stderr_oversize", "bad_stream", "reserved",
    "partial_header", "partial_payload", "empty_stream", "corrupt_tar", "partial_tar_block",
    "missing_tar_eof", "concatenated_tar", "nonzero_tail", "invalid_chunk", "socket_timeout",
    "oversize_header", "zero_frame", "oversize_recv",
])
async def test_workspace_source_stream_is_binary_bounded_and_complete(
    monkeypatch: pytest.MonkeyPatch, fault: str | None,
) -> None:
    client = _FakeClient()
    source = {"src/app/page.tsx": b"same source", "src/data.bin": b"\x00\xff\x80binary\n"}
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"),
                                                        files=dict(source))
    backend = _backend(client)
    backend.archive_limit_bytes = 32 * 1024
    original_start = client.api.exec_start

    def start(execution_id: str, **kwargs: Any) -> _FakeBinaryStream:
        stream = original_start(execution_id, **kwargs)
        raw = _archive(source, root=".")
        if fault == "empty_tar":
            raw = b"\0" * 1024
        elif fault == "oversize":
            raw = b"x" * (backend.archive_limit_bytes + 1)
        elif fault == "corrupt_tar":
            raw = b"x" * 2048
        elif fault == "partial_tar_block":
            raw = raw[:-1]
        elif fault == "missing_tar_eof":
            raw = raw[:2560]  # Ends at the last data block: no two EOF blocks.
        elif fault == "concatenated_tar":
            raw += _archive({"hidden": b"extra"}, root=".")
        elif fault == "nonzero_tail":
            raw += b"x" * 512
        stream.payload = _exec_frame(raw)
        if fault == "stderr":
            stream.payload = _exec_frame(b"private warning\x00\xff", 2) + stream.payload
        elif fault == "stderr_oversize":
            stream.payload = _exec_frame(b"x" * (64 * 1024 + 1), 2) + stream.payload
        elif fault == "bad_stream":
            stream.payload = _exec_frame(raw, 3)
        elif fault == "reserved":
            stream.payload = b"\x01\x01\0\0" + stream.payload[4:]
        elif fault == "partial_header":
            stream.payload += b"\x01\0\0"
        elif fault == "partial_payload":
            stream.payload = stream.payload[:-1]
        elif fault == "empty_stream":
            stream.payload = b""
        elif fault == "invalid_chunk":
            stream.recv = lambda _size: "not binary"  # type: ignore[method-assign,assignment]
        elif fault == "socket_timeout":
            def timeout(_size: int) -> bytes:
                raise TimeoutError("private internal socket details")
            stream.recv = timeout  # type: ignore[method-assign]
        elif fault == "oversize_header":
            stream.payload = b"\x01\0\0\0\xff\xff\xff\xff"
        elif fault == "zero_frame":
            stream.payload = _exec_frame(b"") + stream.payload
        elif fault == "oversize_recv":
            stream.recv = lambda _size: b"x" * 9  # type: ignore[method-assign]
        return stream

    monkeypatch.setattr(client.api, "exec_start", start)
    if fault in {None, "stderr", "empty_tar", "zero_frame"}:
        expected = {} if fault == "empty_tar" else source
        assert await backend.read_workspace_source_files("workspace-vol") == expected
    else:
        with pytest.raises(CellResourceError) as error:
            await backend.read_workspace_source_files("workspace-vol")
        assert "private" not in str(error.value) and "same source" not in str(error.value)
    assert len(client.api.streams) == 1 and client.api.streams[0].closed
    assert all(0 < timeout <= 60 for timeout in client.api.streams[0].timeouts)
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == source


@pytest.mark.parametrize("fault", [None, False, "0", 127, "running", "missing_running",
                                  "wrong_id", "missing_status"])
async def test_source_stream_requires_exact_confirmed_finished_exec(
    monkeypatch: pytest.MonkeyPatch, fault: Any,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"),
                                                        files={"source": b"retained"})
    def inspect(execution_id: str) -> Any:
        result = {"ID": execution_id, "Running": False, "ExitCode": fault}
        if fault == "running":
            result.update(Running=True, ExitCode=0)
        elif fault == "missing_running":
            result.pop("Running")
            result["ExitCode"] = 0
        elif fault == "wrong_id":
            result.update(ID="other-exec", ExitCode=0)
        elif fault == "missing_status":
            return None
        return result

    monkeypatch.setattr(client.api, "exec_inspect", inspect)
    with pytest.raises(CellResourceError):
        await _backend(client).read_workspace_source_files("workspace-vol")
    assert len(client.api.executions) == 1 and client.api.streams[0].closed
    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == {"source": b"retained"}


@pytest.mark.parametrize("api_timeout", [None, False, 0, -1, 61, float("inf"), float("nan")])
async def test_source_stream_rejects_unbounded_api_timeout_before_exec(api_timeout: Any) -> None:
    client = _FakeClient()
    client.api.timeout = api_timeout
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    with pytest.raises(CellResourceError, match="API timeout"):
        await _backend(client).read_workspace_source_files("workspace-vol")
    assert not client.api.executions and not client.containers.items


@pytest.mark.parametrize("fault", [
    "missing_identity", "empty_identity", "create", "start", "inspect",
])
async def test_source_exec_setup_or_inspection_failure_cleans_only_own_helper(
    monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    client = _FakeClient()
    source = {"source": b"retained"}
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files=dict(source),
    )
    if fault in {"missing_identity", "empty_identity"}:
        result = {} if fault == "missing_identity" else {"Id": ""}
        monkeypatch.setattr(client.api, "exec_create", lambda *args, **kwargs: result)
    else:
        def fail(*args: Any, **kwargs: Any) -> Any:
            raise _docker_api_error(500, "private daemon response")
        monkeypatch.setattr(client.api, "exec_" + fault, fail)
    with pytest.raises(CellResourceError) as error:
        await _backend(client).read_workspace_source_files("workspace-vol")
    assert "private" not in str(error.value)
    assert not client.containers.items and client.volumes.items["workspace-vol"].files == source
    assert all(stream.closed for stream in client.api.streams)


def test_source_stream_total_deadline_includes_empty_frames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = iter(range(100))
    monkeypatch.setattr(docker_py_cell_backend.time, "monotonic", lambda: next(clock))
    stream = _FakeBinaryStream(_exec_frame(b"") * 100)
    with pytest.raises(CellResourceError, match="timed out"):
        docker_py_cell_backend._read_source_exec_frames(stream, max_bytes=1024)


def test_source_stream_rejects_confirmation_after_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"source": b"retained"},
    )
    helper = client.containers.create(
        "fixture", name="own-fixture", labels=_labels("workspace-source-read"),
        volumes={"workspace-vol": {"bind": "/volume", "mode": "ro"}},
    )
    helper.start()
    clock = [0.0]
    monkeypatch.setattr(docker_py_cell_backend.time, "monotonic", lambda: clock[0])
    original = client.api.exec_inspect

    def inspect(execution_id: str) -> Any:
        clock[0] = 61.0
        return original(execution_id)

    monkeypatch.setattr(client.api, "exec_inspect", inspect)
    with pytest.raises(CellResourceError, match="confirmation timed out"):
        _backend(client)._stream_workspace_source_archive(
            helper, ["tar", "-C", "/volume", "-cf", "-", "."],
        )
    assert len(client.api.executions) == 1 and client.api.streams[0].closed


async def test_cancel_source_read_retires_helper_then_drains_thread_without_replay() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol", _labels("workspace"), files={"source": b"retained"},
    )
    started, retired = threading.Event(), threading.Event()
    attempts = []

    class BlockingBackend(DockerPyCellBackend):
        def _stream_workspace_source_archive(self, container: Any, command: list[str]) -> bytes:
            attempts.append(container.id)
            started.set()
            assert retired.wait(5), "own helper was not retired on cancellation"
            return _archive({"source": b"retained"}, root=".")

        async def _remove_container_object(self, container: Any) -> None:
            await super()._remove_container_object(container)
            retired.set()

    backend = BlockingBackend("unused", "backup", client_factory=lambda _: client)
    task = asyncio.create_task(backend.read_workspace_source_files("workspace-vol"))
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert retired.is_set() and len(attempts) == 1 and not client.containers.items
    assert client.volumes.items["workspace-vol"].files == {"source": b"retained"}


@pytest.mark.skipif(os.environ.get("YLEUM_TEST_LOCAL_DOCKER") != "1",
                    reason="explicit disposable local Docker fixture only")
async def test_workspace_source_archive_real_docker_binary_stream() -> None:
    """Real exec framing, binary source, exact exit proof and disposable cleanup."""
    image = os.environ.get("YLEUM_TEST_SOURCE_ARCHIVE_IMAGE", "alpine:3.20")
    client = docker.DockerClient(base_url="unix:///var/run/docker.sock")
    client.images.get(image)  # Existing fixture image only; never pull/install.
    name = "source-archive-fixture-" + uuid4().hex
    labels = {**_labels("workspace"), "test.disposable": name}
    volume = client.volumes.create(name=name, labels=labels)
    seed = None
    observed: list[dict[str, Any]] = []
    helpers: list[dict[str, Any]] = []

    class ObservedBackend(DockerPyCellBackend):
        async def _start_helper_container(self, **kwargs: Any) -> Any:
            container = await super()._start_helper_container(**kwargs)
            if kwargs["labels"]["omnia.resource_kind"] == "workspace-source-read":
                container.reload()
                helpers.append(container.attrs)
            return container

        def _stream_workspace_source_archive(self, container: Any, command: list[str]) -> bytes:
            api = self._client_obj().api
            original = api.exec_inspect

            def inspect(execution_id: str) -> Any:
                status = original(execution_id)
                observed.append(status)
                return status

            api.exec_inspect = inspect
            try:
                return super()._stream_workspace_source_archive(container, command)
            except Exception as exc:
                # Only this disposable fixture's synthetic source is inspected.
                # Preserve exact command outputs before the helper finally retires.
                container.reload()
                probes = []
                for probe in (
                    ["sh", "-eu", "-c", "tar -C /volume -cf /tmp/archive-probe.tar src; "
                     "stat -c '%s %F %a' /tmp/archive-probe.tar; "
                     "ls -ld /tmp /tmp/archive-probe.tar /volume /volume/src"],
                    ["tar", "-C", "/volume", "-cf", "-", "src"],
                ):
                    try:
                        result = container.exec_run(probe, demux=True)
                        stdout, stderr = result.output
                        probes.append({"command": probe, "exit_code": result.exit_code,
                                       "stdout_hex": (stdout or b"")[:32768].hex(),
                                       "stderr_hex": (stderr or b"")[:4096].hex(),
                                       "stdout_bytes": len(stdout or b"")})
                    except Exception as probe_error:
                        probes.append({"command": probe, "error": repr(probe_error)})
                diagnostics = {"api_version": api._version, "daemon_version": client.version(),
                               "image": container.attrs.get("Image"),
                               "mounts": container.attrs.get("Mounts"),
                               "host_config": container.attrs.get("HostConfig"),
                               "exec_statuses": observed, "probes": probes}
                raise AssertionError(json.dumps(diagnostics, sort_keys=True)) from exc
            finally:
                api.exec_inspect = original

    backend = ObservedBackend("unix:///var/run/docker.sock", image)
    try:
        seed = await backend._start_helper_container(
            name=name + "-seed", labels=backend._helper_labels(labels, "archive-test-seed"),
            volumes={name: {"bind": "/volume", "mode": "rw"}},
        )
        result = seed.exec_run([
            "sh", "-eu", "-c",
            "mkdir -p /volume/src /volume/.next /volume/node_modules; "
            "printf 'same source' > /volume/src/page.tsx; "
            "printf '\\000\\377\\200binary\\n' > /volume/src/data.bin; "
            "printf cache > /volume/.next/cache; printf vendor > /volume/node_modules/pkg; "
            "printf private > /volume/.env",
        ])
        assert result.exit_code == 0
        await backend._remove_container_object(seed)
        seed = None
        assert await backend.read_workspace_source_files(name) == {
            "src/page.tsx": b"same source", "src/data.bin": b"\x00\xff\x80binary\n",
        }
        assert len(observed) == 1
        assert observed[0]["Running"] is False
        assert type(observed[0]["ExitCode"]) is int and observed[0]["ExitCode"] == 0
        assert observed[0]["ID"]
        assert len(helpers) == 1
        assert helpers[0]["HostConfig"]["ReadonlyRootfs"] is True
        assert helpers[0]["HostConfig"]["NetworkMode"] == "none"
        assert helpers[0]["HostConfig"]["CapDrop"] == ["ALL"]
        assert all(mount["RW"] is False for mount in helpers[0]["Mounts"]
                   if mount["Type"] == "volume")
        assert client.containers.list(all=True, filters={"label": "test.disposable=" + name}) == []
    finally:
        if seed is not None:
            await backend._remove_container_object(seed)
        volume.remove()
        client.close()


@pytest.mark.asyncio
async def test_promote_volume_directory_fails_closed_when_final_exists() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol",
        _labels("workspace"),
        files={
            "accepted/proof.txt": b"keep",
            "stage/proof.txt": b"new",
        },
    )
    backend = _backend(client)

    with pytest.raises(CellResourceError, match="final exists"):
        await backend.promote_volume_directory("workspace-vol", "stage", "accepted")

    assert client.containers.items == {}
    assert client.volumes.items["workspace-vol"].files == {
        "accepted/proof.txt": b"keep",
        "stage/proof.txt": b"new",
    }


@pytest.mark.asyncio
async def test_postgres_dump_restore_and_smoke_use_exec_and_archives() -> None:
    client = _FakeClient()
    client.volumes.items["pg-vol"] = _FakeVolume("pg-vol", _labels("postgres"))
    backend = _backend(client)
    await backend.create_container(
        DockerContainerSpec(
            name="omnia-cell-test-postgres",
            image="postgres@sha256:" + "1" * 64,
            labels=_labels("postgres"),
            user="postgres",
            cap_add=[],
            cap_drop=["ALL"],
            read_only=True,
            privileged=False,
            security_opt=["no-new-privileges:true"],
            ports={},
            env={},
            volumes=("pg-vol",),
            mounts=(),
            network_names=("omnia-cell-test-internal",),
            helper=False,
            pids_limit=128,
            memory_limit_bytes=512 * 1024 * 1024,
            cpu_quota=1.5,
        )
    )

    dump = await backend.postgres_dump("omnia-cell-test-postgres", "secret")
    # Восстановление в проде идёт НЕ в саму базу, а в обслуживающий контейнер,
    # который cell_checkpoint создаёт с записываемым корнем именно ради файла
    # дампа (у самой базы корень неизменяемый, и Docker отвечает 400
    # "container rootfs is marked read-only"). Повторяем эту форму.
    helper_name = "omnia-cell-test-postgres-maintenance"
    await backend.create_container(_maintenance_spec(helper_name))
    await backend.start_container(helper_name)
    await backend.postgres_restore(helper_name, b"restore-bytes", "secret")
    smoke = await backend.postgres_smoke_query(helper_name, "secret")
    container = client.containers.items[helper_name]
    database = client.containers.items["omnia-cell-test-postgres"]

    def _first(program: str) -> dict[str, Any]:
        # По имени программы, а не по номеру: снятие дампа с остановленной базы
        # добавляет перед ним пробу готовности, и жёсткие номера от неё поедут.
        return next(item for item in container.exec_calls if item["command"][0] == program)

    def _first_on_database(program: str) -> dict[str, Any]:
        return next(item for item in database.exec_calls if item["command"][0] == program)

    assert dump == b"pg-dump-bytes"
    assert smoke is True
    assert _first_on_database("pg_dump")["command"] == [
        "pg_dump",
        "-Fc",
        "-U",
        "postgres",
        "-d",
        "postgres",
    ]
    assert _first_on_database("pg_dump")["environment"] == {"PGPASSWORD": "secret"}
    assert container.put_archive_calls[0][0] == "/"
    uploaded = _extract(container.put_archive_calls[0][1])
    assert uploaded["project-cell.dump"] == b"restore-bytes"
    assert _first("pg_restore")["command"][:5] == [
        "pg_restore",
        "--clean",
        "--if-exists",
        "-U",
        "postgres",
    ]
    assert _first("pg_restore")["command"][-1] == "/project-cell.dump"
    assert _first("pg_restore")["environment"] == {"PGPASSWORD": "secret"}
    assert _first("psql")["command"] == [
        "psql",
        "-U",
        "postgres",
        "-d",
        "postgres",
        "-tAc",
        "select 1",
    ]
    assert _first("psql")["environment"] == {"PGPASSWORD": "secret"}


@pytest.mark.asyncio
async def test_run_workspace_command_uses_cell_mounts_and_networks() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    client.volumes.items["agent-home-vol"] = _FakeVolume("agent-home-vol", _labels("agent-home"))
    internal = _FakeNetwork(
        "omnia-cell-test-internal",
        _labels("internal-network"),
        internal=True,
    )
    internal.event_log = client.events
    egress = _FakeNetwork(
        "omnia-cell-test-egress",
        _labels("egress-network"),
        internal=False,
    )
    egress.event_log = client.events
    client.networks.items["omnia-cell-test-internal"] = internal
    client.networks.items["omnia-cell-test-egress"] = egress
    backend = _backend(client)

    result = await backend.run_workspace_command(
        workspace_volume_name="workspace-vol",
        agent_home_volume_name="agent-home-vol",
        labels=_labels("workspace"),
        image="omnia-template-max-miniapp-nextjs:dev",
        command="pnpm typecheck",
        internal_network_name="omnia-cell-test-internal",
        egress_network_name="omnia-cell-test-egress",
        environment={"DATABASE_URL": "postgresql://postgres:secret@pg:5432/postgres"},
        timeout_seconds=180,
    )

    create_call = client.containers.create_calls[0]
    kwargs = create_call["kwargs"]

    assert result.exit_code == 0
    assert result.output == ""
    assert kwargs["network"] == "omnia-cell-test-internal"
    assert kwargs["read_only"] is False
    assert kwargs["user"] == "0:0"
    assert kwargs["mem_limit"] == 1024 * 1024 * 1024
    assert kwargs["memswap_limit"] == kwargs["mem_limit"]
    assert kwargs["cpu_period"] == 100_000
    assert kwargs["cpu_quota"] == 50_000
    assert kwargs["environment"]["OMNIA_CELL_CMD"] == "pnpm typecheck"
    assert kwargs["volumes"] == {
        "workspace-vol": {"bind": "/workspace-src", "mode": "rw"},
        "agent-home-vol": {"bind": "/root", "mode": "rw"},
    }
    assert client.events == [
        "connect:workspace-vol-agent-exec",
        "start:workspace-vol-agent-exec",
    ]
    assert client.networks.items["omnia-cell-test-egress"].connections == [
        "workspace-vol-agent-exec"
    ]
    assert client.containers.items == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("elapsed", [250, 300])
async def test_workspace_shell_only_uses_time_left_after_admission(monkeypatch, elapsed):
    from yleum_orchestrator.services import generation_reader_inventory as readers

    client = _FakeClient()
    for name, kind in [("workspace-vol", "workspace"), ("agent-home-vol", "agent-home")]:
        client.volumes.items[name] = _FakeVolume(name, _labels(kind))
    for name in ("internal", "egress"):
        client.networks.items[name] = _FakeNetwork(
            name, _labels(name + "-network"), internal=name == "internal",
        )
    waits = []
    original_wait = _FakeContainer.wait

    def wait(container, timeout):
        waits.append(timeout)
        return original_wait(container, timeout)

    monkeypatch.setattr(_FakeContainer, "wait", wait)
    now = 0
    monkeypatch.setattr(readers, "monotonic", lambda: now)
    with readers.command_reader_dispatch_wait(
        None, remaining=lambda seconds: seconds, deadline=300,
    ):
        now = elapsed
        result = await _backend(client).run_workspace_command(
            workspace_volume_name="workspace-vol", agent_home_volume_name="agent-home-vol",
            labels=_labels("workspace"), image="omnia-template-max-miniapp-nextjs:dev",
            command="true", internal_network_name="internal", egress_network_name="egress",
            environment={}, timeout_seconds=300,
        )

    starts = [event for event in client.events if event.startswith("start:")]
    assert result.start_timed_out is (elapsed == 300)
    if elapsed == 250:
        assert result.exit_code == 0 and not result.timed_out
        assert starts == ["start:workspace-vol-agent-exec"]
        assert waits == [50]
    else:
        assert result.exit_code == 124 and result.timed_out
        assert starts == waits == []
    assert client.containers.items == {}


@pytest.mark.asyncio
async def test_run_workspace_command_preserves_nonzero_exit_status() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume("workspace-vol", _labels("workspace"))
    client.volumes.items["agent-home-vol"] = _FakeVolume("agent-home-vol", _labels("agent-home"))
    client.networks.items["omnia-cell-test-internal"] = _FakeNetwork(
        "omnia-cell-test-internal",
        _labels("internal-network"),
        internal=True,
    )
    client.networks.items["omnia-cell-test-egress"] = _FakeNetwork(
        "omnia-cell-test-egress",
        _labels("egress-network"),
        internal=False,
    )
    backend = _backend(client)

    result = await backend.run_workspace_command(
        workspace_volume_name="workspace-vol",
        agent_home_volume_name="agent-home-vol",
        labels=_labels("workspace"),
        image="omnia-template-max-miniapp-nextjs:dev",
        command="exit 7",
        internal_network_name="omnia-cell-test-internal",
        egress_network_name="omnia-cell-test-egress",
        environment={},
        timeout_seconds=180,
    )

    create_call = client.containers.create_calls[0]
    assert result.exit_code == 7
    assert 'sh -lc "$OMNIA_CELL_CMD" || status=$?' in create_call["command"][3]


@pytest.mark.asyncio
async def test_run_workspace_command_preserves_git_and_drops_secret_sync_files() -> None:
    client = _FakeClient()
    client.volumes.items["workspace-vol"] = _FakeVolume(
        "workspace-vol",
        _labels("workspace"),
        files={
            ".git/HEAD": b"ref: refs/heads/main\n",
            ".env": b"host-secret",
            "app.txt": b"before",
            "stale.txt": b"old",
        },
    )
    client.volumes.items["agent-home-vol"] = _FakeVolume("agent-home-vol", _labels("agent-home"))
    client.networks.items["omnia-cell-test-internal"] = _FakeNetwork(
        "omnia-cell-test-internal",
        _labels("internal-network"),
        internal=True,
    )
    client.networks.items["omnia-cell-test-egress"] = _FakeNetwork(
        "omnia-cell-test-egress",
        _labels("egress-network"),
        internal=False,
    )
    backend = _backend(client)

    await backend.run_workspace_command(
        workspace_volume_name="workspace-vol",
        agent_home_volume_name="agent-home-vol",
        labels=_labels("workspace"),
        image="omnia-template-max-miniapp-nextjs:dev",
        command="simulate-sync",
        internal_network_name="omnia-cell-test-internal",
        egress_network_name="omnia-cell-test-egress",
        environment={},
        timeout_seconds=180,
    )

    assert client.volumes.items["workspace-vol"].files == {
        ".git/HEAD": b"ref: refs/heads/main\n",
        ".env": b"host-secret",
        "app.txt": b"after",
    }


async def test_maintenance_postgres_allows_only_namespace_loopback_bootstrap():
    client = _FakeClient()
    client.volumes.items["pg-vol"] = _FakeVolume("pg-vol", _labels("postgres"))
    await _backend(client).create_container(_maintenance_spec("owned-maintenance"))
    created = client.containers.create_calls[0]
    assert created["command"] == ["postgres", "-c", "listen_addresses=127.0.0.1"]
    assert created["kwargs"]["network"] == "none"
    assert created["kwargs"]["ports"] == {}
    assert created["kwargs"]["cap_drop"] == ["ALL"]

@pytest.mark.parametrize("case", ["seal", "workspace", "foreign", "manifest", "partial", "extra"])
async def test_large_files_only_for_private_checkpoint_seal(case):
    client = _FakeClient()
    labels = _labels("checkpoints")
    name = "omnia-cell-00000000000000000000000000000001-checkpoints"
    stage = f"final.tmp-{uuid4()}"
    files = {f"{stage}/{leaf}": b"small" for leaf in (
        "manifest.json", "workspace.tar", "agent-home.tar", "postgres.dump", "machine.json",
    )}
    large = "manifest.json" if case == "manifest" else "workspace.tar"
    files[f"{stage}/{large}"] = b"x" * (2 * 1024 * 1024 + 1)
    if case == "workspace":
        labels = _labels("workspace")
    if case == "foreign":
        labels["omnia.workspace_id"] = str(uuid4())
    if case == "partial":
        files.pop(f"{stage}/manifest.json")
    if case == "extra":
        files[f"{stage}/extra"] = b"other"
    client.volumes.items[name] = _FakeVolume(name, labels, files={})
    backend = _backend(client)
    backend.write_helper_image = "guard@sha256:" + "1" * 64
    if case != "seal":
        with pytest.raises(CellResourceError, match="payload exceeds budget"):
            await backend.write_volume_files(name, files)
        assert not client.containers.items
        return
    seen = []
    def capture(self, container, archive, checkpoint_files):
        seen.append(set(checkpoint_files))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DockerPyCellBackend, "_guarded_source_write", capture)
        await backend.write_volume_files(name, files)
    assert seen == [set(files) - {f"{stage}/manifest.json"}]
    assert not client.containers.items
