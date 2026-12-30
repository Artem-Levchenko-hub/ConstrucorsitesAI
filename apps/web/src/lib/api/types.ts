/**
 * Mirror of docs/01-api-contract.md.
 * Single source of truth lives there — this file must stay in sync with the
 * backend Pydantic models. Any drift = bug.
 */

export type Uuid = string;
export type IsoDateTime = string;

export type User = {
  can_choose_generation_engine?: boolean;
  /** Account-wide authored-message quota. null for paid/no-plan; absent on older API. */
  user_chat_messages_limit?: number | null;
  user_chat_messages_remaining?: number | null;
  /** Available server-verified allowances; null for historical monetary/QA plans. */
  generation_credit_units_available?: number | null;
  generation_initials_available?: number | null;
  id: Uuid;
  email: string;
  created_at: IsoDateTime;
  last_login_at: IsoDateTime | null;
};

export type ProjectTemplate =
  | "blank"
  | "landing"
  | "portfolio"
  | "blog"
  // V2 Phase A — runs as a Next.js + Drizzle dev container managed by the
  // orchestrator. Preview iframe points at the live container's dev_url
  // instead of the static /p/<slug> path.
  | "fullstack"
  // Base44-style: fixed entity-engine backend (DB + auth + CRUD out of the box)
  // + generative React frontend. Also a container-backed Next.js app.
  | "nextjs_entities"
  // Language-agnostic source (Python script, Go CLI, parser, …). NOT a website
  // and NOT container-backed — stored as files like a GitHub repo. The workspace
  // shows the «Код» tab + download/GitHub-push instead of a preview iframe.
  | "code"
  // Real-time app (messenger / chat / live feed / collab). Container-backed
  // Next.js on the `nextjs-realtime` substrate (SSE+Redis hub + membership ACL
  // + presence). Preview points at the live container, same as fullstack.
  | "realtime"
  | "max_miniapp"
  // Vite + React SPA, no backend (the interactive escape hatch). Container-backed
  // WEB stack → preview points at the live dev container and «Код» uses the
  // agent-step live tree, same as fullstack. Kept in sync with the backend
  // `Template` literal (schemas/project.py).
  | "spa"
  // Container-backed but NOT browser UIs — a Telegram bot (aiogram) and a FastAPI
  // service. Listed so `project.template` typechecks; the workspace treats them
  // like `code` (no web preview iframe).
  | "tgbot"
  | "api";

export type Project = {
  id: Uuid;
  owner_id: Uuid;
  name: string;
  slug: string;
  template: ProjectTemplate;
  /** BYO-VPS: цель деплоя проекта. null = наш хостинг (по умолчанию). */
  current_snapshot_id: Uuid | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
  design_preset_id?: string;
  design_preset_name?: string;
  /** B5+B6 — import-from-GitHub. "imported" when the project was cloned from an
   *  external repo; absent/null for organically created projects. Mirrors
   *  ProjectPublic.source (apps/api schemas/project.py). */
  source?: string | null;
  /** The GitHub URL the project was imported from, or null for organic projects. */
  external_repo_url?: string | null;
  /** Per-project toggle: when true, AI-emitted <img data-omnia-gen> tags are
   *  resolved to real images via gpt-image-1. Default true. */
  image_gen_enabled?: boolean;
  /** Thumbnail of the current snapshot (rendered preview PNG), or null until the
   *  first preview render lands. Shown as the project card's mini preview. */
  preview_url?: string | null;
  /** V4.1b/V4.2b — the project this one was forked ("Remix this") from, or
   *  null/absent for organically created projects. Drives the workspace remix
   *  lineage badge and the viral return-edge attribution. Mirrors
   *  ProjectPublic.forked_from (apps/api schemas/project.py). */
  forked_from?: Uuid | null;
  /** V4 #3 transitive remix lineage — the *name* and *slug* of the source this
   *  project was forked from, resolved server-side (apps/api get_project) so the
   *  remix badge can attribute it ("ремикс <name>") and link to /p/<slug>.
   *  null/absent for organic projects (and when the source was deleted). */
  forked_from_name?: string | null;
  forked_from_slug?: string | null;
};

export type Snapshot = {
  id: Uuid;
  project_id: Uuid;
  commit_sha: string;
  prompt_text: string | null;
  model_id: string | null;
  parent_id: Uuid | null;
  preview_url: string | null;
  is_rollback_target: boolean;
  created_at: IsoDateTime;
};

export type SnapshotWithFiles = Snapshot & {
  files: Record<string, string>;
};

export type MessageRole = "user" | "assistant" | "system";

/**
 * Element the user picked in the preview (select-mode), with their per-element
 * comment. Wire shape — mirrors apps/api schemas/message.py:SelectedElement.
 * The picker assigns a transient client id (see store/inspector.ts); it is not
 * part of this persisted/sent shape.
 */
export type SelectedElement = {
  selector: string;
  /** Short `tag#id.class` for the chip label. */
  label?: string | null;
  /** Truncated outerHTML — helps the model find the element in the source. */
  html?: string | null;
  /** Truncated visible text. */
  text?: string | null;
  /** Per-element instruction, e.g. "сделай красной". */
  comment?: string | null;
};

/** Approximate cost in rubles for this assistant message. Filled client-side
 * by `usePromptStream` from the `llm.done` event payload — not persisted in
 * the DB row (the wallet charge persists separately). Optional because
 * historical messages predating this field have no value. */
