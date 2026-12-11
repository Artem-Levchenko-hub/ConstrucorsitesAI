import { BellRing, Calculator, CalendarRange, ClipboardList, FileText, Inbox, Sparkles } from "lucide-react";
import styles from "./module-sheet.module.css";

// Figma Make, module sheets. The studio and the standalone package share this source.
const sheets = {
  catalog: { title: "Витрина", tint: "#ecebdc", ink: "#414831",
    art: <><rect x="21" y="19" width="86" height="66" rx="9"/><path d="M21 35h86M51 35v50M78 35v50M29 64h14m16 0h12m15 0h12"/><circle cx="36" cy="51" r="5"/><circle cx="64" cy="51" r="5"/><circle cx="91" cy="51" r="5"/></> },
  cart: { title: "Состав заказа", tint: "#f3e6dc", ink: "#724429",
    art: <><path d="M26 40h76l-8 45H34zM48 40v-9a16 16 0 0 1 32 0v9M54 61h20m-10-10v20"/><path d="M41 92h46"/></> },
  orders: { title: "Лента заказов", tint: "#eae5f5", ink: "#533c73",
    art: <><path d="M37 17h54v76l-9-6-9 6-9-6-9 6-9-6-9 6zM49 34h30M49 48h22M49 62h29M49 76h16"/></> },
  booking: { title: "Выбор времени", tint: "#dcece6", ink: "#245944",
    art: <><rect x="28" y="23" width="72" height="65" rx="8"/><path d="M28 43h72M47 16v15m34-15v15M41 56h5m15 0h5m15 0h5M41 72h5m15 0h5m15 0h5"/><circle cx="64" cy="71" r="10"/></> },
  payments: { title: "К оплате", tint: "#e2ebfa", ink: "#254a76",
    art: <><rect x="23" y="30" width="82" height="51" rx="8"/><path d="M23 46h82M34 64h19m27 0h13"/><path d="M69 23l8-9m8 10 13-5"/></> },
  analytics: { title: "Показатели", tint: "#f1ead7", ink: "#604822",
    art: <><path d="M25 23v64h79M41 77V63h12v14m11 0V47h12v30m11 0V32h12v45M40 50l22-16 16 2 20-17"/></> },
  assistant: { title: "Диалог", tint: "#f4e2eb", ink: "#733955",
    art: <><path d="M31 23h66a9 9 0 0 1 9 9v35a9 9 0 0 1-9 9H61L43 90V76H31a9 9 0 0 1-9-9V32a9 9 0 0 1 9-9zM64 33l5 12 12 5-12 5-5 12-5-12-12-5 12-5z"/></> },
};

const addonSheet = { title: "Дополнительный модуль", tint: "#e5eee9", ink: "#245944", art: sheets.orders.art };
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
  return <span className={styles.tile} style={{
    color: `var(--sheet-art-color, ${sheet.ink})`, background: `var(--sheet-art-background, ${sheet.tint})`,
  }}>
    {"icon" in sheet ? <sheet.icon aria-hidden="true" strokeWidth={1.6} /> : <SheetIcon id={id} />}
  </span>;
}

export function ModuleSheet({ id, title, description, label, preview = false }: {
  id: string; title?: string | null; description?: string | null; label?: string; preview?: boolean;
}) {
  const Heading = preview ? "h4" : "h1";
  return <header className={styles.banner}>
    <SheetTile id={id} />
    <div><Heading>{title || label || moduleSheet(id).title}</Heading>
      {description && <p>{description}</p>}</div>
  </header>;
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
