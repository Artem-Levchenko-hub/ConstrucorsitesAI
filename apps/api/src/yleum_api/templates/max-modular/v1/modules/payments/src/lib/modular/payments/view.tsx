import { pool } from "@/lib/db";
import { staffCanWrite } from "@/lib/modular/access";
import { ExportPayments } from "./export";
import { Choices, Editor, LocalTime } from "@/lib/modular/controls";
import Link from "next/link";
import installed from "@/lib/modular/composition.json";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import { listPayments, recordPayment, type PaymentFilter, type PaymentTarget, type PaymentSources } from "./store";
import styles from "@/app/module-app.module.css";

async function submitPayment(sources: PaymentSources, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const status = await recordPayment(actor, sources, form);
  const target = form.has("focused") ? { kind: String(form.get("kind")), subject: String(form.get("subject")) } : undefined;
  redirect(sectionHref("payments", { ...target, payment: status, filter: status === "paid" || status === "already" ? "paid" : "unpaid" }, "payments-title"));
}

const labels = { customer: "Оплата", staff: "Приём оплаты", admin: "Журнал оплаты" };
const methods = { cash: "наличные", terminal: "терминал", online: "ЮKassa" };
const filters = [["unpaid", "К оплате"], ["paid", "Оплачено"], ["all", "Все"]] as const;
const feedback: Record<string, string> = {
  paid: "Оплата записана.", already: "Оплата уже записана.", unavailable: "Не удалось записать оплату. Проверьте заказ или запись.",
  "substitution-pending": "Сначала согласуйте замену в заказе.",
  "online-pending": "Открыта онлайн-оплата. Сначала сверьте её с ЮKassa.",
};

