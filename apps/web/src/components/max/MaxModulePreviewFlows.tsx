import { useState, type ReactNode } from "react";
import { ArrowRight, CalendarDays, Check, ChevronRight, Minus, Plus } from "lucide-react";
import { demoOrderStatus, demoTimes, formatDemoPrice, previewQuantityLimit,
  type DemoBooking, type DemoItem, type DemoOrder } from "@/lib/max-composer-demo";
import type { ModuleId } from "@/lib/max-composer";
import styles from "./max-module-composer.module.css";

export function Quantity({ item, count, change, addLabel }: {
  addLabel?: ReactNode;
  item: DemoItem; count: number; change: (item: DemoItem, delta: number) => void;
}) {
  return <span className={styles.quantity} data-visual-quantity="" data-stepper={count ? "" : undefined}>
    {count > 0 && <>
      <button type="button" data-minus="" aria-label={`Убрать «${item.name}»`} onClick={() => change(item, -1)}><Minus aria-hidden="true" /></button>
      <strong data-count="" aria-live="polite">{count}</strong>
    </>}
    <button type="button" data-visual-primary={count === 0 ? "" : undefined}
      data-add={count ? undefined : ""} data-custom-add={!count && addLabel ? "" : undefined}
      data-plus={count ? "" : undefined}
      aria-label={`Добавить «${item.name}»`} disabled={count >= previewQuantityLimit(item)}
      onClick={() => change(item, 1)}>{count ? <Plus aria-hidden="true" /> : addLabel ?? "В корзину"}</button>
  </span>;
}

export function OrderList({ orders, advance, pay, cancel, empty = "Тестовых заказов пока нет." }: {
  orders: DemoOrder[];
  advance?: (order: DemoOrder) => void;
  pay?: (order: DemoOrder) => void;
  cancel?: (order: DemoOrder) => void;
  empty?: string;
}) {
  const [confirm, setConfirm] = useState<{ id: number; action: "cancel" | "handover" } | null>(null);
  return orders.length ? <ul className={`${styles.demoList} ${styles.queue}`}>{orders.map(order => {
    const cancelled = order.status === "cancelled";
    const due = !cancelled && pay && !order.paid && order.total > 0;
    const paymentStatus = !cancelled && pay && (order.paid ? "Оплачен" : order.total > 0 ? "К оплате" : undefined);
    const canHandOver = order.status === "ready" && !due;
    const pending = confirm?.id === order.id ? confirm.action : null;
    const canCancel = cancel && !order.paid && (order.status === "accepted" || (advance && order.status === "ready"));
    const cancelling = canCancel && pending === "cancel";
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
      {advance && !cancelling && order.status === "accepted" && <button type="button" className={styles.previewPrimary}
        data-visual-primary="" onClick={() => { setConfirm(null); advance(order); }}>
        Готов к выдаче<ArrowRight aria-hidden="true" />
      </button>}
      {advance && !cancelling && canHandOver && <>
        <button type="button" aria-expanded={pending === "handover"}
          className={pending === "handover" ? undefined : styles.previewPrimary}
          data-visual-primary={pending === "handover" ? undefined : ""}
          onClick={() => setConfirm(pending === "handover" ? null : { id: order.id, action: "handover" })}>
          {pending === "handover" ? "Назад" : <>Выдать заказ<ArrowRight aria-hidden="true" /></>}
        </button>
        {pending === "handover" && <>
          <strong>Выдать заказ №{order.id}?</strong>
          <small>Сверьте номер и состав с покупателем. Подтвердите после передачи заказа.</small>
          <button type="button" className={styles.previewPrimary} data-visual-primary=""
            onClick={() => { setConfirm(null); advance(order); }}>Подтвердить выдачу</button>
        </>}
      </>}
      {canCancel && pending !== "handover" &&
        (cancelling ? <>
          <strong>Отменить заказ №{order.id}?</strong>
          <button type="button" onClick={() => setConfirm(null)}>Оставить заказ</button>
          <button type="button" onClick={() => { cancel(order); setConfirm(null); }}>Подтвердить отмену</button>
        </> : <button type="button" onClick={() => setConfirm({ id: order.id, action: "cancel" })}>Отменить заказ</button>)}
    </li>;
  })}</ul> : <p>{empty}</p>;
}

type BookingActions = {
  pay?: (id: number) => void;
  move?: (id: number, time: string) => void;
  times?: (booking: PreviewBooking) => string[];
};

export type PreviewBooking = DemoBooking & { schedule?: string };

