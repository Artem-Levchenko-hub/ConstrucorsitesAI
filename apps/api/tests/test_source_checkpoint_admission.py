"""A real capacity CAS must precede private source recovery and the first model."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.test_generation_runs import _owner_and_project
from yleum_api.core.config import get_settings
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.message import Message
from yleum_api.models.project_cell import ProjectCellOperation, ProjectCellWorkspace
from yleum_api.models.snapshot import Snapshot
from yleum_api.services.generation import agent_pipeline, agent_runtime, recovery_execution
from yleum_api.services.generation.contracts import (
    GenerationIds,
    GenerationRuntime,
    ProjectGenerationFacts,
    SourceBaseline,
    StackPrompt,
)
from yleum_api.services.generation.recovery_contract import CheckpointRef, RecoveryContractError
from yleum_api.services.generation.source_checkpoint import persist_checkpoint
from yleum_api.services.generation_runs import (
    GenerationDispatch,
    capacity_admitted_dispatch_token,
    load_generation_dispatch,
    promote_generation_after_admission,
    prompt_hash,
    store_generation_dispatch,
    write_capacity_dispatch_claim,
)
from yleum_api.services.orchestrator_client import ProjectCellResourceResponse

BASE = "a" * 40
TASK = "Original saved product with orders"
EXPANDED = "Expanded discovery request: create the complete application again."
BASE_FILES = {"src/app/page.tsx": "accepted page", "src/app/old.ts": "accepted old file"}
SAVED_FILES = {"src/app/page.tsx": "saved unfinished feature", "src/app/empty.ts": ""}


@pytest.fixture
async def admitted_checkpoint_case(db_session, test_engine, monkeypatch):
    """Real PG rows + isolated immutable object storage, no model/runtime network."""
    owner, project = await _owner_and_project(db_session)
    project.template = "max_miniapp"
    snapshot = Snapshot(project_id=project.id, commit_sha=BASE, prompt_text="Accepted product")
    db_session.add(snapshot)
    await db_session.flush()
    project.current_snapshot_id = snapshot.id
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    baseline = SourceBaseline(snapshot.id, BASE, dict(BASE_FILES))

    async def add_run(prompt, status, at):
        request = Message(project_id=project.id, role="user", content=prompt)
        assistant = Message(project_id=project.id, role="assistant", content="")
        db_session.add_all([request, assistant])
        await db_session.flush()
        run = GenerationRun(
            project_id=project.id, user_id=owner.id, user_message_id=request.id,
            assistant_message_id=assistant.id, status=status, response_mode="edit",
            idempotency_key=str(uuid4()), prompt_hash=prompt_hash(prompt), created_at=at,
        )
        store_generation_dispatch(run, GenerationDispatch(
            schema_version=1, project_id=project.id, user_id=owner.id,
            user_message_id=request.id, assistant_message_id=assistant.id,
            current_snapshot_id=snapshot.id, prompt_text=EXPANDED, model_id="test-no-provider",
            force_model=None, is_free=False, orchestrate=False, selected_elements=None,
        ))
        db_session.add(run)
        await db_session.commit()
        return run

    now = datetime.now(UTC)
    previous = await add_run(TASK, "running", now - timedelta(minutes=2))
    await persist_checkpoint(
        factory=factory, ids=GenerationIds(previous.id, project.id, owner.id,
            previous.user_message_id, previous.assistant_message_id),
        baseline=baseline, files=SAVED_FILES, original_prompt=TASK,
    )
    previous.status = "failed"
    previous.finished_at = now - timedelta(minutes=1)
    await db_session.commit()
    current = await add_run("Попробуй ещё раз", "pending", now)
    ids = GenerationIds(current.id, project.id, owner.id,
                        current.user_message_id, current.assistant_message_id)
    facts = ProjectGenerationFacts("max_miniapp", project.slug, "Saved product", None,
                                   None, False, "ru", False, "", "")
    settings = get_settings()
    monkeypatch.setattr(settings, "use_design_intelligence_plugin", False)
    monkeypatch.setattr(settings, "use_max_finalization_coordinator", False)
    monkeypatch.setattr(settings, "generation_recovery_execution_enabled", False)
    return SimpleNamespace(factory=factory, session=db_session, current=current, previous=previous,
        project=project, snapshot=snapshot, ids=ids, facts=facts, baseline=baseline)


class ReachedFirstModel(Exception):
    pass


class AdmissionStopped(Exception):
    pass


class InitializedRecovery(Exception):
    pass


async def run_until_first_model(case, monkeypatch, *, outcome="admitted", design=False):
    """Keep the real pipeline/runtime builder/CAS/loader/source-patch machinery."""
    records = []
    files = dict(BASE_FILES)
    events = []
    runtime_bindings = []
    stack_prompts = []
    final_vision = f"Restored design: {TASK}" if design else TASK
    design_contract = None
    if design:
        from yleum_api.services import design_plugin

        design_contract = SimpleNamespace(
            vision_context=final_vision, version=1, archetype="synthetic", preset_id="synthetic",
        )

        def build_design_contract(**kwargs):
            assert kwargs["brief"] == TASK
            return design_contract

        monkeypatch.setattr(get_settings(), "use_design_intelligence_plugin", True)
        monkeypatch.setattr(design_plugin, "build_design_contract", build_design_contract)
    model = AsyncMock()
    token = uuid4()
    if case.current.status == "queued_for_capacity":
        write_capacity_dispatch_claim(case.current, token=token, lease_seconds=60)
        await case.session.commit()
    dispatched_token = uuid4() if outcome == "wrong_token" else token

    async def stage_patch(writes, deletes):
        records.append("apply")
        assert writes["src/app/empty.ts"] == ""
        assert deletes == ("src/app/old.ts",)
        for path in deletes:
            files.pop(path, None)
        files.update(writes)

    handle = SimpleNamespace(
        stage_patch=stage_patch, snapshot_files=AsyncMock(side_effect=lambda: dict(files)),
        execute=AsyncMock(side_effect=AssertionError("unexpected model/tool execution")),
        sync_preview=AsyncMock(side_effect=AssertionError("draft must not publish preview")),
        is_portable=lambda: False, capabilities={},
    )

    async def physical_runtime(**kwargs):
        records.append("runtime")
        assert kwargs["capacity_dispatch_token"] == dispatched_token
        assert kwargs["vision_context"] == EXPANDED
        assert case.current.status in {"pending", "queued_for_capacity"}
        assert "source_checkpoint_resume" not in (case.current.agent_state or {})
        if outcome == "cancel":
            case.current.status = "cancel_requested"
            await case.session.commit()
        actual = await promote_generation_after_admission(
            case.factory, run_id=case.current.id, dispatch_token=dispatched_token,
        )
        await case.session.refresh(case.current)
        if actual != "admitted":
            raise AdmissionStopped(actual)
        assert case.current.status == "running"
        records.append("admitted")
        if (on_admitted := kwargs.get("on_admitted")) is not None:
            workspace = ProjectCellWorkspace(
                project_id=case.project.id, owner_id=case.current.user_id,
                generation_run_id=case.current.id, provider="docker_owner_canary",
                provider_ref="test-provider", state="ready", fencing_epoch=1,
            )
            case.session.add(workspace)
            await case.session.flush()
            response = ProjectCellResourceResponse.from_json({
                "workspace_id": str(workspace.id), "state": "resources_ready",
                "provider_ref": workspace.provider_ref, "fencing_epoch": workspace.fencing_epoch,
                "has_workspace": True, "has_agent_home": True, "has_postgres": True,
                "has_redis": True,
            })
            ensure = ProjectCellOperation(
                workspace_id=workspace.id, generation_run_id=case.current.id,
                idempotency_key="test-live-ensure", request_digest="a" * 64,
                kind="ensure", status="completed", fencing_epoch=workspace.fencing_epoch,
                result_payload=response.to_wire_json(), finished_at=datetime.now(UTC),
            )
            case.session.add(ensure)
            await case.session.commit()
            await on_admitted(ensure.id)
        return dict(project_cell_handle=handle, base_agent_executor=handle.execute,
            max_shell_enabled=False, active_max_locked_files=frozenset(), agent_result=None)

    async def emit(kind, value):
        events.append((kind, value))

    async def stack(**kwargs):
        records.append("stack")
        stack_prompts.append(kwargs["prompt_text"])
        assert kwargs["_design_contract"] is design_contract
        return StackPrompt("", None, None, None, "synthetic system", False)

    async def first_model(**kwargs):
        records.append("model")
        await model()
        async with case.factory() as session:
            committed = await session.get(GenerationRun, case.current.id)
            marker = committed.agent_state.get("source_checkpoint_resume")
            assert marker is not None, "admitted retry lost source checkpoint provenance"
            assert marker["previous_run_id"] == marker["source_run_id"] == str(case.previous.id)
            assert marker["baseline_sha"] == BASE
        assert files == SAVED_FILES
        assert kwargs["workspace_context_files"] == SAVED_FILES
        assert kwargs["prompt_text"] == TASK
        assert TASK in kwargs["plan"].user
        assert stack_prompts == [TASK]
        assert runtime_bindings[0].vision_context == final_vision
        assert any(kind == "agent.continuation" for kind, _ in events)
        assert records.index("admitted") < records.index("apply") < records.index("model")
        raise ReachedFirstModel

    monkeypatch.setattr(agent_runtime, "_prepare_max_runtime_context", physical_runtime)
    actual_prepare = agent_pipeline.prepare_agent_runtime

    async def observe_prepare(**kwargs):
        result = await actual_prepare(**kwargs)
        runtime_bindings.append(result[0])
        return result

    monkeypatch.setattr(agent_pipeline, "prepare_agent_runtime", observe_prepare)
    monkeypatch.setattr(agent_pipeline, "require_named_behavior_readiness", AsyncMock())
    monkeypatch.setattr(agent_pipeline, "prepare_stack_prompt", stack)
    monkeypatch.setattr(agent_pipeline, "execute_agent_turn", first_model)
    kwargs = dict(
        _consume_free_generation=AsyncMock(), baseline=case.baseline,
        capacity_dispatch_token=dispatched_token, factory=case.factory,
        force_model="synthetic-test", ids=case.ids, is_free=False, model_id="test-no-provider",
        orchestrate=design, progress=SimpleNamespace(emit_agent_event=emit),
        project_info=case.facts, prompt_text=EXPANDED, runtime=GenerationRuntime(),
        selected_elements=None,
    )
    return SimpleNamespace(invoke=lambda: agent_pipeline.run_agent_generation(**kwargs),
        records=records, files=files, model=model, kwargs=kwargs)


@pytest.mark.parametrize("initial_status", ["pending", "queued_for_capacity"])
@pytest.mark.parametrize("previous_status", ["failed", "cancelled"])
async def test_real_admission_recovers_source_before_first_model(
    admitted_checkpoint_case, monkeypatch, initial_status, previous_status,
):
    case = admitted_checkpoint_case
    case.previous.status = previous_status
    case.current.status = initial_status
    await case.session.commit()
    run = await run_until_first_model(case, monkeypatch)
    with pytest.raises(ReachedFirstModel):
        await run.invoke()
    run.model.assert_awaited_once()
    assert run.records == ["runtime", "admitted", "stack", "apply", "model"]


@pytest.mark.parametrize("initial_status, lose_commit_ack, original_prompt, dispatch_change", [
    pytest.param("pending", False, EXPANDED, None, id="pending"),
    pytest.param("queued_for_capacity", False, EXPANDED, None, id="queued"),
    pytest.param("pending", True, EXPANDED, None, id="lost-ack"),
    pytest.param("pending", False, TASK, None, id="compiled-discovery"),
    pytest.param("pending", False, TASK, "attachment", id="unbound-discovery-attachment"),
    pytest.param("pending", False, TASK, "no-receipt", id="unattested-discovery"),
    pytest.param("pending", False, TASK, "prompt", id="changed-compiled-discovery"),
    pytest.param("pending", False, TASK, "raw-prompt", id="compiled-discovery-replaced-by-raw"),
])
async def test_durable_recovery_initializes_after_real_max_admission(
    admitted_checkpoint_case, test_engine, monkeypatch,
    initial_status, lose_commit_ack, original_prompt, dispatch_change,
):
    from tests.test_generation_recovery_readers import install_healthy_reader_inventory

    case = admitted_checkpoint_case
    case.current.status = initial_status
    case.current.execution_backend = "worker"
    request = await case.session.get(Message, case.current.user_message_id)
    request.content = original_prompt
    case.current.prompt_hash = prompt_hash(request.content)
    dispatch = load_generation_dispatch(case.current)
    if dispatch_change == "attachment":
        dispatch = replace(
            dispatch, reference_images=[{"id": str(uuid4()), "sha256": "a" * 64}],
        )
    store_generation_dispatch(case.current, dispatch, compiled=(
        original_prompt != EXPANDED and dispatch_change != "no-receipt"
    ))
    if dispatch_change in {"prompt", "raw-prompt"}:
        changed_prompt = original_prompt if dispatch_change == "raw-prompt" else "Changed expansion"
        state = case.current.agent_state
        case.current.agent_state = {**state, "dispatch": {
            **state["dispatch"], "prompt_text": changed_prompt,
        }}
    await case.session.commit()
    run = await run_until_first_model(case, monkeypatch)
    install_healthy_reader_inventory(monkeypatch, refresh=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "generation_recovery_execution_enabled", True)
    monkeypatch.setattr(settings, "generation_recovery_mode", "canary")
    monkeypatch.setattr(settings, "generation_recovery_canary_project_ids", str(case.project.id))
    monkeypatch.setattr(settings, "generation_provider_attempts_enabled", True)
    monkeypatch.setattr(settings, "generation_response_retention_enabled", True)
    monkeypatch.setattr(settings, "generation_recovery_soft_windows_enabled", True)
    monkeypatch.setattr(recovery_execution, "store_execution_context", AsyncMock(
        return_value=CheckpointRef(object_key="owned/context", sha256="b" * 64),
    ))
    initialize = recovery_execution.initialize_execution
    lost_ack = False

    class AdmissionSession(AsyncSession):
        async def commit(self):
            nonlocal lost_ack
            loses_this_ack = lose_commit_ack and not lost_ack and any(
                isinstance(row, GenerationRun) and recovery_execution.has_recovery_state(row)
                for row in self.dirty
            )
            await super().commit()
            if loses_this_ack:
                lost_ack = True
                raise ConnectionError("lost admission commit acknowledgement")

    admission_factory = async_sessionmaker(
        test_engine, class_=AdmissionSession, expire_on_commit=False,
    )

    async def expect_initialized(_factory, **kwargs):
        initialized = await initialize(admission_factory, **kwargs)
        async with case.factory() as session:
            active = await session.get(GenerationRun, case.current.id)
            assert active.status == "running"
            assert capacity_admitted_dispatch_token(active) == run.kwargs["capacity_dispatch_token"]
            assert recovery_execution.recovery_state(active) == initialized
            assert initialized.version == 3
            assert initialized.standard_publication
            assert initialized.identity.run_id == case.current.id
            assert initialized.requirements[0].text == original_prompt
            assert initialized.execution.physical_state == "active"
            assert initialized.execution.control_workspace_id is not None
            assert initialized.execution.control_fencing_epoch == 1
        raise InitializedRecovery

    monkeypatch.setattr(recovery_execution, "initialize_execution", expect_initialized)
    expected = (
        pytest.raises(RecoveryContractError, match="original prompt/baseline conflict")
        if dispatch_change else pytest.raises(InitializedRecovery)
    )
    async with test_engine.connect() as owner:
        key = int.from_bytes(case.current.id.bytes[-4:], "big", signed=True)
        await owner.execute(text("SELECT pg_advisory_lock(1195724366,:key)"), {"key": key})
        await owner.commit()
        token = recovery_execution._SESSION_OWNER.set(
            recovery_execution.SessionOwnership(case.current.id, owner),
        )
        try:
            with expected:
                await run.invoke()
        finally:
            recovery_execution._SESSION_OWNER.reset(token)
            await owner.execute(text("SELECT pg_advisory_unlock(1195724366,:key)"), {"key": key})
            await owner.commit()
    assert run.records == ["runtime", "admitted"]
    assert lost_ack == lose_commit_ack
    run.model.assert_not_awaited()


async def test_baseline_accepts_the_bound_raw_restoration_adaptation(admitted_checkpoint_case):
    from yleum_api.schemas.message import RestorationAdaptationReference
    from yleum_api.services.generation.recovery_contract import RecoveryIdentity, RecoveryState
    from yleum_api.services.generation.recovery_store import _baseline_sha
    from yleum_api.services.restoration_adaptation import adaptation_reservation_prompt

    case = admitted_checkpoint_case
    run = case.current
    request = await case.session.get(Message, run.user_message_id)
    request.content = EXPANDED
    reference = RestorationAdaptationReference(
        operation_id=uuid4(), expected_draft_snapshot_id=case.snapshot.id,
    )
    run.prompt_hash = prompt_hash(adaptation_reservation_prompt(request.content, reference))
    run.agent_state = {**run.agent_state, "restoration_adaptation": {
        "version": 1, "project_id": str(case.project.id), "owner_id": str(run.user_id),
        "adaptation_run_id": str(run.id), "operation_id": str(reference.operation_id),
        "base_draft_snapshot_id": str(case.snapshot.id),
    }}
    await case.session.commit()
    state = RecoveryState(identity=RecoveryIdentity(
        run_id=run.id, project_id=case.project.id, user_id=run.user_id,
        accepted_snapshot_id=case.snapshot.id, supersedes_run_id=None, prompt_hash=run.prompt_hash,
    ))
    assert await _baseline_sha(case.session, run=run, project=case.project, state=state) == BASE


async def test_restored_design_context_is_final_before_model(admitted_checkpoint_case, monkeypatch):
    run = await run_until_first_model(admitted_checkpoint_case, monkeypatch, design=True)
    with pytest.raises(ReachedFirstModel):
        await run.invoke()
    run.model.assert_awaited_once()


@pytest.mark.parametrize("outcome", ["wrong_token", "cancel"])
async def test_unadmitted_retry_never_restores_source_or_calls_model(
    admitted_checkpoint_case, monkeypatch, outcome,
):
    case = admitted_checkpoint_case
    case.current.status = "queued_for_capacity"
    await case.session.commit()
    run = await run_until_first_model(case, monkeypatch, outcome=outcome)
    with pytest.raises(AdmissionStopped, match="lost" if outcome == "wrong_token" else "cancelled"):
        await run.invoke()
    run.model.assert_not_awaited()
    assert run.files == BASE_FILES
    assert "apply" not in run.records
    await case.session.refresh(case.current)
    assert "source_checkpoint_resume" not in (case.current.agent_state or {})
    assert case.current.status == ("queued_for_capacity" if outcome == "wrong_token"
                                   else "cancel_requested")
