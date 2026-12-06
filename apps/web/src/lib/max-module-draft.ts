import { publicMaxBriefText } from "./max-initial-catalog";
import { restoreComposition, type ComposerSelection } from "./max-composer";
import { isModuleColor } from "./max-module-colors";
import type { ModuleProjectAppearance } from "./api/max-module-projects";

export const moduleDraftSteps = {
  basics: { title: "Основное", next: "Заполнить основные данные" },
  modules: { title: "Модули", next: "Выбрать основные модули" },
  addons: { title: "Дополнения", next: "Проверить дополнительные модули" },
  appearance: { title: "Оформление", next: "Выбрать оформление" },
  preview: { title: "Предпросмотр", next: "Проверить превью и собрать приложение" },
} as const;

export type ModuleDraftStage = keyof typeof moduleDraftSteps;
export type ModuleDraft = {
  name: string; description: string; headline: string; interfaceBrief: string; stage: ModuleDraftStage;
  selection?: ComposerSelection; appearance?: ModuleProjectAppearance;
};
export const emptyModuleDraft: ModuleDraft = { name: "", description: "", headline: "", interfaceBrief: "", stage: "basics" };

const draftPrefix = (owner: string) => `yleum:module-composer:v1:${owner}:draft:`;
const completedDraft = "completed";
export const moduleDraftKey = (owner: string, id: string) => `${draftPrefix(owner)}${id}`;
export const validModuleDraftId = (id: unknown): id is string => typeof id === "string" && /^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/i.test(id);
export const isCompletedModuleDraft = (value: string | null) => value === completedDraft;

export async function moduleDraftRequestId(draftId: string, signature: string) {
  const bytes = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${draftId}:${signature}`)));
  bytes[6] = (bytes[6] & 15) | 128;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes.subarray(0, 16), byte => byte.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}
export const emptyStorageSnapshot = () => null;

export function subscribeToModuleStorage(listener: () => void) {
  window.addEventListener("storage", listener);
  return () => window.removeEventListener("storage", listener);
}

export function readModuleStorage(key: string) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

export function readModuleDraftRows(owner: string): string {
  try {
    const prefix = draftPrefix(owner);
    return JSON.stringify(Object.keys(window.localStorage).filter(key => key.startsWith(prefix)).flatMap(key => {
      const id = key.slice(prefix.length);
      if (!validModuleDraftId(id)) return [];
      const draft = parseModuleDraft(readModuleStorage(key));
      return draft ? [{ id, name: draft.name, ...moduleDraftProgress(draft) }] : [];
    }));
  } catch { return "[]"; }
}

export function restoreModuleAppearance(raw: string | null): ModuleProjectAppearance {
  try {
    const saved = JSON.parse(raw ?? "null");
    return {
      palette_id: typeof saved?.palette_id === "string" ? saved.palette_id : undefined,
      typography_id: typeof saved?.typography_id === "string" ? saved.typography_id : undefined,
      ...(!saved?.palette_id && isModuleColor(saved?.custom_colors?.accent) && isModuleColor(saved?.custom_colors?.surface)
        ? { custom_colors: { accent: saved.custom_colors.accent, surface: saved.custom_colors.surface } } : {}),
    };
  } catch { return {}; }
}

export function parseModuleDraft(raw: string | null): ModuleDraft | null {
  if (!raw) return null;
  try {
    const saved = JSON.parse(raw);
    if (!saved || typeof saved.stage !== "string" || !Object.hasOwn(moduleDraftSteps, saved.stage)) return null;
    if ([saved.name, saved.description, saved.headline, saved.interfaceBrief].some(value => typeof value !== "string")) return null;
    return {
      name: saved.name, description: saved.description, headline: saved.headline,
      interfaceBrief: saved.interfaceBrief, stage: saved.stage,
      selection: restoreComposition(JSON.stringify(saved.selection ?? null)) ?? undefined,
      appearance: saved.appearance ? restoreModuleAppearance(JSON.stringify(saved.appearance)) : undefined,
    };
  } catch { return null; }
}

function serializeDraft(value: ModuleDraft) {
  const { name, description, headline, interfaceBrief, stage, selection, appearance } = value;
  return JSON.stringify({
    name: publicMaxBriefText(name), description: publicMaxBriefText(description),
    headline: publicMaxBriefText(headline), interfaceBrief: publicMaxBriefText(interfaceBrief), stage,
    selection: selection ? restoreComposition(JSON.stringify(selection)) : undefined,
    appearance: appearance ? restoreModuleAppearance(JSON.stringify(appearance)) : undefined,
  });
}

export function readLegacyModuleDraft(key: string) {
  const selection = restoreComposition(readModuleStorage(key)) ?? undefined;
  const appearance = restoreModuleAppearance(readModuleStorage(`${key}:appearance`));
  if (!selection && !appearance.palette_id && !appearance.typography_id && !appearance.custom_colors) return null;
  return serializeDraft({ ...emptyModuleDraft, selection, appearance });
}

export function saveModuleDraft(key: string, value: ModuleDraft) {
  try {
    if (isCompletedModuleDraft(window.localStorage.getItem(key))) return null;
    const snapshot = serializeDraft(value);
    window.localStorage.setItem(key, snapshot);
    window.dispatchEvent(new Event("storage"));
    return snapshot;
  } catch { return null; }
}

export function completeModuleDraft(key: string, expected: ModuleDraft) {
  try {
    const saved = parseModuleDraft(window.localStorage.getItem(key));
    if (!saved || serializeDraft(saved) !== serializeDraft(expected)) return;
    window.localStorage.setItem(key, completedDraft);
    window.dispatchEvent(new Event("storage"));
  } catch { /* Browser storage is optional. */ }
}

export function moduleDraftProgress(draft: ModuleDraft) {
  const steps = Object.keys(moduleDraftSteps);
  return {
    done: steps.indexOf(draft.stage),
    total: steps.length,
    next: draft.name.trim() ? moduleDraftSteps[draft.stage].next : "Указать название приложения",
  };
}
