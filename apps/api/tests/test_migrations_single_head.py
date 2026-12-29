"""Migration-chain safety guard (G008 — durable week-long builds).

Four agents push to `main`; the classic failure is two migrations declaring the
SAME `down_revision` (a fork) or a duplicate `revision` id — `alembic upgrade
head` then errors with "multiple heads" and a deploy can silently ship against a
half-migrated DB. This test makes that impossible to merge unnoticed: it parses
the migration chain statically (no DB needed) and asserts it is a single linear
line with exactly one head and one root.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock, call
from uuid import uuid4

import asyncpg  # type: ignore[import-untyped]
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from yleum_api.core.config import get_settings

_VERSIONS = Path(__file__).resolve().parent.parent / "migrations" / "versions"
_API_ROOT = Path(__file__).resolve().parents[1]
_CURRENT_HEAD = "0123_manual_verification"
_RECOVERY_REVISION = "0088_generation_recovery_effects"
# Migrations use either bare (`revision = "x"`) or annotated
# (`revision: str = "x"`, `down_revision: Union[str, None] = "x"`) declarations —
# the optional `(?::[^=\n]+)?` swallows a type annotation. A root's
# `down_revision = None` (unquoted) intentionally does NOT match, so it maps to
# None — without that, the `None` inside `Union[str, None]` would mislead us.
_REV = re.compile(r'^revision\s*(?::[^=\n]+)?=\s*["\']([^"\']+)["\']', re.M)
_DOWN = re.compile(r'^down_revision\s*(?::[^=\n]+)?=\s*["\']([^"\']+)["\']', re.M)


def _asyncpg_dsn(url: str) -> str:
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def _normalized_catalog_sql(value: str) -> str:
    return " ".join(value.replace("::text", "").split())


async def _execute(dsn: str, statement: str) -> str:
    connection = await asyncpg.connect(dsn)
    try:
        return str(await connection.execute(statement))
    finally:
        await connection.close()


async def _fetch(dsn: str, statement: str) -> list[asyncpg.Record]:
    connection = await asyncpg.connect(dsn)
    try:
        return list(await connection.fetch(statement))
    finally:
        await connection.close()


async def _fetchval(dsn: str, statement: str) -> object:
    connection = await asyncpg.connect(dsn)
    try:
        return await connection.fetchval(statement)
    finally:
        await connection.close()


@dataclass(frozen=True)
class ProjectCellMigrationDatabase:
    config: Config
    dsn: str

    def upgrade(self, revision: str) -> None:
        command.upgrade(self.config, revision)

    def fetch(self, statement: str) -> list[asyncpg.Record]:
        return asyncio.run(_fetch(self.dsn, statement))

    def fetchval(self, statement: str) -> object:
        return asyncio.run(_fetchval(self.dsn, statement))


@pytest.fixture
def project_cell_migration_database(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[ProjectCellMigrationDatabase]:
    configured_url = os.environ.get("DATABASE_TEST_URL") or os.environ["DATABASE_URL"]
    parsed = make_url(configured_url)
    database_name = f"omnia_project_cell_{uuid4().hex}"
    target_url = parsed.set(database=database_name).render_as_string(hide_password=False)
    admin_url = parsed.set(database="postgres").render_as_string(hide_password=False)
    admin_dsn = _asyncpg_dsn(admin_url)
    target_dsn = _asyncpg_dsn(target_url)

    asyncio.run(_execute(admin_dsn, f'CREATE DATABASE "{database_name}"'))
    monkeypatch.setenv("DATABASE_URL", target_url)
    monkeypatch.setenv("DATABASE_TEST_URL", target_url)
    get_settings.cache_clear()
    config = Config(str(_API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(_API_ROOT / "migrations"))
    config.set_main_option("path_separator", "os")
    try:
        yield ProjectCellMigrationDatabase(config=config, dsn=target_dsn)
    finally:
        get_settings.cache_clear()
        asyncio.run(_execute(admin_dsn, f'DROP DATABASE "{database_name}" WITH (FORCE)'))


def _chain() -> dict[str, str | None]:
    """Map each revision id -> its down_revision (None for the root)."""
    chain: dict[str, str | None] = {}
    for path in _VERSIONS.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        rev = _REV.search(text)
        if not rev:
            continue
        down = _DOWN.search(text)
        chain[rev.group(1)] = down.group(1) if down else None
    return chain


def _load_capacity_queue_migration() -> ModuleType:
    path = _VERSIONS / "0055_project_cell_capacity_queue.py"
    spec = importlib.util.spec_from_file_location("migration_0055_capacity_queue", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capacity_queue_migration_uses_actual_generation_constraint_names() -> None:
    migration = _load_capacity_queue_migration()
    recorder = Mock()
    recorder.f.side_effect = lambda name: name
    migration.op = recorder

    migration.upgrade()

    recorder.drop_constraint.assert_any_call(
        "ck_generation_runs_ck_generation_runs_status_allowed",
        "generation_runs",
        type_="check",
    )
    upgrade_create = next(
        item
        for item in recorder.create_check_constraint.call_args_list
        if item.args[1] == "generation_runs"
    )
    assert upgrade_create.args[0] == "ck_generation_runs_status_allowed"
    assert "queued_for_capacity" in str(upgrade_create.args[2])

    recorder.reset_mock()
    recorder.f.side_effect = lambda name: name
    migration.downgrade()

    assert (
        call("ck_generation_runs_status_allowed", "generation_runs", type_="check")
        in recorder.drop_constraint.call_args_list
    )
    downgrade_create = next(
        item
        for item in recorder.create_check_constraint.call_args_list
        if item.args[1] == "generation_runs"
    )
    assert downgrade_create.args[0] == ("ck_generation_runs_ck_generation_runs_status_allowed")
    assert "queued_for_capacity" not in str(downgrade_create.args[2])


def test_revision_ids_are_unique() -> None:
    # A duplicate revision id is two files claiming the same node — ambiguous.
    files = list(_VERSIONS.glob("*.py"))
    revs: list[str] = []
    for path in files:
        m = _REV.search(path.read_text(encoding="utf-8"))
        if m:
            revs.append(m.group(1))
    assert len(revs) == len(set(revs)), "duplicate revision id(s) in migrations/"


def test_no_two_migrations_share_a_parent() -> None:
    # Two migrations with the same down_revision = a fork = "multiple heads".
    chain = _chain()
    parents = [d for d in chain.values() if d is not None]
    dupes = {p for p in parents if parents.count(p) > 1}
    assert not dupes, f"forked migration chain — these down_revisions are claimed twice: {dupes}"


def test_exactly_one_head() -> None:
    chain = _chain()
    assert chain, "no migrations found"
    downs = {d for d in chain.values() if d is not None}
    heads = [rev for rev in chain if rev not in downs]
    assert len(heads) == 1, f"expected exactly one head, found {sorted(heads)}"


def test_security_and_analytics_extend_the_only_migration_head() -> None:
    # Mutation caught: placing execution ownership on the wrong parent or forking.
    chain = _chain()
    downs = {down for down in chain.values() if down is not None}
    heads = sorted(revision for revision in chain if revision not in downs)
    assert heads == [_CURRENT_HEAD]
    assert chain[_CURRENT_HEAD] == "0122_signup_offers"
    assert chain["0122_signup_offers"] == "0121_project_shop"
    assert chain["0121_project_shop"] == "0120_product_metrics_access"
    assert chain["0120_product_metrics_access"] == "0119_product_metrics"
    assert chain["0119_product_metrics"] == "0118_module_trial"
    assert chain["0118_module_trial"] == "0117_module_design_edits"
    assert chain["0117_module_design_edits"] == "0116_module_plan_prices"
    assert chain["0116_module_plan_prices"] == "0115_max_launch_verified"
    assert chain["0115_max_launch_verified"] == "0114_attempt_project_deleted"
    assert chain["0114_attempt_project_deleted"] == "0113_max_module_projects"
    assert chain["0113_max_module_projects"] == "0112_max_booking_solution"
    assert chain["0112_max_booking_solution"] == "0111_max_owner_chat_question"
    assert chain["0111_max_owner_chat_question"] == "0110_studio_activity"
    assert chain["0110_studio_activity"] == "0109_aitunnel_app_ai"
    assert chain["0109_aitunnel_app_ai"] == "0108_provider_retry_after"
    assert chain["0108_provider_retry_after"] == "0107_expired_provider_reservation"
    assert chain["0107_expired_provider_reservation"] == "0106_native_transcript_refusal"
    assert chain["0106_native_transcript_refusal"] == "0105_max_nutrition_ai"
    assert chain["0105_max_nutrition_ai"] == "0104_max_catalog_delivery"
    assert chain["0104_max_catalog_delivery"] == "0103_max_staff_workspace"
    assert chain["0103_max_staff_workspace"] == "0102_support_service"
    assert chain["0102_support_service"] == "0101_max_analytics_event_types"
    assert chain["0101_max_analytics_event_types"] == "0100_credit_adjustments"
    assert chain["0100_credit_adjustments"] == "0099_pro_payment_check_price"
    assert chain["0099_pro_payment_check_price"] == "0098_account_security_offers"
    assert chain["0098_account_security_offers"] == "0097_public_prices"
    assert chain["0097_public_prices"] == "0096_support_tickets"
    assert chain["0096_support_tickets"] == "0095_phone_verification"
    assert chain["0095_phone_verification"] == "0094_email_notifications"
    assert chain["0094_email_notifications"] == "0093_owner_fonts"
    assert chain["0093_owner_fonts"] == "0092_reference_images"
    assert chain["0092_reference_images"] == "0091_generation_credit_units"
    assert chain["0091_generation_credit_units"] == "0090_aitunnel_text_fallback"
    assert chain["0090_aitunnel_text_fallback"] == "0089_shared_max_bots"
    assert chain["0089_shared_max_bots"] == _RECOVERY_REVISION
    assert chain[_RECOVERY_REVISION] == "0087_generation_responses"
    assert chain["0087_generation_responses"] == "0086_generation_provider_attempts"
    assert chain["0086_generation_provider_attempts"] == "0085_integration_consent"
    assert chain["0085_integration_consent"] == "0084_billing_catalog_v3"
    assert chain["0084_billing_catalog_v3"] == "0083_email_verification_codes"
    assert chain["0083_email_verification_codes"] == "0082_amocrm_oauth_profiles"
    assert chain["0082_amocrm_oauth_profiles"] == "0081_max_bot_binding"
    assert chain["0081_max_bot_binding"] == "0080_provider_ledger"
    assert chain["0080_provider_ledger"] == "0079_provider_calls"
    assert chain["0079_provider_calls"] == "0078_usage_cost_provenance"
    assert chain["0078_usage_cost_provenance"] == "0077_free_owner_allowance"
    assert chain["0077_free_owner_allowance"] == "0076_max_analytics"
    assert chain["0076_max_analytics"] == "0075_generation_billing"
    assert chain["0075_generation_billing"] == "0074_usage_settlements"
    assert chain["0074_usage_settlements"] == "0073_generation_deployment_drain"
    assert chain["0073_generation_deployment_drain"] == "0072_moysklad_vendor"
    assert chain["0072_moysklad_vendor"] == "0071_oauth_login"
    assert chain["0071_oauth_login"] == "0070_billing_usage_events"
    assert chain["0070_billing_usage_events"] == "0069_retire_business_profiles"
    assert chain["0069_retire_business_profiles"] == "0068_project_cell_orchestrator"
    assert chain["0068_project_cell_orchestrator"] == "0067_restoration_adaptation_activation"
    assert chain["0067_restoration_adaptation_activation"] == ("0066_restoration_adapting_state")
    assert chain["0066_restoration_adapting_state"] == ("0065_restoration_execution_policy")
    assert chain["0065_restoration_execution_policy"] == "0064_restoration_binding"
    assert chain["0064_restoration_binding"] == "0063_restoration_reconcile"
    assert chain["0063_restoration_reconcile"] == "0062_project_cell_rollout"
    assert chain["0062_project_cell_rollout"] == "0061_code_restorations"
    assert chain["0061_code_restorations"] == "0060_project_versions"
    assert chain["0060_project_versions"] == "0059_project_runtime_ai"
    assert chain["0059_project_runtime_ai"] == "0058_integration_operations"
    assert chain["0058_integration_operations"] == "0057_generation_execution_owner"
    assert chain["0057_generation_execution_owner"] == "0056_project_cell_finalization"
    assert chain["0056_project_cell_finalization"] == "0055_project_cell_capacity_queue"


def test_manual_review_migration_starts_closed(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    db = project_cell_migration_database
    db.upgrade("0122_signup_offers")
    db.fetch("INSERT INTO users (id, email) VALUES (gen_random_uuid(), 'member@example.com')")
    db.upgrade("0123_manual_verification")
    assert db.fetchval("SELECT count(*) FROM users WHERE manual_verified_at IS NOT NULL") == 0
    assert db.fetchval("SELECT count(*) FROM users WHERE email='member@example.com'") == 1


@pytest.mark.parametrize("with_effect", [False, True])
def test_recovery_effect_migration_retains_evidence_on_downgrade(
    project_cell_migration_database: ProjectCellMigrationDatabase,
    with_effect: bool,
) -> None:
    # The fixture owns a disposable database; never downgrade a configured database.
    database = project_cell_migration_database
    parent = "0087_generation_responses"
    database.upgrade(parent)
    relation_query = (
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
    )
    before = {str(row["tablename"]) for row in database.fetch(relation_query)}
    # Pin this round-trip to 0088: its evidence-retention safeguard must remain
    # independently tested as later migrations advance the current schema head.
    database.upgrade(_RECOVERY_REVISION)
    database.upgrade(_RECOVERY_REVISION)
    after = {str(row["tablename"]) for row in database.fetch(relation_query)}
    assert after == before | {"generation_recovery_effects"}
    assert database.fetchval("SELECT version_num FROM alembic_version") == _RECOVERY_REVISION

    if with_effect:
        effect, run, project, user, claim = [str(uuid4()) for _ in range(5)]
        asyncio.run(
            _execute(
                database.dsn,
                "INSERT INTO generation_recovery_effects "
                "(effect_id, run_id, project_id, user_id, claim_token, "
                "logical_step_seq, effect_ordinal, kind, input_digest, attempt_seq) "
                f"VALUES ('{effect}', '{run}', '{project}', '{user}', '{claim}', "
                "0, 0, 'tool', repeat('a',64), 0)",
            )
        )
        with pytest.raises(RuntimeError, match="generation recovery evidence prevents downgrade"):
            command.downgrade(database.config, parent)
        assert database.fetchval("SELECT version_num FROM alembic_version") == _RECOVERY_REVISION
        assert database.fetchval("SELECT count(*) FROM generation_recovery_effects") == 1
        assert (
            database.fetchval("SELECT effect_id::text FROM generation_recovery_effects") == effect
        )
        assert {str(row["tablename"]) for row in database.fetch(relation_query)} == after
    else:
        command.downgrade(database.config, parent)
        assert database.fetchval("SELECT version_num FROM alembic_version") == parent
        assert {str(row["tablename"]) for row in database.fetch(relation_query)} == before


@pytest.mark.parametrize("with_refusal", [False, True])
def test_native_transcript_migration_retains_dispatch_evidence_on_downgrade(
    project_cell_migration_database: ProjectCellMigrationDatabase, with_refusal: bool,
) -> None:
    database = project_cell_migration_database
    parent = "0105_max_nutrition_ai"
    database.upgrade(parent)
    query = (
        "SELECT conname, pg_get_constraintdef(oid) AS check_clause FROM pg_constraint "
        "WHERE conrelid='generation_provider_attempts'::regclass ORDER BY conname"
    )
    before = [dict(row) for row in database.fetch(query)]
    database.upgrade(_CURRENT_HEAD)
    if with_refusal:
        attempt, run, project, user, token = [str(uuid4()) for _ in range(5)]
        asyncio.run(_execute(database.dsn, (
            "INSERT INTO generation_provider_attempts "
            "(attempt_id,run_id,project_id,user_id,dispatch_token,prompt_hash,request_sha256,"
            "phase,terminal_reason) "
            f"VALUES ('{attempt}','{run}','{project}','{user}','{token}',"
            "repeat('a',64),repeat('b',64),'closed','native_transcript_rejected')"
        )))
        with pytest.raises(RuntimeError, match="native_transcript_refusal_evidence_present"):
            command.downgrade(database.config, parent)
        assert database.fetchval("SELECT version_num FROM alembic_version") == _CURRENT_HEAD
        assert (
            database.fetchval("SELECT terminal_reason FROM generation_provider_attempts")
            == "native_transcript_rejected"
        )
    else:
        command.downgrade(database.config, parent)
        assert database.fetchval("SELECT version_num FROM alembic_version") == parent
        assert [dict(row) for row in database.fetch(query)] == before


def test_project_deletion_marker_needs_explicit_intent_and_survives_downgrade_attempt(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    parent = "0113_max_module_projects"
    database.upgrade(parent)
    # Attribution has no project FK. An orphan alone must not authorize cleanup.
    asyncio.run(_execute(database.dsn, f"""
        INSERT INTO generation_provider_attempts
            (attempt_id, run_id, project_id, user_id, dispatch_token, prompt_hash, request_sha256)
        VALUES ('{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}', '{uuid4()}',
                repeat('a', 64), repeat('b', 64))
    """))
    database.upgrade(_CURRENT_HEAD)
    query = "SELECT project_deleted_at FROM generation_provider_attempts"
    assert database.fetchval(query) is None
    command.downgrade(database.config, parent)
    database.upgrade(_CURRENT_HEAD)
    asyncio.run(_execute(
        database.dsn, "UPDATE generation_provider_attempts SET project_deleted_at = now()",
    ))
    marked = database.fetchval(query)
    assert marked is not None
    with pytest.raises(RuntimeError, match="project deletion evidence prevents downgrade"):
        command.downgrade(database.config, parent)
    assert database.fetchval(query) == marked


def test_project_shop_migration_preserves_shared_grants_and_guards_rollback(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    parent = "0120_product_metrics_access"
    owner, project, shared = uuid4(), uuid4(), uuid4()
    database.upgrade(parent)
    asyncio.run(_execute(database.dsn, f"""
        INSERT INTO users(id, email) VALUES ('{owner}', 'project-shop@example.invalid');
        INSERT INTO projects(id, owner_id, name, slug, template)
        VALUES ('{project}', '{owner}', 'Existing app', 'project-shop', 'max_miniapp');
        INSERT INTO app_integrations (id, user_id, created_by_user_id, provider, credentials_enc)
        VALUES ('{shared}', '{owner}', '{owner}', 'yookassa', 'synthetic-shared');
    """))
    database.upgrade("head")
    assert database.fetchval(
        "SELECT credentials_enc FROM app_integrations WHERE scope_project_id IS NULL"
    ) == "synthetic-shared"
    command.downgrade(database.config, parent)
    database.upgrade("head")
    asyncio.run(_execute(database.dsn, f"""
        INSERT INTO app_integrations
            (id, user_id, created_by_user_id, provider, credentials_enc, scope_project_id)
        VALUES ('{uuid4()}', '{owner}', '{owner}', 'yookassa', 'synthetic-private', '{project}');
    """))
    with pytest.raises(DBAPIError, match="Project-specific payment connections still exist"):
        command.downgrade(database.config, parent)
    assert database.fetchval("SELECT count(*) FROM app_integrations") == 2
    asyncio.run(_execute(database.dsn, f"DELETE FROM projects WHERE id = '{project}'"))
    assert database.fetchval("SELECT id FROM app_integrations") == shared


def test_aitunnel_permission_upgrade_preserves_existing_keys(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    database.upgrade("0108_provider_retry_after")
    owner, project = uuid4(), uuid4()
    asyncio.run(_execute(database.dsn, f"""
        INSERT INTO users(id, email) VALUES ('{owner}', 'aitunnel-upgrade@example.invalid');
        INSERT INTO projects(id, owner_id, name, slug, template, runtime_nutrition_ai_key_enc)
        VALUES ('{project}', '{owner}', 'Existing app', 'aitunnel-upgrade',
                'max_miniapp', 'synthetic-ciphertext');
    """))

    database.upgrade("head")

    assert [tuple(row) for row in database.fetch(
        "SELECT runtime_nutrition_ai_key_enc, runtime_aitunnel_ai_enabled FROM projects"
    )] == [("synthetic-ciphertext", False)]


def test_consent_upgrade_preserves_existing_data_without_enabling_projects(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    # This fixture creates and removes its own random database; no production downgrade.
    database = project_cell_migration_database
    database.upgrade("0084_billing_catalog_v3")
    owner, project, account, subscription = [str(uuid4()) for _ in range(4)]
    asyncio.run(
        _execute(
            database.dsn,
            f"""
        INSERT INTO users(id, email, password_hash)
        VALUES ('{owner}', 'consent-upgrade@example.invalid', 'synthetic');
        INSERT INTO projects(id, owner_id, name, slug, template)
        VALUES ('{project}', '{owner}', 'Existing project', 'consent-upgrade', 'max_miniapp');
        INSERT INTO billing_accounts(id, scope, personal_user_id)
        VALUES ('{account}', 'personal', '{owner}');
        INSERT INTO subscriptions(id, user_id, billing_account_id, plan_id, status)
        VALUES ('{subscription}', '{owner}', '{account}',
                '00000000-0000-4000-8000-000000000002', 'active');
        INSERT INTO payments(id, user_id, billing_account_id, subscription_id, purpose,
                             idempotency_key, package_code, amount_rub, credit_rub, status)
        VALUES (uuid_generate_v4(), '{owner}', '{account}', '{subscription}',
                'subscription_initial', 'synthetic-consent-upgrade',
                'subscription:pro:v1', 1490, 500, 'succeeded');
    """,
        )
    )
    preserved_tables = (
        "users",
        "projects",
        "billing_accounts",
        "billing_plans",
        "subscriptions",
        "payments",
    )
    before = {
        table: database.fetchval(f"SELECT jsonb_agg(to_jsonb(t) ORDER BY id) FROM {table} t")
        for table in preserved_tables
    }

    database.upgrade("0085_integration_consent")

    assert (
        database.fetchval("SELECT version_num FROM alembic_version") == "0085_integration_consent"
    )
    for table, snapshot in before.items():
        assert (
            database.fetchval(f"SELECT jsonb_agg(to_jsonb(t) ORDER BY id) FROM {table} t")
            == snapshot
        )
    tables = [f"integration_consent_{suffix}" for suffix in ("policies", "states", "events")]
    constraints = database.fetch("""
        SELECT conrelid::regclass::text AS table_name, contype::text AS contype, convalidated,
               pg_get_constraintdef(oid) AS definition
        FROM pg_constraint
        WHERE conrelid IN ('integration_consent_policies'::regclass,
                          'integration_consent_states'::regclass,
                          'integration_consent_events'::regclass)
    """)
    assert all(row["convalidated"] for row in constraints)
    for table, primary_key in zip(
        tables,
        (
            "PRIMARY KEY (project_id)",
            "PRIMARY KEY (project_id, max_user_id)",
            "PRIMARY KEY (project_id, max_user_id, event_id)",
        ),
        strict=True,
    ):
        actual = {
            (row["contype"], _normalized_catalog_sql(row["definition"]))
            for row in constraints
            if row["table_name"] == table
        }
        expected = {
            ("p", primary_key),
            ("f", "FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE"),
        }
        if table != "integration_consent_policies":
            expected.add(("c", "CHECK ((revision > 0))"))
        assert actual == expected
        assert database.fetchval(f"SELECT count(*) FROM {table}") == 0
    assert (
        database.fetchval("""
        SELECT column_default FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'integration_consent_policies'
          AND column_name = 'enabled'
    """)
        == "false"
    )
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        asyncio.run(
            _execute(
                database.dsn,
                f"""
            INSERT INTO integration_consent_policies(project_id, policy_version, policy_hash)
            VALUES ('{uuid4()}', 'synthetic', repeat('a', 64))
        """,
            )
        )
    for table in tables[1:]:
        event_columns = ", event_id, request_digest" if table.endswith("events") else ""
        event_values = ", uuid_generate_v4(), repeat('b', 64)" if table.endswith("events") else ""
        with pytest.raises(asyncpg.CheckViolationError):
            asyncio.run(
                _execute(
                    database.dsn,
                    f"""
                INSERT INTO {table}(project_id, max_user_id, granted, policy_version,
                                    policy_hash, revision{event_columns})
                VALUES ('{project}', '10001', false, 'synthetic', repeat('a', 64),
                        0{event_values})
            """,
                )
            )


def test_email_code_upgrade_preserves_existing_verification_links(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    database.upgrade("0082_amocrm_oauth_profiles")
    asyncio.run(
        _execute(
            database.dsn,
            """
        INSERT INTO users(id, email, password_hash)
        VALUES ('00000000-0000-4000-8000-000000000001', 'legacy@example.invalid', 'synthetic');
        INSERT INTO auth_tokens(id, user_id, purpose, token_hash, expires_at, used_at)
        VALUES
          ('00000000-0000-4000-8000-000000000002',
           '00000000-0000-4000-8000-000000000001', 'verify_email', repeat('a',64),
           '2030-01-01T00:00:00Z', NULL),
          ('00000000-0000-4000-8000-000000000003',
           '00000000-0000-4000-8000-000000000001', 'verify_email', repeat('b',64),
           '2030-01-02T00:00:00Z', '2026-01-01T00:00:00Z');
    """,
        )
    )
    before = [
        tuple(row)
        for row in database.fetch(
            "SELECT id, user_id, purpose, token_hash, expires_at, used_at "
            "FROM auth_tokens ORDER BY id"
        )
    ]

    database.upgrade("head")

    assert database.fetchval("SELECT version_num FROM alembic_version") == _CURRENT_HEAD
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT id, user_id, purpose, token_hash, expires_at, used_at "
            "FROM auth_tokens ORDER BY id"
        )
    ] == before
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT code_hash, code_expires_at, code_attempts FROM auth_tokens ORDER BY id"
        )
    ] == [(None, None, 0), (None, None, 0)]
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT conname, convalidated FROM pg_constraint "
            "WHERE conrelid = 'auth_tokens'::regclass AND conname = 'ck_auth_tokens_code_attempts'"
        )
    ] == [("ck_auth_tokens_code_attempts", True)]
    with pytest.raises(asyncpg.CheckViolationError):
        asyncio.run(_execute(database.dsn, "UPDATE auth_tokens SET code_attempts = 6"))
    assert database.fetchval("SELECT max(code_attempts) FROM auth_tokens") == 0


def test_restoration_adaptation_migrations_roundtrip(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    database.upgrade("0065_restoration_execution_policy")
    database.upgrade("head")
    assert database.fetchval("SELECT version_num FROM alembic_version") == _CURRENT_HEAD
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT data_type, is_nullable FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'usage' "
            "AND column_name = 'cost_provenance'"
        )
    ] == [("jsonb", "YES")]
    assert (
        database.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'restorations' AND column_name = 'activation_request'"
        )
        == 1
    )
    # 0076: durable privacy-safe receipts retain exact replay identity.
    assert database.fetchval("SELECT to_regclass('max_analytics_events')") is not None
    assert {
        _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'max_analytics_events'::regclass AND contype = 'u'"
        )
    } == {"UNIQUE (project_id, actor_key, event_id)"}
    # 0074: exact owner/provider identity and financial references survive replay.
    assert database.fetchval("SELECT to_regclass('usage_settlements')") is not None
    assert {
        _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'usage_settlements'::regclass AND contype = 'u'"
        )
    } == {
        "UNIQUE (user_id, provider_scope, provider_request_id)",
        "UNIQUE (usage_id)",
        "UNIQUE (wallet_charge_id)",
    }
    assert {
        _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'usage_settlements'::regclass AND contype = 'c'"
        )
    } == {
        "CHECK ((status = ANY (ARRAY['settled', 'free', 'unpaid', 'deferred'])))",
        "CHECK (((status = 'settled') = (wallet_charge_id IS NOT NULL)))",
    }
    assert {
        _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            "SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint "
            "WHERE conrelid = 'usage_settlements'::regclass AND contype = 'f'"
        )
    } == {
        "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE RESTRICT",
        "FOREIGN KEY (billing_account_id) REFERENCES billing_accounts(id) ON DELETE RESTRICT",
        "FOREIGN KEY (usage_id) REFERENCES usage(id) ON DELETE RESTRICT",
        "FOREIGN KEY (wallet_charge_id) REFERENCES wallet_charges(id) ON DELETE RESTRICT",
    }
    # 0070/0084/0091: historical Free terms remain; only Free v4 is active
    assert database.fetchval("SELECT to_regclass('billing_usage_events')") is not None
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT version, is_active FROM billing_plans WHERE code = 'free' ORDER BY version"
        )
    ] == [(1, False), (2, False), (3, False), (4, True)]
    assert (
        database.fetchval(
            "SELECT entitlements->'max_projects' FROM billing_plans "
            "WHERE code = 'free' AND version = 2"
        )
        == "null"
    )
    # 0071: provider identities (id + email only) and the server-side handshake
    assert database.fetchval("SELECT to_regclass('user_identities')") is not None
    assert database.fetchval("SELECT to_regclass('oauth_login_states')") is not None
    assert database.fetchval("SELECT to_regclass('moysklad_installations')") is not None
    assert database.fetchval("SELECT to_regclass('moysklad_vendor_receipts')") is not None
    assert {
        str(row["column_name"])
        for row in database.fetch(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'user_identities'"
        )
    } == {"id", "user_id", "provider", "provider_user_id", "email", "created_at"}
    assert (
        database.fetchval(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conname = 'uq_user_identities_provider_subject'"
        )
        == "UNIQUE (provider, provider_user_id)"
    )
    assert (
        database.fetchval(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid = 'user_identities'::regclass AND contype = 'f'"
        )
        == "FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE"
    )
    # 0069: business identity tables are gone; integrations hang off the user
    assert database.fetchval("SELECT to_regclass('business_profiles')") is None
    assert (
        database.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'app_integrations' AND column_name = 'user_id'"
        )
        == 1
    )
    # 0068: every existing cell is bound to the first host by default
    assert (
        database.fetchval(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'project_cell_workspaces' AND column_name = 'orchestrator'"
        )
        == "'core'::text"
    )
    command.downgrade(database.config, "0073_generation_deployment_drain")
    assert database.fetchval("SELECT version_num FROM alembic_version") == (
        "0073_generation_deployment_drain"
    )
    assert database.fetchval("SELECT to_regclass('usage_settlements')") is None
    assert database.fetchval("SELECT to_regclass('deployment_drains')") is not None
    command.downgrade(database.config, "0065_restoration_execution_policy")
    assert database.fetchval("SELECT version_num FROM alembic_version") == (
        "0065_restoration_execution_policy"
    )
    assert (
        database.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'restorations' AND column_name = 'activation_request'"
        )
        == 0
    )
    assert (
        database.fetchval(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'project_cell_workspaces' AND column_name = 'orchestrator'"
        )
        == 0
    )
    assert database.fetchval("SELECT to_regclass('business_profiles')") is not None
    # 0070 downgrade: Free v1 is active again and v2 is gone with its journal
    assert database.fetchval("SELECT to_regclass('billing_usage_events')") is None
    assert [
        tuple(row)
        for row in database.fetch(
            "SELECT version, is_active FROM billing_plans WHERE code = 'free' ORDER BY version"
        )
    ] == [(1, True)]
    assert database.fetchval("SELECT to_regclass('user_identities')") is None
    assert database.fetchval("SELECT to_regclass('oauth_login_states')") is None
    assert database.fetchval("SELECT to_regclass('moysklad_installations')") is None
    assert database.fetchval("SELECT to_regclass('moysklad_vendor_receipts')") is None
    database.upgrade("head")
    assert database.fetchval("SELECT version_num FROM alembic_version") == _CURRENT_HEAD
    assert database.fetchval("SELECT to_regclass('usage_settlements')") is not None


def test_project_cell_candidates_migration_upgrade_and_rollback(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    database.upgrade("0054_project_cell_candidates")
    assert database.fetchval("SELECT version_num FROM alembic_version") == (
        "0054_project_cell_candidates"
    )
    checks = [
        str(row["definition"])
        for row in database.fetch("""
        SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint
        WHERE conrelid = 'project_cell_candidates'::regclass AND contype = 'c'
    """)
    ]
    assert len(checks) == 8
    for prefix in ("database-backup", "build", "verification"):
        assert any(f"{prefix}/sha256/[0-9a-f]{{64}}" in check for check in checks)
    assert (
        database.fetchval("""
        SELECT count(*) FROM pg_constraint
        WHERE conrelid = 'project_cell_candidates'::regclass AND contype = 'u'
    """)
        == 0
    )  # Retrying the same source after rejection/cancellation is allowed.
    assert (
        database.fetchval("""
        SELECT count(*) FROM pg_indexes
        WHERE tablename = 'project_cell_candidates'
          AND indexname = 'uq_project_cell_candidates_one_accepted'
          AND indexdef LIKE '%UNIQUE%WHERE%accepted%'
    """)
        == 1
    )
    command.downgrade(database.config, "0053_project_cell_operation_fencing")
    assert database.fetchval("SELECT to_regclass('project_cell_candidates')") is None
    assert database.fetchval("SELECT to_regclass('project_cell_workspaces')") is not None


def test_project_cell_migrated_schema_matches_durable_contract(
    project_cell_migration_database: ProjectCellMigrationDatabase,
) -> None:
    database = project_cell_migration_database
    database.upgrade("0053_project_cell_operation_fencing")

    assert database.fetchval("SELECT version_num FROM alembic_version") == (
        "0053_project_cell_operation_fencing"
    )

    checks = {
        str(row["conname"]): _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            """
            SELECT conname, pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE conrelid IN (
                'project_cell_workspaces'::regclass,
                'project_cell_operations'::regclass
            ) AND contype = 'c'
            ORDER BY conname
            """
        )
    }
    assert checks == {
        "ck_project_cell_operations_kind_allowed": (
            "CHECK ((kind = ANY (ARRAY['ensure', 'wake', 'pause', 'stop', 'destroy', "
            "'status', 'restore', 'reconcile'])))"
        ),
        "ck_project_cell_operations_status_allowed": (
            "CHECK ((status = ANY (ARRAY['pending', 'running', 'completed', 'failed', "
            "'cancelled', 'indeterminate'])))"
        ),
        "ck_project_cell_workspaces_state_allowed": (
            "CHECK ((state = ANY (ARRAY['provisioning', 'ready', 'stopped', 'failed', "
            "'deleting', 'deleted'])))"
        ),
    }

    uniques = {
        str(row["conname"]): _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            """
            SELECT conname, pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE conrelid IN (
                'project_cell_workspaces'::regclass,
                'project_cell_operations'::regclass
            ) AND contype = 'u'
            ORDER BY conname
            """
        )
    }
    assert uniques == {
        "uq_project_cell_operations_workspace_id_idempotency_key": (
            "UNIQUE (workspace_id, idempotency_key)"
        ),
        "uq_project_cell_workspaces_project_id": "UNIQUE (project_id)",
    }

    foreign_keys = {
        str(row["conname"]): _normalized_catalog_sql(str(row["definition"]))
        for row in database.fetch(
            """
            SELECT conname, pg_get_constraintdef(oid) AS definition
            FROM pg_constraint
            WHERE conrelid IN (
                'project_cell_workspaces'::regclass,
                'project_cell_operations'::regclass
            ) AND contype = 'f'
            ORDER BY conname
            """
        )
    }
    assert foreign_keys == {
        "fk_project_cell_operations_generation_run_id_generation_runs": (
            "FOREIGN KEY (generation_run_id) REFERENCES generation_runs(id) ON DELETE SET NULL"
        ),
        "fk_project_cell_operations_workspace_id_project_cell_workspaces": (
            "FOREIGN KEY (workspace_id) REFERENCES project_cell_workspaces(id) ON DELETE CASCADE"
        ),
        "fk_project_cell_workspaces_generation_run_id_generation_runs": (
            "FOREIGN KEY (generation_run_id) REFERENCES generation_runs(id) ON DELETE SET NULL"
        ),
        "fk_project_cell_workspaces_owner_id_users": (
            "FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE"
        ),
        "fk_project_cell_workspaces_project_id_projects": (
            "FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE"
        ),
    }

    indexes = database.fetch(
        """
        SELECT index_definition.indexdef,
               index_data.indisunique AS is_unique,
               pg_get_expr(index_data.indpred, index_data.indrelid) AS predicate
        FROM pg_indexes AS index_definition
        JOIN pg_class AS index_class ON index_class.relname = index_definition.indexname
        JOIN pg_index AS index_data ON index_data.indexrelid = index_class.oid
        WHERE index_definition.schemaname = 'public'
          AND index_definition.indexname =
              'uq_project_cell_operations_one_active_per_workspace'
        """
    )
    assert len(indexes) == 1
    active_index = indexes[0]
    assert active_index["is_unique"] is True
    assert "USING btree (workspace_id)" in str(active_index["indexdef"])
    assert _normalized_catalog_sql(str(active_index["predicate"])) == (
        "(status = ANY (ARRAY['pending', 'running']))"
    )

    server_defaults = {
        (str(row["table_name"]), str(row["column_name"])): (
            None
            if row["column_default"] is None
            else _normalized_catalog_sql(str(row["column_default"]))
        )
        for row in database.fetch(
            """
            SELECT table_name, column_name, column_default
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND (table_name, column_name) IN (
                  ('project_cell_workspaces', 'provider_metadata'),
                  ('project_cell_workspaces', 'fencing_epoch'),
                  ('project_cell_workspaces', 'version'),
                  ('project_cell_operations', 'request_payload'),
                  ('project_cell_operations', 'status'),
                  ('project_cell_operations', 'fencing_epoch')
              )
            ORDER BY table_name, column_name
            """
        )
    }
    assert server_defaults == {
        ("project_cell_operations", "request_payload"): "'{}'::jsonb",
        ("project_cell_operations", "fencing_epoch"): None,
        ("project_cell_operations", "status"): "'pending'",
        ("project_cell_workspaces", "fencing_epoch"): "0",
        ("project_cell_workspaces", "provider_metadata"): "'{}'::jsonb",
        ("project_cell_workspaces", "version"): "1",
    }

    columns = {
        (str(row["table_name"]), str(row["column_name"])): (
            str(row["is_nullable"]),
            _normalized_catalog_sql(str(row["data_type"])),
        )
        for row in database.fetch(
            """
            SELECT table_name, column_name, is_nullable, data_type
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND (table_name, column_name) IN (
                  ('project_cell_operations', 'fencing_epoch'),
                  ('project_cell_workspaces', 'fencing_epoch')
              )
            ORDER BY table_name, column_name
            """
        )
    }
    assert columns == {
        ("project_cell_operations", "fencing_epoch"): ("YES", "integer"),
        ("project_cell_workspaces", "fencing_epoch"): ("NO", "integer"),
    }


def test_exactly_one_root() -> None:
    chain = _chain()
    roots = [rev for rev, down in chain.items() if down is None]
    assert len(roots) == 1, f"expected exactly one root, found {sorted(roots)}"


def test_chain_is_fully_connected() -> None:
    # Walk from the head down; every node must be reachable (no dangling parent
    # pointing at a revision that doesn't exist).
    chain = _chain()
    downs = {d for d in chain.values() if d is not None}
    head = next(rev for rev in chain if rev not in downs)
    seen: set[str] = set()
    node: str | None = head
    while node is not None:
        assert node in chain, f"down_revision points at unknown revision {node!r}"
        assert node not in seen, "cycle detected in migration chain"
        seen.add(node)
        node = chain[node]
    assert len(seen) == len(chain), f"unreachable migrations: {sorted(set(chain) - seen)}"


def test_project_versions_migration_backfills_only_user_history(project_cell_migration_database):
    database = project_cell_migration_database
    database.upgrade("0059_project_runtime_ai")
    owner, project, technical, legacy, message, assistant, run = [str(uuid4()) for _ in range(7)]
    sql = f"""
      INSERT INTO users(id,email) VALUES ('{owner}','version-migration@example.test');
      INSERT INTO projects(id,owner_id,name,slug,template)
        VALUES ('{project}','{owner}','History','history','max_miniapp');
      INSERT INTO snapshots(id,project_id,commit_sha,prompt_text,is_rollback_target,created_at)
        VALUES ('{technical}','{project}','{"a" * 40}',NULL,false,'2025-01-01'),
               ('{legacy}','{project}','{"b" * 40}','Legacy prompt',false,'2025-01-02');
      INSERT INTO messages(id,project_id,role,content)
        VALUES ('{message}','{project}','user','Failed prompt'),
               ('{assistant}','{project}','assistant','');
      INSERT INTO generation_runs(id,project_id,user_id,user_message_id,assistant_message_id,
           idempotency_key,prompt_hash,status,created_at)
        VALUES ('{run}','{project}','{owner}','{message}','{assistant}',
                'migration','hash','failed','2025-01-03');
      UPDATE generation_runs
        SET agent_state = '{{"dispatch":{{"current_snapshot_id":"{technical}"}}}}'::jsonb
      WHERE id = '{run}';
    """
    asyncio.run(_execute(database.dsn, sql))
    database.upgrade("head")
    assert (
        str(
            database.fetchval(
                f"SELECT base_snapshot_id FROM project_versions WHERE generation_run_id='{run}'"
            )
        )
        == technical
    )
    rows = database.fetch("SELECT number,prompt_text,status FROM project_versions ORDER BY number")
    assert [(r["number"], r["prompt_text"], r["status"]) for r in rows] == [
        (1, "Legacy prompt", "ready"),
        (2, "Failed prompt", "failed"),
    ]
    assert database.fetchval("SELECT count(*) FROM snapshots WHERE preview_status='missing'") == 2
    database.upgrade("head")
    assert database.fetchval("SELECT count(*) FROM project_versions") == 2
