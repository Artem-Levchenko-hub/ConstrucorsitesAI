"""Kubernetes placement of published MAX apps — shapes and flow, no cluster needed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from yleum_orchestrator.core.project_machine import MachineManifest
from yleum_orchestrator.services import k8s_publication as kp
from yleum_orchestrator.services.project_database_credentials import ProjectDatabaseCredentials

PROJECT = UUID("6cd1e70b-55b8-4025-b703-63f6d51745a8")
OWNER = UUID("b2aec0fc-1dae-4498-8c49-8d655e24234c")


def _manifest() -> MachineManifest:
    return MachineManifest.model_validate(
        {
            "version": 1,
            "services": [
                {
                    "name": "web",
                    "argv": ["node", "server.js"],
                    "cwd": ".",
                    "readiness": {"port": 3000, "path": "/api/omnia/health", "timeout_seconds": 60},
                }
            ],
            "routes": [{"path": "/", "service": "web", "port": 3000}],
        }
    )


def _spec(**overrides: Any) -> kp.PublicationSpec:
    values: dict[str, Any] = dict(
        project_id=PROJECT,
        owner_id=OWNER,
        release_id="11111111-1111-4111-8111-111111111111",
        epoch=3,
        slug="kanareika-c31c55",
        public_host="kanareika-c31c55.apps.yleum.ru",
        manifest=_manifest(),
        app_image="registry.yleum.ru/apps/6cd1e70b:3",
        core_image="registry.yleum.ru/platform/max-public-core:abc",
        guard_image="registry.yleum.ru/platform/project-machine-guard:main",
        postgres_image="postgres@sha256:" + "4" * 64,
        redis_image="redis@sha256:" + "8" * 64,
        boundary_secret="s3cret",
        boundary_server_source="print('boundary')",
        runtime_env={"MAX_BOT_TOKEN": "bot-token"},
        business_config={"operator": {"legal_name": "ООО Ромашка"}},
        project_postgres_password="pg-app",
        project_credentials=ProjectDatabaseCredentials(
            "runtime" + "a" * 32, "migrator" + "b" * 32, "admin" + "c" * 32
        ),
        core_postgres_password="pg-core",
        core_runtime_password="synthetic-runtime-password-for-tests",
        seed_volumes=(
            kp.SeedVolume(
                kp.PROJECT_POSTGRES_DATA,
                "http://10.10.0.1:8003/internal/publication-artifacts/t1",
                True,
                1024,
            ),
            kp.SeedVolume(
                "/workspace", "http://10.10.0.1:8003/internal/publication-artifacts/t2", False, 2048
            ),
            kp.SeedVolume(
                "/root", "http://10.10.0.1:8003/internal/publication-artifacts/t3", False, 512
            ),
        ),
    )
    values.update(overrides)
    return kp.PublicationSpec(**values)


def _by(objects: list[dict[str, Any]], kind: str, name: str) -> dict[str, Any]:
    return next(o for o in objects if o["kind"] == kind and o["metadata"]["name"] == name)


def _container(workload: dict[str, Any], name: str) -> dict[str, Any]:
    return next(c for c in workload["spec"]["template"]["spec"]["containers"] if c["name"] == name)


@pytest.mark.parametrize("app_cpu_cores", [0.1, 0.25, 0.5, 1.0, 2.0])
@pytest.mark.parametrize("seeded", [False, True])
def test_small_app_cpu_reservation_includes_init_peak_without_lowering_caps(
    app_cpu_cores: float, seeded: bool,
) -> None:
    spec = _spec(app_cpu_cores=app_cpu_cores)
    if not seeded:
        spec = _spec(app_cpu_cores=app_cpu_cores, seed_volumes=())
    pods = {
        obj["metadata"]["name"]: obj["spec"]["template"]["spec"]
        for obj in kp.build_objects(spec)
        if obj["kind"] in {"Deployment", "StatefulSet"}
    }
    expected = {
        "app": min(200, int(app_cpu_cores * 500)),
        "core": 50,
        "core-postgres": 25,
        "project-postgres": 25,
        "redis": 10,
        "analytics-relay": 10,
        "boundary": 30,
    }
    effective = {}
    for name, pod in pods.items():
        running = sum(int(c["resources"]["requests"]["cpu"][:-1]) for c in pod["containers"])
        init_peak = max((
            int(c.get("resources", {}).get("requests", {}).get("cpu", "0m")[:-1])
            for c in pod.get("initContainers", [])
        ), default=0)
        effective[name] = max(running, init_peak)
    assert effective == expected
    assert sum(effective.values()) == 150 + min(200, int(app_cpu_cores * 500))
    expected_resources = {
        "app": ("512Mi", {"cpu": f"{int(app_cpu_cores * 1000)}m", "memory": "1024Mi"}),
        "core": ("256Mi", {"memory": "768Mi"}),
        "core-postgres": ("128Mi", {"memory": "512Mi"}),
        "project-postgres": ("128Mi", {"memory": "512Mi"}),
        "redis": ("32Mi", {"memory": "128Mi"}),
        "analytics-relay": ("16Mi", {"cpu": "100m", "memory": "64Mi"}),
        "boundary": ("64Mi", {"memory": "512Mi"}),
    }
    for name, (memory, limits) in expected_resources.items():
        resources = pods[name]["containers"][0]["resources"]
        assert resources["requests"]["memory"] == memory
        assert resources["limits"] == limits
    for init in pods["core"]["initContainers"]:
        assert init["resources"] == {
            "requests": {"cpu": "25m", "memory": "64Mi"},
            "limits": {"cpu": "500m", "memory": "256Mi"},
        }


def test_owner_capability_is_controller_bound_and_not_a_bot_credential() -> None:
    from yleum_orchestrator.services.owner_management_identity import owner_management_environment

    spec = _spec(app_env={"YLEUM_OWNER_PUBLICATION_ID": "forged", "OMNIA_PROJECT_ID": "forged"})
    app = _container(_by(kp.build_objects(spec), "Deployment", "app"), "app")
    env = {item["name"]: item.get("value") for item in app["env"]}
    expected = owner_management_environment(PROJECT, OWNER, spec.release_id, spec.runtime_env)
    assert all(env.get(key) == value for key, value in expected.items())
    assert env["OMNIA_PROJECT_ID"] == str(PROJECT)
    assert "MAX_BOT_TOKEN" not in env and "bot-token" not in env.values()


@pytest.mark.parametrize("previously_connected", [False, True])
def test_absent_bot_retains_controller_binding_and_strips_forged_or_revoked_keys(
    previously_connected: bool,
) -> None:
    stale_keys = {
        "YLEUM_OWNER_ASSERTION_KEY": "forged-owner-key",
        "YLEUM_BUSINESS_ANALYTICS_KEY": "forged-analytics-key",
    }
    if previously_connected:
        connected = _container(_by(kp.build_objects(_spec()), "Deployment", "app"), "app")
        connected_env = {item["name"]: item.get("value") for item in connected["env"]}
        stale_keys = {key: connected_env[key] for key in stale_keys}
        assert all(stale_keys.values())
    spec = _spec(runtime_env={}, app_env={
        **stale_keys,
        "YLEUM_OWNER_PROJECT_ID": "forged-project",
        "YLEUM_OWNER_ID": "forged-owner",
        "YLEUM_OWNER_PUBLICATION_ID": "forged-release",
    })
    app = _container(_by(kp.build_objects(spec), "Deployment", "app"), "app")
    env = {item["name"]: item.get("value") for item in app["env"]}
    assert env["YLEUM_OWNER_PROJECT_ID"] == str(PROJECT)
    assert env["YLEUM_OWNER_ID"] == str(OWNER)
    assert env["YLEUM_OWNER_PUBLICATION_ID"] == "11111111-1111-4111-8111-111111111111"
    assert "YLEUM_OWNER_ASSERTION_KEY" not in env
    assert "YLEUM_BUSINESS_ANALYTICS_KEY" not in env
    assert "MAX_BOT_TOKEN" not in env and "bot-token" not in env.values()
    assert not set(stale_keys.values()).intersection(env.values())


def test_build_objects_places_one_app_per_namespace_behind_the_boundary() -> None:
    objects = kp.build_objects(_spec())
    kinds = [(o["kind"], o["metadata"]["name"]) for o in objects]

    assert kinds[0] == ("Namespace", "app-6cd1e70b-55b8-4025-b703-63f6d51745a8")
    assert all(
        o["metadata"].get("namespace") == "app-6cd1e70b-55b8-4025-b703-63f6d51745a8"
        for o in objects[1:]
    )
    assert (
        ("Deployment", "app") in kinds
        and ("Deployment", "core") in kinds
        and ("Deployment", "boundary") in kinds
    )
    assert ("StatefulSet", "project-postgres") in kinds and (
        "StatefulSet",
        "core-postgres",
    ) in kinds

    ingress = _by(objects, "Ingress", "public")
    assert ingress["metadata"]["annotations"] == {
        "cert-manager.io/cluster-issuer": "letsencrypt-prod"
    }
    assert ingress["spec"]["rules"][0]["host"] == "kanareika-c31c55.apps.yleum.ru"
    assert ingress["spec"]["rules"][0]["http"]["paths"][0]["backend"]["service"] == {
        "name": "boundary",
        "port": {"number": 3000},
    }
    assert ingress["spec"]["tls"] == [
        {"hosts": ["kanareika-c31c55.apps.yleum.ru"], "secretName": "public-tls"}
    ]


def test_wildcard_tls_mode_publishes_the_ingress_without_a_certificate_of_its_own() -> None:
    """Edge wildcard mode: no cert-manager Certificate, no per-host secret — Traefik
    terminates TLS with its default certificate (the distributed wildcard). The
    ACME solver policy stays so pre-switch certificates renew and a rollback works."""
    objects = kp.build_objects(_spec(tls_mode="wildcard"))
    ingress = _by(objects, "Ingress", "public")

    assert "annotations" not in ingress["metadata"]
    assert ingress["spec"]["tls"] == [{"hosts": ["kanareika-c31c55.apps.yleum.ru"]}]
    assert ingress["spec"]["rules"][0]["host"] == "kanareika-c31c55.apps.yleum.ru"
    assert ingress["spec"]["ingressClassName"] == "traefik"
    policies = {o["metadata"]["name"] for o in objects if o["kind"] == "NetworkPolicy"}
    assert "acme-solver" in policies
    # the default mode is unchanged: per-host Certificate through cert-manager
    default = _by(kp.build_objects(_spec()), "Ingress", "public")
    assert default["metadata"]["annotations"] == {
        "cert-manager.io/cluster-issuer": "letsencrypt-prod"
    }
    assert default["spec"]["tls"][0]["secretName"] == "public-tls"


def test_boundary_gets_docker_config_and_publication_marker() -> None:
    objects = kp.build_objects(_spec())
    config = json.loads(_by(objects, "Secret", "boundary-config")["stringData"]["config.json"])

    assert config == {
        "publication_marker": hashlib.sha256(_spec().release_id.encode()).hexdigest(),
        "secret": "s3cret",
        "project_id": str(PROJECT),
        "epoch": 3,
        "core_host": "core",
        "machine_host": "app",
        "routes": [{"path": "/", "service": "web", "port": 3000}],
        "public_mode": True,
        "bounded_workers": True,
        "public_origin": "https://kanareika-c31c55.apps.yleum.ru",
    }
    boundary = _container(_by(objects, "Deployment", "boundary"), "boundary")
    assert boundary["command"] == ["python3", "/run/omnia-boundary/server.py"]
    assert boundary["securityContext"]["readOnlyRootFilesystem"] is True
    assert _by(objects, "ConfigMap", "boundary-server")["data"]["server.py"] == "print('boundary')"


def test_core_runs_compiled_command_with_business_config_and_runtime_env() -> None:
    objects = kp.build_objects(_spec())
    core = _container(_by(objects, "Deployment", "core"), "core")
    env = {item["name"]: item for item in core["env"]}

    assert core["command"] == list(kp._PUBLIC_CORE_COMMAND)
    assert env["MAX_BOT_TOKEN"]["value"] == "bot-token"
    assert env["OMNIA_PUBLIC_APP_ORIGIN"]["value"] == "https://kanareika-c31c55.apps.yleum.ru"
    assert env["NODE_ENV"]["value"] == "production"
    assert env["AUTH_SECRET"]["valueFrom"]["secretKeyRef"] == {
        "name": "core-config",
        "key": "AUTH_SECRET",
    }
    assert env["DATABASE_URL"]["valueFrom"]["secretKeyRef"] == {
        "name": "core-runtime",
        "key": "DATABASE_URL",
    }
    mount = next(m for m in core["volumeMounts"] if m["name"] == "business-config")
    assert mount["mountPath"] == "/app/omnia-business-config.json"
    secret = _by(objects, "Secret", "core-config")["stringData"]
    assert json.loads(secret["omnia-business-config.json"]) == {
        "operator": {"legal_name": "ООО Ромашка"}
    }
    assert secret["DATABASE_URL"] == "postgresql://postgres:pg-core@core-postgres:5432/postgres"


@pytest.mark.parametrize(
    ("component", "targets"),
    [("app", [("project-postgres", 5432)]), ("boundary", [("core", 3000), ("app", 3000)])],
)
def test_sandbox_startup_checks_its_own_dependencies_before_readiness(component, targets) -> None:
    from unittest.mock import call, patch

    spec = _spec(app_env={"PGHOST": "ignored.invalid", "PGPORT": "9999"})
    objects = kp.build_objects(spec)
    container = _container(_by(objects, "Deployment", component), component)
    startup = container["startupProbe"]
    command = startup["exec"]["command"]
    assert command[:4] == ["python3", "-I", "-S", "-c"]
    with patch("sys.argv", ["-c", *command[5:]]), patch("socket.create_connection") as connect:
        exec(command[4], {})
        assert connect.call_args_list == [call(target, timeout=2) for target in targets]
        assert connect.return_value.close.call_count == len(targets)
        connect.side_effect = OSError("dependency unreachable")
        with pytest.raises(OSError, match="unreachable"):
            exec(command[4], {})
    assert startup["timeoutSeconds"] < startup["periodSeconds"]
    assert 120 <= startup["periodSeconds"] * startup["failureThreshold"] < 600
    assert "startupProbe" not in _container(_by(objects, "Deployment", "core"), "core")


def test_app_machine_is_seeded_from_warm_artifacts_and_supervised() -> None:
    objects = kp.build_objects(_spec())
    app = _by(objects, "Deployment", "app")
    container = _container(app, "app")
    inits = app["spec"]["template"]["spec"]["initContainers"]

    assert container["command"] == ["python3", "/omnia/supervisor.py"]
    assert container["readinessProbe"]["httpGet"] == {"path": "/api/omnia/health", "port": 3000}
    mounts = [m["mountPath"] for m in container["volumeMounts"]]
    assert set(mounts) >= {"/workspace", "/root", "/omnia", "/run/omnia-logs"}
    # parents mount before children (the disposable Next cache lives inside /workspace)
    assert mounts.index("/workspace") < mounts.index("/workspace/.next/cache")
    # every seed link is read from the seed-links Secret, never inlined in the template
    links = _by(objects, "Secret", "seed-links")["stringData"]
    assert sorted(links.values()) == [
        "http://10.10.0.1:8003/internal/publication-artifacts/t1",
        "http://10.10.0.1:8003/internal/publication-artifacts/t2",
        "http://10.10.0.1:8003/internal/publication-artifacts/t3",
    ]
    assert [c["env"][0]["valueFrom"]["secretKeyRef"]["name"] for c in inits] == [
        "seed-links",
        "seed-links",
    ]
    assert all(c["env"][0]["valueFrom"]["secretKeyRef"]["key"] in links for c in inits)
    # a seed is applied once per claim and survives pod restarts; a torn seed is redone
    assert all(kp.SEED_MARKER in c["command"][2] and "find /seed" in c["command"][2] for c in inits)
    env = {item["name"]: item for item in container["env"]}
    assert env["DATABASE_URL"]["valueFrom"]["secretKeyRef"] == {
        "name": "app-config",
        "key": "DATABASE_URL",
    }
    assert env["PORT"]["value"] == "3000"
    assert env["PGHOST"]["value"] == "project-postgres"
    manifest_map = _by(objects, "ConfigMap", "app-manifest")["data"]
    assert json.loads(manifest_map["order.json"]) == ["web"]
    assert "supervisor.py" in manifest_map and "manifest.json" in manifest_map


def test_code_claims_carry_the_release_and_data_claims_do_not() -> None:
    spec = _spec(
        seed_volumes=(
            kp.SeedVolume("/workspace", "http://10.10.0.1:8003/x/1", False, 2048),
            kp.SeedVolume("/data/uploads", None, True, 1),
        )
    )
    objects = kp.build_objects(spec)
    claims = {o["metadata"]["name"]: o for o in objects if o["kind"] == "PersistentVolumeClaim"}

    assert sorted(claims) == sorted(
        [
            "code-11111111-" + hashlib.sha256(b"/workspace").hexdigest()[:8],
            "data-" + hashlib.sha256(b"/data/uploads").hexdigest()[:8],
        ]
    )
    kinds = {name: c["metadata"]["labels"]["omnia.volume-kind"] for name, c in claims.items()}
    assert set(kinds.values()) == {"code", "data"}
    app = _by(objects, "Deployment", "app")
    volumes = {v["name"]: v for v in app["spec"]["template"]["spec"]["volumes"]}
    assert all(name in volumes and "persistentVolumeClaim" in volumes[name] for name in claims)
    # an existing data claim is mounted without any seeding step
    inits = app["spec"]["template"]["spec"]["initContainers"]
    assert len(inits) == 1 and inits[0]["volumeMounts"][0]["name"].startswith("code-")
    assert _by(objects, "Secret", "seed-links")["stringData"] == {
        "seed-" + hashlib.sha256(b"/workspace").hexdigest()[:12]: "http://10.10.0.1:8003/x/1"
    }


def test_project_postgres_is_seeded_once_and_owned_by_postgres_uid() -> None:
    objects = kp.build_objects(_spec())
    pg = _by(objects, "StatefulSet", "project-postgres")
    init = pg["spec"]["template"]["spec"]["initContainers"]

    assert len(init) == 2
    script = init[0]["command"][2]
    assert kp.SEED_MARKER in script  # durable: never re-seed live business data
    assert "chown -R 70:70 /seed" in script
    assert init[0]["env"][0]["valueFrom"]["secretKeyRef"]["name"] == "seed-links"
    hba = init[1]
    assert hba["name"] == "project-postgres-hba"
    assert hba["securityContext"]["runAsUser"] == 70
    assert "/omnia/project-role-bootstrap/pg_hba.conf" in hba["command"][2]
    rules = _by(objects, "Secret", "project-role-bootstrap")["stringData"]["pg_hba.conf"]
    assert "host postgres postgres samenet" not in rules
    assert "host all all 0.0.0.0/0 reject" in rules
    assert (
        pg["spec"]["volumeClaimTemplates"][0]["spec"]["resources"]["requests"]["storage"] == "5Gi"
    )
    core_pg = _by(objects, "StatefulSet", "core-postgres")
    assert core_pg["spec"]["template"]["spec"]["initContainers"] == []
    # both databases start through the image entrypoint (initdb only when empty);
    # the self-initialising core database owns a subdirectory of its claim
    pg_env = {e["name"]: e.get("value") for e in _container(pg, "postgres")["env"]}
    core_env = {e["name"]: e.get("value") for e in _container(core_pg, "postgres")["env"]}
    assert pg_env["PGDATA"] == kp.PROJECT_POSTGRES_DATA
    assert core_env["PGDATA"] == kp.PROJECT_POSTGRES_DATA + "/pgdata"
    assert "command" not in _container(pg, "postgres")
    assert _container(pg, "postgres")["args"] == [
        "postgres",
        "-c",
        "listen_addresses=*",
        "-c",
        "unix_socket_directories=/tmp,/var/run/postgresql",
        "-c",
        "hba_file=" + kp.PROJECT_POSTGRES_DATA + "/pg_hba.conf",
    ]
    redis = _container(_by(objects, "Deployment", "redis"), "redis")
    assert redis["securityContext"]["runAsUser"] == 999  # no gosu, no capabilities needed
    # warm update: no postgres artifact → no seeding step, data stays
    warm = kp.build_objects(
        _spec(seed_volumes=(kp.SeedVolume("/workspace", "http://10.10.0.1:8003/x", False, 1),))
    )
    warm_init = _by(warm, "StatefulSet", "project-postgres")["spec"]["template"]["spec"][
        "initContainers"
    ]
    assert [item["name"] for item in warm_init] == ["project-postgres-hba"]


@pytest.mark.parametrize("override", [None, "-c jit=on"])
def test_only_guest_connections_default_to_no_jit(override: str | None) -> None:
    objects = kp.build_objects(_spec(app_env={"PGOPTIONS": override} if override else {}))
    guest = _container(_by(objects, "Deployment", "app"), "app")
    assert [e["value"] for e in guest["env"] if e["name"] == "PGOPTIONS"] == [
        override or "-c jit=off"
    ]
    core = _container(_by(objects, "Deployment", "core"), "core")
    assert not any(e["name"] == "PGOPTIONS" for e in core["env"])


def test_network_is_default_deny_with_explicit_paths() -> None:
    objects = kp.build_objects(_spec())
    policies = {o["metadata"]["name"]: o for o in objects if o["kind"] == "NetworkPolicy"}

    assert policies["default-deny"]["spec"] == {
        "podSelector": {},
        "policyTypes": ["Ingress", "Egress"],
    }
    boundary = policies["boundary"]["spec"]
    assert boundary["ingress"][0]["from"] == [
        {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}}}
    ]
    app_targets = [
        e["to"][0]["podSelector"]["matchLabels"]["app.kubernetes.io/component"]
        for e in policies["app"]["spec"]["egress"]
        if "app.kubernetes.io/component" in e["to"][0].get("podSelector", {}).get("matchLabels", {})
    ]
    assert app_targets == ["project-postgres", "analytics-relay"]
    core_egress = policies["core"]["spec"]["egress"]
    assert any("ipBlock" in e["to"][0] and e["ports"] == [{"port": 443}] for e in core_egress)
    # the ACME solver pod must stay reachable for Traefik, or no certificate is issued
    solver = policies["acme-solver"]["spec"]
    assert solver["podSelector"] == {"matchLabels": {"acme.cert-manager.io/http01-solver": "true"}}
    assert solver["policyTypes"] == ["Ingress"]
    assert solver["ingress"] == [{"ports": [{"port": 8089}]}]
    # seeding init containers reach the orchestrator's artifact links, nothing else outside
    app_egress = policies["app"]["spec"]["egress"]
    assert {"to": [{"ipBlock": {"cidr": "10.10.0.1/32"}}], "ports": [{"port": 8003}]} in app_egress


class FakeApi:
    def __init__(
        self,
        *,
        health_status: int = 200,
        exec_output: str = "",
        pod: str | None = "project-postgres-0",
    ) -> None:
        self.applied: list[dict[str, Any]] = []
        self.deleted: list[tuple[str, str, str, str | None]] = []
        self.waited: list[tuple[str, str]] = []
        self.execs: list[list[str]] = []
        self.health_status = health_status
        self.exec_output = exec_output
        self.pod = pod
        self.objects: dict[tuple[str, str, str | None], dict[str, Any]] = {}

    def apply(self, obj: dict[str, Any]) -> None:
        self.applied.append(obj)
        self.objects[(obj["kind"], obj["metadata"]["name"], obj["metadata"].get("namespace"))] = obj

    def delete(self, api_version: str, kind: str, name: str, namespace: str | None) -> None:
        self.deleted.append((api_version, kind, name, namespace))

    def scale_deployment(
        self, name: str, namespace: str, replicas: int, *, resource_version: str | None = None
    ) -> None:
        key = ("Deployment", name, namespace)
        item = json.loads(json.dumps(self.objects[key]))
        assert resource_version == item["metadata"].get("resourceVersion")
        item["spec"]["replicas"] = replicas
        self.objects[key] = item

    def wait_ready(self, kind: str, name: str, namespace: str, timeout_seconds: float) -> None:
        self.waited.append((kind, name))

    def exec(
        self,
        namespace: str,
        pod: str,
        command: list[str],
        *,
        container: str | None = None,
        timeout_seconds: float = 60,
    ) -> tuple[int, str]:
        self.execs.append(command)
        return (0 if self.exec_output else 1), self.exec_output

    def pod_name(self, namespace: str, selector: dict[str, str]) -> str | None:
        return self.pod

    def proxy_get(
        self, namespace: str, service: str, port: int, path: str, *, timeout_seconds: float = 20
    ) -> tuple[int, bytes]:
        return self.health_status, b"{}"

    def get(
        self, api_version: str, kind: str, name: str, namespace: str | None
    ) -> dict[str, Any] | None:
        return self.objects.get((kind, name, namespace))

    def list_objects(
        self, api_version: str, kind: str, namespace: str | None, label_selector: str
    ) -> list[dict[str, Any]]:
        key, _, value = label_selector.partition("=")
        return [
            obj
            for (obj_kind, _, obj_ns), obj in self.objects.items()
            if obj_kind == kind
            and obj_ns == namespace
            and (not label_selector or (obj["metadata"].get("labels") or {}).get(key) == value)
        ]


def test_storage_failure_never_starts_database_bootstrap_or_exposes_app(monkeypatch):
    api = FakeApi()

    def unavailable(kind, name, namespace, timeout):
        assert (kind, name) == ("StatefulSet", "core-postgres")
        raise kp.PublicationPlacementError("storage unavailable")

    monkeypatch.setattr(api, "wait_ready", unavailable)
    with pytest.raises(kp.PublicationPlacementError, match="storage unavailable"):
        kp.KubernetesPublishedRuntime(api).publish(_spec())
    assert ("Service", "core", f"app-{PROJECT}") in api.objects
    assert ("Deployment", "core", f"app-{PROJECT}") not in api.objects
    assert not any(obj["kind"] == "Ingress" for obj in api.applied)


def test_publish_waits_data_before_app_before_probing() -> None:
    api = FakeApi()
    result = kp.KubernetesPublishedRuntime(api).publish(_spec())

    assert result.namespace == "app-6cd1e70b-55b8-4025-b703-63f6d51745a8"
    assert [o["kind"] for o in api.applied][:2] == ["Namespace", "Secret"]
    assert api.waited == [
        ("StatefulSet", "core-postgres"),
        ("Deployment", "redis"),
        ("Deployment", "core"),
        ("StatefulSet", "project-postgres"),
        ("Deployment", "app"),
        ("Deployment", "analytics-relay"),
        ("Deployment", "boundary"),
    ]


def test_publish_fails_closed_when_the_boundary_does_not_answer() -> None:
    api = FakeApi(health_status=503)
    with pytest.raises(kp.PublicationPlacementError, match="HTTP 503"):
        kp.KubernetesPublishedRuntime(api, ready_timeout_seconds=0.5).publish(_spec())
    assert not any(obj["kind"] == "Ingress" for obj in api.applied)


def test_boundary_wait_only_retries_the_read_before_exposing_ingress(monkeypatch):
    from kubernetes.client.exceptions import ApiException

    api = FakeApi()
    waits = []
    replies = iter([ApiException(status=502), TimeoutError(), 503, 200])

    def probe(*args, **kwargs):
        assert not any(obj["kind"] == "Ingress" for obj in api.applied)
        value = next(replies)
        if isinstance(value, Exception):
            raise value
        return value, b""

    monkeypatch.setattr(api, "proxy_get", probe)
    monkeypatch.setattr(kp.time, "sleep", waits.append)
    kp.KubernetesPublishedRuntime(api).publish(_spec())
    assert waits == [1, 2, 4]
    assert api.applied[-1]["kind"] == "Ingress"
    assert len(api.applied) == len(api.objects)


def test_boundary_denial_is_terminal_and_preserves_safe_evidence(monkeypatch):
    from kubernetes.client.exceptions import ApiException

    from yleum_orchestrator.services.publication_http_diagnostics import (
        capture_boundary_http_failure,
        http_failure_from_exception,
    )
    from yleum_orchestrator.services.publication_trace import reason_code

    api = FakeApi()

    def denied(*args, **kwargs):
        error = ApiException(status=403, reason="private")
        capture_boundary_http_failure(error)
        raise error

    monkeypatch.setattr(api, "proxy_get", denied)
    monkeypatch.setattr(kp.time, "sleep", lambda _: pytest.fail("unexpected retry"))
    with pytest.raises(kp.BoundaryReadinessError) as caught:
        kp.KubernetesPublishedRuntime(api).publish(_spec())
    assert "private" not in str(caught.value)
    assert reason_code(caught.value) == "boundary_unavailable"
    assert http_failure_from_exception(caught.value)["status"] == 403
    assert not any(obj["kind"] == "Ingress" for obj in api.applied)


def test_wildcard_publish_requires_the_edge_certificate_in_the_cluster() -> None:
    """Without the distributed wildcard the app would go live behind Traefik's
    self-signed default certificate: refuse before anything is applied."""
    api = FakeApi()
    with pytest.raises(kp.PublicationPlacementError, match="kube-system/wildcard-yleum"):
        kp.KubernetesPublishedRuntime(api).publish(_spec(tls_mode="wildcard"))
    assert api.applied == []

    api.apply(
        {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "wildcard-yleum", "namespace": "kube-system"},
            "type": "kubernetes.io/tls",
            "data": {"tls.crt": "Y2VydA==", "tls.key": "a2V5"},
        }
    )
    result = kp.KubernetesPublishedRuntime(api).publish(_spec(tls_mode="wildcard"))
    assert result.public_host == "kanareika-c31c55.apps.yleum.ru"
    ingress = api.objects[("Ingress", "public", f"app-{PROJECT}")]
    assert "secretName" not in ingress["spec"]["tls"][0]
    # cert-manager mode never looks for the wildcard
    kp.KubernetesPublishedRuntime(FakeApi()).publish(_spec())


def test_schema_digest_ignores_restriction_keys_and_comments() -> None:
    dump = "\\restrict abc\n-- comment\nCREATE TABLE t (id int);\n\\unrestrict abc\n"
    api = FakeApi(exec_output=dump)
    digest = kp.KubernetesPublishedRuntime(api).schema_digest("app-x", "pw")

    assert digest == hashlib.sha256(b"CREATE TABLE t (id int);").hexdigest()
    assert api.execs[0][2:4] == ["pg_dumpall", "--schema-only"]
    assert api.execs[0][api.execs[0].index("-h") + 1] == "/tmp,/var/run/postgresql"
    assert "PGPASSWORD" not in str(api.execs[0])
    assert api.execs[0][-3:] == ["/tmp,/var/run/postgresql", "-U", "postgres"]


def test_schema_digest_needs_a_postgres_pod() -> None:
    with pytest.raises(kp.PublicationPlacementError, match="requires postgres"):
        kp.KubernetesPublishedRuntime(FakeApi(pod=None)).schema_digest("app-x", "pw")


def test_retire_removes_ingress_and_workloads_but_keeps_volumes() -> None:
    api = FakeApi()
    api.apply({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": f"app-{PROJECT}"}})
    kp.KubernetesPublishedRuntime(api).retire(PROJECT)

    kinds = {(kind, name) for _, kind, name, _ in api.deleted}
    assert (
        ("Ingress", "public") in kinds
        and ("Deployment", "app") in kinds
        and ("StatefulSet", "project-postgres") in kinds
    )
    assert not any(kind == "PersistentVolumeClaim" for _, kind, _, _ in api.deleted)
    assert not any(kind == "Namespace" for _, kind, _, _ in api.deleted)
    assert api.applied[-1]["metadata"]["labels"] == {"omnia.retired": "true"}


def test_permanent_secret_transport_uses_metadata_only_and_exact_preconditions():
    from unittest.mock import Mock

    api = object.__new__(kp.KubernetesClusterApi)
    api._api_client = Mock()
    api._dynamic = Mock()
    api._api_client.call_api.return_value = {
        "kind": "PartialObjectMetadata", "metadata": {"name": "app-config"},
    }
    ns = f"app-{PROJECT}"
    assert api.secret_metadata(ns, "app-config") == {"name": "app-config"}
    request = api._api_client.call_api.call_args
    assert request.args == (f"/api/v1/namespaces/{ns}/secrets/app-config", "GET")
    assert "as=PartialObjectMetadata" in request.kwargs["header_params"]["Accept"]
    api.delete_owned("Secret", ns, "app-config", "abc", "22")
    call = api._dynamic.resources.get.return_value.delete.call_args
    assert call.kwargs["body"]["preconditions"] == {"uid": "abc", "resourceVersion": "22"}
    with pytest.raises(kp.PublicationPlacementError):
        api.delete_owned("Secret", ns, "wildcard", "abc", "22")
    assert api._dynamic.resources.get.return_value.delete.call_count == 1


@pytest.mark.parametrize("legacy", [False, True])
def test_permanent_cleanup_requires_bound_retired_namespace_and_exact_claim_receipt(
    legacy: bool,
) -> None:
    ns = f"app-{PROJECT}"
    deleted = []

    class Claims(FakeApi):
        def secret_metadata(self, namespace, name):
            assert name != "wildcard"
            return (self.get("v1", "Secret", name, namespace) or {}).get("metadata")

        def delete_owned(self, kind, namespace, name, uid, resource_version):
            deleted.append((kind, namespace, name, uid, resource_version))

    api = Claims()
    runtime = kp.KubernetesPublishedRuntime(api)
    assert runtime.purge_retired_claims(PROJECT, OWNER, apply=True) == 0
    api.apply({"kind": "Namespace", "metadata": {
        "name": ns, "labels": kp._labels(_spec(), "namespace"),
    }})
    api.apply({"kind": "PersistentVolumeClaim", "metadata": {
        "namespace": ns, "name": "data", "labels": kp._stable_labels(_spec(), "app"),
        "uid": "uid", "resourceVersion": "9",
    }})
    with pytest.raises(kp.PublicationPlacementError, match="namespace identity"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    runtime.retire(PROJECT)
    namespace = api.objects["Namespace", ns, None]["metadata"]
    if legacy:
        namespace["labels"] = {"kubernetes.io/metadata.name": ns, "omnia.retired": "true"}
    else:
        assert namespace["labels"]["omnia.project-id"] == str(PROJECT)
    original = namespace["labels"]
    namespace["labels"] = {"omnia.retired": "true", "omnia.project-id": str(PROJECT)}
    with pytest.raises(kp.PublicationPlacementError, match="namespace identity"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    namespace["labels"] = original
    assert runtime.purge_retired_claims(PROJECT, OWNER, apply=False) == 1
    api.apply({"kind": "Pod", "metadata": {"namespace": ns, "name": "old"}})
    with pytest.raises(kp.PublicationPlacementError, match="workloads"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    del api.objects["Pod", "old", ns]
    api.apply({"kind": "PersistentVolumeClaim", "metadata": {"namespace": ns, "name": "foreign"}})
    with pytest.raises(kp.PublicationPlacementError, match="claim identity"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    del api.objects["PersistentVolumeClaim", "foreign", ns]
    api.apply({"kind": "Secret", "metadata": {"namespace": ns, "name": "wildcard"}})
    credential = {
        "namespace": ns, "name": "app-config", "uid": "secret-uid", "resourceVersion": "17",
    }
    api.apply({"kind": "Secret", "metadata": credential})
    with pytest.raises(kp.PublicationPlacementError, match="credential identity"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    credential["labels"] = kp._stable_labels(_spec(), "app")
    assert not deleted
    with pytest.raises(kp.PublicationPlacementError, match="still present"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    assert deleted == [("PersistentVolumeClaim", ns, "data", "uid", "9")]
    del api.objects["PersistentVolumeClaim", "data", ns]
    with pytest.raises(kp.PublicationPlacementError, match="credentials are still present"):
        runtime.purge_retired_claims(PROJECT, OWNER, apply=True)
    assert deleted[-1] == ("Secret", ns, "app-config", "secret-uid", "17")
    del api.objects["Secret", "app-config", ns]
    assert runtime.purge_retired_claims(PROJECT, OWNER, apply=True) == 0


def test_next_release_never_touches_immutable_claim_specs() -> None:
    """A StatefulSet's claim template and a data claim must be byte-identical across
    releases: the API refuses any other StatefulSet update (HTTP 422) — seen live."""
    first = kp.build_objects(
        _spec(
            release_id="11111111-aaaa-4111-8111-111111111111",
            epoch=3,
            seed_volumes=(
                kp.SeedVolume(kp.PROJECT_POSTGRES_DATA, "http://a/pg", True, 5_000_000),
                kp.SeedVolume("/data/uploads", "http://a/up", True, 900_000_000),
                kp.SeedVolume("/workspace", "http://a/ws", False, 1),
            ),
        )
    )
    second = kp.build_objects(
        _spec(
            release_id="22222222-bbbb-4222-8222-222222222222",
            epoch=4,
            seed_volumes=(
                kp.SeedVolume("/data/uploads", None, True, 0),  # warm: mounted, not seeded
                kp.SeedVolume("/workspace", "http://b/ws", False, 1),
            ),
        )
    )
    for name in ("project-postgres", "core-postgres"):
        assert (
            _by(first, "StatefulSet", name)["spec"]["volumeClaimTemplates"]
            == _by(second, "StatefulSet", name)["spec"]["volumeClaimTemplates"]
        )
        assert (
            _by(first, "StatefulSet", name)["spec"]["selector"]
            == _by(second, "StatefulSet", name)["spec"]["selector"]
        )
    data_name = "data-" + hashlib.sha256(b"/data/uploads").hexdigest()[:8]
    assert _by(first, "PersistentVolumeClaim", data_name) == _by(
        second, "PersistentVolumeClaim", data_name
    )
    assert _by(first, "PersistentVolumeClaim", data_name)["spec"]["resources"] == {
        "requests": {"storage": "10Gi"}
    }
    for kind, name in (("Deployment", "app"), ("Deployment", "core"), ("Deployment", "boundary")):
        assert (
            _by(first, kind, name)["spec"]["selector"]
            == _by(second, kind, name)["spec"]["selector"]
        )


def test_prune_release_volumes_drops_only_other_releases_code_claims() -> None:
    api = FakeApi()
    for obj in kp.build_objects(_spec(release_id="11111111-aaaa-4111-8111-111111111111")):
        api.apply(obj)
    for obj in kp.build_objects(_spec(release_id="22222222-bbbb-4222-8222-222222222222")):
        api.apply(obj)
    api.apply(
        {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {
                "name": "data-deadbeef",
                "namespace": f"app-{PROJECT}",
                "labels": {"omnia.volume-kind": "data", "omnia.release-id": "11111111-aaaa"},
            },
        }
    )
    removed = kp.KubernetesPublishedRuntime(api).prune_release_volumes(
        PROJECT, "22222222-bbbb-4222-8222-222222222222"
    )

    assert sorted(removed) == sorted(n for n in removed if n.startswith("code-11111111-"))
    assert len(removed) == 2  # /workspace and /root of the retired release
    assert not any(name.startswith("data-") for name in removed)


def test_destroy_drops_data_claims_too_but_never_the_namespace() -> None:
    api = FakeApi()
    for obj in kp.build_objects(_spec()):
        api.apply(obj)
    api.apply(  # what the StatefulSet's claim template materialises
        {
            "apiVersion": "v1",
            "kind": "PersistentVolumeClaim",
            "metadata": {
                "name": "data-project-postgres-0",
                "namespace": f"app-{PROJECT}",
                "labels": {"app.kubernetes.io/managed-by": "omnia-orchestrator"},
            },
        }
    )
    kp.KubernetesPublishedRuntime(api).destroy(PROJECT)

    claims = sorted(name for _, kind, name, _ in api.deleted if kind == "PersistentVolumeClaim")
    assert "data-project-postgres-0" in claims and any(n.startswith("code-") for n in claims)
    assert not any(kind == "Namespace" for _, kind, _, _ in api.deleted)
    assert ("Ingress", "public") in {(kind, name) for _, kind, name, _ in api.deleted}


def test_status_reports_the_serving_app_image_and_release() -> None:
    api = FakeApi()
    for obj in kp.build_objects(_spec()):
        api.apply(obj)
    app = api.objects[("Deployment", "app", f"app-{PROJECT}")]
    app["status"] = {"readyReplicas": 1}
    status = kp.KubernetesPublishedRuntime(api).status(PROJECT)

    assert status["present"] and status["ready"]["app"] and not status["ready"]["core"]
    assert status["app_image"] == "registry.yleum.ru/apps/6cd1e70b:3"
    assert status["release_id"] == "11111111-1111-4111-8111-111111111111"
    assert kp.KubernetesPublishedRuntime(FakeApi()).status(PROJECT)["present"] is False


def test_capability_links_are_single_use_and_expire(tmp_path: Path) -> None:
    artifact = tmp_path / "a.tar"
    artifact.write_bytes(b"tar")
    store = kp.ArtifactCapabilityStore(ttl_seconds=100, uses=2)
    token = store.issue(artifact)

    assert store.resolve(token) == artifact
    assert store.resolve(token) == artifact
    assert store.resolve(token) is None
    assert store.resolve("nope") is None

    expiring = kp.ArtifactCapabilityStore(ttl_seconds=0.0)
    token = expiring.issue(artifact)
    assert expiring.resolve(token) is None
    with pytest.raises(kp.PublicationPlacementError):
        store.issue(tmp_path / "missing.tar")


def test_push_image_tags_then_pushes_and_surfaces_registry_errors() -> None:
    class Image:
        def __init__(self) -> None:
            self.tags: list[tuple[str, str]] = []

        def tag(self, repository: str, tag: str) -> None:
            self.tags.append((repository, tag))

    class Images:
        def __init__(self, lines: list[dict[str, Any]]) -> None:
            self.image = Image()
            self.lines = lines
            self.pushed: list[tuple[str, str]] = []

        def get(self, image_id: str) -> Image:
            return self.image

        def push(self, repository: str, tag: str, stream: bool, decode: bool, auth_config: Any):
            self.pushed.append((repository, tag))
            yield from self.lines

    class Client:
        def __init__(self, lines: list[dict[str, Any]]) -> None:
            self.images = Images(lines)

    ok = Client([{"status": "Pushed"}])
    ref = kp.push_image(
        ok, "sha256:abc", "registry.yleum.ru/apps/p", "3", auth={"username": "max", "password": "x"}
    )
    assert ref == "registry.yleum.ru/apps/p:3"
    assert ok.images.image.tags == [("registry.yleum.ru/apps/p", "3")]
    assert ok.images.pushed == [("registry.yleum.ru/apps/p", "3")]

    bad = Client([{"error": "denied"}])
    with pytest.raises(kp.PublicationPlacementError, match="denied"):
        kp.push_image(bad, "sha256:abc", "registry.yleum.ru/apps/p", "3", auth=None)


def test_artifact_link_serves_the_archive_once_then_404(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The seeding init container gets the tar exactly through the capability link;
    the same link is dead afterwards and unknown links look identical to it."""
    from fastapi.testclient import TestClient

    from yleum_orchestrator.routers import publication_artifacts

    archive = tmp_path / "abc.tar"
    archive.write_bytes(b"warm-data")
    store = kp.ArtifactCapabilityStore(ttl_seconds=60, uses=1)
    monkeypatch.setattr(publication_artifacts, "artifact_capabilities", lambda: store)

    from fastapi import FastAPI

    from yleum_orchestrator.core.errors import OrchestratorError, orchestrator_error_handler

    app = FastAPI()
    app.add_exception_handler(OrchestratorError, orchestrator_error_handler)
    app.include_router(publication_artifacts.router)
    client = TestClient(app)
    token = store.issue(archive)

    served = client.get(f"/internal/publication-artifacts/{token}")
    assert served.status_code == 200
    assert served.content == b"warm-data"
    assert served.headers["content-type"].startswith("application/x-tar")
    assert client.get(f"/internal/publication-artifacts/{token}").status_code == 404
    assert client.get("/internal/publication-artifacts/does-not-exist").status_code == 404


