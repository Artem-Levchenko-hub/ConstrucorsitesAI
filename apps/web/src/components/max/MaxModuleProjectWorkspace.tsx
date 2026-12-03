"use client";

import Link from "next/link";
import { useState } from "react";
import { useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, ArrowUpRight, Boxes, BriefcaseBusiness, Check, Circle, LayoutDashboard, LoaderCircle, Rocket, Smartphone } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  getModuleProject, installModuleProject, moduleProjectQueryKey, openModulePreview,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { integrations, modules, presets } from "@/lib/max-composer";
import { MaxLaunchPanel } from "./MaxLaunchPanel";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MaxModuleAppearance, MaxModuleIntegrationSettings } from "./MaxModuleSettings";
import { MaxModuleUpdate } from "./MaxModuleUpdate";
import styles from "./max-module-composer.module.css";

const installationStates = {
  pending: {
    title: "Всё готово к установке",
    detail: "Проект сохранён. Запустите установку, чтобы открыть приложение и управление.",
    action: "Начать установку",
  },
  preparing: {
    title: "Устанавливаем модули",
    detail: "Подготавливаем приложение на сервере. Можно закрыть вкладку и вернуться позже.",
  },
  capacity: {
    title: "Пока нет свободной среды",
    detail: "Проект сохранён. Попробуйте продолжить установку чуть позже.",
    action: "Попробовать снова",
  },
  interrupted: {
    title: "Установка приостановлена",
    detail: "Продолжите установку в этом же проекте.",
    action: "Продолжить установку",
  },
  failed: {
    title: "Установка не завершилась",
    detail: "Проект сохранён. Обратитесь в поддержку, чтобы проверить установку.",
  },
};

const panels = [
  { id: "overview", label: "Обзор", icon: LayoutDashboard },
  { id: "app", label: "Приложение", icon: Smartphone },
  { id: "operations", label: "Управление", icon: BriefcaseBusiness },
  { id: "modules", label: "Модули и интеграции", icon: Boxes },
  { id: "publish", label: "Публикация", icon: Rocket },
] as const;
type Panel = typeof panels[number]["id"];
type PreviewPanel = Extract<Panel, "app" | "operations">;

function projectPanel(path: string, panel: Panel) {
  return panel === "overview" ? path : `${path}?view=${panel}`;
}

function ModuleInstallation({ state, starting, start }: {
  state: Exclude<ModuleProject["state"], "ready">;
  starting: boolean;
  start: () => void;
}) {
  const status = installationStates[state];
  const active = starting || state === "preparing";
  const InstallationIcon = active ? LoaderCircle : Circle;
  return <section className={`${styles.workPanel} ${styles.installationPanel}`} aria-labelledby="module-install-title">
    <div role="status" className={styles.installationStatus}>
      <h2 id="module-install-title">{starting ? "Запускаем установку" : status.title}</h2>
      <p>{starting ? "Отправляем запрос на сервер." : status.detail}</p>
    </div>
    <ol className={styles.installationSteps} aria-label="Этапы установки">
      <li data-complete="true"><Check aria-hidden="true" />Проект создан</li>
      <li aria-current="step"><InstallationIcon className={active ? styles.installationSpinner : undefined} aria-hidden="true" />Установка модулей</li>
      <li><Circle aria-hidden="true" />Приложение готово</li>
    </ol>
    {"action" in status && <Button size="lg" disabled={starting} onClick={start}>
      {starting ? "Запускаем…" : status.action}
    </Button>}
  </section>;
}

