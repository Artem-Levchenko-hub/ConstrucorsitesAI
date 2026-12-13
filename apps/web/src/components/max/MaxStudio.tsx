"use client";

import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ComponentProps, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, FolderKanban, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { connectAppIntegration, getIntegrationCatalog } from "@/lib/api/app-integrations";
import { describeApiError } from "@/lib/api/errors";
import { peekLandingPrompt, takeLandingPrompt } from "@/lib/landing-prompt";
import { createProject, listProjects } from "@/lib/api/projects";
import { MAX_DEFAULT_SUMMARY, availableManagementModules, briefManagementModuleOptOuts, briefSupportEmail, buildMaxProjectPrompt, newProjectManagementModules, selectedMaxAppTypes, serializeMaxProjectFeatures, type MaxProjectBrief } from "@/lib/max-brief";
import { completeMaxProjectDraft, dismissEmptyMaxProjectDraft, emptyMaxProjectDraft, hasMaxProjectDraftAnswers, readMaxProjectDraft, replaceMaxProjectDraft, saveMaxProjectDraft, startMaxProjectDraft, type MaxProjectDraft, type MaxProjectDraftOwner } from "@/lib/max-project-draft";
import { deleteModuleDraft, emptyStorageSnapshot, moduleDraftLabel, readModuleDraftRows, subscribeToModuleStorage, type ModuleDraftRow } from "@/lib/max-module-draft";
import { containsChatSecret, resolveChatCredential } from "@/lib/max-chat-credentials";
import { extractInitialCatalog } from "@/lib/max-catalog-brief";
import { newMaxContentItem } from "@/lib/max-catalog";
import { initialCatalogError, publicInitialCatalog, publicMaxBriefText } from "@/lib/max-initial-catalog";
import { useOwnerChatQuota } from "@/hooks/useOwnerChatQuota";
import { FREE_CHAT_UPGRADE_MESSAGE } from "@/lib/owner-chat-quota";
import { OwnerChatQuotaNotice } from "@/components/workspace/OwnerChatQuotaNotice";
import { useLearningGate } from "@/components/learning/LearningProvider";
import { MaxStudioDraftCard, MaxStudioProjectCard } from "./MaxStudioProjectCard";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { MAX_STATUS_COPY } from "@/lib/max-status-copy";
import { MaxAgentIdeas, MaxStudioIdeas, type MaxStudioIdea } from "./MaxStudioIdeas";
import { MaxProjectWizard } from "./MaxProjectWizard";
import { MaxInitialCatalog } from "./MaxInitialCatalog";
import { useStudioActivity } from "@/lib/use-studio-activity";
import "./max-studio.css";

const draftSources = ["wizard", "landing"] as const;
type DraftSource = typeof draftSources[number];

function ownerOfDraft(email: string, source: DraftSource): MaxProjectDraftOwner {
  return source === "wizard" ? email : { email, source };
}

type StudioProps = { email: string; ownerKey?: string; release?: string; openCodeDemo?: boolean };
const legacyDraftSteps = ["Описать приложение", "Указать аудиторию и главное действие", "Выбрать функции и оформление", "Проверить описание и создать приложение"];

export function MaxStudio(props: StudioProps) {
  // A changed authenticated owner gets a distinct in-memory and durable draft.
  return <OwnedMaxStudio key={props.ownerKey ?? props.email.trim().toLowerCase()} {...props} />;
}