export type ReferenceImage = {
  id: Uuid;
  filename: string;
  mime_type: string;
  size_bytes: number;
  width: number;
  height: number;
  url: string;
};

export type FontRole = "all" | "heading" | "body" | "accent" | "ui" | "code";
export type FontAssetPublic = {
  id: Uuid;
  family: string;
  filename: string;
  sha256: string;
  size_bytes: number;
  weight: number;
  style: "normal" | "italic";
  source: "upload" | "fontsource";
  license: string | null;
};
export type FontSelection = { asset_id: Uuid; role: FontRole };
export type MessageFontSelection = FontAssetPublic & { role: FontRole };

export type Message = {
  id: Uuid;
  project_id: Uuid;
  snapshot_id: Uuid | null;
  role: MessageRole;
  content: string;
  /** A question or answer posted outside the generation flow. */
  chat_question?: boolean;
  model_id: string | null;
  tokens_in: number | null;
  tokens_out: number | null;
  /** Approximate ruble cost — set client-side from `llm.done` event payload. */
  cost_rub?: number | null;
  /** Select-mode context attached to a user message (for chat-history chips). */
  selected_elements?: SelectedElement[] | null;
  reference_images?: ReferenceImage[] | null;
  font_selections?: MessageFontSelection[] | null;
  /** Persisted agentic transcript — hydrated into the ["agent-steps",…] cache on
   *  history load so AgentTranscript re-renders after a reload. */
  agent_steps?: AgentStep[] | null;
  /** Durable run timestamps projected by message history for the elapsed timer. */
  generation_started_at?: IsoDateTime | null;
  generation_finished_at?: IsoDateTime | null;
  /** Durable outcome; prevents a rolled-back run from being labelled "ready". */
  generation_status?: GenerationRunStatus | null;
  generation_failure?: {
    code: string;
    message: string;
    retryable: boolean;
    remaining_work?: string[];
    draft_saved?: boolean;
  } | null;
  created_at: IsoDateTime;
};

export type ModelProvider =
  | "anthropic"
  | "openai"
  | "yandex"
  | "alibaba"
  | "sber"
  | "google";
export type ModelTag = "fast" | "quality" | "budget";

export type Model = {
  id: string;
  display_name: string;
  provider: ModelProvider;
  price_rub_per_1k_in: number;
  price_rub_per_1k_out: number;
  context_window: number;
  recommended_for: ModelTag[];
  /** Optional: whether the gateway has the provider key for this model. */
  available?: boolean;
};

export type Charge = {
  id: Uuid;
  message_id: Uuid | null;
  amount_rub: number;
  description: string;
  created_at: IsoDateTime;
};

export type HeroMediaPlanKind =
  | "static"
  | "product-demo"
  | "motion"
  | "video"
  | "cinematic";

export type HeroMediaFocusPreference =
  | "auto"
  | "product"
  | "interface"
  | "atmosphere"
  | "result";

export type HeroMediaMotionPreference =
  | "auto"
  | "calm"
  | "lively"
  | "cinematic";

export type HeroMediaAssetRole = "source" | "poster" | "clip";
export type HeroMediaAssetKind = "image" | "video";

export type HeroMediaAsset = {
  id: Uuid;
  project_id: Uuid;
  owner_id: Uuid;
  asset_role: HeroMediaAssetRole;
  media_kind: HeroMediaAssetKind;
  storage_url: string;
  storage_key: string | null;
  mime_type: string;
  original_filename: string | null;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  bytes_size: number | null;
  consent_confirmed: boolean;
  moderation_status: string;
  details: Record<string, unknown> | null;
  created_at: IsoDateTime;
};

export type HeroMediaShot = {
  label: string;
  purpose: string;
  primary_asset_index: number | null;
  secondary_asset_index: number | null;
  use_source_as_poster: boolean;
  still_prompt: string | null;
  motion_prompt: string | null;
  first_frame_prompt: string | null;
  last_frame_prompt: string | null;
};

export type HeroMediaDecision = {
  plan_kind: HeroMediaPlanKind;
  confidence: number;
  explanation: string;
  recommended_focus: string;
  recommended_tone: string;
  brand_fit_note: string;
  performance_note: string;
  accessibility_note: string;
  requires_confirmation: boolean;
  hero_headline: string;
  hero_subheadline: string;
  primary_cta_label: string;
  visual_style: string;
  storyboard: HeroMediaShot[];
};

export type HeroMediaPlan = {
  id: Uuid;
  project_id: Uuid;
  owner_id: Uuid;
  status: "draft" | "approved" | "rejected";
  input_prompt: string;
  business_type: string | null;
  style_preference: string | null;
  focus_preference: string | null;
  motion_preference: string | null;
  asset_ids: Uuid[];
  recommended_plan_kind: HeroMediaPlanKind;
  selected_plan_kind: HeroMediaPlanKind | null;
  plan: HeroMediaDecision;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
};

export type HeroMediaBundle = {
  mode: HeroMediaPlanKind;
  poster_url: string;
  video_url: string | null;
  headline: string;
  subheadline: string;
  primary_cta_label: string;
  explanation: string;
  html: string;
  css: string;
  js: string;
};

