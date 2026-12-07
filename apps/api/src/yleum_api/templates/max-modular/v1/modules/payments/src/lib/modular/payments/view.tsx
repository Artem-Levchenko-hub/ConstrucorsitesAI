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

export async function PaymentsSection({ actor, query, hasOrders, hasBookings, hasEstimates, OnlineControl }:
  ModuleViewProps & PaymentSources & { OnlineControl?: ModuleTransactionControl }) {
  const sources = { hasOrders, hasBookings, hasEstimates };
  const filter: PaymentFilter = filters.find(([value]) => value === query.filter)?.[0] ?? (actor.role === "admin" ? "all" : "unpaid");
  const target: PaymentTarget | undefined = typeof query.subject === "string"
    && (query.kind === "order" || query.kind === "booking" || query.kind === "estimate")
    ? { kind: query.kind, subject: query.subject } : undefined;
  const rows = await listPayments(actor, sources, target ? "all" : filter, Boolean(OnlineControl), target);
  const orders = installed.install_order.includes("orders") ? "orders" : "cart";
  const status = typeof query.payment === "string" && Object.hasOwn(feedback, query.payment) ? feedback[query.payment] : undefined;
  const backLink = target?.kind === "order" ? { href: sectionHref(orders, { order: target.subject }), label: "К заказу" }
    : target?.kind === "estimate" ? { href: sectionHref("requests"), label: "К заявкам" }
      : { href: sectionHref("booking", { filter: actor.role === "customer" ? "mine" : "schedule" }), label: "К записям" };
  return <section className={styles.section} aria-labelledby="payments-title">
    <h2 id="payments-title">{labels[actor.role]}</h2>
    {target ? <Link className={styles.secondary} prefetch={false} href={backLink.href}>
      {backLink.label}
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
      <p className={styles.summaryLine}><span>{row.method ? methods[row.method] : "Сумма"}</span><strong>{rubles.format(Number(row.amount) / 100)}</strong></p>
      {row.confirmed_at && <time dateTime={row.confirmed_at.toISOString()}>{paymentDate.format(row.confirmed_at)}</time>}
      {row.method ? (row.method === "online" && actor.role === "customer" && OnlineControl
        ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} paidOnline /> : null)
        : actor.role === "customer" ? (OnlineControl
          ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} />
          : <p>Оплата при получении или визите</p>)
          : row.online_pending ? (row.kind === "estimate" && OnlineControl
            ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} statusOnly />
            : <p>Дождитесь подтверждения онлайн-платежа.</p>)
          : row.kind === "estimate" ? <p>Клиент может оплатить подтверждённую смету через ЮKassa.</p>
          : <form className={styles.form} action={submitPayment.bind(null, sources)}>
            {target && <input name="focused" type="hidden" value="1" />}
            <input name="subject" value={row.subject} type="hidden" /><input name="kind" value={row.kind} type="hidden" />
            <Choices label="Как приняли оплату?" name="method" required options={[["cash","Наличными"],["terminal","Терминал"]]} />
            <button type="submit">Подтвердить получение {rubles.format(Number(row.amount) / 100)}</button>
          </form>}
    </li>)}</ul>
  </section>;
}
