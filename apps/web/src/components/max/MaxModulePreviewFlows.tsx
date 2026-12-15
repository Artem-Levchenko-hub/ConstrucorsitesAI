import { useState } from "react";
import { ArrowRight, CalendarDays, ChevronRight, Minus, Plus } from "lucide-react";
import { demoOrderStatus, demoTimes, formatDemoPrice, previewQuantityLimit,
  type DemoBooking, type DemoItem, type DemoOrder } from "@/lib/max-composer-demo";
import type { ModuleId } from "@/lib/max-composer";
import styles from "./max-module-composer.module.css";

export function Quantity({ item, count, change }: {
  item: DemoItem; count: number; change: (item: DemoItem, delta: number) => void;
}) {
  return <span className={styles.quantity} data-visual-quantity="">
    {count > 0 && <>
      <button type="button" aria-label={`Убрать «${item.name}»`} onClick={() => change(item, -1)}><Minus aria-hidden="true" /></button>
      <strong aria-live="polite">{count}</strong>
    </>}
    <button type="button" data-visual-primary={count === 0 ? "" : undefined}
      aria-label={`Добавить «${item.name}»`} disabled={count >= previewQuantityLimit(item)}
      onClick={() => change(item, 1)}>{count ? <Plus aria-hidden="true" /> : "В корзину"}</button>
  </span>;
}

export function OrderList({ orders, advance, pay, cancel, empty = "Тестовых заказов пока нет." }: {
  orders: DemoOrder[];
  advance?: (order: DemoOrder) => void;
  pay?: (order: DemoOrder) => void;
  cancel?: (order: DemoOrder) => void;
  empty?: string;
}) {
  const [confirm, setConfirm] = useState<number | null>(null);
  return orders.length ? <ul className={`${styles.demoList} ${styles.queue}`}>{orders.map(order => {
    const cancelled = order.status === "cancelled";
    const due = !cancelled && pay && !order.paid && order.total > 0;
    const paymentStatus = !cancelled && pay && (order.paid ? "Оплачен" : order.total > 0 ? "К оплате" : undefined);
    return <li key={order.id} data-visual-card="">
      <div className={styles.queueTop}><strong>Заказ №{order.id}</strong>
        <span data-visual-status="">{demoOrderStatus[order.status]}</span>
      </div>
      <span>{order.name}</span>
      {order.pickup && <small>Желаемое время · {order.pickup}</small>}
      {order.comment && <small>{order.comment}</small>}
      <small><span data-visual-price="">{formatDemoPrice(order.total)}</span>
        {paymentStatus && <> · <span data-visual-status="">{paymentStatus}</span></>}
      </small>
      {due && (!advance || order.status === "ready") && <button type="button" className={styles.previewPrimary} data-visual-primary=""
        onClick={() => pay(order)}>{advance ? "Принять оплату" : `Демо-оплата · ${formatDemoPrice(order.total)}`}</button>}
      {advance && !cancelled && order.status !== "completed" && !(due && order.status === "ready") &&
        <button type="button" className={styles.previewPrimary} data-visual-primary="" onClick={() => advance(order)}>
          {order.status === "accepted" ? "Готов к выдаче" : "Выдать заказ"}<ArrowRight aria-hidden="true" />
        </button>}
      {cancel && !order.paid && (order.status === "accepted" || (advance && order.status === "ready")) &&
        (confirm === order.id ? <>
          <strong>Отменить заказ №{order.id}?</strong>
          <button type="button" onClick={() => setConfirm(null)}>Оставить заказ</button>
          <button type="button" onClick={() => { cancel(order); setConfirm(null); }}>Подтвердить отмену</button>
        </> : <button type="button" onClick={() => setConfirm(order.id)}>Отменить заказ</button>)}
    </li>;
  })}</ul> : <p>{empty}</p>;
}

type BookingActions = {
  pay?: (id: number) => void;
  move?: (id: number, time: string) => void;
  times?: string[];
};

