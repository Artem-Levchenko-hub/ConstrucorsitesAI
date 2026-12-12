import { useState } from "react";
import type { ComposerRole, ModuleId } from "@/lib/max-composer";
import { formPages, type VisualFormStep } from "@/lib/max-module-visual/interface-visual";
import visual from "@/lib/max-module-visual/interface-visual.module.css";
import styles from "./max-module-composer.module.css";

type Rental = { start: string; end: string; total: number; cancelled?: boolean };

function Confirm({ label, confirm, onConfirm }: { label: string; confirm: string; onConfirm: () => void }) {
  const [open, setOpen] = useState(false);
  if (!open) return <button type="button" onClick={() => setOpen(true)}>{label}</button>;
  return <div role="group" aria-label={label}>
    <p>Изменение увидят все участники. Вернуть прежний статус не получится.</p>
    <button type="button" onClick={() => setOpen(false)}>Оставить как есть</button>
    <button type="button" onClick={onConfirm}>{confirm}</button>
  </div>;
}

function localDay(offset: number) {
  const date = new Date();
  return new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate() + offset)).toISOString().slice(0, 10);
}

function RentalPreview({ role, demo: d }: { role: ComposerRole; demo: ReturnType<typeof useAddonDemo> }) {
  const [start, setStart] = useState(() => localDay(1));
  const [end, setEnd] = useState(() => localDay(2));
  const days = (Date.parse(end) - Date.parse(start)) / 86400000;
  const valid = start >= localDay(0) && days > 0;
  const overlaps = (item: Rental) => !item.cancelled && item.start < end && item.end > start;
  const busy = d.reserved.some(overlaps);
  const admin = role === "admin";
  if (role === "staff") return <p>Личные брони сотрудника появятся здесь. Все брони доступны администратору.</p>;
  return <>
    <strong>Зал для встречи</strong>
    {admin ? <label>Цена за сутки, ₽<input type="number" min={0} value={d.daily || ""}
      onChange={event => d.setDaily(Math.min(1000000, Math.max(0, Math.floor(Number(event.target.value)))))} /></label> : <>
      <label>Начало<input type="date" min={localDay(0)} value={start} onChange={event => setStart(event.target.value)} /></label>
      <label>Возврат<input type="date" min={start} value={end} onChange={event => setEnd(event.target.value)} /></label>
      <p role="status" data-visual-price={valid && !busy ? "" : undefined}>{!valid ? "Возврат должен быть позже начала." : busy ? "Зал занят. Выберите другие даты."
        : `${days} сут. × ${d.daily} ₽ = ${days * d.daily} ₽`}</p>
      <button type="button" className={styles.previewPrimary} data-visual-primary="" disabled={!valid || busy}
        onClick={() => d.setReserved(rows => rows.some(overlaps)
          ? rows : [...rows, { start, end, total: days * d.daily }])}>Забронировать</button>
    </>}
    <strong>{admin ? "Все брони" : "Мои брони"}</strong>
    {!d.reserved.length && <p>Броней пока нет.</p>}
    {d.reserved.map((item, index) => <article key={index} data-visual-card="">
      <strong>{item.start.split("-").reverse().join(".")} — {item.end.split("-").reverse().join(".")}</strong>
      <p><span data-visual-status="">{item.cancelled ? "Бронь отменена" : "Подтверждена"}</span>
        {" · "}<span data-visual-price="">{item.total} ₽</span></p>
      {!item.cancelled && item.start >= localDay(0) && <Confirm label="Отменить бронь" confirm="Да, отменить"
        onConfirm={() => d.setReserved(rows => rows.map(row => row === item ? { ...row, cancelled: true } : row))} />}
    </article>)}
  </>;
}

type Response = { id: number; answer: string; total?: number; status: "Черновик" | "Новая" | "В работе" | "Выполнена" | "Отменена" };

export function useAddonDemo() {
  const [answer, setAnswer] = useState("");
  const [units, setUnits] = useState(1);
  const [rate, setRate] = useState(500);
  const [entries, setEntries] = useState<Response[]>([]);
  const [reserved, setReserved] = useState<Rental[]>([]);
  const [daily, setDaily] = useState(1500);
  const [enabled, setEnabled] = useState(false);
  const [lead, setLead] = useState(60);
  const [subscribed, setSubscribed] = useState(false);
  const [example, setExample] = useState("");
  return { answer, setAnswer, units, setUnits, rate, setRate, entries, setEntries,
    reserved, setReserved, daily, setDaily, enabled, setEnabled, lead, setLead, subscribed, setSubscribed, example, setExample };
}

