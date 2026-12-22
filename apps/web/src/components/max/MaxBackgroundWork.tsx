"use client";

import { useIsMutating, useQuery } from "@tanstack/react-query";
import { getModuleDesignProgress, getModuleUpdate, type ModuleProject } from "@/lib/api/max-module-projects";
import { moduleLink } from "@/lib/max-module-navigation";
import { progressKey, readRequest, workingStageText } from "./MaxDesignSuggestion";
import { isWorking, moduleUpdateKey, waiting } from "./MaxModuleUpdate";
import Link from "./StudioProjectLink";
import styles from "./max-module-composer.module.css";

function useBuildStatus(id: string, target: "interface" | "composition", visible: boolean) {
  const starting = useIsMutating({ mutationKey: ["module-prepare", id, target] });
  const finishing = useIsMutating({ mutationKey: ["module-finish", id, target] });
  // Only keep polling a job already observed in this workspace.
  const query = useQuery({
    queryKey: moduleUpdateKey(id, target),
    queryFn: ({ signal }) => getModuleUpdate(id, signal, target),
    enabled: q => !visible && isWorking(q.state.data?.state),
    refetchInterval: q => isWorking(q.state.data?.state) ? 3000 : false,
    retry: false,
  });
  if (visible) return null;
  if (starting) return "Начинаем проверку…";
  if (finishing) return "Подтверждаем действие…";
  if (query.isError) return "Статус сборки недоступен";
  const state = query.data?.state;
  if (isWorking(state)) return waiting[state] + "…";
  if (state === "ready") return query.data?.can_apply ? "Проверка пройдена. Перейти к применению" : "Проверка завершена";
  if (state === "needs_changes") return "Проверьте замечания к сборке";
  return null;
}

export function MaxBackgroundWork({ record, inEditor, inModules }: {
  record: ModuleProject; inEditor: boolean; inModules: boolean;
}) {
  const { id } = record;
  const scope = "interface:" + id + ":" + record.snapshot_id;
  const sending = useIsMutating({ mutationKey: ["design-suggestion", scope] });
  const requestId = inEditor ? undefined : readRequest("yleum:design-request:" + scope + ":pending")?.id;
  const progress = useQuery({
    queryKey: progressKey(id, requestId),
    queryFn: ({ signal }) => getModuleDesignProgress(id, requestId!, signal),
    enabled: Boolean(requestId), retry: false, gcTime: 0,
    refetchInterval: q => {
      const stage = q.state.data?.stage;
      return stage && workingStageText[stage] || (!stage && sending) ? 3000 : false;
    },
  });
  const stage = progress.data?.stage;
  const design = useBuildStatus(id, "interface", inEditor);
  const modules = useBuildStatus(id, "composition", inModules);
  const activity = design || (!inEditor && ((stage && workingStageText[stage]) ||
    (sending ? "Готовим дизайн…" : stage === "ready" ? "Предложение готово" :
      requestId ? "Проверить результат запроса" : null)));
  if (!activity && !modules) return null;
  return <div role="status" className={styles.backgroundWork}>
    {activity && <Link data-app-tab="interface" href={moduleLink(id, "app", "interface")}>ИИ-фронтенд · {activity} →</Link>}
    {modules && <Link href={moduleLink(id, "modules")}>Модули · {modules} →</Link>}
  </div>;
}
