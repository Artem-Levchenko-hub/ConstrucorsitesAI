"use client";

import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, Circle, LoaderCircle } from "lucide-react";
import { moduleLink, moduleSteps, type ModuleStep } from "@/lib/max-module-navigation";
import { MaxProjectSetupDialog } from "./MaxProjectSetupDialog";
import { MaxProjectConnections } from "./MaxProjectConnections";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  getModuleCatalog, getModuleProject, installModuleProject, moduleInterfaceQuery, moduleProjectQueryKey, moduleThemeQuery, openModulePreview,
  type ModuleAppearanceCatalog, type ModuleProject, type ModuleTheme,
} from "@/lib/api/max-module-projects";
import { compileComposition } from "@/lib/max-composer";
import { installPreviewSessionRenewal } from "@/lib/max-preview-session-renewal";
import { MaxLaunchPanel } from "./MaxLaunchPanel";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";
import { MaxModuleManagement } from "./MaxModuleManagement";
import { MaxModulePreview } from "./MaxModulePreview";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MaxModuleAppearance, MaxModuleIntegrationSettings } from "./MaxModuleSettings";
import { MaxModuleRefunds } from "./MaxModuleRefunds";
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

function useActiveNavigation(selected: string, visible = true) {
  const ref = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const nav = ref.current;
    if (!visible || !nav) return;
    const center = () => {
      const active = nav.querySelector<HTMLElement>("[aria-current]");
      if (!active || nav.scrollWidth <= nav.clientWidth) return;
      nav.scrollLeft += active.getBoundingClientRect().left - nav.getBoundingClientRect().left
        - (nav.clientWidth - active.clientWidth) / 2;
    };
    center();
    window.addEventListener("resize", center);
    return () => window.removeEventListener("resize", center);
  }, [selected, visible]);
  return ref;
}

function Sections({ id, step, choices, selected }: {
  id: string; step: ModuleStep; choices: [string, string][]; selected: string;
}) {
  const navigation = useActiveNavigation(selected);
  return <nav ref={navigation} className={styles.sections} aria-label="Разделы шага">
    {choices.map(([key, label]) => <Link key={key} href={moduleLink(id, step, key)}
      aria-current={key === selected ? "page" : undefined}>{label}</Link>)}
  </nav>;
}

function ModuleSettings({ record, section }: { record: ModuleProject; section: string }) {
  const { id, composition } = record;
  const assistant = composition.modules.includes("assistant");
  const payments = composition.modules.includes("payments");
  const choices: [string, string][] = [["update", "Состав приложения"], ["services", "Подключения"]];
  if (assistant || payments) choices.push(["settings", "Настройки модулей"]);
  const selected = choices.some(([key]) => key === section) ? section : "update";
  return <>
    <Sections id={id} step="modules" choices={choices} selected={selected} />
    <div className={styles.flowBody} key={selected}>
      {selected === "update" && <MaxModuleUpdate key={record.snapshot_id} project={record} />}
      {selected === "services" && <MaxProjectConnections projectId={id} projectName={record.name} tab="services" modular />}
      {selected === "settings" && <MaxModuleIntegrationSettings id={id} assistant={assistant}
        payments={payments} onlinePayments={composition.integrations.includes("yookassa")} />}
    </div>
  </>;
}

function SavedModuleProjectPreview({ record }: { record: ModuleProject }) {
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
    <ModuleProjectPreview record={record} theme={theme} appearanceCatalog={appearance.data} />
  </>;
}

