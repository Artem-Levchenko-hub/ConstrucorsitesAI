"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  moduleInterfaceQuery, moduleThemeQuery, prepareModuleInterface, suggestModuleInterface,
  type InterfaceRole, type InterfaceRoleDesign, type InterfaceSection, type ModuleInterfaceChoice, type ModuleInterfaceDesign, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { addonModuleIds, compileComposition, composerRoles, moduleInterfaceBriefLimit, modules, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ModuleUpdateProgress, useModuleUpdate } from "./MaxModuleUpdate";
import { DesignAllowanceStatus, DesignPrompt, MaxDesignSuggestion, useDesignSuggestion } from "./MaxDesignSuggestion";
import { cafePriority, cafeTaskHome, keepCafeMenuLanding } from "./max-cafe-navigation";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import { ActionArt, Artwork, hasVisualHome, orderedHomeBlocks, VisualCards } from "@/lib/max-module-visual/interface-visual";
import { MaxModulePreview } from "./MaxModulePreview";
import { useModulePreviewCatalog } from "./use-module-preview-catalog";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" };
const defaultIdeasBrief = "Предложи две разные идеи оформления для этого бизнеса. Учти назначение приложения, сохрани его разделы и действия.";
const firstScreens = [{ id: "menu", label: "Сразу меню" }, { id: "cover", label: "Сначала обложка" }] as const;
type ReviewSelection = { index: number; firstScreen: (typeof firstScreens)[number]["id"] };
type InterfaceReview = ReviewSelection & { requestId: string; choices: ModuleInterfaceChoice[]; ideas: boolean; open: boolean };
const defaultSelection: ReviewSelection = { index: 0, firstScreen: "menu" };

function readReviewSelection(key: string, requestId: string, count: number): ReviewSelection {
  try {
    const stored: Partial<ReviewSelection> & { requestId?: string } = JSON.parse(sessionStorage.getItem(key) ?? "{}");
    if (stored?.requestId === requestId && typeof stored.index === "number" && Number.isInteger(stored.index) &&
      stored.index >= 0 && stored.index < count && (stored.firstScreen === "menu" || stored.firstScreen === "cover")) {
      return { index: stored.index, firstScreen: stored.firstScreen };
    }
  } catch { /* The choices can still be opened without session storage. */ }
  return defaultSelection;
}

const homeLabel = { customer: "Главная", staff: "Моя смена", admin: "Сегодня" };
const defaultSections: Record<InterfaceRole, InterfaceSection[]> = {
  customer: ["catalog", "booking", "cart", "orders", "payments", "assistant", "analytics", ...addonModuleIds],
  staff: ["orders", "cart", "booking", "catalog", "payments", "analytics", "assistant", ...addonModuleIds],
  admin: ["orders", "cart", "booking", "catalog", "payments", "analytics", "assistant", ...addonModuleIds, "team"],
};
const primaryDefaults: Record<InterfaceRole, InterfaceSection[]> = {
  customer: ["catalog", "booking", "assistant"],
  staff: ["orders", "cart", "booking"],
  admin: ["analytics", "orders", "booking"],
};
const sectionLabels: Partial<Record<InterfaceSection, Record<InterfaceRole, string>>> = {
  catalog: { customer: "Каталог", staff: "Наличие", admin: "Каталог" },
  cart: { customer: "Корзина", staff: "Самовывоз", admin: "Самовывоз" },
  orders: { customer: "Заказы", staff: "Выдача заказов", admin: "Заказы" },
  booking: { customer: "Бронь", staff: "Записи", admin: "Расписание" },
  payments: { customer: "Оплата", staff: "Оплата", admin: "Платежи" },
  analytics: { customer: "Активность", staff: "Итоги работы", admin: "Статистика" },
  assistant: { customer: "Помощник", staff: "Помощник", admin: "Помощник" },
  team: { customer: "Команда", staff: "Команда", admin: "Команда" },
};

function sectionName(section: InterfaceSection, project: ModuleProject, role: InterfaceRole) {
  if (section === "catalog" && project.composition.preset === "cafe" && role !== "staff") return "Меню";
  return sectionLabels[section]?.[role] ?? modules.find(module => module.id === section)?.views[role] ?? section;
}

