"""Published-cabinet contract across independent project compositions, without live services."""

import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from yleum_api.core.db import get_session
from yleum_api.core.deps import get_current_user
from yleum_api.core.errors import ApiError, api_error_handler, validation_error_handler
from yleum_api.models.project import Project
from yleum_api.models.snapshot import Snapshot
from yleum_api.routers.max_module_projects import router
from yleum_api.services import max_management as broker
from yleum_api.services import module_live_management as service
from yleum_api.services.max_management_contract import build_management_contract


def test_capability_is_read_from_pinned_git_commit_not_draft_head():
    project = uuid4()
    before = service.repo.init_from_files(project, {service._COMPOSITION: "{}"}, "legacy")
    after = service.repo.commit_files(project, {service._RPC_PATH: "export {}"}, "new", before)
    assert service._capabilities(project, before) == set()
    assert service._capabilities(project, after) == {service._RPC_PATH}
    with pytest.raises(ValueError):
        service._capabilities(project, "0" * 40)


@pytest.fixture
async def live(monkeypatch):
    owner = NS(id=uuid4(), is_anon=False)
    project = NS(id=uuid4(), owner_id=owner.id, template="max_miniapp", source="modules", slug="qa")
    snapshot = NS(id=uuid4(), project_id=project.id, commit_sha="c" * 40)
    release = uuid4()
    target = {
        "release_id": str(release),
        "snapshot_id": str(snapshot.id),
        "commit_sha": snapshot.commit_sha,
        "prod_url": "https://qa.apps.test",
    }
    state = {"phase": "done", "project_id": str(project.id), "active_publication": target}
    deploy = AsyncMock(return_value=state)
    monkeypatch.setattr(broker.orchestrator_client, "get_deploy", deploy)
    monkeypatch.setattr(
        broker, "get_settings", lambda: NS(owner_management_apps_domain="apps.test")
    )
    contract = build_management_contract([])
    monkeypatch.setattr(broker.repo, "read_file", lambda *args: contract.model_dump_json().encode())
    sources = {
        service._COMPOSITION: "{}",
        service._RPC_PATH: "module-RPC",
        service._ADMIN_ACCESS: "list",
    }
    monkeypatch.setattr(broker.repo, "read_files", lambda *args, **kw: sources.copy())
    connection = NS(project_id=project.id, owner_id=owner.id, status="verified", bot_token_enc="QA")
    session = NS(
        get=AsyncMock(
            side_effect=lambda model, key, **kw: {
                Project: project,
                Snapshot: snapshot,
            }[model]
        ),
        scalar=AsyncMock(return_value="qa_bot"),
        execute=AsyncMock(return_value=NS(scalar_one_or_none=lambda: connection)),
    )
    monkeypatch.setattr(broker, "decrypt_strong", lambda *args: "test-no-credential")
    requests, replies = [], []

    def handle(request):
        requests.append(request)
        if replies:
            response = replies.pop(0)
            if isinstance(response, Exception):
                raise response
            return response
        return httpx.Response(200, json={"available": True, "admin_count": 1})

    monkeypatch.setattr(
        broker,
        "_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle)),
    )
    app = FastAPI()
    app.include_router(router)
    app.add_exception_handler(ApiError, api_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: owner
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://platform.test"
    ) as client:
        yield NS(
            project=project,
            owner=owner,
            state=state,
            sources=sources,
            client=client,
            session=session,
            app=app,
            release=release,
            target=target,
            url=f"/api/max/module-projects/{project.id}/live-management",
            deploy=deploy,
            requests=requests,
            replies=replies,
            connection=connection,
            form={"publication_id": str(release), "operation_id": str(uuid4()), "code": "1a" * 8},
        )


async def test_live_cabinet_reads_confirmed_target_and_forwards_only_owner_operation(live):
    r = await live.client.get(live.url)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
    assert r.json() == {
        "state": "ready",
        "desktop_available": False,
        "publication_id": str(live.release),
        "admin_count": 1,
        "public_url": "https://qa.apps.test",
        "max_url": "https://max.ru/qa_bot?startapp",
    }
    for _ in range(2):
        r = await live.client.post(live.url + "/admin-link", json=live.form)
        assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
        assert r.json() == {"publication_id": str(live.release), "admin_count": 1}
    bodies = [json.loads(req.content) for req in live.requests]
    assert bodies[0] == {"op": "module-admin-link-status"}
    assert (
        bodies[1]
        == bodies[2]
        == {
            "op": "module-admin-link-confirm",
            "operation_id": live.form["operation_id"],
            "code": live.form["code"],
        }
    )
    assert all(str(req.url) == "https://qa.apps.test/api/omnia/owner" for req in live.requests)


