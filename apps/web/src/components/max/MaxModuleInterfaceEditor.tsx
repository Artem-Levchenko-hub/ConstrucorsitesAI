"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  moduleInterfaceQuery, prepareModuleInterface, suggestModuleInterface,
  type InterfaceRole, type InterfaceRoleDesign, type InterfaceSection, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { addonModuleIds, composerRoles, moduleInterfaceBriefLimit, modules, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ModuleUpdateProgress, useModuleUpdate } from "./MaxModuleUpdate";
import { cafePriority, cafeTaskHome } from "./max-cafe-navigation";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" };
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
    ? project.composition.preset === "cafe" ? "Посмотреть меню" : "Открыть каталог"
    : role === "customer" && primary === "booking" ? "Выбрать время"
    : primary && sectionName(primary, project, role));
  const heading = design?.home_title ?? (guided ? home : role === "customer" ? project.name : homeLabel[role]);
  const description = design?.home_description ?? (!guided && role === "customer" && primary === "catalog" &&
    project.composition.preset === "cafe" ? "Посмотрите меню и выберите, что хочется сегодня." : undefined);
  const screens = entries.flatMap(id => {
    const screen = design?.screens?.[id];
    return screen && (screen.title || screen.description || screen.layout) ? [{ id, screen }] : [];
  });
  const navigation = <ul className={styles.interfaceNav} aria-label="Нижнее меню">
    {[home, ...dock.slice(0, dock.length > 3 ? 2 : 3).map(id =>
      guided && id === "booking" && role !== "admin" ? role === "customer" ? "Столики" : "Брони" : sectionName(id, project, role)),
      ...(dock.length > 3 ? ["Ещё"] : [])].map((name, index) => <li key={index}>{name}</li>)}
  </ul>;

  return <section className={styles.interfaceSample} aria-label={title}>
    <h3>{title}</h3>
    <div className={styles.interfaceCanvas} data-layout={design?.home_layout ?? "standard"}>
      <div className={styles.interfaceIntro}>
        <strong>{heading}</strong>
        {description && <p>{description}</p>}
        {!guided && primaryLabel && <span className={styles.interfaceAction}>{primaryLabel}</span>}
      </div>
      {design?.home_layout === "sections-first" && <ul className={styles.interfaceSections}>
        {entries.slice(0, 4).map(id => <li key={id}>{sectionName(id, project, role)}</li>)}
      </ul>}
      {navigation}
    </div>
    {screens.length > 0 && <dl className={styles.interfaceScreens}>
      {screens.map(({id, screen}) => <div key={id}>
          <dt>{sectionName(id, project, role)}</dt>
          <dd>{screen.title}{screen.layout && <small>{screen.layout === "cards" ? "Плитка" : "Список"}</small>}
            {screen.description && <p>{screen.description}</p>}</dd>
        </div>)}
    </dl>}
  </section>;
}

function InterfaceForm({ project, current }: { project: ModuleProject; current: ModuleInterfaceState }) {
  const [brief, setBrief] = useState(() => readModuleInterfaceBrief(project.id));
  const [role, setRole] = useState<InterfaceRole>("customer");
  const [showSuggestion, setShowSuggestion] = useState(false);
  const lastRequest = useRef<{ brief: string; id: string }>(null);
  const preparationId = useRef<string>(null);
  const update = useModuleUpdate(project.id, "interface");
  const suggestion = useMutation({
    mutationFn: (text: string) => {
      if (lastRequest.current?.brief !== text) lastRequest.current = { brief: text, id: crypto.randomUUID() };
      return suggestModuleInterface(project.id, {
        brief: text, expected_snapshot_id: current.snapshot_id, request_id: lastRequest.current.id,
      });
    },
    onSuccess: design => {
      preparationId.current = null;
      const changed = composerRoles.find(id =>
        JSON.stringify(design.roles[id]) !== JSON.stringify(current.design.roles[id]));
      if (changed) setRole(changed);
      setShowSuggestion(true);
    },
  });
  const preparation = useMutation({
    mutationFn: (design: NonNullable<typeof suggestion.data>) => {
      preparationId.current ??= crypto.randomUUID();
      return prepareModuleInterface(project.id, {
        design, expected_snapshot_id: current.snapshot_id, request_id: preparationId.current,
      });
    },
    onSuccess: result => {
      preparationId.current = null;
      update.remember(result);
    },
    onError: () => void update.current.refetch(),
  });
  const busy = suggestion.isPending || preparation.isPending || update.finish.isPending;
  useMaxWorkspaceDraftGuard(showSuggestion && !update.blocked, busy);
  const canEdit = current.editable && !update.blocked && !update.current.isPending && !update.current.isError;
  const draft = (showSuggestion ? suggestion.data : undefined) ??
    (update.blocked ? current.prepared_design : undefined);

  return <>
    {current.requires_module_update ? <p>
      Сначала <Link className={styles.inlineLink} href={moduleLink(project.id, "modules")}>
        обновите установленные модули
      </Link>, чтобы открыть редактор для этого черновика.
    </p> : !current.editable && <p>Откройте черновик, чтобы подготовить новую компоновку.</p>}
    {canEdit && <form className={styles.projectForm} onSubmit={event => {
      event.preventDefault();
      if (brief.trim().length >= 3 && !busy) suggestion.mutate(brief.trim());
    }}>
      <label>Что изменить
        <textarea value={brief} onChange={event => {
          setBrief(event.target.value);
          saveModuleInterfaceBrief(project.id, event.target.value);
        }} maxLength={moduleInterfaceBriefLimit}
          disabled={busy} placeholder="Поставь корзину рядом с главной и покажи блюда плиткой." />
      </label>
      <Button type="submit" disabled={busy || brief.trim().length < 3}>
        {suggestion.isPending ? "Готовим предложение…" : "Предложить интерфейс"}
      </Button>
    </form>}
    {draft && <div className={styles.interfaceReview}>
      <div className={styles.workPanelTitle}>
        <h3>Схема экранов</h3>
        <div className={styles.roleTabs} role="group" aria-label="Роль на схеме">
          {composerRoles.map(id => <button key={id} type="button"
            aria-pressed={id === role} onClick={() => setRole(id)}>{roleLabel[id]}</button>)}
        </div>
      </div>
      <div className={styles.interfaceComparison}>
        <InterfaceSample title="Сейчас" project={project} role={role} design={current.design.roles[role]} />
        <InterfaceSample title="Предложение" project={project} role={role} design={draft.roles[role]} />
      </div>
      {canEdit && <div className={styles.projectActions}>
        <Button type="button" disabled={busy} onClick={() => preparation.mutate(draft)}>
          {preparation.isPending ? "Начинаем проверку…" : "Проверить сборку"}
        </Button>
        <Button type="button" variant="outline" disabled={busy} onClick={() => setShowSuggestion(false)}>Закрыть предложение</Button>
      </div>}
    </div>}
    <ModuleUpdateProgress update={update} busy={busy} error={suggestion.error ?? preparation.error} applyLabel="Применить интерфейс" />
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
    <p>Опишите, как расположить разделы, блоки и основные действия.</p>
    {current.data ? <InterfaceForm project={project} current={current.data} />
      : current.error ? <p role="alert">{describeApiError(current.error)}</p>
        : <p role="status">Загружаем настройки экранов…</p>}
  </section>;
}
