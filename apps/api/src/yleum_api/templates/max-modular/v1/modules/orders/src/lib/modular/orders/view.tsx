import type { ModuleTransactionControl, ModuleViewProps } from "@/lib/modular/actor";
import { listOrders, readOrderFilter, type OrderFilter } from "@/lib/modular/cart/store";
import { OrderFeedback, OrderList } from "@/lib/modular/cart/view";
import { WorkflowFilters } from "@/lib/modular/workflow";
import styles from "@/app/module-app.module.css";

const title = { customer: "Мои заказы", staff: "Выдача заказов", admin: "Журнал заказов" };
const commonFilters = [["all", "Все"], ["active", "В работе"], ["closed", "Завершённые"]] as const;
const staffFilters = [["active", "Очередь"], ["submitted", "Приняты"], ["ready", "К выдаче"], ["closed", "Завершённые"]] as const;

export async function OrdersSection({ actor, query, Notification }: ModuleViewProps & { Notification?: ModuleTransactionControl }) {
  const staff = actor.role === "staff";
  const options: ReadonlyArray<readonly [OrderFilter, string]> = staff ? staffFilters : commonFilters;
  const requested = readOrderFilter(query.filter, staff ? "active" : "all");
  const filter = options.some(([value]) => value === requested) ? requested : options[0][0];
  const rows = await listOrders(actor, filter);
  return <section className={styles.section} aria-labelledby="orders-title">
    <h2 id="orders-title">{title[actor.role]}</h2>
    <WorkflowFilters section="orders" parameter="filter" current={filter} options={options} label="Статус заказа" />
    <OrderFeedback status={query.orders} />
    <OrderList orders={rows} actor={actor} from="orders" Notification={Notification} />
  </section>;
}