export type HeroMediaRender = {
  id: Uuid;
  project_id: Uuid;
  owner_id: Uuid;
  brief_id: Uuid;
  status: "queued" | "rendering" | "assembling" | "completed" | "failed";
  media_plan: HeroMediaPlanKind;
  status_detail: string | null;
  provider_summary: string | null;
  poster_asset_id: Uuid | null;
  video_asset_id: Uuid | null;
  applied_snapshot_id: Uuid | null;
  bundle: HeroMediaBundle | null;
  progress_log: {
    at: IsoDateTime;
    status: string;
    detail: string;
  }[];
  error: string | null;
  retry_count: number;
  created_at: IsoDateTime;
  started_at: IsoDateTime | null;
  finished_at: IsoDateTime | null;
  applied_at: IsoDateTime | null;
};

/** A font the in-preview picker can apply, from `GET /api/fonts`. */
export type FontOption = {
  family: string;
  category: string;
  google_fonts_url: string;
  css_stack: string;
};

/**
 * Direct style edit sent to `POST /api/projects/:id/style-patch`. `tokens` are
 * site-wide CSS-var changes; `elements` are per-selector color/font overrides.
 * Persisted as a snapshot (no LLM). Colors are hex; `font_family` must be a
 * family from `GET /api/fonts`.
 */
export type StylePatchPayload = {
  tokens: { var: string; value: string }[];
  elements: {
    selector: string;
    color?: string;
    background_color?: string;
    border_color?: string;
    font_family?: string;
    /** Hide the element (display:none) — the "remove element" action. */
    hidden?: boolean;
  }[];
};

/**
 * One of the 8 server-defined design presets, as served by
 * `GET /api/design-presets`. The onboarding quiz renders these as style/palette
 * cards (swatches from `palette`); picking one sets the project's preset via
 * `PUT /api/projects/:id/design-preset`.
 */
export type DesignPresetPublic = {
  id: string;
  name: string;
  one_liner: string;
  reference_url: string;
  /** HEX values keyed by role: bg, bg_alt, fg, muted, accent, border. */
  palette: Record<string, string>;
  fonts: Record<string, string>;
  hero_type: string;
  industries: string[];
};

export type WalletState = {
  balance_rub: number;
  recent_charges: Charge[];
  // First-N free generations remaining (wow-effect onboarding). Optional so a
  // stale backend response without the fields doesn't break the type.
  free_generations_left?: number;
  free_generation_limit?: number;
};

// How the server will handle a prompt turn (mirrors api PromptResponse.mode):
//   "build"   — full (re)generation of the page
//   "edit"    — surgical, scoped change (preserves the rest of the page)
//   "clarify" — no generation this turn; the server is asking questions first
export type TurnMode = "build" | "edit" | "clarify";

export type PromptResponse = {
  run_id: Uuid;
  message_id: Uuid;
  snapshot_id: Uuid | null;
  replayed?: boolean;
  run_status?: GenerationRunStatus;
  // Optional so a stale frontend reading an older API still type-checks; the
  // hook defaults a missing value to "build".
  mode?: TurnMode;
  // Progressive-discovery quick replies for a "clarify" turn: short tappable
  // chip answers to the streamed question, plus whether the free-text path
  // stays open. Absent / empty on build/edit turns. Optional → older API still
  // type-checks.
  choices?: string[];
  allow_custom?: boolean;
  // True when several chips can apply at once — the UI renders toggle chips + a
  // «Готово» button so the user picks a set in one turn (мультивыбор). Optional →
  // older API still type-checks; absent defaults to single-select.
  multi_select?: boolean;
  // Onboarding-popup framing (NORTH STAR pillar 2): the 1-based position of this
  // question and the planned batch size, so the workspace frames discovery as a
  // guided popup with a «Вопрос N из M» counter — plus the inferred niche label
  // for the framing banner. Absent on build/edit turns and the legacy
  // per-question path (no upfront plan → unknown total) → older API type-checks.
  question_index?: number | null;
  question_total?: number | null;
  niche?: string | null;
  // Onboarding LIVE-causality (pillar 2 — «вас услышали»): short «✓ …» recap
  // chips of the answers gathered so far. Absent on the first question and on
  // build/edit turns → older API still type-checks.
  recap?: string[] | null;
  // Onboarding LIVE design-preview (NORTH STAR pillars 2×3 — «покажи ЧТО
  // построим»): resolved design tokens the gathered answers steer toward, so the
  // popup paints a live mini-hero that morphs on every answer instead of only
  // echoing words. Absent on the first question and on build/edit turns → older
  // API still type-checks. Mirrors api chip_pixel_gate.spec_preview's payload.
  design_preview?: DesignPreview | null;
  // Upfront onboarding SURVEY (owner 2026-06-19 — «несколько вопросов сразу»): on
  // the FIRST discovery turn of a web build the server returns the WHOLE planned
  // batch (+ a clickable palette question) so the workspace shows ONE popup form
  // instead of a chat turn per question. Absent on code builds, follow-up turns,
  // and build/edit turns → older API still type-checks.
  survey?: SurveyQuestion[] | null;
  // Async onboarding (2026-07-01): true when the server deferred the slow
  // question-planning out of the request (Opus ~60-70s > the 30s client budget).
  // The assistant turn streams a short placeholder now; the real `survey` arrives
  // over the WebSocket (`onboarding.survey`) when ready. Absent/false on every
  // other turn → older API still type-checks.
  survey_pending?: boolean;
};

export type GenerationRunStatus =
  | "pending"
  | "queued_for_capacity"
  | "running"
  | "cancel_requested"
  | "cancelled"
  | "completed"
  | "failed";

