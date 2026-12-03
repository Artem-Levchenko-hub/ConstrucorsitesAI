import type { ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { WorkflowFilters } from "@/lib/modular/workflow";
import { collectModuleMetrics, type AnalyticsSources } from "./store";
import styles from "@/app/module-app.module.css";

type Props = ModuleViewProps & AnalyticsSources;
const count = new Intl.NumberFormat("ru-RU");
const heading = { customer: "Моя активность", staff: "Итоги работы", admin: "Показатели бизнеса" };
const periods = [["7", "7 дней"], ["30", "30 дней"], ["90", "90 дней"]] as const;

function AnalyticsGroup({ title, items }: { title: string; items: [string, string][] }) {
  return <section className={styles.reportGroup}>
    <h3>{title}</h3>
    <dl>{items.map(([label, amount]) => <div key={label}><dt>{label}</dt><dd>{amount}</dd></div>)}</dl>
  </section>;
}
const quantity = (amount: string) => count.format(Number(amount));
const amount = (minor: string) => rubles.format(Number(minor) / 100);

export async function AnalyticsSection({ actor, query, hasCatalog, hasOrders, hasBookings, hasPayments }: Props) {
  const period = periods.find(([value]) => value === query.period)?.[0] ?? "30";
  const days = period === "7" ? 7 : period === "90" ? 90 : 30;
  const { inventory, orders, bookings, payments } = await collectModuleMetrics(actor, {
    hasCatalog, hasOrders, hasBookings, hasPayments,
  }, days);
  return <section className={styles.section} aria-labelledby="analytics-title">
    <h2 id="analytics-title">{heading[actor.role]}</h2>
    {(orders || bookings || payments) && <WorkflowFilters section="analytics" parameter="period" current={period} options={periods} label="Период отчёта" />}
    <div className={styles.reports}>
      {payments && <AnalyticsGroup title="Оплата" items={[
        [actor.role === "customer" ? "Оплачено вами" : "Принято оплат", amount(payments.received)],
        ["Платежей", quantity(payments.count)],
      ]} />}
      {orders && <AnalyticsGroup title="Заказы" items={[
        ["В работе", quantity(orders.active)], ["Выдано", quantity(orders.collected)],
        ["Отменено", quantity(orders.cancelled)], ["Стоимость выданных заказов", amount(orders.collected_amount)],
      ]} />}
      {bookings && <AnalyticsGroup title="Записи" items={[
        ["Подтверждено", quantity(bookings.confirmed)], ["Завершено", quantity(bookings.completed)],
        ["Отменено", quantity(bookings.cancelled)],
      ]} />}
      {inventory && <AnalyticsGroup title="Каталог сейчас" items={[
        ["В наличии", quantity(inventory.available)], ["Закончились", quantity(inventory.sold_out)],
        ["Скрыты", quantity(inventory.hidden)],
      ]} />}
    </div>
    {!inventory && !orders && !bookings && !payments && <p className={styles.empty}>Показатели появятся с заказами или записями.</p>}
  </section>;
}
