"use client";

import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import { actOnModuleUpdate, getModuleUpdate, prepareModuleUpdate, type ModuleProject } from "@/lib/api/max-module-projects";
import { compileComposition, integrations, modules } from "@/lib/max-composer";
import styles from "./max-module-composer.module.css";

const waiting = {
  preparing: "Готовим отдельную сборку",
  checking: "Проверяем сборку и копию данных",
  applying: "Обновляем приложение",
  reconciling: "Подтверждаем состояние обновления",
} as const;

function isWorking(state: string | undefined): state is keyof typeof waiting {
  return typeof state === "string" && Object.hasOwn(waiting, state);
}

export function MaxModuleUpdate({ project }: { project: ModuleProject }) {
  const queryClient = useQueryClient();
  const latestKey = ["max-module-update", project.id];
  const [selection, setSelection] = useState(project.composition);
  const lastRequest = useRef<{ binding: string; id: string }>(null);
  const current = useQuery({
    queryKey: latestKey,
    queryFn: ({ signal }) => getModuleUpdate(project.id, signal),
    refetchInterval: query => isWorking(query.state.data?.state) ? 3000 : false,
  });
  const operation = current.data;
  const completed = operation?.state === "completed" ? operation.id : undefined;
  useEffect(() => {
    if (completed) void queryClient.invalidateQueries({ queryKey: ["max-module-project", project.id] });
  }, [completed, project.id, queryClient]);
  const prepare = useMutation({
    mutationFn: (snapshot: string) => {
      const binding = JSON.stringify([snapshot, selection]);
      if (lastRequest.current?.binding !== binding) lastRequest.current = { binding, id: crypto.randomUUID() };
      return prepareModuleUpdate(project.id, {
        request_id: lastRequest.current.id, expected_snapshot_id: snapshot, composition: selection,
      });
    },
    onSuccess: result => {
      lastRequest.current = null;
      queryClient.setQueryData(latestKey, result);
    },
  });
  const finish = useMutation({
    mutationFn: (action: "apply" | "cancel") => {
      if (!operation) throw new Error("Сначала подготовьте обновление.");
      return actOnModuleUpdate(project.id, operation, action);
    },
    onSuccess: value => queryClient.setQueryData(latestKey, value),
  });
  const error = prepare.error ?? finish.error ?? current.error;
  const busy = prepare.isPending || finish.isPending;
  const compiled = compileComposition(selection);
  const options = [
    { group: "modules", label: "Модули", values: modules.filter(item => !project.composition.modules.includes(item.id)) },
    { group: "integrations", label: "Сервисы", values: integrations.filter(item => !project.composition.integrations.includes(item.id)) },
  ] as const;
  const changed = compiled.selectedModules.length !== project.composition.modules.length
    || compiled.selectedIntegrations.length !== project.composition.integrations.length;
  const state = operation?.state;
  const report = operation?.report;
  const needsChanges = state === "needs_changes";
  const blocked = isWorking(state) || state === "ready" || needsChanges || state === "adapting";

  return <section className={styles.workPanel} aria-labelledby="module-update-title">
    <h2 id="module-update-title">Обновить состав</h2>
    <p>Выберите, что добавить. Сначала проверим сборку на копии данных.</p>
    {current.isPending && <p role="status">Проверяем состояние обновления…</p>}
    {isWorking(state) && <p role="status">{waiting[state]}…</p>}
    {state === "ready" && operation?.can_apply && <p role="status">Проверка пройдена. Можно применить обновление.</p>}
    {state === "completed" && <p role="status">Обновление применено.</p>}
    {state === "cancelled" && <p role="status">Обновление отменено.</p>}
    {state === "failed" && <p role="status">Подготовку можно запустить снова.</p>}
    {needsChanges && <ul className={styles.updateBlockers}>
      {(report?.blockers.length ? report.blockers : ["Не удалось подтвердить совместимость сборки."])
        .map((reason, index) => <li key={index}>{reason}</li>)}
    </ul>}
    {error && <p role="alert">{describeApiError(error)}</p>}
    {current.isError && <Button variant="outline" type="button" onClick={() => void current.refetch()}>Проверить состояние</Button>}
    {blocked ? <div className={styles.projectActions}>
      {operation?.can_apply && report && <Button type="button" disabled={busy} onClick={() => finish.mutate("apply")}>Применить обновление</Button>}
      {operation?.can_cancel && <Button type="button" variant="outline" disabled={busy} onClick={() => finish.mutate("cancel")}>
        {needsChanges ? "Закрыть проверку" : "Отменить подготовку"}
      </Button>}
    </div> : !current.isPending && !current.isError && <form className={styles.projectForm}
      onSubmit={event => { event.preventDefault(); if (project.snapshot_id) prepare.mutate(project.snapshot_id); }}>
      {options.map(group => group.values.length > 0 && <fieldset className={styles.updateOptions} key={group.group} disabled={busy}>
        <legend>{group.label}</legend>
        {group.group === "modules" ? group.values.map(item => <label className={styles.inlineCheck} key={item.id}>
          <input type="checkbox" checked={compiled.selectedModules.some(module => module.id === item.id)}
            disabled={Boolean(compiled.requiredBy.get(item.id)?.size)}
            onChange={event => setSelection(value => ({ ...value, modules: event.target.checked
              ? [...value.modules, item.id] : value.modules.filter(id => id !== item.id) }))} />
          {item.name}
        </label>) : group.values.map(item => <label className={styles.inlineCheck} key={item.id}>
          <input type="checkbox" checked={selection.integrations.includes(item.id)}
            onChange={event => setSelection(value => ({ ...value, integrations: event.target.checked
              ? [...value.integrations, item.id] : value.integrations.filter(id => id !== item.id) }))} />
          {item.name}
        </label>)}
      </fieldset>)}
      {compiled.warnings.map(warning => <p role="status" key={warning}>{warning}</p>)}
      <Button type="submit" disabled={!project.snapshot_id || !changed || busy || compiled.warnings.length > 0}>
        {prepare.isPending ? "Начинаем проверку…" : "Подготовить обновление"}
      </Button>
    </form>}
  </section>;
}
