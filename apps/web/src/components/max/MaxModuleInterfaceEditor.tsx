"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  moduleInterfaceQuery, moduleThemeQuery, prepareModuleInterface, suggestModuleInterface,
  type InterfaceRole, type InterfaceRoleDesign, type InterfaceSection, type ModuleInterfaceDesign, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { addonModuleIds, compileComposition, composerRoles, moduleInterfaceBriefLimit, modules, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ModuleUpdateProgress, useModuleUpdate } from "./MaxModuleUpdate";
import { DesignAllowanceStatus, DesignPrompt, MaxDesignSuggestion, useDesignSuggestion } from "./MaxDesignSuggestion";
import { cafePriority, cafeTaskHome, keepCafeMenuLanding } from "./max-cafe-navigation";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import { Artwork, hasVisualHome, orderedHomeBlocks, VisualCards } from "@/lib/max-module-visual/interface-visual";
import { MaxModulePreview } from "./MaxModulePreview";
import { useModulePreviewCatalog } from "./use-module-preview-catalog";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" };
const firstScreens = [{ id: "menu", label: "Сразу меню" }, { id: "cover", label: "Сначала обложка" }] as const;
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
  const available = defaultSections[role].filter(id => id === "team" ? role === "admin"
    : installed.includes(id) && !(id === "cart" && role !== "customer" && installed.includes("orders")));
  const guided = cafeTaskHome(project.composition.preset, design);
  const start = guided && role === "customer" && installed.includes("catalog") ? "catalog" : undefined;
  const priority = guided ? cafePriority(role, design) : design?.navigation ?? [];
  const entries = [...new Set([...priority, ...available])].filter(id => available.includes(id));
  const dock = entries.filter(id => id !== start);
  const home = start ? "Меню" : guided && role === "admin" ? "Обзор" : guided && role === "staff" ? "Смена" : homeLabel[role];
  const primary = [design?.primary, ...primaryDefaults[role], ...entries].find(id => id && available.includes(id));
  const primaryLabel = design?.primary_label ?? (role === "customer" && primary === "catalog"
    ? project.composition.preset === "cafe" ? "Открыть меню" : "Открыть каталог"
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
        {!guided && primaryLabel && <span className={styles.interfaceAction}>{primaryLabel}</span>}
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
      {hasVisualHome(design) ? orderedHomeBlocks(design?.home_blocks).map(id =>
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

function InteractiveComparison({ project, current, draft, role }: {
  project: ModuleProject; current: ModuleInterfaceDesign; draft: ModuleInterfaceDesign; role: InterfaceRole;
}) {
  const savedTheme = useQuery(moduleThemeQuery(project.id));
  const products = useModulePreviewCatalog(project);
  const theme = savedTheme.data?.theme;
  const hasCatalogTheme = Boolean(theme?.palette_id || theme?.typography_id);
  const catalog = useModuleAppearanceCatalog(hasCatalogTheme);
  if (savedTheme.isPending || (hasCatalogTheme && catalog.isPending)) {
    return <p role="status">Загружаем цвета и шрифты проекта…</p>;
  }
  const previews = [{ title: "Текущий экран", design: current }, { title: "Предложенный экран", design: draft }];
  const composition = compileComposition(project.composition);
  return <>
    {(savedTheme.isError || (hasCatalogTheme && catalog.isError)) &&
      <p role="status">Оформление проекта временно недоступно. Превью использует цвета шаблона.</p>}
    <p>{products ? "Каталог из проекта. Заказы, записи и оплата в превью тестовые." : "Действия в превью тестовые."}</p>
    <div className={styles.interfaceComparison}>
      {previews.map(({ title, design }) => <MaxModulePreview key={title} preset={project.composition.preset}
        composition={composition} layout="draft" projectName={project.name} design={design} projectData catalog={products}
        theme={theme} appearanceCatalog={catalog.data} review={{ title, role }} />)}
    </div>
  </>;
}

function isVisualDesign(design?: InterfaceRoleDesign) {
  return Boolean(design?.visual_style || hasVisualHome(design) || Object.values(design?.screens ?? {})
    .some(screen => screen?.artwork || screen?.form_steps));
}

function InterfaceForm({ project, current }: { project: ModuleProject; current: ModuleInterfaceState }) {
  const [brief, setBrief] = useState(() => readModuleInterfaceBrief(project.id));
  const [role, setRole] = useState<InterfaceRole>("customer");
  const [proposal, setProposal] = useState<ModuleInterfaceDesign>();
  const [firstScreen, setFirstScreen] = useState<"menu" | "cover">("menu");
  const preparationId = useRef<string>(null);
  const update = useModuleUpdate(project.id, "interface");
  const suggestion = useDesignSuggestion(`interface:${project.id}:${current.snapshot_id}`, project.id,
    (text, requestId) => suggestModuleInterface(project.id, {
      brief: text, expected_snapshot_id: current.snapshot_id, request_id: requestId,
    }),
    design => {
      preparationId.current = null;
      setFirstScreen("menu");
      const changed = composerRoles.find(id =>
        JSON.stringify(design.roles[id]) !== JSON.stringify(current.design.roles[id]));
      if (changed) setRole(changed);
      setProposal(design);
    },
  );
  const preparation = useMutation({
    mutationFn: (design: ModuleInterfaceDesign) => {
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
  });
  const busy = suggestion.pending || preparation.isPending || update.finish.isPending;
  useMaxWorkspaceDraftGuard(Boolean(proposal) && !update.blocked, busy);
  const canEdit = current.editable && !update.blocked && !update.current.isPending && !update.current.isError;
  const menuFirst = proposal && keepCafeMenuLanding(project.composition.preset, current.design, proposal);
  const selected = firstScreen === "cover" ? proposal : menuFirst;
  const draft = selected ?? (update.blocked ? current.prepared_design : undefined);
  const visualProposal = composerRoles.some(id => isVisualDesign(draft?.roles[id]) || isVisualDesign(current.design.roles[id]));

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
    {canEdit ? <div className={styles.projectForm}>
      <DesignPrompt label="Что изменить" value={brief} onChange={value => {
          setBrief(value);
          saveModuleInterfaceBrief(project.id, value);
        }} maxLength={moduleInterfaceBriefLimit}
        disabled={busy} placeholder={current.supports_visual_design
          ? "Сделай главную как журнальную обложку. Сохрани разделы и основные действия."
          : "Поставь корзину рядом с главной и покажи блюда плиткой."} />
      <MaxDesignSuggestion editor={suggestion} brief={brief} busy={busy} label="Предложить интерфейс"
        showPrevious={!proposal} />
    </div> : <DesignAllowanceStatus editor={suggestion} />}
    {draft && <div className={styles.interfaceReview}>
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
            disabled={busy} aria-pressed={firstScreen === id} onClick={() => {
              if (firstScreen === id) return;
              preparationId.current = null;
              setFirstScreen(id);
            }}>{label}</button>)}
        </div>
      </div>}
      <div className={styles.interfaceComparison}>
        <InterfaceSample title="Сейчас" project={project} role={role} design={current.design.roles[role]} />
        <InterfaceSample title="Предложение" project={project} role={role} design={draft.roles[role]} />
      </div>
      {visualProposal && <InteractiveComparison project={project} current={current.design} draft={draft} role={role} />}
      {canEdit && <div className={styles.projectActions}>
        <Button type="button" disabled={busy} data-product-action="prepare_design" onClick={() => preparation.mutate(draft)}>
          {preparation.isPending ? "Начинаем проверку…" : "Проверить сборку"}
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => setProposal(undefined)}>Закрыть предложение</Button>
      </div>}
    </div>}
    <ModuleUpdateProgress update={update} busy={busy} error={update.blocked ? undefined : preparation.error}
      applyAction="apply_design" applyLabel="Применить интерфейс" />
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
      ? "Опишите внешний вид, компоновку или графику. Разделы и действия приложения сохранятся."
      : "Опишите, как расположить разделы, блоки и основные действия."}</p>
    {current.data ? <InterfaceForm key={current.data.snapshot_id} project={project} current={current.data} />
      : current.error ? <p role="alert">{describeApiError(current.error)}</p>
        : <p role="status">Загружаем настройки экранов…</p>}
  </section>;
}
