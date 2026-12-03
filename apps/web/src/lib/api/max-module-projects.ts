import type { ComposerSelection, ModuleId } from "@/lib/max-composer";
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

export const moduleProjectQueryKey = (id: string) => ["max-module-project", id] as const;

export function createModuleProject(input: { name: string; request_id: string; composition: ComposerSelection }) {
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
  items: { id: string; name: string; description: string; price_minor: number; in_stock: number; category?: string; photo?: string; bookable?: boolean }[];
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

export type ModuleTheme = { accent: string; surface: string; radius: 4 | 8 | 12 | 16 | 20; font: "system" | "sans" | "serif" };
export type ModuleThemeState = { theme: ModuleTheme; version: number };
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
export function saveModuleTheme(id: string, state: ModuleThemeState) {
  return apiFetch<ModuleThemeState>(`${path(id)}/theme`, { method: "PUT", json: state });
}
export function suggestModuleTheme(id: string, brief: string, requestId: string) {
  return apiFetch<ModuleTheme>(`${path(id)}/theme/suggest`, {
    method: "POST", json: { brief, request_id: requestId }, timeoutMs: 55_000,
  });
}
export type InterfaceRole = "customer" | "staff" | "admin";
export type InterfaceSection = ModuleId | "team";
export type InterfaceScreen = { title?: string | null; description?: string | null; layout?: "list" | "cards" | null };
export type InterfaceRoleDesign = {
  navigation?: InterfaceSection[];
  home_title?: string | null;
  home_description?: string | null;
  home_layout?: "standard" | "compact" | "sections-first";
  primary?: InterfaceSection | null;
  primary_label?: string | null;
  screens?: Partial<Record<InterfaceSection, InterfaceScreen>>;
};
export type ModuleInterfaceDesign = { roles: Partial<Record<InterfaceRole, InterfaceRoleDesign>> };
export type ModuleInterfaceState = {
  snapshot_id: string; design: ModuleInterfaceDesign; editable: boolean;
  requires_module_update?: boolean;
  prepared_design?: ModuleInterfaceDesign | null;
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

export function suggestModuleInterface(id: string, input: { brief: string; expected_snapshot_id: string; request_id: string }) {
  return apiFetch<ModuleInterfaceDesign>(`${path(id)}/interface/suggest`, { method: "POST", json: input, timeoutMs: 65_000 });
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
