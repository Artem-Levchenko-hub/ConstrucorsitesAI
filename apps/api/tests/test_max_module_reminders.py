from collections import OrderedDict
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from yleum_api.core.errors import ApiError
from yleum_api.models.project import Project
from yleum_api.models.snapshot import Snapshot
from yleum_api.services import max_client, max_management, max_module_reminders
from yleum_api.services.max_management_contract import build_management_contract


@pytest.mark.parametrize("provider_mid", ["mid.fixture", None])
async def test_reminder_records_success_only_after_max_confirmation(monkeypatch, provider_mid):
    target = SimpleNamespace(token="fixture-bot")
    calls = []

    async def cell_rpc(session, context, owner_id, payload):
        assert context is target
        calls.append(payload)
        if payload["op"] == "module-reminder-confirm":
            assert provider_mid and payload["claim"] == calls[0]["claim"]
            return {"confirmed": True}
        if len(calls) > 1:
            return {"reminder": None}
        return {"reminder": {
            "id": payload["claim"], "kind": "booking", "customer_id": "9007199254740993",
            "title": "Стрижка", "event_label": "12.06.2030 13:15",
            "expires_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        }}

    async def provider_request(method, path, token, *, params, json):
        assert (method, path, token) == ("POST", "/messages", "fixture-bot")
        assert params == {"user_id": "9007199254740993"}
        assert "Стрижка" in json["text"] and "12.06.2030 13:15" in json["text"]
        calls.append("MAX")
        return {"message": {"body": {"mid": provider_mid}}}

    monkeypatch.setattr(max_management, "_rpc", cell_rpc)
    monkeypatch.setattr(max_client, "_request", provider_request)
    result = await max_module_reminders._deliver_due(None, uuid4(), target)
    first_claim = calls[0]["claim"]
    assert UUID(first_claim).version == 4
    if provider_mid:
        assert result == 1
        assert calls[:3] == [
            {"op": "module-reminder-claim", "claim": first_claim}, "MAX",
            {"op": "module-reminder-confirm", "claim": first_claim},
        ]
        assert len(calls) == 4 and calls[3]["op"] == "module-reminder-claim"
        assert calls[3]["claim"] != first_claim
    else:
        assert result == 0
        assert calls == [{"op": "module-reminder-claim", "claim": first_claim}, "MAX"]


async def test_reminder_that_expires_after_claim_is_never_sent(monkeypatch):
    claim = {"reminder": {
        "kind": "rental", "customer_id": "201",
        "title": "Велосипед", "event_label": "01.12.2026",
        "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
    }}

    async def cell_rpc(session, context, owner_id, payload):
        assert payload["op"] == "module-reminder-claim"
        reminder = claim.pop("reminder", None)
        return {"reminder": None if reminder is None else reminder | {"id": payload["claim"]}}

    async def forbid_provider(*args, **kwargs):
        pytest.fail("expired delivery reached MAX")

    monkeypatch.setattr(max_management, "_rpc", cell_rpc)
    monkeypatch.setattr(max_client, "_request", forbid_provider)
    result = await max_module_reminders._deliver_due(None, uuid4(), SimpleNamespace(token="fake"))
    assert result == 0


async def test_cached_contract_follows_publication_and_rechecks_bot_status(monkeypatch):
    owner = uuid4()
    project = SimpleNamespace(id=uuid4(), owner_id=owner, template="max_miniapp", source="modules")
    active = max_management._Target(uuid4(), uuid4(), "a" * 40, "https://shop.app.test/api/omnia/owner")
    integration = SimpleNamespace(project_id=project.id, owner_id=owner, status="active",
                                  bot_token_enc="fixture")

    class Session:
        async def get(self, model, key, **options):
            if model is Project:
                assert key == project.id
                return project
            assert model is Snapshot and key == active.snapshot_id
            return SimpleNamespace(id=key, project_id=project.id, commit_sha=active.commit_sha)

        async def execute(self, statement):
            return SimpleNamespace(scalar_one_or_none=lambda: integration)

    async def current_target(proj):
        assert proj is project
        return active

    source_reads = []

    def read_source(project_id, commit, path):
        assert project_id == project.id
        source_reads.append(commit)
        return build_management_contract(["catalog"]).model_dump_json().encode()

    monkeypatch.setattr(max_management, "_target", current_target)
    monkeypatch.setattr(max_management.repo, "read_file", read_source)
    monkeypatch.setattr(max_management, "decrypt_strong", lambda _: "fake")
    session = Session()
    cache = OrderedDict()

    async def prepare():
        return await max_management._prepare(
            session, project, owner, module_operations=True, contract_cache=cache,
        )

    assert (await prepare()).target == active
    assert (await prepare()).target == active
    assert source_reads == ["a" * 40]
    integration.status = "error"
    with pytest.raises(ApiError) as error:
        await prepare()
    assert error.value.code == "unavailable"

    integration.status = "active"
    active = max_management._Target(uuid4(), uuid4(), "b" * 40, active.url)
    assert (await prepare()).target == active
    assert source_reads == ["a" * 40, "b" * 40]
