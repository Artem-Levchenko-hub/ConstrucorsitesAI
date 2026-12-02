import { randomUUID } from "node:crypto";
import Link from "next/link";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import type { CatalogItem } from "@/lib/modular/catalog/store";
import { changeCart, changeOrder, checkout, listOrders, loadCart, type Order } from "./store";
import styles from "@/app/module-app.module.css";

async function cartAction(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const state = form.has("request") ? await checkout(actor, form) : await changeCart(actor, form);
  redirect(sectionHref("cart", { cart: state }, "cart-title"));
}

async function orderAction(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const status = await changeOrder(actor, form);
  const from = form.get("from") === "orders" ? "orders" : "cart";
  redirect(sectionHref(from, { [from]: status }, `${from}-title`));
}

export function CatalogCartButton({ item }: { item: CatalogItem }) {
  return <form className={styles.form} action={cartAction}>
    <input type="hidden" name="item" value={item.id} />
    <button type="submit" name="quantity" value="add">В корзину</button>
  </form>;
}

const orderStatus = { submitted: "Принят", ready: "Готов к выдаче", collected: "Выдан", cancelled: "Отменён" };

function OrderAction({ order, from, cancel }: { order: Order; from: "orders" | "cart"; cancel?: boolean }) {
  return <form className={styles.form} action={orderAction}>
    <input type="hidden" name="order" value={order.id} />
    <input type="hidden" name="status" value={order.status} />
    <input type="hidden" name="from" value={from} />
    <button type="submit" name="intent" value={cancel ? "cancel" : "advance"}
      className={cancel ? styles.secondaryAction : undefined}>
      {cancel ? "Подтвердить отмену" : order.status === "submitted" ? "Готов к выдаче" : "Выдать заказ"}
    </button>
  </form>;
}

export function OrderList({ orders, actor, from, Notification }: {
  orders: Order[]; actor: ModuleActor; from: "orders" | "cart"; Notification?: ModuleTransactionControl;
}) {
  if (!orders.length) return <p>Заказов пока нет.</p>;
  return <ul className={styles.list}>{orders.map(order => <li key={order.id} className={styles.item}>
    <h3>№ {order.id.slice(0, 8)} · {orderStatus[order.status]}</h3>
    <p>{order.names.join(", ")}</p>
    <strong>{rubles.format(Number(order.total_minor) / 100)}</strong>
    {actor.role !== "customer" && (order.status === "submitted" || order.status === "ready") &&
      <OrderAction order={order} from={from} />}
    {(order.status === "submitted" || (order.status === "ready" && actor.role !== "customer")) &&
      <details className={styles.orderCancel}>
        <summary>Отменить заказ</summary>
        <p>Товары из заказа снова появятся в наличии.</p>
        <OrderAction order={order} from={from} cancel />
      </details>}
    {actor.role === "customer" && order.status !== "cancelled" && Notification &&
      <Notification actor={actor.id} kind="order" subject={order.id} />}
  </li>)}</ul>;
}

const orderFeedback: Record<string, string> = {
  updated: "Статус заказа обновлён.",
  cancelled: "Заказ отменён. Товары вернулись в наличие.",
  "payment-recorded": "По заказу уже принята оплата. Обратитесь к администратору.",
  "online-pending": "Дождитесь результата онлайн-оплаты, затем проверьте заказ.",
  "payment-required": "Перед выдачей проверьте оплату заказа.",
  unavailable: "Действие недоступно. Проверьте актуальные данные.",
  "stock-limit": "Товары не помещаются в остаток. Обратитесь к администратору.",
};

export function OrderFeedback({ status }: { status: ModuleViewProps["query"][string] }) {
  return typeof status === "string" && Object.hasOwn(orderFeedback, status)
    ? <p role="status">{orderFeedback[status]}</p> : null;
}

const cartFeedback: Record<string, string> = {
  placed: "Заказ принят.",
  changed: "Корзина обновлена.",
  "quote-changed": "Цена или наличие изменились. Проверьте корзину перед заказом.",
};

export async function CartSection({ actor, query, hasOrderHistory, hasPayments, Notification }:
  ModuleViewProps & { hasOrderHistory?: boolean; hasPayments?: boolean; Notification?: ModuleTransactionControl }) {
  const status = typeof query.cart === "string" && Object.hasOwn(cartFeedback, query.cart) ? cartFeedback[query.cart] : undefined;
  const customer = actor.role === "customer";
  const cart = customer ? await loadCart(actor) : null;
  const queue = !hasOrderHistory ? await listOrders(actor, actor.role !== "staff") : [];

  return <section className={styles.section} aria-labelledby="cart-title">
    <h2 id="cart-title">{customer ? "Корзина" : "Заказы на самовывоз"}</h2>
    {status ? <p role="status">{status}</p> : <OrderFeedback status={query.cart} />}
    {cart && (cart.lines.length ? <>
      <ul className={styles.list}>{cart.lines.map(line => <li key={line.id} className={styles.item}>
        <h3>{line.name} × {line.quantity}</h3>
        <p>{rubles.format(line.price_minor * line.quantity / 100)}</p>
        {(!line.visible || line.in_stock < line.quantity) && <p>Проверьте наличие.</p>}
        <form className={styles.form} action={cartAction}>
          <input type="hidden" name="item" value={line.id} />
          <button type="submit" name="quantity" value="remove">Убрать</button>
        </form>
      </li>)}</ul>
      <form className={styles.form} action={cartAction}>
        <input type="hidden" name="request" value={randomUUID()} />
        <input type="hidden" name="quote" value={cart.quote} />
        <button type="submit" disabled={!cart.available}>Оформить · {rubles.format(cart.amount / 100)}</button>
      </form>
    </> : <p><Link className={styles.scheduleLink} href={sectionHref("catalog")} prefetch={false}>
      {query.cart === "placed" ? "Вернуться в каталог" : "Выбрать товары в каталоге"}
    </Link></p>)}
    {customer && hasPayments && query.cart === "placed" && <p>
      <Link className={styles.primary} href={sectionHref("payments")} prefetch={false}>Перейти к оплате</Link>
    </p>}
    {hasOrderHistory ? <p><Link className={styles.scheduleLink} href={sectionHref("orders")} prefetch={false}>Открыть список заказов</Link></p>
      : <OrderList orders={queue} actor={actor} from="cart" Notification={Notification} />}
  </section>;
}
