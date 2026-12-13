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
from urllib.parse import urlsplit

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
    service_user = command("systemctl", "show", "yleum-orchestrator", "-p", "User", "--value")
    if not service_user or command("id", "-un") != service_user or os.getuid() == 0:
        raise SystemExit("Expected the production controller service account")
    key_file = ROOT / "controller.key"
    key = key_file.read_text().strip()
    if key_file.stat().st_mode & 0o077 or not re.fullmatch("[0-9a-f]{64}", key):
        raise SystemExit("Check controller key")
    # Reuse host-local runtime images, cluster access and the existing ingress
    # writer. The second environment overrides *all* state and owner endpoints.
    base = Path("/opt/omnia/apps/orchestrator/.env")
    matches = re.findall(r"(?m)^ARTIFACT_BASE_URL=(.*)$", base.read_text())
    if len(matches) != 1:
        raise SystemExit("Missing private artifact origin")
    current = urlsplit(matches[0].strip().strip("\"'"))
    bind = ipaddress.ip_address(current.hostname)
    local_addresses = {
        entry["local"] for row in json.loads(command("ip", "-json", "-4", "addr"))
        for entry in row["addr_info"]
    }
    if (str(bind) not in local_addresses or not bind.is_private or bind.is_loopback
            or current.port != 8003 or current.scheme != "http"):
        raise SystemExit("Expected the host's private control address")
    data = ROOT / "controller"
    for directory in ("state", "projects", "secrets"):
        (data / directory).mkdir(mode=0o700, parents=True, exist_ok=True)
    config = ROOT / "controller.env"
    pending = ROOT / "controller.env.next"
    pending.write_text(f"""PRIMARY_CELL_STATE_PATH=/opt/omnia-runtime/state/project-cells.json
CELL_STATE_PATH={data}/state/project-cells.json
PROJECTS_ROOT={data}/projects
SECRETS_ROOT={data}/secrets
DEPLOY_STATE_PATH={data}/state/deploy-runs.json
WORKSPACE_ORIGIN={ORIGIN}
WORKSPACE_LEGACY_ORIGINS=
OMNIA_PLATFORM_API_URL={ORIGIN}
INTERNAL_TOKEN={key}
CELL_DRAFT_PORT_RANGE_MIN=6200
CELL_DRAFT_PORT_RANGE_MAX=6399
ARTIFACT_BASE_URL=http://{bind}:{PORT}
ORCHESTRATOR_WAKE_TARGET={bind}:{PORT}
OMNIA_RELEASE_SHA={revision}
YLEUM_RELEASE_SHA={revision}
SENTRY_DSN=
""")
    pending.chmod(0o600)
    pending.replace(config)
    unit = ROOT / SERVICE
    unit.write_text(f"""[Unit]
Description=MAX demo Project Cells
After=network-online.target docker.service
Wants=network-online.target
[Service]
Type=simple
User={service_user}
WorkingDirectory={app}
EnvironmentFile={base}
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
