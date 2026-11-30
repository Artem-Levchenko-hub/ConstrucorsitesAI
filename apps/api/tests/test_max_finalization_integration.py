from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from tests.test_max_finalization import (
    _files,
    _install_exact_release_probe,
    _new_harness,
)
from tests.test_portable_cell_capabilities import _shopping_source_with_final_tests
from tests.test_visible_filter_source_contract import PAGE, PROMPT, SORT_PAGE, SORT_PROMPT
from yleum_api.models.project_cell import (
    ProjectCellActivityLease,
    ProjectCellCandidate,
    ProjectCellProofResult,
)
from yleum_api.services.generation.source_error_classification import SourceFailure
from yleum_api.services.max_finalization import MaxFinalizationStatus
from yleum_api.services.project_cell_executor import ProjectCellCommandRole


@pytest.fixture(autouse=True)
def _exact_release_probe(monkeypatch: pytest.MonkeyPatch):
    cleanup = _install_exact_release_probe(monkeypatch)
    yield
    cleanup()


async def test_finalization_returns_missing_capability_to_same_workspace_editor(
    db_session, test_engine,
):
    harness = await _new_harness(db_session, test_engine)
    tree = harness.files
    feedback = []

    async def repair(detail):
        feedback.append(detail)
        tree["src/app/page.tsx"] = (
            "export default function Page(){return <main>Каталог товаров</main>}"
        )

    outcome = await harness.coordinator.finalize_with_repair(prompt="Каталог", repair=repair)

    assert outcome.status is MaxFinalizationStatus.COMPLETE
    assert len(feedback) == 1 and "каталог" in feedback[0]
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == 1


@pytest.mark.parametrize("first_change", [None, "unfinished_product", "auxiliary", "styles"])
async def test_interrupted_max_draft_changes_strategy_and_promotes_in_same_run(
    db_session, test_engine, first_change,
):
    harness = await _new_harness(db_session, test_engine)
    run_id = harness.coordinator.generation_run_id
    original = dict(harness.files)
    passes = []

    async def repair(detail):
        passes.append(detail)
        assert "incomplete_response" in detail
        assert ProjectCellCommandRole.FULL_BUILD not in harness.roles
        count = await db_session.scalar(select(func.count()).select_from(ProjectCellCandidate))
        assert count == 0
        if len(passes) == 1:
            assert harness.files == original
            if first_change == "unfinished_product":
                harness.files["src/app/page.tsx"] += "\n// unfinished repair"
            if first_change == "auxiliary":
                harness.files["tests/meal.test.ts"] = "// no product change"
            if first_change == "styles":
                harness.files["src/app/globals.css"] = "main { padding: 12px; }"
                return True
            return first_change == "auxiliary"
        harness.files["src/app/page.tsx"] = (
            "export default function Page(){return <main>Рацион на месяц</main>}"
        )
        return True

    async def preflight():
        return None

    outcome = await harness.coordinator.finalize_with_repair(
        prompt="Build tracker", repair=repair, source_preflight=preflight,
        interrupted_source_reason="incomplete_response", autonomous_source_repair=True,
    )

    assert len(passes) == (1 if first_change == "styles" else 2)
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == 1
    assert outcome.status is MaxFinalizationStatus.COMPLETE
    candidate = await db_session.scalar(select(ProjectCellCandidate))
    assert candidate is not None and candidate.generation_run_id == run_id


@pytest.mark.parametrize("case", ["with_test", "compile_error", "without_test", "api_only"])
async def test_interrupted_first_app_can_launch_with_or_without_a_scenario_test(
    db_session, test_engine, monkeypatch, case,
):
    from yleum_api.services.generation import recovery_pipeline

    harness = await _new_harness(db_session, test_engine, build_green=case != "compile_error")
    harness.files.update(_shopping_source_with_final_tests())
    if case != "without_test":
        harness.files["tests/first-use.test.mjs"] = (
            "test('save a shopping item', async () => exerciseFirstUse(journey));"
        )
    driver = SimpleNamespace(primary_action_only=True, context={"completed": {}}, state=None)
    harness.coordinator.continuation = driver

    async def execute_owned_role(owner, *, invoke, **_):
        assert owner is driver
        return await invoke()

    monkeypatch.setattr(recovery_pipeline, "run_durable_role", execute_owned_role)

    async def preflight():
        return None

    prompt = (
        "API-only. Add GET /api/restoration-probe."
        if case == "api_only" else "Список покупок. Покажи историю покупок."
    )
    outcome = await harness.coordinator.finalize(
        prompt=prompt, files=harness.files, source_preflight=preflight,
        interrupted_source_reason="incomplete_response",
    )
    if case in {"with_test", "without_test"}:
        assert outcome.status is MaxFinalizationStatus.COMPLETE
        assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == 1
        assert len(harness.runtime_probes) == 1
    else:
        assert outcome.status is not MaxFinalizationStatus.COMPLETE
        expected_builds = 1 if case == "compile_error" else 0
        assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == expected_builds
        assert harness.runtime_probes == []
        assert await db_session.scalar(select(func.count()).select_from(ProjectCellCandidate)) == 0
        if case == "api_only":
            assert "previous turn stopped" in outcome.redacted_detail