def _pod_specs(objects: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        f"{item['kind']}/{item['metadata']['name']}": item["spec"]["template"]["spec"]
        for item in objects
        if item["kind"] in {"Deployment", "StatefulSet"}
    }


def test_runtime_class_sandboxes_user_code_but_not_the_databases() -> None:
    sandboxed = _pod_specs(kp.build_objects(_spec(runtime_class="gvisor")))
    assert {name for name, pod in sandboxed.items() if pod.get("runtimeClassName") == "gvisor"} == {
        "Deployment/app",
        "Deployment/boundary",
        "Deployment/core",
        "Deployment/analytics-relay",
    }
    assert all(
        "runtimeClassName" not in pod
        for name, pod in sandboxed.items()
        if name.startswith("StatefulSet/") or name == "Deployment/redis"
    )
    # The default keeps every pod on the node runtime — nothing changes for
    # clusters without gVisor.
    default_pods = _pod_specs(kp.build_objects(_spec())).values()
    assert all("runtimeClassName" not in pod for pod in default_pods)


def test_core_bootstrap_failure_preserves_app_boundary_and_ingress(monkeypatch):
    api = FakeApi()

    def wait(kind, name, *_args):
        if name == "core":
            raise kp.PublicationPlacementError("bootstrap failed")

    monkeypatch.setattr(api, "wait_ready", wait)
    with pytest.raises(kp.PublicationPlacementError, match="bootstrap"):
        kp.KubernetesPublishedRuntime(api).publish(_spec())
    assert not any(
        o["kind"] != "NetworkPolicy"
        and o["metadata"]["name"]
        in {
            "app",
            "app-config",
            "app-manifest",
            "boundary",
            "boundary-config",
            "boundary-server",
            "public",
            "project-postgres",
        }
        for o in api.applied
    )
    workload = _by(api.applied, "Deployment", "core")
    assert workload["spec"]["strategy"]["rollingUpdate"] == {"maxUnavailable": 0, "maxSurge": 1}
    pod = workload["spec"]["template"]["spec"]
    network, init = pod["initContainers"]
    assert network["image"] == _spec().postgres_image
    assert not network.get("env") and not network.get("volumeMounts")
    assert network["securityContext"] == init["securityContext"]
    assert "pg_isready -q -h core-postgres" in network["command"][-1]
    server = pod["containers"][0]
    assert init["command"] == ["timeout", "70", "node", "scripts/bootstrap-database.mjs"]
    assert server["command"] == ["node", "server.js"]
    assert {x["name"] for x in init["env"]} == {"DATABASE_URL", "CORE_RUNTIME_PASSWORD"}
    assert not {"CORE_RUNTIME_PASSWORD", "POSTGRES_PASSWORD", "PGPASSWORD"} & {
        x["name"] for x in server["env"]
    }
    assert pod["volumes"][0]["secret"]["items"] == [
        {"key": "omnia-business-config.json", "path": "omnia-business-config.json"}
    ]


