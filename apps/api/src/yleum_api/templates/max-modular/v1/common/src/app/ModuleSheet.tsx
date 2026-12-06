import type { CSSProperties } from "react";
import { BellRing, Calculator, CalendarRange, ClipboardList, FileText, Inbox, Sparkles } from "lucide-react";
import styles from "./module-sheet.module.css";

// Figma Make, module sheets. The studio and the standalone package share this source.
const sheets = {
  catalog: { title: "Витрина", aside: "Поиск, карточки и наличие", tint: "#ecebdc", ink: "#414831",
    art: <><rect x="21" y="19" width="86" height="66" rx="9"/><path d="M21 35h86M51 35v50M78 35v50M29 64h14m16 0h12m15 0h12"/><circle cx="36" cy="51" r="5"/><circle cx="64" cy="51" r="5"/><circle cx="91" cy="51" r="5"/></> },
  cart: { title: "Состав заказа", aside: "Количество и итог", tint: "#f3e6dc", ink: "#724429",
    art: <><path d="M26 40h76l-8 45H34zM48 40v-9a16 16 0 0 1 32 0v9M54 61h20m-10-10v20"/><path d="M41 92h46"/></> },
  orders: { title: "Лента заказов", aside: "Статусы и предыдущие покупки", tint: "#eae5f5", ink: "#533c73",
    art: <><path d="M37 17h54v76l-9-6-9 6-9-6-9 6-9-6-9 6zM49 34h30M49 48h22M49 62h29M49 76h16"/></> },
  booking: { title: "Выбор времени", aside: "Дата, слот и подтверждение", tint: "#dcece6", ink: "#245944",
    art: <><rect x="28" y="23" width="72" height="65" rx="8"/><path d="M28 43h72M47 16v15m34-15v15M41 56h5m15 0h5m15 0h5M41 72h5m15 0h5m15 0h5"/><circle cx="64" cy="71" r="10"/></> },
  payments: { title: "К оплате", aside: "Сумма и подтверждение платежа", tint: "#e2ebfa", ink: "#254a76",
    art: <><rect x="23" y="30" width="82" height="51" rx="8"/><path d="M23 46h82M34 64h19m27 0h13"/><path d="M69 23l8-9m8 10 13-5"/></> },
  analytics: { title: "Показатели", aside: "Период, выручка и динамика", tint: "#f1ead7", ink: "#604822",
    art: <><path d="M25 23v64h79M41 77V63h12v14m11 0V47h12v30m11 0V32h12v45M40 50l22-16 16 2 20-17"/></> },
  assistant: { title: "Диалог", aside: "Вопросы по каталогу и заказам", tint: "#f4e2eb", ink: "#733955",
    art: <><path d="M31 23h66a9 9 0 0 1 9 9v35a9 9 0 0 1-9 9H61L43 90V76H31a9 9 0 0 1-9-9V32a9 9 0 0 1 9-9zM64 33l5 12 12 5-12 5-5 12-5-12-12-5 12-5z"/></> },
};

const addonSheet = { title: "Дополнительный модуль", aside: "", tint: "#e5eee9", ink: "#245944", art: sheets.orders.art };
const addonTiles = {
  forms: { icon: ClipboardList, tint: "#e1ebff", ink: "#245496" },
  calculator: { icon: Calculator, tint: "#dfeee7", ink: "#26604a" },
  requests: { icon: Inbox, tint: "#eee8dd", ink: "#675640" },
  documents: { icon: FileText, tint: "#f2e7fa", ink: "#75459a" },
  resources: { icon: CalendarRange, tint: "#deeff5", ink: "#286479" },
  ai_tasks: { icon: Sparkles, tint: "#eee8ff", ink: "#614b9b" },
  reminders: { icon: BellRing, tint: "#f8e7e6", ink: "#964b4a" },
};

function moduleSheet(id: string) {
  return Object.hasOwn(sheets, id) ? sheets[id as keyof typeof sheets] : addonSheet;
}

