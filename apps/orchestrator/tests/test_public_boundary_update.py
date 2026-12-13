"""A controller update must reach already-running public gateways."""
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tests._generation_reader_settings import legacy_reader_process_settings  # noqa: F401
from yleum_orchestrator.services import machine_business_config
from yleum_orchestrator.services.machine_adapter import _PUBLIC_CORE_COMMAND, MachineAdapter


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("public_mode", [True, False])
@pytest.mark.parametrize("fault", ["restart", "replacement", "epoch", "machine_ip", "routes",
                                 "stamp_missing", "stamp_digest", "stamp_corrupt", "stamp_array",
                                 "stamp_null", "stamp_symlink", "stamp_mode", "stamp_parent_mode",
                                 "host_config", "health",
                                 "budget", "cancelled"])
def test_public_gateway_reuses_current_code_and_replaces_outdated_code(
    tmp_path, monkeypatch, configured, public_mode, fault,
):
    image_id = "sha256:" + "a" * 64
    adapter = MachineAdapter(
        SimpleNamespace(
            state_store=SimpleNamespace(root=tmp_path / "cells"),
            profile=SimpleNamespace(is_v2=True, managed_core_memory_bytes=768 * 1024**2),
        ),
        SimpleNamespace(cell_public_core_image=image_id, cell_preview_core_image=image_id),
    )
    state = SimpleNamespace(
        workspace_id=uuid4(), project_id=uuid4(), owner_id=uuid4(),
        resource_names=SimpleNamespace(internal_network="isolated-public-test",
                                       postgres_container="qa-pg"),
    )
    network = {"isolated-public-test": {"IPAddress": "127.0.0.1"}}
    monkeypatch.setenv("OMNIA_PLATFORM_API_URL", "https://studio.example.test")
    password = adapter.core_runtime_credentials.load_or_create(state.workspace_id).runtime_password
    core = SimpleNamespace(
        status="running", reload=lambda: None,
        attrs={"NetworkSettings": {"Networks": network}, "Image": image_id,
               "Config": {"Labels": {"omnia.max-core.db-role-protocol": "1"},
                          "Env": ["DATABASE_URL=postgresql://omnia_core_runtime:"
                                  + password + "@qa-pg:5432/postgres",
                                  "NODE_OPTIONS=--max-old-space-size=384",
                                  "OMNIA_PLATFORM_API_URL=https://studio.example.test",
                                  "OMNIA_OWNER_PREVIEW=1", "AUTH_SECRET=same-test-secret",
                                  "OMNIA_PROJECT_ID=" + str(state.project_id)],
                          "Cmd": list(_PUBLIC_CORE_COMMAND)}},
    )
    containers = {"public-test-max-core": core}
    delivered = []
    removed = []
    readiness = []
    quotas = []
    socket_closes = []

    def create(_image, _command, **kwargs):
        # No product or database container may be recreated by a gateway update.
        assert kwargs["name"] == "public-test-gateway"
        assert _command[:2] == ["python3", "-c"]
        assert "/run/omnia-boundary/server.py" in _command[2]
        expected = 401 if configured else 503
        if public_mode:
            assert ("POST", "/api/max/session", expected, b'{"initData":""}') in readiness
            assert ("GET", "/api/omnia/actions", 401, None) in readiness

        def remove(**_):
            removed.append(containers.pop("public-test-gateway"))

        # The gateway boots on a full core (its Python start-up is CPU-bound) and
        # is lowered to its steady 5 % share before the identity receipt is taken.
        assert "nano_cpus" not in kwargs
        host_config = {"Privileged": False, "CpuPeriod": kwargs["cpu_period"],
                       "CpuQuota": kwargs["cpu_quota"]}
        assert (host_config["CpuPeriod"], host_config["CpuQuota"]) == (100_000, 100_000)

        def update(**limits):
            quotas.append(limits)
            host_config.update(CpuPeriod=limits["cpu_period"], CpuQuota=limits["cpu_quota"])

        gateway = SimpleNamespace(
            id="gateway-test", status="running", start=lambda: None, reload=lambda: None,
            remove=remove, update=update,
            attrs={"NetworkSettings": {"Networks": network},
                   "State": {"StartedAt": "2026-09-07T00:00:00Z"},
                   "Image": image_id, "HostConfig": host_config,
                   "Mounts": [], "Config": {"Labels": kwargs["labels"]}},
        )
        containers["public-test-gateway"] = gateway
        return gateway

    transport = SimpleNamespace(
        settimeout=lambda _: None,
        sendall=lambda value: delivered.append(json.loads(value)),
        shutdown=lambda _: None, recv=lambda _: b"",
    )

    def exec_connection(*_args, **_kwargs):
        response = SimpleNamespace(closed=False)

        def close_response():
            socket_closes.append("response")
            response.closed = True

        response.close = close_response

        def close_socket():
            if not response.closed:
                raise ValueError("raw socket closed before owning response")
            socket_closes.append("socket")

        return SimpleNamespace(_sock=transport, _response=response, close=close_socket)

    client = SimpleNamespace(
        images=SimpleNamespace(get=lambda _: SimpleNamespace(
            id=image_id, labels={"omnia.max-core.protocol": "1",
                                 "omnia.max-core.preview-protocol": "1",
                                 "omnia.max-core.db-role-protocol": "1"})),
        containers=SimpleNamespace(create=create),
        api=SimpleNamespace(
            exec_create=lambda *_args, **_kwargs: {"Id": "upload"},
            exec_start=exec_connection,
            exec_inspect=lambda _: {"Running": False, "ExitCode": 0},
        ),
    )
    backend = SimpleNamespace(
        root=tmp_path / "public-machines", workspace_id=state.workspace_id,
        project_id=state.project_id, owner_id=state.owner_id,
        client=client, stem="public-test", guard_image="pinned-guard",
        _lookup=lambda _, name, _kind: containers.get(name),
        address=lambda: "127.0.0.2", labels=lambda kind: {"kind": kind},
    )
    from yleum_orchestrator.services.docker_machine_backend import DockerMachineBackend

    backend.trusted_container_identity = lambda item, kind: (
        DockerMachineBackend.trusted_container_identity(backend, item, kind)
    )
    manifest = SimpleNamespace(routes=[SimpleNamespace(
        model_dump=lambda: {"path": "/", "port": 8080},
    )])
    monkeypatch.setattr(adapter, "_public_auth_secret", lambda *_: "same-test-secret")
    monkeypatch.setattr(adapter, "secret", lambda *_: "same-test-secret")
    def ready(_core, _address, path, **kwargs):
        readiness.append((kwargs.get("method", "GET"), path, kwargs["expected"],
                          kwargs.get("body")))

    monkeypatch.setattr(adapter, "_wait_http", ready)
    monkeypatch.setattr(adapter, "parts", lambda _: (
        SimpleNamespace(path=tmp_path / "machine.json"), backend,
    ))
    monkeypatch.setattr(machine_business_config, "apply_public_core_overlay", lambda _: None)
    monkeypatch.setattr(machine_business_config, "boundary_source", lambda: "first trusted server")
    from yleum_orchestrator.services import nginx_writer

    monkeypatch.setattr(nginx_writer, "dev_url", lambda slug: f"https://{slug}-dev.dev.example")

    runtime_env = {"OMNIA_PUBLIC_APP_ORIGIN": "https://app.example.test"}
    if configured:
        runtime_env["MAX_BOT_TOKEN"] = "disposable-test-bot"
    adapter._start_boundary(state, manifest, backend, 7, public_mode=public_mode,
                            runtime_env=runtime_env if public_mode else None)
    assert socket_closes == ["response", "socket"]
    first = containers["public-test-gateway"]
    assert quotas == [{"cpu_period": 100_000, "cpu_quota": 5_000}]
    assert first.attrs["HostConfig"]["CpuQuota"] == 5_000
    assert delivered[-1]["server"] == "first trusted server"
    if public_mode:
        assert delivered[-1]["config"]["public_origin"] == runtime_env["OMNIA_PUBLIC_APP_ORIGIN"]
    else:
        from yleum_orchestrator.core.cell_resources import CellResourceNames
        assert delivered[-1]["config"]["preview_origin"] == nginx_writer.dev_url(
            CellResourceNames.for_workspace(state.workspace_id).draft_preview_slug()
        )
    adapter._start_boundary(state, manifest, backend, 7, public_mode=public_mode,
                            runtime_env=runtime_env if public_mode else None)
    # Reuse also proves the receipt was taken AFTER the quota went down: a receipt
    # of the boosted gateway would not match the running one and would replace it.
    assert containers["public-test-gateway"] is first
    assert len(delivered) == 1 and not removed and len(quotas) == 1

    monkeypatch.setattr(
        machine_business_config, "boundary_source", lambda: "updated trusted server",
    )
    adapter._start_boundary(state, manifest, backend, 7, public_mode=public_mode,
                            runtime_env=runtime_env if public_mode else None)
    assert containers["public-test-gateway"] is not first
    assert delivered[-1]["server"] == "updated trusted server"
    assert delivered[-1]["config"] == delivered[0]["config"]
    assert removed == [first]
    assert containers["public-test-max-core"] is core

    # Any mismatch must replace ingress; a successful HTTP probe alone cannot
    # prove which configuration/code the surviving gateway actually serves.
    restarted = containers["public-test-gateway"]
    epoch = 7
    if fault in {"health", "budget", "cancelled"}:
        import asyncio

        from yleum_orchestrator.core.cell_resources import CellResourceError

        error_type = {"health": CellResourceError, "budget": TimeoutError,
                      "cancelled": asyncio.CancelledError}[fault]

        def unhealthy_old(item, address, path, **kwargs):
            if item is restarted and path == "/__omnia/identity":
                raise error_type("reuse health failed")
            ready(item, address, path, **kwargs)

        monkeypatch.setattr(adapter, "_wait_http", unhealthy_old)
        if fault != "health":
            with pytest.raises(error_type, match="reuse health failed"):
                adapter._start_boundary(state, manifest, backend, epoch, public_mode=public_mode,
                                        runtime_env=runtime_env if public_mode else None)
            assert containers["public-test-gateway"] is restarted
            assert containers["public-test-max-core"] is core
            return
    elif fault == "restart":
        restarted.attrs["State"]["StartedAt"] = "2026-09-07T01:00:00Z"
    elif fault == "replacement":
        restarted.id = "replacement"
    elif fault == "epoch":
        epoch = 8
    elif fault == "machine_ip":
        backend.address = lambda: "127.0.0.3"
    elif fault == "routes":
        manifest.routes.append(SimpleNamespace(model_dump=lambda: {"path": "/api", "port": 8081}))
    elif fault == "host_config":
        restarted.attrs["HostConfig"]["Memory"] = 64 * 1024**2
    else:
        stamp = adapter.root / (
            "public-boundary-runtime" if public_mode else "owner-boundary-runtime"
        ) / f"{state.workspace_id}.json"
        if fault in {"stamp_symlink", "stamp_mode", "stamp_parent_mode"}:
            if fault == "stamp_symlink":
                target = tmp_path / "foreign-stamp.json"
                stamp.rename(target)
                stamp.symlink_to(target)
            elif fault == "stamp_mode":
                stamp.chmod(0o666)
            else:
                stamp.parent.chmod(0o777)
            delivered_before = len(delivered)
            with pytest.raises(RuntimeError):
                adapter._start_boundary(state, manifest, backend, epoch, public_mode=public_mode,
                                        runtime_env=runtime_env if public_mode else None)
            assert containers["public-test-gateway"] is restarted
            assert containers["public-test-max-core"] is core
            assert len(delivered) == delivered_before and removed == [first]
            return
        if fault == "stamp_missing":
            stamp.unlink()
        else:
            stamp.write_text({
                "stamp_corrupt": "{", "stamp_array": "[]", "stamp_null": "null",
            }.get(fault, '{"digest":"stale"}'), encoding="utf-8")
    adapter._start_boundary(state, manifest, backend, epoch, public_mode=public_mode,
                            runtime_env=runtime_env if public_mode else None)
    assert containers["public-test-gateway"] is not restarted
    assert containers["public-test-max-core"] is core
