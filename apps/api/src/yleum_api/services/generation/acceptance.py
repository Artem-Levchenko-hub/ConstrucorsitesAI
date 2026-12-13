from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal, cast
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from yleum_api.core.config import (
    FREE_GENERATION_LIMIT,
    Settings,
    get_settings,
    model_for_role,
)
from yleum_api.core.errors import ApiError
from yleum_api.core.redis import get_redis
from yleum_api.models.generation_run import GenerationRun
from yleum_api.models.message import Message
from yleum_api.models.project import Project
from yleum_api.models.snapshot import Snapshot
from yleum_api.models.user import User
from yleum_api.models.wallet import Wallet
from yleum_api.schemas.message import (
    PromptRequest,
    PromptResponse,
)
from yleum_api.services.agent_output_budget import KIMI_PILOT_MODEL
from yleum_api.services.billing_accounts import resolve_billing_account
from yleum_api.services.build_spec import spec_from_discovery
from yleum_api.services.discovery import BUILD as DISCOVERY_BUILD
from yleum_api.services.discovery import (
    DiscoveryResult,
    _infer_code_from_text,
    run_discovery,
    wants_build_now,
    zero_question_build,
)
from yleum_api.services.generation.draft_continuation import DraftContinuation
from yleum_api.services.generation.lightweight_turns import _failed_build_explanation
from yleum_api.services.generation.onboarding import (
    _batch_discovery_turn,
    _build_onboarding_survey,
    _compose_build_prompt,
)
from yleum_api.services.generation.publication import ORCHESTRATION_LABEL
from yleum_api.services.generation.source_intent import (
    READONLY_SOURCE_TURN_KEY,
    readonly_source_request,
)
from yleum_api.services.generation.supervisor import (
    _spawn_async_onboarding,
    _spawn_clarify,
    _spawn_process_prompt,
    _spawn_readonly_source_turn,
    _spawn_text_turn,
)
from yleum_api.services.generation_engines import (
    SOL_MODEL,
    GenerationEngine,
    engine_selection,
    selected_engine,
)
from yleum_api.services.generation_runs import (
    GenerationDispatch,
    reserve_generation_run,
    store_generation_dispatch,
)
from yleum_api.services.generation_runs import try_prompt_project_lock as _try_prompt_project_lock
from yleum_api.services.intent_triage import (
    EXPLAIN_FAILED_BUILD,
    ORCHESTRATE,
    decide_failed_build_followup,
    decide_intent,
)
from yleum_api.services.max_owner_question_chat import guard_unaccepted_max_prompt
from yleum_api.services.restoration_adaptation import (
    adaptation_reservation_prompt,
    prepare_adaptation,
)
from yleum_api.services.secret_safety import redact_provider_secrets

RESERVED_BALANCE = Decimal("5.0000")


