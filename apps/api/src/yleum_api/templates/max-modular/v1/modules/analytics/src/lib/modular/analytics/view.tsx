import { OrderBreakdown } from "@/app/ModuleSheet";
import Link from "next/link";
import installed from "@/lib/modular/composition.json";
import { ChevronRight } from "lucide-react";
import { sectionHref } from "@/lib/modular/navigation";
import type { ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { WorkflowFilters } from "@/lib/modular/workflow";
import { collectModuleMetrics, type AnalyticsSources } from "./store";
import styles from "@/app/module-app.module.css";

type Props = ModuleViewProps & AnalyticsSources;
const count = new Intl.NumberFormat("ru-RU");
const heading = { customer: "Моя активность", staff: "Итоги работы", admin: "Показатели бизнеса" };
const periods = [["7", "7 дней"], ["30", "30 дней"], ["90", "90 дней"]] as const;

function AnalyticsGroup({ title, items, href }: { title: string; items: [string, string][]; href?: string }) {
  return <section className={styles.reportGroup}>
    <h3>{href ? <Link className={styles.metricLink} href={href} prefetch={false}>
      {title}<ChevronRight aria-hidden="true" size={18} />
    </Link> : title}</h3>
    <dl>{items.map(([label, amount]) => <div key={label}><dt>{label}</dt><dd>{amount}</dd></div>)}</dl>
  </section>;
}
const quantity = (amount: string) => count.format(Number(amount));
const amount = (minor: string) => rubles.format(Number(minor) / 100);

export async function AnalyticsSection({ actor, query, loadInventory, hasOrders, hasBookings, hasPayments }: Props) {
  const period = periods.find(([value]) => value === query.period)?.[0] ?? "30";
  const days = period === "7" ? 7 : period === "90" ? 90 : 30;
  const { inventory, orders, bookings, payments } = await collectModuleMetrics(actor, {
    loadInventory, hasOrders, hasBookings, hasPayments,
  }, days);
  if (actor.role === "admin" && query.compact === "home") {
    const totals: [string, string][] = [];
    if (orders) totals.push(["В работе", quantity(orders.active)], ["Выдано", quantity(orders.collected)]);
    if (bookings) totals.push(["Визитов", quantity(bookings.completed)]);
    if (payments) totals.push(["Получено оплат", amount(payments.received)]);
    const activity = [orders?.active, orders?.collected, orders?.cancelled, bookings?.confirmed,
      bookings?.completed, bookings?.cancelled, payments?.count].some(value => Number(value) > 0);
    return <Link className={styles.reportLink} href={sectionHref("analytics", { period })} prefetch={false}>
      {activity ? <AnalyticsGroup title="За 30 дней" items={totals} /> : null}
      <span>Открыть статистику <ChevronRight aria-hidden="true" size={17} /></span>
    </Link>;
  }
  return <section className={styles.section} aria-labelledby="analytics-title">
    <h2 id="analytics-title">{heading[actor.role]}</h2>
    {(orders || bookings || payments) && <WorkflowFilters section="analytics" parameter="period" current={period} options={periods} label="Период отчёта" />}
    {(orders || bookings || payments) && <p className={styles.periodNote}>За последние {period} дней{inventory ? ". Каталог показан на сегодня" : ""}.</p>}
    <div className={styles.reports}>
      {payments && <AnalyticsGroup title="Оплата" href={sectionHref("payments", { filter: "paid" })} items={[
        [actor.role === "customer" ? "Оплачено вами" : "Принято оплат", amount(payments.received)],
        ["Платежей", quantity(payments.count)],
      ]} />}
      {orders && <AnalyticsGroup title="Заказы" href={sectionHref(installed.install_order.includes("orders") ? "orders" : "cart")} items={[
        ["В работе", quantity(orders.active)], ["Выдано", quantity(orders.collected)],
        ["Отменено", quantity(orders.cancelled)], ["Стоимость выданных заказов", amount(orders.collected_amount)],
      ]} />}
      {bookings && <AnalyticsGroup title="Записи" href={sectionHref("booking", { filter: actor.role === "customer" ? "mine" : "schedule" })} items={[
        ["Подтверждено", quantity(bookings.confirmed)], ["Завершено", quantity(bookings.completed)],
        ["Отменено", quantity(bookings.cancelled)],
      ]} />}
      {inventory && <AnalyticsGroup title="Каталог сейчас" href={sectionHref("catalog")} items={[
        ["Товары в наличии", quantity(inventory.available)], ["Товары закончились", quantity(inventory.sold_out)],
        ["Услуги на витрине", quantity(inventory.services)],
        ["Скрыты", quantity(inventory.hidden)],
      ]} />}
    </div>
    {orders && <OrderBreakdown counts={[Number(orders.active) - Number(orders.ready), Number(orders.ready), Number(orders.collected)]} />}
    {!inventory && !orders && !bookings && !payments && <p className={styles.empty}>Показатели появятся с заказами или записями.</p>}
  </section>;
}
