import Link from "next/link";
import { redirect } from "next/navigation";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import {
  addBookingSlot, listBookableServices, listBookingSlots, listBookingTeam, listCatalogBookingAvailability, reserveSlot, updateBooking,
  type BookingFilter, type BookingView,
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
  const reserving = form.has("slot");
  const result = reserving
    ? await reserveSlot(actor, form.get("slot"))
    : await updateBooking(actor, form.get("booking"));
  const feedback = !reserving && result === "unavailable" ? "unchanged" : result;
  redirect(sectionHref("booking", { booking: feedback, filter: actor.role === "customer" && feedback !== "unavailable" ? "mine" : actor.role === "customer" ? "available" : "schedule" }, "booking-title"));
}

const title = { customer: "Выбрать время", staff: "Записи", admin: "Расписание" };
const bookingFeedback: Record<string, string> = {
  added: "Время добавлено в расписание.",
  invalid: "Проверьте заполнение полей.",
  overlap: "Выберите свободное время и сотрудника, которому открыт доступ.",
  booked: "Запись подтверждена.",
  updated: "Запись обновлена.",
  unavailable: "Это время больше недоступно. Проверьте расписание.",
  unchanged: "Запись не изменилась. Проверьте время, статус записи и оплату.",
  forbidden: "Откройте запись из клиентского кабинета.",
};
const customerFilters = [["available", "Свободное время"], ["mine", "Мои записи"]] as const;
const teamFilters = [["schedule", "Расписание"], ["completed", "Завершённые"]] as const;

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

function groupBookingDays(slots: BookingView[]) {
  const groups = new Map<string, BookingView[]>();
  for (const slot of slots) {
    const date = new Intl.DateTimeFormat("ru-RU", {
      weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: slot.time_zone,
    }).format(slot.starts_at);
    const entries = groups.get(date);
    if (entries) entries.push(slot);
    else groups.set(date, [slot]);
  }
  return groups;
}

export async function BookingSection({ actor, query, hasCatalog = false, Notification }:
  ModuleViewProps & { hasCatalog?: boolean; Notification?: ModuleTransactionControl }) {
  const customer = actor.role === "customer";
  const options: ReadonlyArray<readonly [BookingFilter, string]> = customer ? customerFilters : teamFilters;
  const filter = options.find(([value]) => value === query.filter)?.[0] ?? options[0][0];
  const service = customer && filter === "available" && typeof query.service === "string" ? query.service.trim().slice(0, 120) : "";
  const [slots, services, team] = await Promise.all([
    listBookingSlots(actor, filter, service),
    actor.role === "admin" && hasCatalog ? listBookableServices() : [],
    listBookingTeam(actor),
  ]);
  const status = typeof query.booking === "string" && Object.hasOwn(bookingFeedback, query.booking)
    ? bookingFeedback[query.booking] : undefined;
  const now = new Date();
  return <section aria-labelledby="booking-title" className={styles.section}>
    <h2 id="booking-title">{customer && filter === "mine" ? "Мои записи" : title[actor.role]}</h2>
    <WorkflowFilters section="booking" parameter="filter" current={filter} options={options} label="Вид расписания" />
    {service && <p className={styles.summaryLine}><strong>{service}</strong><Link href={sectionHref("booking")} className={styles.secondary}>Все услуги</Link></p>}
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
        <label>Кто принимает запись<select name="staff" defaultValue="" required>
          <option value="" disabled>Выберите из команды</option>
          {team.map(member => <option key={member.max_user_id} value={member.max_user_id}>
            {member.role === "admin" ? "Администратор" : "Сотрудник"} · {member.max_user_id}
          </option>)}
        </select></label>
        <BookingTimeInput />
        <label>Длительность<select name="minutes" defaultValue="60">
          {[15, 30, 45, 60, 90, 120].map(value => <option key={value} value={value}>{value} мин</option>)}
        </select></label>
        {hasCatalog && services.length === 0 && <p>Добавьте видимую услугу в каталог.</p>}
        {team.length === 0 && <p>Сначала добавьте сотрудника в <Link className={styles.scheduleLink} href={sectionHref("team")}>команду</Link>.</p>}
        <button type="submit" disabled={team.length === 0 || (hasCatalog && services.length === 0)}>Добавить время</button>
      </form>
    </details>}
    {slots.length === 0 && <p className={styles.empty}>{filter === "available" ? "Свободного времени пока нет."
      : filter === "mine" ? "Здесь появятся ваши записи." : "В этом разделе пока нет записей."}</p>}
    {[...groupBookingDays(slots)].map(([date, entries]) => <div key={date} className={styles.dayGroup}>
      <h3>{date}</h3>
      <ul className={styles.list}>{entries.map(slot => {
      const future = slot.starts_at > now;
      const book = actor.role === "customer" && !slot.booking_id && future;
      const update = slot.status === "booked" && (actor.role === "customer" ? future : !future);
      return <li className={styles.item} key={slot.slot_id}>
        <header className={styles.itemHeader}>
          <div><h4>{slot.service}</h4>
            <time dateTime={slot.starts_at.toISOString()}>{formatBookingTime(slot.starts_at, slot.time_zone)}</time>
          </div>
          <WorkStatus tone={slot.status === "completed" ? "done" : slot.status ? "active" : "neutral"}>
            {slot.status === "completed" ? "Завершена" : slot.status ? "Подтверждена" : "Свободно"}
          </WorkStatus>
        </header>
        {slot.price_minor > 0 && <p className={styles.summaryLine}><span>Стоимость</span><strong>{rubles.format(slot.price_minor / 100)}</strong></p>}
        {(book || update) && <form className={styles.form} action={changeBooking}>
          <input type="hidden" name={book ? "slot" : "booking"} value={book ? slot.slot_id : slot.booking_id ?? ""} />
          <button type="submit">{book ? "Записаться" : actor.role === "customer" ? "Отменить запись" : "Завершить"}</button>
        </form>}
        {Notification && actor.role === "customer" && slot.booking_id &&
          <Notification actor={actor.id} kind="booking" subject={slot.booking_id} />}
      </li>;
      })}</ul>
    </div>)}
  </section>;
}