function MoveVisit({ booking, times, move }: {
  booking: DemoBooking; times: string[]; move: NonNullable<BookingActions["move"]>;
}) {
  const [time, setTime] = useState("");
  const [moving, setMoving] = useState(false);
  if (!moving) return <button type="button" onClick={() => setMoving(true)}>Перенести</button>;
  return <div>
    <strong>Выберите новое время</strong>
    {times.length ? <>
      <div className={styles.timeOptions}>{times.map(slot =>
        <button type="button" key={slot} aria-pressed={time === slot} onClick={() => setTime(slot)}>{slot}</button>)}</div>
      {times.includes(time) && <button type="button" onClick={() => move(booking.id, time)}>Перенести на {time}</button>}
    </> : <p>Другого времени пока нет. Ваша бронь сохранена.</p>}
    <button type="button" onClick={() => { setMoving(false); setTime(""); }}>Оставить прежнее время</button>
  </div>;
}

export function BookingList({ bookings, finish, cancel, pay, move, times }: BookingActions & {
  bookings: DemoBooking[]; finish?: (id: number) => void; cancel?: (id: number) => void;
}) {
  const [confirm, setConfirm] = useState<number | null>(null);
  return <ul className={`${styles.demoList} ${styles.queue}`}>{bookings.map(booking => <li key={booking.id} data-visual-card="">
    <div className={styles.queueTop}><strong>{booking.time}</strong>
      <span data-visual-status={booking.cancelled ? undefined : ""}>{booking.cancelled ? "Отменена" : booking.done ? "Завершена" : "Подтверждена"}</span>
    </div>
    <span>{booking.name}</span>
    {!booking.done && !booking.cancelled && <>
      {pay && booking.total > 0 && (booking.paid ? <small><span data-visual-status="">Оплачено</span> · <span data-visual-price="">{formatDemoPrice(booking.total)}</span></small>
        : <button type="button" data-visual-primary="" onClick={() => pay(booking.id)}>{finish ? "Принять оплату" : "Демо-оплата"} · {formatDemoPrice(booking.total)}</button>)}
      {move && times && !booking.paid && <MoveVisit key={booking.time} booking={booking} times={times} move={move} />}
      {finish && (!pay || !booking.total || booking.paid) && <button type="button" className={styles.previewPrimary} data-visual-primary="" onClick={() => finish(booking.id)}>Завершить визит</button>}
      {cancel && !booking.paid && (confirm === booking.id ? <>
        <strong>Отменить бронь на {booking.time}?</strong>
        <button type="button" onClick={() => setConfirm(null)}>Оставить бронь</button>
        <button type="button" onClick={() => { cancel(booking.id); setConfirm(null); }}>Да, отменить</button>
      </> : <button type="button" onClick={() => setConfirm(booking.id)}>Отменить бронь</button>)}
    </>}
  </li>)}</ul>;
}