export async function PaymentsSection({ actor, query, hasOrders, hasBookings, OnlineControl }:
  ModuleViewProps & PaymentSources & { OnlineControl?: ModuleTransactionControl }) {
  const writable = await staffCanWrite(pool,actor,"payments");
  const sources = { hasOrders, hasBookings };
  const filter: PaymentFilter = filters.find(([value]) => value === query.filter)?.[0] ?? (actor.role === "admin" ? "all" : "unpaid");
  const target: PaymentTarget | undefined = typeof query.subject === "string" && (query.kind === "order" || query.kind === "booking")
    ? { kind: query.kind, subject: query.subject } : undefined;
  const page = !target && typeof query.page === "string" && /^[1-9]\d{0,6}$/.test(query.page) ? Number(query.page) : 1;
  const field = (key:string) => typeof query[key] === "string" ? query[key].trim() : "";
  const number = field("number").replace(/^№\s*/, "");
  const method = field("method");
  const day = field("day");
  const journal: Record<string,string> = target ? {} : {number, method, day};
  const refined = Boolean(number || method || day);
  const online = Boolean(OnlineControl);
  async function exportReceipts() {
    "use server";
    const admin = await requireModuleAdmin();
    const receipts = await listPayments(admin, sources, "paid", online, undefined, 0, 10001, journal);
    if (!receipts.length) return { error:"По выборке нет поступлений." };
    if (receipts.length > 10000) return { error:"Больше 10 000 поступлений. Выберите день или способ оплаты." };
    const time = new Intl.DateTimeFormat("ru-RU", { timeZone:"Europe/Moscow", dateStyle:"short", timeStyle:"medium" });
    // Only fixed labels, generated UUIDs, dates and amounts enter the spreadsheet.
    const lines = receipts.map(row => [
      time.format(row.confirmed_at!), row.kind === "order" ? "Заказ" : "Запись", row.subject,
      methods[row.method!], (Number(row.amount)/100).toFixed(2).replace(".",","),
      (Number(row.refunded)/100).toFixed(2).replace(".",","),
      ((Number(row.amount)-Number(row.refunded))/100).toFixed(2).replace(".",","),
    ].join(";"));
    return { csv:"\ufeffДата оплаты (Москва);Тип;Номер;Способ;Получено (руб.);Возвращено по этим платежам;Осталось\r\n"+lines.join("\r\n") };
  }
  const size = 25;
  const result = await listPayments(actor, sources, target ? "all" : filter, online, target, (page - 1) * size, size + 1, journal);
  const rows = result.slice(0, size);
  const pageLink = (n: number) => sectionHref("payments", { ...journal, filter, page: String(n) });
  const orders = installed.install_order.includes("orders") ? "orders" : "cart";
  const status = typeof query.payment === "string" && Object.hasOwn(feedback, query.payment) ? feedback[query.payment] : undefined;
  return <section className={styles.section} aria-labelledby="payments-title">
    <h2 id="payments-title">{labels[actor.role]}</h2>
    {target ? <Link className={styles.secondary} prefetch={false} href={sectionHref("payments", { filter: "all" })}>
      Все платежи
    </Link> : <WorkflowFilters section="payments" parameter="filter" current={filter} options={filters} label="Статус оплаты" params={journal} />}
    {!target && <div className={styles.tools}>
      <Editor label={refined ? "Изменить поиск" : actor.role === "customer" ? "Найти счёт" : "Поиск и сверка"} title="Найти платёж">
      <form action="/" method="get" className={styles.form} role="search" aria-label="Найти платёж">
      <input type="hidden" name="section" value="payments" />
      <input type="hidden" name="filter" value="all" />
      <div className={styles.row}>
        <label>Номер<input name="number" placeholder="Начало номера" maxLength={36} defaultValue={number} /></label>
        <label>День по Москве<input name="day" type="date" defaultValue={day} /></label>
      </div>
      <small>Для оплаченных счетов учитываем день оплаты, для остальных — день создания заказа или записи.</small>
      <Choices name="method" label="Способ оплаты" initial={method} options={[
        ["","Любой"], ["cash","Наличные"], ["terminal","Терминал"],
        ...(OnlineControl ? [["online","ЮKassa"],["pending","Ждём подтверждения"]] as const : []),
      ]} />
      <small>Для поиска по способу оплаты просматриваем все статусы. Затем можно выбрать нужный статус.</small>
      <button className={styles.secondaryAction}>Найти платёж</button>
      </form></Editor>
      {refined && <span>{[number && "№ "+number,day,method === "pending" ? "Ждём подтверждения" : Object.hasOwn(methods,method) ? methods[method as keyof typeof methods] : ""].filter(Boolean).join(" · ")}</span>}
      {refined && <Link prefetch={false} href={sectionHref("payments",{filter:"all"})}>Сбросить фильтры</Link>}
    </div>}
    {!target && rows.length > 0 && filter !== "unpaid" && actor.role !== "customer" && <section data-visual-card="" className={styles.item} aria-label="Сверка">
      <h3>Получено по выборке</h3>
      <strong data-visual-price="">{rubles.format((Number(rows[0].cash_total)+Number(rows[0].terminal_total)+Number(rows[0].online_total))/100)}</strong>
      {(["cash","terminal","online"] as const).map(key => (key !== "online" || OnlineControl || Number(rows[0].online_total)>0) &&
        <p key={key} className={styles.summaryLine}><span>{methods[key]}</span><span data-visual-price="">{rubles.format(Number(rows[0][`${key}_total`])/100)}</span></p>)}
      <small>Все страницы. Только подтверждённые поступления по доступным вам счетам, без вычета возвратов и комиссий.</small>
      <p>Учтено возвратов по выбранным платежам · {rubles.format(Number(rows[0].refund_total)/100)}</p>
      <p>После возвратов · <strong data-visual-price="">{rubles.format((Number(rows[0].cash_total)+Number(rows[0].terminal_total)+Number(rows[0].online_total)-Number(rows[0].refund_total))/100)}</strong></p>
      {OnlineControl && <small>Здесь видны возвраты, которые владелец сверил с ЮKassa в Yleum.</small>}
      {actor.role === "admin" && <ExportPayments load={exportReceipts} />}
    </section>}
    {status && <p role="status">{status}</p>}
    {!rows.length && <p className={styles.empty}>{target ? "Этот счёт недоступен. Проверьте статус в приложении." : refined ? "По этим условиям ничего нет. Проверьте статус или сбросьте фильтры." : filter === "unpaid" ? "Сейчас нет счетов к оплате."
      : filter === "paid" ? "Подтверждённые платежи появятся здесь." : "Платежи появятся после заказов или записей."}</p>}
    <ul className={styles.list}>{rows.map(row => <li data-visual-card="" className={styles.item} key={`${row.kind}:${row.subject}`}>
      <header className={styles.itemHeader}><h3>{row.title}</h3>
        <WorkStatus tone={row.method ? "done" : row.online_pending ? "active" : "neutral"}>
          {row.method ? Number(row.refunded)>0 ? row.refunded === row.amount ? "Возвращено" : "Частичный возврат" : "Оплачено" : row.online_pending ? "Ждём подтверждения" : "К оплате"}
        </WorkStatus>
      </header>
      {row.kind === "booking" && <small>Запись № {row.subject.slice(0,8)}</small>}
      {row.visit && <p>Визит · {row.visit} по местному времени</p>}
      {row.kind === "order" ? <Link className={styles.scheduleLink} prefetch={false}
        href={sectionHref(orders, { order: row.subject })}>Состав заказа</Link>
        : row.slot_id && row.recent && <Link className={styles.scheduleLink} prefetch={false}
          href={sectionHref("booking", {
            filter: actor.role === "customer" ? "mine" : row.completed ? "completed" : "schedule", focus: row.slot_id,
          })}>Открыть запись</Link>}
      <p className={styles.summaryLine}><span>{row.method ? methods[row.method] : "Сумма"}</span><strong data-visual-price="">{rubles.format(Number(row.amount) / 100)}</strong></p>
      {Number(row.refunded)>0 && <p>Возвращено {rubles.format(Number(row.refunded)/100)} · осталось оплачено {rubles.format((Number(row.amount)-Number(row.refunded))/100)}</p>}
      {row.confirmed_at && <LocalTime iso={row.confirmed_at.toISOString()} />}
      {row.method ? (row.method === "online" && actor.role === "customer" && OnlineControl
        ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} expectedAmount={row.amount} paidOnline /> : null)
        : row.replacing ? <p>Сначала согласуйте замену в заказе. После этого появится итоговая сумма.</p> : actor.role === "customer" ? (OnlineControl
          ? <OnlineControl actor={actor.id} kind={row.kind} key={row.subject+":"+row.amount+":"+row.pending_intent} subject={row.subject} expectedAmount={row.amount} pendingIntent={row.pending_intent} />
          : <p>Оплата при получении или визите</p>)
          : row.online_pending ? <div>
            <strong>Не принимайте оплату повторно</strong>
            <p>Попросите клиента нажать «Проверить оплату» в этом счёте. Если статус не изменился, передайте номер владельцу проекта.</p>
            <p>В Yleum откройте «Возвраты», найдите счёт и нажмите «Сверить с ЮKassa», затем «Обновить учёт» после подтверждения оплаты или отмены.</p>
            <small style={{overflowWrap:"anywhere"}}>Номер счёта · {row.subject}<br/>Код операции · {row.pending_intent}</small>
          </div> : !writable ? <p>Получение денег отмечает администратор или кассир с доступом к оплатам.</p> : <form className={styles.form} action={submitPayment.bind(null, sources)}>
            {target && <input name="focused" type="hidden" value="1" />}
            <input name="amount" type="hidden" value={row.amount} /><input name="subject" value={row.subject} type="hidden" /><input name="kind" value={row.kind} type="hidden" />
            <p>Отмечайте только полученные деньги. Эта кнопка не списывает средства с карты.</p>
            <Choices label="Как приняли оплату?" name="method" required options={[["cash","Наличными"],["terminal","Терминал"]]} />
            <button data-visual-primary="" type="submit">Подтвердить получение {rubles.format(Number(row.amount) / 100)}</button>
          </form>}
    </li>)}</ul>
    {(page > 1 || result.length > size) && <nav className={styles.pagination} aria-label="Страницы платежей">
      {page > 1 && <Link href={pageLink(page - 1)} prefetch={false}>Новее</Link>}
      {result.length > size && <Link href={pageLink(page + 1)} prefetch={false}>Раньше</Link>}
    </nav>}
  </section>;
}
