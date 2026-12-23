"""Bind the platform dump to native repositories and the exact Studio database."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path, PurePosixPath
from types import ModuleType
from uuid import NAMESPACE_URL, UUID, uuid5

BASE = Path("/opt/yleum-max-studio")
COLLECTOR = "aae2f2d41176530416303a0e479384c73f0a586c24054e9802b569d6b0012ecd"


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def projects(dump):
    """Use pg_dump's own snapshot. No second, potentially divergent live census."""
    native, mirrors = set(), {}
    found = False
    with gzip.open(dump, "rb") as stream:
        for line in stream:
            if not line.startswith(b"COPY public.projects ("):
                continue
            require(
                not found and line.endswith(b") FROM stdin;\n"),
                "invalid projects header",
            )
            found = True
            fields = (
                line[len(b"COPY public.projects (") : -len(b") FROM stdin;\n")]
                .decode()
                .split(", ")
            )
            require(
                {"id", "slug", "owner_id", "source", "template", "current_snapshot_id"}
                <= set(fields),
                "unknown project schema",
            )
            for row in stream:
                if row == b"\\.\n":
                    break
                values = dict(
                    zip(fields, row.rstrip(b"\n").decode().split("\t"), strict=True)
                )
                pid = UUID(values["id"])
                if values["source"] not in ("studio", "studio_archived"):
                    native.add(str(pid))
                    continue
                key = values["slug"].removeprefix("studio-")
                require(
                    re.fullmatch(r"[a-f0-9]{16}", key)
                    and values["slug"] == "studio-" + key,
                    "invalid Studio slug",
                )
                expected = (
                    "73747564"
                    + uuid5(NAMESPACE_URL, "https://studio.dev.yleum.ru/a/" + key).hex[
                        8:
                    ]
                )
                require(
                    pid.hex == expected
                    and key not in mirrors
                    and values["template"] == "max_miniapp"
                    and values["current_snapshot_id"] == r"\N",
                    "invalid Studio index",
                )
                mirrors[key] = UUID(values["owner_id"]).hex
            else:
                raise RuntimeError("incomplete projects dump")
    require(found, "missing projects dump")
    return native, mirrors


def collect(directory):
    """Reuse the reviewed online snapshot under the same lock as Studio rollout."""
    import fcntl

    require(
        BASE.resolve() == BASE
        and BASE.stat().st_uid == 0
        and not BASE.stat().st_mode & 0o077,
        "unsafe Studio root",
    )
    with (
        (BASE / "rollout.lock").open("a") as lock,
        tempfile.TemporaryDirectory(dir=directory) as tmp,
    ):
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        release = os.readlink(BASE / "current")
        require(
            re.fullmatch(r"release-[0-9a-f]{12}", release), "invalid Studio release"
        )
        script = BASE / release / "MAX Studio Web/ops/backup.py"
        require(script.resolve() == script, "unexpected Studio collector")
        source = script.read_bytes()
        require(
            hashlib.sha256(source).hexdigest() == COLLECTOR,
            "unreviewed Studio collector",
        )
        module = ModuleType("studio_snapshot")
        exec(compile(source, str(script), "exec"), module.__dict__)
        stage = Path(tmp)
        manifest = module.package(stage, release)
        require(os.readlink(BASE / "current") == release, "Studio changed")
        (stage / "manifest.json").write_text(json.dumps(manifest), "utf8")
        with tarfile.open(directory / "studio.tgz", "x:gz") as archive:
            archive.add(stage, arcname="studio")


def verify_studio(directory, mirrors):
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        scratch = Path(tmp) / "copy.sqlite3"
        hashes = {}
        manifest = None
        with tarfile.open(directory / "studio.tgz", "r:gz") as archive:
            for entry in archive:
                path = PurePosixPath(entry.name)
                require(
                    path.parts
                    and path.parts[0] == "studio"
                    and ".." not in path.parts
                    and (entry.isfile() or entry.isdir()),
                    "invalid Studio path",
                )
                if entry.isdir():
                    continue
                name = str(path.relative_to("studio"))
                require(name not in hashes, "duplicate Studio file")
                with archive.extractfile(entry) as src:
                    if name == "manifest.json":
                        require(manifest is None, "duplicate Studio manifest")
                        manifest = json.load(src)
                        continue
                    digest = hashlib.sha256()
                    with (
                        scratch.open("xb")
                        if name == "data/studio.sqlite3"
                        else open(os.devnull, "wb")
                    ) as dst:
                        while block := src.read(1024 * 1024):
                            digest.update(block)
                            dst.write(block)
                    hashes[name] = digest.hexdigest()
        require(
            manifest
            and manifest["files"] == hashes
            and {"source.tar", "config/studio.env", "data/studio.sqlite3"}
            <= hashes.keys(),
            "incomplete Studio snapshot",
        )
        with closing(
            sqlite3.connect(scratch.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            require(
                db.execute("pragma integrity_check").fetchall() == [("ok",)]
                and not db.execute("pragma foreign_key_check").fetchone(),
                "invalid Studio database",
            )
            stored = dict(
                db.execute(
                    "select a.id,b.owner from apps a join yleum_bindings b on a.owner=b.uid"
                )
            )
            require(
                all(stored.get(k) == v for k, v in mirrors.items()),
                "Studio project or owner missing",
            )
            require(
                db.execute("select count(*) from apps").fetchone()[0]
                == manifest["counts"]["apps"],
                "Studio count mismatch",
            )


def verify(directory, dump):
    native, mirrors = projects(dump)
    native_count = len(native)
    verify_studio(directory, mirrors)
    with tarfile.open(directory / "minio-data.tgz", "r:gz") as archive:
        for member in archive:
            match = re.fullmatch(
                r"\./projects/repos/([a-f0-9-]{36})\.tar\.gz/xl\.meta", member.name
            )
            if match and member.isfile() and member.size > 0:
                native.discard(match[1])
    require(not native, "missing native project repository")
    return native_count


if __name__ == "__main__":
    os.umask(0o077)
    action, root, sql = sys.argv[1:]
    directory = Path(root).resolve(strict=True)
    if action == "collect":
        collect(directory)
    elif action != "verify":
        raise ValueError("invalid action")
    print(verify(directory, Path(sql)))
