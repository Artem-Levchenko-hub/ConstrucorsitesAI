"use client";

import Link from "./StudioProjectLink";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft, ChevronDown, Expand, MessageCircle, ShieldCheck, Smartphone, UserRound, UsersRound, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { describeApiError } from "@/lib/api/errors";
import {
  moduleInterfaceQuery, moduleThemeQuery, prepareModuleInterface, suggestModuleInterface,
  type InterfaceChat, type InterfaceRole, type InterfaceSection, type ModuleInterfaceChoice, type ModuleInterfaceDesign, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { compileComposition, composerRoles, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ModuleUpdateProgress, useModuleUpdate } from "./MaxModuleUpdate";
import { DesignAllowanceStatus, useDesignSuggestion } from "./MaxDesignSuggestion";
import { formatDemoPrice } from "@/lib/max-composer-demo";
import { keepCafeMenuLanding } from "./max-cafe-navigation";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { moduleLink } from "@/lib/max-module-navigation";
import { describeChoice, DesignActivity, DesignAnswer, DesignComposer, DesignerMessage, VisualResult } from "./MaxInterfaceChat";
import ui from "./max-interface-chat.module.css";
import { MaxSectionCopy } from "./MaxSectionCopy";
import { MaxModulePreview, type PreviewCatalog } from "./MaxModulePreview";
import { useModulePreviewCatalog } from "./use-module-preview-catalog";
import { useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Администратор" };
const roleIcon = { customer: UserRound, staff: UsersRound, admin: ShieldCheck };
const defaultIdeasBrief = "Предложи две разные идеи оформления для этого бизнеса. Учти назначение приложения, сохрани его разделы и действия.";
const firstScreens = [{ id: "menu", label: "Сразу меню" }, { id: "cover", label: "Сначала обложка" }] as const;
type ReviewSelection = { index: number; firstScreen: (typeof firstScreens)[number]["id"] };
type InterfaceReview = ReviewSelection & {
  manual?: boolean;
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

function catalogHint(catalog?: PreviewCatalog): InterfaceChat["catalog_hint"] {
  const items = catalog?.items.slice(0, 100);
  if (!items?.length) return;
  return {
    sample_size: items.length,
    photos: items.filter(item => item.photo).length,
    services: items.filter(item => item.kind === "service" || item.bookable).length,
    longest_name: Math.max(...items.map(item => [...item.name].length)),
    longest_price: Math.max(...items.map(item => formatDemoPrice(item.price).length)),
  };
}

function DesignPhone({ project, products, design, role, title, onSection, onWidth }: {
  products?: PreviewCatalog;
  project: ModuleProject; design: ModuleInterfaceDesign; role: InterfaceRole; title: string;
  onSection: (section?: InterfaceSection) => void; onWidth: (width: number) => void;
}) {
  const savedTheme = useQuery(moduleThemeQuery(project.id));
  const theme = savedTheme.data?.theme;
  const hasCatalogTheme = Boolean(theme?.palette_id || theme?.typography_id);
  const catalog = useModuleAppearanceCatalog(hasCatalogTheme);
  const waiting = savedTheme.isPending || (hasCatalogTheme && catalog.isPending);
  const viewport = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const frame = viewport.current?.querySelector<HTMLElement>(`.${styles.previewPhone}`);
    if (!frame) return;
    const sync = () => { if (frame.offsetWidth > 0) onWidth(frame.offsetWidth); };
    sync();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(sync);
    observer.observe(frame);
    return () => observer.disconnect();
  }, [waiting, role, onWidth]);
  if (waiting) {
    return <p role="status">Загружаем цвета и шрифты проекта…</p>;
  }
  return <>
    {(savedTheme.isError || (hasCatalogTheme && catalog.isError)) &&
      <p role="status">Не удалось загрузить оформление. В превью цвета шаблона.</p>}
    <div className={ui.phonePreview} ref={viewport}>
      <MaxModulePreview preset={project.composition.preset} composition={compileComposition(project.composition)}
        layout="draft" projectName={project.name} phoneDevice="iphone-15-pro" design={design} projectData
        catalog={products} theme={theme} appearanceCatalog={catalog.data} review={{ title, role, onSection }} />
    </div>
  </>;
}

type Turn = { id: string; brief: string; answer: string; visualCheck?: ModuleInterfaceChoice["visual_check"] };

function InterfaceForm({ project, current, refreshDesign, refreshingDesign, active, preserveAppTabs }: {
  project: ModuleProject; current: ModuleInterfaceState; refreshDesign: () => Promise<unknown>; refreshingDesign: boolean;
  active: boolean; preserveAppTabs: boolean;
}) {
  const products = useModulePreviewCatalog(project);
  const [brief, setBrief] = useState(() => readModuleInterfaceBrief(project.id));
  const [role, setRole] = useState<InterfaceRole>("customer");
  const [freeLayout, setFreeLayout] = useState<boolean>();
  const [fromScratch, setFromScratch] = useState<boolean>();
  const [review, setReview] = useState<InterfaceReview>();
  const [history, setHistory] = useState<Turn[]>([]);
  const [original, setOriginal] = useState(false);
  const [section, setSection] = useState<InterfaceSection>();
  const thread = useRef<HTMLDivElement>(null);
  const [phone, setPhone] = useState<HTMLElement | null>(null);
  const previewTrigger = useRef<HTMLButtonElement>(null);
  const chatPreviewButton = useRef<HTMLButtonElement>(null);
  const expandButton = useRef<HTMLButtonElement>(null);
  const roleTrigger = useRef<HTMLButtonElement>(null);
  const restoreRoleFocus = useRef(false);
  const [expanded, setExpanded] = useState(false);
  const [roleMenuOpen, setRoleMenuOpen] = useState(false);
  if (!active && expanded) setExpanded(false);
  if (!active && roleMenuOpen) setRoleMenuOpen(false);
  const updatePhoneWidth = useCallback((width: number) => {
    phone?.style.setProperty("--phone-frame-width", `${width}px`);
  }, [phone]);
  function openPreview(trigger: HTMLButtonElement) {
    previewTrigger.current = trigger;
    setExpanded(true);
  }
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
    mutationKey: ["module-prepare", project.id, "interface"],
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
    setFreeLayout(undefined);
    setFromScratch(undefined);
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
        const turn = {
          id: review.requestId, brief: review.brief,
          answer: describeChoice(last, role), visualCheck: last.visual_check,
        };
        setHistory(turns => [...turns.slice(-7), turn]);
      }
      const ideas = "choices" in result;
      const choices = ideas ? result.choices : [{
        title: "Предложение", design: { roles: result.roles }, explanation: result.explanation,
        visual_check: result.visual_check,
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
  const menuFirst = proposal && (review?.manual || proposal.roles.customer?.navigation_frontend
    ? proposal : keepCafeMenuLanding(project.composition.preset, current.design, proposal));
  const selected = firstScreen === "cover" ? proposal : menuFirst;
  const restored = !!selected && JSON.stringify(selected.roles) === JSON.stringify(current.design.roles);
  useMaxWorkspaceDraftGuard(Boolean(selected) && !restored && !update.blocked, locked, preserveAppTabs ? "app" : "project");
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
  const generateFrontend = current.supports_frontend === true && (freeLayout ?? showOriginal);
  const fresh = generateFrontend && (fromScratch ?? showOriginal);
  const hint = generateFrontend ? catalogHint(products) : undefined;
  const previewTitle = showOriginal ? "Текущий экран" : activeIdea?.title ?? "Предложенный экран";
  const pendingRequest = suggestion.previous && !suggestion.previous.delivered ? suggestion.previous : null;
  useEffect(() => {
    const log = thread.current;
    if (log && !expanded) log.scrollTop = log.scrollHeight;
  }, [review, pendingRequest, suggestion.activity, suggestion.error, operationState, expanded, waitingForDesign, preparation.error]);
  useEffect(() => {
    const panel = phone;
    if (!expanded || !panel) return;
    // Leave the interactive phone mounted so its navigation and form state survive zoom.
    const muted: HTMLElement[] = [];
    for (let node = panel; node.parentElement; node = node.parentElement) {
      for (const other of node.parentElement.children) {
        if (other !== node && other instanceof HTMLElement && !other.hasAttribute("inert")) {
          muted.push(other);
          other.setAttribute("inert", "");
        }
      }
    }
    panel.focus({ preventScroll: true });
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape" && !event.defaultPrevented) setExpanded(false); };
    window.addEventListener("keydown", escape);
    const focusTargets = [previewTrigger.current, chatPreviewButton.current, expandButton.current];
    return () => {
      // A menu may still have a deferred close callback. Once its parent
      // closes, only the preview opener should receive focus.
      restoreRoleFocus.current = false;
      window.removeEventListener("keydown", escape);
      for (const other of muted) other.removeAttribute("inert");
      if (panel.closest("[hidden]")) return;
      const visible = focusTargets.find(button => button?.isConnected && button.offsetWidth > 0);
      visible?.focus({ preventScroll: true });
    };
  }, [expanded, phone]);

  const RoleIcon = roleIcon[role];
  return <div className={ui.studio} data-expanded={expanded}>
    <div className={ui.chat}>
      <div className={ui.chatHead}>
        <strong><MessageCircle aria-hidden="true" />Чат с дизайнером</strong>
        <button type="button" ref={chatPreviewButton} className={ui.mobile} onClick={event => openPreview(event.currentTarget)}>
          <Smartphone aria-hidden="true" />Превью
        </button>
      </div>
      {canEdit && current.supports_frontend && (
        <div className={`${ui.toggle} ${ui.generationMode}`} role="group" aria-label="Режим дизайнера">
          <button type="button" disabled={locked} aria-pressed={fresh}
            title="Сравнить три концепции и сверстать дизайн без прежнего оформления"
            onClick={() => { setFreeLayout(true); setFromScratch(true); }}>С нуля</button>
          <button type="button" disabled={locked} aria-pressed={generateFrontend && !fresh}
            title="Изменить вёрстку с учётом текущего дизайна"
            onClick={() => { setFreeLayout(true); setFromScratch(false); }}>Свободная вёрстка</button>
          <button type="button" disabled={locked} aria-pressed={!generateFrontend}
            onClick={() => setFreeLayout(false)}>Точечная правка</button>
        </div>
      )}
      <div ref={thread} role="log" aria-label="Диалог о дизайне" className={ui.thread} tabIndex={0}>
        {!review && !update.blocked && <DesignerMessage>
          <p>Каким будет «{project.name}»?</p>
          <p>{supportsIdeas ? "Расскажите, для кого это приложение и какое впечатление оно должно производить. Стиль я могу придумать сам."
            : "Расскажите, как расположить разделы и основные действия."}</p>
          {current.supports_frontend ? <p>{generateFrontend
            ? <>{fresh ? "Сравню три концепции и сверстаю лучший вариант с нуля." : "Возьму за основу текущий дизайн."}
              {" "}Проверю экраны по снимкам превью{products ? " с товарами проекта" : ""}. Действия в превью тестовые.</>
            : "Укажите, что изменить. Остальное оформление сохраню."}</p>
            : supportsIdeas && <p>{current.supports_form_steps
            ? "Можно настроить один экран. Например, «В анкете сначала покажи телефон, затем адрес»."
            : "Можно поменять один экран или оформить сразу все разделы."}</p>}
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
        {draft && !restored && <p className={ui.muted}>Изменения по ролям · {composerRoles
          .filter(id => JSON.stringify(draft.roles[id]) !== JSON.stringify(current.design.roles[id]))
          .map(id => roleLabel[id]).join(", ") || "нет"}</p>}
        {canEdit && current.supports_visual_design && <MaxSectionCopy key={role + (review?.requestId ?? "")}
          project={project} role={role} roleName={roleLabel[role]} section={section} disabled={locked}
          design={draft ?? current.design} preview={design => {
            resetPreparation();
            setOriginal(false);
            setReview({ manual: true, requestId: crypto.randomUUID(), brief: "Правка текста · " + roleLabel[role],
              choices: [{ design, title: "Тексты раздела", explanation: "Проверьте подписи в превью." }],
              ideas: false, open: true, index: 0, firstScreen: "cover" });
          }} />}
        {history.map(turn => <div key={turn.id} className={ui.turn}>
          <p className={ui.user}>{turn.brief}</p>
          <DesignerMessage>
            <p>{turn.answer}</p>
            {turn.visualCheck && <VisualResult check={turn.visualCheck} />}
          </DesignerMessage>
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
          {canEdit && !showOriginal && !review?.manual && role === "customer" && menuFirst !== proposal && <div className={styles.workPanelTitle}>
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
          {canEdit && !restored && <p>Это предпросмотр. Нажмите «Проверить сборку», затем «Применить интерфейс». Клиенты увидят изменения после публикации.</p>}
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
        ideasBrief={ideasBrief} onPreset={reset => { setFreeLayout(true); setFromScratch(reset); }} chat={{
          role, section, base: showOriginal ? undefined : draft,
          ...(generateFrontend && { generate_frontend: true }), ...(fresh && { fresh_start: true }),
          ...(hint && { catalog_hint: hint }),
        }} open={!!proposal} />
        : <DesignAllowanceStatus editor={suggestion} supportsIdeas={supportsIdeas} />}
    </div>
    <aside ref={setPhone} className={ui.phone} aria-label="Превью приложения"
      role={expanded ? "dialog" : undefined} aria-modal={expanded || undefined} tabIndex={-1}>
      <div className={ui.phoneBar}>
        <button type="button" className={ui.mobile} onClick={() => setExpanded(false)}>
          <ArrowLeft aria-hidden="true" />Чат
        </button>
        <DropdownMenu modal={false} open={roleMenuOpen} onOpenChange={open => {
          if (open) restoreRoleFocus.current = true;
          setRoleMenuOpen(open);
        }}>
          <DropdownMenuTrigger asChild>
            <button ref={roleTrigger} type="button" className={ui.roleTrigger} aria-label={`Чей экран показать · ${roleLabel[role]}`}>
              <RoleIcon aria-hidden="true" /> <span>{roleLabel[role]}</span>
              <ChevronDown className={ui.chevron} aria-hidden="true" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent className={ui.roleMenu} data-max-studio align="start" portalContainer={expanded ? phone ?? undefined : undefined}
            onEscapeKeyDown={event => {
              // The closing menu still captures Escape during its exit animation.
              event.stopPropagation();
              if (!roleMenuOpen && expanded) setExpanded(false);
            }}
            onInteractOutside={() => { restoreRoleFocus.current = false; }}
            onCloseAutoFocus={event => {
              event.preventDefault();
              if (active && restoreRoleFocus.current) roleTrigger.current?.focus({ preventScroll: true });
            }}>
            <DropdownMenuRadioGroup aria-label="Чей экран показать" value={role} onValueChange={value => setRole(value as InterfaceRole)}>
              {composerRoles.map(id => {
                const Icon = roleIcon[id];
                return <DropdownMenuRadioItem className={ui.roleItem} key={id} value={id}>
                  <Icon aria-hidden="true" /> {roleLabel[id]}
                </DropdownMenuRadioItem>;
              })}
            </DropdownMenuRadioGroup>
          </DropdownMenuContent>
        </DropdownMenu>
        <button type="button" ref={expandButton} aria-label={expanded ? "Свернуть превью" : "Увеличить превью"}
          aria-expanded={expanded} className={ui.expand} onClick={event => {
            if (expanded) setExpanded(false);
            else openPreview(event.currentTarget);
          }}>
          {expanded ? <X aria-hidden="true" /> : <Expand aria-hidden="true" />}
        </button>
      </div>
      {draft && !restored && !update.blocked && <div className={ui.toggle} role="group" aria-label="Сравнить оформление">
        <button type="button" aria-pressed={showOriginal} onClick={() => setOriginal(true)}>Сейчас</button>
        <button type="button" aria-pressed={!showOriginal} onClick={() => setOriginal(false)}>Предложение</button>
      </div>}
      <DesignPhone project={project} products={products} design={showOriginal || !draft ? current.design : draft}
        role={role} title={previewTitle} onSection={setSection} onWidth={updatePhoneWidth} />
      <p className={ui.caption}>{!showOriginal && activeIdea ? activeIdea.title : "Превью"} · Действия тестовые</p>
    </aside>
  </div>;
}

export function MaxModuleInterfaceEditor({ project, active = true, preserveAppTabs = false }: {
  project: ModuleProject; active?: boolean; preserveAppTabs?: boolean;
}) {
  const current = useQuery(moduleInterfaceQuery(project));
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (active && window.location.hash === "#module-interface-title") {
      heading.current?.focus({ preventScroll: true });
    }
  }, [active]);
  return <section className={ui.editor} data-design-chat="" aria-labelledby="module-interface-title">
    <h2 id="module-interface-title" ref={heading} tabIndex={-1} className="sr-only">ИИ-фронтенд</h2>
    {current.data ? <InterfaceForm key={current.data.snapshot_id} project={project} current={current.data} active={active} preserveAppTabs={preserveAppTabs}
      refreshDesign={current.refetch} refreshingDesign={current.isFetching} />
      : current.error ? <p role="alert">{describeApiError(current.error)}</p>
        : <p role="status">Загружаем настройки экранов…</p>}
  </section>;
}
