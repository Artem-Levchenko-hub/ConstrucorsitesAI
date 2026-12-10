"""Published module additions preserve orders and bookings in a disposable PostgreSQL."""

import asyncio
import json
import os
from pathlib import Path

import asyncpg
import pytest

from yleum_orchestrator.services.project_migrations import migration_sql
from yleum_orchestrator.services.publication_migration_io import (
    _ledger,
    _pending_files,
    _record_module_migrations,
    _transition_sql,
)
from yleum_orchestrator.services.publication_migration_pg import (
    MigrationIOError,
    read_catalog,
    row_proofs,
)
from yleum_orchestrator.services.publication_module_migrations import (
    _PACKAGES,
    plan_module_publication,
)
from yleum_orchestrator.services.restoration_catalog import CATALOG_SQL, describe_catalog

from .test_publication_additive_resolver import binding
from .test_publication_additive_resolver_postgres import owned_additive_database

TEMPLATES = (
    Path(__file__).resolve().parents[2] / "api/src/yleum_api/templates/max-modular/v1"
)


def package_files():
    return {
        f"drizzle/{path.name}": path.read_text(encoding="utf-8")
        for path in sorted(TEMPLATES.rglob("*.sql"), key=lambda path: path.name)
    }


def test_module_migration_allowlist_matches_the_package_files():
    from hashlib import sha256

    files = package_files()
    files.pop("drizzle/0100_module_team.sql")  # Always in the initial installation.
    assert {path: sha256(sql.encode()).hexdigest() for path, sql in files.items()} == {
        path: checksum for path, (checksum, _) in _PACKAGES.items()
    }


class Session:
    def __init__(self, connection):
        self.connection = connection
        self.loop = asyncio.get_running_loop()

    def run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(10)

    def json(self, sql):
        value = self.run(self.connection.fetchval(sql))
        return json.loads(value) if isinstance(value, str) else value

    def sql(self, sql):
        if sql.startswith("SELECT encode("):
            rows = self.run(self.connection.fetch(sql))
            return b"".join((str(row[0]) + "\n").encode() for row in rows)
        self.run(self.connection.execute(sql))
        return b""


async def install(connection, files):
    await connection.execute("""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='omnia_project_owner') THEN
            CREATE ROLE omnia_project_owner NOLOGIN;
            CREATE ROLE omnia_project_runtime NOLOGIN;
          END IF;
        END $$;
        ALTER SCHEMA public OWNER TO omnia_project_owner;
        GRANT USAGE ON SCHEMA public TO omnia_project_runtime;
        ALTER DEFAULT PRIVILEGES FOR ROLE omnia_project_owner IN SCHEMA public
          GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO omnia_project_runtime;
        SET ROLE omnia_project_owner;
    """)
    await connection.execute(migration_sql(
        files, verify_only=False, database_identity="a" * 64,
    ))
    await connection.execute("RESET ROLE")


