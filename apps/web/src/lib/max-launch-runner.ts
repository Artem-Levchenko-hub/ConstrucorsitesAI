import { activateMaxIntegration } from "@/lib/api/max-integration";
import { deployProject, getLastDeploy } from "@/lib/api/runtime";
import type { DeployStatus } from "@/lib/api/types";
import { apiFetch } from "@/lib/api/client";
import type { Project, Snapshot } from "@/lib/api/types";
import { listRestorations } from "@/lib/api/restorations";
import { getMaxLaunchErrorDescription } from "@/lib/max-launch-error";
import { isMaxDeployActive, shouldStartMaxDeploy } from "@/lib/max-launch-state";
import { runMaxLaunchSingleFlight } from "@/lib/max-launch-single-flight";
import { toast } from "sonner";
import { getMaxPublicationGuard } from "@/lib/max-publication-guard";
import { PUBLICATION_REASON_LABELS, publicationFailureText } from "@/lib/max-publication-progress";
import { MAX_CUSTOMER_VERSIONING } from "@/lib/max-product-policy";
import { getPublicationMigration } from "@/lib/api/max-studio";

const LAUNCH_TIMEOUT_MS = 20 * 60_000;
const deadlineMessage = "Проверка публикации превысила время ожидания. Откройте статус публикации или повторите проверку.";

export class MaxLaunchCheckpointError extends Error {
  constructor(message: string) { super(message); this.name = "MaxLaunchCheckpointError"; }
}

type SavedLaunch = {
  version: 1;
  phase: "new" | "requesting" | "deploying" | "activating";
  idempotencyKey: string;
  runId: string | null;
  deadlineAt: number;
  paused: boolean;
  commitSha?: string;
};

const key = (projectId: string) => `omnia:max:launch:${projectId}`;
const fresh = (): SavedLaunch => ({ version: 1, phase: "new", idempotencyKey: crypto.randomUUID(), runId: null, deadlineAt: Date.now() + LAUNCH_TIMEOUT_MS, paused: false });

export function readMaxLaunch(projectId: string): SavedLaunch | null {
  const raw = window.localStorage.getItem(key(projectId));
  if (!raw) return null;
  // Migrate old tab checkpoints. A missing operation must still be reconciled.
  if (raw === "new" || raw === "deploying" || raw === "activating") return { ...fresh(), phase: raw };
  try {
    const value = JSON.parse(raw) as SavedLaunch;
    if (value.version === 1 && ["new", "requesting", "deploying", "activating"].includes(value.phase)
      && typeof value.idempotencyKey === "string" && value.idempotencyKey.length > 0
      && (value.runId === null || typeof value.runId === "string")
      && typeof value.deadlineAt === "number" && Number.isFinite(value.deadlineAt)
      && typeof value.paused === "boolean"
      && (value.commitSha === undefined || /^[0-9a-f]{40}$/.test(value.commitSha))) return value;
  } catch { /* Invalid local checkpoint is replaced only on an explicit launch. */ }
  return null;
}

function save(projectId: string, state: SavedLaunch) {
  window.localStorage.setItem(key(projectId), JSON.stringify(state));
}

/** An explicit retry keeps the operation/key, but gives its observation a new deadline. */
export function prepareMaxLaunch(projectId: string) {
  const state = readMaxLaunch(projectId) ?? fresh();
  if (state.paused || state.deadlineAt <= Date.now()) {
    state.deadlineAt = Date.now() + LAUNCH_TIMEOUT_MS;
    state.paused = false;
  }
  save(projectId, state);
}

function waitForPoll(signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const abort = () => { window.clearTimeout(timer); reject(signal.reason); };
    const timer = window.setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, 2_000);
    signal.addEventListener("abort", abort, { once: true });
    if (signal.aborted) abort();
  });
}

