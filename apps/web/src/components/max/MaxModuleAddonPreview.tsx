import { Fragment, useState, type ReactNode } from "react";
import type { InterfaceScreen } from "@/lib/api/max-module-projects";
import type { ComposerRole, ModuleId } from "@/lib/max-composer";
import { formPages, orderedFields, orderedFormBlocks, type FormBlock } from "@/lib/max-module-visual/interface-visual";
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
  if (role === "staff") return <section className={styles.freeSchedule} data-visual-card="">
    <strong>Смена и календарь</strong>
    <p>В приложении здесь можно проверить занятость и отметить выдачу и возврат ресурсов при выданном доступе.</p>
  </section>;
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

type RequestAuthor = Exclude<ComposerRole, "admin">;
type FormDraft = { step: number; answers: Record<string, string> };
type DemoRequest = { id: number; author: RequestAuthor; answer: string; total?: number;
  status: "Черновик" | "Новая" | "В работе" | "Выполнена" | "Отменена" };
const emptyDraft: FormDraft = { step: 0, answers: {} };

export function useAddonDemo() {
  const [drafts, setDrafts] = useState({ customer: emptyDraft, staff: emptyDraft });
  const [units, setUnits] = useState({ customer: 1, staff: 1, admin: 1 });
  const [rate, setRate] = useState(500);
  const [entries, setEntries] = useState<DemoRequest[]>([]);
  const [reserved, setReserved] = useState<Rental[]>([]);
  const [daily, setDaily] = useState(1500);
  const [enabled, setEnabled] = useState(false);
  const [lead, setLead] = useState(60);
  const [subscribed, setSubscribed] = useState(false);
  const [example, setExample] = useState("");
  return { drafts, setDrafts, units, setUnits, rate, setRate, entries, setEntries,
    reserved, setReserved, daily, setDaily, enabled, setEnabled, lead, setLead, subscribed, setSubscribed, example, setExample };
}

const previewQuestions = [
  { id: "description", label: "Что вам нужно?" },
  { id: "details", label: "Детали задачи" },
  { id: "timing", label: "Удобное время" },
  { id: "contact", label: "Как с вами связаться?" },
];

function exampleQuestions(order: InterfaceScreen["field_order"]) {
  if (!order?.length) return previewQuestions;
  const labels = order.filter((value): value is string => typeof value === "string");
  if (labels.length) {
    // Named plans example only the requested labels. No live form data is read here.
    return labels.map(label => ({ id: `label:${label}`, label }));
  }
  const count = Math.max(previewQuestions.length, ...order.map(Number));
  return Array.from({ length: count }, (_, i) =>
    previewQuestions[i] ?? { id: `field:${i + 1}`, label: `Поле ${i + 1}` });
}

function FormContent({ order, header, fields, total, actions }: {
  order?: FormBlock[] | null; header?: ReactNode;
} & Record<FormBlock, ReactNode>) {
  const blocks = {
    fields: <div className={visual.formContents} data-visual-form-fields="">{fields}</div>,
    total,
    actions: actions && <div className={visual.formContents} data-visual-form-actions="">{actions}</div>,
  };
  return <div className={visual.formContents} data-visual-form="">
    {header}
    {orderedFormBlocks(order).map(id => <Fragment key={id}>{blocks[id]}</Fragment>)}
  </div>;
}

function DesignedFormExample({ screen, action, draft, total, quantity, onChange, onSave }: {
  screen: InterfaceScreen; action: string; draft: FormDraft; total: ReactNode; quantity?: ReactNode;
  onChange: (patch: Partial<FormDraft>) => void; onSave: (answer: string) => void;
}) {
  const { answers } = draft;
  const questions = exampleQuestions(screen.field_order);
  const groups = formPages(questions, questions, screen.form_steps);
  const step = Math.min(draft.step, groups.length - 1);
  const group = groups[step];
  const last = step === groups.length - 1;
  return <FormContent order={screen.form_blocks} total={last && total}
    header={<header className={visual.formStep} data-visual-card="">
      {!!screen.field_order?.length && <small>Пример. Порядок меняется внутри шага, если в анкете есть все указанные поля.</small>}
      {groups.length > 1 && <small>Шаг {step + 1} из {groups.length}</small>}
      {group.title && <h4>{group.title}</h4>}{group.description && <p>{group.description}</p>}
    </header>}
    fields={<>{quantity}{orderedFields(questions, screen.field_order, group.fields).map(field =>
      <label key={field.id}>{field.label}
        <textarea value={answers[field.id] ?? ""} onChange={event =>
          onChange({ answers: { ...answers, [field.id]: event.target.value } })} />
      </label>)}</>}
    actions={<>
      {step > 0 && <button type="button" onClick={() => onChange({ step: step - 1 })}>Назад</button>}
      <button type="button" className={styles.previewPrimary} data-visual-primary=""
        disabled={group.fields.some(field => !answers[field.id]?.trim())}
        onClick={() => {
          if (!last) { onChange({ step: step + 1 }); return; }
          onSave(questions.map(field => answers[field.id]?.trim()).filter(Boolean).join(" · "));
        }}>{last ? action : "Дальше"}</button>
    </>} />;
}