function WorkspaceOverview({ record, base }: { record: ModuleProject; base: string }) {
  const links = [
    { id: "app", title: "Оформление", description: "Настройте внешний вид и откройте живой предпросмотр.", icon: Smartphone },
    { id: "operations", title: "Рабочий кабинет", description: "Откройте управление установленными разделами и командой.", icon: BriefcaseBusiness },
    { id: "publish", title: "Запуск в MAX", description: "Подключите бота и проверьте готовность к публикации.", icon: Rocket },
  ] as const;
  const preset = presets.find(item => item.id === record.composition.preset);
  return <>
    <div className={styles.projectSummary}>
      <div>
        <h2>Состав приложения</h2>
        <p>{preset?.name}</p>
        <Link href={projectPanel(base, "modules")}>
          Модули и интеграции <ArrowUpRight aria-hidden="true" />
        </Link>
      </div>
      <Boxes aria-hidden="true" />
    </div>
    <div className={styles.workspaceLinks}>
      {links.map(({ id, title, description, icon: Icon }) => <Link key={id} href={projectPanel(base, id)}>
        <Icon aria-hidden="true" />
        <span><strong>{title}</strong><small>{description}</small></span>
        <ArrowRight aria-hidden="true" />
      </Link>)}
    </div>
  </>;
}

function InstalledModules({ record, projectPath }: { record: ModuleProject; projectPath: string }) {
  const composition = record.composition;
  return <>
    <section className={styles.workPanel} aria-labelledby="installed-modules-title">
      <h2 id="installed-modules-title">Модули приложения</h2>
      <ul className={styles.configurationRows}>
        {modules.filter(item => composition.modules.includes(item.id)).map(item => <li key={item.id}>
          <div><strong>{item.name}</strong><small>{item.summary}</small></div>
          <span>Установлен</span>
        </li>)}
      </ul>
    </section>
    <section className={styles.workPanel} aria-labelledby="installed-integrations-title">
      <h2 id="installed-integrations-title">Интеграции</h2>
      {composition.integrations.length > 0 ? <ul className={styles.configurationRows}>
        {integrations.filter(item => composition.integrations.includes(item.id)).map(item => <li key={item.id}>
          <div><strong>{item.name}</strong><small>{item.summary}</small></div>
        </li>)}
      </ul> : <p>В сборку не добавлены сервисы.</p>}
      <Button asChild variant="outline"><Link href={`${projectPath}/integrations?tab=services`}>Открыть настройки сервисов</Link></Button>
    </section>
    <MaxModuleUpdate key={record.snapshot_id} project={record} />
    <MaxModuleIntegrationSettings id={record.id} assistant={composition.modules.includes("assistant")}
      payments={composition.modules.includes("payments")} onlinePayments={composition.integrations.includes("yookassa")} />
  </>;
}

