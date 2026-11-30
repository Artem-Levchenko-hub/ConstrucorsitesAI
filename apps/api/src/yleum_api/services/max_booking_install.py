"""Deliver the curated booking source using the regular runtime proofs."""

from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from yleum_api.core.redis import publish_event
from yleum_api.models.max_booking import MaxBookingSolution
from yleum_api.models.max_project_config import MaxProjectConfig
from yleum_api.schemas.max_studio import MaxProjectConfigPayload
from yleum_api.services.generation.agent_publication import publish_agent_candidate
from yleum_api.services.generation.agent_runtime import prepare_agent_runtime
from yleum_api.services.generation.contracts import (
    GenerationIds,
    GenerationRuntime,
    ProjectGenerationFacts,
    SourceBaseline,
)
from yleum_api.services.generation.progress import GenerationProgress
from yleum_api.services.max_booking_identity import INSTALL_MODE, INSTALL_PROMPT
from yleum_api.services.max_finalization import MaxFinalizationStatus
from yleum_api.services.max_project_kit import include_portable_manifest, render_max_starter_files

STACK = "max-miniapp-nextjs"


def booking_sources() -> dict[str, str]:
    paths = (
        "src/app/page.tsx",
        "src/app/booking.module.css",
        "src/lib/booking-client.mjs",
        "src/lib/booking-client.d.mts",
        "tests/first-use.test.mjs",
    )
    suffix = Path("max-solutions") / "booking-v1"
    candidates = (
        Path("/orchestrator/templates") / suffix,
        *(
            parent / "apps" / "orchestrator" / "templates" / suffix
            for parent in Path(__file__).resolve().parents
        ),
    )
    for directory in candidates:
        if directory.is_dir():
            return {path: (directory / path).read_text(encoding="utf-8") for path in paths}
    raise RuntimeError("Curated booking source is missing")


async def install_booking_candidate(
    *,
    factory: async_sessionmaker[AsyncSession],
    ids: GenerationIds,
    baseline: SourceBaseline,
    runtime: GenerationRuntime,
    progress: GenerationProgress,
    project: ProjectGenerationFacts,
    capacity_dispatch_token: UUID | None,
) -> None:
    async with factory() as session:
        record = await session.get(MaxBookingSolution, ids.project_id)
        config = await session.get(MaxProjectConfig, ids.project_id)
    if (
        record is None
        or record.owner_id != ids.user_id
        or record.version != 1
        or (config is None or config.owner_id != ids.user_id)
    ):
        raise RuntimeError("Curated booking installation identity changed")
    payload = MaxProjectConfigPayload.model_validate(config.config)
    overlay = booking_sources()
    await prepare_agent_runtime(
        ids=ids,
        project_info=project,
        runtime=runtime,
        progress=progress,
        factory=factory,
        prompt_text=INSTALL_PROMPT,
        _design_contract=None,
        _agent_res=None,
        capacity_dispatch_token=capacity_dispatch_token,
    )
    if runtime.handle is None or runtime.coordinator is None or not runtime.handle.is_portable():
        raise RuntimeError("Curated MAX installation requires the project cell")
    current = await runtime.handle.snapshot_files()
    kit = include_portable_manifest(
        render_max_starter_files(payload, ids.project_id, portable=True),
        current,
    )
    managed_baseline = {**current, **kit}
    runtime.migration_baseline = managed_baseline
    patch = {**kit, **overlay}
    changed = {path: content for path, content in patch.items() if current.get(path) != content}
    if changed:
        await runtime.handle.stage_patch(changed, ())
    files = await runtime.handle.snapshot_files()
    outcome = await runtime.coordinator.finalize(files=files, prompt=INSTALL_PROMPT)
    if outcome.status != MaxFinalizationStatus.COMPLETE or outcome.proof.permit is None:
        raise RuntimeError(
            f"Curated booking application did not pass verification: {outcome.status}"
        )
    files = dict(await runtime.handle.snapshot_files())

    async def no_generation_credit(_session: AsyncSession) -> None:
        return None

    await publish_agent_candidate(
        _att_capture=None,
        _attestation_stack=STACK,
        _consume_free_generation=no_generation_credit,
        _max_finalization_proof=outcome.proof,
        _promotion_permit=outcome.proof.permit,
        _orch_name=STACK,
        accumulated="Онлайн-запись готова. Настройте услуги и время приёма в кабинете.",
        baseline=baseline,
        factory=factory,
        files=files,
        ids=ids,
        model_id=INSTALL_MODE,
        progress=progress,
        project_info=project,
        prompt_text=INSTALL_PROMPT,
        runtime=runtime,
        commit_message="Install curated MAX booking template v1",
    )
    await publish_event(
        ids.project_id,
        "llm.done",
        {
            "message_id": str(ids.assistant_message_id),
            "tokens_in": 0,
            "tokens_out": 0,
            "cost_rub": 0,
        },
    )