class PromptAcceptance:
    """One request session, with explicit admission, routing and commit stages."""

    project_id: UUID
    payload: PromptRequest
    session: AsyncSession
    current_user: User
    project: Project
    generation_run: GenerationRun
    credential_redirect: bool
    is_first_build: bool
    explain_failed_build: bool
    failed_build_reply: str | None
    is_free: bool
    selected_dump: list[dict[str, Any]] | None
    settings: Settings
    discovery_result: DiscoveryResult | None
    async_onboarding: bool
    do_clarify: bool
    effective_prompt: str
    discovery_ask: bool
    orchestrate: bool
    force_model: str | None
    routing_model: str
    user_msg: Message
    assistant_msg: Message
    turn_mode: Literal["build", "edit", "clarify"]

    def __init__(
        self,
        *,
        project_id: UUID,
        payload: PromptRequest,
        session: AsyncSession,
        current_user: User,
        project: Project,
    ) -> None:
        self.project_id = project_id
        self.payload = payload
        self.generation_engine: GenerationEngine = payload.generation_engine
        self.session = session
        self.current_user = current_user
        self.project = project
        self.settings = get_settings()
        self.pilot_model: str | None = None
        self.readonly_source = False
        self.readonly_source_sha: str | None = None
        self.draft_continuation: DraftContinuation | None = None

    async def accept(self) -> PromptResponse:
        from yleum_api.services.phone_verification import (
            phone_verification_required,
            require_verified_phone,
        )

        # Admission must precede reservations, credits and any model work. An
        # already accepted worker run continues independently of this UI gate.
        if phone_verification_required(self.current_user):
            require_verified_phone(self.current_user)
        await self.check_engine_access()
        replay = await self.reserve_or_replay()
        if replay is not None:
            return replay
        from yleum_api.services.entitlements import admit_free_chat_message
        from yleum_api.services.generation_credits import uses_unit_billing

        self.unit_billing = await uses_unit_billing(
            self.session, self.current_user.id, run_id=self.generation_run.id
        )
        self.free_chat_limited = (
            False
            if self.unit_billing
            else await admit_free_chat_message(
                self.session, user_id=self.current_user.id, run_id=self.generation_run.id
            )
        )
        self.unit_free_first_build = False
        if self.unit_billing:
            from yleum_api.services.entitlements import load_plan_context
            context = await load_plan_context(self.session, self.current_user.id)
            self.unit_free_first_build = bool(context.plan and context.plan.code == "free")
        await self.prepare_adaptation()
        await self.check_admission()
        if self.draft_continuation and self.draft_continuation.verify_only and (
            self.unit_billing or not self.is_free
        ):
            raise ApiError("unsupported", "Проверка доступна только без списания.", 422)
        if (not self.readonly_source and self.generation_engine != "sol"
                and self.draft_continuation is None):
            await self.prepare_model_pilot()
        from yleum_api.services.generation_billing import admit_policy
        from yleum_api.services.llm_client import set_generation_billing_context

        if self.unit_billing:
            from yleum_api.services.generation_credits import reserve_generation_units

            await reserve_generation_units(self.session, self.generation_run)
        await admit_policy(
            self.session, self.generation_run.id,
            is_free=self.is_free, unit_funded=self.unit_billing
        )
        await self.session.commit()
        set_generation_billing_context(
            self.generation_run.id, self.current_user.id, self.project_id,
        )
        await self.route_existing_project()
        await self.conduct_interview()
        await self.select_intent_and_model()
        await self.persist_messages()
        await self.dispatch()
        return await self.present_response()

    async def check_engine_access(self) -> None:
        # Engine selection grants neither project access nor private QA credits.
        # Both closed choices use the normal phone, budget and admission gates.
        if self.project.owner_id != self.current_user.id:
            raise ApiError("forbidden", "not your project", 403)
        if not getattr(self.settings, "max_demo_opencode", False):
            return
        if self.project.template != "max_miniapp" or self.generation_engine != "sol":
            raise ApiError("unsupported", "В демоверсии доступен только MAX с GPT-6.2 Sol.", 422)
        if self.payload.reference_image_ids:
            raise ApiError(
                "unsupported", "Опишите интерфейс текстом. Изображения пока недоступны.", 422,
            )

    async def reserve_or_replay(self) -> PromptResponse | None:
        from yleum_api.services.font_assets import pin_named_request, resolve_selections
        from yleum_api.services.reference_images import (
            public_image,
            request_identity,
            resolve_images,
        )

        idempotency_key = self.payload.idempotency_key or str(uuid4())
        # Serialize receipt lookup with reservation before resolving expiring
        # drafts. Only a definitely unaccepted request may ask the UI to reupload.
        await _try_prompt_project_lock(self.session, self.project_id)
        existing = await self.session.scalar(select(GenerationRun).where(
            GenerationRun.project_id == self.project_id,
            GenerationRun.idempotency_key == idempotency_key,
        ).execution_options(populate_existing=True))
        if existing is None and self.project.template == "max_miniapp":
            await guard_unaccepted_max_prompt(
                self.session, self.project_id, self.current_user.id, self.payload,
            )
        from yleum_api.services.generation.draft_continuation import prepare

        self.draft_continuation = await prepare(
            self.session, project=self.project, user_id=self.current_user.id,
            payload=self.payload, existing=existing,
        )
        if self.draft_continuation is not None and existing is None:
            parent = await self.session.get(
                GenerationRun, self.draft_continuation.predecessor_run_id,
            )
            if parent is None or parent.user_id != self.current_user.id:
                raise ApiError("source_changed", "Continuation parent disappeared", 409)
            inherited_engine = selected_engine(parent.agent_state)
            if ("generation_engine" in self.payload.model_fields_set
                    and self.generation_engine != inherited_engine):
                raise ApiError("source_changed", "Continuation engine conflicts", 409)
            self.generation_engine = inherited_engine
            if self.draft_continuation.verify_only:
                from yleum_api.services.entitlements import (
                    has_private_unlimited_generations,
                    load_plan_context,
                )

                if (
                    not getattr(self.settings, "max_demo_opencode", False)
                    or inherited_engine != "sol"
                    or self.draft_continuation.source_run_id != parent.id
                    or self.draft_continuation.checkpoint_sha256
                    != getattr(self.settings, "max_demo_verified_checkpoint", "")
                    or not has_private_unlimited_generations(
                        self.current_user,
                        await load_plan_context(self.session, self.current_user.id),
                    )
                ):
                    raise ApiError("unsupported", "Проверка черновика недоступна.", 422)
        if existing is not None:
            accepted_engine = selected_engine(existing.agent_state)
            if "generation_engine" not in self.payload.model_fields_set:
                self.generation_engine = accepted_engine
            elif accepted_engine != self.generation_engine:
                raise ApiError("idempotency_conflict", "Request engine identity conflicts", 409)
        message = (
            await self.session.get(Message, existing.user_message_id)
            if existing is not None and existing.user_message_id else None
        )
        if existing is not None and message is not None:
            # Display text may be intentionally credential-redacted. Replay
            # verifies the incoming original text plus saved immutable image
            # identity against the run hash below, never a hash of display text.
            self.reference_images = message.reference_images or []
            self.font_selections = message.font_selections or []
            self.resolved_fonts = message.resolved_fonts or []
            self.reference_rows = []
            if (existing.user_id != self.current_user.id
                    or message.project_id != self.project_id or message.role != "user"
                    or [item["id"] for item in self.reference_images]
                    != [str(image_id) for image_id in self.payload.reference_image_ids]):
                raise ApiError("idempotency_conflict", "Request identity conflicts", 409)
            if ([{'asset_id': item['id'], 'role': item['role']} for item in self.font_selections]
                != [{'asset_id': str(item.asset_id), 'role': item.role}
                    for item in self.payload.font_selections]):
                raise ApiError('idempotency_conflict', 'Request font identity conflicts', 409)
        else:
            try:
                references = await resolve_images(
                    self.session, self.project_id, self.current_user.id,
                    self.payload.reference_image_ids, bind=True,
                )
            except ApiError as exc:
                if exc.status_code == 404 and existing is None:
                    raise ApiError("reference_images_expired",
                                   "Загрузите изображения повторно", 404) from None
                raise
            self.reference_images = [public_image(row) for row in references]
            self.reference_rows = references
            self.font_selections = await resolve_selections(
                self.session, self.project_id, self.current_user.id,
                self.payload.font_selections, bind=True,
            )
            self.resolved_fonts = ([] if self.font_selections else await pin_named_request(
                self.session, self.project_id, self.current_user.id, self.payload.prompt,
            ))
        self.generation_run, replayed = await reserve_generation_run(
            self.session,
            project_id=self.project_id,
            user_id=self.current_user.id,
            idempotency_key=idempotency_key,
            prompt=request_identity(adaptation_reservation_prompt(
                self.payload.prompt, self.payload.restoration_adaptation
            ), self.reference_images, self.font_selections),
            supersedes_run_id=self.payload.supersedes_run_id,
        )
        if not replayed:
            self.generation_run.agent_state = {
                **(self.generation_run.agent_state or {}),
                **engine_selection(self.generation_engine),
            }
            if self.draft_continuation is not None:
                from yleum_api.services.generation.draft_continuation import KEY

                self.generation_run.agent_state = {
                    **self.generation_run.agent_state,
                    KEY: self.draft_continuation.model_dump(mode="json"),
                    "source_checkpoint_resume": self.draft_continuation.source_reference(),
                }
        if replayed:
            if self.generation_run.response_payload is not None:
                response = PromptResponse.model_validate(self.generation_run.response_payload)
                return response.model_copy(
                    update={
                        "replayed": True,
                        "run_status": self.generation_run.status,
                    }
                )
            if self.generation_run.assistant_message_id is not None:
                return PromptResponse(
                    run_id=self.generation_run.id,
                    message_id=self.generation_run.assistant_message_id,
                    snapshot_id=None,
                    mode=cast(
                        Literal["build", "edit", "clarify"],
                        self.generation_run.response_mode or "build",
                    ),
                    replayed=True,
                    run_status=cast(
                        Literal[
                            "pending",
                            "running",
                            "cancel_requested",
                            "cancelled",
                            "completed",
                            "failed",
                        ],
                        self.generation_run.status,
                    ),
                )
            # The per-project advisory lock means a replay cannot observe the run
            # before its first transaction commits the assistant id and response.
            raise ApiError(
                "generation_active",
                "generation request is still being accepted",
                status.HTTP_409_CONFLICT,
                details={"active_run_id": str(self.generation_run.id)},
            )
        return None

    async def prepare_adaptation(self) -> None:
        if self.payload.restoration_adaptation is not None:
            adaptation = await prepare_adaptation(
                self.session,
                self.project,
                self.current_user.id,
                self.payload.restoration_adaptation,
                self.generation_run,
            )
            self.generation_run.agent_state = {
                **(self.generation_run.agent_state or {}),
                "restoration_adaptation": adaptation,
            }

        if self.payload.max_config_version is not None:
            from yleum_api.models.max_project_config import MaxProjectConfig

            config = await self.session.get(
                MaxProjectConfig, self.project_id, populate_existing=True
            )
            if (
                config is None
                or config.owner_id != self.current_user.id
                or config.config_version != self.payload.max_config_version
            ):
                raise ApiError(
                    "source_changed",
                    "Открытую версию настроек нельзя применить. "
                    "Обновите настройки приложения и повторите применение.",
                    status.HTTP_409_CONFLICT,
                    details={"reason": "config_version_conflict"},
                )

    async def check_admission(self) -> None:
        from yleum_api.services.secret_safety import contains_provider_secret

        self.credential_redirect = contains_provider_secret(self.payload.prompt)

        # Snapshot absence alone cannot decide what the user wants after a failed
        # first build. Read the durable run state before billing/discovery/routing:
        # an explanation is a text turn, while explicit repair/new requirements keep
        # the normal build path. Query the immediately previous run (not any stale
        # historical failure) and exclude the pending run reserved above.
        _cur_snapshot = (
            await self.session.get(Snapshot, self.project.current_snapshot_id)
            if self.project.current_snapshot_id is not None
            else None
        )
        self.is_first_build = _cur_snapshot is None or _cur_snapshot.prompt_text is None
        if (
            self.payload.max_config_version is not None
            and self.is_first_build
            and _cur_snapshot is not None
        ):
            # Model-free config saves create technical snapshots. Follow this head's
            # ancestry, not unrelated historical branches, before choosing a rebuild.
            lineage = (
                select(Snapshot.id, Snapshot.parent_id, Snapshot.prompt_text)
                .where(
                    Snapshot.id == _cur_snapshot.id,
                    Snapshot.project_id == self.project_id,
                )
                .cte("max_config_lineage", recursive=True)
            )
            lineage = lineage.union(
                select(Snapshot.id, Snapshot.parent_id, Snapshot.prompt_text)
                .join(lineage, Snapshot.id == lineage.c.parent_id)
                .where(Snapshot.project_id == self.project_id)
            )
            generated_ancestor = await self.session.scalar(
                select(lineage.c.id)
                .where(
                    lineage.c.prompt_text.is_not(None),
                    func.length(func.trim(lineage.c.prompt_text)) > 0,
                )
                .limit(1)
            )
            self.is_first_build = generated_ancestor is None
        _previous_run = None
        if self.is_first_build:
            _previous_run = (
                await self.session.execute(
                    select(GenerationRun)
                    .where(
                        GenerationRun.project_id == self.project_id,
                        GenerationRun.user_id == self.current_user.id,
                        GenerationRun.id != self.generation_run.id,
                    )
                    .order_by(GenerationRun.created_at.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        _failed_build_followup = (
            decide_failed_build_followup(self.payload.prompt)
            if _previous_run is not None
            and _previous_run.status == "failed"
            and _previous_run.response_mode == "build"
            else None
        )
        self.explain_failed_build = (
            not self.credential_redirect and _failed_build_followup == EXPLAIN_FAILED_BUILD
        )
        self.failed_build_reply = (
            _failed_build_explanation(_previous_run)
            if self.explain_failed_build and _previous_run is not None
            else None
        )
        self.readonly_source = (
            not self.credential_redirect
            and not self.explain_failed_build
            and self.draft_continuation is None
            and self.payload.restoration_adaptation is None
            and self.payload.max_config_version is None
            and self.payload.supersedes_run_id is None
            and readonly_source_request(self.payload.prompt)
        )
        if (
            self.readonly_source
            and _cur_snapshot is not None
            and _cur_snapshot.project_id == self.project_id
        ):
            self.readonly_source_sha = _cur_snapshot.commit_sha

        # Free-tier gate: every project spends the owner's personal allowance.
        # `UNLIMITED_GENERATIONS=true` (testing escape hatch) forces every gen to be
        # free → skips this wallet-floor check AND the gateway debit (metadata.free).
        self.is_free = (
            get_settings().unlimited_generations
            or getattr(self, "free_chat_limited", False)
            or ((self.current_user.free_generations_used or 0) < FREE_GENERATION_LIMIT)
        )
        if not self.is_free and (
            self.current_user.role == "admin" or getattr(self.settings, "max_demo_opencode", False)
        ):
            from yleum_api.services.entitlements import (
                has_private_unlimited_generations,
                load_plan_context,
            )

            self.is_free = has_private_unlimited_generations(
                self.current_user,
                await load_plan_context(self.session, self.current_user.id),
            )
        if getattr(self, "unit_billing", False):
            self.is_free = False
        if (
            not self.is_free
            and not getattr(self, "unit_billing", False)
            and not self.credential_redirect
            and not self.explain_failed_build
        ):
            account = await resolve_billing_account(self.session, self.current_user.id)
            wallet = (
                await self.session.execute(
                    select(Wallet).where(Wallet.billing_account_id == account.id)
                )
            ).scalar_one_or_none()
            if wallet is None or wallet.balance_rub < RESERVED_BALANCE:
                raise ApiError("wallet_empty", "insufficient balance", 402)

    async def route_existing_project(self) -> None:
        self.selected_dump = (
            [el.model_dump() for el in self.payload.selected_elements]
            if self.payload.selected_elements
            else None
        )

        # Smart triage — the server decides whether this prompt earns the full
        # Director(Opus)→Polish→Audit orchestration or a single cheap model. First
        # build, structural/backend/redesign change, or a batch of edits at once →
        # orchestrate; a lone cosmetic touch-up → cheap. Keeps Opus off "recolour
        # the login button" work so the client pays pennies for the long tail.
        # "First build" = the project has no real generation yet. A new project is
        # seeded with a STARTER snapshot (routers/projects.py — prompt_text=None), so
        # keying off `current_snapshot_id is None` mislabels EVERY first real prompt
        # as a follow-up and drops it to the cheap path. Treat "current snapshot is
        # the starter" (no prompt_text) as the first build instead.
        # Onboarding-survey palette pick (owner 2026-06-19): the popup submits the
        # chosen design preset here so the build uses it directly. Validated against
        # the known catalog (an unknown id is ignored); persisted with the project
        # changes the handler commits below. Additive — absent on normal prompts.
        if self.payload.design_preset_id and not self.readonly_source:
            from yleum_api.services.design_presets import PRESETS as _PRESETS

            if self.payload.design_preset_id in _PRESETS:
                from yleum_api.services.owner_design import record_owner_palette

                self.project.design_preset_id = self.payload.design_preset_id
                record_owner_palette(self.generation_run, self.payload.design_preset_id)

    async def prepare_model_pilot(self) -> None:
        if not self.is_first_build or str(self.project_id) not in (
            self.settings.max_kimi_pilot_project_ids.split(",")
        ):
            return
        # reserve_or_replay owns the project admission lock and handled exact
        # replays. A later request uses the ordinary model routing.
        previous = await self.session.scalar(
            select(GenerationRun.id).where(
                GenerationRun.project_id == self.project_id,
                GenerationRun.id != self.generation_run.id,
                GenerationRun.user_message_id.is_not(None),
            ).limit(1)
        )
        if previous is not None:
            return
        from yleum_api.services.generation.recovery_execution import execution_enabled
        from yleum_api.services.generation.response_auth import valid_response_signing_key

        signing_key = self.settings.generation_response_signing_secret
        if (
            self.project.template != "max_miniapp"
            or self.project.is_imported
            or self.project.id != self.project_id
            or self.project.owner_id != self.current_user.id
            or self.generation_run.user_id != self.current_user.id
            or self.generation_run.project_id != self.project_id
            or self.is_free == self.unit_billing
            or not self.settings.use_generation_worker
            or not self.settings.generation_recovery_soft_windows_enabled
            or not self.settings.generation_provider_attempts_enabled
            or not self.settings.generation_response_retention_enabled
            or not valid_response_signing_key(
                signing_key.get_secret_value() if signing_key is not None else None
            )
            or not self.settings.use_max_finalization_coordinator
            or not execution_enabled(self.project_id)
            or self.credential_redirect
            or self.explain_failed_build
            or self.payload.restoration_adaptation is not None
            or self.payload.supersedes_run_id is not None
            or self.payload.reference_image_ids
            or self.payload.selected_elements
            or self.font_selections
            or self.resolved_fonts
        ):
            raise ApiError("conflict", "Project is not eligible for the Kimi pilot", 409)
        if self.is_free:
            from yleum_api.services.entitlements import (
                has_qa_unlimited_generations,
                load_plan_context,
            )

            if self.current_user.role != "admin" or not has_qa_unlimited_generations(
                self.current_user, await load_plan_context(self.session, self.current_user.id),
            ):
                raise ApiError("conflict", "Project is not eligible for the Kimi pilot", 409)
        self.pilot_model = KIMI_PILOT_MODEL

    async def conduct_interview(self) -> None:
        from yleum_api.services.behavior_driver_configuration import meal_canary_request
        from yleum_api.services.generation.meal_acceptance import BUILD_PROMPT

        # The pilot starts from the supplied first-build brief. Do not dispatch
        # the ordinary discovery/clarify model before the Kimi build is queued.
        self.discovery_result: DiscoveryResult | None = None
        # Async onboarding: set when the slow first-turn plan is deferred out of the
        # request (delivered over WS). No build/ASK this turn — a placeholder streams
        # now, the survey arrives via `onboarding.survey` (see _run_async_onboarding).
        self.async_onboarding = False
        self.do_clarify = False
        self.effective_prompt = self.payload.prompt
        reviewed_meal_build = (
            self.payload.prompt == BUILD_PROMPT
            and meal_canary_request(
                self.settings, self.project_id, self.payload.prompt, self.project.template,
            )
        )
        interview_eligible = (
            self.is_first_build
            and self.draft_continuation is None
            and not getattr(self, "free_chat_limited", False)
            and not getattr(self, "unit_free_first_build", False)
            and self.pilot_model is None
            and not self.payload.skip_clarify
            and not reviewed_meal_build
            and not self.payload.reference_image_ids
            and not self.font_selections
            and not self.resolved_fonts
            and not self.selected_dump
            and not self.credential_redirect
            and not self.explain_failed_build
            and not self.readonly_source
        )
        if interview_eligible and self.settings.use_progressive_discovery:
            # Gather the prior conversation (questions already asked + answers) to
            # drive the next discovery turn. The newest message (payload.prompt) is
            # passed separately — it isn't persisted yet.
            _rows = list(
                (
                    await self.session.execute(
                        select(Message)
                        .where(
                            Message.project_id == self.project_id, Message.chat_question.is_(False)
                        )
                        .order_by(Message.created_at.asc())
                        # 40 so discovery sees the whole interview thread, not just the
                        # last ~20 rows, before it classifies/builds (owner 2026-06-18).
                        .limit(40)
                    )
                )
                .scalars()
                .all()
            )
            _history = [{"role": m.role, "content": m.content} for m in _rows if m.content]
            _asked = sum(1 for m in _rows if m.role == "assistant")
            # Only the FIRST batch-discovery turn pays the ~60-70s Opus plan call; every
            # later turn serves the stashed plan with no gateway hop. Defer just that
            # first turn out of the request (survey over WS) so POST returns inside the
            # 30s client budget. The predicate mirrors _batch_discovery_turn's own
            # plan-needed gate (asked_count==0, no stashed plan, not a code prompt, no
            # zero-question shortcut) so OFF is byte-identical to the legacy path.
            if (
                self.settings.use_async_onboarding
                and self.settings.use_batch_discovery
                and _asked == 0
                and not self.project.discovery_plan
                and not wants_build_now(self.payload.prompt)
                and not _infer_code_from_text(self.payload.prompt)
                and zero_question_build(_history, self.payload.prompt) is None
            ):
                self.async_onboarding = True
            elif self.settings.use_batch_discovery:
                # Plan all 3–4 product-tailored questions in ONE upfront pass, then
                # serve them with zero per-question wait (owner rule 13 #1). The plan
                # is stashed on ``project`` and persisted by the commit below.
                self.discovery_result = await _batch_discovery_turn(
                    self.project,
                    _history,
                    self.payload.prompt,
                    asked_count=_asked,
                    force_build=wants_build_now(self.payload.prompt),
                    language=self.project.language,
                )
            else:
                self.discovery_result = await run_discovery(
                    _history,
                    self.payload.prompt,
                    asked_count=_asked,
                    force_build=wants_build_now(self.payload.prompt),
                    language=self.project.language,
                )
            # `discovery_result is None` on the async-onboarding turn (the plan is
            # deferred to a background task) — no BUILD to compose this turn.
            if (
                self.discovery_result is not None
                and self.discovery_result.action == DISCOVERY_BUILD
            ):
                # Build now — the compiled brief (with the recommended stack folded in)
                # becomes the generator's prompt; the raw idea stays as the user turn.
                self.effective_prompt = _compose_build_prompt(self.discovery_result)
                # Auto stack-routing: if discovery picked a container stack for this
                # still-static project, flip the template + re-scaffold its git +
                # provision the dev container, so the build yields a real app instead
                # of a flat page. Fail-soft (R-10) — a hiccup falls back to a static
                # build rather than dead-ending onboarding.
                # Persist the chip→spec the user steered onboarding toward, so
                # downstream gates can check the live render against what was picked
                # (V2.5.0). Set AFTER stack-routing so a routing rollback can't wipe
                # it; committed with the message rows below. Fail-soft (R-10) — a
                # marshalling hiccup must never block the build.
                try:
                    _spec = spec_from_discovery(_history, self.payload.prompt)
                    self.project.discovery_spec = _spec.to_dict() if _spec else None
                except Exception as _ds_exc:
                    logging.getLogger(__name__).warning(
                        "discovery_spec marshal failed (skipping): %r", _ds_exc
                    )
            # else: ASK — we stream the question below, no generation this turn.
        elif interview_eligible and self.settings.use_clarify_interview:
            # Legacy batch clarify (fires only with zero prior messages so the
            # answers — the NEXT message — generate normally). Reply "генерируй" to skip.
            _has_prior_msg = (
                await self.session.execute(
                    select(Message.id)
                    .where(Message.project_id == self.project_id, Message.chat_question.is_(False))
                    .limit(1)
                )
            ).first() is not None
            self.do_clarify = not _has_prior_msg

        self.discovery_ask = (
            self.discovery_result is not None and self.discovery_result.action != DISCOVERY_BUILD
        )

    async def select_intent_and_model(self) -> None:
        intent = decide_intent(
            self.effective_prompt,
            is_first_prompt=self.is_first_build,
            selected_count=len(self.selected_dump or []),
            # App-ification triage rule (P-H1), flag-gated so it's a no-op until enabled.
            appify_enabled=self.settings.use_followup_appification,
        )
        self.orchestrate = (
            not self.selected_dump
            and not self.credential_redirect
            and not self.explain_failed_build
            and not self.readonly_source
            and (self.draft_continuation is not None or intent == ORCHESTRATE
                 or bool(self.font_selections or self.resolved_fonts))
        )

        # Kimi must come from the persisted pilot admission. A generic admin
        # override cannot reuse the pilot or disable ordinary routing.
        force_model = self.settings.force_model or ""
        if force_model.strip().casefold() in {
            KIMI_PILOT_MODEL, f"moonshotai/{KIMI_PILOT_MODEL}", SOL_MODEL, f"openai/{SOL_MODEL}",
        }:
            force_model = ""
        self.force_model = (
            SOL_MODEL if self.generation_engine == "sol" and not self.readonly_source
            else self.pilot_model or force_model or None
        )
        self.routing_model = self.force_model or model_for_role(
            "director" if self.orchestrate else "edit"
        )

    async def persist_messages(self) -> None:
        from yleum_api.services.font_assets import bind_message_fonts

        await bind_message_fonts(self.session, self.project_id, self.current_user.id,
                                 self.font_selections + self.resolved_fonts)
        # The earlier timestamp is a bounded admission lease. Only committing
        # the chat message makes retention permanent; failed admission expires.
        for image in self.reference_rows:
            image.is_bound = True
        _now = datetime.now(UTC)
        self.user_msg = Message(
            project_id=self.project_id,
            role="user",
            content=(
                redact_provider_secrets(self.payload.prompt)
                if self.credential_redirect
                else self.payload.prompt
            ),
            model_id=None,  # user turns have no model
            selected_elements=self.selected_dump,
            reference_images=self.reference_images or None,
            font_selections=self.font_selections or None,
            resolved_fonts=self.resolved_fonts or None,
            created_at=_now,
        )
        self.assistant_msg = Message(
            project_id=self.project_id,
            role="assistant",
            content="",
            # Orchestrated runs carry the mix label; cheap runs log the real model.
            model_id=self.force_model
            or (ORCHESTRATION_LABEL if self.orchestrate else self.routing_model),
            created_at=_now + timedelta(milliseconds=1),
        )
        self.session.add_all([self.user_msg, self.assistant_msg])

        # Detect & persist the project language ONCE, on the first build.  The
        # first prompt is the strongest language signal we have.  A connected
        # user's explicit `default_language` preference beats auto-detection.
        # Fail-soft (R-10): any hiccup must never block the build.
        if self.is_first_build and not self.readonly_source and self.project.language == "ru":
            try:
                from yleum_api.services.lang_detect import detect_language

                detected = (
                    self.current_user.default_language
                    if self.current_user.default_language
                    else detect_language(self.payload.prompt)
                )
                if detected and detected != self.project.language:
                    self.project.language = detected
            except Exception as _ld_exc:
                import logging as _logging

                _logging.getLogger(__name__).warning(
                    "language detection failed (keeping default): %r", _ld_exc
                )

        # Persist the durable run identity in the same transaction as the two chat
        # rows. A retry can now replay this exact assistant id, while a different
        # request sees the active-run guard and cannot start in parallel.
        self.turn_mode: Literal["build", "edit", "clarify"] = (
            "clarify"
            if (
                self.credential_redirect
                or self.explain_failed_build
                or self.readonly_source
                or self.discovery_ask
                or self.async_onboarding
                or self.do_clarify
            )
            else ("build" if self.orchestrate else "edit")
        )
        await self.session.flush()
        self.generation_run.assistant_message_id = self.assistant_msg.id
        self.generation_run.user_message_id = self.user_msg.id
        self.generation_run.response_mode = self.turn_mode
        if (self.turn_mode == "build" and self.is_first_build
            and self.project.template == "max_miniapp"
            and getattr(self.settings, "prompt_preparation_enabled", False)
            and self.payload.restoration_adaptation is None):
            from yleum_api.services.prompt_preparation import admit_prompt_preparation

            await admit_prompt_preparation(self.session, self.generation_run, self.payload.prompt)
        if self.readonly_source:
            self.generation_run.agent_state = {
                **(self.generation_run.agent_state or {}),
                READONLY_SOURCE_TURN_KEY: True,
            }
        else:
            from yleum_api.services.project_versions import ensure_generation_version

            await ensure_generation_version(self.session, self.generation_run, self.project)
        await self.session.commit()
        await self.session.refresh(self.user_msg)
        await self.session.refresh(self.assistant_msg)

    async def dispatch(self) -> None:
        if self.credential_redirect:
            _spawn_text_turn(
                self.project_id,
                self.assistant_msg.id,
                (
                    "Ключ не сохранён и не передан агенту. Подключите провайдера через "
                    "«Интеграции» — там секрет хранится зашифрованно и не попадает в код "
                    "или историю проекта. Если ключ уже был отправлен в чат, отзовите его "
                    "у провайдера и создайте новый."
                ),
                run_id=self.generation_run.id,
            )
        elif self.explain_failed_build:
            assert self.failed_build_reply is not None
            _spawn_text_turn(
                self.project_id,
                self.assistant_msg.id,
                self.failed_build_reply,
                run_id=self.generation_run.id,
            )
        elif self.readonly_source:
            _spawn_readonly_source_turn(
                self.project_id,
                self.assistant_msg.id,
                run_id=self.generation_run.id,
                user_id=self.current_user.id,
                commit_sha=self.readonly_source_sha,
                prompt=self.effective_prompt,
                model_id=self.routing_model,
                is_free=self.is_free,
                language=self.project.language,
            )
        elif self.async_onboarding:
            # Deferred first-turn onboarding: no gateway call ran in-request. Plan the
            # question batch out of band (Opus ~60-70s) and deliver the survey over WS
            # so POST already returned inside the client's 30s budget.
            _spawn_async_onboarding(
                self.project_id,
                self.assistant_msg.id,
                self.payload.prompt,
                self.project.language,
                run_id=self.generation_run.id,
            )
        elif self.discovery_ask:
            # Progressive discovery: stream the next short question, no build this
            # turn. The user's reply (next message) continues the discovery; the
            # generator only runs once discovery decides it has enough.
            assert self.discovery_result is not None  # discovery_ask ⇒ result exists
            _spawn_text_turn(
                self.project_id,
                self.assistant_msg.id,
                self.discovery_result.message,
                run_id=self.generation_run.id,
            )
        elif self.do_clarify:
            # Ask first — no generation this turn. The user's answers (next message)
            # flow into the real build via chat history.
            _spawn_clarify(
                self.project_id,
                self.assistant_msg.id,
                self.payload.prompt,
                run_id=self.generation_run.id,
                language=self.project.language,
            )
        else:
            store_generation_dispatch(
                self.generation_run,
                GenerationDispatch(
                    schema_version=1,
                    project_id=self.project_id,
                    user_id=self.current_user.id,
                    user_message_id=self.user_msg.id,
                    assistant_message_id=self.assistant_msg.id,
                    current_snapshot_id=self.project.current_snapshot_id,
                    prompt_text=self.effective_prompt,
                    model_id=self.routing_model,
                    force_model=self.force_model,
                    is_free=self.is_free,
                    orchestrate=self.orchestrate,
                    selected_elements=self.selected_dump,
                    reference_images=[{"id": str(image["id"]), "sha256": str(image["sha256"])}
                                      for image in self.reference_images] or None,
                    font_selections=[{key: str(font[key]) for key in ('id', 'sha256', 'role')}
                                     for font in self.font_selections] or None,
                ),
                compiled=(self.discovery_result is not None
                          and self.discovery_result.action == DISCOVERY_BUILD),
            )
            capacity_dispatch_token = uuid4()
            if self.settings.use_generation_worker:
                self.generation_run.execution_backend = "worker"
            await self.session.commit()
            if self.generation_run.execution_backend == "api":
                _spawn_process_prompt(
                    run_id=self.generation_run.id,
                    capacity_dispatch_token=capacity_dispatch_token,
                    project_id=self.project_id,
                    user_id=self.current_user.id,
                    user_message_id=self.user_msg.id,
                    assistant_message_id=self.assistant_msg.id,
                    current_snapshot_id=self.project.current_snapshot_id,
                    # On a discovery BUILD this is the compiled brief; otherwise the raw
                    # prompt. The full Q&A still rides along via chat history.
                    prompt_text=self.effective_prompt,
                    model_id=self.routing_model,
                    force_model=self.force_model,
                    is_free=self.is_free,
                    orchestrate=self.orchestrate,
                    selected_elements=self.selected_dump,
                )

    async def present_response(self) -> PromptResponse:
        try:
            await get_redis().publish(f"activity:{self.project_id}", "")
        except Exception:
            pass

        # Quick-reply chips ride on the ASK turn only — the workspace renders them
        # under the streamed question so the user can tap an answer instead of typing.
        if self.discovery_ask:
            assert self.discovery_result is not None  # discovery_ask ⇒ result exists
            ask_choices = list(self.discovery_result.choices)
            allow_custom = self.discovery_result.allow_custom
            multi_select = self.discovery_result.multi_select
            # Onboarding-frame metadata (pillar 2): «Вопрос N из M» + niche banner.
            # 0 → None so the workspace hides the counter on the legacy per-question
            # path (no upfront plan → unknown total).
            question_index = self.discovery_result.question_index or None
            question_total = self.discovery_result.question_total or None
            niche = self.discovery_result.niche or None
            recap = list(self.discovery_result.recap)
            design_preview = self.discovery_result.design_preview
            # Owner 2026-06-19 — on the FIRST discovery turn return the WHOLE survey
            # (every planned question + a clickable palette question) so the workspace
            # renders ONE popup form, not a chat turn per question. Only the first turn
            # (index 1) with a stashed plan; follow-up turns keep the single-question
            # fields (back-compat for a client that ignores `survey`).
            survey = (
                _build_onboarding_survey(self.project.discovery_plan)
                if question_index == 1
                else None
            )
        else:
            ask_choices = []
            allow_custom = True
            multi_select = False
            question_index = None
            question_total = None
            niche = None
            recap = []
            design_preview = None
            survey = None
        response = PromptResponse(
            run_id=self.generation_run.id,
            message_id=self.assistant_msg.id,
            snapshot_id=None,
            mode=self.turn_mode,
            replayed=False,
            run_status=cast(
                Literal[
                    "pending",
                    "running",
                    "cancel_requested",
                    "cancelled",
                    "completed",
                    "failed",
                ],
                self.generation_run.status,
            ),
            choices=ask_choices,
            allow_custom=allow_custom,
            multi_select=multi_select,
            question_index=question_index,
            question_total=question_total,
            niche=niche,
            recap=recap,
            design_preview=design_preview,
            survey=survey,
            survey_pending=self.async_onboarding,
        )
        self.generation_run.response_payload = response.model_dump(mode="json")
        await self.session.commit()
        return response
