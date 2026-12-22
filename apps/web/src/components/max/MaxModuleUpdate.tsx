"use client";

import { Layers3, RefreshCw } from "lucide-react";
import Link from "./StudioProjectLink";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  actOnModuleUpdate, getModuleUpdate, moduleProjectQueryKey, moduleThemeQuery, prepareModuleUpdate, type ModuleProject,
} from "@/lib/api/max-module-projects";
import type { RestoreOperation } from "@/lib/api/restorations";
import { availableIntegrations, compileComposition, modules } from "@/lib/max-composer";
import { ModuleChoice } from "./ModuleChoice";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import styles from "./max-module-composer.module.css";

export const waiting = {
  preparing: "Готовим отдельную сборку",
  checking: "Проверяем сборку и копию данных",
  applying: "Обновляем приложение",
  reconciling: "Подтверждаем состояние обновления",
} as const;

export function isWorking(state: string | undefined): state is keyof typeof waiting {
  return typeof state === "string" && Object.hasOwn(waiting, state);
}

export const moduleUpdateKey = (id: string, target: "interface" | "composition") =>
  [target === "interface" ? "max-module-interface-update" : "max-module-update", id] as const;

export function useModuleUpdate(projectId: string, target: "composition" | "interface" = "composition") {
  const queryClient = useQueryClient();
  const latestKey = moduleUpdateKey(projectId, target);
  const current = useQuery({
    queryKey: latestKey,
    queryFn: ({ signal }) => getModuleUpdate(projectId, signal, target),
    refetchInterval: query => isWorking(query.state.data?.state) ? 3000 : false,
  });
  const operation = current.data;
  const completed = operation?.state === "completed" ? operation.id : undefined;
  useEffect(() => {
    if (!completed) return;
    void queryClient.invalidateQueries({ queryKey: moduleProjectQueryKey(projectId) });
    void queryClient.invalidateQueries({ queryKey: moduleThemeQuery(projectId).queryKey });
  }, [completed, projectId, queryClient]);
  function remember(value: RestoreOperation) {
    queryClient.setQueryData(latestKey, value);
  }
  const finish = useMutation({
    mutationKey: ["module-finish", projectId, target],
    mutationFn: ({ operation, action }: { operation: RestoreOperation; action: "apply" | "cancel" }) =>
      actOnModuleUpdate(projectId, operation, action),
    onSuccess: remember,
    onError: () => void queryClient.invalidateQueries({ queryKey: latestKey }),
  });
  const state = operation?.state;
  const blocked = isWorking(state) || state === "ready" || state === "needs_changes" || state === "adapting";
  return { current, operation, blocked, finish, remember, projectId };
}

export function ModuleUpdateProgress({ update, busy, error, allowApply = true, showCompletion = true, applyAction = "apply_update", applyLabel = "Применить обновление" }: {
  update: ReturnType<typeof useModuleUpdate>; busy: boolean; error?: unknown; allowApply?: boolean;
  applyAction?: "apply_design" | "apply_update"; applyLabel?: string; showCompletion?: boolean;
}) {
  const { current, operation, blocked, finish, projectId } = update;
  const state = operation?.state;
  const report = operation?.report;
  const canApply = allowApply && operation?.can_apply;
  const needsChanges = state === "needs_changes";
  const failure = error ?? finish.error ?? current.error;
  return <>
    {current.isPending && <p role="status">Проверяем состояние обновления…</p>}
    {isWorking(state) && <p role="status">{waiting[state]}…</p>}
    {state === "ready" && canApply && <p role="status">Проверка пройдена. Можно применить обновление.</p>}
    {state === "completed" && showCompletion && <>
      <p role="status">Обновление применено.</p>
      <p>Изменения готовы в черновике. Чтобы их увидели клиенты, опубликуйте новую версию.</p>
      <Button asChild variant="outline"><Link href={moduleLink(projectId, "publish")}>К публикации</Link></Button>
    </>}
    {state === "cancelled" && showCompletion && <p role="status">Обновление отменено.</p>}
    {state === "failed" && showCompletion && <p role="status">Подготовку можно запустить снова.</p>}
    {needsChanges && <ul className={styles.updateBlockers}>
      {(report?.blockers.length ? report.blockers : ["Не удалось подтвердить совместимость сборки."])
        .map((reason, index) => <li key={index}>{reason}</li>)}
    </ul>}
    {Boolean(failure) && <p role="alert">{describeApiError(failure)}</p>}
    {current.isError && <Button variant="outline" type="button" onClick={() => void current.refetch()}>Проверить состояние</Button>}
    {blocked && operation && <div className={styles.projectActions} data-apply-ready={canApply && report ? true : undefined}>
      {canApply && report && <Button type="button" disabled={busy} data-product-action={applyAction}
        onClick={() => finish.mutate({ operation, action: "apply" })}>{applyLabel}</Button>}
      {operation.can_cancel && <Button type="button" variant="outline" disabled={busy} data-product-action="cancel_update"
        onClick={() => finish.mutate({ operation, action: "cancel" })}>
        {needsChanges ? "Закрыть проверку" : "Отменить подготовку"}
      </Button>}
    </div>}
  </>;
}