export type GenerationRecoveryView = {
  version: 1;
  phase: "working" | "repairing" | "waiting_dependency" | "reconciling" | "verifying" | "needs_input";
  last_verified_action: string | null;
  reason: string | null;
  next_check_at: IsoDateTime | null;
  attempt_seq: number;
};

export type GenerationAcceptanceView = {
  run_id: Uuid;
  assistant_message_id: Uuid | null;
  snapshot_id: Uuid | null;
  accepted_at: IsoDateTime | null;
  current_request_complete: boolean;
};

export type GenerationContinuationReference = {
  run_id: Uuid;
  assistant_message_id: Uuid;
  expected_snapshot_id: Uuid | null;
};

export type GenerationRun = {
  id: Uuid;
  project_id: Uuid;
  assistant_message_id: Uuid | null;
  status: GenerationRunStatus;
  response_mode: TurnMode | null;
  created_at: IsoDateTime;
  started_at: IsoDateTime | null;
  finished_at: IsoDateTime | null;
  recovery?: GenerationRecoveryView | null;
  recovery_unavailable?: boolean;
  acceptance?: GenerationAcceptanceView | null;
  continuation?: GenerationContinuationReference | null;
};

// One question in the upfront onboarding survey popup (owner 2026-06-19).
// `kind: "text"` → chips + free-text «Другое» (DiscoveryChips); `kind: "palette"`
// → clickable preset swatches carried in `options`.
export type SurveyQuestion = {
  message: string;
  kind: "text" | "palette";
  choices: string[];
  allow_custom: boolean;
  multi_select: boolean;
  // For kind === "palette": selectable presets — {id, name, one_liner, bg, accent}.
  options: { id: string; name: string; one_liner: string; bg: string; accent: string }[];
};

// Resolved design tokens for the onboarding live-preview mini-hero (pillars 2×3).
// Each axis is optional/nullable — the popup only paints what the user has
// decided so far (an undecided axis falls back to the UI's own neutral).
export type DesignPreview = {
  // Concrete accent HEX (e.g. "#AA3EDA"), or null until a colour family is picked.
  accent?: string | null;
  // The accent colour family name (e.g. "violet"), or null.
  accent_family?: string | null;
  // Dark canvas (true) / light canvas (false), or null when theme is undecided.
  dark_mode?: boolean | null;
  // Canonical tone token (premium / friendly / playful / minimal / corporate).
  tone?: string | null;
  // Canonical section keys the build will include (catalog / testimonials / …).
  sections?: string[] | null;
};

export type ApiErrorCode =
  | "design_allowance_exhausted"
  | "design_request_in_progress"
  | "validation_failed"
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "reference_images_expired"
  | "rate_limited"
  | "wallet_empty"
  | "generation_draining"
  | "model_unavailable"
  | "unavailable"
  | "internal_error"
  | "conflict"
  | "operation_conflict"
  // Why a prompt was refused with 409. Only `generation_active` means "a build
  // is already running"; the rest are ordinary refusals with their own text.
  | "generation_active"
  | "project_busy"
  | "restoration_active"
  | "idempotency_conflict"
  | "source_changed"
  // V2 — surfaced from apps/api/services/orchestrator_client.
  | "orchestrator_unavailable"
  | "orchestrator_rejected"
  // GitHub export — apps/api/src/yleum_api/routers/github.py.
  | "github_not_connected"
  | "github_state_invalid"
  | "github_state_expired"
  | "github_unavailable"
  | "project_empty"
  | "max_integration_not_found"
  | "max_token_invalid"
  | "max_bot_already_bound"
  | "max_bot_binding_busy"
  | "max_api_unavailable"
  | "max_project_required"
  | "max_deploy_required"
  | "max_webhook_failed"
  | "integration_not_found"
  | "integration_credentials_invalid"
  | "integration_credentials_corrupted"
  | "integration_provider_unavailable"
  | "integration_connection_failed"
  | "max_registration_required"
  | "email_verification_required"
  | "phone_verification_required"
  | "phone_invalid"
  | "phone_delivery_unavailable"
  | "phone_rate_limited"
  | "phone_already_registered"
  | "code_invalid"
  | "code_expired"
  | "code_attempts_exceeded"
  | "legal_acceptance_required"
  | "legal_version_outdated"
  | "account_unavailable"
  | "billing_account_not_found"
  | "email_delivery_unavailable"
  | "token_invalid"
  | "payments_unavailable"
  | "payment_provider_unavailable"
  | "invalid_webhook"
  | "subscription_already_active"
  | "subscription_checkout_in_progress"
  | "subscription_plan_not_purchasable"
  | "subscription_consent_required"
  | "subscription_auto_renew_unavailable"
  | "subscription_management_unavailable"
  | "subscription_entitlement_required"
  // A numeric plan limit is used up (projects, publish slots, always-on slots).
  // `details` = {entitlement, limit, used, plan_code, plan_version}; see
  // `describeApiError` in lib/api/errors.ts for the user-facing text.
  | "entitlement_exceeded"
  | "refund_unavailable"
  | "refund_balance_used"
  // Вход через VK ID / Яндекс ID — apps/api/src/yleum_api/routers/auth_oauth.py.
  | "oauth_provider_unavailable"
  | "oauth_state_invalid"
  | "oauth_exchange_failed"
  | "oauth_email_required"
  | "oauth_ticket_invalid";

