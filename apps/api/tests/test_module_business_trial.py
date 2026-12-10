import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from tests.account_fixture import register_verified_account
from yleum_api.core.errors import ApiError
from yleum_api.models.billing import FREE_PLAN_ID, PRO_PLAN_V1_ID, Subscription
from yleum_api.models.module_trial import PriorModulePublication
from yleum_api.models.project import Project
from yleum_api.models.user import User
from yleum_api.services import cell_publication
from yleum_api.services.module_business_trial import admit_trial_unit, used_trial_units

pytestmark = pytest.mark.asyncio


def receipt(key: str) -> str:
    return sha256(key.encode()).hexdigest()


async def setup_owner(client, db):
    email = "module-trial@example.com"
    await register_verified_account(client, email)
    owner = await db.scalar(select(User.id).where(User.email == email))
    projects = [
        Project(owner_id=owner, name=n, slug=n, source="modules", template="max_miniapp")
        for n in ("trial-cafe", "trial-salon")
    ]
    db.add_all(projects)
    await db.commit()
    return owner, [p.id for p in projects]


async def test_ten_across_projects_concurrency_restore_and_delete(client, db_session):
    owner, (cafe, salon) = await setup_owner(client, db_session)
    keys = [receipt(str(i)) for i in range(9)]
    for i, key in enumerate(keys):
        assert await admit_trial_unit(db_session, (cafe, salon)[i % 2], key, uuid4())
    await db_session.commit()
    factory = async_sessionmaker(db_session.bind, expire_on_commit=False)

    async def accept(project):
        async with factory() as conn:
            try:
                await admit_trial_unit(conn, project, receipt(str(uuid4())), uuid4())
                await conn.commit()
                return "accepted"
            except ApiError as exc:
                return exc.code

    assert sorted(await asyncio.gather(accept(cafe), accept(salon))) == [
        "accepted",
        "module_trial_exhausted",
    ]
    # Old snapshots cannot reset account usage; a genuine replay is harmless.
    assert await admit_trial_unit(db_session, cafe, keys[0], uuid4())
    await db_session.execute(delete(Project).where(Project.id == salon))
    await db_session.commit()
    assert await accept(cafe) == "module_trial_exhausted"
    assert await used_trial_units(db_session, owner) == 10
    meter = await client.get("/api/billing/business-trial")
    assert meter.json() == {"limit": 10, "used": 10, "remaining": 0}
    assert "no-store" in meter.headers["cache-control"]


async def test_known_rollback_upgrade_and_prior_publication(client, db_session):
    db = db_session
    owner, (app, prior) = await setup_owner(client, db)
    token = uuid4()
    key = receipt("new-order")
    assert await admit_trial_unit(db, app, key, token)
    await db.commit()
    await admit_trial_unit(db, app, key, uuid4(), abandon=True)
    assert await used_trial_units(db, owner) == 1
    await admit_trial_unit(db, app, key, token, abandon=True)
    await db.commit()
    assert await used_trial_units(db, owner) == 0
    assert await admit_trial_unit(db, app, key, token)
    assert await admit_trial_unit(db, app, key, uuid4())
    await admit_trial_unit(db, app, key, token, abandon=True)
    assert await used_trial_units(db, owner) == 1
    sub = await db.scalar(select(Subscription).where(Subscription.user_id == owner))
    now = datetime.now(UTC)
    sub.plan_id, sub.current_period_start, sub.current_period_end = (
        PRO_PLAN_V1_ID,
        now,
        now + timedelta(days=30),
    )
    await db.commit()
    assert not await admit_trial_unit(db, app, receipt("new-paid-booking"), uuid4())
    sub.plan_id, sub.current_period_start, sub.current_period_end = FREE_PLAN_ID, None, None
    db.add(PriorModulePublication(project_id=prior, draft_revision=None))
    await db.commit()
    assert not await admit_trial_unit(db, prior, receipt("old-publication"), uuid4())
    assert await used_trial_units(db, owner) == 1


async def test_old_draft_needs_new_module_runtime_after_restore(monkeypatch):
    db, project = AsyncMock(), uuid4()
    db.get.return_value = PriorModulePublication(project_id=project, draft_revision="old")
    read = MagicMock(return_value={"src/lib/modular/cart/store.ts": "old"})
    monkeypatch.setattr(cell_publication.repo, "read_files", read)
    with pytest.raises(ApiError, match="Обновите сборку"):
        await cell_publication.require_trial_capable_draft(db, project, "snapshot")
    read.return_value.update(
        {
            "src/lib/modular/transaction.ts": "await admitBusinessAction(client)",
            "src/lib/modular/business-trial.ts": "implementation",
            "src/lib/modular/cart/store.ts": "newBusinessAction(",
        }
    )
    await cell_publication.require_trial_capable_draft(db, project, "upgraded")
    db.get.return_value.draft_revision = None
    await cell_publication.require_trial_capable_draft(db, project, "old-live")
    assert read.call_count == 2