function ModuleProjectPreview({ record, theme, appearanceCatalog, appearanceStage = false }: {
  record: ModuleProject; theme?: ModuleTheme; appearanceCatalog?: ModuleAppearanceCatalog; appearanceStage?: boolean;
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
  const manageHref = moduleLink(record.id, "operations", "team");
  return <MaxModulePreview manageHref={manageHref} catalogHref={moduleLink(record.id, "operations", "catalog")}
    layout={appearanceStage ? "draft" : "project"}
    projectName={record.name} preset={record.composition.preset} projectData appearanceStage={appearanceStage}
    composition={compileComposition(record.composition)} design={design.data?.design} theme={theme} appearanceCatalog={appearanceCatalog}
    catalog={hasCatalog ? {
      items: catalog.data?.pages.flatMap(page => page.items.map(item => ({
        id: item.id, name: item.name, detail: item.description,
        price: item.price_minor / 100, stock: item.in_stock, category: item.category, photo: item.photo, bookable: item.bookable, kind: item.kind,
      }))) ?? [],
      pending: catalog.isPending,
      failed: catalog.isError,
      retry: () => void (catalog.isFetchNextPageError ? catalog.fetchNextPage() : catalog.refetch()),
      more: catalog.hasNextPage ? () => void catalog.fetchNextPage() : undefined,
      loadingMore: catalog.isFetchingNextPage,
    } : undefined}
    />;
}

type CabinetSection = "team" | "catalog" | "today";

function ModuleCabinetFrame({ projectId, session, section, retry }: {
  retry: () => void;
  projectId: string; session: Awaited<ReturnType<typeof openModulePreview>>; section: CabinetSection;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [phase, setPhase] = useState<"session" | "section" | "ready" | "slow">("session");
  const [entered, setEntered] = useState(false);
  useEffect(() => {
    if (phase === "ready" || phase === "slow") return;
    const timer = window.setTimeout(() => setPhase("slow"), 15000);
    return () => window.clearTimeout(timer);
  }, [phase]);
  const origin = new URL(session.url).origin;
  useLayoutEffect(() => installPreviewSessionRenewal({
    window, origin, frame: () => frame.current?.contentWindow,
    mint: () => openModulePreview(projectId),
  }), [origin, projectId]);
  const path = section === "team" ? "/?section=team#module-team" : section === "catalog" ? "/?section=catalog" : "/";
  // The signed bootstrap already redirects to /. Only deep links need a second navigation.
  function loaded() {
    if (!entered && path !== "/") {
      setEntered(true);
      setPhase("section");
    } else setPhase("ready");
  }
  return <>
    <iframe ref={frame} title="Кабинет администратора" className={styles.installedPreview}
      style={{ visibility: phase === "ready" ? "visible" : "hidden" }}
      src={entered ? `${origin}${path}` : session.url} referrerPolicy="no-referrer"
      onLoad={loaded} onError={() => setPhase("slow")} />
    {phase !== "ready" && <div className={styles.cabinetLoading} role="status">
      <LoaderCircle aria-hidden="true" className={styles.installationSpinner} />
      {phase === "slow" ? <><p>Кабинет открывается дольше обычного.</p>
        <Button variant="outline" onClick={retry}>Подключиться заново</Button></> :
        <p>{phase === "section" ? "Открываем раздел…" : "Загружаем кабинет…"}</p>}
    </div>}
  </>;
}

function DraftAdminCabinet({ record, section }: { record: ModuleProject; section: CabinetSection }) {
  const session = useQuery({
    queryKey: ["max-module-live-preview", record.id, record.snapshot_id],
    queryFn: () => openModulePreview(record.id),
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  return <section className={styles.cabinet} aria-label="Рабочий кабинет">
    <div className={styles.frameStage}>
      {session.isFetching || session.isPending ? <div className={styles.previewWait} role="status">
        <LoaderCircle aria-hidden="true" className={styles.installationSpinner} />
        <p>Подключаем кабинет</p>
      </div> : session.isError ? <div className={styles.previewWait}>
        <p role="alert">{describeApiError(session.error, "Не удалось подключиться к приложению.")}</p>
        <Button size="lg" variant="outline" onClick={() => void session.refetch()}>Повторить подключение</Button>
      </div> : <ModuleCabinetFrame key={section} projectId={record.id} session={session.data} section={section} retry={() => void session.refetch()} />}
    </div>
  </section>;
}

const stepAction = { app:"open_preview", appearance:"open_appearance", modules:"open_modules", operations:"open_management", documents:"open_documents", bot:"open_bot", publish:"open_publish" } as const;

export function MaxModuleProjectWorkspace({ id, email }: { id: string; email: string }) {
  const client = useQueryClient();
  const searchParams = useSearchParams();
  const step = moduleSteps.find(([key]) => key === searchParams.get("view"))?.[0] ?? "app";
  const index = moduleSteps.findIndex(([key]) => key === step);
  const previous = moduleSteps[index - 1];
  const next = moduleSteps[index + 1];
  const [legacyEditor, setLegacyEditor] = useState(false);
  useEffect(() => {
    const read = () => setLegacyEditor(window.location.hash === "#module-interface-title");
    read();
    window.addEventListener("hashchange", read);
    return () => window.removeEventListener("hashchange", read);
  }, [step, searchParams]);
  const section = searchParams.get("section") ?? (step === "app" && legacyEditor ? "interface" : "");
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
  const cabinetChoices: [string, string][] = [["today", "Кабинет"]];
  if (record?.composition.modules.includes("catalog")) cabinetChoices.push(["catalog", "Каталог"]);
  cabinetChoices.push(["team", "Команда"]);
  const refunds = record?.composition.integrations.includes("yookassa") === true;
  if (refunds) cabinetChoices.push(["refunds", "Возвраты"]);
  const cabinetSection = refunds && section === "refunds" ? "refunds"
    : section === "catalog" && record?.composition.modules.includes("catalog")
    ? "catalog" : section === "team" ? "team" : "today";
  const state = record?.state;
  const navigation = useActiveNavigation(step, state === "ready");
  const error = state === "ready" ? project.error
    : state === "preparing" ? null : install.error;

  return <div data-max-studio data-module-flow className="max-studio-workspace">
    <ProductMetricsScreen key={step} route={step === "operations" ? "management" : step === "publish" ? "publish" : "project"} />
    <MaxStudioHeader email={email} showLearning={false} />
    <main className={`max-projects-main ${styles.flowGround}`}>
      <div className={`max-projects-content ${styles.workspace} ${styles.flow}`}>
      <header className={styles.flowHead}>
        <Link href="/max" aria-label="К списку проектов"><ArrowLeft aria-hidden="true" /></Link>
        <h1 title={record?.name}>{record?.name ?? "Модульное приложение"}</h1>
        {state === "ready" && <nav ref={navigation} aria-label="Этапы настройки приложения">
          {moduleSteps.map(([key, label], i) => <Link key={key} data-product-action={stepAction[key]} href={moduleLink(id, key)}
            aria-current={step === key ? "step" : undefined}>
            <span aria-hidden="true">0{i + 1}</span>{label}
          </Link>)}
        </nav>}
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
      {record && state === "ready" && <>
        <div key={step} className={styles.flowStage} data-step={step}>
          {step === "app" && <>
            <Sections id={id} step="app" choices={[["preview", "Три экрана"], ["interface", "ИИ-фронтенд"]]}
              selected={section === "interface" ? "interface" : "preview"} />
            <div className={styles.flowBody} key={section}>
              {section === "interface" ? <MaxModuleInterfaceEditor key={record.snapshot_id} project={record} />
                : <SavedModuleProjectPreview key={record.snapshot_id} record={record} />}
            </div>
          </>}
          {step === "appearance" && <div className={styles.flowBody}>
            <MaxModuleAppearance key={record.snapshot_id} id={id} updateHref={moduleLink(id, "modules")}
              renderPreview={(theme, appearanceCatalog) => <ModuleProjectPreview record={record} theme={theme}
                appearanceCatalog={appearanceCatalog} appearanceStage />} />
          </div>}
          {step === "modules" && <ModuleSettings record={record} section={section} />}
          {step === "operations" && (cabinetSection === "refunds" ? <>
            <Sections id={id} step={step} choices={[["today", "Кабинет"], ["refunds", "Возвраты"]]} selected="refunds" />
            <div className={styles.flowBody}><MaxModuleRefunds key={record.id} project={record.id} /></div>
          </> : <MaxModuleManagement key={record.id} id={record.id} refunds={refunds}>
            <Sections id={id} step={step} choices={cabinetChoices} selected={cabinetSection} />
            <DraftAdminCabinet key={record.snapshot_id} record={record} section={cabinetSection} />
          </MaxModuleManagement>)}
          {step === "documents" && <MaxProjectSetupDialog projectId={id} display="module"
            initialSection={section === "details" || section === "owner" ? section : "policies"} />}
          {step === "bot" && <div className={styles.flowBody}>
            <MaxProjectConnections projectId={id} projectName={record.name} tab="bot" modular />
          </div>}
          {step === "publish" && <div className={styles.flowBody}>
            <MaxLaunchPanel project={{ id, name: record.name, template: "max_miniapp" }} moduleHref={moduleLink(id, "modules")} standalone />
          </div>}
        </div>
        <footer className={styles.flowFooter}>
          <Button asChild variant="outline"><Link href={previous ? moduleLink(id, previous[0]) : "/max"}>
            <ArrowLeft aria-hidden="true" />{previous ? "Назад" : "К проектам"}
          </Link></Button>
          {next && <Button asChild><Link data-product-action={stepAction[next[0]]} href={moduleLink(id, next[0])}>{next[1]} <ArrowRight aria-hidden="true" /></Link></Button>}
        </footer>
      </>}
    </div></main>
  </div>;
}
