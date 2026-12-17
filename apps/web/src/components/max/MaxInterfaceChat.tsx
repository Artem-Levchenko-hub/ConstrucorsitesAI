"use client";

import { useId, useRef, type ReactNode } from "react";
import { ArrowUp, History, Layers2, Sparkles } from "lucide-react";
import { describeApiError } from "@/lib/api/errors";
import type { InterfaceChat, InterfaceRole, ModuleInterfaceChoice } from "@/lib/api/max-module-projects";
import { compositionDefaults, type VisualDirection } from "@/lib/max-module-visual/interface-visual";
import { moduleInterfaceBriefLimit } from "@/lib/max-composer";
import { designActions, DesignAllowanceStatus, type Editor } from "./MaxDesignSuggestion";
import ui from "./max-interface-chat.module.css";

const legacyLabels = { atelier: "Бутик", journal: "Журнал", studio: "Сервис" };
const prompts = [
  { fresh: true, label: "Дизайн с нуля", brief: "Придумай с нуля авторский дизайн приложения для всех ролей. Стиль и композицию выбери самостоятельно." },
  { fresh: false, label: "Только этот экран", brief: "Переосмысли дизайн только этого экрана. Придумай своё оформление и расположение элементов." },
];

function choicePalette(direction?: VisualDirection | null) {
  const defaults = direction?.composition && compositionDefaults[direction.composition];
  const colors = (["paper", "surface", "ink", "accent"] as const).map(key => direction?.[key] ?? defaults?.[key]);
  return [...new Set(colors.filter((c): c is string => !!c))];
}
const fonts = { mono: "Моноширинный шрифт", condensed: "Узкий шрифт", serif: "Шрифт с засечками",
  sans: "Шрифт без засечек", rounded: "Скруглённый шрифт", display: "Акцидентный шрифт" };

// Saved proposals from the previous editor have no editorial copy.
export function describeChoice(choice: ModuleInterfaceChoice, role: InterfaceRole) {
  if (choice.explanation) return choice.explanation;
  const design = choice.design.roles[role];
  const d = design?.direction;
  const font = d?.heading_font ?? d?.font;
  const features = [d?.composition && legacyLabels[d.composition],
    design?.home_layout === "direct" && "прямой вход в раздел", font && fonts[font], d?.stroke && d.stroke >= 2 && "контрастные рамки",
    d?.uppercase && "заголовки прописными", design?.primary_art && "фигурная кнопка",
    design?.home_artwork && "иллюстрация на главной"].filter(Boolean);
  if (!features.length) return "Откройте разделы в телефоне и проверьте, как выглядит новый вариант.";
  const text = features.join(", ");
  return text[0].toUpperCase() + text.slice(1) + ".";
}

export function VisualResult({ check }: { check: NonNullable<ModuleInterfaceChoice["visual_check"]> }) {
  if (check.status === "unavailable") return <p className={ui.muted}>
    Визуальную проверку завершить не удалось. Проверьте исходный вариант в превью.
  </p>;
  const label = {
    kept: "Дизайнер посмотрел превью и сохранил вариант.",
    improved: "Дизайнер доработал вёрстку. Браузер повторно проверил результат.",
    original: "Визуальная доработка не прошла проверку. Оставили исходный вариант.",
  }[check.status];
  return <div className={ui.visualResult}>
    <strong>{label}</strong>
    {check.comment && <p>{check.comment}</p>}
    <span>Проверено экранов в превью {check.screens} из {check.total} · 320 и 390 px · Действия тестовые</span>
  </div>;
}

export function DesignAnswer({ choice, role, children }: {
  choice: ModuleInterfaceChoice; role: InterfaceRole; children?: ReactNode;
}) {
  const d = choice.design.roles[role]?.direction;
  const colors = choicePalette(d);
  return <div className={ui.answer}>
    {children}
    <p>{describeChoice(choice, role)}</p>
    {choice.visual_check && <VisualResult check={choice.visual_check} />}
    {colors.length > 1 && <div className={ui.colors} aria-label="Цвета варианта">
      {colors.map(c => <span key={c} title={c} style={{ backgroundColor: c }} />)}
    </div>}
  </div>;
}