export function MaxModuleProjectWorkspace({ id, email }: { id: string; email: string }) {
  const client = useQueryClient();
  const searchParams = useSearchParams();
  const requested = searchParams.get("view");
  const section = panels.find(item => item.id === requested) ?? panels[0];
  const escapedId = encodeURIComponent(id);
  const base = `/max/modules/${escapedId}`;
  const projectPath = `/max/${escapedId}`;
  const key = moduleProjectQueryKey(id);
  const [previewSession, setPreviewSession] = useState<{ section: PreviewPanel; snapshotId?: string | null; url: string }>();
  const project = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getModuleProject(id, signal),
    refetchInterval: query => {
      const state = query.state.data?.state;
      return state && state !== "ready" && state !== "failed" ? 4000 : false;
    },
  });
  const install = useMutation({
    mutationFn: () => installModuleProject(id),
    onMutate: () => client.cancelQueries({ queryKey: key }),
    onSuccess: record => client.setQueryData<ModuleProject>(key, record),
    onError: () => client.invalidateQueries({ queryKey: key }),
  });
  const preview = useMutation({
    mutationFn: (_target: { section: PreviewPanel; snapshotId?: string | null }) => openModulePreview(id),
    onSuccess: (result, target) => setPreviewSession({ ...target, url: result.url }),
  });
  const record = project.data;
  const state = record?.state;
  const error = state === "ready" ? (project.error ?? preview.error)
    : state === "preparing" ? null : install.error;
  const previewPanel = section.id === "app" || section.id === "operations" ? section.id : undefined;
  const frameUrl = previewSession?.section === previewPanel && previewSession?.snapshotId === record?.snapshot_id
    ? previewSession?.url : undefined;

  return <div data-max-studio className="max-studio-workspace">
    <MaxStudioHeader email={email} showLearning={false} />
    <main className="max-projects-main"><div className={`max-projects-content ${styles.workspace}`}>
      <Link href="/max/modules" className={styles.back}><ArrowLeft aria-hidden="true" /> Сборка из модулей</Link>
      <header className={styles.projectHeader}>
        <h1>{record?.name ?? "Модульное приложение"}</h1>
        {state === "ready" && <span className={styles.buildStatus} role="status">Сборка готова</span>}
      </header>
      {error && <p role="alert" className={styles.warning}>{describeApiError(error)}</p>}
      {record && record.state !== "ready" && <ModuleInstallation state={record.state} starting={install.isPending} start={() => install.mutate()} />}
      {!record && <section className={`${styles.workPanel} ${styles.installationPanel}`} aria-labelledby="module-load-title">
        <h2 id="module-load-title" role="status">{project.isFetching ? "Проверяем состояние проекта" : "Не удалось загрузить проект"}</h2>
        {project.isError && <p>{describeApiError(project.error)}</p>}
        {project.isError && <Button size="lg" disabled={project.isFetching} onClick={() => void project.refetch()}>Проверить ещё раз</Button>}
      </section>}
      {state === "preparing" && project.isRefetchError && <p role="status" className={styles.warning}>
        Временно не удаётся проверить статус. Попробуем снова автоматически.
      </p>}
      {record && state === "ready" && <div className={styles.projectLayout}>
        <nav className={styles.projectNav} aria-label="Управление модульным приложением">
          {panels.map(({ id: panel, label, icon: Icon }) => <Link key={panel} href={projectPanel(base, panel)}
            aria-current={section.id === panel ? "page" : undefined}>
            <Icon aria-hidden="true" />{label}
          </Link>)}
        </nav>
        <div className={styles.projectContent}>
          {section.id === "overview" && <WorkspaceOverview record={record} base={base} />}
          {section.id === "app" && <MaxModuleInterfaceEditor key={record.snapshot_id} project={record} />}
          {previewPanel && <section className={styles.workPanel} aria-labelledby="module-preview-heading">
            <div className={styles.workPanelTitle}>
              <div><h2 id="module-preview-heading">{previewPanel === "operations" ? "Кабинет администратора" : "Живое приложение"}</h2>
                <p>{previewPanel === "operations" ? "Изменения здесь сохраняются в данных проекта." : "Проверьте установленную сборку с правами владельца."}</p></div>
              <Button variant={frameUrl ? "outline" : "primary"} disabled={preview.isPending}
                onClick={() => preview.mutate({ section: previewPanel, snapshotId: record.snapshot_id })}>
                {preview.isPending ? "Открываем…" : frameUrl ? "Обновить" : previewPanel === "operations" ? "Открыть кабинет" : "Открыть предпросмотр"}
              </Button>
            </div>
            {frameUrl && <div className={styles.frameStage} data-wide={previewPanel === "operations"}>
              <iframe title={previewPanel === "operations" ? "Кабинет администратора" : "Живое приложение"}
                className={styles.installedPreview} src={frameUrl} referrerPolicy="no-referrer" />
            </div>}
          </section>}
          {section.id === "app" && <MaxModuleAppearance id={id} changed={() => setPreviewSession(undefined)} />}
          {section.id === "modules" && <InstalledModules record={record} projectPath={projectPath} />}
          {section.id === "publish" && <section className={styles.workPanel} aria-labelledby="module-publish-heading">
            <div className={styles.workPanelTitle}>
              <h2 id="module-publish-heading">Публикация в MAX</h2>
              <Button asChild variant="outline"><Link href={`${projectPath}/integrations`}>Настроить бота <ArrowUpRight aria-hidden="true" /></Link></Button>
            </div>
            <MaxLaunchPanel project={{ id, name: record.name, template: "max_miniapp" }} standalone />
          </section>}
        </div>
      </div>}
    </div></main>
  </div>;
}