export function MaxModuleUpdate({ project }: { project: ModuleProject }) {
  const update = useModuleUpdate(project.id);
  const { current, blocked, finish, remember } = update;
  const [selection, setSelection] = useState(project.composition);
  const lastRequest = useRef<{ binding: string; id: string }>(null);
  const prepare = useMutation({
    mutationKey: ["module-prepare", project.id, "composition"],
    mutationFn: (snapshot: string) => {
      const binding = JSON.stringify([snapshot, selection]);
      if (lastRequest.current?.binding !== binding) lastRequest.current = { binding, id: crypto.randomUUID() };
      return prepareModuleUpdate(project.id, {
        request_id: lastRequest.current.id, expected_snapshot_id: snapshot, composition: selection,
      });
    },
    onSuccess: result => {
      lastRequest.current = null;
      remember(result);
    },
  });
  const busy = prepare.isPending || finish.isPending;
  const [category, setCategory] = useState("");
  const compiled = compileComposition(selection);
  const availableModules = modules.filter(item => !project.composition.modules.includes(item.id));
  const newIntegrations = availableIntegrations.filter(item => !project.composition.integrations.includes(item.id));
  const options = [
    { group: "modules", label: "Модули", values: availableModules.filter(item => !item.addon) },
    { group: "modules", label: "Дополнительные модули", values: availableModules.filter(item => item.addon) },
    { group: "integrations", label: "Уведомления", values: newIntegrations.filter(item => item.id === "max-notifications") },
    { group: "integrations", label: "Сервисы", values: newIntegrations.filter(item => item.id !== "max-notifications") },
  ] as const;
  const changed = compiled.selectedModules.length !== project.composition.modules.length
    || compiled.selectedIntegrations.length !== project.composition.integrations.length;
  const groups = options.filter(group => group.values.length);
  const active = groups.find(group => group.label === category) ?? groups[0];
  const installed = [...modules.filter(item => project.composition.modules.includes(item.id)),
    ...availableIntegrations.filter(item => project.composition.integrations.includes(item.id))];
  useMaxWorkspaceDraftGuard(selection !== project.composition && changed && !blocked, busy);
  return <section className={styles.workPanel} aria-labelledby="module-update-title">
    <h2 id="module-update-title">Состав приложения</h2>
    <details className={styles.installedList}>
      <summary><Layers3 aria-hidden="true" />Установлено <span>{installed.length}</span></summary>
      <ul>{installed.map(item => <li key={item.id}>{item.name}</li>)}</ul>
    </details>
    <ModuleUpdateProgress update={update} busy={busy} error={prepare.error} />
    {!blocked && !current.isPending && !current.isError && <form className={styles.projectForm}
      onSubmit={event => {
        event.preventDefault();
        if (project.snapshot_id && !busy && !compiled.warnings.length) prepare.mutate(project.snapshot_id);
      }}>
      {groups.length > 1 && <div className={styles.categoryBar} role="group" aria-label="Что добавить">
        {groups.map(group => <Button type="button" key={group.label} aria-pressed={group === active}
          variant={group === active ? "primary" : "outline"} onClick={() => setCategory(group.label)}>{group.label}</Button>)}
      </div>}
      {groups.map(group => <fieldset hidden={group !== active} className={styles.updateOptions} key={group.label} disabled={busy}>
        <legend className="sr-only">{group.label}</legend>
        {group.group === "modules" ? group.values.map(item => <ModuleChoice key={item.id} item={item}
          checked={compiled.selectedModules.includes(item)} requiredBy={compiled.requiredBy.get(item.id)}
          onChange={enabled => setSelection(value => ({ ...value, modules: enabled
            ? [...value.modules, item.id] : value.modules.filter(id => id !== item.id) }))} />
        ) : group.values.map(item => <label className={styles.inlineCheck} key={item.id}>
          <input type="checkbox" checked={selection.integrations.includes(item.id)}
            onChange={event => setSelection(value => ({ ...value, integrations: event.target.checked
              ? [...value.integrations, item.id] : value.integrations.filter(id => id !== item.id) }))} />
          <span>{item.name}{item.id === "max-notifications" && <small>
            Клиент нажимает «Получить статус в чате» и сразу получает сообщение о заказе или записи.
            Чтобы бот сам написал заранее, добавьте «Напоминания» в дополнительных модулях.
          </small>}</span>
        </label>)}
      </fieldset>)}
      {compiled.warnings.map(warning => <p role="status" key={warning}>{warning}</p>)}
      <div className={styles.updateAction}>
      <div>
        <h3>{changed ? "Новые модули" : "Обновление модулей"}</h3>
        <p>Проверим на копии данных. Вы решите, применять ли изменения.</p>
      </div>
      <Button type="submit" disabled={!project.snapshot_id || busy || compiled.warnings.length > 0}>
        <RefreshCw size={16} aria-hidden="true" />{prepare.isPending ? "Начинаем проверку…" : changed ? "Подготовить новый состав" : "Проверить обновление модулей"}
      </Button>
      </div>
    </form>}
  </section>;
}
