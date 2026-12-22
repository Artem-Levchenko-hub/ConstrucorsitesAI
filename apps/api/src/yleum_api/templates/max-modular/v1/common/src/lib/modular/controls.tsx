"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";

import { Check, Minus, Plus, X } from "lucide-react";
import { matchesSection } from "./section-search";
import ui from "./controls.module.css";

type Option = readonly [string, string];

export function Choices({ label, name, options, initial, required = false, onPick }: {
  label: string; name: string; options: readonly Option[]; initial?: string; required?: boolean; onPick?: (value: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState(initial);
  const term = filter.trim().toLowerCase();
  const matches = options.some(([, title]) => title.toLowerCase().includes(term));
  const visible = options.filter(([key, title]) => key === selected || title.toLowerCase().includes(term));
  return <fieldset className={ui.choices}>
    <legend>{label}</legend>
    {options.length > 6 && <input type="search" aria-label={"Поиск · " + label} placeholder="Найти в списке"
      ref={node => { if (node) node.setCustomValidity(required && !selected ? "Выберите вариант из списка" : ""); }}
      value={filter} onKeyDown={event => { if (event.key === "Enter") event.preventDefault(); }} onChange={event => setFilter(event.target.value)} />}
    {!matches && <p role="status">Совпадений нет. Измените поиск.</p>}
    <div className={options.length > 6 ? ui.long : ui.options}>
      {visible.map(([key, title]) =>
        <label key={key}><input type="radio" name={name} value={key} checked={selected === key}
          required={required} onChange={() => { setSelected(key); onPick?.(key); }} />
          <span><Check size={16} aria-hidden="true" />{title}</span></label>)}
    </div>
  </fieldset>;
}

export function CountField({ name, label, max, initial, optional = false }: {
  name: string; label: string; max: number; initial?: number; optional?: boolean;
}) {
  const id = useId();
  const [count, setCount] = useState(initial ? String(initial) : "");
  const n = Number(count);
  return <div className={ui.count}>
    <label htmlFor={id}>{label}</label>
    <div>
      <button type="button" aria-label={label + " · меньше"} disabled={n <= (optional ? 0 : 1)}
        onClick={() => setCount(n <= 1 ? "" : String(n - 1))}><Minus size={17} aria-hidden="true" /></button>
      <input id={id} name={name} type="number" min={1} max={max} inputMode="numeric" required={!optional}
        value={count} placeholder="—" onChange={event => setCount(event.target.value)} />
      <button type="button" aria-label={label + " · больше"} disabled={n >= max}
        onClick={() => setCount(String(Math.max(1, n + 1)))}><Plus size={17} aria-hidden="true" /></button>
    </div>
  </div>;
}

export function Editor({ label, title, children, primary = false, initial = false, id, icon, onClose }: {
  label: string; title?: string; children: ReactNode; primary?: boolean; initial?: boolean; id?: string; icon?: ReactNode; onClose?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useEffect(() => {
    if (initial && !ref.current?.open) ref.current?.showModal();
  }, [initial]);
  return <div id={id} className={ui.editor}>
    <button type="button" className={primary ? ui.create : ui.edit} aria-haspopup="dialog"
      onClick={() => ref.current?.showModal()}>
      {primary && <Plus size={18} aria-hidden="true" />}{icon}{label}
    </button>
    <dialog onClose={onClose} onClick={event => {
      if ((event.target as Element).closest("a[href]")) ref.current?.close();
      if (event.target !== event.currentTarget) return;
      const box = event.currentTarget.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) ref.current?.close();
    }} ref={ref} aria-labelledby={heading} className={ui.panel}
      onSubmitCapture={event => {
        // Forms with inline results must stay visible after their server action.
        if (!(event.target instanceof HTMLFormElement && event.target.hasAttribute("data-inline-result"))) {
          ref.current?.close();
        }
      }}>
      <header><h3 id={heading}>{title ?? label}</h3>
        <button type="button" aria-label="Закрыть" onClick={() => ref.current?.close()}><X size={21} aria-hidden="true" /></button>
      </header>
      {children}
    </dialog>
  </div>;
}

export function MoreSections({ items, icon }: {
  items: { id: string; label: string; pinned: boolean; link: ReactNode }[]; icon: ReactNode;
}) {
  const [query, setQuery] = useState("");
  const matches = items.filter(item => query.trim()
    ? matchesSection(item.id, item.label, query)
    : !item.pinned);
  return <Editor label="Ещё" title="Разделы приложения" icon={icon} onClose={() => setQuery("")}>
    <input className={ui.sectionSearch} type="search" aria-label="Найти раздел"
      placeholder="Поиск по всем разделам" value={query} onChange={event => setQuery(event.target.value)} />
    <div>{matches.map(item => <div key={item.id}>{item.link}</div>)}</div>
    {!matches.length && <p role="status">Такого раздела нет. Попробуйте другое название.</p>}
  </Editor>;
}

export function LocalTime({ iso }: { iso: string }) {
  // Render the same UTC fallback on the server and during hydration.
  const [zone, setZone] = useState("UTC");
  useEffect(() => setZone(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"), []);
  const stamp = new Intl.DateTimeFormat("ru-RU", {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
    timeZone: zone, timeZoneName: "shortOffset",
  }).format(new Date(iso));
  return <time dateTime={iso}>{stamp}</time>;
}

export function MemberProfile({ id, role, desktop, canPair, children }: {
  id: string; role: string; desktop?: boolean; canPair?: boolean; children?: ReactNode;
}) {
  useEffect(() => {
    if (desktop && window.parent !== window) {
      // Only readiness, no identity, URL or application data.
      window.parent.postMessage({ type: "yleum:admin-ready" }, "*");
    }
  }, [desktop]);
  const [notice, setNotice] = useState("");
  const [showId, setShowId] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(id);
      setNotice("Номер скопирован");
    } catch {
      setNotice("Выделите номер и скопируйте его вручную.");
    }
  }
  return <Editor label="Мой профиль"><div className={ui.profile}>
    <p>Ваша роль · {role}</p>
    {canPair && !desktop && <form method="post" action="/api/omnia/desktop/code">
      <strong>Вход с компьютера</strong>
      <p>Временный доступ в Yleum с вашими правами. Никому не сообщайте код.</p>
      <button type="submit">Получить код для компьютера</button>
    </form>}
    {children}
    <button type="button" className={ui.identityToggle} aria-expanded={showId} onClick={() => setShowId(!showId)}>
      {showId ? "Скрыть MAX ID" : "Показать MAX ID для сверки с администратором"}
    </button>
    {showId && <>
      <label>Ваш MAX ID<input readOnly value={id} onFocus={event => event.currentTarget.select()} /></label>
      <button type="button" onClick={copy}>Скопировать номер</button>
      {notice && <p role="status">{notice}</p>}
    </>}
  </div></Editor>;
}
