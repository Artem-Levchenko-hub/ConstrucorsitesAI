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
export type ModuleDraftRow = { id: string; name: string; snapshot: string } & ReturnType<typeof moduleDraftProgress>;
export type ModuleDraftDeletionResult = "deleted" | "changed" | "unavailable";
export const emptyModuleDraft: ModuleDraft = { name: "", description: "", headline: "", interfaceBrief: "", stage: "basics" };

const draftPrefix = (owner: string) => `yleum:module-composer:v1:${owner}:draft:`;
const completedDraft = "completed";
const deletionKey = (key: string) => `${key}:deleted`;
const deletionAttemptPrefix = (key: string) => `${key}:deleting:`;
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
  try {
    const storage = window.localStorage;
    return storage.getItem(deletionKey(key)) ?? storage.getItem(key);
  } catch { return null; }
}

export function readModuleDraftRows(owner: string): string {
  try {
    const prefix = draftPrefix(owner);
    const rows = Object.keys(window.localStorage).filter(key => key.startsWith(prefix)).flatMap((key): ModuleDraftRow[] => {
      const id = key.slice(prefix.length);
      if (!validModuleDraftId(id)) return [];
      const snapshot = readModuleStorage(key);
      const draft = parseModuleDraft(snapshot);
      return snapshot && draft ? [{ id, name: draft.name, snapshot, ...moduleDraftProgress(draft) }] : [];
    });
    return JSON.stringify(rows);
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

function writeModuleStorage(key: string, snapshot: string) {
  window.localStorage.setItem(key, snapshot);
  window.dispatchEvent(new Event("storage"));
}

export function saveModuleDraft(key: string, value: ModuleDraft) {
  try {
    const storage = window.localStorage;
    const deleted = deletionKey(key);
    if (isCompletedModuleDraft(storage.getItem(deleted)) || isCompletedModuleDraft(storage.getItem(key))) return null;
    const snapshot = serializeDraft(value);
    storage.setItem(key, snapshot);
    // An overlapping deletion either sees this saved edit and stops, or has
    // already accepted deletion and keeps its marker even if this write ran late.
    const deletionPending = Object.keys(storage).some(entry => entry.startsWith(deletionAttemptPrefix(key)));
    if (isCompletedModuleDraft(storage.getItem(deleted))) {
      writeModuleStorage(key, completedDraft);
      return null;
    }
    window.dispatchEvent(new Event("storage"));
    return deletionPending ? null : snapshot;
  } catch { return null; }
}

export function completeModuleDraft(key: string, expected: ModuleDraft) {
  try {
    const saved = parseModuleDraft(window.localStorage.getItem(key));
    if (!saved || serializeDraft(saved) !== serializeDraft(expected)) return;
    writeModuleStorage(key, completedDraft);
  } catch { /* Browser storage is optional. */ }
}

export function deleteModuleDraft(owner: string, id: string, expectedSnapshot: string): ModuleDraftDeletionResult {
  if (!owner || !validModuleDraftId(id)) return "changed";
  try {
    const storage = window.localStorage;
    const key = moduleDraftKey(owner, id);
    const deleted = deletionKey(key);
    if (storage.getItem(deleted) || !parseModuleDraft(expectedSnapshot)) return "changed";
    const attempt = `${deletionAttemptPrefix(key)}${crypto.randomUUID()}`;
    try {
      storage.setItem(attempt, "1");
      if (storage.getItem(key) !== expectedSnapshot) return "changed";
      // Keep the guard separate from the draft so a save that began before
      // deletion cannot overwrite it. Only this attempt removes its reservation.
      storage.setItem(deleted, completedDraft);
      writeModuleStorage(key, completedDraft);
      return "deleted";
    } catch (error) {
      if (!(error instanceof DOMException) || error.name !== "QuotaExceededError") throw error;
      // With no free space, shrink this exact draft before adding the cross-tab guard.
      if (storage.getItem(key) !== expectedSnapshot) return "changed";
      storage.setItem(key, completedDraft);
      try { storage.setItem(deleted, completedDraft); } catch { /* The existing key also blocks later saves. */ }
      window.dispatchEvent(new Event("storage"));
      return "deleted";
    } finally {
      storage.removeItem(attempt);
    }
  } catch { return "unavailable"; }
}

export function moduleDraftLabel(name: string, id?: string) {
  return name.trim() || (id ? `Без названия (${id.slice(-8)})` : "Без названия");
}

export function moduleDraftProgress(draft: ModuleDraft) {
  const steps = Object.keys(moduleDraftSteps);
  return {
    done: steps.indexOf(draft.stage),
    total: steps.length,
    next: draft.name.trim() ? moduleDraftSteps[draft.stage].next : "Указать название приложения",
  };
}