@pytest.mark.parametrize("role,expected", [("anon", 401), ("outsider", 404), ("generator", 404)])
async def test_ownership_denial_before_inspecting_release(live, role, expected):
    if role == "anon":
        live.owner.is_anon = True
    elif role == "outsider":
        live.project.owner_id = uuid4()
    else:
        live.project.source = "generator"
    reference = "1" * 64
    for method, suffix, args in [
        ("GET", "", {}),
        ("POST", "/admin-link", {"json": live.form}),
        ("GET", "/admins", {"params": {"publication_id": str(live.release)}}),
        (
            "POST",
            "/admins/revoke",
            {
                "json": {
                    "publication_id": str(live.release),
                    "operation_id": str(uuid4()),
                    "reference": reference,
                }
            },
        ),
    ]:
        r = await live.client.request(method, live.url + suffix, **args)
        assert r.status_code == expected
    live.deploy.assert_not_awaited()


@pytest.mark.parametrize(
    "condition,expected",
    [
        ("absent", "not_published"),
        ("unsupported", "requires_update"),
        ("unknown", "unavailable"),
        ("missing_phase", "unavailable"),
        ("busy", "unavailable"),
        ("wrong_host", "unavailable"),
        ("source_missing", "unavailable"),
        ("integration_stopped", "unavailable"),
        ("rpc_timeout", "unavailable"),
        ("legacy_url", "unavailable"),
    ],
)
async def test_failures_never_implicitly_select_editor(live, condition, expected):
    if condition == "absent":
        live.state.update(phase="idle", active_publication=None, prod_url="https://old.invalid")
    elif condition == "unsupported":
        del live.sources[service._RPC_PATH]
    elif condition in {"unknown", "legacy_url"}:
        del live.state["active_publication"]
        if condition == "legacy_url":
            live.state["prod_url"] = "https://old.invalid"
    elif condition == "missing_phase":
        del live.state["phase"]
    elif condition == "busy":
        live.state.update(phase="swapping")
    elif condition == "wrong_host":
        live.target["prod_url"] = "https://different.apps.test"
    elif condition == "source_missing":
        live.sources.clear()
    elif condition == "integration_stopped":
        live.connection.status = "error"
    else:
        live.replies.append(httpx.ReadTimeout("no response"))
    r = await live.client.get(live.url)
    assert r.status_code == 200 and r.json()["state"] == expected
    if condition == "unsupported":
        assert r.json()["public_url"] == "https://qa.apps.test"
    else:
        assert r.json()["public_url"] is None
    assert r.json()["admin_count"] is None
    assert len(live.requests) == int(condition == "rpc_timeout")


@pytest.mark.parametrize("value", ["not/a/bot", "test?extra=1", "", None])
async def test_optional_bot_link_rejects_noncanonical_handles(live, value):
    live.session.scalar.return_value = value
    status = (await live.client.get(live.url)).json()
    assert status["state"] == "ready" and status["max_url"] is None


@pytest.mark.parametrize("case", ["changed", "race", "transport", "unsupported"])
async def test_stale_capability_or_lost_reply_does_not_retry_write(live, case):
    if case == "changed":
        live.form["publication_id"] = str(uuid4())
    elif case == "race":
        live.deploy.side_effect = [
            live.state,
            {**live.state, "active_publication": {**live.target, "release_id": str(uuid4())}},
        ]
    elif case == "transport":
        live.replies.append(httpx.ReadTimeout("no response"))
    else:
        del live.sources[service._RPC_PATH]
    r = await live.client.post(live.url + "/admin-link", json=live.form)
    assert r.status_code == (409 if case in {"changed", "unsupported"} else 503)
    assert len(live.requests) == int(case == "transport")
    assert live.form["code"] not in r.text