@pytest.mark.parametrize("page,prompt,missing", [
    (PAGE, PROMPT, "setFilter"),
    (SORT_PAGE, SORT_PROMPT, "setSortOrder"),
    (SORT_PAGE.replace(
        "return <main>",
        'return <main><button onClick={()=>setSortOrder("asc")}>Дешевле</button>',
    ), SORT_PROMPT, "sortedCatalog"),
])
async def test_unreferenced_requested_controls_block_candidate_before_green_build(
    db_session, test_engine, page, prompt, missing,
):
    harness = await _new_harness(db_session, test_engine)
    harness.files["src/app/page.tsx"] = page
    harness.files["patch.js"] = "console.log('Все / До 30 минут / Больше 30 минут; success');"

    outcome = await harness.coordinator.finalize(files=harness.files, prompt=prompt)

    assert outcome.status is MaxFinalizationStatus.NEEDS_EDIT
    assert missing in outcome.redacted_detail
    assert harness.roles == []
    candidates = await db_session.scalar(select(func.count()).select_from(ProjectCellCandidate))
    assert candidates == 0


async def test_filter_repair_reuses_guarded_finalization_without_relaxing_proofs(
    db_session, test_engine,
):
    harness = await _new_harness(db_session, test_engine)
    harness.files["src/app/page.tsx"] = PAGE
    feedback = []

    async def repair(detail):
        feedback.append(detail)
        harness.files["src/app/page.tsx"] = PAGE.replace(
            "return <main>",
            'return <main><button onClick={() => setFilter("short")}>До 30 минут</button>',
        )

    outcome = await harness.coordinator.finalize_with_repair(prompt=PROMPT, repair=repair)

    assert outcome.status is MaxFinalizationStatus.COMPLETE
    assert len(feedback) == 1 and "setFilter" in feedback[0]
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == 1
    assert len(harness.runtime_probes) == 1


@pytest.mark.parametrize("changes, expected_calls", [(False, 1), (True, 2)])
async def test_finalization_repairs_stop_without_success_or_unbounded_retries(
    db_session, test_engine, changes, expected_calls,
):
    harness = await _new_harness(db_session, test_engine)
    tree = harness.files
    initial = tree["src/app/page.tsx"]
    calls = []

    async def repair(detail):
        calls.append(detail)
        if changes:
            tree["src/app/page.tsx"] = (
                initial + "\n// still incomplete" if len(calls) == 1 else initial
            )

    outcome = await harness.coordinator.finalize_with_repair(prompt="Каталог", repair=repair)

    assert outcome.status is MaxFinalizationStatus.NEEDS_EDIT
    assert len(calls) == expected_calls
    assert harness.roles == []


async def test_finalization_does_not_hide_editor_provider_failure(db_session, test_engine):
    harness = await _new_harness(db_session, test_engine)

    async def repair(detail):
        raise RuntimeError("PROVIDER_AUTH_FAILED")

    with pytest.raises(RuntimeError, match="PROVIDER_AUTH_FAILED"):
        await harness.coordinator.finalize_with_repair(prompt="Каталог", repair=repair)
    assert harness.roles == []


async def test_identity_mutation_keeps_compiler_diagnostics(db_session, test_engine):
    harness = await _new_harness(db_session, test_engine)
    original = harness.coordinator.executor.run_role

    async def run_role(role, operation_id):
        result = await original(role, operation_id)
        if role is ProjectCellCommandRole.FAST_CHECK:
            return replace(
                result, ok=False,
                after=replace(result.after, workspace_revision="a" * 64),
                redacted_detail="src/Stock.tsx(12,3): TS2322: label is not an Input prop",
            )
        return result

    harness.coordinator.executor = replace(harness.coordinator.executor, run_role=run_role)
    result = await harness.coordinator.fast_check()
    assert result.outcome == "red"
    assert "frozen proof identity" in result.redacted_detail
    assert "src/Stock.tsx(12,3): TS2322" in result.redacted_detail