@pytest.mark.parametrize("key", ["DATABASE_URL", "CORE_RUNTIME_PASSWORD", "PGUSER"])
def test_core_runtime_rejects_reserved_credentials_before_apply(key):
    api = FakeApi()
    with pytest.raises(kp.PublicationPlacementError, match="reserved"):
        kp.KubernetesPublishedRuntime(api).publish(_spec(runtime_env={key: "ignored"}))
    assert api.applied == []


@pytest.mark.parametrize(
    "kind,replicas,expected",
    [
        ("Deployment", 2, False),
        ("Deployment", 1, True),
        ("StatefulSet", 2, True),
    ],
)
def test_rollout_gate_cannot_count_old_ready_pod_with_new_unready_pod(kind, replicas, expected):
    api = object.__new__(kp.KubernetesClusterApi)
    api.get = lambda *_: {
        "metadata": {"generation": 2},
        "spec": {"replicas": 1},
        "status": {
            "observedGeneration": 2,
            "replicas": replicas,
            "readyReplicas": 1,
            "updatedReplicas": 1,
        },
    }
    if expected:
        api.wait_ready(kind, "core", "isolated", 0)
    else:
        with pytest.raises(kp.PublicationPlacementError, match="did not become ready"):
            api.wait_ready(kind, "core", "isolated", 0)


