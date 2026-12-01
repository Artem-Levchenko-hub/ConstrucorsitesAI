"use client";

import Link from "next/link";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  getModuleProject, installModuleProject, openModulePreview,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { modules } from "@/lib/max-composer";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MaxStudioTabs } from "./MaxStudioTabs";
import { MaxModuleSettings } from "./MaxModuleSettings";
import styles from "./max-module-composer.module.css";

const statuses = {
  pending: "Готово к установке",
  preparing: "Устанавливаем модули",
  capacity: "Среда пока занята",
  failed: "Не удалось завершить установку",
  ready: "Приложение собрано",
};

export function MaxModuleProjectWorkspace({ id, email }: { id: string; email: string }) {
  const client = useQueryClient();
  const key = ["max-module-project", id];
  const [previewUrl, setPreviewUrl] = useState<string>();
  const project = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getModuleProject(id, signal),
    refetchInterval: query => {
      const state = query.state.data?.state;
      return state === "pending" || state === "preparing" || state === "capacity" ? 4000 : false;
    },
  });
  const install = useMutation({
    mutationFn: () => installModuleProject(id),
    onSuccess: record => client.setQueryData<ModuleProject>(key, record),
  });
  const preview = useMutation({
    mutationFn: () => openModulePreview(id),
    onSuccess: result => setPreviewUrl(result.url),
  });
  const record = project.data;
  const state = record?.state;
  const error = install.error ?? preview.error ?? project.error;

  return <div data-max-studio className="max-studio-workspace">
    <MaxStudioHeader email={email} showLearning={false} />
    <main className="max-projects-main"><div className={`max-projects-content ${styles.workspace}`}>
      <MaxStudioTabs active="modules" />
      <header className={styles.heading}>
        <div><h1>{record?.name ?? "Модульное приложение"}</h1>
          <p role="status">{state ? statuses[state] : "Загружаем проект…"}</p></div>
        <Button asChild variant="outline"><Link href="/max/modules">К сборщику</Link></Button>
      </header>
      {error && <p role="alert" className={styles.warning}>{describeApiError(error)}</p>}
      {record && <div className={styles.installedActions}>
        <ul aria-label="Модули проекта" className={styles.moduleChips}>
          {modules.filter(module => record.composition.modules.includes(module.id)).map(module => <li key={module.id}>{module.name}</li>)}
        </ul>
        <div className={styles.createRow}>
          {state === "ready" ? <>
            <Button disabled={preview.isPending} onClick={() => preview.mutate()}>{preview.isPending ? "Открываем…" : "Открыть предпросмотр"}</Button>
            <Button asChild variant="outline"><Link href={`/max/${encodeURIComponent(id)}/integrations`}>Подключения</Link></Button>
            <Button asChild variant="outline"><Link href={`/max/${encodeURIComponent(id)}/publish`}>Публикация</Link></Button>
          </> : state !== "failed" && <Button disabled={install.isPending} onClick={() => install.mutate()}>
            {install.isPending ? "Отправляем…" : state === "pending" ? "Начать установку" : "Продолжить установку"}
          </Button>}
        </div>
      </div>}
      {state === "ready" && record && <MaxModuleSettings id={id}
        assistant={record.composition.modules.includes("assistant")}
        onlinePayments={record.composition.integrations.includes("yookassa")}
        changed={() => setPreviewUrl(undefined)} />}
      {previewUrl && <iframe title="Предпросмотр модульного приложения" className={styles.installedPreview} src={previewUrl} referrerPolicy="no-referrer" />}
    </div></main>
  </div>;
}