export function previewBookingTimes(bookings: readonly PreviewBooking[], closed: boolean, schedule?: string) {
  return closed ? [] : demoTimes.filter(time =>
    !bookings.some(booking => booking.schedule === schedule && booking.time === time && !booking.cancelled));
}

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
  bookings: PreviewBooking[]; finish?: (id: number) => void; cancel?: (id: number) => void;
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
      {move && times && !booking.paid && <MoveVisit key={booking.time} booking={booking} times={times(booking)} move={move} />}
      {finish && (!pay || !booking.total || booking.paid) && <button type="button" className={styles.previewPrimary} data-visual-primary="" onClick={() => finish(booking.id)}>Завершить визит</button>}
      {cancel && !booking.paid && (confirm === booking.id ? <>
        <strong>Отменить бронь на {booking.time}?</strong>
        <button type="button" onClick={() => setConfirm(null)}>Оставить бронь</button>
        <button type="button" onClick={() => { cancel(booking.id); setConfirm(null); }}>Да, отменить</button>
      </> : <button type="button" onClick={() => setConfirm(booking.id)}>Отменить бронь</button>)}
    </>}
  </li>)}</ul>;
}

export function PreviewReservation({
  children, cafe, ready, bookings, closed, service, schedule, sharedSchedule,
  guests, selectGuests, slot, selectSlot, reserve, cancel, mine, setMine, pay, move,
}: BookingActions & {
  children: React.ReactNode; cafe: boolean; ready: boolean;
  mine: boolean; setMine: (value: boolean) => void;
  bookings: PreviewBooking[]; closed: boolean; service?: DemoItem;
  schedule?: string; sharedSchedule: boolean;
  guests: number; selectGuests: (count: number) => void;
  slot: string | null; selectSlot: (time: string) => void;
  reserve: (time: string, guests: number) => void; cancel: (id: number) => void;
}) {
  const name = service?.name ?? (cafe ? "Столик у окна" : "Визит");
  const available = previewBookingTimes(bookings, closed, schedule);
  const valid = slot && available.includes(slot);
  return <>
    <div className={styles.timeOptions} role="group" aria-label="Бронирование">
      <button type="button" aria-pressed={!mine} onClick={() => setMine(false)}>Выбрать время</button>
      <button type="button" aria-pressed={mine} onClick={() => setMine(true)}>{cafe ? "Мои брони" : "Мои записи"}</button>
    </div>
    {mine ? bookings.length ? <BookingList bookings={bookings} cancel={cancel} move={move}
      times={booking => previewBookingTimes(bookings, closed, booking.schedule)} pay={pay} /> : <p>У вас пока нет броней.</p> : <>
      {children}
      {ready && <><p className={styles.bookingLine}><CalendarDays aria-hidden="true" />{name}</p>
      {cafe && !service && <div className={`${styles.timeOptions} ${styles.guestChoices}`} role="group" aria-label="Сколько гостей">
        {[1, 2, 3, 4].map(n => <button type="button" key={n} aria-pressed={n === guests} className={styles.bookingChoice}
          onClick={() => selectGuests(n)}>{n} {n === 1 ? "гость" : "гостя"}
          <span className={styles.bookingCheck} aria-hidden="true">{n === guests && <Check />}</span>
        </button>)}
      </div>}
      <strong>Сегодня · пример расписания</strong>
      <small>{sharedSchedule ? "В этом примере у всех услуг один специалист. Рабочее расписание доступно в приложении."
        : "Времена условные. Рабочее расписание доступно в приложении."}</small>
      {available.length ? <div className={styles.slotList} data-visual-card="" role="group" aria-label="Доступное время">{available.map(time =>
        <button type="button" key={time} aria-pressed={time === slot} aria-label={time} className={styles.bookingChoice} onClick={() => selectSlot(time)}>
          <time>{time}</time><span><strong>{name}</strong><small data-visual-price={service ? "" : undefined}
            data-visual-status={!service && !cafe ? "" : undefined}>{service ? formatDemoPrice(service.price) : cafe ? `Гостей · ${guests}` : "Свободно"}</small></span>
          <span className={styles.bookingCheck} aria-hidden="true">{time === slot && <Check />}</span>
        </button>)}</div>
        : <p>Свободного времени пока нет.</p>}
      {slot && !valid && <p role="status">Это время больше недоступно.</p>}
      {slot && valid && <div className={styles.review} data-visual-card="" data-visual-form="">
        <strong>Проверьте бронь</strong>
        <p>{name} · сегодня в {slot} · {service ? <span data-visual-price="">{formatDemoPrice(service.price)}</span> : cafe ? "гостей " + guests : "визит"}</p>
        <button className={styles.previewPrimary} type="button" data-visual-primary="" data-visual-form-action=""
          onClick={() => reserve(slot, guests)}>{cafe ? "Забронировать" : "Подтвердить запись"}</button>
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
