import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from yleum_api.core.config import get_settings
from yleum_api.core.errors import ApiError
from yleum_api.models.generation_billing import GenerationBillingPolicy
from yleum_api.models.generation_credits import GenerationCreditReservation
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.max_booking import MaxBookingAppointment, MaxBookingSolution
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.models.project import Project
from yleum_api.models.usage import Usage
from yleum_api.models.user import User
from yleum_api.routers import max_booking, max_staff, projects
from yleum_api.schemas.max_booking import AddBookingSlot, ChooseBookingSlot, InstallBookingTemplate
from yleum_api.schemas.max_staff import StaffInviteAccept, StaffInviteCreate, StaffResource
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services import max_booking as booking
from yleum_api.services.generation import lifecycle
from yleum_api.services.generation.recovery_acceptance import acceptance_required
from yleum_api.services.generation_runs import load_generation_dispatch
from yleum_api.services.max_booking_identity import INSTALL_MODE, trusted_booking_install


async def test_installation_admits_one_technical_run_and_no_model_budget(test_engine, monkeypatch):
    settings = get_settings()
    for flag in ("use_generation_worker", "use_max_finalization_coordinator"):
        monkeypatch.setattr(settings, flag, True)
    monkeypatch.setattr(settings, "generation_recovery_mode", "on")
    monkeypatch.setattr(max_booking, "require_max_studio_access", AsyncMock())
    monkeypatch.setattr(projects, "require_max_studio_access", AsyncMock())
    check_project_limit = AsyncMock()
    monkeypatch.setattr(projects, "assert_can_create_project", check_project_limit)
    monkeypatch.setattr(projects, "admit_new_project_cell", lambda _user: True)
    init_repo = Mock(return_value="a" * 40)
    monkeypatch.setattr(projects.repo_svc, "init_repo", init_repo)
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as db:
        owner = User(email="booking-owner@example.test")
        db.add(owner)
        await db.commit()
    body = InstallBookingTemplate(name="Студия Линия", time_zone="Asia/Tomsk", request_id=uuid4())

    async def install():
        async with factory() as db:
            return await max_booking.create_booking_project(body, db, owner)

    first, replay = await asyncio.gather(install(), install())
    assert first.id == replay.id
    assert init_repo.call_count == 1
    check_project_limit.assert_awaited_once()
    assert check_project_limit.await_args.args[1] == owner.id
    async with factory() as db:
        run = (await db.scalars(select(GenerationRun))).one()
        assert trusted_booking_install(run) and not acceptance_required(run)
        assert run.execution_backend == "worker" and run.status == "pending"
        dispatch = load_generation_dispatch(run)
        assert dispatch.model_id == INSTALL_MODE and dispatch.is_free
        assert dispatch.current_snapshot_id == first.current_snapshot_id
        assert dispatch.force_model is None
        policy = await db.get(GenerationBillingPolicy, run.id)
        assert policy is not None and policy.is_free
        assert await db.get(GenerationCreditReservation, run.id) is None
        assert await db.scalar(select(func.count()).select_from(Usage)) == 0
        assert (await db.get(MaxBookingSolution, first.id)).time_zone == "Asia/Tomsk"

    from yleum_api.services import max_booking_install

    install_candidate = AsyncMock()
    model = AsyncMock(side_effect=AssertionError("Curated install must not call the model"))
    monkeypatch.setattr(max_booking_install, "install_booking_candidate", install_candidate)
    monkeypatch.setattr(lifecycle, "get_engine", lambda: test_engine)
    monkeypatch.setattr(lifecycle.repo_svc, "read_files", lambda *_args: {})
    monkeypatch.setattr(lifecycle, "run_agent_generation", model)
    monkeypatch.setattr(lifecycle, "cleanup_generation_runtime", AsyncMock())
    await lifecycle._process_prompt(
        run.id,
        first.id,
        owner.id,
        dispatch.user_message_id,
        dispatch.assistant_message_id,
        dispatch.current_snapshot_id,
        dispatch.prompt_text,
        dispatch.model_id,
        is_free=True,
    )
    install_candidate.assert_awaited_once()
    model.assert_not_awaited()


