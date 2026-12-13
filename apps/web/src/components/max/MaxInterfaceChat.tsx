"use client";

import { useId, useRef, type ReactNode } from "react";
import { ArrowUp, History, Layers2, Sparkles } from "lucide-react";
import { describeApiError } from "@/lib/api/errors";
import type { InterfaceChat, InterfaceRole, ModuleInterfaceChoice } from "@/lib/api/max-module-projects";
import { compositionDefaults, type VisualDirection } from "@/lib/max-module-visual/interface-visual";
import { moduleInterfaceBriefLimit } from "@/lib/max-composer";
import { designActions, DesignAllowanceStatus, type Editor } from "./MaxDesignSuggestion";
import ui from "./max-interface-chat.module.css";

const directions = {
  atelier: { label: "Бутик", prompt: "Премиальный бутик. Крупные снимки, тонкие заголовки, спокойные цвета и один выразительный акцент." },
  journal: { label: "Журнал", prompt: "Журнальная вёрстка. Асимметричная сетка, выразительная типографика, чередование крупных и небольших карточек." },
  studio: { label: "Сервис", prompt: "Деловой сервис. Компактные списки, понятные статусы, удобные поля и заметное главное действие." },
} as const;
type Composition = keyof typeof directions;

function compositionBrief(key: Composition, start?: string) {
  const entry = start ? " Открывай клиенту сразу раздел «" + start + "»." : "";
  return "Переработай весь интерфейс для всех ролей. " + directions[key].prompt + entry +
    " Учитывай задачи каждого раздела. Сохрани данные и действия.";
}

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
  const features = [d?.composition && directions[d.composition].label,
    design?.home_layout === "direct" && "прямой вход в раздел", font && fonts[font], d?.stroke && d.stroke >= 2 && "контрастные рамки",
    d?.uppercase && "заголовки прописными", design?.primary_art && "фигурная кнопка",
    design?.home_artwork && "иллюстрация на главной"].filter(Boolean);
  if (!features.length) return "Откройте разделы в телефоне и проверьте, как выглядит новый вариант.";
  const text = features.join(", ");
  return text[0].toUpperCase() + text.slice(1) + ".";
}

export function DesignAnswer({ choice, role, children }: {
  choice: ModuleInterfaceChoice; role: InterfaceRole; children?: ReactNode;
}) {
  const d = choice.design.roles[role]?.direction;
  const colors = choicePalette(d);
  return <div className={ui.answer}>
    {children}
    <p>{describeChoice(choice, role)}</p>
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

export function DesignComposer({ editor, busy, brief, change, ideasBrief, chat, open, start }: {
  editor: Editor; busy: boolean; brief: string; change: (value: string) => void; ideasBrief?: string;
  chat: InterfaceChat; open: boolean; start?: string;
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
      {(Object.keys(directions) as Composition[]).map(key => <button type="button" key={key} onClick={() => {
        change(compositionBrief(key, key === "atelier" ? start : undefined));
        input.current?.focus();
      }}><span aria-hidden="true" className={ui.sample} style={{ background: compositionDefaults[key].accent ?? undefined }} />{directions[key].label}</button>)}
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