def test_generated_app_uses_only_project_runtime_database_identity() -> None:
    """A published user-code pod must never inherit its database administrator."""
    spec = _spec()
    objects = kp.build_objects(spec)
    app = _container(_by(objects, "Deployment", "app"), "app")
    env = {item["name"]: item for item in app["env"]}
    assert env["PGUSER"]["value"] == "omnia_project_runtime"
    runtime = _by(objects, "Secret", "app-config")["stringData"]
    from urllib.parse import urlsplit

    assert urlsplit(runtime["DATABASE_URL"]).username == "omnia_project_runtime"
    assert set(runtime) == {"DATABASE_URL", "PGPASSWORD"}
    assert all("admin" not in str(item) and "migrator" not in str(item) for item in app["env"])
    assert all("role-bootstrap" not in str(item) for item in app["volumeMounts"])
    pg = _container(_by(objects, "StatefulSet", "project-postgres"), "postgres")
    assert pg["env"][1]["valueFrom"]["secretKeyRef"]["name"] == "project-admin"
    assert "lifecycle" in pg
    assert "unix_socket_directories=/tmp,/var/run/postgresql" in pg["args"]
    assert "role-bootstrap" in str(pg["volumeMounts"])
    assert "omnia-project-db-ready" in str(pg["readinessProbe"])


