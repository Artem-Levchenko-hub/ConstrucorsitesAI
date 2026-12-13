"""Install one private production Project Cell controller. Run as the service user."""
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request
import socket
from uuid import UUID

ROOT = Path("/opt/yleum-max-demo")
ORIGIN = "https://demo.fitnesss.online"
SERVICE = "yleum-demo-orchestrator.service"
PORT = 8013


def command(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE).strip()


def install(revision):
    if not re.fullmatch("[a-f0-9]{40}", revision):
        raise SystemExit("Full release SHA required")
    release = ROOT / "releases" / revision
    if Path(__file__).resolve() != release / "infra/release/max-demo-controller.py":
        raise SystemExit("Use the release archive")
    app = release / "apps/orchestrator"
    if not os.path.samefile(app, Path.cwd()):
        raise SystemExit("Run from the release orchestrator directory")
    service_user = command("id", "-un")
    if os.getuid() == 0 or not re.fullmatch("[a-z_][a-z0-9_-]*", service_user):
        raise SystemExit("Expected the unprivileged demo service account")
    key_file = ROOT / "controller.key"
    key = key_file.read_text().strip()
    if key_file.stat().st_mode & 0o077 or not re.fullmatch("[0-9a-f]{64}", key):
        raise SystemExit("Check controller key")
    bind = "172.31.208.1"
    addresses = {
        item["local"] for row in json.loads(command("ip", "-json", "-4", "addr"))
        for item in row["addr_info"]
    }
    if bind not in addresses:
        raise SystemExit("Missing dedicated Compose bridge")
    # A server behind NAT does not necessarily have its public IP on an interface.
    addresses.update(socket.gethostbyname_ex("demo.fitnesss.online")[2])
    denied = sorted(str(ip) + "/32" for ip in map(ipaddress.ip_address, addresses) if ip.is_global)
    if not denied:
        raise SystemExit("Expected a public demo DNS address")
    settings = ROOT / "server-settings.json"
    if settings.stat().st_mode & 0o077:
        raise SystemExit("Check settings permissions")
    config_data = json.loads(settings.read_text())
    images = config_data["images"]
    location = config_data.get("geolocation_project_id")
    permission = f"MAX_DEMO_GEOLOCATION_PROJECT_ID={UUID(location)}" if location else ""
    required = {"CELL_MACHINE_BASE_IMAGE", "CELL_MACHINE_GUARD_IMAGE", "CELL_POSTGRES_IMAGE",
                "CELL_REDIS_IMAGE", "CELL_BACKUP_IMAGE", "CELL_PUBLIC_CORE_IMAGE", "CELL_PREVIEW_CORE_IMAGE"}
    if set(images) != required:
        raise SystemExit("Incomplete pinned cell images")
    for image in images.values():
        if not re.fullmatch(r"(?:[a-z0-9./_-]+@)?sha256:[0-9a-f]{64}", image):
            raise SystemExit("Expected immutable image")
        command("docker", "image", "inspect", "--format", "{{.Id}}", image)
    pins = "\n".join(f"{k}={v}" for k, v in sorted(images.items()))
    data = ROOT / "controller"
    for directory in ("state", "projects", "secrets", "sites", "cli", "certs"):
        (data / directory).mkdir(mode=0o700, parents=True, exist_ok=True)
    config = ROOT / "controller.env"
    pending = ROOT / "controller.env.next"
    pending.write_text(f"""ENV=prod
DATABASE_URL=postgresql://localhost/unused
WORKSPACE_PROVIDER=docker_owner_canary
DOCKER_OWNER_CANARY_ENABLED=true
CELL_MACHINE_ENABLED=true
CELL_PROFILE_VERSION=docker-owner-cell-resources-v2
CELL_HOST_MEMORY_RESERVE_BYTES=2147483648
CELL_ADMISSION_MEMORY_BYTES=2415919104
CELL_NETWORK_POOL=10.214.0.0/16
CELL_MACHINE_DENIED_CIDRS='{json.dumps(denied)}'
{pins}
DOCKER_HOST=unix:///var/run/docker.sock
DOCKER_CLI_CONFIG_DIR={data}/cli
CELL_STATE_PATH={data}/state/project-cells.json
PROJECTS_ROOT={data}/projects
SECRETS_ROOT={data}/secrets
DEPLOY_STATE_PATH={data}/state/deploy-runs.json
NGINX_SITES_DIR={data}/sites
ACME_WEBROOT=/var/www/yleum-demo-acme
ACME_CERTS_DIR={data}/certs
OMNIA_WILDCARD_CERT_ROOT=/etc/letsencrypt/live
WORKSPACE_ORIGIN={ORIGIN}
WORKSPACE_LEGACY_ORIGINS=
OMNIA_PLATFORM_API_URL={ORIGIN}
INSPECTOR_ASSET_TARGET=127.0.0.1:8207/api/kit/omnia-inspector.js
RUNTIME_HOST_SUFFIX=preview.demo.fitnesss.online
{permission}
PUBLICATION_BACKEND=docker
INTERNAL_TOKEN={key}
CELL_DRAFT_PORT_RANGE_MIN=6200
CELL_DRAFT_PORT_RANGE_MAX=6399
ARTIFACT_BASE_URL=http://{bind}:{PORT}
ORCHESTRATOR_WAKE_TARGET={bind}:{PORT}
OMNIA_RELEASE_SHA={revision}
YLEUM_RELEASE_SHA={revision}
""")
    pending.chmod(0o600)
    pending.replace(config)
    command(str(Path.home() / ".local/bin/uv"), "sync", "--frozen", "--no-dev", "--python", "3.14")
    unit = ROOT / SERVICE
    unit.write_text(f"""[Unit]
Description=MAX demo Project Cells
After=network-online.target docker.service
Requires=docker.service
StartLimitIntervalSec=0
Wants=network-online.target
[Service]
Type=simple
User={service_user}
WorkingDirectory={app}
EnvironmentFile={config}
ExecStart={app}/.venv/bin/uvicorn yleum_orchestrator.main:create_cell_app --factory --host {bind} --port {PORT} --workers 1 --no-access-log
Restart=on-failure
RestartSec=5
TimeoutStopSec=90
[Install]
WantedBy=multi-user.target
""")
    command("sudo", "-n", "install", "-m", "644", str(unit), "/etc/systemd/system/" + SERVICE)
    command("sudo", "-n", "systemctl", "daemon-reload")
    command("sudo", "-n", "systemctl", "enable", SERVICE)
    command("sudo", "-n", "systemctl", "restart", SERVICE)
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"http://{bind}:{PORT}/health", timeout=3) as response:
                if json.load(response).get("release_sha") == revision:
                    print("Demo controller ready", revision)
                    return
        except OSError:
            pass
        time.sleep(1)
    raise SystemExit("Demo controller not ready")


if __name__ == "__main__":
    os.umask(0o077)
    install(sys.argv[1])