@pytest.mark.parametrize(
    "key,val",
    [
        ("code", "a" * 15),
        ("code", "A" * 16),
        ("code", 1111111111111111),
        ("operation_id", "not-a-uuid"),
        ("max_user_id", "19"),
    ],
)
async def test_strict_confirmation_request(live, key, val):
    r = await live.client.post(live.url + "/admin-link", json={**live.form, key: val})
    assert r.status_code == 422 and not live.requests
    if key == "code":
        assert str(val) not in r.text


@pytest.mark.parametrize(
    "reply,code",
    [
        ({"available": 1, "admin_count": 1}, 503),
        ({"available": True, "admin_count": False}, 503),
        ({"available": True, "admin_count": 0}, 503),
        ({"available": True, "admin_count": 2, "extra": 1}, 503),
        ("invalid_request", 409),
        ("revision_conflict", 409),
        ("operation_conflict", 409),
    ],
)
async def test_confirmation_sanitizes_and_validates_replies(live, reply, code):
    if isinstance(reply, str):
        live.replies.append(
            httpx.Response(
                400 if reply == "invalid_request" else 409,
                json={
                    "error": {"code": reply, "message": live.form["code"]},
                },
            )
        )
    else:
        live.replies.append(httpx.Response(200, json=reply))
    r = await live.client.post(live.url + "/admin-link", json=live.form)
    assert r.status_code == code and live.form["code"] not in r.text
    assert len(live.requests) == 1


def _row(i):
    return {"reference": f"{i:064x}", "display_name": f"Участник {i}", "id_suffix": "1415"}


async def test_list_loads_only_on_request_and_roundtrips_cursor(live):
    first = [_row(i) for i in range(25)]
    last = _row(25)
    for members, cursor, more in [
        (first, None, first[-1]["reference"]),
        ([last], first[-1]["reference"], None),
    ]:
        body = {"admins": members, "next_cursor": more}
        live.replies.append(httpx.Response(200, json=body))
        params = {"publication_id": str(live.release)}
        if cursor:
            params["cursor"] = cursor
        r = await live.client.get(live.url + "/admins", params=params)
        assert r.status_code == 200 and r.headers["cache-control"] == "private, no-store"
        assert r.json() == {**body, "publication_id": str(live.release)}
        assert json.loads(live.requests[-1].content) == {
            "op": "module-admin-access-list",
            "cursor": cursor,
        }


@pytest.mark.parametrize(
    "kind",
    [
        "too_many",
        "wrong_cursor",
        "duplicate",
        "private_field",
        "invalid_suffix",
        "invalid_name",
        "malformed_next",
        "repeated",
    ],
)
async def test_list_rejects_malformed_or_private_server_data(live, kind):
    row = _row(1)
    rows = [row]
    cursor = None
    query = {"publication_id": str(live.release)}
    if kind == "too_many":
        rows = [_row(i) for i in range(26)]
    elif kind == "wrong_cursor":
        cursor = _row(2)["reference"]
    elif kind == "duplicate":
        rows = [row, row]
    elif kind == "private_field":
        row["max_user_id"] = "190009999200001"
    elif kind == "invalid_suffix":
        row["id_suffix"] = "190009999200001"
    elif kind == "invalid_name":
        row["display_name"] = "example\ncontrol"
    elif kind == "malformed_next":
        cursor = "not-opaque"
    else:
        query["cursor"] = row["reference"]
    live.replies.append(httpx.Response(200, json={"admins": rows, "next_cursor": cursor}))
    r = await live.client.get(live.url + "/admins", params=query)
    assert (
        r.status_code == 503 and "190009999200001" not in r.text and row["reference"] not in r.text
    )


async def test_last_admin_may_be_revoked_with_explicit_reference_and_operation(live):
    data = {
        "publication_id": str(live.release),
        "operation_id": str(uuid4()),
        "reference": "a" * 64,
    }
    for _ in range(2):
        live.replies.append(httpx.Response(200, json={"available": True, "admin_count": 0}))
        r = await live.client.post(live.url + "/admins/revoke", json=data)
        assert r.status_code == 200 and r.json() == {
            "publication_id": str(live.release),
            "admin_count": 0,
        }
    assert [json.loads(x.content) for x in live.requests] == [
        {
            "op": "module-admin-access-revoke",
            "operation_id": data["operation_id"],
            "reference": data["reference"],
        },
    ] * 2


