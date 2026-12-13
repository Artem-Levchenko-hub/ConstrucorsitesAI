"use client";

import { useState, type ReactNode } from "react";
import {
  BarChart3, BellRing, Calculator, ClipboardList, Coffee, CreditCard, FileText, Inbox, KeyRound,
  MessageCircle, Minus, PackageCheck, Plus, Scissors, ShoppingCart, Sparkles, type LucideIcon,
} from "lucide-react";
import type { ModuleId } from "@/lib/max-composer";
import styles from "./module-example-scene.module.css";

const mugPrice = 1490;
const carpetRate = 810;
const hallRate = 2500;
const bookingTimes = ["14:00", "16:30"];
const stainOptions = ["Да", "Нет"];
const hallDays = ["1 день", "2 дня"];
const amount = new Intl.NumberFormat("ru-RU");
const rubles = (value: number) => `${amount.format(value)} ₽`;

type Miniature = { icon: LucideIcon; tone: string; name: string; detail: string };
const miniatures = {
  catalog: { icon: Coffee, tone: "lilac", name: "Термокружка", detail: rubles(mugPrice) },
  cart: { icon: ShoppingCart, tone: "blue", name: "Термокружка", detail: rubles(mugPrice * 2) },
  orders: { icon: PackageCheck, tone: "green", name: "Заказ №104", detail: "К выдаче" },
  booking: { icon: Scissors, tone: "rose", name: "Стрижка", detail: "14:00" },
  payments: { icon: CreditCard, tone: "green", name: "Оплата", detail: rubles(mugPrice * 2) },
  analytics: { icon: BarChart3, tone: "blue", name: "12 заказов", detail: rubles(mugPrice * 12) },
  assistant: { icon: MessageCircle, tone: "blue", name: "Самовывоз", detail: "До 19:00" },
  forms: { icon: ClipboardList, tone: "lilac", name: "Есть пятна?", detail: "Да / Нет" },
  calculator: { icon: Calculator, tone: "green", name: "Ковёр · 2 м²", detail: rubles(carpetRate * 2) },
  requests: { icon: Inbox, tone: "blue", name: "Заявка №24", detail: "Новая" },
  documents: { icon: FileText, tone: "slate", name: "Смета PDF", detail: rubles(carpetRate * 2) },
  resources: { icon: KeyRound, tone: "lilac", name: "Аренда зала", detail: "1–2 дня" },
  ai_tasks: { icon: Sparkles, tone: "slate", name: "Ковёр · 2 м²", detail: "Материал?" },
  reminders: { icon: BellRing, tone: "rose", name: "MAX · Стрижка", detail: "Завтра 14:00" },
} satisfies Record<ModuleId, Miniature>;

const miniatureChoices: Partial<Record<ModuleId, readonly string[]>> = {
  booking: bookingTimes, forms: stainOptions, resources: hallDays,
};

function MiniatureScene({ id }: { id: ModuleId }) {
  const { icon: Icon, tone, name, detail } = miniatures[id];
  const choices = miniatureChoices[id];
  return <span className={styles.miniature} data-module-example={id} data-tone={tone} aria-hidden="true">
    {id === "cart" ? <span className={styles.miniCopy}>
      <span>{name}</span>
      <span className={styles.miniRow}><span className={styles.miniStepper}>− 2 +</span><strong>{detail}</strong></span>
    </span> : choices ? <span className={styles.miniCopy}>
      <span>{name}</span>
      <span className={styles.miniRow}>{choices.map(value => <span className={styles.miniPill} key={value}>{value}</span>)}</span>
    </span> : <>
      {id === "analytics" ? <span className={styles.miniChart}>
        {[28, 52, 45, 75, 94].map(height => <span key={height} style={{ blockSize: `${height}%` }} />)}
      </span> : <span className={styles.miniIcon}><Icon /></span>}
      <span className={styles.miniCopy}><span>{name}</span><strong>{detail}</strong></span>
    </>}
  </span>;
}

function Scene({ id, title, detail, children }: { id: ModuleId; title: string; detail: string; children: ReactNode }) {
  const { icon: Icon, tone } = miniatures[id];
  return <div className={styles.scene} data-module-example={id} data-tone={tone}>
    <div className={styles.subject}>
      <span className={styles.icon}><Icon aria-hidden="true" /></span>
      <div><strong>{title}</strong><span>{detail}</span></div>
    </div>
    {children}
  </div>;
}