function InterfaceSample({ title, project, role, design }: {
  title: string; project: ModuleProject; role: InterfaceRole; design?: InterfaceRoleDesign;
}) {
  const installed = project.composition.modules;
  const preset = project.composition.preset;
  const primaryArt = design?.primary_art;
  const available = defaultSections[role].filter(id => id === "team" ? role === "admin"
    : installed.includes(id) && !(id === "cart" && role !== "customer" && installed.includes("orders")));
  const guided = cafeTaskHome(preset, design);
  const start = guided && role === "customer" && installed.includes("catalog") ? "catalog" : undefined;
  const priority = guided ? cafePriority(role, design) : design?.navigation ?? [];
  const entries = [...new Set([...priority, ...available])].filter(id => available.includes(id));
  const dock = entries.filter(id => id !== start);
  const home = start ? "Меню" : guided && role === "admin" ? "Обзор" : guided && role === "staff" ? "Смена" : homeLabel[role];
  const preferred = primaryArt && role === "staff" ? [...primaryDefaults.staff, "catalog" as const] : primaryDefaults[role];
  const primary = [design?.primary, ...preferred, ...entries].find(id => id && available.includes(id));
  const catalogAction = preset === "cafe" ? (primaryArt ? "Посмотреть меню" : "Открыть меню")
    : primaryArt && preset === "beauty" ? "Посмотреть услуги" : "Открыть каталог";
  const primaryLabel = design?.primary_label ?? (role === "customer" && primary === "catalog"
    ? catalogAction
    : role === "customer" && primary === "booking" ? "Выбрать время"
    : primary && sectionName(primary, project, role));
  const heading = design?.home_title ?? (guided ? home : role === "customer" ? project.name : homeLabel[role]);
  const description = design?.home_description ?? (!guided && role === "customer" && primary === "catalog" &&
    project.composition.preset === "cafe" ? "Посмотрите меню и выберите, что хочется сегодня." : undefined);
  const screens = entries.flatMap(id => {
    const screen = design?.screens?.[id];
    return screen && (screen.title || screen.description || screen.layout || screen.artwork || screen.form_steps)
      ? [{ id, screen }] : [];
  });
  const navigation = <ul className={styles.interfaceNav} aria-label="Нижнее меню">
    {[home, ...dock.slice(0, dock.length > 4 ? 3 : 4).map(id =>
      guided && id === "booking" && role !== "admin" ? role === "customer" ? "Столики" : "Брони" : sectionName(id, project, role)),
      ...(dock.length > 4 ? ["Ещё"] : [])].map((name, index) => <li key={index}>{name}</li>)}
  </ul>;

  const intro = <div className={styles.interfaceIntro}>
        <strong>{heading}</strong>
        {description && <p>{description}</p>}
        {!guided && primaryLabel && (primaryArt && primary
          ? <div className={styles.interfaceActionArt}><ActionArt art={primaryArt} label={primaryLabel} /></div>
          : <span className={styles.interfaceAction}>{primaryLabel}</span>)}
  </div>;
  const sections = <ul className={styles.interfaceSections}>
    {entries.slice(0, 4).map(id => <li key={id}>{sectionName(id, project, role)}</li>)}
  </ul>;
  const blocks = {
    intro, sections,
    artwork: design?.home_artwork && <Artwork art={design.home_artwork} />,
    cards: design?.home_cards?.length ? <VisualCards cards={design.home_cards}
      render={(_, content) => <div>{content}</div>} /> : null,
  };
  return <section className={styles.interfaceSample} aria-label={title}>
    <h3>{title}</h3>
    <div className={styles.interfaceCanvas} data-layout={design?.home_layout ?? "standard"}>
      {hasVisualHome(design) ? orderedHomeBlocks(design?.home_blocks, Boolean(primaryArt && design?.home_layout === "sections-first")).map(id =>
        blocks[id] && <div key={id}>{blocks[id]}</div>)
        : <>{design?.home_layout === "sections-first" && sections}{intro}</>}
      {navigation}
    </div>
    {screens.length > 0 && <dl className={styles.interfaceScreens}>
      {screens.map(({id, screen}) => <div key={id}>
          <dt>{sectionName(id, project, role)}</dt>
          <dd>{screen.title}{screen.layout && <small>{screen.layout === "cards" ? "Плитка" : "Список"}</small>}
            {screen.description && <p>{screen.description}</p>}
            {screen.artwork && <Artwork art={screen.artwork} />}
            {screen.form_steps && <ol aria-label="Шаги анкеты">
              {screen.form_steps.map((step, index) => <li key={index}>
                <strong>{step.title}</strong>
                {step.description && <p>{step.description}</p>}
              </li>)}
            </ol>}
          </dd>
        </div>)}
    </dl>}
  </section>;
}

