from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator


class SelectedElement(BaseModel):
    """Элемент, выделенный пользователем в превью (select-mode), с комментарием.

    Фронт собирает их через element-picker и шлёт в `PromptRequest`; мы
    сохраняем их на user-сообщении (для истории) и вставляем в промпт, чтобы
    модель меняла именно эти блоки. Это недоверенный ввод, попадающий в
    LLM-контекст, поэтому каждое поле жёстко ограничено по длине (R-10
    fail-fast на границе) — иначе огромный `outerHTML` раздул бы промпт.
    """

    selector: str = Field(min_length=1, max_length=600)
    label: str | None = Field(default=None, max_length=200)
    html: str | None = Field(default=None, max_length=2000)
    text: str | None = Field(default=None, max_length=300)
    comment: str | None = Field(default=None, max_length=1000)


class GenerationFailureDiagnostics(BaseModel):
    """Closed operational facts; no raw provider messages or request bodies."""

    model_config = ConfigDict(extra="forbid", strict=True)

    error_code: Literal[
        "model_unavailable", "model_not_found", "validation_failed", "wallet_empty",
        "billing_reconciliation_required", "provider_output_truncated",
        "provider_output_invalid", "provider_output_filtered",
        "deadline_before_dispatch", "response_deadline_exceeded",
        "unknown",
    ] | None = None
    error_origin: Literal["provider", "gateway", "platform", "unknown"] = "unknown"
    http_status: int | None = Field(default=None, ge=100, le=599)
    upstream_http_status: int | None = Field(default=None, ge=400, le=599)
    provider_charge_ambiguous: bool | None = None
    retry_safe: bool | None = None


class GenerationFailure(BaseModel):
    code: str
    message: str
    retryable: bool
    diagnostics: GenerationFailureDiagnostics | None = None
    remaining_work: list[str] = Field(default_factory=list)
    draft_saved: bool = False


class ReferenceImagePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    mime_type: Literal["image/jpeg", "image/png", "image/webp"]
    size_bytes: int
    width: int
    height: int
    sha256: str
    url: str


FontRole = Literal['all', 'heading', 'body', 'accent', 'ui', 'code']


class FontSelection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    asset_id: UUID
    role: FontRole = 'all'


class FontAssetPublic(BaseModel):
    id: UUID
    family: str
    filename: str
    sha256: str
    size_bytes: int
    weight: int
    style: Literal['normal', 'italic']
    source: Literal['upload', 'fontsource']
    license: str | None = None


class FontSelectionPublic(FontAssetPublic):
    role: FontRole


class FontResolveRequest(BaseModel):
    family_name: str = Field(min_length=1, max_length=300)


class MessagePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    snapshot_id: UUID | None = None
    role: Literal["user", "assistant", "system"]
    content: str
    chat_question: bool = False
    model_id: str | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    selected_elements: list[SelectedElement] | None = None
    reference_images: list[ReferenceImagePublic] | None = None
    font_selections: list[FontSelectionPublic] | None = None
    # Persisted agentic transcript (agent.step events) so the chat re-renders the
    # step list after a reload. NULL for non-agent replies. Loose dicts — the
    # frontend AgentStep type validates the shape.
    agent_steps: list[dict[str, Any]] | None = None
    # Durable generation lifecycle timestamps. They are projected from the
    # associated GenerationRun by the history endpoint rather than duplicated on
    # the message row. The workspace uses them to restore the elapsed timer after
    # a reload and to keep a completed duration frozen.
    generation_started_at: datetime | None = None
    generation_finished_at: datetime | None = None
    generation_failure: GenerationFailure | None = None
    generation_status: (
        Literal[
            "pending",
            "queued_for_capacity",
            "running",
            "cancel_requested",
            "cancelled",
            "completed",
            "failed",
        ]
        | None
    ) = None
    created_at: datetime

    @field_validator("agent_steps", mode="before")
    @classmethod
    def redact_agent_steps(cls, value: object) -> list[dict[str, Any]] | None:
        # Defense in depth for historical rows written before live redaction was
        # introduced.  The database scrub removes the originals; this validator
        # guarantees that an unsanitized row can never cross the public API.
        from yleum_api.services.agent_progress import sanitize_agent_steps

        return sanitize_agent_steps(value)