const previewQuestions = [
  { id: "description", label: "Что вам нужно?" },
  { id: "details", label: "Детали задачи" },
  { id: "timing", label: "Удобное время" },
  { id: "contact", label: "Как с вами связаться?" },
];

function DesignedFormExample({ steps, action, onSave }: {
  steps: VisualFormStep[]; action: string; onSave: (answer: string) => void;
}) {
  const [index, setIndex] = useState(0);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const groups = formPages(previewQuestions, previewQuestions, steps);
  const step = Math.min(index, groups.length - 1);
  const group = groups[step];
  const last = step === groups.length - 1;
  return <>
    <header className={visual.formStep} data-visual-card="">
      {groups.length > 1 && <small>Шаг {step + 1} из {groups.length}</small>}
      <h4>{group.title}</h4>{group.description && <p>{group.description}</p>}
    </header>
    {group.fields.map(field => <label key={field.id}>{field.label}
      <textarea value={answers[field.id] ?? ""} onChange={event => {
        const value = event.target.value;
        setAnswers(current => ({ ...current, [field.id]: value }));
      }} />
    </label>)}
    {step > 0 && <button type="button" onClick={() => setIndex(step - 1)}>Назад</button>}
    <button type="button" className={styles.previewPrimary} data-visual-primary=""
      disabled={group.fields.some(field => !answers[field.id]?.trim())}
      onClick={() => {
        if (!last) { setIndex(step + 1); return; }
        onSave(previewQuestions.map(field => answers[field.id]?.trim()).filter(Boolean).join(" · "));
        setAnswers({});
        setIndex(0);
      }}>{last ? action : "Дальше"}</button>
  </>;
}

