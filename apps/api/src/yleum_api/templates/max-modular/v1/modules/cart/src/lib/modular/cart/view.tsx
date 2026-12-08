import { Checkout } from "./checkout";
import { Editor, LocalTime } from "@/lib/modular/controls";
import { ShoppingBag } from "lucide-react";
import { randomUUID } from "node:crypto";
import { revalidatePath } from "next/cache";
import installed from "@/lib/modular/composition.json";
import commerce from "@/lib/modular/catalog/commerce.module.css";
import Link from "next/link";
import { redirect } from "next/navigation";
import { resolveModuleActor, type ModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import type { CatalogItem } from "@/lib/modular/catalog/store";
import { repeatOrder, changeCart, changeOrder, placeOrder, listOrders, orderPageSize, loadCart, readOrderFilter, type Order, type OrderFilter } from "./store";
import styles from "@/app/module-app.module.css";

const historySection = installed.install_order.includes("orders") ? "orders" : "cart";
const payments = installed.install_order.includes("payments");
const cafe = installed.composition.preset === "cafe";

async function submitOrder(expectedActor: string, form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor || actor.id !== expectedActor) return { message: "Учётная запись изменилась. Откройте корзину заново." };
  const result = await placeOrder(actor, form);
  if (typeof result !== "string") return { href: sectionHref(historySection, { order: result.id }) };
  return { message: result === "quote-changed" ? cartFeedback[result] : "Проверьте состав корзины и данные заказа." };
}

async function cartAction(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  if (form.has("repeat")) {
    const cart = await repeatOrder(actor, form.get("repeat"));
    redirect(sectionHref("cart", { cart }, "cart-title"));
  }
  const state = form.has("request") ? await placeOrder(actor, form) : await changeCart(actor, form);
  if (typeof state !== "string") redirect(sectionHref(historySection, { order: state.id }));
  redirect(sectionHref("cart", { cart: state }, "cart-title"));
}

async function orderAction(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const status = await changeOrder(actor, form);
  const from = form.get("from") === "orders" ? "orders" : "cart";
  const filter = readOrderFilter(form.get("filter"), actor.role === "staff" ? "active" : "all");
  const order = form.has("focused") ? String(form.get("order")) : undefined;
  redirect(sectionHref(from, { [from]: status, ...(order ? { order } : {}), ...orderPage(form.get("page"), form.get("number")), filter }, `${from}-title`));
}

async function changeFromMenu(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  if (await changeCart(actor, form) !== "changed") redirect(sectionHref("cart", { cart: "unavailable" }));
  // Refresh the current menu, including its total, without losing the search, page or scroll.
  revalidatePath("/");
}

export function CatalogCartButton({ item, quantity, detail }: { item: CatalogItem; quantity: number; detail?: boolean }) {
  return <form className={styles.form} action={changeFromMenu}>
    <input type="hidden" name="item" value={item.id} />
    {quantity ? <div className={styles.stepper} role="group" aria-label={item.name}>
      <button type="submit" name="quantity" value="subtract" className={styles.secondaryAction}
        aria-label={`Уменьшить количество · ${item.name}`}>−</button>
      <output aria-label="В корзине">{quantity}</output>
      <button type="submit" name="quantity" value="add" className={styles.secondaryAction}
        disabled={quantity >= Math.min(99, item.in_stock)} aria-label={`Увеличить количество · ${item.name}`}>+</button>
    </div> : <button type="submit" name="quantity" value="add" className={detail ? undefined : commerce.add}
      aria-label={`В корзину · ${item.name}`}>{detail ? `Добавить за ${rubles.format(item.price_minor / 100)}` : "В корзину"}</button>}
  </form>;
}

const orderStatus = { submitted: "Принят", ready: "Готов к выдаче", collected: "Выдан", cancelled: "Отменён" };


function OrderAction({ order, from, cancel, filter, focused, back }: { back?: OrderPage; focused?: boolean; order: Order; from: "orders" | "cart"; cancel?: boolean; filter?: OrderFilter }) {
  return <form className={styles.form} action={orderAction}>
    <input type="hidden" name="order" value={order.id} />
    <input type="hidden" name="status" value={order.status} />
    <input type="hidden" name="from" value={from} />
    {back && <><input type="hidden" name="page" value={back.page} /><input type="hidden" name="number" value={back.number} /></>}
    {focused && <input type="hidden" name="focused" value="1" />}
    {filter && <input type="hidden" name="filter" value={filter} />}
    <button type="submit" name="intent" value={cancel ? "cancel" : "advance"}
      className={cancel ? styles.secondaryAction : undefined}>
      {cancel ? "Подтвердить отмену" : order.status === "submitted" ? "Готов к выдаче" : "Выдать заказ"}
    </button>
  </form>;
}

