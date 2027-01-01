"""Kubernetes placement for published MAX apps (Phase 3, stage A).

`CellPublicationService` still seals a release exactly as for Docker: an image id
(code in `/workspace`, no runtime configuration baked in), the machine manifest
(services, routes, mounts), warm volume artifacts, the schema digest and the public
URL. This module turns such a release into objects in the *runtime* cluster — one
namespace per project holding the app machine, the trusted boundary, the managed
MAX core with its own Postgres and Redis, the project Postgres seeded from the warm
artifact, default-deny NetworkPolicies and an Ingress whose TLS comes either from
a per-host cert-manager Certificate or from the edge wildcard Traefik serves by
default (`PublicationSpec.tls_mode`, see infra/max-k3s/edge).

Design (docs/plans/2026-09-23-k8s-publication-stage-a.md):

* the placement is a pure function of a `PublicationSpec` → `build_objects()` returns
  plain Kubernetes dicts, so shapes are unit-tested without a cluster;
* the cluster is reached only through the tiny `KubernetesApi` protocol (server-side
  apply, delete, rollout wait, exec, API-server proxy GET) — tests use a fake;
* artifacts never go through the registry: the seeding init containers fetch them
  from the orchestrator over WireGuard with a single-use, expiring capability URL;
* images reach the cluster through the private registry (`docker tag` + `push`).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import quote
from uuid import UUID

import structlog
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from yleum_orchestrator.core.errors import OrchestratorError
from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.services.app_business_config import (
    APP_CONFIG_DIRECTORY,
    APP_CONFIG_PATH,
    app_config_envelope,
    config_digest,
)
from yleum_orchestrator.services.k8s_config_observer import observe_in_subprocess
from yleum_orchestrator.services.owner_management_identity import owner_management_environment
from yleum_orchestrator.services.project_database_credentials import ProjectDatabaseCredentials
from yleum_orchestrator.services.project_database_roles import (
    PROJECT_RUNTIME_ROLE,
    bootstrap_project_roles_sql,
    project_role_hba,
)
from yleum_orchestrator.services.publication_http_diagnostics import (
    capture_boundary_http_failure,
    copy_http_failure,
)
from yleum_orchestrator.services.restoration_database import TRUSTED_ADMIN_PGOPTIONS

log = structlog.get_logger(__name__)

FIELD_MANAGER = "omnia-orchestrator"
PROJECT_POSTGRES_DATA = "/var/lib/postgresql/data"
BOUNDARY_PORT = 3000
CORE_PORT = 3000
_PUBLIC_CORE_COMMAND = ("node", "server.js")
# Alpine postgres images run the server as uid 70; the seed init container restores
# the warm data directory as root and hands it over before postgres starts.
_POSTGRES_UID = 70
# cert-manager's HTTP-01 solver pods listen here.
ACME_SOLVER_PORT = 8089
# Official redis image: its entrypoint switches to this user via gosu when started as
# root, which needs capabilities the pod drops; starting as the user skips that.
_REDIS_UID = 999
# Scheduling shares for a small published app, independent of burst CPU limits.
# Include init containers: Kubernetes reserves their peak for the pod's lifetime.
_CPU_REQUEST_MILLICORES = {
    "app": 200,
    "core": 50,
    "postgres": 25,
    "redis": 10,
    "relay": 10,
    "boundary": 30,
    "bootstrap": 25,
    "seed": 25,
}


class PublicationPlacementError(OrchestratorError):
    def __init__(self, message: str, *, status_code: int = 503) -> None:
        super().__init__(code="container_failure", message=message, status_code=status_code)


# --------------------------------------------------------------------------- spec


@dataclass(frozen=True)
class SeedVolume:
    """One volume of the app machine and, optionally, the warm artifact that
    fills it before the app starts.

    * durable (business data: project Postgres, declared data mounts) — one PVC per
      project, seeded once and never re-seeded while data is present;
    * not durable (workspace, home, package stores) — one PVC per release, seeded
      when the release first starts, kept across pod restarts, pruned after the
      next release is live.
    `artifact_url=None` mounts an existing volume without seeding.
    """

    mount_path: str
    artifact_url: str | None
    durable: bool
    size_bytes: int


@dataclass(frozen=True)
class PublicationSpec:
    project_id: UUID
    owner_id: UUID
    release_id: str
    epoch: int
    slug: str
    public_host: str
    manifest: MachineManifest
    app_image: str  # registry reference the cluster can pull
    core_image: str
    guard_image: str
    postgres_image: str
    redis_image: str
    boundary_secret: str
    boundary_server_source: str
    runtime_env: dict[str, str]
    business_config: dict[str, Any]
    project_postgres_password: str
    core_postgres_password: str
    core_runtime_password: str
    project_credentials: ProjectDatabaseCredentials
    business_config_version: int = 1
    seed_volumes: tuple[SeedVolume, ...] = ()
    app_env: dict[str, str] = field(default_factory=dict)
    app_cpu_cores: float = 0.5
    app_memory_bytes: int = 1024**3
    core_memory_bytes: int = 768 * 1024**2
    project_postgres_storage: str = "5Gi"
    core_postgres_storage: str = "2Gi"
    project_data_storage: str = "10Gi"  # declared data mounts (uploads etc.), one claim each
    ingress_class: str = "traefik"
    cluster_issuer: str = "letsencrypt-prod"
    # RuntimeClass for user-code pods (app, boundary, core); "" = node default.
    runtime_class: str = ""
    # "cert-manager": the Ingress asks for its own Certificate (HTTP-01 per host);
    # "wildcard": no Certificate — Traefik terminates TLS with the edge wildcard
    # installed as its default certificate (Secret `wildcard_secret` in
    # `wildcard_secret_namespace` behind TLSStore `default`), so a fresh host has
    # TLS the moment the Ingress exists. `publish` refuses wildcard mode while
    # that Secret is absent rather than serving Traefik's self-signed default.
    tls_mode: Literal["cert-manager", "wildcard"] = "cert-manager"
    wildcard_secret: str = "wildcard-yleum"
    wildcard_secret_namespace: str = "kube-system"
    # Where seeding init containers fetch archives from (the orchestrator over
    # WireGuard); the only egress the app and project-postgres pods get besides DNS.
    artifact_source_cidr: str = "10.10.0.1/32"
    artifact_port: int = 8003

    @property
    def namespace(self) -> str:
        return f"app-{self.project_id}"

    @property
    def public_origin(self) -> str:
        return f"https://{self.public_host}"


# ------------------------------------------------------------------ manifests


def _labels(spec: PublicationSpec, component: str) -> dict[str, str]:
    return {
        "app.kubernetes.io/managed-by": "omnia-orchestrator",
        "app.kubernetes.io/part-of": "max-app",
        "app.kubernetes.io/component": component,
        "omnia.project-id": str(spec.project_id),
        "omnia.owner-id": str(spec.owner_id),
        "omnia.release-id": spec.release_id,
        "omnia.epoch": str(spec.epoch),
    }


def _selector(spec: PublicationSpec, component: str) -> dict[str, str]:
    return {"omnia.project-id": str(spec.project_id), "app.kubernetes.io/component": component}


def _stable_labels(spec: PublicationSpec, component: str) -> dict[str, str]:
    """Labels for objects whose spec is immutable across releases (claims and the
    StatefulSets' claim templates): no release id or epoch, or the next release's
    apply is rejected as a forbidden StatefulSet/claim update."""
    return {
        key: value
        for key, value in _labels(spec, component).items()
        if key not in ("omnia.release-id", "omnia.epoch")
    }


def _bytes(value: int) -> str:
    return f"{max(1, value // (1024**2))}Mi"


def _millicores(value: float) -> str:
    return f"{max(50, int(value * 1000))}m"


def _resources(
    component: str, memory_request: str, memory_limit: str, *, cpu_limit: str | None = None,
    cpu_request_cap_cores: float | None = None,
) -> dict[str, dict[str, str]]:
    limits = {"memory": memory_limit}
    if cpu_limit is not None:
        limits["cpu"] = cpu_limit
    requested = _CPU_REQUEST_MILLICORES[component]
    cpu_request = (
        f"{requested}m" if cpu_request_cap_cores is None
        else _millicores(min(requested / 1000, cpu_request_cap_cores))
    )
    return {
        "requests": {"cpu": cpu_request, "memory": memory_request},
        "limits": limits,
    }


def _env(values: dict[str, str]) -> list[dict[str, str]]:
    return [{"name": key, "value": str(value)} for key, value in sorted(values.items())]


def _sandbox(spec: PublicationSpec) -> dict[str, str]:
    """Pod-level runtime class for user code: gVisor when the cluster offers it."""
    return {"runtimeClassName": spec.runtime_class} if spec.runtime_class else {}


def _core_init_defaults() -> dict[str, Any]:
    return {
        "resources": _resources("bootstrap", "64Mi", "256Mi", cpu_limit="500m"),
        "securityContext": {
            "allowPrivilegeEscalation": False,
            "readOnlyRootFilesystem": True,
            "capabilities": {"drop": ["ALL"]},
        },
    }


def _startup_probe(*targets: tuple[str, int]) -> dict[str, Any]:
    """Check DNS and service routes inside the sandbox before normal readiness."""
    return {
        "exec": {
            "command": [
                "python3", "-I", "-S", "-c",
                "import socket, sys\n"
                "for host, port in zip(sys.argv[1::2], sys.argv[2::2], strict=True):\n"
                "    socket.create_connection((host, int(port)), timeout=2).close()",
                *(str(part) for pair in targets for part in pair),
            ]
        },
        "periodSeconds": 5,
        "timeoutSeconds": 4,
        "failureThreshold": 60,
    }


def _service(spec: PublicationSpec, component: str, port: int) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {
            "name": component,
            "namespace": spec.namespace,
            "labels": _labels(spec, component),
        },
        "spec": {
            "selector": _selector(spec, component),
            "ports": [
                {
                    "name": "http" if port != 5432 and port != 6379 else "tcp",
                    "port": port,
                    "targetPort": port,
                }
            ],
        },
    }


SEED_MARKER = ".omnia-seeded"
SEED_LINKS_SECRET = "seed-links"

# Only these application-owned credentials are eligible for permanent removal.
# TLS, service-account and other namespace secrets never enter the inventory.
_RETIRED_SECRETS = {
    "app-config": "app",
    SEED_LINKS_SECRET: "app",
    "project-admin": "project-postgres",
    "project-role-bootstrap": "project-postgres",
    "boundary-config": "boundary",
    "core-config": "core",
    "core-runtime": "core",
}


def _seed_init_container(
    name: str, mount_name: str, link_key: str, *, chown: str | None
) -> dict[str, Any]:
    """Restore one archive into a volume exactly once.

    A half-extracted archive (pod killed mid-seed) must not pass as "data present":
    the marker is written only after a complete extraction, and its absence with
    stale content clears the volume before the archive is fetched again. The link
    itself comes from the `seed-links` Secret so a re-issued link never changes the
    pod template (no rollout of a healthy app on configuration refresh).
    """
    own = f" && chown -R {chown} /seed" if chown else ""
    script = (
        f'[ -f /seed/{SEED_MARKER} ] && {{ echo "seed: data present, keeping"; exit 0; }}; '
        "set -e; find /seed -mindepth 1 -delete; "
        'wget -q -O /tmp/seed.tar "$SEED_URL" && tar -xf /tmp/seed.tar -C /seed'
        f"{own} && rm -f /tmp/seed.tar && touch /seed/{SEED_MARKER}{own} && echo 'seed: restored'"
    )
    return {
        "name": name,
        "image": "alpine:3.20",
        "command": ["sh", "-c", script],
        "env": [
            {
                "name": "SEED_URL",
                "valueFrom": {"secretKeyRef": {"name": SEED_LINKS_SECRET, "key": link_key}},
            }
        ],
        "volumeMounts": [{"name": mount_name, "mountPath": "/seed"}],
        "resources": _resources("seed", "64Mi", "256Mi"),
    }


def _volume_name(spec: PublicationSpec, seed: SeedVolume) -> str:
    """Durable data keeps one claim per project; code claims carry the release."""
    digest = hashlib.sha256(seed.mount_path.encode()).hexdigest()[:8]
    if seed.durable:
        return f"data-{digest}"
    return f"code-{spec.release_id[:8]}-{digest}"


def _link_key(seed: SeedVolume) -> str:
    return "seed-" + hashlib.sha256(seed.mount_path.encode()).hexdigest()[:12]


def _claim(spec: PublicationSpec, name: str, seed: SeedVolume) -> dict[str, Any]:
    # A claim's request is immutable (may only grow): data claims take a fixed size
    # so a later warm release (no archive, size 0) re-applies the identical object.
    if seed.durable:
        storage = spec.project_data_storage
        labels = {**_stable_labels(spec, "app"), "omnia.volume-kind": "data"}
    else:
        storage = _bytes(max(seed.size_bytes * 3, 1024**3))
        labels = {**_labels(spec, "app"), "omnia.volume-kind": "code"}
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": name, "namespace": spec.namespace, "labels": labels},
        "spec": {
            "accessModes": ["ReadWriteOnce"],
            "resources": {"requests": {"storage": storage}},
        },
    }


def _supervisor_source() -> str:
    """PID 1 of the app container: runs manifest services like the Docker exec wrapper."""
    return r"""
import json, os, signal, subprocess, sys, time
manifest = json.load(open("/omnia/manifest.json"))
order = json.load(open("/omnia/order.json"))
services = {s["name"]: s for s in manifest["services"]}
procs = {}
stop = False
def _term(*_):
    global stop
    stop = True
    for p in procs.values():
        try: p.terminate()
        except OSError: pass
signal.signal(signal.SIGTERM, _term)
signal.signal(signal.SIGINT, _term)
def start(name):
    s = services[name]
    cwd = os.path.normpath(os.path.join("/workspace", s.get("cwd", ".")))
    print(f"[omnia] start {name}: {' '.join(s['argv'])} (cwd {cwd})", flush=True)
    procs[name] = subprocess.Popen(s["argv"], cwd=cwd, stdout=sys.stdout, stderr=sys.stderr)
for name in order:
    start(name)
backoff = {name: 1.0 for name in order}
while not stop:
    time.sleep(1)
    for name, p in list(procs.items()):
        rc = p.poll()
        if rc is None:
            continue
        policy = services[name].get("restart", "on-failure")
        print(f"[omnia] {name} exited rc={rc} policy={policy}", flush=True)
        if policy == "never" or (policy == "on-failure" and rc == 0):
            procs.pop(name)
            continue
        time.sleep(backoff[name]); backoff[name] = min(30.0, backoff[name] * 2)
        start(name)
    if not procs:
        break
for p in procs.values():
    try: p.wait(timeout=20)
    except Exception: p.kill()
"""


def build_objects(spec: PublicationSpec) -> list[dict[str, Any]]:
    """Every Kubernetes object of one published app, in apply order."""
    if set(spec.runtime_env).intersection(
        {
            "DATABASE_URL",
            "CORE_RUNTIME_PASSWORD",
            "POSTGRES_PASSWORD",
            "PGPASSWORD",
            "PGUSER",
            "PGHOST",
            "PGDATABASE",
            "PGPORT",
            "PGOPTIONS",
        }
    ):
        raise PublicationPlacementError("reserved core database runtime configuration")
    if len(spec.core_runtime_password) < 24:
        raise PublicationPlacementError("core runtime credential required")
    ns = spec.namespace
    manifest = spec.manifest
    order = list(manifest.service_order())
    first = next(service for service in manifest.services if service.name == order[0])
    app_readiness = first.readiness
    routes = [route.model_dump() for route in manifest.routes]
    app_port = routes[0]["port"]

    boundary_config = {
        "publication_marker": publication_marker(spec.release_id),
        "secret": spec.boundary_secret,
        "project_id": str(spec.project_id),
        "epoch": spec.epoch,
        "core_host": "core",
        "machine_host": "app",
        "routes": routes,
        "public_mode": True,
        "bounded_workers": True,
        "public_origin": spec.public_origin,
    }

    objects: list[dict[str, Any]] = [
        {
            "apiVersion": "v1",
            "kind": "Namespace",
            "metadata": {
                "name": ns,
                "labels": {**_labels(spec, "namespace"), "omnia.retired": "false"},
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {
                "name": "boundary-config",
                "namespace": ns,
                "labels": _labels(spec, "boundary"),
            },
            "type": "Opaque",
            "stringData": {"config.json": json.dumps(boundary_config, ensure_ascii=False)},
        },
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {
                "name": "boundary-server",
                "namespace": ns,
                "labels": _labels(spec, "boundary"),
            },
            "data": {"server.py": spec.boundary_server_source},
        },
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "app-manifest", "namespace": ns, "labels": _labels(spec, "app")},
            "data": {
                "manifest.json": manifest.canonical_json(),
                "order.json": json.dumps(order),
                "supervisor.py": _supervisor_source(),
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "core-config", "namespace": ns, "labels": _labels(spec, "core")},
            "type": "Opaque",
            "stringData": {
                "omnia-business-config.json": json.dumps(spec.business_config, ensure_ascii=True),
                "AUTH_SECRET": spec.boundary_secret,
                "DATABASE_URL": "postgresql://postgres:"
                + quote(spec.core_postgres_password, safe="")
                + "@core-postgres:5432/postgres",
                "POSTGRES_PASSWORD": spec.core_postgres_password,
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "core-runtime", "namespace": ns, "labels": _labels(spec, "core")},
            "type": "Opaque",
            "stringData": {
                "CORE_RUNTIME_PASSWORD": spec.core_runtime_password,
                "DATABASE_URL": "postgresql://omnia_core_runtime:"
                + quote(spec.core_runtime_password, safe="")
                + "@core-postgres:5432/postgres",
            },
        },
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "app-config", "namespace": ns, "labels": _labels(spec, "app")},
            "type": "Opaque",
            "stringData": {
                "DATABASE_URL": "postgresql://"
                + PROJECT_RUNTIME_ROLE
                + ":"
                + quote(spec.project_credentials.runtime_password, safe="")
                + "@project-postgres:5432/postgres",
                "PGPASSWORD": spec.project_credentials.runtime_password,
            },
        },
    ]

    # The administrator and SQL bootstrap never enter a user-code pod.
    objects.extend(
        [
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "Opaque",
                "metadata": {
                    "name": "project-admin",
                    "namespace": ns,
                    "labels": _labels(spec, "project-postgres"),
                },
                "stringData": {"POSTGRES_PASSWORD": spec.project_credentials.admin_password},
            },
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "type": "Opaque",
                "metadata": {
                    "name": "project-role-bootstrap",
                    "namespace": ns,
                    "labels": _labels(spec, "project-postgres"),
                },
                "stringData": {
                    "bootstrap.sql": bootstrap_project_roles_sql(
                        spec.project_credentials.runtime_password,
                        spec.project_credentials.migrator_password,
                        admin_password=spec.project_credentials.admin_password,
                    ),
                    "pg_hba.conf": project_role_hba(),
                },
            },
        ]
    )

    # --- seed links: single-use capability URLs, never part of a pod template ---
    seeds = sorted(spec.seed_volumes, key=lambda seed: seed.mount_path)
    links = {_link_key(seed): seed.artifact_url for seed in seeds if seed.artifact_url is not None}
    objects.append(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {
                "name": SEED_LINKS_SECRET,
                "namespace": ns,
                "labels": _labels(spec, "app"),
            },
            "type": "Opaque",
            "stringData": links,
        }
    )

    # --- project postgres (business data, seeded once from the warm artifact) ---
    pg_seed = next((v for v in seeds if v.mount_path == PROJECT_POSTGRES_DATA), None)
    pg_init = (
        [
            _seed_init_container(
                "seed-data",
                "data",
                _link_key(pg_seed),
                chown=f"{_POSTGRES_UID}:{_POSTGRES_UID}",
            )
        ]
        if pg_seed is not None and pg_seed.artifact_url is not None
        else []
    )
    # A seeded preview database keeps its original pg_hba.conf. Its localhost-only
    # rules reject the published app pod even though the namespace NetworkPolicy
    # permits only that app to reach project-postgres. A fresh initdb writes its
    # own host rule, so leave an unseeded directory untouched.
    pg_init.append(
        {
            "name": "project-postgres-hba",
            "image": spec.postgres_image,
            "command": [
                "sh",
                "-ec",
                'if [ -s "$PGDATA/PG_VERSION" ]; then '
                'cp /omnia/project-role-bootstrap/pg_hba.conf "$PGDATA/pg_hba.conf"; '
                'chmod 600 "$PGDATA/pg_hba.conf"; fi',
            ],
            "env": [{"name": "PGDATA", "value": PROJECT_POSTGRES_DATA}],
            "volumeMounts": [
                {"name": "data", "mountPath": PROJECT_POSTGRES_DATA},
                {
                    "name": "project-role-bootstrap",
                    "mountPath": "/omnia/project-role-bootstrap",
                    "readOnly": True,
                },
            ],
            "securityContext": {
                "runAsUser": _POSTGRES_UID,
                "runAsGroup": _POSTGRES_UID,
                "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]},
            },
        }
    )
    objects.append(
        _postgres_statefulset(
            spec, "project-postgres", spec.project_postgres_storage, "project-admin", pg_init
        )
    )
    objects.append(_service(spec, "project-postgres", 5432))
    objects.append(
        _postgres_statefulset(spec, "core-postgres", spec.core_postgres_storage, "core-config", [])
    )
    objects.append(_service(spec, "core-postgres", 5432))

    # --- redis for the managed core ---
    objects.append(
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "redis", "namespace": ns, "labels": _labels(spec, "redis")},
            "spec": {
                "replicas": 1,
                "selector": {"matchLabels": _selector(spec, "redis")},
                "template": {
                    "metadata": {"labels": {**_labels(spec, "redis")}},
                    "spec": {
                        "containers": [
                            {
                                "name": "redis",
                                "image": spec.redis_image,
                                "args": ["--save", "", "--appendonly", "no", "--maxmemory", "96mb"],
                                "ports": [{"containerPort": 6379}],
                                "resources": _resources("redis", "32Mi", "128Mi"),
                                "securityContext": {
                                    "runAsUser": _REDIS_UID,
                                    "runAsGroup": _REDIS_UID,
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ]
                    },
                },
            },
        }
    )
    objects.append(_service(spec, "redis", 6379))

    # Receipt-only relay uses the existing guard image's Python interpreter. The
    # source is a versioned ConfigMap, so an old guard tag cannot omit the handler.
    from yleum_orchestrator.services.studio_origins import platform_api_url

    relay_source = Path(__file__).with_name("machine_egress.py").read_text(encoding="utf-8")
    relay_origin = platform_api_url()
    objects.extend(
        [
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {
                    "name": "analytics-relay",
                    "namespace": ns,
                    "labels": _labels(spec, "analytics-relay"),
                },
                "data": {"relay.py": relay_source},
            },
            {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "metadata": {
                    "name": "analytics-relay",
                    "namespace": ns,
                    "labels": _labels(spec, "analytics-relay"),
                },
                "spec": {
                    "replicas": 1,
                    "selector": {"matchLabels": _selector(spec, "analytics-relay")},
                    "template": {
                        "metadata": {
                            "labels": _labels(spec, "analytics-relay"),
                            "annotations": {
                                "omnia.config-digest": _digest(relay_origin, relay_source)
                            },
                        },
                        "spec": {
                            **_sandbox(spec),
                            "containers": [
                                {
                                    "name": "relay",
                                    "image": spec.guard_image,
                                    "command": [
                                        "python3",
                                        "/run/relay/relay.py",
                                        "--bind",
                                        "0.0.0.0",
                                        "--relay-only",
                                        "--analytics-project",
                                        str(spec.project_id),
                                        "--analytics-origin",
                                        relay_origin,
                                    ],
                                    "ports": [{"containerPort": 3128, "name": "http"}],
                                    "volumeMounts": [
                                        {
                                            "name": "relay",
                                            "mountPath": "/run/relay",
                                            "readOnly": True,
                                        }
                                    ],
                                    "readinessProbe": {
                                        "tcpSocket": {"port": 3128},
                                        "periodSeconds": 3,
                                    },
                                    "resources": _resources(
                                        "relay", "16Mi", "64Mi", cpu_limit="100m",
                                    ),
                                    "securityContext": {
                                        "runAsUser": 65534,
                                        "runAsGroup": 65534,
                                        "allowPrivilegeEscalation": False,
                                        "capabilities": {"drop": ["ALL"]},
                                        "readOnlyRootFilesystem": True,
                                    },
                                }
                            ],
                            "volumes": [
                                {"name": "relay", "configMap": {"name": "analytics-relay"}}
                            ],
                        },
                    },
                },
            },
            _service(spec, "analytics-relay", 3128),
        ]
    )

    # --- managed MAX core ---
    core_env = {
        "NODE_ENV": "production",
        "OMNIA_PROJECT_ID": str(spec.project_id),
        "REDIS_URL": "redis://redis:6379/0",
        "HOSTNAME": "0.0.0.0",
        "PORT": str(CORE_PORT),
        "NODE_OPTIONS": "--max-old-space-size="
        + str(max(64, min(384, spec.core_memory_bytes // (2 * 1024**2)))),
        "OMNIA_PUBLIC_APP_ORIGIN": spec.public_origin,
        **spec.runtime_env,
    }
    objects.append(
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "core", "namespace": ns, "labels": _labels(spec, "core")},
            "spec": {
                "replicas": 1,
                "strategy": {
                    "type": "RollingUpdate",
                    "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1},
                },
                "selector": {"matchLabels": _selector(spec, "core")},
                "template": {
                    "metadata": {
                        "labels": _labels(spec, "core"),
                        "annotations": {
                            "omnia.max-core.db-role-protocol": "1",
                            "omnia.config-digest": _digest(
                                spec.business_config,
                                spec.runtime_env,
                                spec.boundary_secret,
                                spec.core_runtime_password,
                            ),
                        },
                    },
                    "spec": {
                        **_sandbox(spec),
                        "securityContext": {"runAsUser": 1000, "runAsGroup": 1000, "fsGroup": 1000},
                        "initContainers": [
                            {
                                # Database readiness on its own pod does not imply the
                                # core sandbox can already reach it. Wait without secrets
                                # before starting the privileged migration process.
                                **_core_init_defaults(),
                                "name": "core-db-network",
                                "image": spec.postgres_image,
                                "command": [
                                    "timeout", "120", "sh", "-ec",
                                    "until pg_isready -q -h core-postgres -p 5432 "
                                    "-U postgres -t 2; do sleep 2; done",
                                ],
                            },
                            {
                                **_core_init_defaults(),
                                "name": "core-database-bootstrap",
                                "image": spec.core_image,
                                "command": [
                                    "timeout",
                                    "70",
                                    "node",
                                    "scripts/bootstrap-database.mjs",
                                ],
                                "workingDir": "/app",
                                "env": [
                                    {
                                        "name": "DATABASE_URL",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "core-config",
                                                "key": "DATABASE_URL",
                                            }
                                        },
                                    },
                                    {
                                        "name": "CORE_RUNTIME_PASSWORD",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "core-runtime",
                                                "key": "CORE_RUNTIME_PASSWORD",
                                            }
                                        },
                                    },
                                ],
                            }
                        ],
                        "containers": [
                            {
                                "name": "core",
                                "image": spec.core_image,
                                "command": list(_PUBLIC_CORE_COMMAND),
                                "workingDir": "/app",
                                "env": [
                                    *_env(core_env),
                                    {
                                        "name": "AUTH_SECRET",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "core-config",
                                                "key": "AUTH_SECRET",
                                            }
                                        },
                                    },
                                    {
                                        "name": "DATABASE_URL",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "core-runtime",
                                                "key": "DATABASE_URL",
                                            }
                                        },
                                    },
                                ],
                                "ports": [{"containerPort": CORE_PORT, "name": "http"}],
                                "volumeMounts": [
                                    {
                                        "name": "business-config",
                                        "mountPath": "/app/omnia-business-config.json",
                                        "subPath": "omnia-business-config.json",
                                    },
                                    {"name": "tmp", "mountPath": "/tmp"},
                                ],
                                "readinessProbe": {
                                    "httpGet": {"path": "/api/health", "port": CORE_PORT},
                                    "initialDelaySeconds": 5,
                                    "periodSeconds": 5,
                                    "failureThreshold": 24,
                                },
                                "resources": _resources(
                                    "core", "256Mi", _bytes(spec.core_memory_bytes),
                                ),
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                        "volumes": [
                            {
                                "name": "business-config",
                                "secret": {
                                    "secretName": "core-config",
                                    "items": [
                                        {
                                            "key": "omnia-business-config.json",
                                            "path": "omnia-business-config.json",
                                        }
                                    ],
                                },
                            },
                            {"name": "tmp", "emptyDir": {}},
                        ],
                    },
                },
            },
        }
    )
    objects.append(_service(spec, "core", CORE_PORT))

    # --- the app machine ---
    app_volumes: list[dict[str, Any]] = [
        {"name": "omnia", "configMap": {"name": "app-manifest"}},
        {"name": "logs", "emptyDir": {}},
        {"name": "tmp", "emptyDir": {}},
    ]
    app_mounts: list[dict[str, Any]] = [
        {"name": "omnia", "mountPath": "/omnia", "readOnly": True},
        {"name": "logs", "mountPath": "/run/omnia-logs"},
        {"name": "tmp", "mountPath": "/tmp"},
    ]
    app_init: list[dict[str, Any]] = []
    if manifest.app_config_protocol == 1:
        objects.append(
            {
                "apiVersion": "v1",
                "kind": "ConfigMap",
                "metadata": {
                    "name": "app-business-config",
                    "namespace": ns,
                    "labels": _labels(spec, "app"),
                },
                "data": {
                    "business.json": app_config_envelope(
                        spec.business_config, spec.business_config_version
                    ).decode("ascii"),
                },
            }
        )
        app_volumes.append(
            {"name": "app-business-config", "configMap": {"name": "app-business-config"}}
        )
        app_mounts.append(
            {"name": "app-business-config", "mountPath": APP_CONFIG_DIRECTORY, "readOnly": True}
        )
    for index, seed in enumerate(v for v in seeds if v.mount_path != PROJECT_POSTGRES_DATA):
        name = _volume_name(spec, seed)
        objects.append(_claim(spec, name, seed))
        app_volumes.append({"name": name, "persistentVolumeClaim": {"claimName": name}})
        # Parents before children: mounts are applied in list order.
        app_mounts.append({"name": name, "mountPath": seed.mount_path})
        if seed.artifact_url is not None:
            app_init.append(
                _seed_init_container(f"seed-{index}", name, _link_key(seed), chown=None)
            )
    # Next's build cache is disposable and release-local, like the Docker layout.
    app_volumes.append({"name": "next-cache", "emptyDir": {}})
    app_mounts.append({"name": "next-cache", "mountPath": "/workspace/.next/cache"})
    app_mounts.sort(key=lambda mount: (mount["mountPath"].count("/"), mount["mountPath"]))
    app_env = {
        "HOME": "/root",
        # Short catalog queries can take longer to compile than to execute.
        # Only new guest connections inherit this default; no database restart.
        "PGOPTIONS": "-c jit=off",
        "CI": "1",
        "PYTHONUNBUFFERED": "1",
        "NODE_ENV": "production",
        "NEXT_TELEMETRY_DISABLED": "1",
        "COREPACK_HOME": "/root/.cache/node/corepack",
        "PORT": str(app_port),
        "HOSTNAME": "0.0.0.0",
        "OMNIA_PUBLIC_APP_ORIGIN": spec.public_origin,
        **{key: value for key, value in spec.app_env.items()
           if not key.startswith(("YLEUM_OWNER_", "YLEUM_BUSINESS_"))},
        "OMNIA_PROJECT_ID": str(spec.project_id),
        **owner_management_environment(
            spec.project_id, spec.owner_id, spec.release_id, spec.runtime_env,
        ),
        "YLEUM_BUSINESS_ANALYTICS_RELAY": "http://analytics-relay:3128/__yleum/business-analytics",
        # User configuration cannot redirect the controller-owned database login.
        "PGHOST": "project-postgres",
        "PGPORT": "5432",
        "PGUSER": PROJECT_RUNTIME_ROLE,
        "PGDATABASE": "postgres",
    }
    if manifest.app_config_protocol == 1:
        app_env["YLEUM_APP_CONFIG_PATH"] = APP_CONFIG_PATH
    # The guest can serve its health page even when it cannot reach its database.
    db_startup = _startup_probe((app_env["PGHOST"], int(app_env["PGPORT"])))
    readiness = (
        {
            "httpGet": {"path": app_readiness.path, "port": app_readiness.port},
            "initialDelaySeconds": 5,
            "periodSeconds": 5,
            "failureThreshold": max(6, app_readiness.timeout_seconds // 5),
        }
        if app_readiness
        else {
            "tcpSocket": {"port": app_port},
            "initialDelaySeconds": 5,
            "periodSeconds": 5,
            "failureThreshold": 12,
        }
    )
    objects.append(
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "app", "namespace": ns, "labels": _labels(spec, "app")},
            "spec": {
                "replicas": 1,
                "strategy": {"type": "Recreate"},
                "selector": {"matchLabels": _selector(spec, "app")},
                "template": {
                    "metadata": {"labels": _labels(spec, "app")},
                    "spec": {
                        **_sandbox(spec),
                        "initContainers": app_init,
                        "containers": [
                            {
                                "name": "app",
                                "image": spec.app_image,
                                "command": ["python3", "/omnia/supervisor.py"],
                                "workingDir": "/workspace",
                                "env": [
                                    *_env(app_env),
                                    {
                                        "name": "DATABASE_URL",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "app-config",
                                                "key": "DATABASE_URL",
                                            }
                                        },
                                    },
                                    {
                                        "name": "PGPASSWORD",
                                        "valueFrom": {
                                            "secretKeyRef": {
                                                "name": "app-config",
                                                "key": "PGPASSWORD",
                                            }
                                        },
                                    },
                                ],
                                "ports": [{"containerPort": app_port, "name": "http"}],
                                "volumeMounts": app_mounts,
                                "startupProbe": db_startup,
                                "readinessProbe": readiness,
                                "resources": _resources(
                                    "app", _bytes(spec.app_memory_bytes // 2),
                                    _bytes(spec.app_memory_bytes),
                                    cpu_limit=_millicores(spec.app_cpu_cores),
                                    cpu_request_cap_cores=spec.app_cpu_cores / 2,
                                ),
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                },
                            }
                        ],
                        "volumes": app_volumes,
                    },
                },
            },
        }
    )
    objects.append(_service(spec, "app", app_port))

    # --- trusted boundary (public entrypoint) ---
    objects.append(
        {
            "apiVersion": "apps/v1",
            "kind": "Deployment",
            "metadata": {"name": "boundary", "namespace": ns, "labels": _labels(spec, "boundary")},
            "spec": {
                "replicas": 1,
                "selector": {"matchLabels": _selector(spec, "boundary")},
                "template": {
                    "metadata": {
                        "labels": _labels(spec, "boundary"),
                        "annotations": {
                            "omnia.config-digest": _digest(
                                boundary_config, spec.boundary_server_source
                            )
                        },
                    },
                    "spec": {
                        **_sandbox(spec),
                        "containers": [
                            {
                                "name": "boundary",
                                "image": spec.guard_image,
                                "command": ["python3", "/run/omnia-boundary/server.py"],
                                "ports": [{"containerPort": BOUNDARY_PORT, "name": "http"}],
                                "volumeMounts": [
                                    {
                                        "name": "boundary",
                                        "mountPath": "/run/omnia-boundary",
                                        "readOnly": True,
                                    }
                                ],
                                "startupProbe": _startup_probe(
                                    ("core", CORE_PORT), ("app", app_port),
                                ),
                                "readinessProbe": {
                                    "tcpSocket": {"port": BOUNDARY_PORT},
                                    "initialDelaySeconds": 2,
                                    "periodSeconds": 3,
                                },
                                # Eight workers can buffer 8 MiB uploads and 16 MiB responses
                                # each, plus chunk assembly, sandbox networking and stacks.
                                "resources": _resources("boundary", "64Mi", "512Mi"),
                                "securityContext": {
                                    "allowPrivilegeEscalation": False,
                                    "capabilities": {"drop": ["ALL"]},
                                    "readOnlyRootFilesystem": True,
                                },
                            }
                        ],
                        "volumes": [
                            {
                                "name": "boundary",
                                "projected": {
                                    "sources": [
                                        {
                                            "secret": {
                                                "name": "boundary-config",
                                                "items": [
                                                    {"key": "config.json", "path": "config.json"}
                                                ],
                                            }
                                        },
                                        {
                                            "configMap": {
                                                "name": "boundary-server",
                                                "items": [
                                                    {"key": "server.py", "path": "server.py"}
                                                ],
                                            }
                                        },
                                    ]
                                },
                            }
                        ],
                    },
                },
            },
        }
    )
    objects.append(_service(spec, "boundary", BOUNDARY_PORT))
    ingress_metadata: dict[str, Any] = {
        "name": "public",
        "namespace": ns,
        "labels": _labels(spec, "boundary"),
    }
    if spec.tls_mode == "cert-manager":
        ingress_metadata["annotations"] = {"cert-manager.io/cluster-issuer": spec.cluster_issuer}
        tls: list[dict[str, Any]] = [{"hosts": [spec.public_host], "secretName": "public-tls"}]
    else:
        # No secret to load: Traefik falls back to the store's default certificate
        # (the wildcard). Server-side apply drops the annotation and secretName an
        # earlier cert-manager publish set, so the host moves to the wildcard too.
        tls = [{"hosts": [spec.public_host]}]
    objects.append(
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "Ingress",
            "metadata": ingress_metadata,
            "spec": {
                "ingressClassName": spec.ingress_class,
                "tls": tls,
                "rules": [
                    {
                        "host": spec.public_host,
                        "http": {
                            "paths": [
                                {
                                    "path": "/",
                                    "pathType": "Prefix",
                                    "backend": {
                                        "service": {
                                            "name": "boundary",
                                            "port": {"number": BOUNDARY_PORT},
                                        }
                                    },
                                }
                            ]
                        },
                    }
                ],
            },
        }
    )
    objects.extend(_network_policies(spec, app_port))
    return objects


PROJECT_DATABASE_BOOTSTRAP_SCRIPT = r"""set -eu
umask 077
export PGOPTIONS='-c search_path=pg_catalog -c log_statement=none -c log_duration=off
-c log_min_duration_statement=-1 -c log_min_duration_sample=-1
-c log_transaction_sample_rate=0 -c log_min_error_statement=panic
-c session_preload_libraries= -c local_preload_libraries='
rm -f /tmp/omnia-project-db-ready
attempt=0
until pg_isready -q -U postgres -h /tmp -d postgres; do
  attempt=$((attempt+1)); test "$attempt" -lt 60 || exit 1; sleep 1
done
cp /omnia/project-role-bootstrap/pg_hba.conf "$PGDATA/pg_hba.conf"
chmod 600 "$PGDATA/pg_hba.conf"
if ! psql -X -q -v ON_ERROR_STOP=1 -h /tmp -U postgres -d postgres \
     -f /omnia/project-role-bootstrap/bootstrap.sql >/tmp/omnia-project-db-bootstrap.log 2>&1; then
  echo 'trusted project database role bootstrap failed' >&2; exit 1
fi
psql -X -q -v ON_ERROR_STOP=1 -h /tmp -U postgres -d postgres \
  -c 'SELECT pg_catalog.pg_reload_conf()' >>/tmp/omnia-project-db-bootstrap.log 2>&1
touch /tmp/omnia-project-db-ready
"""


def _postgres_statefulset(
    spec: PublicationSpec, name: str, storage: str, secret: str, init: list[dict[str, Any]]
) -> dict[str, Any]:
    # The seeded project database is the claim's root (the archive is the data
    # directory itself). The core database initialises itself on first start; the
    # official entrypoint needs an empty directory it owns, so it gets a subdirectory.
    pgdata = (
        PROJECT_POSTGRES_DATA if name == "project-postgres" else PROJECT_POSTGRES_DATA + "/pgdata"
    )
    result: dict[str, Any] = {
        "apiVersion": "apps/v1",
        "kind": "StatefulSet",
        "metadata": {"name": name, "namespace": spec.namespace, "labels": _labels(spec, name)},
        "spec": {
            "serviceName": name,
            "replicas": 1,
            "selector": {"matchLabels": _selector(spec, name)},
            "template": {
                "metadata": {"labels": _labels(spec, name)},
                "spec": {
                    "initContainers": init,
                    "containers": [
                        {
                            "name": "postgres",
                            "image": spec.postgres_image,
                            # The image entrypoint runs initdb when the directory is
                            # empty and just starts the server when it is seeded; as a
                            # non-root user it never tries to chown or switch users.
                            "args": ["postgres", "-c", "listen_addresses=*"],
                            "env": [
                                {"name": "PGDATA", "value": pgdata},
                                {
                                    "name": "POSTGRES_PASSWORD",
                                    "valueFrom": {
                                        "secretKeyRef": {"name": secret, "key": "POSTGRES_PASSWORD"}
                                    },
                                },
                            ],
                            "ports": [{"containerPort": 5432}],
                            "volumeMounts": [
                                {"name": "data", "mountPath": PROJECT_POSTGRES_DATA},
                                {"name": "tmp", "mountPath": "/tmp"},
                                {"name": "run", "mountPath": "/var/run/postgresql"},
                            ],
                            "readinessProbe": {
                                "exec": {
                                    "command": ["pg_isready", "-U", "postgres", "-h", "127.0.0.1"]
                                },
                                "periodSeconds": 5,
                                "timeoutSeconds": 5,
                            },
                            "resources": _resources("postgres", "128Mi", "512Mi"),
                            "securityContext": {
                                "runAsUser": _POSTGRES_UID,
                                "runAsGroup": _POSTGRES_UID,
                                "allowPrivilegeEscalation": False,
                                "capabilities": {"drop": ["ALL"]},
                            },
                        }
                    ],
                    "volumes": [{"name": "tmp", "emptyDir": {}}, {"name": "run", "emptyDir": {}}],
                },
            },
            "volumeClaimTemplates": [
                {
                    "metadata": {"name": "data", "labels": _stable_labels(spec, name)},
                    "spec": {
                        "accessModes": ["ReadWriteOnce"],
                        "resources": {"requests": {"storage": storage}},
                    },
                }
            ],
        },
    }

    if name == "project-postgres":
        pod = result["spec"]["template"]["spec"]
        result["spec"]["template"]["metadata"]["annotations"] = {
            "omnia.project-db.role-protocol": "1",
        }
        pod["securityContext"] = {"fsGroup": _POSTGRES_UID, "fsGroupChangePolicy": "OnRootMismatch"}
        pod["volumes"].append(
            {
                "name": "project-role-bootstrap",
                "secret": {"secretName": "project-role-bootstrap", "defaultMode": 0o440},
            }
        )
        container = pod["containers"][0]
        container["args"].extend(["-c", "unix_socket_directories=/tmp,/var/run/postgresql"])
        # Retained ALTER SYSTEM settings cannot redirect the trusted HBA policy.
        container["args"].extend(["-c", "hba_file=" + PROJECT_POSTGRES_DATA + "/pg_hba.conf"])
        # Keep the image entrypoint's default socket available during first initdb.
        container["volumeMounts"].append(
            {
                "name": "project-role-bootstrap",
                "mountPath": "/omnia/project-role-bootstrap",
                "readOnly": True,
            }
        )
        container["lifecycle"] = {
            "postStart": {"exec": {"command": ["sh", "-ec", PROJECT_DATABASE_BOOTSTRAP_SCRIPT]}}
        }
        container["readinessProbe"] = {
            "exec": {
                "command": [
                    "sh",
                    "-ec",
                    "test -f /tmp/omnia-project-db-ready && "
                    "pg_isready -q -U postgres -h /tmp -d postgres",
                ]
            },
            "periodSeconds": 5,
            "timeoutSeconds": 5,
        }
    return result


def _network_policies(spec: PublicationSpec, app_port: int) -> list[dict[str, Any]]:
    ns = spec.namespace

    def policy(name: str, component: str, body: dict[str, Any]) -> dict[str, Any]:
        return {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {"name": name, "namespace": ns, "labels": _labels(spec, component)},
            "spec": {"podSelector": {"matchLabels": _selector(spec, component)}, **body},
        }

    dns = {
        "to": [{"namespaceSelector": {}, "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}],
        "ports": [{"protocol": "UDP", "port": 53}, {"protocol": "TCP", "port": 53}],
    }

    def peer(component: str, port: int) -> dict[str, Any]:
        return {
            "to": [{"podSelector": {"matchLabels": _selector(spec, component)}}],
            "ports": [{"port": port}],
        }

    def from_peer(component: str) -> dict[str, Any]:
        return {"podSelector": {"matchLabels": _selector(spec, component)}}

    artifacts = {
        "to": [{"ipBlock": {"cidr": spec.artifact_source_cidr}}],
        "ports": [{"port": spec.artifact_port}],
    }

    return [
        {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {
                "name": "default-deny",
                "namespace": ns,
                "labels": _labels(spec, "namespace"),
            },
            "spec": {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
        },
        {
            # cert-manager runs its HTTP-01 solver pod in this namespace; under
            # default-deny Traefik could not reach it (502 on the self-check) and no
            # certificate was ever issued — seen live. Ingress only, solver port only.
            # Kept in wildcard mode too: Certificates issued before the switch keep
            # renewing, and a rollback to cert-manager must not wait for a publish.
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {
                "name": "acme-solver",
                "namespace": ns,
                "labels": _labels(spec, "namespace"),
            },
            "spec": {
                "podSelector": {"matchLabels": {"acme.cert-manager.io/http01-solver": "true"}},
                "policyTypes": ["Ingress"],
                "ingress": [{"ports": [{"port": ACME_SOLVER_PORT}]}],
            },
        },
        policy(
            "boundary",
            "boundary",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [
                    {
                        "from": [
                            {
                                "namespaceSelector": {
                                    "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
                                }
                            }
                        ],
                        "ports": [{"port": BOUNDARY_PORT}],
                    }
                ],
                "egress": [peer("app", app_port), peer("core", CORE_PORT), dns],
            },
        ),
        policy(
            "app",
            "app",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("boundary")], "ports": [{"port": app_port}]}],
                "egress": [
                    peer("project-postgres", 5432),
                    peer("analytics-relay", 3128),
                    dns,
                    artifacts,
                ],
            },
        ),
        policy(
            "analytics-relay",
            "analytics-relay",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("app")], "ports": [{"port": 3128}]}],
                "egress": [
                    dns,
                    {
                        "to": [
                            {
                                "ipBlock": {
                                    "cidr": "0.0.0.0/0",
                                    "except": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
                                }
                            }
                        ],
                        "ports": [{"port": 443}],
                    },
                ],
            },
        ),
        policy(
            "core",
            "core",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("boundary")], "ports": [{"port": CORE_PORT}]}],
                "egress": [
                    peer("core-postgres", 5432),
                    peer("redis", 6379),
                    dns,
                    {
                        "to": [
                            {
                                "ipBlock": {
                                    "cidr": "0.0.0.0/0",
                                    "except": ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"],
                                }
                            }
                        ],
                        "ports": [{"port": 443}],
                    },
                ],
            },
        ),
        policy(
            "project-postgres",
            "project-postgres",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("app")], "ports": [{"port": 5432}]}],
                "egress": [dns, artifacts],
            },
        ),
        policy(
            "core-postgres",
            "core-postgres",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("core")], "ports": [{"port": 5432}]}],
                "egress": [dns],
            },
        ),
        policy(
            "redis",
            "redis",
            {
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [from_peer("core")], "ports": [{"port": 6379}]}],
                "egress": [dns],
            },
        ),
    ]


def _digest(*parts: Any) -> str:
    return hashlib.sha256(
        json.dumps(parts, sort_keys=True, ensure_ascii=True).encode()
    ).hexdigest()[:16]


# ---------------------------------------------------------------- cluster API


class KubernetesApi(Protocol):
    """The handful of cluster operations the placement needs (fakeable in tests)."""

    def apply(self, obj: dict[str, Any]) -> None: ...
    def scale_deployment(
        self, name: str, namespace: str, replicas: int, *, resource_version: str | None = None
    ) -> None: ...
    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None: ...
    def secret_metadata(self, namespace: str, name: str) -> dict[str, Any] | None: ...
    def delete_owned(
        self, kind: str, namespace: str, name: str, uid: str, resource_version: str,
    ) -> None: ...
    def wait_ready(self, kind: str, name: str, namespace: str, timeout_seconds: float) -> None: ...
    def exec(
        self,
        namespace: str,
        pod: str,
        command: list[str],
        *,
        container: str | None = None,
        timeout_seconds: float = 60,
    ) -> tuple[int, str]: ...
    def pod_name(self, namespace: str, selector: dict[str, str]) -> str | None: ...
    def observe_config(
        self, namespace: str, release_id: str, expected_digest: str, config_version: int
    ) -> dict[str, bool]: ...
    def proxy_get(
        self, namespace: str, service: str, port: int, path: str, *, timeout_seconds: float = 20
    ) -> tuple[int, bytes]: ...
    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None: ...
    def list_objects(
        self, api_version: str, kind: str, namespace: str | None, label_selector: str
    ) -> list[dict[str, Any]]: ...


class KubernetesClusterApi:
    """`KubernetesApi` over the official client: server-side apply + dynamic resources."""

    def __init__(self, kubeconfig_path: str, *, context: str | None = None) -> None:
        from kubernetes import client, config, dynamic

        self._api_client = config.new_client_from_config(
            config_file=kubeconfig_path, context=context
        )
        self._dynamic = dynamic.DynamicClient(self._api_client)
        self._core = client.CoreV1Api(self._api_client)
        self._kubeconfig_path = kubeconfig_path
        self._context = context

    def _resource(self, api_version: str, kind: str) -> Any:
        return self._dynamic.resources.get(api_version=api_version, kind=kind)

    def apply(self, obj: dict[str, Any]) -> None:
        resource = self._resource(obj["apiVersion"], obj["kind"])
        metadata = obj["metadata"]
        resource.server_side_apply(
            body=obj,
            name=metadata["name"],
            namespace=metadata.get("namespace"),
            field_manager=FIELD_MANAGER,
            force_conflicts=True,
        )

    def scale_deployment(
        self, name: str, namespace: str, replicas: int, *, resource_version: str | None = None
    ) -> None:
        """Change replicas without replaying server-owned GET metadata or pruning other fields."""
        body: dict[str, Any] = {"spec": {"replicas": replicas}}
        if resource_version is not None:
            body["metadata"] = {"resourceVersion": resource_version}
        self._resource("apps/v1", "Deployment").patch(
            body=body,
            name=name,
            namespace=namespace,
            content_type="application/merge-patch+json",
        )

    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None:
        from kubernetes.dynamic.exceptions import NotFoundError

        try:
            self._resource(api_version, kind).delete(name=name, namespace=namespace)
        except NotFoundError:
            return

    def secret_metadata(self, namespace: str, name: str) -> dict[str, Any] | None:
        from kubernetes.client.exceptions import ApiException

        if name not in _RETIRED_SECRETS:
            raise PublicationPlacementError("unknown publication credential")
        try:
            result = self._api_client.call_api(
                f"/api/v1/namespaces/{namespace}/secrets/{name}", "GET",
                header_params={
                    "Accept": "application/json;as=PartialObjectMetadata;g=meta.k8s.io;v=v1",
                },
                response_type="object", auth_settings=["BearerToken"],
                _return_http_data_only=True, _request_timeout=15,
            )
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise PublicationPlacementError("credential inventory unavailable") from None
        if (
            not isinstance(result, dict) or result.get("kind") != "PartialObjectMetadata"
            or not isinstance(result.get("metadata"), dict)
        ):
            raise PublicationPlacementError("publication credential metadata unavailable")
        return dict(result["metadata"])

    def delete_owned(
        self, kind: str, namespace: str, name: str, uid: str, resource_version: str,
    ) -> None:
        from kubernetes.dynamic.exceptions import NotFoundError

        if kind != "PersistentVolumeClaim" and not (kind == "Secret" and name in _RETIRED_SECRETS):
            raise PublicationPlacementError("unknown publication storage kind")
        try:
            self._resource("v1", kind).delete(
                namespace=namespace, name=name,
                body={
                    "apiVersion": "v1", "kind": "DeleteOptions",
                    "preconditions": {"uid": uid, "resourceVersion": resource_version},
                },
            )
        except NotFoundError:
            return
        except Exception:
            raise PublicationPlacementError("publication storage removal unconfirmed") from None

    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None:
        from kubernetes.dynamic.exceptions import NotFoundError

        try:
            found = self._resource(api_version, kind).get(name=name, namespace=namespace)
        except NotFoundError:
            return None
        return dict(found.to_dict())

    def list_objects(
        self, api_version: str, kind: str, namespace: str | None, label_selector: str
    ) -> list[dict[str, Any]]:
        found = self._resource(api_version, kind).get(
            namespace=namespace, label_selector=label_selector
        )
        return [dict(item.to_dict()) for item in (found.items or [])]

    def wait_ready(self, kind: str, name: str, namespace: str, timeout_seconds: float) -> None:
        deadline = time.monotonic() + timeout_seconds
        while True:
            current = self.get("apps/v1", kind, name, namespace) or {}
            status = current.get("status") or {}
            spec = current.get("spec") or {}
            wanted = int(spec.get("replicas") or 1)
            observed = int(status.get("observedGeneration") or 0)
            generation = int((current.get("metadata") or {}).get("generation") or 0)
            ready = int(status.get("readyReplicas") or 0)
            updated = int(status.get("updatedReplicas") or 0)
            # With maxSurge=1 an old healthy pod can supply readyReplicas while
            # the replacement is stuck in its migration init container. Wait
            # until no old replicas remain before switching app/boundary traffic.
            rollout_complete = (
                kind != "Deployment" or int(status.get("replicas") or 0) == updated == wanted
            )
            if (
                observed >= generation
                and ready >= wanted
                and updated >= wanted
                and rollout_complete
            ):
                return
            if time.monotonic() >= deadline:
                raise PublicationPlacementError(
                    f"{kind}/{name} did not become ready in {int(timeout_seconds)}s"
                )
            time.sleep(2)

    def pod_name(self, namespace: str, selector: dict[str, str]) -> str | None:
        label = ",".join(f"{k}={v}" for k, v in sorted(selector.items()))
        pods = self._core.list_namespaced_pod(namespace, label_selector=label).items
        running = [p for p in pods if p.status and p.status.phase == "Running"]
        return running[0].metadata.name if running else (pods[0].metadata.name if pods else None)

    def exec(
        self,
        namespace: str,
        pod: str,
        command: list[str],
        *,
        container: str | None = None,
        timeout_seconds: float = 60,
    ) -> tuple[int, str]:
        from kubernetes.stream import stream

        client = stream(
            self._core.connect_get_namespaced_pod_exec,
            pod,
            namespace,
            command=command,
            container=container,
            stderr=True,
            stdin=False,
            stdout=True,
            tty=False,
            _preload_content=False,
        )
        output: list[str] = []
        client.run_forever(timeout=timeout_seconds)
        output.append(client.read_stdout() or "")
        rc = client.returncode
        client.close()
        return (rc if rc is not None else 1), "".join(output)

    def observe_config(
        self, namespace: str, release_id: str, expected_digest: str, config_version: int
    ) -> dict[str, bool]:
        return observe_in_subprocess(
            kubeconfig_path=self._kubeconfig_path, context=self._context,
            namespace=namespace, release_id=release_id,
            expected_digest=expected_digest, config_version=config_version,
        )

    def proxy_get(
        self, namespace: str, service: str, port: int, path: str, *, timeout_seconds: float = 20
    ) -> tuple[int, bytes]:
        path = path.lstrip("/")
        url = f"/api/v1/namespaces/{namespace}/services/{service}:{port}/proxy/{path}"
        from kubernetes.client.exceptions import ApiException

        try:
            response = self._api_client.call_api(
                url,
                "GET",
                response_type="str",
                _preload_content=False,
                _request_timeout=timeout_seconds,
                auth_settings=["BearerToken"],
            )
        except ApiException as error:
            if service == "boundary" and port == BOUNDARY_PORT and path == "api/omnia/health":
                capture_boundary_http_failure(error)
            raise
        raw = response[0] if isinstance(response, tuple) else response
        return int(getattr(raw, "status", 200)), bytes(getattr(raw, "data", b"") or b"")


# ------------------------------------------------------------- capabilities


@dataclass
class _Capability:
    path: Path
    expires_at: float
    uses_left: int


class ArtifactCapabilityStore:
    """Single-use, expiring links that let seeding init containers fetch a warm
    artifact from the orchestrator without any cluster-wide credential."""

    def __init__(self, ttl_seconds: float = 900.0, *, uses: int = 3) -> None:
        self._ttl = ttl_seconds
        self._uses = uses
        self._items: dict[str, _Capability] = {}

    def issue(self, path: Path) -> str:
        if not path.is_file() or path.is_symlink():
            raise PublicationPlacementError("publication artifact missing", status_code=500)
        token = secrets.token_urlsafe(32)
        self._items[token] = _Capability(path, time.monotonic() + self._ttl, self._uses)
        return token

    def resolve(self, token: str) -> Path | None:
        self._sweep()
        item = self._items.get(token)
        if item is None:
            return None
        item.uses_left -= 1
        if item.uses_left <= 0:
            self._items.pop(token, None)
        return item.path

    def _sweep(self) -> None:
        now = time.monotonic()
        for token in [t for t, item in self._items.items() if item.expires_at <= now]:
            self._items.pop(token, None)


_capabilities: ArtifactCapabilityStore | None = None


def artifact_capabilities() -> ArtifactCapabilityStore:
    global _capabilities
    if _capabilities is None:
        _capabilities = ArtifactCapabilityStore()
    return _capabilities


# ---------------------------------------------------------------- registry


def ensure_release_image(
    docker_client: Any, image_id: str, archive: Path, *, provenance: dict[str, str]
) -> None:
    """The captured environment image must be local before it can be pushed.

    Mirrors `PublishedMachineBackend.adopt_source_image`: load from the sealed
    archive when the daemon no longer has it, and refuse an image whose identity,
    provenance labels or baked-in runtime configuration differ from the capture.
    """
    from docker.errors import ImageNotFound  # type: ignore[import-untyped]

    try:
        image = docker_client.images.get(image_id)
    except ImageNotFound:
        with archive.open("rb") as handle:
            images = docker_client.images.load(handle)
        if len(images) != 1 or images[0].id != image_id:
            raise PublicationPlacementError(
                "publication image digest mismatch", status_code=409
            ) from None
        image = images[0]
    if image.id != image_id:
        raise PublicationPlacementError("publication image digest mismatch", status_code=409)
    config = image.attrs.get("Config") or {}
    if config.get("Env") or config.get("Entrypoint") or config.get("Cmd"):
        raise PublicationPlacementError(
            "publication image contains runtime configuration", status_code=409
        )
    labels = config.get("Labels") or {}
    if any(labels.get(key) != value for key, value in provenance.items()):
        raise PublicationPlacementError("publication image provenance mismatch", status_code=409)


def push_image(
    docker_client: Any, image_id: str, repository: str, tag: str, *, auth: dict[str, str] | None
) -> str:
    """Push without abandoning a release during bounded registry maintenance."""
    from yleum_orchestrator.services.registry_push import RegistryPushError
    from yleum_orchestrator.services.registry_push import push_image as push_with_retry

    try:
        return push_with_retry(docker_client, image_id, repository, tag, auth=auth)
    except RegistryPushError as exc:
        raise PublicationPlacementError(str(exc), status_code=exc.status_code) from None


# ------------------------------------------------------------------ runtime


@dataclass
class PlacementResult:
    namespace: str
    public_host: str
    epoch: int


class BoundaryReadinessError(PublicationPlacementError):
    """Only safe, fixed descriptions may escape the placement layer."""


def publication_marker(release_id: str) -> str:
    return hashlib.sha256(release_id.encode()).hexdigest()


class KubernetesPublishedRuntime:
    """Applies a `PublicationSpec` to the cluster and observes it.

    Timeouts are deliberately generous: a first publication pulls three images and
    seeds Postgres from an archive; later ones only roll the app/boundary pods.
    """

    def __init__(self, api: KubernetesApi, *, ready_timeout_seconds: float = 600.0) -> None:
        self.api = api
        self.ready_timeout = ready_timeout_seconds

    def publish(self, spec: PublicationSpec, *, activate_guest: bool = True) -> PlacementResult:
        if spec.tls_mode == "wildcard":
            self._require_wildcard_certificate(spec)
        objects = build_objects(spec)
        core_names = {"core-config", "core-runtime", "core-postgres", "redis", "core"}

        def core_phase(obj: dict[str, Any]) -> bool:
            return (
                obj["kind"] in {"Namespace", "NetworkPolicy"}
                or obj["metadata"]["name"] in core_names
            )

        # The core init container connects immediately to Postgres. Keep its
        # Service and policies in place, but start the writer only after storage.
        core = next(
            obj for obj in objects
            if obj["kind"] == "Deployment" and obj["metadata"]["name"] == "core"
        )
        for obj in objects:
            if core_phase(obj) and obj is not core:
                self.api.apply(obj)
        ns = spec.namespace
        self.api.wait_ready("StatefulSet", "core-postgres", ns, self.ready_timeout)
        self.api.wait_ready("Deployment", "redis", ns, self.ready_timeout)
        self.api.apply(core)
        self.api.wait_ready("Deployment", "core", ns, self.ready_timeout)
        # A failed admin bootstrap/role check leaves the previous app/boundary/
        # ingress untouched. RollingUpdate keeps its healthy old core available.
        project_names = {
            "project-admin",
            "project-role-bootstrap",
            "project-postgres",
            "app-config",
            "seed-links",
        }
        for obj in objects:
            if not core_phase(obj) and obj["metadata"]["name"] in project_names:
                self.api.apply(obj)
        self.api.wait_ready("StatefulSet", "project-postgres", ns, self.ready_timeout)
        if not activate_guest:
            return PlacementResult(ns, spec.public_host, spec.epoch)
        for obj in objects:
            if (
                obj["kind"] != "Ingress"
                and not core_phase(obj)
                and obj["metadata"]["name"] not in project_names
            ):
                self.api.apply(obj)
        for kind, name in (
            ("Deployment", "app"),
            ("Deployment", "analytics-relay"),
            ("Deployment", "boundary"),
        ):
            self.api.wait_ready(kind, name, ns, self.ready_timeout)
        self._wait_boundary(ns)
        for obj in objects:
            if obj["kind"] == "Ingress":
                self.api.apply(obj)
        log.info("k8s_publication.published", namespace=ns, host=spec.public_host, epoch=spec.epoch)
        return PlacementResult(ns, spec.public_host, spec.epoch)

    def _wait_boundary(self, namespace: str) -> None:
        """Endpoint propagation can lag a ready Deployment. Only replay the GET."""
        from kubernetes.client.exceptions import ApiException

        deadline = time.monotonic() + min(120.0, self.ready_timeout)
        attempts = 0
        delay = 1.0
        while True:
            attempts += 1
            cause: Exception | None = None
            status: int | None
            try:
                status, _ = self.api.proxy_get(
                    namespace, "boundary", BOUNDARY_PORT, "/api/omnia/health",
                    timeout_seconds=max(0.1, min(12.0, deadline - time.monotonic())),
                )
            except ApiException as exc:
                status = exc.status
                cause = exc
            except (TimeoutError, ConnectionError, ProtocolError, ReadTimeoutError) as exc:
                status = None
                cause = exc
            if status == 200 and cause is None:
                log.info("boundary_ready", namespace=namespace, attempts=attempts)
                return
            remaining = deadline - time.monotonic()
            retry = status in {None, 0, 408, 429, 502, 503, 504} and remaining > delay
            log.warning(
                "boundary_not_ready", namespace=namespace, attempt=attempts,
                status=status, retry=retry, error_type=type(cause).__name__ if cause else None,
            )
            if not retry:
                detail = f"HTTP {status}" if status else "transport unavailable"
                failure = BoundaryReadinessError(
                    f"public bootstrap readiness failed ({detail}) after {attempts} probes"
                )
                if cause is not None:
                    copy_http_failure(cause, failure)
                raise failure from None
            time.sleep(delay)
            delay = min(5.0, delay * 2)

    def observe_config(
        self,
        project_id: UUID,
        release_id: str,
        manifest: MachineManifest,
        business_config: dict[str, Any],
        business_config_version: int,
    ) -> dict[str, bool]:
        """Confirmation only: never apply, wake, restart or trust a ConfigMap in place of files."""
        result = {"core_matches": False, "app_matches": False}
        if manifest.app_config_protocol != 1:
            return result
        return self.api.observe_config(
            f"app-{project_id}", release_id, config_digest(business_config), business_config_version
        )

    def _require_wildcard_certificate(self, spec: PublicationSpec) -> None:
        """Wildcard mode publishes an Ingress without a certificate of its own, so
        the cluster must already hold the edge wildcard Traefik serves by default;
        otherwise the app would go live behind Traefik's self-signed certificate."""
        where = f"{spec.wildcard_secret_namespace}/{spec.wildcard_secret}"
        secret = self.api.get("v1", "Secret", spec.wildcard_secret, spec.wildcard_secret_namespace)
        if secret is None or "tls.crt" not in (secret.get("data") or {}):
            raise PublicationPlacementError(
                f"edge wildcard certificate {where} is not installed in the cluster; "
                "distribute it (infra/max-k3s/edge) or set K8S_TLS_MODE=cert-manager"
            )

    def quiesce_project_app(self, namespace: str) -> None:
        """Stop all guest pods before an attested role-only database upgrade."""
        existing = self.api.get("apps/v1", "Deployment", "app", namespace)
        if existing is not None:
            self.api.scale_deployment(
                "app", namespace, 0,
                resource_version=existing["metadata"].get("resourceVersion"),
            )
        deadline = time.monotonic() + self.ready_timeout
        while True:
            current = self.api.get("apps/v1", "Deployment", "app", namespace)
            status = (current or {}).get("status", {})
            generation = (current or {}).get("metadata", {}).get("generation", 1)
            pods = self.api.list_objects("v1", "Pod", namespace, "app.kubernetes.io/component=app")
            if not pods and (
                current is None
                or (
                    status.get("observedGeneration", 0) >= generation
                    and int(status.get("replicas", 0)) == 0
                    and int(status.get("terminatingReplicas", 0)) == 0
                    and int(status.get("readyReplicas", 0)) == 0
                )
            ):
                return
            if time.monotonic() >= deadline:
                raise PublicationPlacementError("project guest quiesce was not confirmed")
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))

    def schema_dump(self, namespace: str) -> str:
        pod = self.api.pod_name(namespace, {"app.kubernetes.io/component": "project-postgres"})
        if pod is None:
            raise PublicationPlacementError("production schema probe requires postgres")
        rc, output = self.api.exec(
            namespace,
            pod,
            [
                "env",
                "PGOPTIONS=" + TRUSTED_ADMIN_PGOPTIONS,
                "pg_dumpall",
                "--schema-only",
                "--no-role-passwords",
                "--no-owner",
                "--no-privileges",
                "-h",
                "/tmp,/var/run/postgresql",
                "-U",
                "postgres",
            ],
            container="postgres",
        )
        if rc != 0 or not output:
            raise PublicationPlacementError("publication schema inspection failed")
        return output

    def schema_digest(self, namespace: str, password: str) -> str:
        output = self.schema_dump(namespace)
        lines = [
            line
            for line in output.splitlines()
            if not line.startswith(("\\restrict ", "\\unrestrict ", "--"))
        ]
        return hashlib.sha256("\n".join(lines).encode()).hexdigest()

    def retire(self, project_id: UUID) -> None:
        """Take the app off the internet; keep its data (PVCs) for recovery."""
        ns = f"app-{project_id}"
        for api_version, kind, name in (
            ("networking.k8s.io/v1", "Ingress", "public"),
            ("apps/v1", "Deployment", "boundary"),
            ("apps/v1", "Deployment", "app"),
            ("apps/v1", "Deployment", "core"),
            ("apps/v1", "Deployment", "redis"),
            ("apps/v1", "Deployment", "analytics-relay"),
            ("v1", "ConfigMap", "analytics-relay"),
            ("v1", "Service", "analytics-relay"),
            ("apps/v1", "StatefulSet", "core-postgres"),
            ("apps/v1", "StatefulSet", "project-postgres"),
            ("v1", "Secret", "boundary-config"),
            ("v1", "Secret", "core-config"),
            ("v1", "Secret", "core-runtime"),
            ("v1", "ConfigMap", "boundary-server"),
            ("v1", "ConfigMap", "app-manifest"),
            ("v1", "ConfigMap", "app-business-config"),
        ):
            self.api.delete(api_version, kind, name, ns)
        namespace = self.api.get("v1", "Namespace", ns, None)
        if namespace is not None:
            # Applying only retired=true also drops the identity labels owned by
            # this field manager. Permanent deletion must still verify ownership.
            previous = namespace.get("metadata", {}).get("labels", {})
            labels = {
                key: value for key, value in previous.items()
                if key.startswith(("omnia.", "app.kubernetes.io/"))
            }
            self.api.apply(
                {
                    "apiVersion": "v1",
                    "kind": "Namespace",
                    "metadata": {"name": ns, "labels": {**labels, "omnia.retired": "true"}},
                }
            )
        log.info("k8s_publication.retired", namespace=ns)

    def purge_retired_claims(self, project_id: UUID, owner_id: UUID, *, apply: bool) -> int:
        """Only the permanent deletion path can reclaim an already retired namespace's data."""
        ns = f"app-{project_id}"
        namespace = self.api.get("v1", "Namespace", ns, None)
        if namespace is None:
            return 0
        expected = {
            "app.kubernetes.io/managed-by": "omnia-orchestrator",
            "app.kubernetes.io/part-of": "max-app",
            "omnia.project-id": str(project_id),
            "omnia.owner-id": str(owner_id),
        }
        metadata = namespace["metadata"]
        labels = metadata.get("labels", {})
        # Older retire() used server-side apply with only omnia.retired.
        # Match the cold-backup census for that exact all-absent case. Partial
        # or conflicting ownership fails, and every claim must still match.
        legacy = not any(key in labels for key in expected)
        if (
            metadata.get("name") != ns or labels.get("omnia.retired") != "true"
            or metadata.get("deletionTimestamp")
            or labels.get("kubernetes.io/metadata.name", ns) != ns
            or (not legacy and not expected.items() <= labels.items())
        ):
            raise PublicationPlacementError("retired namespace identity is unconfirmed")
        for version, kind in (
            ("apps/v1", "Deployment"), ("apps/v1", "StatefulSet"), ("v1", "Pod"),
        ):
            if self.api.list_objects(version, kind, ns, ""):
                raise PublicationPlacementError("retired publication still has workloads")

        def identity(meta: dict[str, Any], kind: str) -> tuple[str, str, str]:
            name, uid, version_id = meta.get("name"), meta.get("uid"), meta.get("resourceVersion")
            if (
                meta.get("namespace") != ns
                or not expected.items() <= meta.get("labels", {}).items()
                or not isinstance(name, str) or not name or not isinstance(uid, str) or not uid
                or not isinstance(version_id, str) or not version_id
            ):
                raise PublicationPlacementError(f"retired {kind} identity is unconfirmed")
            return name, uid, version_id

        targets: list[tuple[str, str, str]] = []
        for claim in self.api.list_objects("v1", "PersistentVolumeClaim", ns, ""):
            meta = claim["metadata"]
            target = identity(meta, "claim")
            if not meta.get("deletionTimestamp"):
                targets.append(target)
        credentials = []
        for name, component in _RETIRED_SECRETS.items():
            metadata_only = self.api.secret_metadata(ns, name)
            if metadata_only is None:
                continue
            target = identity(metadata_only, "credential")
            if (
                target[0] != name or metadata_only.get("ownerReferences")
                or metadata_only["labels"].get("app.kubernetes.io/component") != component
            ):
                raise PublicationPlacementError("retired credential identity is unconfirmed")
            if not metadata_only.get("deletionTimestamp"):
                credentials.append(target)
        if apply:
            for target in targets:
                self.api.delete_owned("PersistentVolumeClaim", ns, *target)
            if self.api.list_objects("v1", "PersistentVolumeClaim", ns, ""):
                raise PublicationPlacementError("retired claims are still present")
            for target in credentials:
                self.api.delete_owned("Secret", ns, *target)
            if any(self.api.secret_metadata(ns, name) is not None for name in _RETIRED_SECRETS):
                raise PublicationPlacementError("retired credentials are still present")
        return len(targets)

    def prune_release_volumes(self, project_id: UUID, keep_release_id: str) -> list[str]:
        """Drop code claims of retired releases; data claims are never touched."""
        ns = f"app-{project_id}"
        removed: list[str] = []
        for claim in self.api.list_objects(
            "v1", "PersistentVolumeClaim", ns, "omnia.volume-kind=code"
        ):
            metadata = claim.get("metadata") or {}
            labels = metadata.get("labels") or {}
            if labels.get("omnia.release-id") == keep_release_id:
                continue
            self.api.delete("v1", "PersistentVolumeClaim", metadata["name"], ns)
            removed.append(metadata["name"])
        return removed

    def destroy(self, project_id: UUID) -> None:
        """Retire and drop every claim, data included. Only for an app that never
        went live (a failed or interrupted first publication): its seeded data is
        a copy of the source cell and must not shadow the next attempt's seed.
        The namespace itself stays (retired): the orchestrator's cluster role
        deliberately cannot delete namespaces."""
        ns = f"app-{project_id}"
        self.retire(project_id)
        for claim in self.api.list_objects(
            "v1", "PersistentVolumeClaim", ns, "app.kubernetes.io/managed-by=omnia-orchestrator"
        ):
            self.api.delete("v1", "PersistentVolumeClaim", claim["metadata"]["name"], ns)
        log.info("k8s_publication.destroyed", namespace=ns)

    def status(self, project_id: UUID) -> dict[str, Any]:
        ns = f"app-{project_id}"
        result: dict[str, Any] = {
            "namespace": ns,
            "present": False,
            "ready": {},
            "app_image": None,
            "release_id": None,
        }
        if self.api.get("v1", "Namespace", ns, None) is None:
            return result
        result["present"] = True
        for kind, name in (
            ("Deployment", "boundary"),
            ("Deployment", "app"),
            ("Deployment", "core"),
            ("StatefulSet", "project-postgres"),
        ):
            current = self.api.get("apps/v1", kind, name, ns) or {}
            status = current.get("status") or {}
            result["ready"][name] = int(status.get("readyReplicas") or 0) >= 1
            if name == "app":
                template = ((current.get("spec") or {}).get("template") or {}).get("spec") or {}
                containers = template.get("containers") or []
                result["app_image"] = containers[0].get("image") if containers else None
                labels = (current.get("metadata") or {}).get("labels") or {}
                result["release_id"] = labels.get("omnia.release-id")
        return result


__all__ = [
    "SEED_LINKS_SECRET",
    "SEED_MARKER",
    "ArtifactCapabilityStore",
    "KubernetesApi",
    "KubernetesClusterApi",
    "KubernetesPublishedRuntime",
    "PlacementResult",
    "PublicationPlacementError",
    "PublicationSpec",
    "SeedVolume",
    "artifact_capabilities",
    "build_objects",
    "ensure_release_image",
    "push_image",
]
