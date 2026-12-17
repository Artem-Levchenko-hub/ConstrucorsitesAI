"use client";

import { useRef, useState } from "react";
import { ReactFrontend, type Frontend } from "./react-frontend";
import { matchesSection } from "./section-search";

type Entry = { id: string; label: string; href: string };

// The model controls the bar. Only the host supplies routes and the complete section list.
export function FrontendDock({ source, active, entries, home }: {
  source: Frontend; active: string; entries: Entry[]; home: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [query, setQuery] = useState("");
  const targets = new Map(entries.map(entry => [entry.id, entry.href]));
  const matches = entries.filter(entry => matchesSection(entry.id, entry.label, query));
  return <>
    <ReactFrontend source={source} blocks={{}} active={source.compiled.links.includes(active) ? active : "more"}
      destination={id => id === "home" ? home : id === "more" ? () => dialog.current?.showModal() : targets.get(id)} />
    <dialog ref={dialog} aria-label="Все разделы" onClose={() => setQuery("")}
      style={{ border: 0, borderRadius: 18, width: "min(90vw, 420px)", maxHeight: "80dvh", padding: 18,
        color: "inherit", background: "var(--direction-paper, var(--paper))" }}>
      <form method="dialog" style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
        <strong>Все разделы</strong><button type="submit" style={{ minHeight: 44 }}>Закрыть</button>
      </form>
      <input type="search" aria-label="Найти раздел" placeholder="Поиск по всем разделам" value={query}
        style={{ width: "100%", minHeight: 44 }} onChange={event => setQuery(event.target.value)} />
      {matches.map(entry => <a key={entry.id} href={entry.href} onClick={() => dialog.current?.close()}
        style={{ display: "flex", alignItems: "center", minHeight: 46 }}>{entry.label}</a>)}
      {!matches.length && <p role="status">Такого раздела нет. Попробуйте другое название.</p>}
    </dialog>
  </>;
}
