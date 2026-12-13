"""Run on the standalone demo host from the exact production release archive."""
import argparse
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import urllib.request
import uuid


ROOT = Path("/opt/yleum-max-demo")
FULL = "apps/llm-gateway/deploy/full"
BRIDGE = "172.31.208.1"
ORIGIN = "https://demo.fitnesss.online"
OPENCODE = "68a16c6e3c1ee6d1872bfdc8d5f42aeedfed863cfff3fc4a69e895678d9e025b"
COMPOSE = ["docker", "compose", "--env-file", "/dev/null", "-p", "yleum-max-demo",
           "-f", "docker-compose.yml", "-f", "docker-compose.max-demo.yml"]


def local_secrets():
    path = ROOT / "private.json"
    if not path.exists():
        values = {key: secrets.token_hex(32) for key in (
            "POSTGRES_PASSWORD", "MINIO_ROOT_PASSWORD", "JWT_SECRET", "NEXTAUTH_SECRET",
            "GENERATION_RESPONSE_SIGNING_SECRET", "GENERATION_RESPONSE_CAPACITY_SIGNING_SECRET",
            "RUNNER_AUTH_SECRET",
        )}
        values["SECRETS_ENCRYPTION_KEY"] = base64.urlsafe_b64encode(os.urandom(32)).decode()
        values["GENERATION_RESPONSE_STORAGE_EPOCH"] = str(uuid.uuid4())
        with path.open("x") as out:
            json.dump(values, out)
    if path.stat().st_mode & 0o077:
        raise SystemExit("Check permissions on private.json")
    return json.loads(path.read_text())


def environment(revision, fixture):
    path = ROOT / "server-settings.json"
    if path.stat().st_mode & 0o077:
        raise SystemExit("Check permissions on server-settings.json")
    platform = json.loads(path.read_text())["platform"]
    if not isinstance(platform, dict) or not all(isinstance(v, str) for v in platform.values()):
        raise SystemExit("Expected string environment values in server-settings.json platform")
    env = {k: os.environ[k] for k in ("HOME", "USER", "PATH") if k in os.environ}
    env.update(local_secrets())
    for key in """
        USE_CELL_RESOURCE_PROFILE_V2
        MAX_BEHAVIOR_BROWSER_EXECUTABLE MAX_BEHAVIOR_BROWSER_SHA256 MAX_BEHAVIOR_ADAPTER_REGISTRY
        MAX_BEHAVIOR_VENDOR_ASSET_REGISTRY MAX_GENERATION_DEADLINE_SECONDS USE_GENERATION_EVENT_REPLAY
        GENERATION_RESPONSE_STORAGE_BUDGET_BYTES GENERATION_RESPONSE_CAPACITY_MIN_FREE_BYTES
        LEGAL_OPERATOR_INN LEGAL_OPERATOR_NAME LEGAL_OPERATOR_ADDRESS LEGAL_DOCUMENT_VERSION
        LEGAL_SUPPORT_EMAIL SMTP_HOST SMTP_PORT SMTP_USER SMTP_PASSWORD SMTP_FROM SMTP_STARTTLS
        PHONE_VERIFICATION_ENABLED SMS_PROVIDER GREENSMS_TOKEN GREENSMS_SENDER SMS_GLOBAL_DAILY_LIMIT
        SMS_IP_DAILY_LIMIT SMS_PHONE_DAILY_LIMIT SMS_USER_DAILY_LIMIT INITIAL_WALLET_BALANCE_RUB
        PROMPT_RATE_LIMIT PROMPT_IP_RATE_LIMIT AUTH_RATE_LIMIT AUTH_ACCOUNT_RATE_LIMIT
        AUTH_IP_RATE_LIMIT EMAIL_RATE_LIMIT MAX_DEMO_VERIFIED_CHECKPOINT
    """.split():
        if platform.get(key):
            env[key] = platform[key]
    if fixture:
        env.update(LLMGW_BASE_URL="http://demo-fixture:8099/v1", LLMGW_API_KEY="fixture")
    else:
        for key in ("LLMGW_API_KEY", "LLMGW_BASE_URL", "LLMGW_ORGANIZATION_ID"):
            if platform.get(key):
                env[key] = platform[key]
        if platform.get("AITUNNEL_TEXT_FALLBACK_ENABLED", "").lower() in ("1", "true"):
            if not platform.get("AITUNNEL_TEXT_API_KEY", "").strip():
                raise SystemExit("Missing AI Tunnel text credential")
            env["AITUNNEL_TEXT_FALLBACK_ENABLED"] = "true"
            for key in ("AITUNNEL_TEXT_API_KEY", "AITUNNEL_TEXT_ORGANIZATION_ID"):
                if platform.get(key):
                    env[key] = platform[key]
    if not env.get("LLMGW_API_KEY"):
        raise SystemExit("Missing model gateway")
    if not (int(env["GENERATION_RESPONSE_STORAGE_BUDGET_BYTES"]) > 0
            and int(env["GENERATION_RESPONSE_CAPACITY_MIN_FREE_BYTES"]) >= 0):
        raise SystemExit("Invalid storage capacity")
    token = ROOT / "controller.key"
    if token.stat().st_mode & 0o077 or not re.fullmatch("[0-9a-f]{64}", token.read_text().strip()):
        raise SystemExit("Check controller key")
    env["ORCHESTRATOR_INTERNAL_TOKEN"] = token.read_text().strip()
    env.update(
        ORCHESTRATOR_URL=f"http://{BRIDGE}:8013", DEFAULT_ORCHESTRATOR="core",
        PROJECT_CELL_PREVIEW_HOST_SUFFIX="preview.demo.fitnesss.online",
        GATE_PREVIEW_RESOLVER_RULES=f"MAP *.preview.demo.fitnesss.online {BRIDGE}",
        USE_CELL_RESOURCE_PROFILE_V2="true",
        OMNIA_RELEASE_SHA=revision, API_IMAGE="yleum-demo-api:" + revision,
        WEB_IMAGE="yleum-demo-web:" + revision, PUBLIC_ORIGIN=ORIGIN, WEB_BASE_URL=ORIGIN,
        INTEGRATION_OAUTH_CALLBACK_BASE_URL=ORIGIN + "/api/integrations/oauth",
        MINIO_PUBLIC_URL=ORIGIN + "/minio", MINIO_ROOT_USER="demostorage",
        GENERATION_RESPONSE_S3_ACCESS_KEY="demostorage",
        GENERATION_RESPONSE_S3_SECRET_KEY=env["MINIO_ROOT_PASSWORD"],
        GENERATION_PROVIDER_ATTEMPTS_ENABLED="true", GENERATION_RESPONSE_RETENTION_ENABLED="true",
        GENERATION_RESPONSE_CLEANUP_ENABLED="true", ALLOW_STUB_TOPUP="false",
    )
    return env