export async function finishMaxLaunch(projectId: string, onStatus: (status: DeployStatus) => void) {
  const state = readMaxLaunch(projectId) ?? fresh();
  save(projectId, state);
  const controller = new AbortController();
  const deadline = window.setTimeout(() => controller.abort(new Error(deadlineMessage)), Math.max(0, state.deadlineAt - Date.now()));
  const signal = controller.signal;
  let discardCheckpoint = false;
  const checkDeadline = () => {
    if (Date.now() >= state.deadlineAt) controller.abort(new Error(deadlineMessage));
    signal.throwIfAborted();
  };
  try {
    checkDeadline();
    let deployment = await getLastDeploy(projectId, { signal });
    checkDeadline();
    // A queued response without an ID is the old no-deployment sentinel.
    const active = isMaxDeployActive(deployment.phase, deployment.run_id);
    if (["new", "requesting"].includes(state.phase) && deployment.phase === "failed" && deployment.reason_code === "migration_required") {
      const project = await apiFetch<Project>(`/api/projects/${projectId}`, { signal });
      const migration = deployment.snapshot_id === project.current_snapshot_id
        ? await getPublicationMigration(projectId) : null;
      checkDeadline();
      const guard = getMaxPublicationGuard(deployment, project, projectId, migration);
      if (guard !== "none") {
        discardCheckpoint = state.phase === "new";
        throw new Error(guard === "migration_required" ? PUBLICATION_REASON_LABELS.migration_required
          : "Сервер не подтвердил версию, для которой требуется миграция. Обновите статус публикации.");
      }
    }
    if (shouldStartMaxDeploy(state.phase, deployment.phase, deployment.run_id)
      || (state.phase === "requesting" && !active)) {
      let pendingRestoration = false;
      try {
        const pending = JSON.parse(window.localStorage.getItem(`omnia:restore:request:${projectId}`) ?? "null");
        pendingRestoration = !!pending && !pending.rejected;
      } catch { /* Canonical server admission remains authoritative. */ }
      if (MAX_CUSTOMER_VERSIONING && pendingRestoration) {
        discardCheckpoint = state.phase === "new";
        throw new Error("Сначала проверьте результат восстановления версии.");
      }
      const restorations = await listRestorations(projectId, signal);
      if (restorations.items.some(item => !["completed", "cancelled", "failed"].includes(item.state))) {
        discardCheckpoint = state.phase === "new";
        throw new Error("В приложении есть незавершённая операция. Публикация пока недоступна — проверьте статус или обратитесь в поддержку.");
      }
      // Resolve the authoritative HEAD once. Retrying a lost POST must never change its body.
      if (!state.commitSha && state.phase === "new") {
        const project = await apiFetch<Project>(`/api/projects/${projectId}`, { signal });
        const snapshots = await apiFetch<Snapshot[]>(`/api/projects/${projectId}/snapshots`, { signal });
        const target = snapshots.find(snapshot => snapshot.id === project.current_snapshot_id
          && snapshot.project_id === projectId);
        if (!target || !/^[0-9a-f]{40}$/.test(target.commit_sha)) {
          discardCheckpoint = true;
          throw new Error("Рабочая сборка не найдена. Обновите редактор перед публикацией.");
        }
        state.commitSha = target.commit_sha;
      }
      state.phase = "requesting";
      save(projectId, state); // Save the key BEFORE POST; a lost response is safely retryable.
      deployment = await deployProject(projectId, state.commitSha, state.idempotencyKey, { signal });
      checkDeadline();
    }
    if (!deployment.run_id || deployment.phase === "idle") {
      discardCheckpoint = true;
      throw new Error("Сервер не нашёл операцию публикации. Запустите публикацию заново.");
    }
    if (state.runId && state.runId !== deployment.run_id) {
      // Never activate another run implicitly or retain an unrecoverable identity.
      // Clearing the checkpoint lets only the next explicit click create a new key.
      discardCheckpoint = true;
      throw new MaxLaunchCheckpointError("Сохранённая проверка относится к другой публикации. Проверьте текущий статус и подтвердите публикацию заново.");
    }
    state.runId = deployment.run_id;
    state.phase = "deploying";
    save(projectId, state);
    for (;;) {
      checkDeadline();
      if (deployment.run_id !== state.runId || deployment.phase === "idle") {
        discardCheckpoint = true;
        throw new MaxLaunchCheckpointError("Сервер больше не возвращает сохранённую публикацию. Проверьте текущий статус и подтвердите публикацию заново.");
      }
      onStatus(deployment);
      if (deployment.phase === "failed" || deployment.phase === "cancelled") {
        discardCheckpoint = true;
        if (deployment.reason_code === "boundary_unavailable") {
          throw new Error(publicationFailureText(deployment).title);
        }
        throw new Error(deployment.error || "Публикация не завершилась");
      }
      if (deployment.phase === "done") break;
      await waitForPoll(signal);
      checkDeadline();
      deployment = await getLastDeploy(projectId, { signal });
    }
    state.phase = "activating";
    save(projectId, state);
    const integration = await activateMaxIntegration(projectId, { signal });
    checkDeadline();
    window.localStorage.removeItem(key(projectId));
    return integration;
  } catch (error) {
    if (discardCheckpoint) window.localStorage.removeItem(key(projectId));
    else { state.paused = true; save(projectId, state); }
    throw signal.aborted ? signal.reason : error;
  } finally {
    window.clearTimeout(deadline);
  }
}

/** Own the launch lifetime outside the modal so closing it cannot lose the result notice. */
export function launchMaxProject(
  projectId: string,
  onStatus: (status: DeployStatus) => void,
  activateRunId?: string,
) {
  return runMaxLaunchSingleFlight(projectId, async () => {
    try {
      if (activateRunId) {
        // Rejoin the exact published run, including after a tab was closed. The
        // activating phase cannot POST a deployment, even if the run has changed.
        const saved = readMaxLaunch(projectId);
        if (saved && (saved.runId !== activateRunId || saved.phase === "requesting")) {
          throw new MaxLaunchCheckpointError("Сначала проверьте статус сохранённой публикации.");
        }
        save(projectId, { ...fresh(), phase: "activating", runId: activateRunId });
      }
      const result = await finishMaxLaunch(projectId, onStatus);
      toast.success("Приложение опубликовано", {
        id: `max-launch-result:${projectId}`,
        description: "Приложение уже работает по постоянному адресу.",
      });
      return result;
    } catch (error) {
      if (error instanceof MaxLaunchCheckpointError) {
        toast.info("Проверьте текущую публикацию", { id: `max-launch-result:${projectId}`, description: error.message });
      } else toast.error("Публикация не завершена", {
        id: `max-launch-result:${projectId}`,
        description: getMaxLaunchErrorDescription(error),
      });
      throw error;
    }
  });
}
