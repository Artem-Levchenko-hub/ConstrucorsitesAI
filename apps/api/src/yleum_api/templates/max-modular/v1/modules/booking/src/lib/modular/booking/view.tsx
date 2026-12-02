import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { sectionHref } from "@/lib/modular/navigation";
import {
  addBookingSlot, listBookableServices, listBookingSlots, listCatalogBookingAvailability, reserveSlot, updateBooking,
} from "./store";
import { BookingTimeInput } from "./time-input";
import styles from "@/app/module-app.module.css";

async function createSlot(hasCatalog: boolean, form: FormData) {
  "use server";
  await requireModuleAdmin();
  const result = await addBookingSlot(form, hasCatalog);
  redirect(sectionHref("booking", { booking: result }, "booking-title"));
}

async function changeBooking(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  const result = form.has("slot")
    ? await reserveSlot(actor, form.get("slot"))
    : await updateBooking(actor, form.get("booking"));
  redirect(sectionHref("booking", { booking: result }, "booking-title"));
}

const title = { customer: "Выбрать время", staff: "Записи", admin: "Расписание" };
const bookingFeedback: Record<string, string> = {
  added: "Время добавлено в расписание.",
  invalid: "Проверьте заполнение полей.",
  overlap: "Выберите свободное время и сотрудника, которому открыт доступ.",
  booked: "Запись подтверждена.",
  updated: "Запись обновлена.",
  unavailable: "Это время больше недоступно. Проверьте расписание.",
  forbidden: "Откройте запись из клиентского кабинета.",
};

function formatBookingTime(startsAt: Date, timeZone: string) {
  return new Intl.DateTimeFormat("ru-RU", {
    day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
    timeZone, timeZoneName: "short",
  }).format(startsAt);
}

export async function loadCatalogBookingTimes(itemIds: string[]) {
  const slots = await listCatalogBookingAvailability(itemIds);
  return new Map(slots.map(({ item_id, starts_at, time_zone }) => [
    item_id,
    starts_at && time_zone ? { dateTime: starts_at.toISOString(), label: formatBookingTime(starts_at, time_zone) } : null,
  ]));
}

export async function BookingSection({ actor, query, hasCatalog = false, Notification }:
  ModuleViewProps & { hasCatalog?: boolean; Notification?: ModuleTransactionControl }) {
  const [slots, services] = await Promise.all([
    listBookingSlots(actor),
    actor.role === "admin" && hasCatalog ? listBookableServices() : [],
  ]);
  const status = typeof query.booking === "string" && Object.hasOwn(bookingFeedback, query.booking)
    ? bookingFeedback[query.booking] : undefined;
  const now = new Date();
  return <section aria-labelledby="booking-title" className={styles.section}>
    <h2 id="booking-title">{title[actor.role]}</h2>
    {status && <p role="status">{status}</p>}
    {actor.role === "admin" && <details className={styles.item}>
      <summary>Добавить время</summary>
      <form className={styles.form} action={createSlot.bind(null, hasCatalog)}>
        {hasCatalog ? <label>Услуга из каталога<select name="service" defaultValue="" required>
          <option value="" disabled>Выберите услугу</option>
          {services.map(service => <option value={service.id} key={service.id}>{service.name}</option>)}
        </select></label> : <>
          <label>Услуга<input name="service" maxLength={120} required /></label>
          <label>Стоимость, ₽<input name="price" inputMode="decimal" defaultValue="0" required /></label>
        </>}
        <label>MAX ID сотрудника<input name="staff" pattern="[0-9]{1,20}" inputMode="numeric" required /></label>
        <BookingTimeInput />
        <label>Длительность<select name="minutes" defaultValue="60">
          {[15, 30, 45, 60, 90, 120].map(value => <option key={value} value={value}>{value} мин</option>)}
        </select></label>
        {hasCatalog && services.length === 0 && <p>Добавьте видимую услугу в каталог.</p>}
        <button type="submit" disabled={hasCatalog && services.length === 0}>Добавить время</button>
      </form>
    </details>}
    {slots.length === 0 && <p>{actor.role === "customer" ? "Доступного времени пока нет." : "В расписании пока нет записей."}</p>}
    <ul className={styles.list}>{slots.map(slot => {
      const future = slot.starts_at > now;
      const book = actor.role === "customer" && !slot.booking_id && future;
      const update = slot.status === "booked" && (actor.role === "customer" ? future : !future);
      return <li className={styles.item} key={slot.slot_id}>
        <h3>{slot.service}</h3>
        <p><time dateTime={slot.starts_at.toISOString()}>{formatBookingTime(slot.starts_at, slot.time_zone)}</time></p>
        {slot.status && <p>{slot.status === "completed" ? "Завершена" : "Подтверждена"}</p>}
        {(book || update) && <form className={styles.form} action={changeBooking}>
          <input type="hidden" name={book ? "slot" : "booking"} value={book ? slot.slot_id : slot.booking_id ?? ""} />
          <button type="submit">{book ? "Записаться" : actor.role === "customer" ? "Отменить запись" : "Завершить"}</button>
        </form>}
        {Notification && actor.role === "customer" && slot.booking_id &&
          <Notification actor={actor.id} kind="booking" subject={slot.booking_id} />}
      </li>;
    })}</ul>
  </section>;
}
