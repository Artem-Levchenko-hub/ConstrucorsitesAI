import { Choices } from "@/lib/modular/controls";
import Link from "next/link";
import installed from "@/lib/modular/composition.json";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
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
const paymentDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
const feedback: Record<string, string> = {
  paid: "Оплата записана.", already: "Оплата уже записана.", unavailable: "Не удалось записать оплату. Проверьте заказ или запись.",
  "online-pending": "У клиента открыта онлайн-оплата. Дождитесь её статуса.",
};

export async function PaymentsSection({ actor, query, hasOrders, hasBookings, OnlineControl }:
  ModuleViewProps & PaymentSources & { OnlineControl?: ModuleTransactionControl }) {
  const sources = { hasOrders, hasBookings };
  const filter: PaymentFilter = filters.find(([value]) => value === query.filter)?.[0] ?? (actor.role === "admin" ? "all" : "unpaid");
  const target: PaymentTarget | undefined = typeof query.subject === "string" && (query.kind === "order" || query.kind === "booking")
    ? { kind: query.kind, subject: query.subject } : undefined;
  const page = !target && typeof query.page === "string" && /^[1-9]\d{0,6}$/.test(query.page) ? Number(query.page) : 1;
  const size = 25;
  const result = await listPayments(actor, sources, target ? "all" : filter, Boolean(OnlineControl), target, (page - 1) * size, size + 1);
  const rows = result.slice(0, size);
  const pageLink = (n: number) => sectionHref("payments", { filter, page: String(n) });
  const orders = installed.install_order.includes("orders") ? "orders" : "cart";
  const status = typeof query.payment === "string" && Object.hasOwn(feedback, query.payment) ? feedback[query.payment] : undefined;
  return <section className={styles.section} aria-labelledby="payments-title">
    <h2 id="payments-title">{labels[actor.role]}</h2>
    {target ? <Link className={styles.secondary} prefetch={false} href={sectionHref("payments", { filter: "all" })}>
      Все платежи
    </Link> : <WorkflowFilters section="payments" parameter="filter" current={filter} options={filters} label="Статус оплаты" />}
    {status && <p role="status">{status}</p>}
    {!rows.length && <p className={styles.empty}>{target ? "Этот счёт недоступен. Проверьте статус в приложении." : filter === "unpaid" ? "Сейчас нет счетов к оплате."
      : filter === "paid" ? "Подтверждённые платежи появятся здесь." : "Платежи появятся после заказов или записей."}</p>}
    <ul className={styles.list}>{rows.map(row => <li className={styles.item} key={`${row.kind}:${row.subject}`}>
      <header className={styles.itemHeader}><h3>{row.title}</h3>
        <WorkStatus tone={row.method ? "done" : row.online_pending ? "active" : "neutral"}>
          {row.method ? "Оплачено" : row.online_pending ? "Ждём подтверждения" : "К оплате"}
        </WorkStatus>
      </header>
      {row.visit && <p>Визит · {row.visit} по местному времени</p>}
      {row.kind === "order" ? <Link className={styles.scheduleLink} prefetch={false}
        href={sectionHref(orders, { order: row.subject })}>Состав заказа</Link>
        : row.slot_id && row.recent && <Link className={styles.scheduleLink} prefetch={false}
          href={sectionHref("booking", {
            filter: actor.role === "customer" ? "mine" : row.completed ? "completed" : "schedule", focus: row.slot_id,
          })}>Открыть запись</Link>}
      <p className={styles.summaryLine}><span>{row.method ? methods[row.method] : "Сумма"}</span><strong>{rubles.format(Number(row.amount) / 100)}</strong></p>
      {row.confirmed_at && <time dateTime={row.confirmed_at.toISOString()}>{paymentDate.format(row.confirmed_at)}</time>}
      {row.method ? (row.method === "online" && actor.role === "customer" && OnlineControl
        ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} paidOnline /> : null)
        : actor.role === "customer" ? (OnlineControl
          ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} />
          : <p>Оплата при получении или визите</p>)
          : row.online_pending ? <p>Дождитесь подтверждения онлайн-платежа.</p> : <form className={styles.form} action={submitPayment.bind(null, sources)}>
            {target && <input name="focused" type="hidden" value="1" />}
            <input name="subject" value={row.subject} type="hidden" /><input name="kind" value={row.kind} type="hidden" />
            <Choices label="Как приняли оплату?" name="method" required options={[["cash","Наличными"],["terminal","Терминал"]]} />
            <button type="submit">Подтвердить получение {rubles.format(Number(row.amount) / 100)}</button>
          </form>}
    </li>)}</ul>
    {(page > 1 || result.length > size) && <nav className={styles.pagination} aria-label="Страницы платежей">
      {page > 1 && <Link href={pageLink(page - 1)} prefetch={false}>Новее</Link>}
      {result.length > size && <Link href={pageLink(page + 1)} prefetch={false}>Раньше</Link>}
    </nav>}
  </section>;
}