export type MaxIntegration = {
  eligible: boolean;
  connected: boolean;
  status: "disconnected" | "verified" | "active" | "error";
  bot_id: string | null;
  bot_name: string | null;
  bot_username: string | null;
  app_url: string | null;
  webhook_url: string | null;
  deep_link: string | null;
  last_error: string | null;
  verified_at: IsoDateTime | null;
  launch_verified_at?: IsoDateTime | null;
  published_at: IsoDateTime | null;
};

export type IntegrationCategory =
  | "ai"
  | "payments"
  | "restaurant"
  | "crm"
  | "inventory"
  | "analytics"
  | "booking"
  | "delivery";

export type IntegrationField = {
  key: string;
  label: string;
  placeholder: string;
  help: string;
  secret: boolean;
  required: boolean;
};

export type IntegrationProvider = {
  key: string;
  name: string;
  category: IntegrationCategory;
  description: string;
  capabilities: string[];
  fields: IntegrationField[];
  available: boolean;
  recommended: boolean;
  requirement: string | null;
  docs_url: string;
  oauth_supported: boolean;
  oauth_available: boolean;
  connection_mode: "oauth" | "credentials" | "partner" | "platform";
  enabled?: boolean;
};

export type AppIntegration = {
  id: Uuid;
  provider: string;
  status: "active" | "error";
  auth_mode: "credentials" | "oauth" | "connector";
  account_scoped: boolean;
  bound_to_project: boolean;
  binding_status: "ready" | "needs_setup" | "error" | null;
  binding_config: Record<string, unknown>;
  account_label: string | null;
  public_config: Record<string, string>;
  capabilities: string[];
  configured_fields: string[];
  last_error: string | null;
  verified_at: IsoDateTime | null;
  last_checked_at: IsoDateTime | null;
  created_at: IsoDateTime;
  updated_at: IsoDateTime;
};

export type IntegrationCatalog = {
  providers: IntegrationProvider[];
  connections: AppIntegration[];
  nutrition_ai_enabled?: boolean;
  aitunnel_ai_enabled?: boolean;
  recommended_pack: {
    key: string;
    title: string;
    description: string;
    provider_keys: string[];
    bound_count: number;
    reusable_count: number;
  };
};

/** Позиция каталога: товар, услуга, сеанс или урок. Кроме названия всё необязательно. */
export type MaxContentItem = {
  id: string;
  title: string;
  /** Раздел каталога («Женское», «Стрижки»); "" — без раздела. */
  category: string;
  description: string;
  price: string;
  availability: MaxContentAvailability;
  /** Варианты выбора: размеры, объёмы, длительности. */
  options: string[];
  /** Публичный https-адрес фото (загружается через /max/content-image) или "". */
  image_url: string;
  action_label: string;
  active: boolean;
};

export type MaxContentAvailability = "in_stock" | "on_request" | "out_of_stock";

export type MaxContentDelivery<State extends string = "applied" | "pending" | "unknown" | "not_published" | "blocked" | "deferred" | "not_created"> = {
  state: State;
  desired_config_version: number;
  controller_config_version: number | null;
  confirmed_config_version: number | null;
  checked_at: IsoDateTime | null;
  reason: string | null;
};

/** Persisted delivery evidence, reconstructed by GET after refresh. */
export type MaxProjectContent = {
  project_id: Uuid;
  config_version: number;
  content: MaxContentItem[];
  saved: { state: "saved"; config_version: number };
  public: MaxContentDelivery<"applied" | "pending" | "unknown" | "not_published" | "blocked">;
  preview: MaxContentDelivery<"applied" | "pending" | "deferred" | "unknown" | "not_created">;
};

export type ManagementModule = "catalog" | "orders" | "leads" | "bookings";

export type MaxProjectConfigPayload = {
  management_modules?: ManagementModule[] | null;
  app_name: string;
  app_type: "loyalty" | "catalog" | "booking" | "event" | "education" | "custom";
  summary: string;
  audience: string;
  primary_action: string;
  features: string[];
  style: "brand" | "clean" | "bright";
  brand_colors: string;
  content: MaxContentItem[];
  // Display name for the app's own documents only — never requisites.
  operator: {
    legal_name: string;
  };
  support: {
    email: string | null;
    response_time: string;
  };
  legal: {
    age_rating: "0+" | "6+" | "12+" | "16+" | "18+";
    has_sales: boolean;
    has_user_content: boolean;
    marketing_notifications: boolean;
    personal_data_consent: boolean;
    // The owner's own privacy policy (https); the generated page then links to it.
    policy_url: string;
    policy_text?: string;
    terms_accepted: boolean;
  };
  max_url_attached: boolean;
};

export type MaxProjectConfig = {
  project_id: Uuid;
  config_version: number;
  config: MaxProjectConfigPayload;
  synced_snapshot_id: Uuid | null;
  updated_at: IsoDateTime | null;
  application_mode?: "source" | "runtime";
};

export type MaxReadiness = {
  ready_to_launch: boolean;
  progress: number;
  max_url_bot_id?: string | null;
  publication_migration?: {
    status: "verification_required" | "identity_unconfirmed";
    snapshot_id: string | null;
    source_revision: string | null;
    execution_available: false;
    required_evidence: "bound_catalog_diff_and_verified_backup";
  } | null;
  items: {
    id: string;
    label: string;
    done: boolean;
    blocking: boolean;
    action: string | null;
  }[];
};

