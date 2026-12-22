import type { Frontend } from "@/lib/max-module-visual/react-frontend";
import type { ComposerSelection, ModuleId } from "@/lib/max-composer";
import type { LayoutSpec } from "@/lib/max-module-visual/json-layout";
import type {
  FormBlock, HomeBlock, ScreenBlock, VisualActionArt, VisualArtwork, VisualCard, VisualComponent, VisualDirection, VisualFormStep, VisualStyle,
} from "@/lib/max-module-visual/interface-visual";
import { apiFetch } from "./client";
import type { RestoreOperation } from "./restorations";
import type { MaxPreviewSession } from "./types";

export type ModuleProject = {
  id: string;
  name: string;
  composition: ComposerSelection;
  state: "pending" | "preparing" | "capacity" | "interrupted" | "failed" | "ready";
  snapshot_id?: string | null;
};

const root = "/api/max/module-projects";
const path = (id: string) => `${root}/${encodeURIComponent(id)}`;
export type LiveManagement = {
  state: "not_published" | "ready" | "requires_update" | "unavailable";
  publication_id: string | null;
  public_url: string | null;
  max_url: string | null;
  admin_count: number | null;
  desktop_available?: boolean;
};

export function getLiveManagement(id: string, signal?: AbortSignal) {
  return apiFetch<LiveManagement>(`${path(id)}/live-management`, { signal, cache: "no-store" });
}

export type LiveOverview = {
  orders: { submitted: number; ready: number } | null;
  catalog: { total: number; empty: number; hidden: number } | null;
  bookings: { service: string; specialist: string; starts: string; zone: string }[] | null;
  resources: { name: string; quantity: number; starts: string; ends: string }[] | null;
};

export function getLiveOverview(id: string, publication: string, signal?: AbortSignal) {
  const query = new URLSearchParams({ publication_id: publication });
  return apiFetch<LiveOverview>(path(id) + "/live-management/overview?" + query, { signal, cache: "no-store" });
}

export function loginLiveDesktop(id: string, publication_id: string, code: string) {
  return apiFetch<{ ticket: string }>(path(id) + "/live-management/desktop", {
    method: "POST", json: { publication_id, code }, cache: "no-store", timeoutMs: 30_000,
  });
}

export function confirmLiveAdmin(id: string, input: { publication_id: string; code: string; operation_id: string }) {
  return apiFetch<{ publication_id: string; admin_count: number }>(`${path(id)}/live-management/admin-link`, {
    method: "POST", json: input, timeoutMs: 55_000,
  });
}

export type LiveAdmin = { reference: string; display_name: string | null; id_suffix: string };
export type LiveAdmins = { publication_id: string; admins: LiveAdmin[]; next_cursor: string | null };
export function getLiveAdmins(id: string, publication: string, cursor: string | null, signal?: AbortSignal) {
  const params = new URLSearchParams({ publication_id: publication });
  if (cursor) params.set("cursor", cursor);
  return apiFetch<LiveAdmins>(`${path(id)}/live-management/admins?${params}`, { signal, cache: "no-store" });
}
export function revokeLiveAdmin(id: string, input: { publication_id: string; operation_id: string; reference: string }) {
  return apiFetch<{ publication_id: string; admin_count: number }>(`${path(id)}/live-management/admins/revoke`, {
    method: "POST", json: input, timeoutMs: 55_000,
  });
}
export const moduleAppearanceFontsPath = `${root}/appearance/fonts/appearance.css`;

export const moduleProjectQueryKey = (id: string) => ["max-module-project", id] as const;

export type ModuleAppearanceSelection = { palette_id?: string | null; typography_id?: string | null };
export type ModuleCustomColors = { accent: string; surface: string };
export type ModuleProjectAppearance = ModuleAppearanceSelection & { custom_colors?: ModuleCustomColors | null };

export type ModulePalette = {
  id: string;
  name: string;
  colors: { primary: string; background: string; highlight?: string | null };
  tokens: Record<"primary" | "on_primary" | "background" | "surface" | "text" | "muted" | "border" |
    "banner" | "on_banner" | "selection" | "on_selection", string>;
};

export type ModuleTypography = {
  id: string;
  heading: string;
  body: string;
  heading_stack: string;
  body_stack: string;
  heading_scale: number;
};

export type ModuleAppearanceCatalog = { palettes: ModulePalette[]; typography: ModuleTypography[]; font_stylesheet: string };

export function moduleAppearanceCatalogQuery() {
  return {
    queryKey: ["max-module-appearance-catalog"] as const,
    queryFn: ({ signal }: { signal: AbortSignal }) => apiFetch<ModuleAppearanceCatalog>(`${root}/appearance/catalog`, { signal }),
    staleTime: 15 * 60_000,
    retry: false,
  };
}