async def test_authored_max_finalization_is_single_pass_and_terminal(
    db_session: AsyncSession,
    test_engine: AsyncEngine,
) -> None:
    harness = await _new_harness(db_session, test_engine)

    fast_check = await harness.coordinator.fast_check()
    outcome = await harness.coordinator.finalize(
        files=_files(),
        prompt="Build tracker",
    )

    assert fast_check.outcome == "green"
    assert outcome.status is MaxFinalizationStatus.COMPLETE
    assert harness.roles == [
        ProjectCellCommandRole.BOOTSTRAP,
        ProjectCellCommandRole.FAST_CHECK,
        ProjectCellCommandRole.FULL_BUILD,
    ]
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as session:
        dimensions = list(
            await session.scalars(
                select(ProjectCellProofResult.dimension).order_by(
                    ProjectCellProofResult.dimension
                )
            )
        )
        candidate_count = int(
            await session.scalar(select(func.count(ProjectCellCandidate.id))) or 0
        )
        accepted_count = int(
            await session.scalar(
                select(func.count(ProjectCellCandidate.id)).where(
                    ProjectCellCandidate.status == "accepted"
                )
            )
            or 0
        )
        active_leases = int(
            await session.scalar(
                select(func.count(ProjectCellActivityLease.operation_id)).where(
                    ProjectCellActivityLease.state == "active"
                )
            )
            or 0
        )

    assert dimensions == [
        "bootstrap",
        "fast_check",
        "full_build",
        "release",
        "runtime",
    ]
    assert candidate_count == accepted_count == 1
    assert active_leases == 0


@pytest.mark.parametrize("change_source", [False, True])
@pytest.mark.parametrize("failure", ["missing_build", "sql_dependency"])
async def test_missing_production_build_repairs_test_in_same_workspace(
    db_session, test_engine, change_source, failure,
):
    harness = await _new_harness(db_session, test_engine)
    executor = harness.coordinator.executor
    tree = harness.files
    feedback = []
    original_role = executor.run_role

    async def run_role(role, operation_id):
        result = await original_role(role, operation_id)
        if role is ProjectCellCommandRole.FULL_BUILD and not feedback:
            detail = (
                "service web readiness failed: Could not find a production build "
                "in the '.next' directory. Tests ran next dev after next build."
                + "\n[successful task log] " + "x" * 8000
            ) if failure == "missing_build" else (
                "[project-migration-source-error:42P01] A referenced relation is absent. "
                "The controller SQL transaction aborted; no migration batch was committed."
            )
            return replace(result, ok=False, redacted_detail=detail)
        return result

    async def repair(detail):
        feedback.append(detail)
        if change_source:
            if failure == "missing_build":
                tree["tests/runtime.test.mjs"] = "// test production server in an isolated port"
            else:
                tree["drizzle/0002_notes.sql"] = "CREATE TABLE notes(subject text NOT NULL);"

    harness.coordinator.executor = replace(
        executor,
        run_role=run_role,
    )
    outcome = await harness.coordinator.finalize_with_repair(prompt="Build tracker", repair=repair)
    assert len(feedback) == 1
    if failure == "missing_build":
        assert "Could not find a production build" in feedback[0]
        assert "Repair the test/manifest" in feedback[0]
    else:
        assert "project-migration-source-error:42P01" in feedback[0]
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == (2 if change_source else 1)
    expected = MaxFinalizationStatus.COMPLETE if change_source else MaxFinalizationStatus.NEEDS_EDIT
    assert outcome.status is expected
    async with async_sessionmaker(test_engine)() as session:
        red_builds = await session.scalar(select(func.count(ProjectCellProofResult.id)).where(
            ProjectCellProofResult.dimension == "full_build",
            ProjectCellProofResult.outcome == "red",
        ))
        assert red_builds == 1


async def test_unclassified_service_failure_does_not_trigger_model_repair(db_session, test_engine):
    harness = await _new_harness(db_session, test_engine)
    original_role = harness.coordinator.executor.run_role

    async def run_role(role, operation_id):
        result = await original_role(role, operation_id)
        if role is ProjectCellCommandRole.FULL_BUILD:
            return replace(result, ok=False, redacted_detail="service web readiness failed: 502")
        return result

    async def repair(detail):
        raise AssertionError("infrastructure failure must not trigger speculative editing")

    harness.coordinator.executor = replace(harness.coordinator.executor, run_role=run_role)
    outcome = await harness.coordinator.finalize_with_repair(prompt="Build tracker", repair=repair)
    assert outcome.status is MaxFinalizationStatus.FAILED