export function SheetIcon({ id }: { id: string }) {
  return (<svg viewBox="0 0 128 106" aria-hidden="true" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinejoin="round" strokeLinecap="round">{moduleSheet(id).art}</svg>);
}

export function SheetTile({ id }: { id: string }) {
  const sheet = Object.hasOwn(addonTiles, id) ? addonTiles[id as keyof typeof addonTiles] : moduleSheet(id);
  return <span className={styles.tile} style={{ color: sheet.ink, background: sheet.tint }}>
    {"icon" in sheet ? <sheet.icon aria-hidden="true" strokeWidth={1.6} /> : <SheetIcon id={id} />}
  </span>;
}

export function ModuleSheet({ id, project, title, description, label, preview = false }: {
  id: string; project: string; title?: string | null; description?: string | null; label?: string; preview?: boolean;
}) {
  const sheet = moduleSheet(id);
  const heading = title || (sheet === addonSheet ? label || sheet.title : sheet.title);
  const aside = description || sheet.aside;
  const Heading = preview ? "h4" : "h1";
  return <header className={styles.banner} style={{
    "--sheet-ink": sheet.ink, "--sheet-tint": sheet.tint,
  } as CSSProperties}>
    <div><span>{project}</span><Heading>{heading}</Heading>
      {aside && <p>{aside}</p>}</div>
    <SheetIcon id={id} />
  </header>;
}

function Coffee() {
  return <svg viewBox="0 0 140 110" className={styles.product} aria-hidden="true"><ellipse cx="72" cy="94" rx="37" ry="7" fill="#000" opacity=".07"/><path d="M48 31h48l-7 59H56Z" fill="#dabc98"/><path d="M46 28h52v9H46Z" fill="#34332c"/><path d="M52 22h40l4 7H48Z" fill="#49463c"/><path d="m51 51 42 1-3 26-36-1Z" fill="#f4eee2"/><circle cx="72" cy="64" r="8" fill="#4e5943"/><path d="M71 59c-5 5 6 5 1 10" fill="none" stroke="#eee7d9" strokeWidth="1.5"/></svg>;
}
export function ProductArt({ preset }: { preset?: string }) {
  const template = preset === "beauty" ? 2 : preset === "cafe" ? 0 : 1;
  if (!template) return <Coffee/>;
  return <svg viewBox="0 0 140 110" className={styles.product} aria-hidden="true">
    <ellipse cx="70" cy="92" rx="36" ry="6" fill={template === 1 ? "#254975" : "#783e62"} opacity=".12"/>
    {template === 1 ? <><path d="m54 26-23 13 10 21 12-5v33h34V55l12 5 10-21-23-13c-5 13-27 13-32 0Z" fill="#7499c8" stroke="#254975" strokeWidth="2"/><path d="M57 32c5 12 21 12 26 0M56 83h28" fill="none" stroke="#e0ebfa" strokeWidth="2"/></> : <><rect x="56" y="46" width="28" height="42" rx="8" fill="#a9628a"/><rect x="63" y="28" width="14" height="20" rx="3" fill="#783e62"/><path d="M69 28v-7h16M59 62h22M95 35v16m-8-8h16M45 56v14m-7-7h14" fill="none" stroke="#783e62" strokeWidth="2" strokeLinecap="round"/></>}
  </svg>;
}

export function OrderBreakdown({ counts }: { counts: [number, number, number] }) {
  const peak = Math.max(1, ...counts);
  return <section className={styles.breakdown} aria-label="Заказы по статусу">
    <strong>Заказы по статусу</strong>
    {["Приняты", "К выдаче", "Выданы"].map((label, i) =>
      <div key={label}><span>{label}</span>
        <span aria-hidden="true"><i style={{ width: (counts[i] / peak * 100) + "%" }} /></span>
        <strong>{counts[i].toLocaleString("ru-RU")}</strong>
      </div>)}
  </section>;
}
