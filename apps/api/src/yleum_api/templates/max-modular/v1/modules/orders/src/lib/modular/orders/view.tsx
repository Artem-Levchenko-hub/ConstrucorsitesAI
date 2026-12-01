import type { ModuleTransactionControl, ModuleViewProps } from "@/lib/modular/actor";
import { listOrders } from "@/lib/modular/cart/store";
import { OrderList } from "@/lib/modular/cart/view";
import styles from "@/app/module-app.module.css";

const title = { customer: "Мои заказы", staff: "Выдача заказов", admin: "Журнал заказов" };

export async function OrdersSection({ actor, query, Notification }: ModuleViewProps & { Notification?: ModuleTransactionControl }) {
  const staff = actor.role !== "customer";
  const rows = await listOrders(actor, actor.role !== "staff");
  return <section className={styles.section} aria-labelledby="orders-title">
    <h2 id="orders-title">{title[actor.role]}</h2>
    {staff && query.orders === "updated" && <p role="status">Статус заказа обновлён.</p>}
    {staff && query.orders === "unavailable" && <p role="status">Заказ уже изменился. Проверьте текущий статус.</p>}
    {staff && query.orders === "payment-required" && <p role="status">Перед выдачей проверьте оплату заказа.</p>}
    <OrderList orders={rows} actor={actor} from="orders" Notification={Notification} />
  </section>;
}