export type PublicationMigration = {
  operation_id: string;
  project_id: string;
  snapshot_id: string;
  state: "preparing" | "prepared" | "applying" | "reconciling" | "applied" | "failed" | "stale" | "blocked";
  plan_sha256: string | null;
  fields: { table: string; name: string; type: string }[];
  tables?: string[];
  backup_verified: boolean;
  error_code: string | null;
  expires_at: string | null;
  effect_possible: boolean;
};

export type MaxPreviewSession = {
  url: string;
  expires_at: IsoDateTime;
};

export type CostBreakdown = {
  confirmed: { calls: number; cost_rub: string };
  estimated: { calls: number; cost_rub: string };
  unknown: { calls: number; cost_rub: string };
};

export type MaxUsage = {
  total_cost_rub: number;
  run_cost_rub: number;
  total_cost_breakdown?: CostBreakdown | null;
  run_cost_breakdown?: CostBreakdown | null;
  run_id: Uuid | null;
  run_status: string | null;
  stages: {
    id: string;
    label: string;
    cost_rub: number;
    calls: number;
    cost_breakdown?: CostBreakdown | null;
    tokens_in: number;
    tokens_out: number;
    cache_read_tokens: number;
    cache_write_tokens: number;
    retries: number;
  }[];
};

// === GitHub OAuth + Push (apps/api/src/yleum_api/schemas/github.py) ===

export type GithubStatus = {
  connected: boolean;
  login: string | null;
};

export type GithubConnectResponse = {
  authorize_url: string;
};

export type GithubPushRequest = {
  /** Имя репозитория. Должно матчить /^[A-Za-z0-9._-]+$/, max 100. */
  repo_name: string;
  /** По умолчанию приватный — безопасно для сгенерённого AI кода. */
  private?: boolean;
  /** Описание репо, max 350. */
  description?: string;
};

export type GithubPushResponse = {
  repo_url: string;
  full_name: string;
};

/** V2 — full-stack runtime state, returned by /api/projects/:id/runtime*. */
export type RuntimeState =
  | "provisioning"
  | "running"
  | "paused"
  | "stopped"
  | "failed";

export type RuntimeStatus = {
  state: RuntimeState;
  container_name: string | null;
  port: number | null;
  dev_url: string | null;
  last_active_at: IsoDateTime | null;
  hibernate_after_seconds: number | null;
  keep_alive: boolean;
};

export type DeployPhase =
  | "idle"
  | "queued"
  | "building"
  | "pushing"
  | "swapping"
  | "cancelling"
  | "cancelled"
  | "done"
  | "failed";

export type DeployProgress = {
  bytes_done: number;
  bytes_total: number | null;
  files_done: number | null;
};

export type DeployStage = {
  stage: string;
  started_at: string | null;
  finished_at: string | null;
  elapsed_ms: number | null;
  bytes_done?: number | null;
  bytes_total?: number | null;
};

export type ActivePublication = {
  release_id: string;
  snapshot_id: Uuid;
  commit_sha: string;
  prod_url: string;
  finished_at: IsoDateTime | null;
};

export type DeployStatus = {
  run_id: string | null;
  snapshot_id?: Uuid | null;
  commit_sha?: string | null;
  phase: DeployPhase;
  started_at: IsoDateTime | null;
  finished_at: IsoDateTime | null;
  prod_url: string | null;
  /** Absent on older controllers; null means no accepted active publication. */
  active_publication?: ActivePublication | null;
  image_tag: string | null;
  error: string | null;
  detail: string | null;
  target_label: string | null;
  target_id: string | null;
  can_cancel: boolean;
  logs: string[];
  /** format_version 2 (P01): durable substages, heartbeat and metrics; absent = older controller. */
  format_version?: number;
  stage?: string | null;
  stage_started_at?: IsoDateTime | null;
  heartbeat_at?: IsoDateTime | null;
  progress?: DeployProgress | null;
  stages?: DeployStage[];
  metrics?: Record<string, number>;
  error_stage?: string | null;
  reason_code?: string | null;
};

export type ApiErrorBody = {
  error: {
    code: ApiErrorCode;
    message: string;
    details?: Record<string, unknown>;
  };
};

/**
 * Multipass pipeline stage names. Mirrors the constants emitted by
 * `apps/api/src/yleum_api/services/multipass_generator.py` — keep in sync.
 */
export type MultipassStage =
  | "skeleton"
  | "content"
  | "visual"
  | "assembly"
  // Freeform pipeline stages, in order, on the same llm.pass channel:
  // art_director/writer (art_director_writer.py) then the two post-writer
  // stages emitted by the orchestrator (messages.py): images, judge.
  | "art_director"
  | "writer"
  | "images"
  | "judge";

/**
 * Client-side aggregate of `llm.pass` events for one assistant message.
 * Lives in React Query cache under key `["passes", projectId, messageId]`,
 * so `ChatMessage` re-renders the progress bar reactively without a Zustand
 * store. Cleared on `llm.done` / `llm.error`.
 */
export type AgentToolDiagnostic = {
  call_id: Uuid;
  state: "started" | "succeeded" | "failed" | "skipped" | "cancelled" | "unknown";
  reason_code?: string;
  command_family?: string;
  missing_executable?: string;
  elapsed_ms?: number;
  exit_code?: number;
  timings_ms?: Partial<Record<"dispatch" | "workspace_sync" | "reader_wait" | "total", number>>;
  reconciled?: boolean;
};

