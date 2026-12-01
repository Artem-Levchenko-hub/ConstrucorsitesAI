import type { ModuleViewProps } from "@/lib/modular/actor";
import { collectModuleMetrics, type AnalyticsSources } from "./store";
import styles from "@/app/module-app.module.css";

type Props = ModuleViewProps & AnalyticsSources;
const count = new Intl.NumberFormat("ru-RU");
const currency = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
const heading = { customer: "Моя активность", staff: "Итоги работы", admin: "Показатели бизнеса" };

export async function AnalyticsSection({ actor, hasCatalog, hasOrders, hasBookings }: Props) {
  const { inventory, orders, bookings } = await collectModuleMetrics(actor, {
    hasCatalog, hasOrders, hasBookings,
  });

  const metrics = [];
  if (inventory) metrics.push(["В наличии", count.format(Number(inventory.available))],
    ["Скрыто", count.format(Number(inventory.hidden))]);
  if (orders) metrics.push(["Заказы", count.format(Number(orders.order_count))],
    ["Выдано на сумму", currency.format(Number(orders.collected_amount) / 100)]);
  if (bookings) metrics.push(["Подтверждённые записи", count.format(Number(bookings.confirmed))],
    ["Завершённые записи", count.format(Number(bookings.completed))]);

  return <section className={styles.section} aria-labelledby="analytics-title">
    <h2 id="analytics-title">{heading[actor.role]}</h2>
    {(orders || bookings) && <p>За последние 30 дней</p>}
    {metrics.length ? <dl className={styles.metrics}>{metrics.map(([label, amount]) => <div key={label}>
      <dt>{label}</dt><dd>{amount}</dd>
    </div>)}</dl> : <p>Показатели появятся с заказами или записями.</p>}
  </section>;
}
