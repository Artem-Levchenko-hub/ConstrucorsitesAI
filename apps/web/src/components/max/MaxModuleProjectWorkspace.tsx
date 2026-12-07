"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useLayoutEffect, useRef, useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, ArrowUpRight, Boxes, BriefcaseBusiness, Check, ChevronDown, Circle, LayoutDashboard, LoaderCircle, Palette, Rocket, Smartphone, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  getModuleCatalog, getModuleProject, installModuleProject, moduleInterfaceQuery, moduleProjectQueryKey, moduleThemeQuery, openModulePreview,
  type ModuleAppearanceCatalog, type ModuleProject, type ModuleTheme,
} from "@/lib/api/max-module-projects";
import { compileComposition, integrations, modules, presets } from "@/lib/max-composer";
import { installPreviewSessionRenewal } from "@/lib/max-preview-session-renewal";
import { MaxLaunchPanel } from "./MaxLaunchPanel";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";
import { MaxModulePreview } from "./MaxModulePreview";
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
  { id: "appearance", label: "Оформление", icon: Palette },
  { id: "operations", label: "Управление", icon: BriefcaseBusiness },
  { id: "modules", label: "Модули и интеграции", icon: Boxes },
  { id: "publish", label: "Публикация", icon: Rocket },
] as const;
type Panel = typeof panels[number]["id"];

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
    { id: "appearance", title: "Оформление", description: "Настройте внешний вид и откройте живой предпросмотр.", icon: Palette },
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

function SavedModuleProjectPreview({ record, team = false }: { record: ModuleProject; team?: boolean }) {
  const { data } = useQuery(moduleThemeQuery(record.id));
  const theme = data?.theme;
  const hasAppearance = Boolean(theme?.palette_id || theme?.typography_id);
  const appearance = useModuleAppearanceCatalog(hasAppearance);
  return <>
    {hasAppearance && appearance.isError && !appearance.data && <div className={styles.workPanel}>
      <p role="alert">Не удалось загрузить сохранённое оформление.</p>
      <Button type="button" variant="outline" disabled={appearance.isFetching} onClick={() => void appearance.refetch()}>
        Повторить загрузку
      </Button>
    </div>}
    <ModuleProjectPreview record={record} team={team} theme={theme} appearanceCatalog={appearance.data} />
  </>;
}

function ModuleProjectPreview({ record, theme, appearanceCatalog, appearanceStage = false, team = false }: {
  record: ModuleProject; theme?: ModuleTheme; appearanceCatalog?: ModuleAppearanceCatalog; appearanceStage?: boolean; team?: boolean;
}) {
  const design = useQuery(moduleInterfaceQuery(record));
  const hasCatalog = record.composition.modules.includes("catalog");
  const catalog = useInfiniteQuery({
    queryKey: ["max-module-catalog", record.id, record.snapshot_id],
    queryFn: ({ pageParam, signal }) => getModuleCatalog(record.id, pageParam, signal),
    getNextPageParam: page => page.next_cursor ?? undefined,
    initialPageParam: null as string | null,
    enabled: hasCatalog,
    refetchOnMount: "always",
    retry: false,
  });
  const projectPath = `/max/modules/${encodeURIComponent(record.id)}`;
  const manageHref = projectPanel(projectPath, "operations");
  return <MaxModulePreview manageHref={team ? undefined : manageHref} catalogHref={team ? undefined : `${manageHref}&section=catalog`}
    layout={appearanceStage ? "draft" : team ? "team" : "project"}
    projectName={record.name} preset={record.composition.preset} projectData appearanceStage={appearanceStage}
    composition={compileComposition(record.composition)} design={design.data?.design} theme={theme} appearanceCatalog={appearanceCatalog}
    catalog={hasCatalog ? {
      items: catalog.data?.pages.flatMap(page => page.items.map(item => ({
        id: item.id, name: item.name, detail: item.description,
        price: item.price_minor / 100, stock: item.in_stock, category: item.category, photo: item.photo, bookable: item.bookable,
      }))) ?? [],
      pending: catalog.isPending,
      failed: catalog.isError,
      retry: () => void (catalog.isFetchNextPageError ? catalog.fetchNextPage() : catalog.refetch()),
      more: catalog.hasNextPage ? () => void catalog.fetchNextPage() : undefined,
      loadingMore: catalog.isFetchingNextPage,
    } : undefined}
    action={!appearanceStage && !team && <div className={styles.previewActions}>
      <Button asChild variant="outline"><a href="#module-interface-title"><Sparkles aria-hidden="true" />ИИ-фронтенд</a></Button>
      <Button asChild variant="outline"><Link href={projectPanel(projectPath, "appearance")}><Palette aria-hidden="true" />Оформление</Link></Button>
      <Button asChild><Link href={projectPanel(projectPath, "publish")}><Rocket aria-hidden="true" />К публикации</Link></Button>
    </div>} />;
}

type CabinetSection = "team" | "catalog";