@pytest.mark.skipif(
    os.environ.get("QA_ADDITIVE_POSTGRES_ADMIN_URL") is None,
    reason="requires explicit disposable loopback PostgreSQL",
)
async def test_module_upgrade_keeps_live_rows_and_records_pending_files_once():
    admin = os.environ["QA_ADDITIVE_POSTGRES_ADMIN_URL"]
    files = package_files()
    upgrade_paths = {
        "drizzle/0150_module_payments.sql", "drizzle/0151_module_online_payments.sql",
        "drizzle/0160_module_cafe_details.sql",
        "drizzle/0161_module_booking_guests.sql",
        "drizzle/0162_module_pickup_notes.sql",
        "drizzle/0163_module_cafe_profile.sql",
        "drizzle/0164_module_stock_access.sql",
        "drizzle/0165_module_forms.sql",
        "drizzle/0166_module_ai_tasks.sql",
        "drizzle/0167_module_resources.sql",
        "drizzle/0168_module_reminders.sql",
        "drizzle/0169_module_catalog_kind.sql",
        "drizzle/0170_module_team_profiles.sql",
        "drizzle/0171_module_booking_closures.sql",
        "drizzle/0172_module_booking_waitlist.sql",
        "drizzle/0173_module_booking_offers.sql",
        "drizzle/0174_module_booking_absences.sql",
        "drizzle/0176_module_pickup_windows.sql",
        "drizzle/0177_module_order_fulfillment.sql",
        "drizzle/0178_module_order_substitutions.sql",
        "drizzle/0179_module_pickup_policy.sql",
        "drizzle/0180_module_catalog_display.sql",
        "drizzle/0181_module_catalog_extras.sql",
        "drizzle/0183_module_team_invites.sql",
        "drizzle/0184_module_team_log.sql",
        "drizzle/0185_module_staff_limits.sql",
        "drizzle/0186_module_refunds.sql",
        "drizzle/0187_module_resource_terms.sql",
        "drizzle/0188_module_resource_handover.sql",
        "drizzle/0189_module_resource_extensions.sql",
        "drizzle/0190_module_form_policy.sql",
        "drizzle/0191_module_form_drafts.sql",
        "drizzle/0192_module_form_receipts.sql",
        "drizzle/0193_module_request_events.sql",
        "drizzle/0194_module_chat_policy.sql",
        "drizzle/0195_module_chat_turns.sql",
        "drizzle/0196_module_chat_usage.sql",
        "drizzle/0197_module_task_versions.sql",
        "drizzle/0198_module_status_consent.sql",
        "drizzle/0199_module_status_events.sql",
        "drizzle/0200_module_delivery_errors.sql",
        "drizzle/0201_module_customer_notes.sql",
        "drizzle/0202_module_admin_links.sql",
        "drizzle/0203_module_admin_revocations.sql",
    }
    initial = {path: sql for path, sql in files.items() if path not in upgrade_paths}
    async with (
        owned_additive_database(admin) as live_url,
        owned_additive_database(admin) as draft_url,
    ):
        live, draft = await asyncpg.connect(live_url), await asyncpg.connect(draft_url)
        try:
            await install(live, initial)
            await install(draft, files)
            # The same package must pass draft restoration before publication.
            for search_path in ("pg_catalog", "pg_catalog, public"):
                await draft.execute(f"SET search_path = {search_path}")
                contract, blockers, unsupported = describe_catalog(
                    json.loads(await draft.fetchval(CATALOG_SQL)),
                )
                assert not blockers and not unsupported
                links = next(t for t in contract.tables if t.name == "module_admin_links")
                assert set(links.observed_guard_digests) == {
                    "module_admin_link_pending_actor", "module_admin_link_expiry",
                }
                resources = next(
                    t for t in contract.tables if t.name == "module_resource_reservations"
                )
                assert set(resources.observed_guard_digests) == {
                    "module_resource_reservations_availability_idx",
                    "module_resource_reservations_return_date_idx",
                }
            await draft.execute("RESET search_path")
            await live.execute("""
                INSERT INTO module_orders (customer_id, checkout_id, total_minor)
                  VALUES ('customer', gen_random_uuid(), 22000);
                WITH reserved AS (
                  INSERT INTO module_booking_slots
                    (service,staff_id,starts_at,ends_at,time_zone,price_minor)
                  VALUES ('Table', 'staff', now(), now()+interval '1 hour', 'UTC', 0)
                  RETURNING id
                )
                INSERT INTO module_bookings (slot_id,customer_id)
                  SELECT id, 'customer' FROM reserved;
            """)
            # Match both catalog connections used by publication migration.
            await live.execute("SET search_path = pg_catalog")
            await draft.execute("SET search_path = pg_catalog")
            published, proposed = Session(live), Session(draft)
            old = await asyncio.to_thread(read_catalog, published)
            target = await asyncio.to_thread(read_catalog, proposed)
            digest = await asyncio.to_thread(row_proofs, published, old)
            applied = await asyncio.to_thread(_ledger, published)
            pending = _pending_files(files, applied)
            plan = plan_module_publication(binding(), pending, old, target)
            assert set(pending) == upgrade_paths
            assert plan.new_tables == (
                "module_admin_links",
                "module_admin_revocations",
                "module_ai_task_runs",
                "module_ai_task_settings",
                "module_booking_absences",
                "module_booking_capacity",
                "module_booking_closures",
                "module_booking_offers",
                "module_booking_parties",
                "module_booking_waitlist",
                "module_cafe_profile",
                "module_catalog_details",
                "module_catalog_display",
                "module_catalog_extras",
                "module_catalog_kind",
                "module_chat_policy",
                "module_chat_turns",
                "module_chat_usage",
                "module_customer_notes",
                "module_delivery_errors",
                "module_form_drafts",
                "module_form_policy",
                "module_form_receipts",
                "module_form_requests",
                "module_form_submissions",
                "module_forms",
                "module_online_payments",
                "module_order_fulfillment",
                "module_order_substitutions",
                "module_payments",
                "module_pickup_notes",
                "module_pickup_policy",
                "module_pickup_windows",
                "module_refunds",
                "module_reminder_dispatches",
                "module_reminder_preferences",
                "module_reminder_settings",
                "module_request_events",
                "module_resource_extensions",
                "module_resource_handover",
                "module_resource_reservations",
                "module_resource_terms",
                "module_resources",
                "module_staff_limits",
                "module_status_consent",
                "module_status_events",
                "module_stock_access",
                "module_task_versions",
                "module_team_invites",
                "module_team_log",
                "module_team_profiles",
            )
            assert digest["module_orders"]["count"] == digest["module_bookings"]["count"] == 1
            edited_files = {path: sql + "\n" for path, sql in pending.items()}
            with pytest.raises(ValueError, match="package_unverified"):
                plan_module_publication(plan.binding, edited_files, old, target)
            with pytest.raises(ValueError, match="catalog_changed"):
                plan_module_publication(
                    plan.binding, pending, old, target[1:],
                )

            # Backup restoration strips per-schema default ACLs. The transition
            # must still grant the runtime exactly the new module's tables.
            await live.execute("""
                ALTER DEFAULT PRIVILEGES FOR ROLE omnia_project_owner IN SCHEMA public
                  REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM omnia_project_runtime;
            """)
            statements = tuple(pending[path] for path, _ in plan.migrations)
            await live.execute("BEGIN")
            await live.execute(_transition_sql(statements, plan))
            await live.execute("REVOKE INSERT ON public.module_payments FROM omnia_project_runtime")
            with pytest.raises(MigrationIOError, match="runtime_grants_unconfirmed"):
                await asyncio.to_thread(_record_module_migrations, published, plan, applied)
            await live.execute("ROLLBACK")
            assert await asyncio.to_thread(read_catalog, published) == old
            assert await asyncio.to_thread(_ledger, published) == applied

            await live.execute("BEGIN")
            await live.execute(_transition_sql(statements, plan))
            assert await asyncio.to_thread(read_catalog, published) == target
            assert await asyncio.to_thread(row_proofs, published, old) == digest
            for table in plan.new_tables:
                # Restoration applies these same SQL files before copying the earlier business data.
                assert await live.fetchval(
                    f'SELECT EXISTS(SELECT 1 FROM public."{table}")'
                ) is False
            await asyncio.to_thread(_record_module_migrations, published, plan, applied)
            await live.execute("COMMIT")
            assert await asyncio.to_thread(_ledger, published) == applied | dict(plan.migrations)
            # Normal startup verifies the journal and skips the already applied CREATEs.
            await live.execute("SET ROLE omnia_project_owner")
            await live.execute(migration_sql(files, verify_only=False, database_identity="a" * 64))
            await live.execute("RESET ROLE")
            final = await asyncio.to_thread(row_proofs, published, old)
            assert {k: v for k, v in final.items() if k != "__omnia_project_migrations"} == {
                k: v for k, v in digest.items() if k != "__omnia_project_migrations"
            }
        finally:
            await live.close()
            await draft.close()