async def test_booking_race_transfer_visibility_and_revoked_staff(test_engine, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_staff_enabled", False)
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    time_zone = "Asia/Tomsk"
    date = (now.astimezone(ZoneInfo(time_zone)).date() + timedelta(days=2)).isoformat()
    async with factory() as db:
        owner, staff, outsider = [
            User(email=f"{name}@example.test", email_verified_at=now)
            for name in ("owner", "staff", "outsider")
        ]
        db.add_all([owner, staff, outsider])
        await db.flush()
        project = Project(
            name="Стрижка", slug="qa-booking", owner_id=owner.id, template="max_miniapp"
        )
        db.add(project)
        await db.flush()
        db.add(
            MaxBookingSolution(
                project_id=project.id,
                owner_id=owner.id,
                request_id=uuid4(),
                version=1,
                time_zone=time_zone,
                initial_name=project.name,
            )
        )
        config = MaxProjectConfigPayload.model_validate(
            {
                "app_name": "Стрижка",
                "summary": "Онлайн-запись",
                "app_type": "booking",
                "content": [{"id": "cut", "title": "Стрижка"}],
            }
        )
        db.add(
            MaxProjectConfig(
                project_id=project.id,
                owner_id=owner.id,
                config=config.model_dump(mode="json"),
                config_version=1,
                managed_kit_version=1,
            )
        )
        await db.commit()

    async with factory() as db:
        offer = StaffInviteCreate(
            email=staff.email, name="Анна", permissions=[StaffResource.bookings]
        )
        invitation = await max_staff.create_invitation(
            project.id, offer, db, owner, booking_only=True
        )
        body = StaffInviteAccept(token=invitation.token)
        with pytest.raises(ApiError, match="Войдите с email"):
            await max_staff.accept_invitation(body, db, outsider, booking_only=True)
        assert (
            await max_staff.accept_invitation(body, db, staff, booking_only=True)
        ).project_id == project.id
        assert (await max_staff.get_team(project.id, db, owner, booking_only=True)).members[
            0
        ].user_id == staff.id
        assert (await max_staff.staff_projects(db, staff, booking_only=True))[0].permissions == [
            StaffResource.bookings
        ]

    async with factory() as db:
        record = await booking.solution(db, project.id, locked=True)
        staff_slot = await booking.add_slot(
            db,
            record,
            owner,
            AddBookingSlot(
                service_id="cut",
                staff_id=staff.id,
                local_start=f"{date}T14:00",
                duration_minutes=45,
            ),
        )
        owner_slot = await booking.add_slot(
            db,
            record,
            owner,
            AddBookingSlot(
                service_id="cut",
                staff_id=owner.id,
                local_start=f"{date}T14:00",
                duration_minutes=45,
            ),
        )
        await db.commit()
    assert staff_slot.starts_at.hour == 7

    async def reserve(actor):
        intent = ChooseBookingSlot(slot_id=staff_slot.id, request_id=uuid4())
        async with factory() as db:
            record = await booking.solution(db, project.id, locked=True)
            try:
                visit = await booking.reserve(db, record, actor, intent)
            except ApiError as exc:
                assert exc.status_code == 409
                return None
            await db.commit()
            return actor, intent, visit

    attempts = await asyncio.gather(reserve("100"), reserve("200"))
    winners = [item for item in attempts if item is not None]
    assert len(winners) == 1
    actor, intent, visit = winners[0]
    other = "200" if actor == "100" else "100"

    async with factory() as db:
        record = await booking.solution(db, project.id, locked=True)
        assert (await booking.reserve(db, record, actor, intent)).id == visit.id
        assert (await booking.customer_agenda(db, record, actor)).appointments == [visit]
        assert (await booking.customer_agenda(db, record, other)).appointments == []
        assert (await booking.desk_agenda(db, record, staff)).appointments == [visit]
        with pytest.raises(ApiError, match="Онлайн-запись не найдена"):
            await booking.desk_agenda(db, record, outsider)
        with pytest.raises(ApiError, match="Запись не найдена"):
            await booking.change_status(db, record, visit.id, "cancelled", actor_id=other)
        with pytest.raises(ApiError, match="Сначала отмените запись клиента"):
            await booking.close_slot(db, record, owner, staff_slot.id)
        move = ChooseBookingSlot(slot_id=owner_slot.id, request_id=uuid4())
        moved = await booking.reserve(db, record, actor, move, replace_id=visit.id)
        assert moved.status == "confirmed" and moved.slot.id == owner_slot.id
        assert (await booking.reserve(db, record, actor, move, replace_id=visit.id)).id == moved.id
        with pytest.raises(ApiError, match="Этот запрос уже использован"):
            await booking.reserve(db, record, actor, move)
        assert (await booking.desk_agenda(db, record, staff)).appointments[0].status == "cancelled"
        with pytest.raises(ApiError, match="Запись не найдена"):
            await booking.change_status(db, record, moved.id, "cancelled", user=staff)
        await db.commit()

    async with factory() as db:
        record = await booking.solution(db, project.id, locked=True)
        assert await db.scalar(select(func.count()).select_from(MaxBookingAppointment)) == 2
        await booking.change_status(db, record, moved.id, "cancelled", actor_id=actor)
        await db.commit()
        await max_staff.revoke_member(project.id, staff.id, db, owner, booking_only=True)
    async with factory() as db:
        record = await booking.solution(db, project.id)
        assert [item.id for item in (await booking.customer_agenda(db, record, actor)).slots] == [
            owner_slot.id
        ]
        assert {
            item.status for item in (await booking.desk_agenda(db, record, owner)).appointments
        } == {"cancelled"}
        with pytest.raises(ApiError, match="Онлайн-запись не найдена"):
            await booking.desk_agenda(db, record, staff)
