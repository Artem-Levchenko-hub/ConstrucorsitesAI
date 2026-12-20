import { ApiError, apiFetch, postBlob } from "./client";
import type {
  MaxProjectConfig,
  MaxProjectConfigPayload,
  MaxProjectContent,
  MaxContentItem,
  MaxPreviewSession,
  MaxReadiness,
  MaxUsage,
  PublicationMigration,
  Uuid,
} from "./types";

const path = (projectId: Uuid) => `/api/projects/${projectId}/max`;

// Only safe reads and version-checked settings/catalog writes use this retry.
// Keep the original payload and version, even if a different tab edits the project.
async function duringRelease<T>(request: () => Promise<T>): Promise<T> {
  const started = Date.now();
  let delay = 1_000;
  for (;;) {
    try {
      return await request();
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      const draining = error.status === 503 && error.code === "generation_draining";
      const switching = error.code === "internal_error" && [502, 503, 504].includes(error.status);
      if (!draining && !switching) throw error;
      if (Date.now() - started + delay > (draining ? 900_000 : 90_000)) throw error;
      await new Promise(resolve => setTimeout(resolve, delay));
      delay = Math.min(delay * 2, 8_000);
    }
  }
}

export function getMaxProjectConfig(projectId: Uuid): Promise<MaxProjectConfig> {
  return duringRelease(() => apiFetch<MaxProjectConfig>(`${path(projectId)}/config`, { timeoutMs: 15_000 }));
}

type MaxPrivacyDraft = { text: string; review_note?: string | null };

export async function prepareMaxPrivacyDraft(projectId: Uuid): Promise<MaxPrivacyDraft> {
  const draft = await apiFetch<MaxPrivacyDraft>(`${path(projectId)}/privacy-draft`, {
    cache: "no-store", timeoutMs: 30_000,
  });
  if (typeof draft?.text !== "string" || !draft.text.trim()) {
    throw new Error("Не удалось получить текст политики.");
  }
  return { text: draft.text, review_note: typeof draft.review_note === "string" ? draft.review_note.trim() : null };
}

export function saveMaxProjectConfig(
  projectId: Uuid,
  config: MaxProjectConfigPayload,
  expectedConfigVersion?: number,
): Promise<MaxProjectConfig> {
  const json = structuredClone(config);
  const save = () => apiFetch<MaxProjectConfig>(`${path(projectId)}/config`, {
    method: "PUT",
    json,
    headers: expectedConfigVersion === undefined ? undefined : { "X-Max-Config-Version": String(expectedConfigVersion) },
    timeoutMs: 180_000,
  });
  return expectedConfigVersion === undefined ? save() : duringRelease(save);
}

function requireCatalogResponse(data: MaxProjectContent | null): MaxProjectContent {
  if (!data || !Array.isArray(data.content) || !Number.isInteger(data.config_version)
    || data.saved?.state !== "saved" || typeof data.public?.state !== "string"
    || typeof data.preview?.state !== "string") {
    throw new Error("Сервер вернул неполные данные каталога.");
  }
  return data;
}

export function getMaxProjectContent(projectId: Uuid): Promise<MaxProjectContent> {
  return duringRelease(() => apiFetch<MaxProjectContent>(`${path(projectId)}/content`, { timeoutMs: 15_000 })).then(requireCatalogResponse);
}

export function saveMaxProjectContent(projectId: Uuid, expectedConfigVersion: number, content: MaxContentItem[]): Promise<MaxProjectContent> {
  const json = { expected_config_version: expectedConfigVersion, content: structuredClone(content) };
  return duringRelease(() => apiFetch<MaxProjectContent>(`${path(projectId)}/content`, {
    method: "PATCH", json, timeoutMs: 180_000,
  })).then(requireCatalogResponse);
}

/** Загрузить фото позиции каталога и получить его публичный адрес. */
export function uploadMaxContentImage(
  projectId: Uuid,
  file: File,
): Promise<{ url: string }> {
  return postBlob<{ url: string }>(`${path(projectId)}/content-image`, file, {
    timeoutMs: 60_000,
  });
}

export function syncMaxManagedKit(
  projectId: Uuid,
): Promise<MaxProjectConfig> {
  return apiFetch<MaxProjectConfig>(`${path(projectId)}/sync-kit`, {
    method: "POST",
  });
}

export function saveMaxUrlAttached(
  projectId: Uuid,
  attached: boolean,
  expectedBotId?: string,
): Promise<MaxProjectConfig> {
  return apiFetch<MaxProjectConfig>(`${path(projectId)}/config/url-attached`, {
    method: "PATCH",
    json: { attached, expected_bot_id: expectedBotId },
  });
}

export function getMaxReadiness(projectId: Uuid): Promise<MaxReadiness> {
  return apiFetch<MaxReadiness>(`${path(projectId)}/readiness`);
}

export function createMaxPreviewSession(
  projectId: Uuid,
  workingRunId?: Uuid,
  signal?: AbortSignal,
): Promise<MaxPreviewSession> {
  const query = workingRunId ? `?working_run_id=${encodeURIComponent(workingRunId)}` : "";
  return apiFetch<MaxPreviewSession>(`${path(projectId)}/preview-session${query}`, {
    method: "POST", signal,
  });
}

export function getMaxUsage(projectId: Uuid): Promise<MaxUsage> {
  return apiFetch<MaxUsage>(`${path(projectId)}/usage`);
}

export function getPublicationMigration(projectId: Uuid): Promise<PublicationMigration | null> {
  return apiFetch(`${path(projectId)}/publication-migrations`, { timeoutMs: 15_000 });
}

export function preparePublicationMigration(projectId: Uuid, idempotencyKey: string): Promise<PublicationMigration> {
  return apiFetch(`${path(projectId)}/publication-migrations`, {
    method: "POST", json: { idempotency_key: idempotencyKey }, timeoutMs: 30_000,
  });
}

export function confirmPublicationMigration(projectId: Uuid, operationId: string, plan: string): Promise<PublicationMigration> {
  return apiFetch(`${path(projectId)}/publication-migrations/${operationId}/confirm`, {
    method: "POST", json: { plan_sha256: plan, explicit_intent: true }, timeoutMs: 30_000,
  });
}
