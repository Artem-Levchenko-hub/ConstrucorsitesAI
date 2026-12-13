"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, Expand, MessageCircle, Smartphone, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import {
  moduleInterfaceQuery, moduleThemeQuery, prepareModuleInterface, suggestModuleInterface,
  type InterfaceChat, type InterfaceRole, type InterfaceSection, type ModuleInterfaceChoice, type ModuleInterfaceDesign, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { compileComposition, composerRoles, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ModuleUpdateProgress, useModuleUpdate } from "./MaxModuleUpdate";
import { DesignAllowanceStatus, useDesignSuggestion } from "./MaxDesignSuggestion";
import { keepCafeMenuLanding } from "./max-cafe-navigation";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import { describeChoice, DesignActivity, DesignAnswer, DesignComposer, DesignerMessage } from "./MaxInterfaceChat";
import ui from "./max-interface-chat.module.css";
import { MaxModulePreview } from "./MaxModulePreview";
import { useModulePreviewCatalog } from "./use-module-preview-catalog";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" };
const defaultIdeasBrief = "Предложи две разные идеи оформления для этого бизнеса. Учти назначение приложения, сохрани его разделы и действия.";
const firstScreens = [{ id: "menu", label: "Сразу меню" }, { id: "cover", label: "Сначала обложка" }] as const;
type ReviewSelection = { index: number; firstScreen: (typeof firstScreens)[number]["id"] };
type InterfaceReview = ReviewSelection & {
  requestId: string; brief: string; choices: ModuleInterfaceChoice[]; ideas: boolean; open: boolean; source?: InterfaceChat;
};

function initialSelection(source?: InterfaceChat, index = 0): ReviewSelection {
  return { index, firstScreen: source?.base?.roles.customer?.primary === "catalog" ? "cover" : "menu" };
}

function readReviewSelection(key: string, requestId: string, count: number, source?: InterfaceChat): ReviewSelection {
  try {
    const stored: Partial<ReviewSelection> & { requestId?: string } = JSON.parse(sessionStorage.getItem(key) ?? "{}");
    if (stored?.requestId === requestId && typeof stored.index === "number" && Number.isInteger(stored.index) &&
      stored.index >= 0 && stored.index < count && (stored.firstScreen === "menu" || stored.firstScreen === "cover")) {
      return { index: stored.index, firstScreen: stored.firstScreen };
    }
  } catch { /* The choices can still be opened without session storage. */ }
  return initialSelection(source);
}

type IdeaPreview = { title: string; key: string };
type PreparedCandidate = { design: ModuleInterfaceDesign; idea?: IdeaPreview };

function DesignPhone({ project, design, role, title, onSection }: {
  project: ModuleProject; design: ModuleInterfaceDesign; role: InterfaceRole; title: string;
  onSection: (section?: InterfaceSection) => void;
}) {
  const savedTheme = useQuery(moduleThemeQuery(project.id));
  const products = useModulePreviewCatalog(project);
  const theme = savedTheme.data?.theme;
  const hasCatalogTheme = Boolean(theme?.palette_id || theme?.typography_id);
  const catalog = useModuleAppearanceCatalog(hasCatalogTheme);
  if (savedTheme.isPending || (hasCatalogTheme && catalog.isPending)) {
    return <p role="status">Загружаем цвета и шрифты проекта…</p>;
  }
  return <>
    {(savedTheme.isError || (hasCatalogTheme && catalog.isError)) &&
      <p role="status">Не удалось загрузить оформление. В превью цвета шаблона.</p>}
    <MaxModulePreview preset={project.composition.preset} composition={compileComposition(project.composition)}
      layout="draft" projectName={project.name} phoneDevice="iphone-15-pro" design={design} projectData
      catalog={products} theme={theme} appearanceCatalog={catalog.data} review={{ title, role, onSection }} />
  </>;
}

type Turn = { id: string; brief: string; answer: string };

