#!/usr/bin/env python3
"""Owned, reversible nginx admission barrier for the canonical production vhost."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from uuid import UUID

VHOST = Path("/etc/nginx/sites-available/yleum.ru")
MAP = Path("/etc/nginx/conf.d/yleum-generation-drain.conf")
STATE = Path("/var/lib/yleum/generation-ingress-drain")
MARKER = b"# yleum-owned-generation-ingress-drain-v1"
MAP_BODY = b"""map "$request_method:$uri" $yleum_generation_drain {
    default 0;
    ~^POST:/api/projects/[^/]+/generation/cancel$ 0;
    ~^POST:/api/projects/[^/]+/restorations/[^/]+/cancel$ 0;
    ~^PUT:/api/projects/[0-9a-f-]+/max/config$ 2;
    ~^PATCH:/api/projects/[0-9a-f-]+/max/content$ 2;
    ~^PATCH:/api/projects/[0-9a-f-]+/max/config/url-attached$ 0;
    ~^POST:/api/projects/[0-9a-f-]+/max/content-image$ 0;
    ~^(POST|PUT|PATCH|DELETE):/api/projects(/|$) 1;
}
"""
RULE = (
    b"\n        " + MARKER + b"\n"
    # These directives must be in location scope, not inside nginx's rewrite if.
    # Empty types prevents URI extensions from overriding the JSON error MIME;
    # upstream responses still supply their own Content-Type normally.
    b"        types { }\n"
    b"        default_type application/json;\n"
    # Keep the original URL and method in the browser. During maintenance
    # these two writes may only reach handlers that commit metadata, never
    # the normal paths that can write application sources or call a runtime.
    b"        if ($yleum_generation_drain = 2) {\n"
    b"            rewrite ^(/api/projects/[0-9a-f-]+/max)/(config|content)$ $1/release-$2 break;\n"
    b"        }\n"
    b"        if ($yleum_generation_drain) {\n"
    b'            return 503 \'{"error":{"code":"generation_draining",'
    b'"message":"Generation admission is temporarily paused"}}\';\n'
    b"        }\n"
)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def render_vhost(source: bytes) -> bytes:
    if MARKER in source:
        raise RuntimeError("unowned ingress marker already exists")
    matches = list(re.finditer(rb"\blocation\s+/api/\s*\{", source))
    if len(matches) != 1:
        raise RuntimeError("expected exactly one canonical /api/ location")
    position = matches[0].end()
    return source[:position] + RULE + source[position:]


def write_atomic(path: Path, content: bytes, mode: int = 0o600) -> None:
    fd, name = tempfile.mkstemp(prefix=".yleum-drain-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
        if hasattr(os, "O_DIRECTORY"):
            parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent)
            finally:
                os.close(parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def command(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True, timeout=30)


def is_drain_response(response: urllib.error.HTTPError) -> bool:
    if response.code != 503:
        return False
    content_types = response.headers.get_all("Content-Type", [])
    if (
        len(content_types) != 1
        or content_types[0].split(";", 1)[0].strip().lower() != "application/json"
    ):
        return False
    try:
        raw = response.read(8193)
        body = json.loads(raw) if len(raw) <= 8192 else None
    except (ValueError, UnicodeDecodeError):
        return False
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, dict) and error.get("code") == "generation_draining"


def probe() -> None:
    # Unauthenticated impossible-project request cannot create paid work even
    # if the barrier is absent. Require the code and MIME consumed by the web UI.
    request = urllib.request.Request(
        "https://yleum.ru/api/projects/00000000-0000-0000-0000-000000000000/prompt",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=15):
                pass
        except urllib.error.HTTPError as exc:
            try:
                if is_drain_response(exc):
                    return
                retry = exc.code == 401 and attempt < 4
            finally:
                exc.close()
            if retry:
                time.sleep(1)
                continue
        raise RuntimeError("live ingress admission barrier was not confirmed")


def owned(release: str) -> dict[str, object]:
    data = json.loads((STATE / "active.json").read_text())
    if data["release_sha"] != release:
        raise RuntimeError("ingress drain belongs to another release")
    if digest(VHOST.read_bytes()) != data["blocked_sha"] or MAP.read_bytes() != MAP_BODY:
        raise RuntimeError("ingress configuration changed; preserve it and reconcile explicitly")
    return data


def parked_source_record(release: str) -> tuple[str | None, str | None]:
    path = STATE / (release + ".parked-source.json")
    selected = scope_digest = None
    if path.is_symlink():
        raise RuntimeError("parked source scope path is a symbolic link")
    if path.exists():
        value = json.loads(path.read_bytes())
        if (
            type(value) is not dict
            or set(value) not in ({"release_sha", "run_id"}, {"release_sha", "run_id", "expired_provider_sha256"})
            or value["release_sha"] != release
            or type(value["run_id"]) is not str or str(UUID(value["run_id"])) != value["run_id"]
        ):
            raise RuntimeError("parked source scope is corrupt")
        selected = value["run_id"]
        scope_digest = value.get("expired_provider_sha256")
        if "expired_provider_sha256" in value and (
            type(scope_digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", scope_digest)
        ):
            raise RuntimeError("expired provider scope is corrupt")
    if (STATE / "active.json").exists():
        active = owned(release)
        if (active.get("parked_source_run"), active.get("expired_provider_sha256")) != (selected, scope_digest):
            raise RuntimeError("parked source scope conflicts with the ingress barrier")
    return selected, scope_digest


def parked_source_scope(release: str) -> str | None:
    return parked_source_record(release)[0]


def begin(release: str, parked_source_run: str | None = None, scope_digest: str | None = None) -> None:
    STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved = parked_source_record(release)
    requested = (parked_source_run, scope_digest)
    if (saved[0] is not None or (STATE / "active.json").exists()) and saved != requested:
        raise RuntimeError("ingress drain has another parked source scope")
    if (STATE / "active.json").exists():
        probe()
        return
    if MAP.exists():
        raise RuntimeError("refusing to overwrite an existing ingress map")
    source = VHOST.read_bytes()
    blocked = render_vhost(source)
    mode = stat.S_IMODE(VHOST.stat().st_mode)
    backup = STATE / (release + ".original.conf")
    if backup.exists() and backup.read_bytes() != source:
        raise RuntimeError("existing backup differs; do not overwrite it")
    if parked_source_run is not None and saved[0] is None:
        scope = {"release_sha": release, "run_id": parked_source_run}
        if scope_digest is not None:
            scope["expired_provider_sha256"] = scope_digest
        write_atomic(STATE / (release + ".parked-source.json"), json.dumps(scope).encode())
    write_atomic(backup, source)
    write_atomic(MAP, MAP_BODY, 0o644)
    write_atomic(VHOST, blocked, mode)
    try:
        command("nginx", "-t")
    except Exception:
        write_atomic(VHOST, source, mode)
        MAP.unlink()
        raise
    data = {
        "release_sha": release,
        "original_sha": digest(source),
        "blocked_sha": digest(blocked),
        "mode": mode,
    }
    if parked_source_run is not None:
        data["parked_source_run"] = parked_source_run
    if scope_digest is not None:
        data["expired_provider_sha256"] = scope_digest
    write_atomic(STATE / "active.json", json.dumps(data, sort_keys=True).encode())
    # From here onward errors retain the owned state and barrier. No EXIT cleanup.
    command("systemctl", "reload", "nginx")
    probe()


def expired_ending_path(release: str) -> Path:
    return STATE / (release + ".expired-provider-ending.json")


def expired_ending_nonce(release: str, scope_digest: str | None) -> str | None:
    path = expired_ending_path(release)
    if path.is_symlink():
        raise RuntimeError("expired-provider end marker is a symbolic link")
    if not path.exists():
        return None
    data = json.loads(path.read_bytes())
    if (
        scope_digest is None or type(data) is not dict
        or set(data) != {"release_sha", "scope_sha256", "owner_nonce"}
        or data["release_sha"] != release or data["scope_sha256"] != scope_digest
        or type(data["owner_nonce"]) is not str
        or str(UUID(data["owner_nonce"])) != data["owner_nonce"]
    ):
        raise RuntimeError("expired-provider end marker is corrupt")
    return data["owner_nonce"]


def mark_expired_ending(release: str, run_id: str, scope_digest: str, nonce: str) -> None:
    owned(release)
    if parked_source_record(release) != (run_id, scope_digest):
        raise RuntimeError("expired-provider end requires its original scope")
    saved = expired_ending_nonce(release, scope_digest)
    if saved is not None and saved != nonce:
        raise RuntimeError("expired-provider end belongs to another reader capture")
    if saved is None:
        write_atomic(expired_ending_path(release), json.dumps({
            "release_sha": release, "scope_sha256": scope_digest, "owner_nonce": nonce,
        }).encode())


def end(release: str) -> None:
    data = owned(release)
    source = (STATE / (release + ".original.conf")).read_bytes()
    if digest(source) != data["original_sha"]:
        raise RuntimeError("saved ingress configuration checksum changed")
    blocked = VHOST.read_bytes()
    mode = int(data["mode"])
    write_atomic(VHOST, source, mode)
    MAP.unlink()
    try:
        command("nginx", "-t")
        command("systemctl", "reload", "nginx")
    except Exception:
        write_atomic(MAP, MAP_BODY, 0o644)
        write_atomic(VHOST, blocked, mode)
        # The old running nginx may still have the barrier. Retain durable state.
        raise
    (STATE / "active.json").unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("begin", "check", "end", "parked-source-scope", "clear-parked-source",
                           "mark-expired-ending"),
    )
    parser.add_argument("release_sha")
    parser.add_argument("parked_source_run", nargs="?")
    parser.add_argument("expired_provider_sha256", nargs="?")
    parser.add_argument("owner_nonce", nargs="?")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.release_sha):
        parser.error("full release SHA required")
    selected = args.parked_source_run
    if selected is not None and (
        args.action not in {"begin", "clear-parked-source", "mark-expired-ending"} or str(UUID(selected)) != selected
    ):
        parser.error("expected a canonical parked source UUID")
    scope_digest = args.expired_provider_sha256
    if scope_digest is not None and (selected is None or not re.fullmatch(r"[0-9a-f]{64}", scope_digest)):
        parser.error("expected the expired provider scope digest for the selected run")
    if args.action == "mark-expired-ending":
        if (selected is None or scope_digest is None or args.owner_nonce is None
                or str(UUID(args.owner_nonce)) != args.owner_nonce or UUID(args.owner_nonce).int == 0):
            parser.error("expected exact expired provider scope and reader capture")
        mark_expired_ending(args.release_sha, selected, scope_digest, args.owner_nonce)
    elif args.owner_nonce is not None:
        parser.error("unexpected reader capture")
    elif args.action == "begin":
        begin(args.release_sha, selected, scope_digest)
    elif args.action == "end":
        end(args.release_sha)
    elif args.action == "parked-source-scope":
        saved_run, saved_digest = parked_source_record(args.release_sha)
        scope_status = {"parked_source_run": saved_run, "ingress_active": (STATE / "active.json").exists()}
        if saved_digest is not None:
            scope_status["expired_provider_sha256"] = saved_digest
            nonce = expired_ending_nonce(args.release_sha, saved_digest)
            if nonce is not None:
                scope_status["expired_provider_ending_nonce"] = nonce
        print(json.dumps(scope_status))
        raise SystemExit(0)
    elif args.action == "clear-parked-source":
        if (STATE / "active.json").exists() or selected is None:
            raise RuntimeError("parked source scope can only clear after ingress ends")
        if parked_source_record(args.release_sha) != (selected, scope_digest):
            raise RuntimeError("parked source scope cannot clear for a different run")
        if expired_ending_nonce(args.release_sha, scope_digest) is not None:
            expired_ending_path(args.release_sha).unlink()
        (STATE / (args.release_sha + ".parked-source.json")).unlink()
    else:
        owned(args.release_sha)
        probe()
    print(json.dumps({"action": args.action, "release_sha": args.release_sha, "ok": True}))