function OwnedMaxStudio({ email, ownerKey = email, release, openCodeDemo = false }: StudioProps) {
  useStudioActivity(release);
  const router = useRouter();
  const quota = useOwnerChatQuota();
  const qc = useQueryClient();
  const learning = useLearningGate();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [search, setSearch] = useState("");
  const searchField = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState<MaxProjectDraft>(emptyMaxProjectDraft);
  const draftRef = useRef(draft);
  const completedDraft = useRef(false);
  const mounted = useRef(false);
  const [draftReady, setDraftReady] = useState(false);
  const [draftSource, setDraftSource] = useState<DraftSource>("wizard");
  const [draftsBySource, setDraftsBySource] = useState<Record<DraftSource, MaxProjectDraft | null>>({ wizard: null, landing: null });
  const [draftFailures, setDraftFailures] = useState<Partial<Record<DraftSource, boolean>>>({});
  const [waitingBrief, setWaitingBrief] = useState(false);
  const draftStorageFailed = draftFailures[draftSource];
  const rawModuleDrafts = useSyncExternalStore(
    subscribeToModuleStorage,
    () => openCodeDemo ? emptyStorageSnapshot() : readModuleDraftRows(ownerKey),
    emptyStorageSnapshot,
  );
  const needle = search.trim().toLocaleLowerCase("ru-RU");
  const { name, idea, appTypes, audience, primaryAction, features, brandColors, managementModules,
    managementModuleOptOuts, catalogDraft } = draft;
  const appType = appTypes[0];
  const safeIdea = useMemo(() => publicMaxBriefText(idea), [idea]);
  const supportEmail = draft.supportEmail ?? briefSupportEmail(safeIdea) ?? "";
  const moduleOptOuts = [...new Set([...managementModuleOptOuts, ...briefManagementModuleOptOuts(safeIdea)])];
  const modules = newProjectManagementModules(appType, managementModules, appTypes, moduleOptOuts);
  const availableModules = availableManagementModules(moduleOptOuts);
  const proposedCatalog = useMemo(() => {
    const result = extractInitialCatalog(safeIdea);
    return { ...result, items: result.items.map(item => ({ ...newMaxContentItem(), ...item })) };
  }, [safeIdea]);
  const initialContent = catalogDraft?.items ?? proposedCatalog.items;
  const tooManyItems = catalogDraft?.tooManyItems ?? proposedCatalog.tooManyItems;
  // Reviewing supplied data does not select a mandatory product catalog screen.
  // An edited empty draft is an explicit decision and must survive reload.
  const reviewCatalog = availableModules.includes("catalog") && (
    modules.includes("catalog") || initialContent.length > 0 || catalogDraft !== null || tooManyItems
  );
  const catalogError = reviewCatalog ? initialCatalogError(publicInitialCatalog(initialContent), tooManyItems) : null;

  const projects = useQuery({ queryKey: learning ? ["projects", learning.userKey] : ["projects"], queryFn: listProjects });
  const allMaxProjects = useMemo(() => (projects.data ?? []).filter(project =>
    project.template === "max_miniapp" && !(openCodeDemo && project.source === "modules"),
  ), [openCodeDemo, projects.data]);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  function updateDraft(patch: Partial<MaxProjectDraft>) {
    if (completedDraft.current) return;
    const next = { ...draftRef.current, ...patch };
    draftRef.current = next;
    setDraft(next);
    setDraftsBySource(current => ({ ...current, [draftSource]: next }));
    const saved = saveMaxProjectDraft(ownerOfDraft(email, draftSource), next);
    setDraftFailures(current => ({ ...current, [draftSource]: !saved }));
  }

  // Save the incoming brief in its own slot when the ordinary draft exists.
  // Consume the handoff only after writing that slot, and show both in the cabinet.
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => {
      const wizard = readMaxProjectDraft(email);
      const landingOwner = ownerOfDraft(email, "landing");
      const landing = openCodeDemo ? readMaxProjectDraft(landingOwner) : null;
      const recovered = { wizard, landing };
      const pending = !wizard || openCodeDemo ? peekLandingPrompt() : null;
      const source = wizard ? "landing" : "wizard";
      if (pending && !recovered[source]) {
        const next = { ...emptyMaxProjectDraft(), idea: pending };
        recovered[source] = next;
        const persisted = startMaxProjectDraft(ownerOfDraft(email, source), next);
        setDraftFailures({ [source]: !persisted });
        if (persisted && peekLandingPrompt() === pending) takeLandingPrompt();
      } else if (pending) {
        setWaitingBrief(true);
      }
      const active = recovered.wizard ? "wizard" : "landing";
      const next = recovered[active] ?? draftRef.current;
      draftRef.current = next;
      setDraft(next);
      setDraftSource(active === "landing" && !recovered.landing ? "wizard" : active);
      setDraftsBySource(recovered);
      setDialogOpen(!(recovered.wizard && recovered.landing) && Boolean(pending || (openCodeDemo && (wizard || landing))));
      setDraftReady(true);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [email, openCodeDemo]);
  const maxProjects = useMemo(() => {
    return allMaxProjects.filter(project => !needle || project.name.toLocaleLowerCase("ru-RU").includes(needle));
  }, [allMaxProjects, needle]);

  const create = useMutation({
    mutationFn: async () => {
      const submittedDraftId = draft.id;
      const submittedOwner = email;
      const submittedSource = draftSource;
      if (quota.initialExhausted) throw new Error(FREE_CHAT_UPGRADE_MESSAGE);
      const content = reviewCatalog ? publicInitialCatalog(initialContent) : [];
      if (catalogError) throw new Error(catalogError);
      const brief = {
        name, idea, appType, appTypes, audience, primaryAction, features, brandColors,
        supportEmail: draft.supportEmail ?? (supportEmail || undefined),
        managementModules: modules,
        managementModuleOptOuts: moduleOptOuts,
        catalogItemCount: reviewCatalog ? content.length : undefined,
      };
      const rawPrompt = buildMaxProjectPrompt(brief);
      const hasCredential = containsChatSecret(rawPrompt);
      const safeName = publicMaxBriefText(name);
      const safeAudience = publicMaxBriefText(audience);
      const safePrimaryAction = publicMaxBriefText(primaryAction);
      const safeBrandColors = publicMaxBriefText(brandColors);
      let prompt = buildMaxProjectPrompt({
        ...brief,
        name: safeName,
        idea: safeIdea,
        audience: safeAudience,
        primaryAction: safePrimaryAction,
        brandColors: safeBrandColors,
      });
      const project = await createProject({
        name: safeName, template: "max_miniapp",
        // Unspecified UI choices do not deny SDK capabilities. Only explicit
        // exclusions constrain availability; these do not activate integrations.
        management_module_opt_outs: moduleOptOuts,
        // The owner can start the order queue and choose its payment mode in Team.
        staff_settings: { leads_enabled: modules.includes("leads"), orders_mode: null, prep_minutes: 7 },
        max_config: {
          app_name: safeName,
          app_type: appType,
          summary: MAX_DEFAULT_SUMMARY,
          audience: safeAudience,
          primary_action: safePrimaryAction,
          features: serializeMaxProjectFeatures({ appType, appTypes, features }),
          // Retain the deployed config contract without imposing a visual preset.
          style: "brand",
          brand_colors: safeBrandColors,
          content,
          operator: { legal_name: "" },
          support: { email: supportEmail.trim() || null, response_time: "Ответим в течение 2 рабочих дней" },
          legal: {
            age_rating: "0+",
            has_sales: appTypes.includes("catalog"),
            has_user_content: false,
            marketing_notifications: features.includes("Уведомления бота"),
            personal_data_consent: true,
            terms_accepted: false,
            policy_url: "",
          },
          max_url_attached: false,
          management_modules: availableModules,
        },
      });
      let credentialReady = !hasCredential;
      if (hasCredential) {
        try {
          const catalog = await getIntegrationCatalog(project.id);
          const resolution = resolveChatCredential(
            rawPrompt,
            catalog.providers,
            rawPrompt,
          );
          if (resolution.kind === "match") {
            const { provider, secretField, secret, safePrompt } = resolution.value;
            await connectAppIntegration(project.id, provider.key, {
              [secretField.key]: secret,
            });
            prompt = safePrompt;
            credentialReady = true;
          }
        } catch {
          credentialReady = false;
        }
      }
      return { project, prompt, credentialReady, submittedDraftId, submittedOwner, submittedSource };
    },
    onSuccess: ({ project, prompt, credentialReady, submittedDraftId, submittedOwner, submittedSource }) => {
      completeMaxProjectDraft(ownerOfDraft(submittedOwner, submittedSource), submittedDraftId);
      // An old owner's accepted creation remains theirs after navigation. Do
      // not route or mutate the visible state of a remounted/different owner.
      if (!mounted.current || submittedOwner !== email) return;
      completedDraft.current = true;
      setDraftsBySource(current => ({ ...current, [submittedSource]: null }));
      qc.invalidateQueries({ queryKey: ["projects"] });
      if (!credentialReady) {
        toast.warning("Проект создан, но ключ не подключён", {
          description:
            "Откройте проект и вставьте в чат точное название провайдера вместе с ключом ещё раз.",
        });
        router.push(`/max/${project.id}`);
        return;
      }
      toast.success("MAX Mini App создан", { description: "Открываем студию для первой сборки." });
      try {
        window.sessionStorage.setItem(`omnia:max:starter:${project.id}`, prompt);
        router.push(`/max/${project.id}?starter=1`);
      } catch {
        router.push(`/max/${project.id}?p=${encodeURIComponent(prompt)}`);
      }
    },
    onError: (error: unknown) => {
      if (!mounted.current) return;
      toast.error("Не удалось создать приложение", {
        description: describeApiError(error, "Попробуйте ещё раз."),
      });
    },
  });

  function showDraft(next: MaxProjectDraft, source: DraftSource) {
    draftRef.current = next;
    setDraft(next);
    setDraftSource(source);
    setDraftsBySource(current => ({ ...current, [source]: next }));
    setDialogOpen(true);
  }

  function openWizard() {
    if (!draftReady || completedDraft.current) return;
    if (draftsBySource.wizard || readMaxProjectDraft(email)) {
      resumeDraft("wizard");
      return;
    }
    const current = draftSource === "wizard" ? draftRef.current : emptyMaxProjectDraft();
    const persisted = startMaxProjectDraft(email, current);
    setDraftFailures(previous => ({ ...previous, wizard: !persisted }));
    showDraft(current, "wizard");
  }

  function applyIdea(idea: MaxStudioIdea) {
    if (!draftReady || completedDraft.current) return;
    const saved = readMaxProjectDraft(email);
    const current = draftsBySource.wizard;
    const dirty = (current && hasMaxProjectDraftAnswers(current)) || (saved && hasMaxProjectDraftAnswers(saved));
    if (dirty && !window.confirm("Заменить текущий черновик выбранной идеей?")) return;
    const replacement: MaxProjectDraft = {
      ...emptyMaxProjectDraft(),
      name: idea.title,
      idea: idea.idea,
      appType: idea.appType,
      appTypes: [idea.appType],
      audience: idea.audience,
      primaryAction: idea.primaryAction,
    };
    const persisted = saved
      ? replaceMaxProjectDraft(email, saved.id, replacement)
      : startMaxProjectDraft(email, replacement);
    if (!persisted) {
      toast.warning("Не удалось заменить черновик", {
        description: "Обновите страницу и проверьте сохранённую идею.",
      });
      return;
    }
    setDraftFailures(current => ({ ...current, wizard: false }));
    showDraft(replacement, "wizard");
  }

  function resumeDraft(source: DraftSource) {
    if (completedDraft.current) return;
    const saved = draftFailures[source] ? draftsBySource[source] : readMaxProjectDraft(ownerOfDraft(email, source));
    if (!saved) {
      toast.warning("Сохранённый черновик недоступен", { description: "Обновите страницу и проверьте его ещё раз." });
      return;
    }
    showDraft(saved, source);
  }

  function changeWizardOpen(open: boolean) {
    if (!open && !hasMaxProjectDraftAnswers(draftRef.current)) {
      const owner = ownerOfDraft(email, draftSource);
      dismissEmptyMaxProjectDraft(owner, draftRef.current);
      const saved = readMaxProjectDraft(owner);
      setDraftsBySource(current => ({ ...current, [draftSource]: saved }));
      if (saved) {
        draftRef.current = saved;
        setDraft(saved);
      }
    }
    setDialogOpen(open);
  }

  function updateBrief(patch: Partial<Omit<MaxProjectBrief, "catalogItemCount">>) {
    const { managementModuleOptOuts: excluded, ...fields } = patch;
    const changingTypes = patch.appTypes !== undefined || patch.appType !== undefined;
    const nextTypes = patch.appTypes !== undefined
      ? selectedMaxAppTypes(appType, patch.appTypes)
      : patch.appType !== undefined ? [patch.appType] : appTypes;
    updateDraft({ ...fields, ...(changingTypes ? { appTypes: nextTypes, appType: nextTypes[0] } : {}),
      managementModuleOptOuts: excluded === undefined ? draftRef.current.managementModuleOptOuts : [...excluded] });
  }

  const legacyStep = draft.wizardStep ?? 0;
  const moduleDrafts = JSON.parse(rawModuleDrafts ?? "[]") as ModuleDraftRow[];
  const drafts = [
    ...moduleDrafts,
    ...draftSources.flatMap(source => {
      const saved = draftsBySource[source];
      if (!draftReady || !saved) return [];
      const step = saved.wizardStep ?? 0;
      return [{ id: source, name: saved.name || (source === "landing" ? "Новый бриф с главной" : ""),
        done: step, total: legacyDraftSteps.length, next: legacyDraftSteps[step] }];
    }),
  ];
  const visibleDrafts = drafts.map(item => ({ ...item, label: moduleDraftLabel(item.name, "snapshot" in item ? item.id : undefined) }))
    .filter(item => item.label.toLocaleLowerCase("ru-RU").includes(needle));
  const visibleCount = maxProjects.length + visibleDrafts.length;
  const totalCount = allMaxProjects.length + drafts.length;
  function createAction(content: ReactNode, props: ComponentProps<typeof Button> & { "data-learning"?: string }) {
    if (openCodeDemo) {
      return <Button {...props} type="button" data-product-action="start_builder" onClick={openWizard}
        disabled={!draftReady || quota.initialExhausted || create.isPending || create.isSuccess}>{content}</Button>;
    }
    return <Button asChild {...props}><Link data-product-action="start_builder" href="/max/modules">{content}</Link></Button>;
  }

  const projectLoadError = <section role="alert" className="max-projects-empty">
    <CircleAlert className="mx-auto size-7 text-danger-fg" />
    <h2>{MAX_STATUS_COPY.projects.title}</h2>
    <p>{MAX_STATUS_COPY.projects.hint}</p>
    <Button variant="outline" disabled={projects.isFetching} onClick={() => void projects.refetch()}>{MAX_STATUS_COPY.projects.retry}</Button>
  </section>;

  return (
    <div data-max-studio className="max-studio-workspace">
      <ProductMetricsScreen route="projects" />
      <MaxStudioHeader email={email} showLearning={false} />
      <main className="max-projects-main">
        <div className="max-projects-content">
          <div className="max-projects-heading">
            <div>
              <p className="omnia-kicker text-accent">Ваша студия</p>
              <h1><span className="max-projects-title-prefix">Мои </span>приложения</h1>
            </div>
            {createAction(
              <><Plus aria-hidden="true" className="size-4" /><span>Создать<span className="max-projects-action-suffix"> приложение</span></span></>,
              { size: "lg", "aria-label": "Создать приложение", "data-learning": "create-project",
                className: "shrink-0 max-[600px]:h-12 max-[600px]:gap-1.5 max-[600px]:rounded-2xl max-[600px]:px-3.5" },
            )}
          </div>

          {openCodeDemo && !dialogOpen && <OwnerChatQuotaNotice {...quota} initialOnly />}
          {draftsBySource.wizard && draftsBySource.landing && !dialogOpen && (
            <p role="status" className="text-sm text-fg-secondary">
              {waitingBrief
                ? "С главной поступил ещё один бриф. Завершите один из открытых черновиков, чтобы продолжить с ним."
                : "Сохранены черновик и новый бриф с главной. Выберите, с чего продолжить."}
            </p>
          )}
          <div className="max-projects-toolbar">
            <label data-learning="projects-search" className="max-projects-search">
              <Search className="size-4 shrink-0" aria-hidden="true" />
              <Input ref={searchField} type="search" aria-label="Найти проект" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Найти проект" />
            </label>
            {projects.isSuccess && <span className="max-projects-count text-sm text-fg-secondary" data-filtering={Boolean(search.trim())} aria-live="polite">
              {needle ? `Найдено: ${visibleCount} из ${totalCount}` : `Всего: ${totalCount}`}
            </span>}
          </div>

          {projects.isPending && !visibleCount ? (
            <div role="status" aria-label="Загрузка приложений" className="space-y-3">
              <span className="sr-only">Загружаем приложения</span>
              {Array.from({ length: 3 }).map((_, index) => <Skeleton key={index} className="h-28 rounded-lg" />)}
            </div>
          ) : projects.isError && !visibleCount ? projectLoadError : needle && !visibleCount ? (
            <section className="max-projects-empty">
              <h2>Ничего не найдено</h2>
              <p>Попробуйте другое название или сбросьте поиск.</p>
              <Button variant="outline" onClick={() => setSearch("")}>Сбросить поиск</Button>
            </section>
          ) : totalCount === 0 ? (
            <section className="max-projects-empty">
              <FolderKanban className="mx-auto size-7 text-accent" />
              <h2>Первого приложения ещё нет</h2>
              <p>{openCodeDemo ? "Опишите задачу своими словами или возьмите за основу одну из идей ниже." : "Соберите приложение из готовых блоков."}</p>
              {createAction("Создать первое приложение", { className: "max-[600px]:h-12" })}
            </section>
          ) : (
            <section className="max-projects-list" aria-label="Приложения" oai-annotation-container="">
              <div className="max-projects-list-heading" aria-hidden="true">
                <span>Приложение</span><span>Состояние</span><span>Следующее действие</span>
              </div>
              {visibleDrafts.map(item => <MaxStudioDraftCard key={item.id} label={item.label} done={item.done} total={item.total} next={item.next}
                fallbackFocus={searchField} action={"snapshot" in item ? {
                  href: `/max/modules?draft=${item.id}`,
                  remove: () => deleteModuleDraft(ownerKey, item.id, item.snapshot),
                } : { open: () => resumeDraft(item.id) }} />)}
              {maxProjects.map((project) => <MaxStudioProjectCard key={project.id} project={project} fallbackFocus={searchField} />)}
            </section>
          )}
          {projects.isError && visibleCount > 0 && projectLoadError}

          {!projects.isPending && !projects.isError && !needle && (openCodeDemo
            ? <MaxAgentIdeas onPick={applyIdea} disabled={!draftReady || create.isPending || create.isSuccess} />
            : <MaxStudioIdeas />)}
        </div>
      </main>
      <MaxProjectWizard
        open={dialogOpen}
        onOpenChange={changeWizardOpen}
        pending={create.isPending}
        progress={{ step: legacyStep, change: wizardStep => updateDraft({ wizardStep }) }}
        submitDisabled={quota.initialExhausted || Boolean(catalogError)}
        quotaNotice={<><OwnerChatQuotaNotice {...quota} initialOnly />{draftStorageFailed && <p role="status" className="text-sm text-fg-secondary">Не удалось сохранить черновик в этом браузере. Не закрывайте страницу до создания проекта.</p>}</>}
        initialCatalog={reviewCatalog && <MaxInitialCatalog
          items={initialContent}
          pending={create.isPending}
          tooManyItems={tooManyItems}
          descriptionChanged={catalogDraft !== null && catalogDraft.source !== safeIdea}
          error={catalogError}
          onChange={(items) => updateDraft({ catalogDraft: { source: safeIdea, items, tooManyItems: tooManyItems && items.length > 0 } })}
          onReset={() => updateDraft({ catalogDraft: null })}
        />}
        values={{ name, idea, appType, appTypes, audience, primaryAction, features, brandColors, supportEmail, managementModules, managementModuleOptOuts }}
        onChange={updateBrief}
        onSubmit={() => create.mutateAsync()}
      />
    </div>
  );
}