function needsPayment(order: Order) {
  return payments && order.status !== "cancelled" && Number(order.total_minor) > 0 && !order.paid;
}

export async function ActiveOrders({ actor }: ModuleViewProps) {
  if (actor.role !== "customer") return null;
  const orders = await listOrders(actor, "active");
  if (!orders.length) return null;
  return <section aria-label="Текущие заказы" className={commerce.active}>
    {orders.slice(0, 2).map(order => <Link key={order.id} prefetch={false}
      href={sectionHref(historySection, { order: order.id })}>
      <strong>{orderStatus[order.status]} · № {order.id.slice(0, 8)}</strong>
      <span>{needsPayment(order) ? "К оплате" : order.paid ? "Оплачено" : "Сумма"} · {rubles.format(Number(order.total_minor) / 100)} →</span>
    </Link>)}
    {orders.length > 2 && <Link href={sectionHref(historySection)} prefetch={false}>Все заказы</Link>}
  </section>;
}

function OrderPayment({ order, customer }: { order: Order; customer: boolean }) {
  const collect = !customer && !order.paid && order.status === "ready";
  return <Link className={collect || (customer && !order.paid) ? styles.primary : styles.scheduleLink}
    href={sectionHref("payments", { kind: "order", subject: order.id })} prefetch={false}>
    {order.paid ? "Оплачено · Детали" : collect ? "Принять оплату" : customer ? "Перейти к оплате" : "К оплате"}
    {!order.paid && ` · ${rubles.format(Number(order.total_minor) / 100)}`}
  </Link>;
}

function orderPage(rawPage: unknown, rawNumber: unknown) {
  const page = typeof rawPage === "string" && /^[1-9]\d{0,6}$/.test(rawPage) ? rawPage : "1";
  const number = typeof rawNumber === "string" ? rawNumber.trim().replace(/^№\s*/, "").toLowerCase().slice(0, 16) : "";
  return { page, number };
}
type OrderPage = ReturnType<typeof orderPage>;

const commonFilters = [["all", "Все"], ["active", "В работе"], ["collected", "Завершённые"], ["cancelled", "Отменённые"]] as const;
const staffFilters = [["active", "Очередь"], ["submitted", "Приняты"], ["ready", "К выдаче"], ["closed", "Завершённые"]] as const;

export async function OrderArchive({ actor, query, from, focused, Notification }: ModuleViewProps & {
  from: "orders" | "cart"; focused?: string; Notification?: ModuleTransactionControl;
}) {
  if (focused !== undefined) return <OrderList focused orders={await listOrders(actor, "all", focused)}
    actor={actor} from={from} Notification={Notification} />;
  const staff = actor.role === "staff";
  const options: ReadonlyArray<readonly [OrderFilter, string]> = staff ? staffFilters : commonFilters;
  const requested = readOrderFilter(query.filter, staff ? "active" : "all");
  const filter = options.some(([value]) => value === requested) ? requested : options[0][0];
  const back = orderPage(query.page, query.number);
  const page = Number(back.page);
  const number = back.number;
  const valid = !number || /^[0-9a-f]{4,8}$/.test(number);
  const rows = valid ? await listOrders(actor, number ? "all" : filter, undefined,
    { offset: (page - 1) * orderPageSize, number }) : [];
  const url = (n: number) => sectionHref(from, { filter, number, page: String(n) });
  return <>
    {!number && <WorkflowFilters section={from} parameter="filter" current={filter} options={options} label="Статус заказа" />}
    <form className={styles.orderSearch} method="get" action="/" role="search" aria-label="Поиск заказов">
      <input type="hidden" name="section" value={from} />
      <input type="hidden" name="filter" value={filter} />
      <input key={number} type="search" name="number" aria-label="Номер заказа" placeholder="Номер заказа"
        defaultValue={number} maxLength={16} autoCapitalize="none" spellCheck={false} />
      <button type="submit" className={styles.secondary}>Найти</button>
    </form>
    {number && <p>Поиск по всем статусам · <Link href={sectionHref(from, { filter })} prefetch={false}>Сбросить</Link></p>}
    {!valid ? <p role="status">Введите от 4 до 8 первых символов номера заказа.</p>
      : !rows.length && number ? <p role="status">Заказ не найден. Проверьте номер.</p>
      : <OrderList orders={rows.slice(0, orderPageSize)} actor={actor} from={from} filter={filter} back={back} Notification={Notification} />}
    {!rows.length && !number && actor.role === "customer" && from === "orders" &&
      <Link className={styles.primary} href={sectionHref("catalog")}>Перейти в каталог</Link>}
    {(page > 1 || rows.length > orderPageSize) && <nav className={styles.pagination} aria-label="Страницы заказов">
      {page > 1 && <Link href={url(page - 1)} prefetch={false}>Назад</Link>}
      {rows.length > orderPageSize && <Link href={url(page + 1)} prefetch={false}>Дальше</Link>}
    </nav>}
  </>;
}