export function createModuleProject(input: {
  name: string;
  request_id: string;
  composition: ComposerSelection;
  appearance?: ModuleProjectAppearance;
  home_title?: string;
  home_description?: string;
}) {
  return apiFetch<ModuleProject>(root, { method: "POST", json: input });
}

export function getModuleProject(id: string, signal?: AbortSignal) {
  return apiFetch<ModuleProject>(path(id), { cache: "no-store", signal });
}

export function installModuleProject(id: string) {
  return apiFetch<ModuleProject>(`${path(id)}/install`, { method: "POST" });
}

export function openModulePreview(id: string) {
  return apiFetch<MaxPreviewSession>(`${path(id)}/preview`, { method: "POST", timeoutMs: 65_000 });
}

export type ModuleCatalogPage = {
  items: { id: string; name: string; description: string; price_minor: number; in_stock: number; category?: string; photo?: string; bookable?: boolean; kind?: "product" | "service" | null }[];
  next_cursor: string | null;
};

export function getModuleCatalog(id: string, after: string | null, signal?: AbortSignal) {
  const query = after ? `?after=${encodeURIComponent(after)}` : "";
  return apiFetch<ModuleCatalogPage>(`${path(id)}/catalog${query}`, { cache: "no-store", signal });
}

export function getModuleUpdate(id: string, signal?: AbortSignal, target: "composition" | "interface" = "composition") {
  const suffix = target === "interface" ? "interface/update" : "updates/latest";
  return apiFetch<RestoreOperation | null>(`${path(id)}/${suffix}`, { cache: "no-store", signal });
}

export function prepareModuleUpdate(id: string, input: {
  request_id: string; expected_snapshot_id: string; composition: ComposerSelection;
}) {
  return apiFetch<RestoreOperation>(`${path(id)}/updates`, { method: "POST", json: input, timeoutMs: 65_000 });
}

export function actOnModuleUpdate(id: string, operation: RestoreOperation, action: "apply" | "cancel") {
  const json = action === "apply"
    ? { expected_snapshot_id: operation.base_draft_snapshot_id, report_revision: operation.report?.revision }
    : undefined;
  return apiFetch<RestoreOperation>(`${path(id)}/updates/${operation.id}/${action}`, {
    method: "POST", json, timeoutMs: 45_000,
  });
}

export type ModuleTheme = ModuleAppearanceSelection & {
  accent: string; surface: string; radius: 4 | 8 | 12 | 16 | 20; font: "system" | "sans" | "serif";
  legacy?: "none" | "colors" | "font" | "both";
};
export type ModuleCatalogChoices = { palette_ids: string[]; typography_ids: string[] };

export type ModuleThemeState = {
  theme: ModuleTheme;
  version: number;
  supports_catalog?: boolean;
  catalog_status?: "legacy" | "supported" | "needs_update" | "unavailable";
  catalog_choices?: ModuleCatalogChoices;
};

export function legacyThemeAxes(theme: ModuleTheme) {
  const { legacy = "both" } = theme;
  return { colors: legacy === "both" || legacy === "colors", font: legacy === "both" || legacy === "font" };
}

export type AssistantProfile = { provider: "aitunnel" | "llmgw"; model: string; instructions: string; enabled: boolean };
export type AssistantSettings = { profile: AssistantProfile | null; key_saved: boolean };

export function getModuleTheme(id: string, signal?: AbortSignal) {
  return apiFetch<ModuleThemeState>(`${path(id)}/theme`, { cache: "no-store", signal });
}

export function moduleThemeQuery(id: string) {
  return {
    queryKey: ["max-module-theme", id] as const,
    queryFn: ({ signal }: { signal: AbortSignal }) => getModuleTheme(id, signal),
  };
}
export function saveModuleTheme(id: string, state: Pick<ModuleThemeState, "theme" | "version">) {
  return apiFetch<Pick<ModuleThemeState, "theme" | "version">>(`${path(id)}/theme`, { method: "PUT", json: state });
}

// Both editors allow one corrective call after the first 250-second model call.
const designTimeoutMs = 540_000;

export function suggestModuleTheme(id: string, brief: string, requestId: string) {
  return apiFetch<ModuleTheme>(`${path(id)}/theme/suggest`, {
    method: "POST", json: { brief, request_id: requestId }, timeoutMs: designTimeoutMs,
  });
}

export type ModuleDesignStage = "accepted" | "generating" | "checking" | "retrying" | "images" | "rendering" | "reviewing" | "rechecking" | "ready" | "ended";

