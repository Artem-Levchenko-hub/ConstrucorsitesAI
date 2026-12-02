"use client";

import { useState } from "react";
import { ArrowDownRight, ArrowRight, CalendarDays, Check, ChevronRight, Minus, Plus, ShoppingBag } from "lucide-react";
import { composerRoles, type ComposerRole, type ModuleId, type PresetId, type compileComposition } from "@/lib/max-composer";
import { demoCart, demoOrderStatus, demoPresets, demoTimes, formatDemoPrice, type DemoBooking, type DemoOrder } from "@/lib/max-composer-demo";
import styles from "./max-module-composer.module.css";

const roleLabel = { customer: "Клиент", staff: "Сотрудник", admin: "Админ" } satisfies Record<ComposerRole, string>;
const roleTitle = { customer: "Главная", staff: "Моя смена", admin: "Сегодня" };
const roleModuleLabel = { customer: "Разделы клиента", staff: "Разделы сотрудника", admin: "Разделы администратора" };

type Props = {
  preset: PresetId;
  composition: ReturnType<typeof compileComposition>;
};

export function MaxModulePreview({ preset, composition }: Props) {
  const [role, setRole] = useState<ComposerRole>("customer");
  const [selected, setSelected] = useState<ModuleId | "home">("home");
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [orders, setOrders] = useState<DemoOrder[]>([]);
  const [bookings, setBookings] = useState<DemoBooking[]>([]);
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [time, setTime] = useState<string | null>(null);
  const [dayClosed, setDayClosed] = useState(false);
  const [answer, setAnswer] = useState(false);
  const [assistantRole, setAssistantRole] = useState("Помощник по заказам и услугам");
  const [notice, setNotice] = useState("");

  const demo = demoPresets[preset];
  const isCustomer = role === "customer";
  const isAdmin = role === "admin";
  const has = (id: ModuleId) => composition.selectedModules.some(module => module.id === id);
  const visible = composition.selectedModules.filter(module => isCustomer || module.id !== "cart" || !has("orders"));
  const active = visible.find(module => module.id === selected);
  function viewLabel(module: typeof visible[number]) {
    return module.id === "catalog" && preset === "cafe" && role !== "staff" ? "Меню" : module.views[role];
  }
  const preferred: ModuleId[] = isCustomer ? ["catalog", "booking", "assistant"] : isAdmin
    ? ["analytics", "orders", "booking"] : ["orders", "cart", "booking"];
  const primary = preferred.map(id => visible.find(module => module.id === id)).find(Boolean) ?? visible[0];
  const cart = demoCart(demo.items, quantities).filter(item => !unavailable.includes(item.id));
  const count = cart.reduce((sum, item) => sum + item.quantity, 0);
  const subtotal = cart.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const receipts = [
    ...(has("cart") ? orders.map(order => ({ ...order, kind: "order" as const })) : []),
    ...(has("booking") ? bookings.map(booking => ({ ...booking, kind: "booking" as const })) : []),
  ];
  const revenue = receipts.filter(entry => entry.paid).reduce((sum, entry) => sum + entry.total, 0);

  function navigate(module: ModuleId | "home") {
    setSelected(module);
    setNotice("");
  }

  function changeQuantity(id: string, delta: number) {
    setQuantities(current => ({ ...current, [id]: Math.max(0, Math.min(20, (current[id] ?? 0) + delta)) }));
  }

  function placeOrder() {
    if (!count) return;
    setOrders(current => [...current, { id: current.length + 1, name: cart.map(item => item.name).join(", "), total: subtotal, status: "accepted", paid: false }]);
    setQuantities({});
    if (has("payments")) navigate("payments");
    else if (has("orders")) navigate("orders");
    setNotice("Тестовый заказ принят.");
  }

  function advanceOrder(order: DemoOrder) {
    setOrders(current => current.map(entry => entry.id === order.id ? { ...entry,
      status: entry.status === "accepted" ? "ready" : "completed" } : entry));
  }

  function reserve() {
    if (!time || dayClosed || bookings.some(booking => booking.time === time)) return;
    setBookings(current => [...current, { id: current.length + 1, time, name: demo.bookingName,
      total: preset === "beauty" ? demo.items[0].price : 0, paid: false, done: false }]);
    setTime(null);
    setNotice("Тестовая запись подтверждена.");
  }

  function markPaid(kind: "order" | "booking", id: number) {
    if (kind === "order") setOrders(current => current.map(order => order.id === id ? { ...order, paid: true } : order));
    else setBookings(current => current.map(booking => booking.id === id ? { ...booking, paid: true } : booking));
    setNotice("Демо-платёж отмечен оплаченным.");
  }

  return <section className={styles.preview} aria-labelledby="module-preview-title" data-preset={preset}>
    <div className={styles.previewHeader}>
      <div><h2 id="module-preview-title">Предпросмотр</h2><p>Интерактивное демо на тестовых данных</p></div>
      <div className={styles.roleTabs} role="group" aria-label="Роль в предпросмотре">
        {composerRoles.map(option => <button key={option} type="button" aria-pressed={role === option}
          onClick={() => { setRole(option); navigate("home"); }}>{roleLabel[option]}</button>)}
      </div>
    </div>
    <div className={styles.canvas}>
      <div className={styles.miniApp}>
        <header className={styles.appBar}><button type="button" onClick={() => navigate("home")}>{demo.title}</button>{isCustomer && has("cart") && (
          <button type="button" aria-label={`Корзина, товаров ${count}`} onClick={() => navigate("cart")}>
            <ShoppingBag aria-hidden="true" />{count > 0 && <span>{count}</span>}
          </button>
        )}</header>
        <div className={styles.appBody}>
          {active ? <h3>{viewLabel(active)}</h3> : <>
            <div className={styles.appIntro}>
              <ArrowDownRight aria-hidden="true" />
              <strong>{isCustomer ? demo.title : roleTitle[role]}</strong>
              <p>{isCustomer ? demo.description : isAdmin ? "Обзор работы приложения." : "Задачи текущей смены."}</p>
              {primary && <button className={styles.previewPrimary} type="button" onClick={() => navigate(primary.id)}>
                {viewLabel(primary)}<ArrowRight aria-hidden="true" />
              </button>}
            </div>
            {visible.length > 0 ? <div className={styles.demoShortcuts}>
              {visible.map(module => <button key={module.id} type="button" onClick={() => navigate(module.id)}>
                {viewLabel(module)}<ChevronRight aria-hidden="true" />
              </button>)}
            </div> : <p>Подключите модуль, чтобы увидеть его экран.</p>}
          </>}
          {active?.id === "catalog" && <ul className={styles.demoList}>
            {demo.items.map(item => <li key={item.id}>
              <span><strong>{item.name}</strong><small>{unavailable.includes(item.id) ? "Нет в наличии" : item.detail}</small></span>
              <span className={styles.demoActions}><strong>{formatDemoPrice(item.price)}</strong>
                {isAdmin && <button type="button" onClick={() => setUnavailable(current => current.includes(item.id)
                  ? current.filter(id => id !== item.id) : [...current, item.id])}>{unavailable.includes(item.id) ? "Показать" : "Скрыть"}</button>}
                {isCustomer && has("cart") && !unavailable.includes(item.id) && <button type="button" className={styles.demoIcon}
                  aria-label={`Добавить «${item.name}»`} onClick={() => changeQuantity(item.id, 1)}><Plus aria-hidden="true" /></button>}
              </span>
            </li>)}
          </ul>}
          {active?.id === "cart" && (isCustomer ? <>
            {cart.length ? <><ul className={styles.demoList}>{cart.map(item => <li key={item.id}>
              <span><strong>{item.name}</strong><small>{formatDemoPrice(item.price)}</small></span>
              <span className={styles.demoActions}><button type="button" className={styles.demoIcon} aria-label={`Убрать «${item.name}»`}
                onClick={() => changeQuantity(item.id, -1)}><Minus aria-hidden="true" /></button><strong>{item.quantity}</strong>
                <button type="button" className={styles.demoIcon} aria-label={`Добавить «${item.name}»`}
                  onClick={() => changeQuantity(item.id, 1)}><Plus aria-hidden="true" /></button></span>
            </li>)}</ul><button className={styles.previewPrimary} type="button" onClick={placeOrder}>
              Оформить заказ <strong>{formatDemoPrice(subtotal)}</strong></button></>
              : <p>Корзина пока пуста. Добавьте товар в каталоге.</p>}
          </> : <OrderList orders={isAdmin ? orders : orders.filter(order => order.status !== "completed")} advance={advanceOrder} />)}
          {active?.id === "orders" && <OrderList orders={orders} advance={isCustomer ? undefined : advanceOrder} />}
          {active?.id === "booking" && <>
            {isAdmin && <label className={styles.demoSetting}><input type="checkbox" checked={!dayClosed}
              onChange={event => setDayClosed(!event.target.checked)} /> Принимать записи на сегодня</label>}
            {isCustomer && <><p className={styles.bookingLine}><CalendarDays aria-hidden="true" />{demo.bookingName}</p>
              <div className={styles.timeOptions}>{demoTimes.map(slot => <button type="button" key={slot} aria-pressed={time === slot}
                disabled={dayClosed || bookings.some(booking => booking.time === slot)} onClick={() => setTime(slot)}>{slot}</button>)}</div>
              <button type="button" className={styles.previewPrimary} disabled={!time || dayClosed} onClick={reserve}>Подтвердить запись <ArrowRight aria-hidden="true" /></button></>}
            {bookings.length > 0 && <ul className={styles.demoList}>{bookings.map(booking => <li key={booking.id}>
              <span><strong>{booking.name}</strong><small>{booking.time} · {booking.done ? "Завершена" : "Подтверждена"}</small></span>
              {!isCustomer && !booking.done && <button type="button" onClick={() => setBookings(current => current.map(entry =>
                entry.id === booking.id ? { ...entry, done: true } : entry))}>Завершить</button>}</li>)}</ul>}
            {!isCustomer && !bookings.length && <p>Записи появятся здесь после подтверждения клиентом.</p>}
          </>}
          {active?.id === "payments" && <>
            {isAdmin && <p>{composition.selectedIntegrations.some(integration => integration.id === "yookassa")
              ? "Выбрана ЮKassa. Для реальных платежей нужны настройки магазина." : "Подключение онлайн-оплаты можно выбрать в интеграциях."}</p>}
            {receipts.length ? <ul className={styles.demoList}>{receipts.map(entry => <li key={`${entry.kind}:${entry.id}`}>
              <span><strong>{entry.kind === "order" ? `Заказ №${entry.id}` : entry.name}</strong><small>{entry.paid ? "Оплачен" : "Ожидает оплаты"}</small></span>
              <span className={styles.demoActions}><strong>{formatDemoPrice(entry.total)}</strong>{isCustomer && !entry.paid && entry.total > 0
                && <button type="button" onClick={() => markPaid(entry.kind, entry.id)}>Демо-оплата</button>}</span></li>)}</ul>
              : <p>Платёж появится после тестового заказа или записи.</p>}
          </>}
          {active?.id === "analytics" && (has("cart") || has("booking") || has("payments") ? <dl className={styles.previewStats}>
            {has("cart") && <div><dt>{isCustomer ? "Мои заказы" : "Заказы за смену"}</dt><dd>{orders.length}</dd></div>}
            {has("booking") && <div><dt>{isCustomer ? "Мои записи" : "Записи за смену"}</dt><dd>{bookings.length}</dd></div>}
            {has("payments") && <div><dt>{isCustomer ? "Мои оплаты" : "Оплачено за смену"}</dt><dd>{formatDemoPrice(revenue)}</dd></div>}
          </dl> : <p>Показатели появятся после подключения модулей с заказами, записями или оплатой.</p>)}
          {active?.id === "assistant" && (isAdmin ? <>
            <label className={styles.demoSetting}>Роль помощника<input value={assistantRole}
              onChange={event => setAssistantRole(event.target.value)} maxLength={180} /></label>
            <p>После установки владелец выбирает провайдера, добавляет ключ и задаёт инструкцию для ответов.</p>
          </> : <>
            <p>{isCustomer ? assistantRole : "Откройте пример диалога, чтобы проверить формулировку."}</p>
            <button type="button" className={styles.previewPrimary} onClick={() => setAnswer(true)}>Показать пример диалога <ChevronRight aria-hidden="true" /></button>
            {answer && <p className={styles.demoMessage}>Выберите раздел в меню. Если вы ещё не оформили заказ или запись, начать можно с каталога.</p>}
          </>)}
          {notice && <p className={styles.demoNotice} role="status"><Check aria-hidden="true" />{notice}</p>}
        </div>
        {visible.length > 0 && <nav aria-label={roleModuleLabel[role]} className={styles.previewModules}>
          <button type="button" aria-pressed={!active} onClick={() => navigate("home")}>{roleTitle[role]}</button>
          {visible.map(module => <button key={module.id} type="button" aria-pressed={active?.id === module.id}
            onClick={() => navigate(module.id)}>{viewLabel(module)}</button>)}
        </nav>}
      </div>
    </div>
  </section>;
}

function OrderList({ orders, advance }: { orders: DemoOrder[]; advance?: (order: DemoOrder) => void }) {
  return orders.length ? <ul className={styles.demoList}>{orders.map(order => <li key={order.id}>
    <span><strong>Заказ №{order.id} · {demoOrderStatus[order.status]}</strong><small>{order.name} · {formatDemoPrice(order.total)}</small></span>
    {advance && order.status !== "completed" && <button type="button" onClick={() => advance(order)}>
      {order.status === "accepted" ? "Готов к выдаче" : "Выдать"}</button>}
  </li>)}</ul> : <p>Тестовых заказов пока нет.</p>;
}