export function AddonPreview({ id, role, demo: d, has, navigate, screen, switchRequests }: {
  id: ModuleId; role: ComposerRole; demo: ReturnType<typeof useAddonDemo>;
  has: (id: ModuleId) => boolean; navigate: (id: ModuleId) => void;
  screen?: InterfaceScreen;
  switchRequests?: () => void;
}) {
  const customer = role === "customer";
  const staff = role === "staff";
  const admin = role === "admin";
  const ownEntries = d.entries.filter(row => row.author === role);
  const latest = ownEntries.at(-1);
  const requests = d.entries.filter(row => row.author === role || (!customer && row.status !== "Черновик"));
  if (!customer) requests.reverse();
  const staffSent = requests.some(row => row.author === "staff" && row.status !== "Черновик");
  const canFillForm = customer || (staff && has("requests"));
  const draft = admin ? emptyDraft : d.drafts[role];
  const answer = draft.answers.description ?? "";
  const units = d.units[role];
  const amount = units * d.rate;
  const total = <strong data-visual-total="" data-visual-price="" aria-live="polite">Итого {amount} ₽</strong>;
  const formTotal = has("calculator") && screen?.form_blocks?.length ? total : null;
  const designed = screen && (screen.form_steps?.length || screen.field_order?.length);
  const formAction = (staff ? "Сохранить черновик" : "Сохранить ответы") + (has("calculator") ? ` · ${amount} ₽` : "");
  const link = (target: ModuleId, label: string, primary = false) => has(target) &&
    <button type="button" data-visual-primary={primary ? "" : undefined}
      onClick={() => navigate(target)}>{label}</button>;
  function advance(entry: DemoRequest, status: DemoRequest["status"]) {
    d.setEntries(rows => rows.map(row => row.id === entry.id && row.status === entry.status ? { ...row, status } : row));
  }
  function changeUnits(delta: number) {
    d.setUnits(current => ({ ...current, [role]: Math.max(1, current[role] + delta) }));
  }
  function updateDraft(patch: Partial<FormDraft>) {
    if (admin) return;
    d.setDrafts(current => ({ ...current, [role]: { ...current[role], ...patch } }));
  }
  function saveResponse(answer: string) {
    if (admin) return;
    d.setEntries(rows => [...rows, { id: rows.length + 1, author: role, answer, total: has("calculator") ? amount : undefined,
      status: "Черновик" }]);
    updateDraft(emptyDraft);
    if (customer) d.setExample("");
    if (staff) navigate("requests");
    else if (id === "calculator") navigate("forms");
  }
  function content() {
    switch (id) {
      case "forms":
        return canFillForm ? <>
          {staff && <p>Здесь сотрудник может отправить тестовую заявку. В MAX заявку создаёт клиент.</p>}
          {designed ? <DesignedFormExample screen={screen} action={formAction} total={formTotal}
            draft={draft} onChange={updateDraft} onSave={saveResponse} /> :
            <FormContent order={screen?.form_blocks} total={formTotal}
              fields={<label>{staff ? "Что нужно сделать?" : "Что вам нужно?"}<textarea value={answer} placeholder="Опишите задачу"
                onChange={event => updateDraft({ answers: { ...draft.answers, description: event.target.value } })} /></label>}
              actions={<button type="button" className={styles.previewPrimary} data-visual-primary="" disabled={!answer.trim()}
                onClick={() => saveResponse(answer.trim())}>{formAction}</button>} />}
          {link("calculator", "Рассчитать стоимость")}
          {staff && latest && link("requests", "Открыть заявки")}
          {customer && latest && <><p role="status" data-visual-status="">Анкета №{latest.id} сохранена в примере.</p>
            {link("requests", "Перейти к заявке")}{link("documents", "Открыть документ")}{link("ai_tasks", "Задача по анкете")}</>}
        </> : <>
          <p>{admin ? "В приложении вы задаёте вопросы, цены и условия показа." : "Помогите клиенту заполнить анкету на его экране."}</p>
          <p>Личные ответы остаются у авторов. Команда видит только отправленные заявки.</p>
          {link("requests", "Открыть заявки")}
        </>;
      case "calculator": {
        const quantity = <div className={visual.formContents} data-visual-form-wide="">
          <p>{units} × {d.rate} ₽</p>
          <div className={styles.timeOptions}>
            <button type="button" disabled={units <= 1} onClick={() => changeUnits(-1)}>Меньше</button>
            <button type="button" onClick={() => changeUnits(1)}>Больше</button>
          </div>
        </div>;
        if (customer && designed) return <>
          <DesignedFormExample screen={screen} action="Рассчитать и сохранить"
            total={total} quantity={quantity} draft={draft} onChange={updateDraft} onSave={saveResponse} />
          {link("forms", "К анкете")}
        </>;
        return <>
          {admin && <label>Цена за единицу, ₽<input type="number" min="1" max="1000000" value={d.rate || ""}
            onChange={e => d.setRate(Math.min(1000000, Math.max(0, Math.floor(Number(e.target.value)))))} /></label>}
          <FormContent order={screen?.form_blocks} total={total} actions={link("forms", "К анкете", true)} fields={quantity} />
        </>;
      }
      case "requests":
        return <>{!requests.length && <p>{admin ? "Отправленные заявки клиента и сотрудника появятся здесь."
          : "Заявка начинается с заполненной анкеты."}</p>}
          {canFillForm && link("forms", staff ? "Создать заявку" : "Заполнить анкету", !requests.length)}
          {staff && ownEntries.some(row => row.status === "Черновик") &&
            <p role="status">Нажмите «Отправить заявку», чтобы её увидел администратор.</p>}
          {staffSent && switchRequests && <button type="button" onClick={switchRequests}>
            {admin ? "Вернуться к заявкам сотрудника" : "Посмотреть у администратора"}
          </button>}
          {requests.map(row => {
            const own = row.author === role;
            const canManage = !customer && !own;
            return <article key={row.id} data-visual-card="">
              <strong>№{row.id} · <span data-visual-status="">{row.status}</span></strong><p>{row.answer}</p>
              {!customer && <small>{own ? "Ваша заявка" : row.author === "staff" ? "От сотрудника" : "От клиента"}</small>}
              {row.total !== undefined && <p data-visual-price="">{row.total} ₽</p>}
              {own && row.status === "Черновик" && <button data-visual-primary="" type="button" onClick={() => advance(row, "Новая")}>Отправить заявку</button>}
              {canManage && row.status === "Новая" && <button data-visual-primary="" type="button" onClick={() => advance(row, "В работе")}>Взять в работу</button>}
              {(row.status === "Новая" || (canManage && row.status === "В работе")) &&
                <Confirm key={row.status} label={own ? "Отозвать заявку" : "Отменить"}
                  confirm={own ? "Да, отозвать" : "Да, отменить"} onConfirm={() => advance(row, "Отменена")} />}
              {canManage && row.status === "В работе" && <Confirm label="Завершить" confirm="Да, завершить"
                onConfirm={() => advance(row, "Выполнена")} />}
            </article>;
          })}</>;
      case "documents":
        if (!customer) return <>
          <p>Пример PDF клиента находится на его экране.</p>
          {staff && has("requests") && link("forms", "Создать заявку", true)}
        </>;
        return <>{!latest && <p>Сначала сохраните ответы клиента.</p>}
          {ownEntries.map(row => <article key={row.id} data-visual-card=""><strong>Образец документа №{row.id}</strong>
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
  const singlePanel = (id === "calculator" && !(customer && designed)) || id === "reminders" || id === "ai_tasks" ||
    (id === "forms" && !(canFillForm && designed));
  return <div className={styles.addonDemo} data-visual-card={singlePanel ? "" : undefined}>
    <small>Пример · изменения видны только в предпросмотре</small>{content()}
  </div>;
}