type IdeaPreview = { title: string; key: string };
type PreparedCandidate = { design: ModuleInterfaceDesign; idea?: IdeaPreview };

function InteractiveComparison({ project, current, draft, role, choice }: {
  project: ModuleProject; current: ModuleInterfaceDesign; draft?: ModuleInterfaceDesign; role: InterfaceRole;
  choice?: IdeaPreview;
}) {
  const savedTheme = useQuery(moduleThemeQuery(project.id));
  const products = useModulePreviewCatalog(project);
  const theme = savedTheme.data?.theme;
  const hasCatalogTheme = Boolean(theme?.palette_id || theme?.typography_id);
  const catalog = useModuleAppearanceCatalog(hasCatalogTheme);
  if (!draft) return null;
  if (savedTheme.isPending || (hasCatalogTheme && catalog.isPending)) {
    return <p role="status">Загружаем цвета и шрифты проекта…</p>;
  }
  const previews = [{ title: "Текущий экран", design: current, key: "current" }, {
    title: choice?.title ?? "Предложенный экран", design: draft, key: `draft:${choice?.key ?? "single"}`,
  }];
  const composition = compileComposition(project.composition);
  return <>
    {(savedTheme.isError || (hasCatalogTheme && catalog.isError)) &&
      <p role="status">Оформление проекта временно недоступно. Превью использует цвета шаблона.</p>}
    <p>{products ? "Каталог из проекта. Заказы, записи и оплата в превью тестовые." : "Действия в превью тестовые."}</p>
    <div className={styles.interfaceComparison}>
      {previews.map(({ title, design, key }) => <MaxModulePreview key={key} preset={project.composition.preset}
        composition={composition} layout="draft" projectName={project.name} design={design} projectData catalog={products}
        theme={theme} appearanceCatalog={catalog.data} review={{ title, role }} />)}
    </div>
  </>;
}

function isVisualDesign(design?: InterfaceRoleDesign) {
  return Boolean(design?.direction || design?.components || design?.visual_style || hasVisualHome(design) ||
    Object.values(design?.screens ?? {}).some(screen =>
      screen?.direction || screen?.components || screen?.artwork || screen?.form_steps));
}