@pytest.mark.parametrize(
    "kind",
    [
        "no_capability",
        "old_release",
        "invalid_cursor",
        "extra_role_field",
        "bad_reference",
        "grant_changed",
    ],
)
async def test_access_does_not_fall_back_to_link_or_draft(live, kind):
    publication = str(uuid4() if kind == "old_release" else live.release)
    scope = {"publication_id": publication}
    data = {**scope, "operation_id": str(uuid4()), "reference": "a" * 64}
    if kind == "no_capability":
        del live.sources[service._ADMIN_ACCESS]
    elif kind == "extra_role_field":
        data["max_user_id"] = "190009999200001"
    elif kind == "bad_reference":
        data["reference"] = "not-an-authority"
    elif kind == "invalid_cursor":
        r = await live.client.get(
            live.url + "/admins", params={**scope, "cursor": "not-an-authority"}
        )
        assert r.status_code == 422 and not live.requests
        return
    elif kind == "grant_changed":
        live.replies.append(
            httpx.Response(
                409,
                json={
                    "error": {"code": "revision_conflict", "message": "190009999200001"},
                },
            )
        )
    if kind in {"no_capability", "old_release"}:
        assert (await live.client.get(live.url + "/admins", params=scope)).status_code == 409
    r = await live.client.post(live.url + "/admins/revoke", json=data)
    assert r.status_code == (422 if kind in {"extra_role_field", "bad_reference"} else 409)
    assert len(live.requests) == int(kind == "grant_changed") and "190009999200001" not in r.text


async def test_overview_is_pinned_and_rejects_unexpected_customer_data(live):
    url = live.url + "/overview"
    live.sources[service._OVERVIEW] = "overview"
    assert (await live.client.get(url, params={"publication_id": uuid4()})).status_code == 409
    assert not live.requests
    data = {
        "orders": {"submitted": 3, "ready": 1},
        "catalog": None,
        "resources": None,
        "bookings": [],
    }
    live.replies.append(httpx.Response(200, json=data))
    response = await live.client.get(url, params={"publication_id": live.release})
    assert response.status_code == 200
    assert response.json() == data
    assert json.loads(live.requests[-1].content) == {"op": "module-owner-overview"}
    live.replies.append(httpx.Response(200, json={**data, "customer_id": "private"}))
    response = await live.client.get(url, params={"publication_id": live.release})
    assert response.status_code == 503
    assert "private" not in response.text


async def test_overview_never_falls_back_to_draft_on_old_release(live):
    response = await live.client.get(
        live.url + "/overview", params={"publication_id": live.release}
    )
    assert response.status_code == 409
    assert not live.requests


async def test_desktop_login_is_owner_and_publication_bound(live):
    import hashlib

    path = live.url + "/desktop"
    data = {"publication_id": str(live.release), "code": "a9" * 10}
    assert (await live.client.post(path, json=data)).status_code == 409
    live.sources[service._DESKTOP] = "supported"
    service._capabilities.cache_clear()
    assert (await live.client.get(live.url)).json()["desktop_available"]
    live.requests.clear()
    for extra in ({"publication_id": str(uuid4())}, {"code": "ab"*8}, {"actor": "123"}):
        response = await live.client.post(path, json={**data, **extra})
        assert response.status_code in (409, 422)
        assert data["code"] not in response.text
    assert not live.requests
    live.replies.append(httpx.Response(200, json={"desktop": True}))
    response = await live.client.post(path, json=data)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    assert json.loads(live.requests[-1].content) == {
        "op": "module-desktop-login",
        "code_hash": hashlib.sha256(data["code"].encode()).hexdigest(),
        "ticket_hash": hashlib.sha256(response.json()["ticket"].encode()).hexdigest(),
    }
    live.replies.append(httpx.Response(200, json={"desktop": 1}))
    assert (await live.client.post(path, json=data)).status_code == 503
    live.project.owner_id = uuid4()
    assert (await live.client.post(path, json=data)).status_code == 404