def validate(rendered, revision):
    for name, service in rendered["services"].items():
        if not service["container_name"].startswith("yleum-demo-"):
            raise SystemExit("Container name overlap")
        if list(service["networks"]) != ["yleum-prod"]:
            raise SystemExit("Unexpected network")
        for rule in service.get("ports", []):
            if rule.get("host_ip") != "127.0.0.1" or str(rule["published"]) not in {
                "3107", "8207", "9017",
            }:
                raise SystemExit("Unexpected port")
        if name in {"api", "generation-worker", "gateway", "worker", "web"}:
            env = service["environment"]
            if not service["image"].endswith(":" + revision) or env["MAX_DEMO_OPENCODE"] != "1":
                raise SystemExit("Image or configuration mismatch")
            if name != "web" and "@postgres:5432/" not in env["DATABASE_URL"]:
                raise SystemExit("Shared database")
        if name != "gateway" and service.get("environment", {}).get("AITUNNEL_TEXT_API_KEY"):
            raise SystemExit("Unexpected text provider credential outside gateway")
    network = rendered["networks"]["yleum-prod"]
    if (network["name"] != "yleum-max-demo_yleum-prod"
            or network["ipam"]["config"][0]["gateway"] != BRIDGE
            or network["driver_opts"]["com.docker.network.bridge.name"] != "br-yleum-demo"):
        raise SystemExit("Unexpected demo bridge")
    for volume in rendered["volumes"].values():
        if not volume["name"].startswith("yleum-max-demo_"):
            raise SystemExit("Shared volume")


