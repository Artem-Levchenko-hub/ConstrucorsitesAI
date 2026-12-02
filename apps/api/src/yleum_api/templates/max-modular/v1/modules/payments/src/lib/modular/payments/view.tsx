import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { listPayments, recordPayment, type PaymentSources } from "./store";
import styles from "@/app/module-app.module.css";

async function submitPayment(sources: PaymentSources, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const status = await recordPayment(actor, sources, form);
  redirect(sectionHref("payments", { payment: status }, "payments-title"));
}

const labels = { customer: "Оплата", staff: "Приём оплаты", admin: "Журнал оплаты" };
const methods = { cash: "наличные", terminal: "терминал", online: "ЮKassa" };
const feedback: Record<string, string> = {
  paid: "Оплата записана.", already: "Оплата уже записана.", unavailable: "Не удалось записать оплату. Проверьте заказ или запись.",
  "online-pending": "У клиента открыта онлайн-оплата. Дождитесь её статуса.",
};

export async function PaymentsSection({ actor, query, hasOrders, hasBookings, OnlineControl }:
  ModuleViewProps & PaymentSources & { OnlineControl?: ModuleTransactionControl }) {
  const sources = { hasOrders, hasBookings };
  const rows = await listPayments(actor, sources);
  const status = typeof query.payment === "string" && Object.hasOwn(feedback, query.payment) ? feedback[query.payment] : undefined;
  return <section className={styles.section} aria-labelledby="payments-title">
    <h2 id="payments-title">{labels[actor.role]}</h2>
    {status && <p role="status">{status}</p>}
    {!rows.length && <p>Платежи появятся после заказов или записей.</p>}
    <ul className={styles.list}>{rows.map(row => <li className={styles.item} key={`${row.kind}:${row.subject}`}>
      <h3>{row.title}</h3><p>{rubles.format(Number(row.amount) / 100)}</p>
      {row.method ? <p>Оплачено · {methods[row.method]}</p>
        : actor.role === "customer" ? (OnlineControl
          ? <OnlineControl actor={actor.id} kind={row.kind} subject={row.subject} />
          : <p>Оплата при получении или визите</p>)
          : <form className={styles.form} action={submitPayment.bind(null, sources)}>
            <input name="subject" value={row.subject} type="hidden" /><input name="kind" value={row.kind} type="hidden" />
            <label>Как принята оплата<select name="method"><option value="cash">Наличными</option><option value="terminal">Через терминал</option></select></label>
            <button type="submit">Подтвердить полученную оплату</button>
          </form>}
    </li>)}</ul>
  </section>;
}