function InterfaceForm({ project, current, refreshDesign, refreshingDesign }: {
  project: ModuleProject; current: ModuleInterfaceState; refreshDesign: () => Promise<unknown>; refreshingDesign: boolean;
}) {
  const [brief, setBrief] = useState(() => readModuleInterfaceBrief(project.id));
  const [role, setRole] = useState<InterfaceRole>("customer");
  const [review, setReview] = useState<InterfaceReview>();
  const [history, setHistory] = useState<Turn[]>([]);
  const [original, setOriginal] = useState(false);
  const [section, setSection] = useState<InterfaceSection>();
  const thread = useRef<HTMLDivElement>(null);
  const phone = useRef<HTMLElement>(null);
  const mobileTrigger = useRef<HTMLButtonElement>(null);
  const [expanded, setExpanded] = useState(false);
  function changeBrief(value: string) {
    setBrief(value);
    saveModuleInterfaceBrief(project.id, value);
  }
  const selectionKey = `yleum:interface-choice:${project.id}:${current.snapshot_id}`;
  const preparationId = useRef<string>(null);
  const preparing = useRef(false);
  const update = useModuleUpdate(project.id, "interface");
  const supportsIdeas = current.supports_visual_design === true;
  const text = brief.trim();
  const ideasBrief = supportsIdeas ? (text.length >= 3 ? text : text ? `${defaultIdeasBrief} Учти пожелание «${text}».` : defaultIdeasBrief) : undefined;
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
    const { requestId, index, firstScreen } = next;
    try { sessionStorage.setItem(selectionKey, JSON.stringify({ requestId, index, firstScreen })); }
    catch { /* The choice remains selected in this tab. */ }
  }
  function selectChoice(next: InterfaceReview) {
    setOriginal(false);
    const design = next.choices[next.index].design;
    if (!update.blocked && !preparation.isPending) resetPreparation();
    const base = next.source?.base ?? current.design;
    const target = next.source?.role ?? role;
    const changed = (id: InterfaceRole) => JSON.stringify(design.roles[id]) !== JSON.stringify(base.roles[id]);
    setRole(changed(target) ? target : composerRoles.find(changed) ?? target);
    rememberSelection(next);
  }
  const suggestion = useDesignSuggestion(`interface:${project.id}:${current.snapshot_id}`, project.id,
    async (text, requestId, ideas, chat) => {
      if (ideas && !supportsIdeas) throw new Error("Чтобы получить идеи оформления, обновите установленные модули.");
      return suggestModuleInterface(project.id, {
        brief: text, expected_snapshot_id: current.snapshot_id, request_id: requestId, ...(ideas && { ideas }), ...(chat && { chat }),
      });
    }, (result, requestId, submitted, replay, source) => {
      if (!replay && (!text || submitted === text || submitted === ideasBrief)) changeBrief("");
      if (review?.requestId === requestId) {
        selectChoice({ ...review, open: true });
        return;
      }
      if (review) {
        const last = review.choices[review.index];
        const turn = { id: review.requestId, brief: review.brief, answer: describeChoice(last, role) };
        setHistory(turns => [...turns.slice(-7), turn]);
      }
      const ideas = "choices" in result;
      const choices = ideas ? result.choices : [{
        title: "Предложение", design: { roles: result.roles }, explanation: result.explanation,
      }];
      const selection = readReviewSelection(selectionKey, requestId, choices.length, source);
      selectChoice({ ...selection, choices, requestId, brief: submitted, ideas, open: true, source });
    }, { confirmProgress: true },
  );
  const busy = suggestion.pending || preparation.isPending || update.finish.isPending;
  const locked = busy || suggestion.statusUnknown;
  const choice = review?.open ? review.choices[review.index] : undefined;
  const proposal = choice?.design;
  const firstScreen = review?.firstScreen ?? "menu";
  const canEdit = current.editable && !update.blocked && !update.current.isPending && !update.current.isError;
  const menuFirst = proposal && keepCafeMenuLanding(project.composition.preset, current.design, proposal);
  const selected = firstScreen === "cover" ? proposal : menuFirst;
  const restored = !!selected && JSON.stringify(selected.roles) === JSON.stringify(current.design.roles);
  useMaxWorkspaceDraftGuard(Boolean(selected) && !restored && !update.blocked, locked);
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
  const showOriginal = !draft || (!update.blocked && (original || restored));
  const previewTitle = showOriginal ? "Текущий экран" : activeIdea?.title ?? "Предложенный экран";
  const pendingRequest = suggestion.previous && !suggestion.previous.delivered ? suggestion.previous : null;
  useEffect(() => {
    const log = thread.current;
    if (log && !expanded) log.scrollTop = log.scrollHeight;
  }, [review, pendingRequest, suggestion.activity, suggestion.error, operationState, expanded, waitingForDesign, preparation.error]);
  useEffect(() => {
    const panel = phone.current;
    if (!expanded || !panel) return;
    // Leave the interactive phone mounted so its navigation and form state survive zoom.
    const muted: HTMLElement[] = [];
    for (let node = panel; node.parentElement; node = node.parentElement) {
      for (const other of node.parentElement.children) {
        if (other !== node && other instanceof HTMLElement && !other.inert) {
          muted.push(other);
          other.inert = true;
        }
      }
    }
    const focusControl = () => panel.querySelector<HTMLElement>("button[aria-label]")?.focus({ preventScroll: true });
    panel.focus({ preventScroll: true });
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setExpanded(false); };
    window.addEventListener("keydown", escape);
    const trigger = mobileTrigger.current;
    return () => {
      window.removeEventListener("keydown", escape);
      for (const other of muted) other.inert = false;
      if (trigger?.offsetWidth) trigger.focus({ preventScroll: true });
      else focusControl();
    };
  }, [expanded]);

  return <div className={ui.studio} data-expanded={expanded}>
    <div className={ui.chat}>
      <div className={ui.chatHead}>
        <strong><MessageCircle aria-hidden="true" />Чат с дизайнером</strong>
        <button type="button" ref={mobileTrigger} className={ui.mobile} onClick={() => setExpanded(true)}>
          <Smartphone aria-hidden="true" />Превью
        </button>
      </div>
      <div ref={thread} role="log" aria-label="Диалог о дизайне" className={ui.thread} tabIndex={0}>
        {!review && !update.blocked && <DesignerMessage>
          <p>Каким будет «{project.name}»?</p>
          <p>{supportsIdeas ? "Назовите стиль или попросите переместить блоки. Могу предложить две идеи на выбор."
            : "Расскажите, как расположить разделы и основные действия."}</p>
          {supportsIdeas && <p>{current.supports_form_steps
            ? "Например, «Поставь кнопку перед фото. В анкете покажи сначала „Телефон“, затем „Адрес“»."
            : "Например, «Подними главную кнопку над иллюстрацией»."}</p>}
        </DesignerMessage>}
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
        {history.map(turn => <div key={turn.id} className={ui.turn}>
          <p className={ui.user}>{turn.brief}</p>
          <DesignerMessage><p>{turn.answer}</p></DesignerMessage>
        </div>)}
        {review && !update.blocked && <p className={ui.user}>{review.brief}</p>}
        {draft && <DesignerMessage>
          {!update.blocked && choice ? <DesignAnswer choice={choice} role={role}>
            {review?.ideas &&
              <div className={ui.choices} role="group" aria-label="Идеи оформления">
                {review.choices.map(({ title }, index) => <button type="button" key={index}
                  aria-pressed={review.index === index} disabled={!canEdit || locked} onClick={() => {
                    if (locked || preparing.current) return;
                    if (index === review.index) setOriginal(false);
                    else selectChoice({ ...review, ...initialSelection(review.source, index) });
                  }}>{title}</button>)}
              </div>}
          </DesignAnswer> : <p>В телефоне версия из проверяемой сборки.</p>}
          {canEdit && !showOriginal && role === "customer" && menuFirst !== proposal && <div className={styles.workPanelTitle}>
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
          {restored && canEdit && <p role="status">Так уже выглядит текущая версия. Применять изменения не нужно.</p>}
          {canEdit && !restored && <div className={ui.actions}>
            {showOriginal ? <Button type="button" variant="outline" onClick={() => setOriginal(false)}>Показать предложение</Button> :
              <Button type="button" disabled={locked} data-product-action="prepare_design" onClick={() => {
                if (locked || preparing.current) return;
                preparing.current = true;
                preparation.mutate({ design: draft, idea: activeIdea });
              }}>
                {preparation.isPending ? "Начинаем проверку…" : "Проверить сборку"}
              </Button>}
            <Button type="button" variant="outline" disabled={locked} onClick={() => {
              if (preparing.current) return;
              if (review) setReview({ ...review, open: false });
              resetPreparation();
            }}>Закрыть предложение</Button>
          </div>}
        </DesignerMessage>}
        {review && !review.open && !update.blocked && <p className={ui.muted}>Предложение закрыто. Текущий дизайн сохранён.</p>}
        {pendingRequest && <p className={ui.user}>{pendingRequest.brief}</p>}
        <DesignActivity editor={suggestion} />
        {waitingForDesign && !preparation.isPending && <>
          <p role="status">{refreshingDesign ? "Загружаем интерфейс из проверенной сборки…"
            : "Интерфейс из проверенной сборки пока не подтверждён."}</p>
          {!refreshingDesign && <Button type="button" variant="outline" disabled={busy} onClick={() => {
            void update.current.refetch();
            void refreshDesign();
          }}>Обновить состояние интерфейса</Button>}
        </>}
        <ModuleUpdateProgress update={update} busy={busy} error={update.blocked ? undefined : preparation.error}
          showCompletion={!pendingRequest && !suggestion.error && !suggestion.pending && !preparation.isPending && (!draft || restored)}
          allowApply={Boolean(checkedDesign)} applyAction="apply_design" applyLabel="Применить интерфейс" />
      </div>
      {canEdit ? <DesignComposer editor={suggestion} busy={busy} brief={brief} change={changeBrief}
        ideasBrief={ideasBrief} chat={{ role, section, base: showOriginal ? undefined : draft }} open={!!proposal} />
        : <DesignAllowanceStatus editor={suggestion} supportsIdeas={supportsIdeas} />}
    </div>
    <aside ref={phone} className={ui.phone} aria-label="Превью приложения"
      role={expanded ? "dialog" : undefined} aria-modal={expanded || undefined} tabIndex={-1}>
      <div className={ui.phoneBar}>
        <button type="button" className={ui.mobile} onClick={() => setExpanded(false)}>
          <ArrowLeft aria-hidden="true" />Чат
        </button>
        <select aria-label="Чей экран показать" value={role} onChange={event => setRole(event.target.value as InterfaceRole)}>
          {composerRoles.map(id => <option key={id} value={id}>{roleLabel[id]}</option>)}
        </select>
        {draft && !restored && !update.blocked && <div className={ui.toggle} role="group" aria-label="Сравнить оформление">
          <button type="button" aria-pressed={showOriginal} onClick={() => setOriginal(true)}>Сейчас</button>
          <button type="button" aria-pressed={!showOriginal} onClick={() => setOriginal(false)}>Предложение</button>
        </div>}
        <button type="button" aria-label={expanded ? "Свернуть превью" : "Увеличить превью"}
          className={ui.expand} onClick={() => setExpanded(!expanded)}>
          {expanded ? <X aria-hidden="true" /> : <Expand aria-hidden="true" />}
        </button>
      </div>
      <DesignPhone project={project} design={showOriginal || !draft ? current.design : draft}
        role={role} title={previewTitle} onSection={setSection} />
      <p className={ui.caption}>{!showOriginal && activeIdea ? activeIdea.title : "Превью"} · Действия тестовые</p>
    </aside>
  </div>;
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
  return <section className={ui.editor} data-design-chat="" aria-labelledby="module-interface-title">
    <h2 id="module-interface-title" ref={heading} tabIndex={-1} className="sr-only">ИИ-фронтенд</h2>
    {current.data ? <InterfaceForm key={current.data.snapshot_id} project={project} current={current.data}
      refreshDesign={current.refetch} refreshingDesign={current.isFetching} />
      : current.error ? <p role="alert">{describeApiError(current.error)}</p>
        : <p role="status">Загружаем настройки экранов…</p>}
  </section>;
}