QUOTA = """
from minio.credentials.providers import StaticProvider
from minio.minioadmin import MinioAdmin
from yleum_api.core.config import get_settings
from yleum_api.services.generation.response_capacity import _admin_capacity

s = get_settings()
admin = MinioAdmin(endpoint=s.minio_endpoint, secure=s.minio_secure,
                   credentials=StaticProvider(s.minio_access_key, s.minio_secret_key.get_secret_value()))
admin.bucket_quota_set(s.generation_response_s3_bucket, s.generation_response_storage_budget_bytes)
info = _admin_capacity()
if (info["quota_bytes"] != s.generation_response_storage_budget_bytes
        or info["free_bytes"] < s.generation_response_capacity_min_free_bytes):
    raise SystemExit("Generation response capacity unavailable")
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("revision")
    parser.add_argument("--fixture", action="store_true", help="Local fake provider only")
    parser.add_argument("--reuse-api-from", help="Trusted demo release with identical API build inputs")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    lock = (ROOT / "deploy.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not re.fullmatch("[0-9a-f]{40}", args.revision):
        raise SystemExit("Full SHA required")
    release = ROOT / "releases" / args.revision
    if Path(__file__).resolve() != release / "infra/release/deploy-max-demo.py":
        raise SystemExit("Run the archived release script")
    with (ROOT / "vendor/opencode-2.5.1").open("rb") as binary:
        if hashlib.file_digest(binary, "sha256").hexdigest() != OPENCODE:
            raise SystemExit("OpenCode binary mismatch")
    env = environment(args.revision, args.fixture)

    def compose(*argv, capture=False):
        return subprocess.run(
            [*COMPOSE, *argv], cwd=release / FULL, env=env, check=True,
            stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None,
        ).stdout

    validate(json.loads(compose("config", "--format", "json", capture=True)), args.revision)
    print("Validated dedicated production compose", args.revision, flush=True)
    if args.reuse_api_from:
        if not re.fullmatch("[0-9a-f]{40}", args.reuse_api_from):
            raise SystemExit("Use a full demo revision for the cached API image")
        source = ROOT / "releases" / args.reuse_api_from
        for directory in ("apps/api", "apps/orchestrator/templates"):
            subprocess.run(["diff", "-qr", "--no-dereference", source / directory, release / directory],
                           stdout=subprocess.DEVNULL, check=True)
        image = "yleum-demo-api:" + args.reuse_api_from
        subprocess.run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL, check=True)
    if args.check:
        return
    if args.reuse_api_from:
        subprocess.run(["docker", "image", "tag", image, env["API_IMAGE"]], check=True)
        compose("build", "gateway", "web")
    else:
        compose("build", "api", "gateway", "web")
    compose("up", "-d", "--wait", "postgres", "redis", "minio")
    compose("run", "--rm", "--no-deps", "--entrypoint", "/bin/sh", "minio-init", "-ec",
            'mc alias set m http://minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD"; '
            'mc mb --ignore-existing m/generation-responses-private; '
            'mc anonymous set none m/generation-responses-private', capture=True)
    # Gateway response reservation requires a hard quota *before* the first
    # signed attempt. Validate the exact byte count via the same API probe.
    compose("run", "--rm", "--no-deps", "--entrypoint", "/app/.venv/bin/python",
            "api", "-c", QUOTA, capture=True)
    media_map = compose("run", "--rm", "--no-deps", "--entrypoint", "/app/.venv/bin/python",
                        "api", "-c", "from yleum_api.core.minio import public_media_read_boundary_map;"
                        "print(public_media_read_boundary_map())", capture=True)
    if b"$yleum_public_media_readable" not in media_map:
        raise SystemExit("Missing media read boundary")
    (ROOT / "media-map.conf").write_bytes(media_map)
    subprocess.run(["python3", str(release / "infra/release/max-demo-controller.py"),
                    args.revision], cwd=release / "apps/orchestrator", check=True)
    compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "240", "api")
    with urllib.request.urlopen("http://127.0.0.1:8207/health", timeout=10) as resp:
        if json.load(resp)["release_sha"] != args.revision:
            raise SystemExit("Wrong demo release")
    if args.fixture:
        compose("run", "--rm", "--no-deps", "--entrypoint", "curl", "api",
                "-fsS", "--max-time", "5", "http://demo-fixture:8099/health", capture=True)
    compose("up", "-d", "--no-build", "--no-deps", "gateway", "generation-worker", "worker", "web")
    for _ in range(45):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8207/api/health", timeout=10) as resp:
                api = json.load(resp)
            with urllib.request.urlopen("http://127.0.0.1:3107/web-health", timeout=5) as resp:
                web = json.load(resp)
            if all(sha == args.revision for sha in (
                api["release_sha"], web["release_sha"], api["dependencies"]["worker_release_sha"],
                api["dependencies"]["generation_worker_release_sha"],
                api["dependencies"]["orchestrator_release_sha"],
            )):
                compose("run", "--rm", "--no-deps", "--entrypoint", "curl", "api",
                        "-fsS", "--max-time", "10", "http://gateway:8001/health", capture=True)
                break
        except (OSError, subprocess.CalledProcessError):
            pass
        time.sleep(2)
    else:
        raise SystemExit("Demo runtime or revision not ready")
    print("Demo release ready", args.revision, "fixture" if args.fixture else "llmgw")


if __name__ == "__main__":
    main()
