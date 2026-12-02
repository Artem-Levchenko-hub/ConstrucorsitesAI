import type { ModuleTransactionControl, ModuleViewProps } from "@/lib/modular/actor";
import { listOrders } from "@/lib/modular/cart/store";
import { OrderFeedback, OrderList } from "@/lib/modular/cart/view";
import styles from "@/app/module-app.module.css";

const title = { customer: "Мои заказы", staff: "Выдача заказов", admin: "Журнал заказов" };

export async function OrdersSection({ actor, query, Notification }: ModuleViewProps & { Notification?: ModuleTransactionControl }) {
  const rows = await listOrders(actor, actor.role !== "staff");
  return <section className={styles.section} aria-labelledby="orders-title">
    <h2 id="orders-title">{title[actor.role]}</h2>
    <OrderFeedback status={query.orders} />
    <OrderList orders={rows} actor={actor} from="orders" Notification={Notification} />
  </section>;
}
