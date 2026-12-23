"""Queue nginx admission checks for the short, single-writer Compose replacement."""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

TARGETS = {"api": (8200, "/api/health"), "web": (3100, "/web-health")}
VHOST = Path("/etc/nginx/sites-available/yleum.ru")


def runtime(service):
    return Path("/run") / ("yleum-cutover-" + service)


def location(service):
    base = runtime(service)
    return f"""    location = /_yleum_wait_{service} {{
        internal;
        access_log off;
        if (!-f {base}/hold) {{ return 204; }}
        proxy_pass_request_headers off;
        proxy_pass_request_body off;
        proxy_set_header Content-Length "";
        proxy_set_header Host localhost;
        proxy_set_header Connection close;
        proxy_read_timeout 100s;
        proxy_pass http://unix:{base}/wait.sock:/admit;
    }}
"""


def render(source):
    """Add gates only to the three platform locations, preserving the generation fence."""
    if "_yleum_wait_" in source:
        raise ValueError("gate already present")
    anchor = "    location / {"
    for path, service in (("/", "web"), ("/api/", "api"), ("/p/", "api")):
        line = f"    location {path} {{"
        if source.count(line) != 1:
            raise ValueError("unexpected platform locations")
        source = source.replace(
            line,
            line
            + f"\n        auth_request /_yleum_wait_{service};\n        proxy_next_upstream off;",
        )
    return source.replace(anchor, location("web") + location("api") + anchor)


def verify_config():
    source = VHOST.read_text()
    for service, count in (("web", 1), ("api", 2)):
        if (
            location(service) not in source
            or source.count(
                f"auth_request /_yleum_wait_{service};\n        proxy_next_upstream off;"
            )
            != count
        ):
            raise RuntimeError(
                "install and reload the platform admission locations first"
            )


def revision(service):
    port, path = TARGETS[service]
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        conn.request(
            "GET", path, headers={"Host": "yleum.ru", "X-Forwarded-Proto": "https"}
        )
        response = conn.getresponse()
        if response.status == 200:
            return json.loads(response.read(65536)).get("release_sha")
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return None


def container(service):
    result = subprocess.run(
        ["docker", "inspect", "--format={{.Id}}", "yleum-prod-" + service],
        stdout=subprocess.PIPE,
        timeout=3,
        text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def notify():
    dest = os.environ["NOTIFY_SOCKET"]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(b"READY=1", "\0" + dest[1:] if dest.startswith("@") else dest)


async def serve(service, target, root):
    import grp

    ready = asyncio.Event()
    count = 0

    async def admit(reader, writer):
        nonlocal count
        try:
            await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 4)
            count += 1
            await ready.wait()
            writer.write(
                b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
            )
            await writer.drain()
        except (
            OSError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            TimeoutError,
        ):
            pass
        finally:
            writer.close()

    old = await asyncio.to_thread(revision, service)
    # A same-SHA retry may still force a new API container.
    previous = await asyncio.to_thread(container, service) if old == target else None
    if old == target and not previous:
        raise RuntimeError("ambiguous starting container")
    path = root / "wait.sock"
    hold = root / "hold"
    server = await asyncio.start_unix_server(admit, path=path, limit=4096, backlog=512)
    async with server:
        os.chown(path, -1, grp.getgrnam("www-data").gr_gid)
        path.chmod(0o660)
        hold.touch(exist_ok=False)
        start = time.monotonic()
        try:
            # Let requests already admitted reach the old server before Compose stops it.
            await asyncio.sleep(0.6)
            notify()
            while time.monotonic() - start < 85:
                if await asyncio.to_thread(revision, service) == target:
                    if previous is None:
                        break
                    current = await asyncio.to_thread(container, service)
                    if current and (
                        current != previous
                        or (service == "web" and (root / "compose-done").exists())
                    ):
                        break
                await asyncio.sleep(0.2)
            else:
                raise RuntimeError("target did not become ready in time")
        finally:
            hold.unlink(missing_ok=True)
            ready.set()
            await asyncio.sleep(0.5)
            print(
                json.dumps(
                    {
                        "component": service,
                        "held": count,
                        "seconds": round(time.monotonic() - start, 3),
                    }
                )
            )


if __name__ == "__main__":
    verify_config()
    if sys.argv[1:] != ["check"]:
        service, target = sys.argv[1:]
        if service not in TARGETS or not re.fullmatch("[0-9a-f]{40}", target):
            raise ValueError("invalid scope")
        root = runtime(service)
        if str(root) != os.environ["RUNTIME_DIRECTORY"] or root.resolve() != root:
            raise ValueError("invalid runtime directory")
        asyncio.run(serve(service, target, root))