export function AddonPreview({ id, role, demo: d, has, navigate, formSteps }: {
  id: ModuleId; role: ComposerRole; demo: ReturnType<typeof useAddonDemo>;
  has: (id: ModuleId) => boolean; navigate: (id: ModuleId) => void;
  formSteps?: VisualFormStep[] | null;
}) {
  const customer = role === "customer";
  const admin = role === "admin";
  const latest = d.entries.at(-1);
  const requests = d.entries.filter(row => customer || row.status !== "Черновик");
  const [consultation, setConsultation] = useState(1);
  const units = customer ? d.units : consultation;
  const setUnits = customer ? d.setUnits : setConsultation;
  const amount = units * d.rate;
  const formAction = "Сохранить ответы" + (has("calculator") ? ` · ${amount} ₽` : "");
  const link = (target: ModuleId, label: string, primary = false) => has(target) &&
    <button type="button" data-visual-primary={primary ? "" : undefined}
      onClick={() => navigate(target)}>{label}</button>;
  function advance(entry: Response, status: Response["status"]) {
    d.setEntries(rows => rows.map(row => row.id === entry.id && row.status === entry.status ? { ...row, status } : row));
  }
  function saveResponse(answer: string) {
    d.setEntries(rows => [...rows, { id: rows.length + 1, answer, total: has("calculator") ? amount : undefined,
      status: "Черновик" }]);
    d.setAnswer("");
    d.setExample("");
  }
  function content() {
    switch (id) {
      case "forms":
        return customer ? <>
          {formSteps?.length ? <DesignedFormExample steps={formSteps} action={formAction} onSave={saveResponse} /> : <>
            <label>Что вам нужно?<textarea value={d.answer} placeholder="Опишите задачу"
            onChange={e => d.setAnswer(e.target.value)} /></label>
            <button type="button" className={styles.previewPrimary} data-visual-primary="" disabled={!d.answer.trim()}
              onClick={() => saveResponse(d.answer.trim())}>{formAction}</button>
          </>}
          {link("calculator", "Рассчитать стоимость")}
          {latest && <><p role="status" data-visual-status="">Анкета №{latest.id} сохранена в примере.</p>
            {link("requests", "Перейти к заявке")}{link("documents", "Открыть документ")}{link("ai_tasks", "Задача по анкете")}</>}
        </> : <>
          <p>{admin ? "В приложении вы задаёте вопросы, цены и условия показа." : "Помогите клиенту заполнить анкету на его экране."}</p>
          <p>Личные ответы остаются у клиента. Команда видит только отправленные заявки.</p>
          {link("requests", "Открыть заявки")}
        </>;
      case "calculator":
        return <>
          {admin && <label>Цена за единицу, ₽<input type="number" min="1" max="1000000" value={d.rate || ""}
            onChange={e => d.setRate(Math.min(1000000, Math.max(0, Math.floor(Number(e.target.value)))))} /></label>}
          <p>{units} × {d.rate} ₽</p>
          <div className={styles.timeOptions}>
            <button type="button" disabled={units <= 1} onClick={() => setUnits(units - 1)}>Меньше</button>
            <button type="button" onClick={() => setUnits(units + 1)}>Больше</button>
          </div>
          <strong data-visual-total="" data-visual-price="" aria-live="polite">Итого {amount} ₽</strong>{link("forms", "К анкете", true)}
        </>;
      case "requests":
        return <>{!requests.length && <p>Заявка начинается с заполненной анкеты.</p>}
          {customer && link("forms", "Заполнить анкету", !requests.length)}
          {requests.map(row => <article key={row.id} data-visual-card="">
            <strong>№{row.id} · <span data-visual-status="">{row.status}</span></strong><p>{row.answer}</p>
            {row.total !== undefined && <p data-visual-price="">{row.total} ₽</p>}
            {customer && row.status === "Черновик" && <button data-visual-primary="" type="button" onClick={() => advance(row, "Новая")}>Отправить заявку</button>}
            {!customer && row.status === "Новая" && <button data-visual-primary="" type="button" onClick={() => advance(row, "В работе")}>Взять в работу</button>}
            {(row.status === "Новая" || (!customer && row.status === "В работе")) &&
              <Confirm key={row.status} label={customer ? "Отозвать заявку" : "Отменить"}
                confirm={customer ? "Да, отозвать" : "Да, отменить"} onConfirm={() => advance(row, "Отменена")} />}
            {!customer && row.status === "В работе" && <Confirm label="Завершить" confirm="Да, завершить"
              onConfirm={() => advance(row, "Выполнена")} />}
          </article>)}</>;
      case "documents":
        if (!customer) return <p>Здесь доступны только ваши собственные документы. Пример PDF клиента находится на его экране.</p>;
        return <>{!latest && <p>Сначала сохраните ответы клиента.</p>}
          {d.entries.map(row => <article key={row.id} data-visual-card=""><strong>Образец документа №{row.id}</strong>
            <p>{row.answer}</p>{row.total !== undefined && <p data-visual-price="">Итого {row.total} ₽</p>}
            <small>Скачать PDF можно в установленном приложении.</small></article>)}
          {link("forms", "К анкетам", !latest)}</>;
      case "resources":
        return <RentalPreview role={role} demo={d} />;
      case "reminders":
        return <>
          {admin && <label><input type="checkbox" checked={d.enabled} onChange={event => d.setEnabled(event.target.checked)} /> Отправлять через бота MAX</label>}
          {has("booking") && <>
            <strong>За {d.lead} мин до визита</strong>
            {admin && [15, 30, 60, 120, 720, 1440].map(n => <button key={n} type="button" aria-pressed={n === d.lead}
              onClick={() => d.setLead(n)}>{n < 60 ? n + " мин" : n / 60 + " ч"}</button>)}
          </>}
          {has("resources") && <p>Накануне возврата по местному времени</p>}
          <p><span data-visual-status="">{d.enabled ? "Напоминания включены для подписавшихся клиентов." : "Владелец пока не включил отправку."}</span> В примере сообщения не отправляются.</p>
          {customer && <button type="button" data-visual-primary={d.subscribed ? undefined : ""} aria-pressed={d.subscribed} onClick={() => d.setSubscribed(!d.subscribed)}>
            {d.subscribed ? "Отписаться от напоминаний" : "Получать напоминания в MAX"}
          </button>}
        </>;
      case "ai_tasks":
        if (!customer) return <p>{admin ? "В приложении задайте инструкцию и подключите провайдера в Yleum. Ответ увидит автор анкеты." : "Результаты по личным анкетам видят только их авторы."}</p>;
        return <>{!latest && <p>Сначала заполните анкету клиента.</p>}<p>Пример ответа по последней анкете. Модель не вызывается.</p>
          {latest && <button type="button" data-visual-primary="" onClick={() => d.setExample(latest.answer)}>Показать пример</button>}
          {d.example && <p>Задача клиента — {d.example}. Уточните удобное время и согласуйте детали.</p>}
          {link("forms", "К анкетам", !latest)}</>;
    }
  }
  const singlePanel = id === "calculator" || id === "reminders" || id === "ai_tasks" ||
    (id === "forms" && !(customer && formSteps?.length));
  return <div className={styles.addonDemo} data-visual-card={singlePanel ? "" : undefined}>
    <small>Пример · изменения видны только в предпросмотре</small>{content()}
  </div>;
}