function Action({ children, onClick, disabled, expanded }: {
  children: ReactNode; onClick: () => void; disabled?: boolean; expanded?: boolean;
}) {
  return <button type="button" className={styles.action} onClick={onClick} disabled={disabled} aria-expanded={expanded}>
    {children}
  </button>;
}

function Choices({ label, values, selected, choose }: {
  label: string; values: readonly string[]; selected: number | null; choose: (value: number) => void;
}) {
  return <div className={styles.choices} role="group" aria-label={label}>
    {values.map((value, index) => <button key={value} type="button" aria-pressed={selected === index}
      onClick={() => choose(index)}>{value}</button>)}
  </div>;
}

function Result({ children, active = true }: { children: ReactNode; active?: boolean }) {
  return <div className={styles.result} role="status" data-active={active}>{children}</div>;
}

function CatalogExample() {
  const [open, setOpen] = useState(false);
  const [color, setColor] = useState(0);
  return <Scene id="catalog" title="Термокружка" detail={`450 мл · ${rubles(mugPrice)}`}>
    <Action onClick={() => setOpen(!open)} expanded={open}>{open ? "Скрыть варианты" : "Показать варианты"}</Action>
    {open && <>
      <Choices label="Цвет термокружки" values={["Графит", "Песочный"]} selected={color} choose={setColor} />
      <Result>{color === 0 ? "Графит · в наличии 8 шт." : "Песочный · в наличии 3 шт."}</Result>
    </>}
  </Scene>;
}

function CartExample() {
  const [quantity, setQuantity] = useState(1);
  return <Scene id="cart" title="Термокружка" detail={`${rubles(mugPrice)} за штуку`}>
    <div className={styles.counter} role="group" aria-label="Количество кружек">
      <button type="button" aria-label="Убрать одну" disabled={quantity === 1} onClick={() => setQuantity(value => value - 1)}>
        <Minus aria-hidden="true" />
      </button>
      <span>{quantity} шт.</span>
      <button type="button" aria-label="Добавить ещё одну" disabled={quantity === 9} onClick={() => setQuantity(value => value + 1)}>
        <Plus aria-hidden="true" />
      </button>
    </div>
    <Result>Итого {rubles(quantity * mugPrice)}</Result>
  </Scene>;
}

function BookingExample() {
  const [selected, setSelected] = useState<number | null>(null);
  return <Scene id="booking" title="Стрижка" detail="Пятница · 45 минут">
    <Choices label="Свободное время" values={bookingTimes} selected={selected} choose={setSelected} />
    <Result active={selected !== null}>{selected === null ? "Выберите время записи" : `Запись на пятницу в ${bookingTimes[selected]}`}</Result>
  </Scene>;
}

function AnalyticsExample() {
  const [period, setPeriod] = useState(0);
  const orders = period === 0 ? 12 : 48;
  const bars = period === 0 ? [28, 53, 46, 70, 94] : [38, 46, 69, 55, 90, 71, 100];
  return <Scene id="analytics" title="Продажи термокружек" detail="Выручка и заказы">
    <Choices label="Период" values={["Сегодня", "Неделя"]} selected={period} choose={setPeriod} />
    <div className={styles.chart} aria-hidden="true">
      {bars.map((height, index) => <span key={index} style={{ blockSize: `${height}%` }} />)}
    </div>
    <Result>{rubles(orders * mugPrice)} · {orders} заказов</Result>
  </Scene>;
}

function FormsExample() {
  const [stain, setStain] = useState<number | null>(null);
  const [location, setLocation] = useState("Край ковра");
  const [saved, setSaved] = useState(false);
  return <Scene id="forms" title="Чистка ковра" detail="Есть пятна?">
    <Choices label="Есть пятна?" values={stainOptions} selected={stain} choose={value => { setStain(value); setSaved(false); }} />
    {stain === 0 && <label className={styles.field}>Где пятно?
      <select value={location} onChange={event => { setLocation(event.target.value); setSaved(false); }}>
        <option>Край ковра</option><option>Центр ковра</option>
      </select>
    </label>}
    <Action onClick={() => setSaved(true)} disabled={stain === null || saved}>Сохранить ответ</Action>
    <Result active={saved}>{saved ? `Ответ сохранён · ${stain === 0 ? location : "Без пятен"}`
      : stain === null ? "Выберите ответ" : "Ответ ещё не сохранён"}</Result>
  </Scene>;
}