export function DesignActivity({ editor }: { editor: Editor }) {
  const { previous, stage, statusUnknown, checkingStatus, pending, activity } = editor;
  const message = statusUnknown && !pending
    ? checkingStatus ? "Проверяем состояние запроса…" : "Не удалось подтвердить состояние запроса."
    : stage === "generating" && previous && !previous.delivered
      ? previous.ideas ? "Готовлю две идеи с разной композицией и графикой…" :
        previous.chat?.base ? "Уточняю оформление выбранного варианта…" : "Подбираю оформление под ваш запрос…"
      : activity;
  return <>
    {message && <div role="status" className={ui.activity}>
      {pending && <span className={ui.pulse} aria-hidden="true"><i /><i /><i /></span>}
      {message}
    </div>}
    {editor.error && !pending && <p role="alert">{describeApiError(editor.error)}</p>}
    {statusUnknown && !checkingStatus && !pending &&
      <button type="button" className={ui.link} onClick={() => void editor.refreshProgress()}>Проверить состояние запроса</button>}
  </>;
}

export function DesignComposer({ editor, busy, brief, change, ideasBrief, chat, open, onPreset }: {
  editor: Editor; busy: boolean; brief: string; change: (value: string) => void; ideasBrief?: string;
  chat: InterfaceChat; open: boolean; onPreset: (fresh: boolean) => void;
}) {
  const input = useRef<HTMLTextAreaElement>(null);
  const hint = useId();
  const { previous, allowance } = editor;
  const { pending, text, canSend, canAskIdeas, retrySame, retryIdeas, reopenLabel } =
    designActions(editor, brief, busy, ideasBrief, chat);
  const label = retrySame ? "Повторить запрос" : previous?.delivered && !previous.ideas && previous.brief === text
    ? "Предложить другой вариант" : "Предложить интерфейс";
  const data = allowance.isSuccess ? allowance.data : undefined;
  const send = () => { if (canSend) editor.submit(text, retrySame, undefined, chat); };
  return <div className={ui.composer}>
    {previous && reopenLabel && (!previous.delivered || !open) && <button className={ui.link}
      type="button" disabled={pending} onClick={() => editor.submit(previous.brief, true)}>
      <History aria-hidden="true" />{reopenLabel}
    </button>}
    {!text && !previous && !pending && ideasBrief && <div className={ui.prompts} role="group" aria-label="Заполнить пожелания к дизайну">
      {prompts.map(prompt => <button type="button" key={prompt.label} onClick={() => {
        onPreset(prompt.fresh);
        change(prompt.brief);
        input.current?.focus();
      }}>{prompt.label}</button>)}
    </div>}
    <div className={ui.input}>
      <textarea ref={input} aria-label={ideasBrief ? "Пожелания к дизайну" : "Что изменить"} rows={2}
        placeholder={chat.base ? "Что изменить в этом варианте?" : "Опишите стиль или правку…"}
        value={editor.pending && previous?.brief === text ? "" : brief} maxLength={moduleInterfaceBriefLimit} disabled={pending}
        onChange={event => change(event.target.value)} onKeyDown={event => {
          if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.nativeEvent.isComposing) {
            event.preventDefault();
            send();
          }
        }} />
      <div className={ui.tools}>
        {ideasBrief !== undefined && <button type="button" className={ui.ideas} aria-describedby={hint}
          disabled={!canAskIdeas} data-product-action="edit_design"
          onClick={() => editor.submit(ideasBrief, retryIdeas, true, chat)}>
          <Layers2 aria-hidden="true" />{retryIdeas && !pending ? "Повторить запрос идей" : "Предложить 2 идеи"}
        </button>}
        <button type="button" className={ui.send} title={label + " · Ctrl + Enter"} disabled={!canSend}
          data-product-action="edit_design" aria-describedby={hint} onClick={send}>
          <ArrowUp aria-hidden="true" /><span className="sr-only">{label}</span>
        </button>
      </div>
    </div>
    {data && (data.unlimited || data.remaining > 0) ? <p id={hint} className={ui.quota}>
      {data.unlimited ? "ИИ-правки без ограничений" : <>ИИ-правок доступно {data.remaining} из {data.limit} · 1 запрос = 1 правка</>}
      {data.reserved > 0 && <> · В обработке {data.reserved}</>}
    </p> : <DesignAllowanceStatus editor={editor} id={hint} supportsIdeas={!!ideasBrief} />}
    {allowance.isError && <button type="button" className={ui.link} disabled={allowance.isFetching}
      onClick={() => void allowance.refetch()}>Проверить остаток</button>}
  </div>;
}

export function DesignerMessage({ children }: { children: ReactNode }) {
  return <div className={ui.message}><Sparkles aria-hidden="true" /><div>{children}</div></div>;
}
