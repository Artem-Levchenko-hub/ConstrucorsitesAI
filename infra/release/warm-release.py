"""Temporary HTTP capacity during a fenced full production Compose replacement."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID, uuid4

REPO = Path("/opt/omnia")
STACK = REPO / "apps/llm-gateway/deploy/full"
ROOT = Path("/run/yleum-warm")
VHOST = Path("/etc/nginx/sites-available/yleum.ru")
LABEL = "ru.yleum.http-window"
PORTS = {"api": (8200, 8211, 8000), "web": (3100, 3111, 3000)}
COMPOSE = [
    "docker",
    "compose",
    "-f",
    "docker-compose.yml",
    "-f",
    "docker-compose.hostdb.yml",
]


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args, timeout=15):
    result = subprocess.run(
        args, cwd=STACK, capture_output=True, timeout=timeout, text=True
    )
    require(result.returncode == 0, f"{args[0]} {args[1]} exited {result.returncode}")
    return result.stdout.strip()


def route(service):
    usual, warm, _ = PORTS[service]
    var = "$yleum_" + service + "_port"
    return (
        f"set {var} {usual};\n"
        f"        if (-f {ROOT}/active) {{ set {var} {warm}; }}\n"
        f"        proxy_pass         http://127.0.0.1:{var};"
    )


def render(source):
    for service, count in (("web", 1), ("api", 2)):
        original = f"proxy_pass         http://127.0.0.1:{PORTS[service][0]};"
        require(source.count(original) == count, "unexpected upstream layout")
        source = source.replace(original, route(service))
    return source


def verify_fence(target, nonce):
    require(str(UUID(nonce)) == nonce, "invalid owner")
    owner = {"version": 1, "release_sha": target, "owner_nonce": nonce}
    for base in ("/run", "/var/lib"):
        marker = Path(base) / "yleum-generation-readers/rollout-inhibit.json"
        require(json.loads(marker.read_bytes()) == owner, "reader fence changed")
    drain = json.loads(
        Path("/var/lib/yleum/generation-ingress-drain/active.json").read_bytes()
    )
    source = VHOST.read_bytes()
    require(
        drain["release_sha"] == target
        and drain["blocked_sha"] == hashlib.sha256(source).hexdigest(),
        "ingress fence changed",
    )
    for service, count in (("web", 1), ("api", 2)):
        require(source.count(route(service).encode()) == count, "warm routing missing")
    require((REPO / ".deploy.lock").exists(), "no active deployment")


def probe(service, warm, path=None):
    if not path:
        path = "/api/health" if service == "api" else "/web-health"
    conn = http.client.HTTPConnection("127.0.0.1", PORTS[service][int(warm)], timeout=7)
    try:
        conn.request(
            "GET", path, headers={"Host": "yleum.ru", "X-Forwarded-Proto": "https"}
        )
        response = conn.getresponse()
        if response.status != 200:
            return None
        raw = response.read(65536)
        if path == "/":
            return b"<html" in raw
        obj = json.loads(raw)
        if obj["status"] in ("healthy", "ok"):
            return obj["release_sha"]
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None
    finally:
        conn.close()
    return None


def ready(target, warm):
    return (
        all(probe(s, warm) == target for s in PORTS) and probe("web", warm, "/") is True
    )


def until(predicate, seconds, reason):
    end = time.monotonic() + seconds
    while not predicate():
        require(time.monotonic() < end, reason)
        time.sleep(0.2)


def container_name(service, token):
    return f"yleum-http-{service}-{token}"


def owned(service, token):
    name = container_name(service, token)
    ids = command("docker", "ps", "-aq", "--no-trunc", "--filter", f"name=^/{name}$")
    if not ids:
        return None
    require(re.fullmatch("[a-f0-9]{64}", ids), "ambiguous container")
    (row,) = json.loads(command("docker", "inspect", ids))
    labels = row["Config"]["Labels"]
    require(
        row["Name"] == "/" + name
        and row["Id"] == ids
        and labels.get(LABEL) == token
        and labels.get("com.docker.compose.project") == "full"
        and labels.get("com.docker.compose.service") == service
        and labels.get("com.docker.compose.oneoff", "").lower() == "true",
        "unexpected Compose identity",
    )
    return row


def launch(service, target, token):
    _, port, internal = PORTS[service]
    args = [
        *COMPOSE,
        "run",
        "--rm",
        "-d",
        "-T",
        "--no-deps",
        "--pull",
        "never",
        "--name",
        container_name(service, token),
        "--label",
        f"{LABEL}={token}",
        "-p",
        f"127.0.0.1:{port}:{internal}",
    ]
    if service == "web":
        args += [
            "-e",
            "INTERNAL_API_URL=http://" + container_name("api", token) + ":8000",
            "web",
        ]
    else:
        # No Alembic, no recovery reader, dispatch, or reconciliation loops.
        # The regular API is the only service running its full lifespan.
        args += [
            "api",
            "/app/.venv/bin/uvicorn",
            "yleum_api.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--lifespan",
            "off",
        ]
    command(*args, timeout=40)
    row = owned(service, token)
    image = f"omnia-{service}:{target}"
    require(
        row
        and row["Config"]["Image"] == image
        and row["State"]["Running"]
        and row["Image"]
        == command("docker", "image", "inspect", "--format={{.Id}}", image)
        and row["HostConfig"]["AutoRemove"]
        and row["NetworkSettings"]["Ports"][str(internal) + "/tcp"]
        == [{"HostIp": "127.0.0.1", "HostPort": str(port)}],
        "unexpected temporary service",
    )
    aliases = row["NetworkSettings"]["Networks"]["full_yleum-prod"]["Aliases"] or []
    require(service not in aliases, "shadowing permanent service DNS")
    return row["Id"]


def retire(service, token):
    row = owned(service, token)
    if row:
        command("docker", "stop", "-t", "35", row["Id"], timeout=45)
        until(
            lambda: owned(service, token) is None, 10, "temporary service not retired"
        )


def notify():
    dest = os.environ["NOTIFY_SOCKET"]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(b"READY=1", "\0" + dest[1:] if dest.startswith("@") else dest)


def supervise(target, nonce):
    require(
        os.environ["RUNTIME_DIRECTORY"] == str(ROOT)
        and ROOT.resolve() == ROOT
        and not any(ROOT.iterdir()),
        "unexpected runtime directory",
    )
    verify_fence(target, nonce)
    before = probe("api", False)
    require(before and re.fullmatch("[0-9a-f]{40}", before), "unknown API revision")
    require(
        command("git", "-C", REPO, "rev-parse", "HEAD") == target
        and not command(
            "git",
            "-C",
            REPO,
            "diff",
            "--name-only",
            before,
            target,
            "--",
            "apps/api/migrations",
            "apps/api/alembic.ini",
        ),
        "schema change",
    )
    token = uuid4().hex
    start = time.monotonic()
    switched = False
    active = ROOT / "active"
    (ROOT / "owner").write_text(json.dumps([target, nonce, token]))
    try:
        for service in PORTS:
            launch(service, target, token)
        until(lambda: ready(target, True), 60, "temporary pair not ready")
        verify_fence(target, nonce)
        active.touch(exist_ok=False)
        time.sleep(1)
        require(ready(target, True), "lost standby before cutover")
        print("warm pair ready", target, round(time.monotonic() - start, 2), flush=True)
        notify()
        switched = True
        until(
            lambda: (ROOT / "swapped").is_file(), 480, "Compose replacement timed out"
        )
        until(lambda: ready(target, False), 75, "permanent pair not ready")
        verify_fence(target, nonce)
    except Exception:
        if switched:
            # If the script lost contact, don't withdraw working HTTP capacity
            # while the replacement is still down. No success receipt on timeout.
            print("handover interrupted, waiting for permanent upstreams", flush=True)
            while not ready(target, False):
                if (
                    probe("api", False) == before
                    and probe("web", False)
                    and probe("web", False, "/")
                ):
                    break
                time.sleep(3)
        raise
    finally:
        if active.exists():
            active.unlink()
            time.sleep(1)
        try:
            retire("web", token)
        finally:
            retire("api", token)
    print("warm pair retired", target, round(time.monotonic() - start, 2), flush=True)
    (ROOT / "complete").touch(exist_ok=False)


def check(target, nonce):
    verify_fence(target, nonce)
    owner, identity, token = json.loads((ROOT / "owner").read_bytes())
    require(
        (owner, identity) == (target, nonce) and (ROOT / "active").is_file(),
        "wrong window",
    )
    until(lambda: ready(target, True), 20, "lost temporary pair")
    return token


def finish(target, nonce):
    token = check(target, nonce)
    (ROOT / "swapped").touch(exist_ok=False)
    until(lambda: (ROOT / "complete").is_file(), 180, "missing handover receipt")
    require(
        not (ROOT / "active").exists()
        and all(owned(s, token) is None for s in PORTS)
        and ready(target, False),
        "cutover incomplete",
    )


if __name__ == "__main__":
    action, release, owner_nonce = sys.argv[1:]
    require(re.fullmatch("[0-9a-f]{40}", release), "invalid release")
    {"serve": supervise, "finish": finish, "check": check}[action](release, owner_nonce)