function ModuleCabinetFrame({ projectId, session, section }: {
  projectId: string; session: Awaited<ReturnType<typeof openModulePreview>>; section: CabinetSection;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [started, setStarted] = useState(false);
  const origin = new URL(session.url).origin;
  useLayoutEffect(() => installPreviewSessionRenewal({
    window, origin, frame: () => frame.current?.contentWindow,
    mint: () => openModulePreview(projectId),
  }), [origin, projectId]);
  const path = section === "team" ? "/?section=team#module-team" : "/?section=catalog";
  // Establish the signed owner session before entering a management section.
  return <iframe ref={frame} title="Кабинет администратора" className={styles.installedPreview}
    src={started ? `${origin}${path}` : session.url} referrerPolicy="no-referrer"
    onLoad={started ? undefined : () => setStarted(true)} />;
}

function ModuleAdminCabinet({ record, section }: { record: ModuleProject; section: CabinetSection }) {
  const [showScreens, setShowScreens] = useState(false);
  const session = useQuery({
    queryKey: ["max-module-live-preview", record.id, record.snapshot_id],
    queryFn: () => openModulePreview(record.id),
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  return <section className={styles.workPanel} aria-labelledby="module-preview-heading">
    <header>
      <h2 id="module-preview-heading">{section === "team" ? "Доступ команды в MAX" : "Каталог приложения"}</h2>
      {section === "team" && <p>Добавьте участника по числовому MAX ID и выберите роль.</p>}
    </header>
    {section === "team" && <details className={styles.roleDisclosure} onToggle={event => setShowScreens(event.currentTarget.open)}>
      <summary><Smartphone aria-hidden="true" />Экраны сотрудника и администратора в MAX<ChevronDown aria-hidden="true" /></summary>
      {showScreens && <SavedModuleProjectPreview record={record} team />}
    </details>}
    <div className={styles.frameStage}>
      {session.isFetching || session.isPending ? <div className={styles.previewWait} role="status">
        <LoaderCircle aria-hidden="true" className={styles.installationSpinner} />
        <p>Подключаем кабинет</p>
      </div> : session.isError ? <div className={styles.previewWait}>
        <p role="alert">{describeApiError(session.error, "Не удалось подключиться к приложению.")}</p>
        <Button size="lg" variant="outline" onClick={() => void session.refetch()}>Повторить подключение</Button>
      </div> : <ModuleCabinetFrame projectId={record.id} session={session.data} section={section} />}
    </div>
  </section>;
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
  const record = project.data;
  const cabinetSection = searchParams.get("section") === "catalog" && record?.composition.modules.includes("catalog") ? "catalog" : "team";
  const state = record?.state;
  const error = state === "ready" ? project.error
    : state === "preparing" ? null : install.error;

  return <div data-max-studio className="max-studio-workspace">
    <MaxStudioHeader email={email} showLearning={false} />
    <main className={`max-projects-main ${styles.studioGround}`}><div className={`max-projects-content ${styles.workspace}`}>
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
      {record && state === "ready" && <div className={styles.projectLayout} data-workspace-panel={section.id}>
        <nav className={styles.projectNav} aria-label="Управление модульным приложением">
          {panels.map(({ id: panel, label, icon: Icon }) => <Link key={panel} href={projectPanel(base, panel)}
            aria-current={section.id === panel ? "page" : undefined}>
            <Icon aria-hidden="true" />{label}
          </Link>)}
        </nav>
        <div className={styles.projectContent}>
          {section.id === "overview" && <WorkspaceOverview record={record} base={base} />}
          {section.id === "app" && <SavedModuleProjectPreview key={`${record.id}:${record.snapshot_id}`} record={record} />}
          {section.id === "operations" && <ModuleAdminCabinet key={`${record.id}:${record.snapshot_id}`} record={record} section={cabinetSection} />}
          {section.id === "app" && <MaxModuleInterfaceEditor key={record.snapshot_id} project={record} />}
          {section.id === "appearance" && <section aria-labelledby="module-appearance-title">
            <header className={styles.builderHeading}>
              <h2 id="module-appearance-title">Оформление</h2>
              <p>Меняйте цвета и шрифты и сразу смотрите результат в MAX.</p>
            </header>
            <MaxModuleAppearance key={`${record.id}:${record.snapshot_id}`} id={record.id}
              updateHref={`${projectPanel(base, "modules")}#module-update-title`}
              renderPreview={(theme, appearanceCatalog) => <ModuleProjectPreview record={record} theme={theme}
                appearanceCatalog={appearanceCatalog} appearanceStage />} />
          </section>}
          {section.id === "modules" && <InstalledModules record={record} projectPath={projectPath} />}
          {section.id === "publish" && <section className={styles.workPanel} aria-labelledby="module-publish-heading">
            <div className={styles.workPanelTitle}>
              <h2 id="module-publish-heading">Публикация в MAX</h2>
              <Button asChild variant="outline"><Link href={`${projectPath}/integrations`}>Настроить бота <ArrowUpRight aria-hidden="true" /></Link></Button>
            </div>
            <MaxLaunchPanel project={{ id, name: record.name, template: "max_miniapp" }} moduleHref={projectPanel(base, "modules")} standalone />
          </section>}
        </div>
      </div>}
    </div></main>
  </div>;
}