/**
 * One step in the agentic builder's live transcript (see the `agent.step` WS
 * event). Accumulated per assistant message in React Query cache under
 * `["agent-steps", projectId, messageId]` and rendered by `AgentTranscript` as
 * a Claude-Code-style step list while the agent works.
 */
export type AgentStep = {
  /** Stable per-record identity; older compatibility rows may omit it. */
  eventId?: string;
  runId?: Uuid;
  /** Durable event order; legacy publication supplies identity without a sequence. */
  seq?: number;
  /** Server cumulative count for this run, independent of retained history size. */
  actionCount?: number;
  historyTruncated?: boolean;
  step: number | null;
  kind: "step" | "escalate" | "stalled" | "retry" | "heartbeat"
    | "checkpoint" | "continuation" | "tool" | "provider_error";
  action: string;
  path: string;
  operationId?: Uuid;
  /** Client projection of one durable tool call, not an extra agent action. */
  toolLifecycle?: "started" | "heartbeat" | "finished";
  /** Preserve the original row position while its latest observation advances seq. */
  orderSeq?: number;
  /** Raw tool name (write_file/build/…) for icon selection. */
  tool?: string;
  /** Сколько одинаковых событий схлопнулось в эту строку при сборке ленты.
   *  Поле клиентское: сервер его не присылает, оно появляется в кэше. */
  repeatedCount?: number;
  /** What the step did inside — content/output preview, shown on drill-in. */
  detail?: string;
  /** true/false = actual completion; null/absent = no confirmed execution. */
  ok?: boolean | null;
  skipped?: boolean;
  tool_diagnostic?: AgentToolDiagnostic;
  /** When the diagnostic event was committed to the generation journal. */
  recordedAt?: IsoDateTime;
};

export type PassProgress = {
  current: MultipassStage | null;
  /**
   * Model working the current stage (e.g. "kimi-k2.6-thinking" / "deepseek-v4-pro"),
   * when the backend reports it on the active stage's `start` event. Null between
   * stages. Drives human narration ("Claude · композиция героя") in the build UI.
   */
  currentModel: string | null;
  completed: MultipassStage[];
};

/**
 * V3.10a — structured art-director brief delivered live (see the `omnia:brief`
 * event below). Cached per-message by usePromptStream and read by
 * StreamingPreviewFrame to narrate the design as it builds.
 */
export type StreamBrief = {
  palette: Record<string, string>;
  fonts: { display?: string; text?: string };
  motion: string;
  sections: Array<{ id: string; name: string }>;
};

export type GenerationEventEnvelope = {
  event_id: Uuid;
  run_id: Uuid;
  seq: number;
  type: string;
  data: Record<string, unknown>;
};

