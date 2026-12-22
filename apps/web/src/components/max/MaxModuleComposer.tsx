"use client";

import { useProjectHref } from "./StudioProjectLink";
import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import { useEffect, useId, useRef, useState, useSyncExternalStore, type FormEvent, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { getBillingUsage } from "@/lib/api/account";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, ChevronLeft, ChevronRight, CreditCard, ImagePlus, Link2, MessageSquare, Plus, X } from "lucide-react";
import { ModuleChoice } from "./ModuleChoice";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  completeModuleDraft, emptyModuleDraft, emptyStorageSnapshot, isCompletedModuleDraft, moduleDraftKey, moduleDraftRequestId, parseModuleDraft,
  readLegacyModuleDraft, readModuleStorage, saveModuleDraft, subscribeToModuleStorage, type ModuleDraft,
} from "@/lib/max-module-draft";
import { createModuleProject, installModuleProject, moduleProjectQueryKey, type ModuleProjectAppearance } from "@/lib/api/max-module-projects";
import { moduleColorContrastHint, readableModuleColors } from "@/lib/max-module-colors";
import {
  availableIntegrations, compileComposition, moduleInterfaceBriefLimit, modules, presets,
  saveModuleInterfaceBrief, selectionForPreset,
  type ComposerSelection, type IntegrationId, type ModuleId, type PresetId,
} from "@/lib/max-composer";
import { MaxModuleAppearanceLayout, MaxModuleAppearancePicker, useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import { MaxModulePreview } from "./MaxModulePreview";
import { MaxStudioHeader } from "./MaxStudioHeader";
import { ModulePresetIcon } from "./MaxStudioIdeas";
import { moduleLink } from "@/lib/max-module-navigation";
import { publicMaxBriefText } from "@/lib/max-initial-catalog";
import styles from "./max-module-composer.module.css";

const stages = [
  { id: "basics", title: "Основное", heading: "Начнём с основ", lead: "Выберите готовое решение и расскажите о своём приложении.", action: "" },
  { id: "modules", title: "Модули", heading: "Выберите модули", lead: "Нажмите «Как работает», чтобы попробовать модуль до добавления.", action: "К модулям" },
  { id: "addons", title: "Дополнения", heading: "Добавьте нужные функции", lead: "Попробуйте дополнения на примерах и выберите подходящие.", action: "К дополнениям" },
  { id: "appearance", title: "Оформление", heading: "Настройте стиль", lead: "Подберите палитру и шрифты. Изменения видны в превью.", action: "К оформлению" },
  { id: "preview", title: "Предпросмотр", heading: "Ваше приложение в действии", lead: "Проверьте клиентский экран перед сборкой.", action: "К предпросмотру" },
] as const;
type BuilderStage = (typeof stages)[number]["id"];
const moduleGroups = {
  modules: { id: "composer-modules-title", title: "Модули приложения", items: modules.filter(module => !module.addon) },
  addons: { id: "composer-addons-title", title: "Дополнительные модули", items: modules.filter(module => module.addon) },
};
const connectionGroups = [
  { heading: "Уведомления", id: "composer-notifications-title", icon: MessageSquare, integration: "max-notifications" },
  { heading: "Интеграции", id: "composer-integrations-title", icon: CreditCard, integration: "yookassa" },
] as const;
const draftTitles: Record<PresetId, string> = {
  cafe: "Хороший день начинается с кофе",
  retail: "Ваша новая любимая вещь",
  beauty: "Красота начинается с заботы",
};
function toggled<T>(items: T[], id: T, enabled: boolean) {
  return enabled ? [...items, id] : items.filter(item => item !== id);
}

function IntegrationChoice({ icon, name, summary, checked, onChange, action }: {
  icon: ReactNode;
  name: string;
  summary: string;
  action: string;
  checked: boolean;
  onChange: (enabled: boolean) => void;
}) {
  const descriptionId = useId();
  const Indicator = checked ? Check : Plus;
  return <label className={styles.choice} oai-annotatable={name}>
    <input data-product-action={action} className={styles.choiceControl} type="checkbox" aria-label={name} aria-describedby={descriptionId}
      checked={checked} onChange={event => onChange(event.target.checked)} />
    <span className={styles.choiceMark} aria-hidden="true"><Indicator /></span>
    <span className={styles.choiceArt} aria-hidden="true">{icon}</span>
    <strong>{name}</strong>
    <span id={descriptionId} className={styles.choiceDescription}>
      <small>{summary}</small>
    </span>
  </label>;
}

export function MaxModuleComposer({ email, ownerKey, presetId, initialDraftId }: {
  email: string; ownerKey: string; presetId?: PresetId; initialDraftId?: string;
}) {
  const route = useProjectHref();
  const router = useRouter();
  const queryClient = useQueryClient();
  const workspaceScroll = useRef<HTMLElement>(null);
  const stageScroll = useRef<HTMLDivElement>(null);
  const stageHeading = useRef<HTMLHeadingElement>(null);
  const addonsRail = useRef<HTMLDivElement>(null);
  const addonsRailId = useId();
  const focusHeading = useRef(false);
  const initializedDraft = useRef(false);
  const [localDraft, setLocalDraft] = useState<{ snapshot: string | null; fields: ModuleDraft }>();
  const [draftId] = useState(() => initialDraftId ?? crypto.randomUUID());
  const [appearancePane, setAppearancePane] = useState<"settings" | "preview">("settings");
  const [addonEdges, setAddonEdges] = useState({ start: true, end: false });
  const [logo, setLogo] = useState("");
  const [logoError, setLogoError] = useState("");
  const [creating, setCreating] = useState(false);
  const [message, setMessage] = useState("");
  const storageKey = `yleum:module-composer:v1:${ownerKey}`;
  const draftKey = moduleDraftKey(ownerKey, draftId);
  const rawDraft = useSyncExternalStore(subscribeToModuleStorage, () => (
    readModuleStorage(draftKey) ?? (initialDraftId || presetId ? null : readLegacyModuleDraft(storageKey))
  ), emptyStorageSnapshot);
  const fields = localDraft && localDraft.snapshot === rawDraft ? localDraft.fields : parseModuleDraft(rawDraft) ?? emptyModuleDraft;
  const { name, stage, description, headline, interfaceBrief } = fields;
  const homeTitle = publicMaxBriefText(headline);
  const homeDescription = publicMaxBriefText(description);
  // Redacting a key can make text longer than the value entered in the field.
  const homeError = [...homeTitle].length > 60 ? "Сократите заголовок до 60 символов на шаге «Основное»."
    : [...homeDescription].length > 500 ? "Сократите описание до 500 символов на шаге «Основное»." : "";
  const home = homeTitle || homeDescription ? {
    ...(homeTitle && { home_title: homeTitle }),
    ...(homeDescription && { home_description: homeDescription }),
  } : undefined;
  const appearance = fields.appearance ?? {};
  const hasAppearance = Boolean(appearance.palette_id || appearance.typography_id || appearance.custom_colors);
  const catalog = useModuleAppearanceCatalog(stage === "appearance" || hasAppearance);
  const preset = presets.find(item => item.id === (presetId ?? "cafe")) ?? presets[0];
  const selection = fields.selection ?? selectionForPreset(preset);
  const composition = compileComposition(selection);
  const savedConnections = route("/max") === "/max/studio" ? [] : composition.selectedIntegrations.filter(item => !availableIntegrations.includes(item));
  const stageIndex = stages.findIndex(item => item.id === stage);
  const currentStage = stages[stageIndex] ?? stages[0];
  const { data: slots } = useQuery({
    queryKey: ["composer-project-slots", ownerKey],
    queryFn: async () => (await getBillingUsage()).entitlements.find(item => item.key === "max_projects") ?? null,
    enabled: stage === "basics" || stage === "preview",
    refetchOnWindowFocus: "always",
    retry: false,
  });
  const full = slots?.limit != null && slots.used >= slots.limit;
  const previousStage = stages[stageIndex - 1];
  const nextStage = stages[stageIndex + 1];
  const moduleGroup = stage === "modules" || stage === "addons" ? moduleGroups[stage] : null;
  const colorsReady = !appearance.custom_colors || readableModuleColors(appearance.custom_colors);
  const readyToCreate = Boolean(name.trim() && !homeError && composition.selectedModules.length && !composition.warnings.length && colorsReady);
  const brief = interfaceBrief.trim();
  useEffect(() => {
    if (initializedDraft.current) return;
    initializedDraft.current = true;
    if (initialDraftId && !parseModuleDraft(readModuleStorage(draftKey))) router.replace(route("/max"));
  }, [draftKey, initialDraftId, router, route]);
  useEffect(() => () => { if (logo) URL.revokeObjectURL(logo); }, [logo]);
  useEffect(() => {
    if (!focusHeading.current) return;
    focusHeading.current = false;
    stageHeading.current?.focus({ preventScroll: true });
  }, [stage]);

  function updateFields(patch: Partial<ModuleDraft> | ((currentDraft: ModuleDraft) => Partial<ModuleDraft>)) {
    const snapshot = readModuleStorage(draftKey);
    if (isCompletedModuleDraft(snapshot)) {
      router.replace(route("/max"));
      return;
    }
    const currentDraft = snapshot === rawDraft ? fields : parseModuleDraft(snapshot) ?? fields;
    const next = { ...currentDraft, selection: currentDraft.selection ?? selection, ...(typeof patch === "function" ? patch(currentDraft) : patch) };
    const saved = saveModuleDraft(draftKey, next);
    setLocalDraft({ snapshot: saved ?? snapshot, fields: next });
    if (saved && !snapshot && window.location.pathname === route("/max/modules")) {
      const location = new URL(window.location.href);
      location.searchParams.delete("preset");
      location.searchParams.set("draft", draftId);
      window.history.replaceState(window.history.state, "", location);
    }
  }

  function showStage(next: BuilderStage) {
    if (creating || stage === next) return;
    focusHeading.current = true;
    setAppearancePane("settings");
    if (next === "addons") setAddonEdges({ start: true, end: false });
    updateFields({ stage: next });
    if (workspaceScroll.current) workspaceScroll.current.scrollTop = 0;
    if (stageScroll.current) stageScroll.current.scrollTop = 0;
  }

  function scrollAddons(direction: -1 | 1) {
    const rail = addonsRail.current;
    if (!rail || (direction < 0 ? addonEdges.start : addonEdges.end)) return;
    rail.scrollBy({ left: direction * rail.clientWidth * .8 });
  }

  function chooseLogo(file?: File) {
    if (!file) return;
    if (!["image/png", "image/jpeg", "image/webp"].includes(file.type) || file.size > 2 * 1024 * 1024) {
      setLogoError("Выберите PNG, JPG или WebP до 2 МБ.");
      return;
    }
    setLogoError("");
    setLogo(URL.createObjectURL(file));
  }

  function apply(next: ComposerSelection) {
    updateFields({ selection: next });
    setMessage("");
  }

  function applyAppearance(next: ModuleProjectAppearance) {
    updateFields(current => ({ appearance: {
      ...current.appearance,
      ...(next.palette_id !== appearance.palette_id || next.custom_colors !== appearance.custom_colors
        ? { palette_id: next.palette_id, custom_colors: next.custom_colors } : {}),
      ...(next.typography_id !== appearance.typography_id ? { typography_id: next.typography_id } : {}),
    } }));
    setMessage("");
  }

  function updateModule(id: ModuleId, enabled: boolean) {
    updateFields(current => {
      const selected = current.selection ?? selection;
      return { selection: { ...selected, modules: toggled(selected.modules, id, enabled) } };
    });
    setMessage("");
  }

  function updateIntegration(id: IntegrationId, enabled: boolean) {
    updateFields(current => {
      const selected = current.selection ?? selection;
      return { selection: { ...selected, integrations: toggled(selected.integrations, id, enabled) } };
    });
    setMessage("");
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stage !== "preview" || creating || !readyToCreate) return;
    if (isCompletedModuleDraft(readModuleStorage(draftKey))) {
      router.replace(route("/max"));
      return;
    }
    const title = name.trim();
    const draftReceipt = fields;
    const packageSelection: ComposerSelection = {
      preset: selection.preset,
      modules: composition.selectedModules.map(module => module.id),
      integrations: composition.selectedIntegrations.map(integration => integration.id),
    };
    const selectedAppearance = hasAppearance ? {
      ...(appearance.palette_id ? { palette_id: appearance.palette_id } : {}),
      ...(appearance.typography_id ? { typography_id: appearance.typography_id } : {}),
      ...(appearance.custom_colors ? { custom_colors: appearance.custom_colors } : {}),
    } : undefined;
    // Keep the original identity even when an older client already submitted
    // this draft and lost the response. The server checks the initial copy.
    const signature = JSON.stringify(selectedAppearance ? [title, packageSelection, selectedAppearance] : [title, packageSelection]);
    setMessage("");
    setCreating(true);
    try {
      const id = await moduleDraftRequestId(draftId, signature);
      const project = await createModuleProject({
        name: title, request_id: id, composition: packageSelection,
        ...home,
        ...(selectedAppearance ? { appearance: selectedAppearance } : {}),
      });
      if (brief) saveModuleInterfaceBrief(project.id, brief);
      const installed = await installModuleProject(project.id).catch(() => undefined);
      if (installed) queryClient.setQueryData(moduleProjectQueryKey(project.id), installed);
      completeModuleDraft(draftKey, draftReceipt);
      const destination = moduleLink(project.id, "app", brief ? "interface" : undefined);
      router.replace(route(brief ? destination + "#module-interface-title" : destination));
    } catch (error) {
      setMessage(describeApiError(error, "Не удалось создать проект. Попробуйте ещё раз."));
      setCreating(false);
    }
  }

  const phone = <MaxModulePreview key={selection.preset} preset={selection.preset} composition={composition} phoneDevice="iphone-15-pro"
    layout="draft" projectName={name.trim()} logo={logo}
    design={home && { roles: { customer: home } }}
    intro={home ? undefined : { title: draftTitles[selection.preset] }}
    appearance={appearance} appearanceCatalog={catalog.data} appearanceStage={stage === "appearance"} />;

  return <div data-max-studio className="max-studio-workspace">
    <ProductMetricsScreen key={stage} route="builder" showNotice={false} />
    <MaxStudioHeader email={email} showLearning={false} constructorPage="modules" />
    <main ref={workspaceScroll} className={`max-projects-main ${styles.studioGround} ${styles.composerGround}`}>
      <div className={`max-projects-content ${styles.workspace} ${styles.composerWorkspace}`}>
        <nav className={styles.builderNav} aria-label="Этапы создания приложения">
          {stages.map(({ id, title }, index) => <button key={id} type="button"
            aria-label={title} aria-current={id === stage ? "step" : undefined}
            data-product-action={`stage_${id}`} onClick={() => showStage(id)} disabled={creating}>
            <span className={styles.stepNumber} aria-hidden="true">{`0${index + 1}`}</span>{title}
          </button>)}
        </nav>
        <MaxModuleAppearanceLayout className={styles.layout} mobileSwitch={stage === "appearance"} previewLabel="Живое превью"
          mobilePane={{ value: appearancePane, change: setAppearancePane }}
          preview={<aside className={styles.builderAside} aria-label="Просмотр черновика">{phone}</aside>}>
          <form className={styles.builderContent} aria-labelledby="composer-stage-title" data-product-action={stage === "preview" && readyToCreate && !creating ? "create_project" : "ignore"} onSubmit={create}>
            <header className={styles.builderHeading}>
              <h1 ref={stageHeading} id="composer-stage-title" tabIndex={-1}>{currentStage.heading}</h1>
              {full && (stage === "basics" || stage === "preview") ? (
                <p role="status">
                  Занято мест в двух конструкторах — {slots.used} из {slots.limit}. Для сборки освободите место или{" "}
                  <Link className="text-accent underline underline-offset-2" href="/billing/plan">смените тариф</Link>.
                </p>
              ) : <p>{currentStage.lead}</p>}
            </header>
            <div className={styles.stageBody} data-stage={stage} ref={stageScroll} tabIndex={0} role="region" aria-label="Содержимое шага">
              {stage === "basics" && <div className={`${styles.builderFields} ${styles.basicsFields}`}>
                <section aria-labelledby="preset-title" className={styles.presets}>
                  <h2 id="preset-title">Начните с готового решения</h2>
                  <div className={styles.presetList} role="group" aria-label="Пресет приложения" oai-annotation-container="">
                    {presets.map(preset => <button key={preset.id} type="button" aria-pressed={preset.id === selection.preset} oai-annotatable={preset.name}
                        data-product-action={`preset_${preset.id}`} onClick={() => { if (preset.id !== selection.preset) apply(selectionForPreset(preset)); }}>
                        <ModulePresetIcon preset={preset.id} /><strong>{preset.name}</strong><small>{preset.summary}</small>
                      </button>)}
                  </div>
                </section>
                <section aria-labelledby="composer-brief-title" className={styles.briefFields}>
                  <header className={styles.briefHeading}>
                    <h2 id="composer-brief-title">О приложении</h2>
                    <div className={styles.logoField}>
                      <div className={styles.logoActions}>
                        <label className={styles.logoUpload} title="Логотип предпросмотра · PNG, JPG, WebP до 2 МБ">
                          <span className={styles.logoIcon} aria-hidden="true" style={logo ? { backgroundImage: `url("${logo}")` } : undefined}>
                            {!logo && <ImagePlus />}
                          </span>
                          <span>{logo ? "Заменить логотип" : "Логотип для превью"}</span>
                          <small id="module-logo-types" className="sr-only">Логотип предпросмотра · PNG, JPG, WebP до 2 МБ</small>
                          <input type="file" aria-label={logo ? "Заменить логотип" : "Добавить логотип для превью"}
                            aria-describedby={logoError ? "module-logo-types module-logo-error" : "module-logo-types"}
                            accept="image/png,image/jpeg,image/webp"
                            onChange={event => { chooseLogo(event.target.files?.[0]); event.target.value = ""; }} />
                        </label>
                        {logo && <Button className={styles.removeLogo} type="button" variant="ghost" size="icon" aria-label="Убрать логотип"
                          onClick={() => { setLogo(""); setLogoError(""); }}><X /></Button>}
                      </div>
                      {logoError && <p className={styles.logoError} id="module-logo-error" role="alert">{logoError}</p>}
                    </div>
                  </header>
                  <div className={styles.briefGrid}>
                    <label className={styles.briefField}><span>Название компании</span>
                      <input id="module-project-name" value={name} onChange={event => updateFields({ name: event.target.value })}
                        placeholder="Например, Кофе и люди" maxLength={100} />
                    </label>
                    <label className={styles.briefField}><span>Заголовок на главном экране</span>
                      <input value={headline} onChange={event => updateFields({ headline: event.target.value })} maxLength={60}
                        placeholder={draftTitles[selection.preset]} />
                    </label>
                    <label className={styles.briefField}><span>О компании</span>
                      <textarea value={description} onChange={event => updateFields({ description: event.target.value })} maxLength={500}
                        placeholder="Чем занимаетесь и кому будет полезно приложение?" />
                    </label>
                    <label className={styles.briefField}><span>Каким должен быть интерфейс?</span>
                      <textarea value={interfaceBrief} maxLength={moduleInterfaceBriefLimit}
                        aria-describedby="composer-interface-help"
                        onChange={event => updateFields({ interfaceBrief: event.target.value })}
                        placeholder="Например, покажи блюда плиткой, а корзину вынеси в меню." />
                    </label>
                    <small id="composer-interface-help" className={styles.briefHint}>Пожелания откроются в ИИ-редакторе после сборки.</small>
                    {homeError && <p role="alert" className={styles.warning}>{homeError}</p>}
                  </div>
                </section>
              </div>}
              {moduleGroup && <div className={styles.builderFields}>
                <section aria-labelledby={moduleGroup.id} className={styles.settings}>
                  <header><h2 id={moduleGroup.id}>{moduleGroup.title}</h2>
                    <div className={styles.choiceTools}>
                      <span>{composition.selectedModules.filter(module => Boolean(module.addon) === (stage === "addons")).length} из {moduleGroup.items.length}</span>
                      {stage === "addons" && <div className={styles.railControls}>
                        <button type="button" aria-label="Предыдущие дополнения" aria-controls={addonsRailId} aria-disabled={addonEdges.start}
                          onClick={() => scrollAddons(-1)}><ChevronLeft aria-hidden="true" /></button>
                        <button type="button" aria-label="Следующие дополнения" aria-controls={addonsRailId} aria-disabled={addonEdges.end}
                          onClick={() => scrollAddons(1)}><ChevronRight aria-hidden="true" /></button>
                      </div>}
                    </div>
                  </header>
                  {composition.warnings.length > 0 && <p className={styles.warning} role="status">{composition.warnings.join(" ")}</p>}
                  <div id={stage === "addons" ? addonsRailId : undefined} ref={stage === "addons" ? addonsRail : undefined}
                    oai-annotation-container=""
                    className={stage === "addons" ? styles.choiceRail : styles.choiceGrid}
                    onScroll={stage === "addons" ? event => {
                      const { scrollLeft, scrollWidth, clientWidth } = event.currentTarget;
                      const start = scrollLeft < 1;
                      const end = scrollLeft + clientWidth >= scrollWidth - 1;
                      setAddonEdges(current => current.start === start && current.end === end ? current : { start, end });
                    } : undefined}>{moduleGroup.items.map(item => <ModuleChoice key={item.id} item={item}
                      action={`module_${item.id}`} checked={composition.selectedModules.includes(item)}
                      requiredBy={composition.requiredBy.get(item.id)} onChange={enabled => updateModule(item.id, enabled)} />)}</div>
                </section>
                {stage === "addons" && connectionGroups.map(({ id, heading, icon: Icon, integration: key }) => (
                  <section key={id} aria-labelledby={id} className={styles.settings}>
                    <header><h2 id={id}>{heading}</h2></header>
                    <div className={`${styles.choiceGrid} ${styles.integrationChoices}`} oai-annotation-container="">
                      {availableIntegrations.filter(item => item.id === key).map(item => <IntegrationChoice action={`integration_${item.id.replace("-", "_")}`} key={item.id}
                        icon={<Icon />} name={item.name} summary={item.summary} checked={selection.integrations.includes(item.id)}
                        onChange={enabled => updateIntegration(item.id, enabled)} />)}
                    </div>
                  </section>
                ))}
                {stage === "addons" && savedConnections.length > 0 && (
                  <section aria-labelledby="composer-saved-connections" className={styles.settings}>
                    <header><h2 id="composer-saved-connections">Ранее выбранные подключения</h2></header>
                    <div className={`${styles.choiceGrid} ${styles.integrationChoices}`} oai-annotation-container="">
                      {savedConnections.map(item => (
                        <IntegrationChoice action={`integration_${item.id.replace("-", "_")}`} key={item.id} icon={<Link2 />} name={item.name} summary={item.summary}
                          checked onChange={enabled => updateIntegration(item.id, enabled)} />
                      ))}
                    </div>
                  </section>
                )}
              </div>}
              {stage === "appearance" && <MaxModuleAppearancePicker catalog={catalog} selection={appearance} onChange={applyAppearance} allowCustom />}
              {stage === "preview" && (
                <section className={styles.nextPanel} aria-labelledby="composer-summary-title">
                  <h2 id="composer-summary-title">Состав приложения</h2>
                  <ul>
                    <li><Check aria-hidden="true" /> {composition.selectedModules.length} из {modules.length} модулей</li>
                    <li><Check aria-hidden="true" /> {composition.selectedIntegrations.length} интеграций</li>
                  </ul>
                  {!name.trim() && <p>Укажите название компании на шаге «Основное».</p>}
                  {homeError && <p role="alert" className={styles.warning}>{homeError}</p>}
                  {!colorsReady && <p className={styles.warning}>{moduleColorContrastHint}</p>}
                  {composition.warnings.length > 0 && <p className={styles.warning}>{composition.warnings.join(" ")}</p>}
                  {message && <p role="alert">{message}</p>}
                  {brief && <div className={styles.queuedInterfaceBrief}>
                    <h3>Запрос для ИИ-фронтенда</h3>
                    <p>{brief}</p>
                  </div>}
                  <p>После сборки можно проверить приложение в трёх ролях, подключить бота и опубликовать его в MAX.</p>
                </section>
              )}
            </div>
            <div className={styles.stepActions}>
              {previousStage && <Button type="button" variant="outline" disabled={creating} data-product-action="previous_step" onClick={() => showStage(previousStage.id)}>
                <ArrowLeft aria-hidden="true" /> Назад
              </Button>}
              {nextStage ? <Button key="advance" type="button"
                data-product-action={nextStage.id === "preview" ? "stage_preview" : "next_step"}
                onClick={() => showStage(nextStage.id)}>
                {nextStage.action} <ArrowRight aria-hidden="true" />
              </Button> :
                <Button key="create" type="submit" disabled={creating || !readyToCreate}>
                  {creating ? "Создаём…" : brief ? "Собрать и открыть ИИ-редактор" : "Собрать приложение"}
                </Button>}
            </div>
          </form>
        </MaxModuleAppearanceLayout>
      </div>
    </main>
  </div>;
}
