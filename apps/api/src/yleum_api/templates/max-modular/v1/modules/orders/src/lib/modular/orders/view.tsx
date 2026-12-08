import Link from "next/link";
import { sectionHref } from "@/lib/modular/navigation";
import type { ModuleTransactionControl, ModuleViewProps } from "@/lib/modular/actor";
import { OrderFeedback, OrderArchive } from "@/lib/modular/cart/view";
import styles from "@/app/module-app.module.css";

const title = { customer: "Мои заказы", staff: "Выдача заказов", admin: "Журнал заказов" };
export async function OrdersSection({ actor, query, Notification }: ModuleViewProps & { Notification?: ModuleTransactionControl }) {
  const focused = typeof query.order === "string" ? query.order : undefined;
  return <section className={styles.section} aria-labelledby="orders-title">
    <h2 id="orders-title">{focused === undefined ? title[actor.role] : "Самовывоз"}</h2>
    {focused !== undefined && <Link className={styles.secondary} href={sectionHref("orders")} prefetch={false}>Все заказы</Link>}
    <OrderFeedback status={query.orders} />
    <OrderArchive focused={focused} query={query} actor={actor} from="orders" Notification={Notification} />
  </section>;
}