function CalculatorExample() {
  const [area, setArea] = useState(2);
  return <Scene id="calculator" title="Чистка ковра" detail={`${rubles(carpetRate)} за м²`}>
    <div className={styles.inline}><strong>{area} м²</strong>
      <Action onClick={() => setArea(value => value + 1)} disabled={area === 8}>+1 м²</Action>
    </div>
    <Result>Итого {rubles(area * carpetRate)}</Result>
  </Scene>;
}

function DocumentsExample() {
  const [open, setOpen] = useState(false);
  return <Scene id="documents" title="Смета №24" detail="Чистка ковра · PDF">
    <Action onClick={() => setOpen(!open)} expanded={open}>{open ? "Скрыть образец" : "Открыть образец"}</Action>
    {open && <div className={styles.paper} role="status">
      <strong>Смета на чистку ковра</strong>
      <span>2 м² × {rubles(carpetRate)}</span>
      <strong>Итого {rubles(carpetRate * 2)}</strong>
    </div>}
  </Scene>;
}

function ResourcesExample() {
  const [days, setDays] = useState(1);
  return <Scene id="resources" title="Зал для занятий" detail={`С 23 сентября · ${rubles(hallRate)} в день`}>
    <Choices label="Длительность аренды" values={hallDays} selected={days - 1} choose={value => setDays(value + 1)} />
    <Result>{days === 1 ? "23 сентября зал свободен" : "23–24 сентября зал свободен оба дня"} · {rubles(days * hallRate)}</Result>
  </Scene>;
}

type ToggleId = "orders" | "payments" | "assistant" | "requests" | "ai_tasks" | "reminders";
const toggles = {
  orders: { title: "Заказ №104", detail: "Термокружка · 2 шт.", action: "Отметить выданным",
    before: "К выдаче", after: "Выдан · покупатель забрал заказ" },
  payments: { title: "Оплата заказа №104", detail: `Картой · ${rubles(mugPrice * 2)}`, action: "Подтвердить в примере",
    before: "Ожидается оплата", after: `Оплата подтверждена · ${rubles(mugPrice * 2)}` },
  assistant: { title: "Чат с магазином", detail: "Самовывоз термокружки", action: "Когда можно забрать?",
    before: "Вопрос о времени самовывоза", after: "Заказ можно забрать сегодня до 19:00." },
  requests: { title: "Заявка №24", detail: "Чистка ковра · 2 м²", action: "Взять в работу",
    before: "Новая заявка", after: "В работе · мастер увидит заявку" },
  ai_tasks: { title: "Анкета на чистку ковра", detail: "2 м² · есть пятна", action: "Показать вывод",
    before: "Вывод по ответам анкеты", after: "Уточните материал ковра и вид пятна перед согласованием цены." },
  reminders: { title: "Напоминание в MAX", detail: "За сутки до стрижки", action: "Показать напоминание",
    before: "Запись на завтра в 14:00", after: "Завтра стрижка в 14:00." },
} satisfies Record<ToggleId, { title: string; detail: string; action: string; before: string; after: string }>;

function ToggleExample({ id }: { id: ToggleId }) {
  const [done, setDone] = useState(false);
  const example = toggles[id];
  return <Scene id={id} title={example.title} detail={example.detail}>
    <Action onClick={() => setDone(true)} disabled={done}>{example.action}</Action>
    <Result active={done}>{done ? example.after : example.before}</Result>
  </Scene>;
}

function InteractiveScene({ id }: { id: ModuleId }) {
  switch (id) {
    case "catalog": return <CatalogExample />;
    case "cart": return <CartExample />;
    case "booking": return <BookingExample />;
    case "analytics": return <AnalyticsExample />;
    case "forms": return <FormsExample />;
    case "calculator": return <CalculatorExample />;
    case "documents": return <DocumentsExample />;
    case "resources": return <ResourcesExample />;
    default: return <ToggleExample id={id} />;
  }
}

export function ModuleExampleScene({ id, compact = false }: { id: ModuleId; compact?: boolean }) {
  return compact ? <MiniatureScene id={id} /> : <InteractiveScene key={id} id={id} />;
}