def test_published_app_cannot_override_controller_database_identity() -> None:
    objects = kp.build_objects(_spec(app_env={"PGUSER": "postgres", "PGHOST": "foreign-db"}))
    app = _container(_by(objects, "Deployment", "app"), "app")
    values = {item["name"]: item.get("value") for item in app["env"]}
    assert values["PGUSER"] == "omnia_project_runtime"
    assert values["PGHOST"] == "project-postgres"


def test_project_role_bootstrap_failure_blocks_generated_app_activation(monkeypatch) -> None:
    api = FakeApi()

    def wait(kind, name, *_args):
        if name == "project-postgres":
            raise kp.PublicationPlacementError("project role bootstrap did not become ready")

    monkeypatch.setattr(api, "wait_ready", wait)
    with pytest.raises(kp.PublicationPlacementError, match="project role bootstrap"):
        kp.KubernetesPublishedRuntime(api).publish(_spec())
    applied = {(obj["kind"], obj["metadata"]["name"]) for obj in api.applied}
    assert ("Secret", "project-role-bootstrap") in applied
    assert ("Deployment", "app") not in applied
    assert ("Deployment", "boundary") not in applied
    assert ("Ingress", "public") not in applied


def test_role_upgrade_stops_existing_guest_without_changing_its_image_or_claims():
    api = FakeApi()
    app = _by(kp.build_objects(_spec()), "Deployment", "app")
    api.apply(app)
    namespace = _spec().namespace
    original = json.loads(json.dumps(app))
    def get(_version, kind, name, ns):
        item = api.objects.get((kind, name, ns))
        if item and item["spec"].get("replicas") == 0:
            return {**item, "status": {"observedGeneration": 1, "replicas": 0}}
        return item
    api.get = get
    kp.KubernetesPublishedRuntime(api).quiesce_project_app(namespace)
    stopped = api.objects[("Deployment", "app", namespace)]
    assert stopped["spec"]["replicas"] == 0
    assert stopped["spec"]["template"] == original["spec"]["template"]
    assert not api.deleted