/** WebSocket events on /api/ws/projects/:id (server → client). */
export type WsEvent =
  | { type: "generation.event"; data: GenerationEventEnvelope }
  | {
      type: "generation.replay.complete";
      data: { run_id: Uuid; high_water: number };
    }
  | { type: "snapshot.created"; data: { snapshot: Snapshot } }
  | {
      type: "preview.ready";
      data: { snapshot_id: Uuid; preview_url: string };
    }
  | {
      type: "llm.chunk";
      // `seq` — monotonic per-message counter (added for the resumable stream).
      // Lets the client dedup buffered vs live deltas and detect gaps after a
      // reconnect. Optional: pre-resumable backends omit it (treated as a plain
      // append, same as before).
      data: { message_id: Uuid; delta: string; seq?: number };
    }
  | {
      // Resumable stream: on (re)connect the server replays the cumulative
      // content of an in-flight generation as one frame, so a page refresh
      // mid-build no longer freezes the preview. Client replaces content and
      // resumes appending live deltas from `seq` onward (see usePromptStream).
      type: "stream.sync";
      data: { message_id: Uuid; content: string; seq: number };
    }
  | {
      // Live image drop-in: one event per generated picture as it resolves, so
      // the streaming preview swaps it into its frame in real time (instead of
      // every image appearing at once on the final snapshot). `idx` is the
      // image's position among index.html's data-omnia-gen <img> tags.
      type: "image.resolved";
      data: { message_id: Uuid; idx: number; url: string };
    }
  | {
      type: "llm.done";
      data: {
        message_id: Uuid;
        tokens_in: number;
        tokens_out: number;
        cost_rub: number;
      };
    }
  | { type: "llm.error"; data: { message_id: Uuid; error: string } }
  | {
      type: "generation.cancel_requested";
      data: { run_id: Uuid; message_id: Uuid | null };
    }
  | {
      type: "generation.cancelled";
      data: { run_id: Uuid; message_id: Uuid };
    }
  | {
      // App build/runtime failure surfaced as a chat card (messages.py +
      // services/app_errors.py). The card content itself is persisted into the
      // assistant message as an `<app-error …>` block; this event just tells the
      // client to refetch so it appears live without a manual reload.
      type: "app.error";
      data: { message_id: Uuid; category: string; title: string };
    }
  | {
      // Async onboarding (2026-07-01): the first-turn question batch was planned
      // out of band (Opus ~60-70s > the 30s POST budget) and arrives here. The
      // client stashes `survey` under ["onboarding-survey", projectId] — the same
      // cache key the synchronous HTTP path uses — so ChatPanel opens the popup.
      type: "onboarding.survey";
      data: {
        message_id: Uuid;
        survey: SurveyQuestion[];
        question_index?: number | null;
        question_total?: number | null;
        niche?: string | null;
      };
    }
  | {
      // Phase B.3 — multipass progress. Backend (multipass_generator.py)
      // emits start+end events for each of skeleton/content/visual/assembly
      // so the chat UI can show "Шаг 2/4: Контент" while the cheap model
      // crunches through the focused passes.
      type: "llm.pass";
      data: {
        message_id: Uuid;
        pass: MultipassStage;
        stage: "start" | "end";
        // Which model is working this stage (art-director / writer / judge).
        // Present on `start` for freeform stages (messages.py forwards it from
        // art_director_writer); enables human narration in the build UI.
        model?: string;
      };
    }
  | {
      // V3.10a — the art-director brief surfaced as a live event. The backend
      // (art_director_writer.parse_brief) extracts palette HEX / fonts / motion
      // signature / section list from the Pass-1 brief and fans it out before
      // llm.done, so the streaming preview can narrate the design reasoning
      // ("выбираю тёплую палитру… компоную герой") as the page is born (V3.10).
      type: "omnia:brief";
      data: {
        message_id: Uuid;
        palette: Record<string, string>;
        fonts: { display?: string; text?: string };
        motion: string;
        sections: Array<{ id: string; name: string }>;
      };
    }
  | { type: "wallet.updated"; data: { balance_rub: number } }
  // V2 runtime/deploy events. The api router broadcasts these from the
  // orchestrator (Phase A — only `started` and `progress` may fire for now;
  // the rest land once orchestrator's hibernate/health loops are wired in).
  | { type: "runtime.started"; data: { runtime: RuntimeStatus } }
  | { type: "runtime.stopped"; data: { runtime: RuntimeStatus } }
  | { type: "runtime.crashed"; data: { error: string } }
  | { type: "deploy.progress"; data: { deploy: DeployStatus } }
  | { type: "deploy.done"; data: { deploy: DeployStatus } }
  | { type: "deploy.failed"; data: { error: string } }
  | {
      type: "hero-media.updated";
      data: {
        render_id: Uuid;
        status: "queued" | "rendering" | "assembling" | "completed" | "failed";
        status_detail?: string | null;
        retry_count?: number;
        progress_log?: {
          at: IsoDateTime;
          status: string;
          detail: string;
        }[];
        error?: string | null;
      };
    }
  | {
      // Agentic builder transcript (messages.py `_agent_emit`). One event per
      // loop step so the chat renders a live Claude-Code-style step list (tool +
      // path). `kind` separates a normal tool step from escalate/stalled/retry
      // signals. Cached per-message under ["agent-steps", projectId, messageId].
      type: "agent.step";
      data: {
        message_id: Uuid;
        eventId?: Uuid;
        runId?: Uuid;
        seq?: number;
        actionCount?: number;
        historyTruncated?: boolean;
        step: number | null;
        kind: AgentStep["kind"];
        action: string;
        path: string;
        tool?: string;
        detail?: string;
        ok?: boolean | null;
        skipped?: boolean;
        tool_diagnostic?: AgentToolDiagnostic;
        recordedAt?: IsoDateTime;
      };
    };

export type WsEventType = WsEvent["type"];

// === Exe-build (Task 9) ===

/**
 * Lifecycle of a Windows .exe build triggered by «Собрать .exe».
 * Matches the exe.* event types emitted by the orchestrator over the project WS.
 */
export type ExeBuildStage =
  | "idle"      // not started (or reset after terminal state)
  | "starting"  // POST sent, waiting for first exe.* event
  | "build"     // exe.stage received — PyInstaller running
  | "heal"      // exe.heal received — doctor patching dependencies
  | "ready"     // exe.ready received — artefacts available for download
  | "failed";   // exe.failed received — unrecoverable error

/**
 * Payload of the terminal `exe.ready` WS event.
 * `setup_url` / `exe_url` are api-relative paths (e.g.
 * `/api/projects/<id>/exe/<build_id>/setup`) — cookie-authed same-origin
 * GETs so `<a href={…} download>` works without any fetch/blob dance.
 */
export interface ExeReadyData {
  build_id: string;
  /** Inno Setup installer — always present on success. */
  setup_url: string;
  /** Portable single-file .exe — may be null when the build only produced an installer. */
  exe_url: string | null;
  /** Human-readable artefact name (e.g. "MyApp-1.0-setup.exe"). */
  name: string;
  /** Installer file size in bytes (for the «N МБ» label). */
  size: number;
}

/** Durable, permanently numbered accepted-message version; independent of technical snapshots. */
export interface ProjectVersion {
  id: string;
  number: number;
  project_id: string;
  source_message_id?: string | null;
  generation_run_id?: string | null;
  snapshot_id: string | null;
  commit_sha: string | null;
  prompt_text: string | null;
  model_id: string | null;
  created_at: string;
  status: "queued" | "running" | "ready" | "failed" | "cancelled" | "unchanged";
  preview_status: "pending" | "ready" | "failed" | "missing";
  previews: VersionPreviewImage[];
  is_current: boolean;
  can_restore: boolean;
}

export interface VersionPreviewImage {
  reconstructed?: boolean;
  url: string;
  width: number;
  height: number;
  route: string;
}

export interface ProjectVersionPage {
  versions: ProjectVersion[];
  next_cursor: number | null;
}