class RestorationAdaptationReference(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: UUID
    expected_draft_snapshot_id: UUID


class GenerationContinuationReference(BaseModel):
    """Address one stopped draft; the server resolves every private source byte."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: UUID
    assistant_message_id: UUID
    expected_snapshot_id: UUID | None
    verify_only: bool = Field(default=False, strict=True, exclude_if=lambda value: not value)


class PromptRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=30_000)
    # New coding requests use Sol; omission on replay retains the accepted choice.
    generation_engine: Literal["claude", "sol"] = "sol"
    reference_image_ids: list[UUID] = Field(default_factory=list, max_length=4)
    font_selections: list[FontSelection] = Field(default_factory=list, max_length=6)
    # Stable identity of one UI submit. Retrying the same HTTP request with the
    # same key replays the original response and never starts another generation.
    # Optional for backward compatibility; new clients always send it.
    idempotency_key: str | None = Field(default=None, min_length=8, max_length=128)
    # An amendment is a new normally admitted run after proven predecessor cleanup.
    supersedes_run_id: UUID | None = None
    # Deprecated / ignored: the server orchestrates per-role models (no user
    # model picker). Kept optional so a stale frontend that still sends it
    # doesn't 422. Honoured only as an admin override via env OMNIA_FORCE_MODEL.
    model_id: str | None = Field(default=None)
    selected_elements: list[SelectedElement] | None = Field(default=None, max_length=12)
    # The onboarding quiz collects the brief client-side on the first prompt, so
    # the server-side clarify interview must NOT also fire — otherwise it would
    # ask questions again instead of building the already-enriched prompt. The
    # quiz (and the "just generate" skip) send skip_clarify=true. Optional →
    # legacy clients keep the server clarify behaviour.
    skip_clarify: bool = Field(default=False)
    # Applying saved MAX data must use the version the owner reviewed. Checked
    # under the same project lock as config saves, before any model dispatch.
    max_config_version: int | None = Field(default=None, ge=1)
    restoration_adaptation: RestorationAdaptationReference | None = None
    continuation: GenerationContinuationReference | None = None
    # Onboarding-survey submit (owner 2026-06-19): when the user answers the whole
    # popup at once, the picked design preset rides here so the build uses it
    # directly (the palette question is a preset swatch). Optional → ignored when
    # absent. Applied to the project before the build (additive, back-compat).
    design_preset_id: str | None = Field(default=None, max_length=64)


class ChatQuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=30_000, pattern=r"^[^\x00]+$")
    idempotency_key: str = Field(min_length=8, max_length=128, pattern=r"^[^\x00]+$")


class ChatQuestionAnswer(BaseModel):
    answered: Literal[True] = True
    user_message_id: UUID
    assistant_message_id: UUID
    answer: str


class ChatQuestionDeclined(BaseModel):
    answered: Literal[False] = False


class SurveyQuestion(BaseModel):
    """One question in the upfront onboarding SURVEY (owner 2026-06-19 — «несколько
    вопросов сразу»). The whole planned batch is returned in one shot so the
    workspace can render a single popup form instead of one chat turn per question.

    ``kind`` is ``"text"`` (chips + free-text «Другое», like DiscoveryChips) or
    ``"palette"`` (clickable preset swatches; ``options`` carries the presets)."""

    message: str
    kind: Literal["text", "palette"] = "text"
    choices: list[str] = Field(default_factory=list)
    allow_custom: bool = True
    multi_select: bool = False
    # For kind=="palette": the selectable presets — {id, name, one_liner, bg, accent}.
    options: list[dict[str, str]] = Field(default_factory=list)


class ClientErrorReport(BaseModel):
    """An uncaught JS error / unhandled rejection observed in the live preview,
    reported by the inspector → workspace shell. Untrusted browser input headed
    into the chat, so every field is length-clamped (R-10 fail-fast at the edge).
    """

    message: str = Field(min_length=1, max_length=2000)
    source: str = Field(default="", max_length=2000)
    line: int = Field(default=0, ge=0)
    col: int = Field(default=0, ge=0)
    stack: str = Field(default="", max_length=4000)
    # Context breadcrumbs: which route the error fired on and the last few user
    # actions before it (element identity only — never a typed value). Untrusted
    # browser input → clamp count and length (R-10). Surfaced in the card body so
    # the «Починить» prompt knows what the user was doing.
    route: str = Field(default="", max_length=300)
    crumbs: list[str] = Field(default_factory=list, max_length=6)


class PromptResponse(BaseModel):
    run_id: UUID
    message_id: UUID
    snapshot_id: UUID | None = None
    # Replayed requests share the original run rather than creating a second
    # generation.  A terminal status lets the browser discard its optimistic
    # spinner immediately after an accidental F5 replay.
    replayed: bool = False
    run_status: Literal[
        "pending",
        "queued_for_capacity",
        "running",
        "cancel_requested",
        "cancelled",
        "completed",
        "failed",
    ] = "pending"
    # How the server will handle this turn, so the workspace can set the right
    # expectation immediately (before any WS event):
    #   "build"   — full (re)generation of the page (first prompt / rebuild)
    #   "edit"    — surgical, scoped change (cheap, preserves the rest of the page)
    #   "clarify" — no generation this turn; the server is asking questions first
    mode: Literal["build", "edit", "clarify"] = "build"
    # Progressive-discovery quick replies for a "clarify" turn: short tappable
    # chip answers to the question being streamed, plus whether a free-text
    # ("Другое") path stays open. Empty on build/edit turns (no chips to show).
    choices: list[str] = Field(default_factory=list)
    allow_custom: bool = True
    # True when several chips can apply at once (e.g. "какие разделы нужны?") —
    # the UI renders the chips as toggles + a «Готово» button so the user picks a
    # set in one turn (NORTH STAR pillar 2 — мультивыбор). False on single-answer
    # questions and on build/edit turns.
    multi_select: bool = False
    # Onboarding-popup framing (NORTH STAR pillar 2): the 1-based position of the
    # question being asked and how many the planned batch holds, so the workspace
    # frames discovery as a guided popup with a «Вопрос N из M» counter — plus the
    # inferred niche label for the framing banner. None on build/edit turns and on
    # the legacy per-question path (no upfront plan → unknown total).
    question_index: int | None = None
    question_total: int | None = None
    niche: str | None = None
    # Onboarding LIVE-causality (pillar 2 — «вас услышали»): short «✓ …» recap
    # chips of the answers gathered so far, so the popup echoes what the user
    # said back at them. Empty on the first question and on build/edit turns.
    recap: list[str] = Field(default_factory=list)
    # Onboarding LIVE design-preview (NORTH STAR pillars 2×3 — «покажи ЧТО
    # построим»): resolved design tokens the gathered answers steer toward —
    # {accent (hex|null), accent_family, dark_mode, tone, sections} — so the popup
    # paints a live mini-hero that morphs on every answer instead of only echoing
    # the words back. None on the first question, on build/edit turns, and whenever
    # no design axis has been decided yet.
    design_preview: dict[str, object] | None = None
    # Upfront onboarding SURVEY (owner 2026-06-19 — «несколько вопросов сразу»): on
    # the FIRST discovery turn of a web build we return the WHOLE planned batch
    # (+ a palette question) so the workspace shows ONE popup form instead of a
    # question per chat turn. None on code builds (no interview), on follow-up
    # turns, and on build/edit turns. The single-question fields above stay
    # populated for back-compat (a client that ignores `survey` still works).
    survey: list[SurveyQuestion] | None = None
    # Async onboarding (2026-07-01): True when the server deferred the slow
    # question-planning out of the request (Opus ~60-70s > the 30s client budget)
    # — the assistant turn streams a short placeholder now and the real `survey`
    # arrives over the WebSocket (`onboarding.survey` event) when it's ready. The
    # client shows the "готовлю вопросы" state instead of expecting a survey in
    # this HTTP response. Absent/False on every other turn → older API type-checks.
    survey_pending: bool = False


class GenerationRecoveryPublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    phase: Literal[
        "working", "repairing", "waiting_dependency", "reconciling", "verifying", "needs_input"
    ]
    last_verified_action: Literal["snapshot_saved", "publication_confirmed"] | None = None
    reason: Literal[
        "dependency_unavailable", "operation_pending", "progress_required", "state_unavailable"
    ] | None = None
    next_check_at: AwareDatetime | None = None
    attempt_seq: int = Field(ge=0)


class GenerationAcceptancePublic(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    assistant_message_id: UUID | None
    snapshot_id: UUID | None = None
    # No authoritative accepted-at field exists; do not relabel created/finished timestamps.
    accepted_at: None = None
    current_request_complete: bool = False


class GenerationRunPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    project_id: UUID
    assistant_message_id: UUID | None = None
    status: Literal[
        "pending",
        "queued_for_capacity",
        "running",
        "cancel_requested",
        "cancelled",
        "completed",
        "failed",
    ]
    response_mode: Literal["build", "edit", "clarify"] | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    recovery: GenerationRecoveryPublic | None = None
    recovery_unavailable: bool = False
    acceptance: GenerationAcceptancePublic | None = None
    failure: GenerationFailure | None = None
    continuation: GenerationContinuationReference | None = None
