"use client";

import { useEffect, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, Coffee, ImagePlus, Link2, Scissors, Store, X } from "lucide-react";
import { SheetTile } from "./ModuleSheet";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import { createModuleProject, installModuleProject, moduleProjectQueryKey, type ModuleAppearanceSelection } from "@/lib/api/max-module-projects";
import {
  compileComposition, integrations, moduleInterfaceBriefLimit, modules, presets, restoreComposition,
  saveModuleInterfaceBrief, selectionForPreset,
  type ComposerSelection, type IntegrationId, type ModuleId, type PresetId,
} from "@/lib/max-composer";
import { MaxModuleAppearanceLayout, MaxModuleAppearancePicker, useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import { MaxModulePreview } from "./MaxModulePreview";
import { MaxStudioHeader } from "./MaxStudioHeader";
import styles from "./max-module-composer.module.css";

const presetIcons = { retail: Store, beauty: Scissors, cafe: Coffee };
const stages = [
  { id: "basics", title: "Основное", heading: "Начнём с основ", lead: "Название, описание и логотип вашего приложения.", action: "" },
  { id: "modules", title: "Модули", heading: "Выберите модули", lead: "Добавьте блоки для нужных действий в приложении.", action: "К модулям" },
  { id: "appearance", title: "Оформление", heading: "Настройте стиль", lead: "Подберите палитру и шрифты. Изменения видны в превью.", action: "К оформлению" },
  { id: "preview", title: "Предпросмотр", heading: "Ваше приложение в действии", lead: "Проверьте клиентский экран перед сборкой.", action: "К предпросмотру" },
] as const;
type BuilderStage = (typeof stages)[number]["id"];
const draftTitles: Record<PresetId, string> = {
  cafe: "Хороший день начинается с кофе",
  retail: "Ваша новая любимая вещь",
  beauty: "Красота начинается с заботы",
};
const subscribeToStorage = (listener: () => void) => {
  window.addEventListener("storage", listener);
  return () => window.removeEventListener("storage", listener);
};
const initialStorage = () => null;
function readLocalDraft(key: string) {
  try { return window.localStorage.getItem(key); } catch { return null; }
}

function restoreAppearance(raw: string | null): ModuleAppearanceSelection {
  try {
    const saved = JSON.parse(raw ?? "null");
    return {
      palette_id: typeof saved?.palette_id === "string" ? saved.palette_id : undefined,
      typography_id: typeof saved?.typography_id === "string" ? saved.typography_id : undefined,
    };
  } catch { return {}; }
}

function toggled<T>(items: T[], id: T, enabled: boolean) {
  return enabled ? [...items, id] : items.filter(item => item !== id);
}

export function MaxModuleComposer({ email, ownerKey }: { email: string; ownerKey: string }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const workspaceScroll = useRef<HTMLElement>(null);
  const stageScroll = useRef<HTMLDivElement>(null);
  const stageHeading = useRef<HTMLHeadingElement>(null);
  const focusHeading = useRef(false);
  const [name, setName] = useState("");
  const [stage, setStage] = useState<BuilderStage>("basics");
  const [appearancePane, setAppearancePane] = useState<"settings" | "preview">("settings");
  const [description, setDescription] = useState("");
  const [headline, setHeadline] = useState("");
  const [interfaceBrief, setInterfaceBrief] = useState("");
  const [logo, setLogo] = useState("");
  const [logoError, setLogoError] = useState("");
  const [creating, setCreating] = useState(false);
  const [draft, setDraft] = useState<ComposerSelection | null>(null);
  const [appearanceDraft, setAppearanceDraft] = useState<{ owner: string; value: ModuleAppearanceSelection }>();
  const [message, setMessage] = useState("");
  const intent = useRef<{ signature: string; id: string } | null>(null);
  const storageKey = `yleum:module-composer:v1:${ownerKey}`;
  const intentKey = `${storageKey}:create`;
  const appearanceKey = `${storageKey}:appearance`;
  const cached = useSyncExternalStore(subscribeToStorage, () => readLocalDraft(storageKey), initialStorage);
  const cachedAppearance = useSyncExternalStore(subscribeToStorage, () => readLocalDraft(appearanceKey), initialStorage);
  const appearance = appearanceDraft?.owner === ownerKey ? appearanceDraft.value : restoreAppearance(cachedAppearance);
  const hasAppearance = Boolean(appearance.palette_id || appearance.typography_id);
  const catalog = useModuleAppearanceCatalog(stage === "appearance" || hasAppearance);
  const selection = draft ?? restoreComposition(cached) ?? selectionForPreset(presets.find(preset => preset.id === "cafe") ?? presets[0]);
  const composition = compileComposition(selection);
  const stageIndex = stages.findIndex(item => item.id === stage);
  const currentStage = stages[stageIndex] ?? stages[0];
  const previousStage = stages[stageIndex - 1];
  const nextStage = stages[stageIndex + 1];
  const readyToCreate = Boolean(name.trim() && composition.selectedModules.length && !composition.warnings.length);
  const brief = interfaceBrief.trim();
  useEffect(() => () => { if (logo) URL.revokeObjectURL(logo); }, [logo]);
  useEffect(() => {
    if (!focusHeading.current) return;
    focusHeading.current = false;
    stageHeading.current?.focus({ preventScroll: true });
  }, [stage]);

  function showStage(next: BuilderStage) {
    if (creating || stage === next) return;
    focusHeading.current = true;
    setAppearancePane("settings");
    setStage(next);
    if (workspaceScroll.current) workspaceScroll.current.scrollTop = 0;
    if (stageScroll.current) stageScroll.current.scrollTop = 0;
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
    setDraft(next);
    setMessage("");
    try { window.localStorage.setItem(storageKey, JSON.stringify(next)); } catch { /* Optional local draft. */ }
  }

  function applyAppearance(next: ModuleAppearanceSelection) {
    setAppearanceDraft({ owner: ownerKey, value: next });
    setMessage("");
    try { window.localStorage.setItem(appearanceKey, JSON.stringify(next)); } catch { /* Optional local draft. */ }
  }

  function updateModule(id: ModuleId, enabled: boolean) {
    apply({ ...selection, modules: toggled(selection.modules, id, enabled) });
  }

  function updateIntegration(id: IntegrationId, enabled: boolean) {
    apply({ ...selection, integrations: toggled(selection.integrations, id, enabled) });
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (stage !== "preview" || creating || !readyToCreate) return;
    const title = name.trim();
    const packageSelection: ComposerSelection = {
      preset: selection.preset,
      modules: composition.selectedModules.map(module => module.id),
      integrations: composition.selectedIntegrations.map(integration => integration.id),
    };
    const selectedAppearance = hasAppearance ? {
      ...(appearance.palette_id ? { palette_id: appearance.palette_id } : {}),
      ...(appearance.typography_id ? { typography_id: appearance.typography_id } : {}),
    } : undefined;
    const signature = JSON.stringify(selectedAppearance ? [title, packageSelection, selectedAppearance] : [title, packageSelection]);
    if (!intent.current) {
      try {
        const saved = JSON.parse(window.sessionStorage.getItem(intentKey) ?? "null");
        if (saved?.signature === signature && typeof saved.id === "string" &&
            /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(saved.id)) {
          intent.current = { signature, id: saved.id };
        }
      } catch { /* The in-memory receipt is sufficient when storage is disabled. */ }
    }
    const id = intent.current?.signature === signature ? intent.current.id : crypto.randomUUID();
    intent.current = { signature, id };
    try { window.sessionStorage.setItem(intentKey, JSON.stringify(intent.current)); } catch {}
    setMessage("");
    setCreating(true);
    try {
      const project = await createModuleProject({
        name: title, request_id: id, composition: packageSelection,
        ...(selectedAppearance ? { appearance: selectedAppearance } : {}),
      });
      if (brief) saveModuleInterfaceBrief(project.id, brief);
      const installed = await installModuleProject(project.id).catch(() => undefined);
      if (installed) queryClient.setQueryData(moduleProjectQueryKey(project.id), installed);
      const editorAnchor = brief ? "#module-interface-title" : "";
      router.push(`/max/modules/${encodeURIComponent(project.id)}?view=app${editorAnchor}`);
      try { window.sessionStorage.removeItem(intentKey); } catch {}
    } catch (error) {
      setMessage(describeApiError(error, "Не удалось создать проект. Попробуйте ещё раз."));
      setCreating(false);
    }
  }

  const phone = <MaxModulePreview key={selection.preset} preset={selection.preset} composition={composition}
    layout="draft" projectName={name.trim()} logo={logo} intro={{ title: headline.trim() || draftTitles[selection.preset], description: description.trim() }}
    appearance={appearance} appearanceCatalog={catalog.data} appearanceStage={stage === "appearance"} />;

  return <div data-max-studio className="max-studio-workspace">
    <MaxStudioHeader email={email} showLearning={false} />
    <main ref={workspaceScroll} className={`max-projects-main ${styles.studioGround} ${styles.composerGround}`}>
      <div className={`max-projects-content ${styles.workspace} ${styles.composerWorkspace}`}>
        <nav className={styles.builderNav} aria-label="Этапы создания приложения">
          {stages.map(({ id, title }, index) => <button key={id} type="button"
            aria-label={title} aria-current={id === stage ? "step" : undefined}
            onClick={() => showStage(id)} disabled={creating}>
            <span className={styles.stepNumber} aria-hidden="true">{`0${index + 1}`}</span>{title}
          </button>)}
        </nav>
        <MaxModuleAppearanceLayout className={styles.layout} mobileSwitch={stage === "appearance"} previewLabel="Живое превью"
          mobilePane={{ value: appearancePane, change: setAppearancePane }}
          preview={<aside className={styles.builderAside} aria-label="Просмотр черновика">{phone}</aside>}>
          <form className={styles.builderContent} aria-labelledby="composer-stage-title" onSubmit={create}>
            <header className={styles.builderHeading}>
              <h1 ref={stageHeading} id="composer-stage-title" tabIndex={-1}>{currentStage.heading}</h1>
              <p>{currentStage.lead}</p>
            </header>
            <div className={styles.stageBody} ref={stageScroll} tabIndex={0} role="region" aria-label="Содержимое шага">
              {stage === "basics" && <section aria-labelledby="composer-stage-title" className={styles.briefFields}>
                <label>Название компании
                  <input id="module-project-name" value={name} onChange={event => setName(event.target.value)}
                    placeholder="Например, Кофе и люди" maxLength={100} />
                </label>
                <div className={styles.logoField}>
                  <p>Логотип</p>
                  <div className={styles.logoActions}>
                    <label className={styles.logoUpload} data-filled={Boolean(logo)}>
                      <span className={styles.logoIcon} aria-hidden="true" style={logo ? { backgroundImage: `url("${logo}")` } : undefined}>
                        {!logo && <ImagePlus />}
                      </span>
                      <span>{logo ? "Заменить логотип" : "Добавить логотип"}</span>
                      <input type="file" aria-label={logo ? "Заменить логотип" : "Добавить логотип"}
                        aria-describedby={logoError ? "module-logo-error" : "module-logo-types"}
                        accept="image/png,image/jpeg,image/webp"
                        onChange={event => { chooseLogo(event.target.files?.[0]); event.target.value = ""; }} />
                    </label>
                    {logo && <Button type="button" variant="ghost" aria-label="Убрать логотип"
                      onClick={() => { setLogo(""); setLogoError(""); }}><X /></Button>}
                  </div>
                  <span className="sr-only" id="module-logo-types">PNG, JPG или WebP до 2 МБ</span>
                  {logoError && <p className={styles.logoError} id="module-logo-error" role="alert">{logoError}</p>}
                </div>
                <label>О компании
                  <textarea value={description} onChange={event => setDescription(event.target.value)} maxLength={500}
                    placeholder="Чем занимаетесь и кому будет полезно приложение?" />
                </label>
                <label>Заголовок на главном экране
                  <input value={headline} onChange={event => setHeadline(event.target.value)} maxLength={60}
                    placeholder={draftTitles[selection.preset]} />
                </label>
                <small className={styles.briefWide}>Логотип и тексты видны в черновом превью.</small>
                <label className={styles.briefWide}>Каким должен быть интерфейс?
                  <textarea value={interfaceBrief} maxLength={moduleInterfaceBriefLimit}
                    onChange={event => setInterfaceBrief(event.target.value)}
                    placeholder="Например, покажи блюда плиткой и вынеси корзину в нижнее меню." />
                </label>
                <small className={styles.briefWide}>Пожелания к интерфейсу откроются в ИИ-редакторе после сборки.</small>
              </section>}
              {stage === "modules" && <div className={styles.builderFields}>
                <section aria-labelledby="preset-title" className={styles.presets}>
                  <h2 id="preset-title">Начните с готового решения</h2>
                  <div className={styles.presetList} role="group" aria-label="Пресет приложения">
                    {presets.map(preset => {
                      const Icon = presetIcons[preset.id];
                      return <button key={preset.id} type="button" aria-pressed={preset.id === selection.preset}
                        onClick={() => { if (preset.id !== selection.preset) apply(selectionForPreset(preset)); }}>
                        <Icon aria-hidden="true" /><strong>{preset.name}</strong><small>{preset.summary}</small>
                      </button>;
                    })}
                  </div>
                </section>
                <div className={styles.configuration}>
                  {[
                    { id: "composer-modules-title", title: "Модули приложения", addon: false },
                    { id: "composer-addons-title", title: "Дополнительные модули", addon: true },
                  ].map(group => {
                    const available = modules.filter(module => Boolean(module.addon) === group.addon);
                    const selected = composition.selectedModules.filter(module => Boolean(module.addon) === group.addon);
                    return <section aria-labelledby={group.id} className={styles.settings} key={group.id}>
                      <header><h2 id={group.id}>{group.title}</h2><span>{selected.length} из {available.length}</span></header>
                      {group.addon && <p>Выберите нужные функции. Их настройки появятся в управлении приложением.</p>}
                      {!group.addon && composition.warnings.length > 0 &&
                        <p className={styles.warning} role="status">{composition.warnings.join(" ")}</p>}
                      <div className={styles.settingsList}>{available.map(module => {
                        const requiredBy = composition.requiredBy.get(module.id);
                        return <label key={module.id} className={styles.setting} data-module={module.id}>
                          <SheetTile id={module.id} />
                          <span><strong>{module.name}</strong><small>{module.summary}</small>
                            {requiredBy && <small className={styles.depends}>Нужен для {Array.from(requiredBy).join(", ")}</small>}</span>
                          <input type="checkbox" aria-label={module.name} checked={Boolean(requiredBy) || selection.modules.includes(module.id)}
                            disabled={Boolean(requiredBy)} onChange={event => updateModule(module.id, event.target.checked)} />
                        </label>;
                      })}</div>
                    </section>;
                  })}
                  <section aria-labelledby="composer-integrations-title" className={styles.settings}>
                    <header><h2 id="composer-integrations-title">Интеграции</h2>{composition.selectedIntegrations.length > 0 && (
                      <span>Выбрано {composition.selectedIntegrations.length}</span>)}</header>
                    <p>Сервисы добавятся в сборку. Подключить аккаунты можно в кабинете проекта.</p>
                    <div className={`${styles.settingsList} ${styles.integrationGrid}`}>{integrations.map(integration => <label key={integration.id} className={styles.setting}>
                      <span className={styles.moduleIcon}><Link2 aria-hidden="true" /></span><span><strong>{integration.name}</strong><small>{integration.summary}</small></span>
                      <input type="checkbox" aria-label={integration.name} checked={selection.integrations.includes(integration.id)}
                        onChange={event => updateIntegration(integration.id, event.target.checked)} />
                    </label>)}</div>
                  </section>
                </div>
              </div>}
              {stage === "appearance" && <MaxModuleAppearancePicker catalog={catalog} selection={appearance} onChange={applyAppearance} />}
              {stage === "preview" && (
                <section className={styles.nextPanel} aria-labelledby="composer-summary-title">
                  <h2 id="composer-summary-title">Состав приложения</h2>
                  <ul>
                    <li><Check aria-hidden="true" /> {composition.selectedModules.length} из {modules.length} модулей</li>
                    <li><Check aria-hidden="true" /> {composition.selectedIntegrations.length} интеграций</li>
                  </ul>
                  {!name.trim() && <p>Укажите название компании на шаге «Основное».</p>}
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
              {previousStage && <Button type="button" variant="outline" disabled={creating} onClick={() => showStage(previousStage.id)}>
                <ArrowLeft aria-hidden="true" /> Назад
              </Button>}
              {nextStage ? <Button type="button" onClick={() => showStage(nextStage.id)}>{nextStage.action} <ArrowRight aria-hidden="true" /></Button> :
                <Button type="submit" disabled={creating || !readyToCreate}>
                  {creating ? "Создаём…" : brief ? "Собрать и открыть ИИ-редактор" : "Собрать приложение"}
                </Button>}
            </div>
          </form>
        </MaxModuleAppearanceLayout>
      </div>
    </main>
  </div>;
}