@pytest.mark.parametrize("repair_ok", [False, True])
@pytest.mark.parametrize("compiler_red", [False, True])
async def test_late_handoff_checks_each_revision_before_sql_or_full_build(
    db_session, test_engine, monkeypatch, repair_ok, compiler_red,
):
    harness = await _new_harness(db_session, test_engine)
    executor = harness.coordinator.executor
    feedback = []
    revisions = []
    main_page = "src/app/page.tsx"
    detail = f"{main_page}(3,2): error TS2322: Type 'number' is not assignable to type 'string'."
    harness.files["drizzle/0001_notes.sql"] = "CREATE TABLE notes(subject text NOT NULL);"

    async def run_role(role, operation_id):
        if role is ProjectCellCommandRole.FULL_BUILD:
            assert feedback and repair_ok
            assert len(revisions) == 2 and revisions[0] != revisions[1]
            assert harness.roles[-1] is ProjectCellCommandRole.FAST_CHECK
        result = await executor.run_role(role, operation_id)
        if compiler_red and role is ProjectCellCommandRole.FAST_CHECK and not feedback:
            return replace(result, ok=False, redacted_detail=detail)
        return result

    async def source_failure(receipt):
        assert receipt.dimension == "fast_check" and receipt.outcome == "red"
        return SourceFailure("type_error", main_page, (main_page,))

    async def migration_preflight():
        revisions.append(dict(harness.files))
        return None

    async def generic_repair(reason):
        assert not compiler_red, "A confirmed compiler path must use the restricted repair"
        assert harness.roles[-1] is ProjectCellCommandRole.FAST_CHECK
        assert ProjectCellCommandRole.FULL_BUILD not in harness.roles
        assert "no_progress" in reason
        feedback.append(reason)
        if repair_ok:
            harness.files[main_page] += "\n// finish stopped draft"

    async def compiler_repair(reason, failure):
        assert ProjectCellCommandRole.FULL_BUILD not in harness.roles
        assert failure.allowed_paths == (main_page,)
        feedback.append(reason)
        if repair_ok:
            harness.files[main_page] += "\n// compiler fix"

    monkeypatch.setattr(harness.coordinator, "source_failure", source_failure)
    harness.coordinator.executor = replace(executor, run_role=run_role)
    outcome = await harness.coordinator.finalize_with_repair(
        prompt="Build tracker", repair=generic_repair, repair_source=compiler_repair,
        source_preflight=migration_preflight, max_source_repairs=1,
        interrupted_source_reason="no_progress",
    )
    assert len(feedback) == 1
    if compiler_red:
        assert feedback == [detail]
    assert harness.roles.count(ProjectCellCommandRole.FAST_CHECK) == (2 if repair_ok else 1)
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == int(repair_ok)
    assert outcome.status is (
        MaxFinalizationStatus.COMPLETE if repair_ok else MaxFinalizationStatus.NEEDS_EDIT
    )


async def test_three_distinct_repairs_keep_full_finalization_and_promote_only_green(
    db_session, test_engine,
):
    harness = await _new_harness(
        db_session, test_engine, build_green=False,
        build_detail=(
            "src/app/page.tsx(3,2): error TS2322: "
            "Type 'number' is not assignable to type 'string'."
        ),
    )
    calls = []
    async def repair(detail):
        calls.append(detail)
        # Three distinct actual source states; the full build stays red for the first two.
        harness.files["src/app/page.tsx"] = (
            "export default function Page(){return <main>Tracker revision "
            + str(len(calls)) + "</main>}"
        )
        if len(calls) == 3:
            harness.set_build_green(True)
    outcome = await harness.coordinator.finalize_with_repair(prompt="Build tracker", repair=repair)
    assert outcome.status is MaxFinalizationStatus.COMPLETE
    assert len(calls) == 3
    assert harness.roles.count(ProjectCellCommandRole.FULL_BUILD) == 4
    assert len(harness.runtime_probes) == 1
    candidates = list(await db_session.scalars(select(ProjectCellCandidate)))
    assert len(candidates) == 1 and candidates[0].status == "accepted"