export function getModuleDesignProgress(id: string, requestId: string, signal?: AbortSignal) {
  return apiFetch<{ stage: ModuleDesignStage | null; result_json?: string | null }>(
    `${path(id)}/design-progress/${encodeURIComponent(requestId)}`,
    { signal, cache: "no-store", timeoutMs: 5000 },
  );
}

export type InterfaceRole = "customer" | "staff" | "admin";
export type InterfaceSection = ModuleId | "team";
type InterfacePresentation = {
  frontend?: Frontend | null;
  spec?: LayoutSpec | null;
  direction?: VisualDirection | null;
  components?: VisualComponent[] | null;
};
export type InterfaceScreen = InterfacePresentation & {
  nav_label?: string | null;
  item_frontend?: Frontend | null;
  title?: string | null; description?: string | null; layout?: "list" | "cards" | null;
  artwork?: VisualArtwork | null; form_steps?: VisualFormStep[] | null;
  screen_blocks?: ScreenBlock[] | null;
  form_blocks?: FormBlock[] | null;
  field_order?: number[] | string[] | null;
};
export type InterfaceRoleDesign = InterfacePresentation & {
  navigation_frontend?: Frontend | null;
  navigation_position?: "top" | "bottom" | "floating";
  navigation?: InterfaceSection[];
  home_title?: string | null;
  home_description?: string | null;
  home_layout?: "standard" | "compact" | "sections-first" | "direct";
  visual_style?: VisualStyle | null;
  primary?: InterfaceSection | null;
  primary_label?: string | null;
  primary_art?: VisualActionArt | null;
  home_blocks?: HomeBlock[] | null;
  home_artwork?: VisualArtwork | null;
  home_cards?: VisualCard<InterfaceSection>[] | null;
  screens?: Partial<Record<InterfaceSection, InterfaceScreen>>;
};
export type ModuleInterfaceDesign = { roles: Partial<Record<InterfaceRole, InterfaceRoleDesign>> };
export type ModuleInterfaceState = {
  snapshot_id: string; design: ModuleInterfaceDesign; editable: boolean;
  requires_module_update?: boolean;
  supports_visual_design?: boolean;
  supports_frontend?: boolean;
  custom_module_styles?: boolean;
  supports_form_steps?: boolean;
  prepared_design?: ModuleInterfaceDesign | null;
  prepared_snapshot_id?: string | null;
};

export function getModuleInterface(id: string, signal?: AbortSignal) {
  return apiFetch<ModuleInterfaceState>(`${path(id)}/interface`, { cache: "no-store", signal });
}

export function moduleInterfaceQuery(project: ModuleProject) {
  return {
    queryKey: ["max-module-interface", project.id, project.snapshot_id] as const,
    queryFn: ({ signal }: { signal: AbortSignal }) => getModuleInterface(project.id, signal),
  };
}

export type InterfaceChat = {
  generate_frontend?: true;
  fresh_start?: true;
  catalog_hint?: { sample_size: number; photos: number; services: number; longest_name: number; longest_price: number };
  role: InterfaceRole;
  section?: InterfaceSection;
  base?: ModuleInterfaceDesign;
};
type DesignComment = {
  explanation?: string | null;
  visual_check?: {
    status: "kept" | "improved" | "original" | "unavailable";
    screens: number; total: number; comment?: string | null;
  } | null;
};
export type ModuleInterfaceChoice = DesignComment & { title: string; design: ModuleInterfaceDesign };
type InterfaceReply = ModuleInterfaceDesign & DesignComment;

export function suggestModuleInterface(id: string, input: {
  brief: string; expected_snapshot_id: string; request_id: string; ideas?: true; chat?: InterfaceChat;
}) {
  return apiFetch<InterfaceReply | { choices: ModuleInterfaceChoice[] }>(`${path(id)}/interface/suggest`, {
    method: "POST", json: input, timeoutMs: input.chat?.generate_frontend ? 800_000 : designTimeoutMs,
  });
}

export function prepareModuleInterface(id: string, input: { design: ModuleInterfaceDesign; expected_snapshot_id: string; request_id: string }) {
  return apiFetch<RestoreOperation>(`${path(id)}/interface/prepare`, { method: "POST", json: input, timeoutMs: 65_000 });
}

export function getModuleAssistant(id: string, signal?: AbortSignal) {
  return apiFetch<AssistantSettings>(`${path(id)}/assistant`, { cache: "no-store", signal });
}
export function saveModuleAssistant(id: string, profile: AssistantProfile, key: string) {
  return apiFetch<AssistantSettings>(`${path(id)}/assistant`, {
    method: "PUT", json: { ...profile, ...(key ? { api_key: key } : {}) },
  });
}