function InterfaceForm({ project, current, refreshDesign, refreshingDesign }: {
  project: ModuleProject; current: ModuleInterfaceState; refreshDesign: () => Promise<unknown>; refreshingDesign: boolean;
}) {
  const [brief, setBrief] = useState(() => readModuleInterfaceBrief(project.id));
  const [role, setRole] = useState<InterfaceRole>("customer");
  const [review, setReview] = useState<InterfaceReview>();
  const selectionKey = `yleum:interface-choice:${project.id}:${current.snapshot_id}`;
  const preparationId = useRef<string>(null);
  const preparing = useRef(false);
  const update = useModuleUpdate(project.id, "interface");
  const supportsIdeas = current.supports_visual_design === true;
  const preparation = useMutation({
    mutationFn: ({ design }: PreparedCandidate) => {
      preparationId.current ??= crypto.randomUUID();
      return prepareModuleInterface(project.id, {
        design, expected_snapshot_id: current.snapshot_id, request_id: preparationId.current,
      });
    },
    onSuccess: result => {
      preparationId.current = null;
      update.remember(result);
    },
    // Keep the selected layout locked until we know if the server accepted the check.
    onError: () => update.current.refetch(),
    onSettled: () => { preparing.current = false; },
  });
  function resetPreparation() {
    preparationId.current = null;
    preparation.reset();
  }
  function rememberSelection(next: InterfaceReview) {
    setReview(next);
    if (!next.ideas) return;
    const { requestId, index, firstScreen } = next;
    try { sessionStorage.setItem(selectionKey, JSON.stringify({ requestId, index, firstScreen })); }
    catch { /* The choice remains selected in this tab. */ }
  }
  function selectChoice(next: InterfaceReview) {
    const design = next.choices[next.index].design;
    if (!update.blocked && !preparation.isPending) resetPreparation();
    const changed = composerRoles.find(id =>
      JSON.stringify(design.roles[id]) !== JSON.stringify(current.design.roles[id]));
    if (changed) setRole(changed);
    rememberSelection(next);
  }
  const suggestion = useDesignSuggestion(`interface:${project.id}:${current.snapshot_id}`, project.id,
    async (text, requestId, ideas) => {
      if (ideas && !supportsIdeas) throw new Error("Чтобы получить идеи оформления, обновите установленные модули.");
      return suggestModuleInterface(project.id, {
        brief: text, expected_snapshot_id: current.snapshot_id, request_id: requestId, ...(ideas && { ideas }),
      });
    }, (result, requestId) => {
      if ("choices" in result) {
        if (review?.requestId === requestId) {
          setReview({ ...review, open: true });
        } else {
          const selection = readReviewSelection(selectionKey, requestId, result.choices.length);
          selectChoice({ ...selection, choices: result.choices, requestId, ideas: true, open: true });
        }
      } else selectChoice({ ...defaultSelection, choices: [{ title: "Предложение", design: result }], requestId, ideas: false, open: true });
    }, { confirmProgress: true },
  );
  const busy = suggestion.pending || preparation.isPending || update.finish.isPending;
  const locked = busy || suggestion.statusUnknown;
  const choice = review?.open ? review.choices[review.index] : undefined;
  const proposal = choice?.design;
  const firstScreen = review?.firstScreen ?? "menu";
  useMaxWorkspaceDraftGuard(Boolean(proposal) && !update.blocked, locked);
  const canEdit = current.editable && !update.blocked && !update.current.isPending && !update.current.isError;
  const menuFirst = proposal && keepCafeMenuLanding(project.composition.preset, current.design, proposal);
  const selected = firstScreen === "cover" ? proposal : menuFirst;
  const operation = update.operation;
  const checkedLocally = operation && preparation.isSuccess && operation.id === preparation.data.id ? preparation.variables : undefined;
  const sourceSnapshot = operation?.source_snapshot_id;
  const checkedOnServer = sourceSnapshot && sourceSnapshot === current.prepared_snapshot_id ? current.prepared_design : undefined;
  const checkedDesign = checkedLocally?.design ?? checkedOnServer;
  const waitingForDesign = update.blocked && !checkedDesign;
  const operationToCheck = waitingForDesign && !preparation.isPending ? operation?.id : undefined;
  const operationState = operation?.state;
  useEffect(() => {
    if (operationToCheck) void refreshDesign();
  }, [operationToCheck, operationState, sourceSnapshot, refreshDesign]);
  const draft = update.blocked ? checkedDesign : selected;
  const selectedIdea = review?.ideas && choice ? { title: choice.title, key: `${review.requestId}:${review.index}` } : undefined;
  const activeIdea = update.blocked ? checkedLocally?.idea : selectedIdea;
  // Keep the catalogue subscription while a prepared design is being verified.
  const comparisonDesign = draft ?? selected;
  const showComparison = comparisonDesign && (Boolean(draft ? activeIdea : selectedIdea) ||
    composerRoles.some(id => isVisualDesign(comparisonDesign.roles[id]) || isVisualDesign(current.design.roles[id])));
  const text = brief.trim();
  const ideasBrief = supportsIdeas ? (text.length >= 3 ? text : text ? `${defaultIdeasBrief} Учти пожелание «${text}».` : defaultIdeasBrief) : undefined;

  return <>
    {current.requires_module_update ? <p>
      Сначала <Link className={styles.inlineLink} href={moduleLink(project.id, "modules")}>
        обновите установленные модули
      </Link>, чтобы открыть редактор для этого черновика.
    </p> : !current.editable && <p>Откройте черновик, чтобы подготовить новую компоновку.</p>}
    {canEdit && current.supports_visual_design === false && <p>
      Для расширенного оформления <Link className={styles.inlineLink} href={moduleLink(project.id, "modules")}>
        обновите установленные модули
      </Link>.
    </p>}
    {canEdit && current.supports_visual_design && current.custom_module_styles && <p role="status">
      В проекте свои стили. Мы сохраним их. Сетка и тени карточек могут отличаться от превью.
    </p>}
    {canEdit ? <div className={styles.projectForm}>
      <DesignPrompt label={supportsIdeas ? "Пожелания к дизайну" : "Что изменить"} value={brief} onChange={value => {
          setBrief(value);
          saveModuleInterfaceBrief(project.id, value);
        }} maxLength={moduleInterfaceBriefLimit}
        disabled={locked} placeholder={supportsIdeas
          ? "Например, сделай кнопку в виде шляпы с анимацией"
          : "Поставь корзину рядом с главной и покажи блюда плиткой."} />
      <MaxDesignSuggestion editor={suggestion} brief={brief} ideasBrief={ideasBrief} busy={busy} label="Предложить интерфейс"
        showPrevious={!proposal} />
    </div> : <DesignAllowanceStatus editor={suggestion} supportsIdeas={supportsIdeas} />}
    {(draft || showComparison) && <div className={styles.interfaceReview}>
      {draft && <>
        {!update.blocked && review?.open && review.ideas &&
          <div className={styles.interfaceChoices} role="group" aria-label="Идеи оформления">
            {review.choices.map(({ title }, index) => <button type="button" key={index}
              aria-pressed={review.index === index} disabled={!canEdit || locked} onClick={() => {
                if (!locked && !preparing.current && index !== review.index) selectChoice({ ...review, ...defaultSelection, index });
              }}>{title}</button>)}
          </div>}
        <div className={styles.workPanelTitle}>
          <h3>Схема экранов</h3>
          <div className={styles.roleTabs} role="group" aria-label="Роль на схеме">
            {composerRoles.map(id => <button key={id} type="button"
              aria-pressed={id === role} onClick={() => setRole(id)}>{roleLabel[id]}</button>)}
          </div>
        </div>
        {canEdit && role === "customer" && menuFirst !== proposal && <div className={styles.workPanelTitle}>
          <span>Первый экран клиента</span>
          <div className={styles.roleTabs} role="group" aria-label="Первый экран клиента">
            {firstScreens.map(({ id, label }) => <button type="button" key={id}
              disabled={locked} aria-pressed={firstScreen === id} onClick={() => {
                if (!review || locked || preparing.current || firstScreen === id) return;
                resetPreparation();
                rememberSelection({ ...review, firstScreen: id });
              }}>{label}</button>)}
          </div>
        </div>}
        <div className={styles.interfaceComparison}>
          <InterfaceSample title="Сейчас" project={project} role={role} design={current.design.roles[role]} />
          <InterfaceSample title={activeIdea?.title ?? "Предложение"} project={project} role={role} design={draft.roles[role]} />
        </div>
      </>}
      {showComparison && <InteractiveComparison project={project} current={current.design} draft={draft ?? undefined} role={role} choice={activeIdea} />}
      {draft && canEdit && <div className={styles.projectActions}>
        <Button type="button" disabled={locked} data-product-action="prepare_design" onClick={() => {
          if (locked || preparing.current) return;
          preparing.current = true;
          preparation.mutate({ design: draft, idea: activeIdea });
        }}>
          {preparation.isPending ? "Начинаем проверку…" : "Проверить сборку"}
        </Button>
        <Button type="button" variant="outline" disabled={locked} onClick={() => {
          if (preparing.current) return;
          if (review) setReview({ ...review, open: false });
          resetPreparation();
        }}>Закрыть предложение</Button>
      </div>}
    </div>}
    {waitingForDesign && !preparation.isPending && <>
      <p role="status">{refreshingDesign ? "Загружаем интерфейс из проверенной сборки…"
        : "Интерфейс из проверенной сборки пока не подтверждён."}</p>
      {!refreshingDesign && <Button type="button" variant="outline" disabled={busy} onClick={() => {
        void update.current.refetch();
        void refreshDesign();
      }}>Обновить состояние интерфейса</Button>}
    </>}
    <ModuleUpdateProgress update={update} busy={busy} error={update.blocked ? undefined : preparation.error}
      allowApply={Boolean(checkedDesign)} applyAction="apply_design" applyLabel="Применить интерфейс" />
  </>;
}

export function MaxModuleInterfaceEditor({ project }: { project: ModuleProject }) {
  const current = useQuery(moduleInterfaceQuery(project));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (window.location.hash === "#module-interface-title") {
      heading.current?.focus({ preventScroll: true });
      heading.current?.scrollIntoView({ block: "start" });
    }
  }, []);
  return <section className={styles.workPanel} aria-labelledby="module-interface-title">
    <h2 id="module-interface-title" ref={heading} tabIndex={-1} className={styles.interfaceEditorHeading}>
      <Sparkles aria-hidden="true" />ИИ-фронтенд
    </h2>
    <p>{current.data?.supports_visual_design
      ? "Назовите стиль для всего приложения или опишите один экран. Например, «Хочу брутализм». Можно сравнить две идеи до применения."
      : "Опишите, как расположить разделы, блоки и основные действия."}</p>
    {current.data ? <InterfaceForm key={current.data.snapshot_id} project={project} current={current.data}
      refreshDesign={current.refetch} refreshingDesign={current.isFetching} />
      : current.error ? <p role="alert">{describeApiError(current.error)}</p>
        : <p role="status">Загружаем настройки экранов…</p>}
  </section>;
}