def test_role_upgrade_cannot_proceed_with_unconfirmed_guest_death():
    api = FakeApi()
    api.apply(_by(kp.build_objects(_spec()), "Deployment", "app"))
    runtime = kp.KubernetesPublishedRuntime(api, ready_timeout_seconds=0)
    with pytest.raises(kp.PublicationPlacementError, match="quiesce"):
        runtime.quiesce_project_app(_spec().namespace)


def test_database_role_upgrade_can_prepare_without_guest_activation():
    api = FakeApi()
    result = kp.KubernetesPublishedRuntime(api).publish(_spec(), activate_guest=False)
    applied = {(obj["kind"], obj["metadata"]["name"]) for obj in api.applied}
    assert ("StatefulSet", "project-postgres") in applied
    assert ("Deployment", "app") not in applied
    assert ("Deployment", "boundary") not in applied
    assert ("Ingress", "public") not in applied
    assert result.namespace == _spec().namespace
    assert api.waited[-1] == ("StatefulSet", "project-postgres")


def test_business_analytics_uses_dedicated_receipt_relay_not_core_or_direct_https():
    objects = kp.build_objects(_spec())
    app = _container(_by(objects, "Deployment", "app"), "app")
    env = {item["name"]: item.get("value") for item in app["env"]}
    assert env["YLEUM_BUSINESS_ANALYTICS_RELAY"] == "http://analytics-relay:3128/__yleum/business-analytics"
    relay = _container(_by(objects, "Deployment", "analytics-relay"), "relay")
    assert "--relay-only" in relay["command"]
    assert str(PROJECT) == relay["command"][relay["command"].index("--analytics-project") + 1]
    assert "MAX_BOT_TOKEN" not in str(relay)
    policies = {o["metadata"]["name"]:o["spec"] for o in objects if o["kind"] == "NetworkPolicy"}
    allowed = policies["app"]["egress"]
    assert any(
        e["to"][0].get("podSelector", {}).get("matchLabels")
        == kp._selector(_spec(), "analytics-relay")
        and e["ports"] == [{"port": 3128}]
        for e in allowed
    )
    assert not any(e["ports"] == [{"port":443}] for e in allowed)
    assert not any(
        e["to"][0].get("podSelector", {}).get("matchLabels") == kp._selector(_spec(), "core")
        for e in allowed
    )
    assert policies["analytics-relay"]["ingress"][0]["ports"] == [{"port":3128}]