function OrderList({ orders, actor, from, filter, Notification, focused, back }: {
  back?: OrderPage;
  focused?: boolean;
  orders: Order[]; actor: ModuleActor; from: "orders" | "cart"; filter?: OrderFilter; Notification?: ModuleTransactionControl;
}) {
  if (!orders.length) return <p className={styles.empty}>{focused ? "Заказ недоступен." : filter === "active" ? "Нет заказов в работе."
    : filter && filter !== "all" ? "В этом разделе пока нет заказов." : "Заказов пока нет."}</p>;
  return <ul className={styles.list}>{orders.map(order => <li key={order.id} className={styles.item}>
    <header className={styles.itemHeader}>
      <div><h3>Заказ № {order.id.slice(0, 8)}</h3><LocalTime iso={order.created_at.toISOString()} /></div>
      <WorkStatus tone={order.status === "ready" ? "done" : order.status === "submitted" ? "active" : "neutral"}>{orderStatus[order.status]}</WorkStatus>
    </header>
    {order.status === "submitted" && <p className={styles.nextAction}>{actor.role === "customer"
      ? "Заказ принят. Здесь появится отметка, когда его можно забрать."
      : "Соберите заказ и отметьте его готовым к выдаче."}</p>}
    {order.status === "ready" && <p className={styles.nextAction}>{actor.role === "customer"
      ? "Можно забирать. Назовите номер заказа при получении."
      : needsPayment(order) && !order.paid ? "Сначала примите оплату, затем выдайте заказ." : "Сверьте номер и передайте заказ гостю."}</p>}
    {order.preferred_time && <p><strong>Пожелание по времени</strong> · {order.preferred_time}</p>}
    {order.note && <p><strong>Комментарий</strong> · {order.note}</p>}
    <ul className={styles.lines}>{order.names.map((name, index) => <li key={index}>{name}</li>)}</ul>
    <p className={styles.summaryLine}><span>Сумма заказа</span><strong>{rubles.format(Number(order.total_minor) / 100)}</strong></p>
    {actor.role === "customer" && order.status === "collected" && <form className={styles.form} action={cartAction}>
      <button type="submit" name="repeat" value={order.id} className={styles.secondaryAction}>Снова добавить в корзину</button>
    </form>}
    {(needsPayment(order) || order.paid) && <div className={commerce.payment}>
      <OrderPayment order={order} customer={actor.role === "customer"} />
    </div>}
    {actor.role !== "customer" && (order.status === "submitted" || (order.status === "ready" && !needsPayment(order))) &&
      <OrderAction back={back} focused={focused} order={order} from={from} filter={filter} />}
    {!order.paid && (order.status === "submitted" || (order.status === "ready" && actor.role !== "customer")) &&
      <Editor label="Отменить заказ" title={`Отменить заказ № ${order.id.slice(0, 8)}?`}>
        <p>Товары из заказа снова появятся в наличии.</p>
        <OrderAction back={back} focused={focused} order={order} from={from} filter={filter} cancel />
      </Editor>}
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
  repeated: "Позиции добавлены. Проверьте корзину и подтвердите новый заказ.",
  "repeat-changed": "Название или цена изменились. Проверьте актуальные позиции и сумму перед заказом.",
  "repeat-unavailable": "Этот состав сейчас недоступен. Выберите позиции заново.",
  "cart-not-empty": "В корзине уже есть позиции. Мы сохранили ваш выбор. Повторить прошлый заказ можно в пустую корзину.",
  "quote-changed": "Состав, цена или наличие изменились. Заказ не отправлен. Проверьте обновлённую сумму и оформите заказ ещё раз.",
};

export async function CartSection({ actor, query, hasOrderHistory, hasPayments, Notification }:
  ModuleViewProps & { hasOrderHistory?: boolean; hasPayments?: boolean; Notification?: ModuleTransactionControl }) {
  const status = typeof query.cart === "string" && Object.hasOwn(cartFeedback, query.cart) ? cartFeedback[query.cart] : undefined;
  const customer = actor.role === "customer";
  if (!hasOrderHistory && typeof query.order === "string") {
    return <section className={styles.section} aria-labelledby="cart-title">
      <h2 id="cart-title">Самовывоз</h2>
      <Link className={styles.secondary} href={sectionHref("cart")} prefetch={false}>К списку</Link>
      <OrderFeedback status={query.cart} />
      <OrderArchive focused={query.order} actor={actor} query={query} from="cart" Notification={Notification} />
    </section>;
  }
  const cart = customer ? await loadCart(actor) : null;

  return <section className={styles.section} aria-labelledby="cart-title">
    <h2 id="cart-title">{customer ? "Корзина" : "Заказы на самовывоз"}</h2>
    {status ? <p role="status">{status}</p> : query.cart === "unavailable" && customer
      ? <p role="status">Не получилось изменить корзину. Проверьте доступное количество.</p> : <OrderFeedback status={query.cart} />}
    {cart && cart.lines.length > 0 && <Link className={styles.scheduleLink} href={sectionHref("catalog")} prefetch={false}>
      {cafe ? "Добавить из меню" : "Добавить из каталога"}
    </Link>}
    {cart && (cart.lines.length ? <>
      <ul className={styles.list}>{cart.lines.map(line => <li key={line.id} className={styles.item}>
        <header className={styles.itemHeader}>
          <div><h3>{line.name}</h3><p>{rubles.format(line.price_minor / 100)} за шт.</p></div>
          <strong>{rubles.format(line.price_minor * line.quantity / 100)}</strong>
        </header>
        {(!line.visible || line.in_stock < line.quantity) && <p className={styles.lineWarning}>
          {line.visible && line.in_stock > 0 ? `Доступно ${line.in_stock} шт. Уменьшите количество.` : "Позиция недоступна. Уберите её из корзины."}
        </p>}
        <form className={`${styles.form} ${styles.quantityForm}`} action={cartAction}>
          <input type="hidden" name="item" value={line.id} />
          <div className={styles.stepper} role="group" aria-label={`Количество: ${line.name}`}>
            <button type="submit" name="quantity" value="subtract" className={styles.secondaryAction} aria-label="Уменьшить количество">−</button>
            <output aria-label="Количество">{line.quantity}</output>
            <button type="submit" name="quantity" value="add" className={styles.secondaryAction} aria-label="Увеличить количество"
              disabled={!line.visible || line.quantity >= Math.min(99, line.in_stock)}>+</button>
          </div>
          <button type="submit" name="quantity" value="remove" className={styles.secondaryAction}>Убрать</button>
        </form>
      </li>)}</ul>
      <Checkout request={randomUUID()} quote={cart.quote} available={cart.available} amount={cart.amount}
        cafe={cafe} hasPayments={Boolean(hasPayments)} fallbackAction={cartAction} submitAction={submitOrder.bind(null, actor.id)} />
    </> : <div className={styles.empty}>
      <ShoppingBag aria-hidden="true" /><strong>Корзина пока пуста</strong>
      <Link className={styles.primary} href={sectionHref("catalog")} prefetch={false}>
      {cafe ? "Выбрать из меню" : "Выбрать товары в каталоге"}
    </Link></div>)}
    {hasOrderHistory ? <p><Link className={styles.scheduleLink} href={sectionHref("orders")} prefetch={false}>Открыть список заказов</Link></p>
      : <OrderArchive actor={actor} query={query} from="cart" Notification={Notification} />}
  </section>;
}