export function PreviewReservation({ children, cafe, ready, bookings, closed, service, reserve, cancel, mine, setMine, pay, move }: BookingActions & {
  children: React.ReactNode; cafe: boolean; ready: boolean;
  mine: boolean; setMine: (value: boolean) => void;
  bookings: DemoBooking[]; closed: boolean; service?: DemoItem;
  reserve: (time: string, guests: number) => void; cancel: (id: number) => void;
}) {
  const name = service?.name ?? (cafe ? "Столик у окна" : "Визит");
  const [guests, setGuests] = useState(2);
  const [slot, setSlot] = useState<string | null>(null);
  const available = closed ? [] : demoTimes.filter(time => !bookings.some(b => b.time === time && !b.cancelled));
  const valid = slot && available.includes(slot);
  return <>
    <div className={styles.timeOptions} role="group" aria-label="Бронирование">
      <button type="button" aria-pressed={!mine} onClick={() => setMine(false)}>Выбрать время</button>
      <button type="button" aria-pressed={mine} onClick={() => setMine(true)}>{cafe ? "Мои брони" : "Мои записи"}</button>
    </div>
    {mine ? bookings.length ? <BookingList bookings={bookings} cancel={cancel} move={move} times={available} pay={pay} /> : <p>У вас пока нет броней.</p> : <>
      {children}
      {ready && <><p className={styles.bookingLine}><CalendarDays aria-hidden="true" />{name}</p>
      {cafe && !service && <div className={styles.timeOptions} role="group" aria-label="Сколько гостей">
        {[1, 2, 3, 4].map(n => <button type="button" key={n} aria-pressed={n === guests}
          onClick={() => setGuests(n)}>{n} {n === 1 ? "гость" : "гостя"}</button>)}
      </div>}
      <strong>Сегодня · пример расписания</strong>
      {available.length ? <div className={styles.slotList} data-visual-card="">{available.map(time =>
        <button type="button" key={time} aria-pressed={time === slot} aria-label={time} onClick={() => setSlot(time)}>
          <time>{time}</time><span><strong>{name}</strong><small data-visual-price={service ? "" : undefined}
            data-visual-status={!service && !cafe ? "" : undefined}>{service ? formatDemoPrice(service.price) : cafe ? `Гостей · ${guests}` : "Свободно"}</small></span>
        </button>)}</div>
        : <p>Свободного времени пока нет.</p>}
      {slot && !valid && <p role="status">Это время больше недоступно.</p>}
      {slot && valid && <div className={styles.review} data-visual-card="" data-visual-form="">
        <strong>Проверьте бронь</strong>
        <p>{name} · сегодня в {slot} · {service ? <span data-visual-price="">{formatDemoPrice(service.price)}</span> : cafe ? "гостей " + guests : "визит"}</p>
        <button className={styles.previewPrimary} type="button" data-visual-primary="" data-visual-form-action="" onClick={() => {
          reserve(slot, guests); setSlot(null); setMine(true);
        }}>{cafe ? "Забронировать" : "Подтвердить запись"}</button>
      </div>}</>}
    </>}
  </>;
}

export function CafeOverview({ catalog, empty, booking, payments, orders, bookings, revenue, navigate, manageHref, catalogHref = manageHref }: {
  catalog: boolean; empty: boolean; booking: boolean; payments: boolean; orders?: DemoOrder[];
  bookings: DemoBooking[]; revenue: number; navigate: (page: ModuleId) => void; manageHref?: string; catalogHref?: string;
}) {
  const reservations = bookings.filter(b => !b.cancelled);
  const orderCount = orders?.filter(order => order.status !== "cancelled").length ?? 0;
  const activity = orderCount > 0 || reservations.length > 0;
  return <>
    {catalog && empty && <div className={styles.review} data-visual-card="">
      <strong>Наполните меню</strong><p>У гостей пока нет доступных позиций.</p>
      {catalogHref && <a className={styles.previewPrimary} data-visual-primary="" href={catalogHref}>Добавить первую позицию<ArrowRight aria-hidden="true" /></a>}
    </div>}
    {activity ? <>
      <h5>За время предпросмотра</h5>
      <div className={styles.summaryRows}>
        {orders && <button type="button" onClick={() => navigate("cart")}>Заказы<strong>{orderCount}</strong></button>}
        {booking && <button type="button" onClick={() => navigate("booking")}>Брони<strong>{reservations.length}</strong></button>}
        {payments && <button type="button" onClick={() => navigate("payments")}>Оплачено<strong data-visual-price="">{formatDemoPrice(revenue)}</strong></button>}
      </div>
    </> : <p>Проверьте путь гостя на первом экране. Результат появится здесь.</p>}
    <div className={styles.summaryRows}>
      {catalog && !empty && <button type="button" onClick={() => navigate("catalog")}>Проверить меню<ChevronRight aria-hidden="true" /></button>}
      {booking && <button type="button" onClick={() => navigate("booking")}>Расписание столиков<ChevronRight aria-hidden="true" /></button>}
      {payments && <button type="button" onClick={() => navigate("payments")}>Платежи<ChevronRight aria-hidden="true" /></button>}
    </div>
    {manageHref && !(catalog && empty) && <a href={manageHref} className={styles.previewPrimary} data-visual-primary="">
      Управление проектом<ArrowRight aria-hidden="true" />
    </a>}
  </>;
}
