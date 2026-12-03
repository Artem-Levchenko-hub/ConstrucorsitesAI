import Link from "next/link";
import { redirect } from "next/navigation";
import { CalendarDays, ChevronRight } from "lucide-react";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import {
  addBookingSlot, availableDays, hasAvailableTime, listBookableServices, listBookingSlots, listBookingTeam, listCatalogBookingAvailability,
  movableBooking, moveBooking, reserveSlot, updateBooking, type BookingFilter, type BookingView,
} from "./store";
import { BookingTimeInput } from "./time-input";
import styles from "@/app/module-app.module.css";
import ui from "./booking.module.css";

const cafe = composition.composition.preset === "cafe";
const payments = composition.install_order.includes("payments");
const mine = cafe ? "Мои брони" : "Мои записи";
const customerFilters = [["available", "Выбрать время"], ["mine", mine]] as const;
const teamFilters = [["schedule", "Ближайшие"], ["completed", "Завершённые"]] as const;
const bookingFeedback: Record<string, string> = {
  added: "Время добавлено в расписание.",
  invalid: "Проверьте заполнение полей.",
  overlap: "Выберите свободное время в ближайшие 180 дней и участника команды с доступом.",
  booked: cafe ? "Бронь подтверждена." : "Запись подтверждена.",
  moved: "Время изменено. Прежнее время освобождено.",
  cancelled: cafe ? "Бронь отменена." : "Запись отменена.",
  updated: "Визит завершён.",
  unavailable: "Это время уже недоступно. Выберите другое.",
  unchanged: "Статус не изменился. Проверьте время визита и оплату.",
  forbidden: "Откройте запись из клиентского кабинета.",
};

function value(raw: unknown) {
  return typeof raw === "string" ? raw.trim().slice(0, 120) : "";
}

function href(values: Record<string, string> = {}, anchor = "booking-title") {
  return sectionHref("booking", values, anchor);
}

async function createSlot(fromCatalog: boolean, form: FormData) {
  "use server";
  await requireModuleAdmin();
  const result = await addBookingSlot(form, fromCatalog);
  redirect(href({ booking: result, ...(result !== "added" ? { add: fromCatalog ? "catalog" : "manual" } : {}) }));
}

async function changeBooking(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) redirect("/");
  if (form.has("slot")) {
    if (form.has("move")) {
      const move = value(form.get("move"));
      const focus = value(form.get("slot"));
      const booking = await moveBooking(actor, move, focus);
      redirect(href(booking === "unavailable" ? { booking, move, day: value(form.get("day")) }
        : { booking, filter: "mine", focus }));
    }
    const result = await reserveSlot(actor, form.get("slot"), form.get("guests"));
    if (result === "booked") redirect(href({ booking: result, filter: "mine", focus: value(form.get("slot")) }));
    redirect(href({ booking: result, service: value(form.get("service")), day: value(form.get("day")), guests: value(form.get("guests")) }));
  }
  const result = await updateBooking(actor, form.get("booking"));
  const customer = actor.role === "customer";
  const booking = result === "updated" ? customer ? "cancelled" : "updated" : "unchanged";
  redirect(href({ booking, filter: customer ? "mine" : "schedule", page: value(form.get("page")) || "1" }));
}

function formatBookingTime(startsAt: Date, timeZone: string) {
  return new Intl.DateTimeFormat("ru-RU", {
    day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
    timeZone, timeZoneName: "short",
  }).format(startsAt);
}

function clock(slot: BookingView) {
  return slot.starts_at.toLocaleTimeString("ru-RU", { timeZone: slot.time_zone, hour: "2-digit", minute: "2-digit" });
}

function zoneName(slot: BookingView) {
  return new Intl.DateTimeFormat("ru-RU", { timeZone: slot.time_zone, timeZoneName: "short" })
    .formatToParts(slot.starts_at).find(part => part.type === "timeZoneName")?.value ?? slot.time_zone;
}

function duration(slot: BookingView) {
  return Math.round((slot.ends_at.getTime() - slot.starts_at.getTime()) / 60000) + " мин";
}

function cost(slot: BookingView) {
  return slot.price_minor ? rubles.format(slot.price_minor / 100) : "Без оплаты";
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
    const date = slot.starts_at.toLocaleDateString("ru-RU", {
      weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: slot.time_zone,
    });
    const entries = groups.get(date);
    if (entries) entries.push(slot);
    else groups.set(date, [slot]);
  }
  return groups;
}

async function AddTime({ actor, query, hasCatalog }: ModuleViewProps & { hasCatalog: boolean }) {
  const [team, services] = await Promise.all([listBookingTeam(actor), hasCatalog ? listBookableServices() : []]);
  const fromCatalog = hasCatalog && (!cafe || query.add === "catalog");
  return <details className={`${styles.item} ${ui.add}`} open={!!query.add}>
    <summary>Добавить время</summary>
    {hasCatalog && cafe && <nav className={styles.filters} aria-label="Что бронируют">
      <Link href={href({ add: "manual" })} aria-current={!fromCatalog || undefined}>Столик</Link>
      <Link href={href({ add: "catalog" })} aria-current={fromCatalog || undefined}>Из меню</Link>
    </nav>}
    <form key={String(fromCatalog)} className={styles.form} action={createSlot.bind(null, fromCatalog)}>
      {fromCatalog ? <label>Услуга из каталога<select name="service" defaultValue="" required>
        <option value="" disabled>Выберите услугу</option>
        {services.map(service => <option value={service.id} key={service.id}>{service.name}</option>)}
      </select></label> : <>
        <label>{cafe ? "Название столика" : "Услуга"}<input name="service" maxLength={120} required
          placeholder={cafe ? "Например, столик у окна" : undefined} /></label>
        <label>{cafe ? "Стоимость брони, ₽" : "Стоимость, ₽"}<input name="price" inputMode="decimal" defaultValue="0" required /></label>
      </>}
      {cafe && <label>Мест за столиком (необязательно)<input name="seats" type="number" min={1} max={999} inputMode="numeric" />
        <small>Если указать вместимость, гости смогут подобрать столик по размеру компании.</small>
      </label>}
      <label>Кто принимает запись<select name="staff" defaultValue={team.length === 1 ? team[0].max_user_id : ""} required>
        <option value="" disabled>Выберите из команды</option>
        {team.map(member => <option key={member.max_user_id} value={member.max_user_id}>
          {member.role === "admin" ? "Администратор" : "Сотрудник"} · {member.max_user_id}
        </option>)}
      </select></label>
      <BookingTimeInput />
      <label>Длительность<select name="minutes" defaultValue="60">
        {[15, 30, 45, 60, 90, 120].map(minutes => <option key={minutes} value={minutes}>{minutes} мин</option>)}
      </select></label>
      {cafe && <p>Чтобы открыть несколько столиков на одно время, укажите для каждого своё название и число мест. Бронь подтверждается сразу.</p>}
      {fromCatalog && !services.length && <p>Добавьте видимую услугу в <Link className={styles.scheduleLink} href={sectionHref("catalog")}>каталог</Link>.</p>}
      {!team.length && <p>Сначала добавьте сотрудника в <Link className={styles.scheduleLink} href={sectionHref("team")}>команду</Link>.</p>}
      <button type="submit" disabled={!team.length || (fromCatalog && !services.length)}>Открыть время для записи</button>
    </form>
  </details>;
}

function Pagination({ page, more, params }: { page: number; more: boolean; params: Record<string, string> }) {
  if (page === 1 && !more) return null;
  return <nav className={styles.pagination} aria-label="Страницы расписания">
    {page > 1 && <Link href={href({ ...params, page: String(page - 1) })}>Назад</Link>}
    {more && <Link href={href({ ...params, page: String(page + 1) })}>Дальше</Link>}
  </nav>;
}

const dayFormat = new Intl.DateTimeFormat("ru-RU", {
  weekday: "short", day: "numeric", month: "short", timeZone: "UTC",
});

async function TimePicker({ actor, query, page }: ModuleViewProps & { page: number }) {
  const moveId = value(query.move);
  const move = moveId ? await movableBooking(actor, moveId) : undefined;
  const keep = <Link className={styles.scheduleLink} href={href({ filter: "mine" })}>{mine}</Link>;
  if (moveId && !move) return <><p>Перенос уже недоступен. Проверьте статус визита и оплату.</p>{keep}</>;
  const allDays = await availableDays(move);
  const guests = !move && cafe && /^[1-9]\d{0,2}$/.test(value(query.guests)) ? Number(query.guests) : 0;
  const party = { guests: guests ? String(guests) : "", move: moveId };
  const calendar = allDays.filter(entry => !guests || (entry.seats ?? 0) >= guests);
  const names = [...new Set(calendar.map(entry => entry.service))];
  const service = move?.service ?? (value(query.service) || (names.length === 1 ? names[0] : ""));
  if (move && !allDays.length) return <><p>Другого времени на тех же условиях пока нет. Ваше время сохранено.</p>{keep}</>;
  if (!allDays.length) return <p className={styles.empty}>Свободного времени пока нет. Загляните позже.</p>;
  const partyPicker = !move && cafe && (guests > 0 || allDays.some(entry => entry.seats)) && <form className={`${styles.form} ${ui.party}`} action="/">
    <input type="hidden" name="section" value="booking" />
    <label>Гостей<input name="guests" type="number" min={1} max={999} inputMode="numeric" placeholder="Сколько?" defaultValue={party.guests} /></label>
    <button type="submit" className={styles.secondaryAction}>Подобрать</button>
    {!!guests && <Link className={styles.scheduleLink} href={href()}>Без фильтра</Link>}
  </form>;
  if (!calendar.length) return <>{partyPicker}<p>Нет свободных столиков с указанным числом мест.</p></>;
  if (!service) return <div className={ui.choice}>
    {partyPicker}
    <h3>{cafe ? "Выберите столик" : "Выберите услугу"}</h3>
    {names.map(name => <Link key={name} prefetch={false} href={href({ service: name, ...party })}>
      {name}<ChevronRight aria-hidden="true" size={18} />
    </Link>)}
  </div>;

  const days = calendar.filter(entry => entry.service === service).map(entry => entry.day);
  const day = days.find(candidate => candidate === query.day) ?? days[0];
  const back = (names.length > 1 || !day) && <Link className={styles.scheduleLink} href={href(party)}>
    {cafe ? "Все столики" : "Все услуги"}
  </Link>;
  if (!day) return <><p>Для «{service}» свободного времени пока нет.</p>{back}</>;
  const params = { service, day, ...party };
  const slots = await listBookingSlots(actor, "available", service, { day, guests, move, offset: (page - 1) * 90 });
  const visible = slots.slice(0, 90);
  const selected = visible.find(slot => slot.slot_id === query.slot && slot.starts_at > new Date());
  if (selected) return <div className={`${styles.item} ${ui.review}`}>
    <h3>{move ? "Перенести визит?" : cafe ? "Проверьте бронь" : "Проверьте запись"}</h3>
    <p>{service}</p>
    {move && <p>Сейчас · {formatBookingTime(move.starts_at, move.time_zone)}</p>}
    <time dateTime={selected.starts_at.toISOString()}>{formatBookingTime(selected.starts_at, selected.time_zone)}</time>
    <p>{duration(selected)} · {cost(selected)}</p>
    <form className={styles.form} action={changeBooking}>
      <input type="hidden" name="slot" value={selected.slot_id} />
      <input type="hidden" name="service" value={service} />
      <input type="hidden" name="day" value={day} />
      {move && <input type="hidden" name="move" value={moveId} />}
      {move?.guests && <p>Гостей · {move.guests}</p>}
      {!move && selected.seats && <label>Число гостей (до {selected.seats})
        <input name="guests" type="number" min={1} max={selected.seats} inputMode="numeric" required defaultValue={guests || undefined} />
      </label>}
      <button type="submit">{move ? "Перенести на новое время" : cafe ? "Забронировать" : "Записаться"}</button>
    </form>
    <Link className={styles.scheduleLink} href={href({ ...params, page: String(page) })}>Выбрать другое время</Link>
    {move && <div>{keep}</div>}
  </div>;

  const variants = new Map<string, BookingView[]>();
  for (const slot of visible) {
    const label = [slot.seats && `Мест: ${slot.seats}`, duration(slot), cost(slot), zoneName(slot)].filter(Boolean).join(" · ");
    const group = variants.get(label);
    if (group) group.push(slot);
    else variants.set(label, [slot]);
  }
  const start = Math.max(0, Math.min(days.indexOf(day) - 2, days.length - 5));
  return <div className={ui.picker}>
    {partyPicker}
    <header><h3>{service}</h3>{back}</header>
    {move && <p>Выберите новое время. До подтверждения за вами останется прежнее. {keep}</p>}
    {query.slot && <p role="status">Время уже недоступно. Выберите другое.</p>}
    {days.length === 1 ? <p className={ui.onlyDay}>{new Date(day).toLocaleDateString("ru-RU", {
      weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
    })}</p> : <nav className={ui.days} aria-label="Дни со свободным временем">
      {days.slice(start, start + 5).map(date =>
        <Link key={date} prefetch={false} aria-current={date === day ? "date" : undefined}
          href={href({ service, day: date, ...party })}>{dayFormat.format(new Date(date))}</Link>)}
    </nav>}
    {days.length > 5 && <details><summary>Все доступные даты</summary>
      <div className={ui.days}>{days.map(date => <Link key={date} prefetch={false}
        href={href({ service, day: date, ...party })}>{dayFormat.format(new Date(date))}</Link>)}</div>
    </details>}
    {!visible.length && <p>На этой странице свободного времени уже нет. <Link className={styles.scheduleLink} href={href({ service, ...party })}>Ближайшее время</Link></p>}
    {[...variants].map(([label, entries]) => <section key={label}>
      <h4>{label}</h4>
      <div className={ui.times}>{entries.map(slot => <Link key={slot.slot_id} prefetch={false}
        href={href({ ...params, page: String(page), slot: slot.slot_id })}>
        <time dateTime={slot.starts_at.toISOString()}>{clock(slot)}</time>
      </Link>)}</div>
    </section>)}
    <Pagination page={page} more={slots.length > 90} params={params} />
  </div>;
}

type VisitProps = Pick<ModuleViewProps, "actor"> & {
  slot: BookingView; page: number; Notification?: ModuleTransactionControl;
};

function Visit({ actor, slot, page, Notification, compact = false }: VisitProps & { compact?: boolean }) {
  const customer = actor.role === "customer";
  const future = slot.starts_at > new Date();
  const booked = slot.status === "booked";
  const completed = slot.status === "completed";
  const payable = payments && slot.price_minor > 0 && slot.booking_id;
  const canCancel = customer && booked && future && !slot.paid && !slot.pending;
  const canComplete = !customer && booked && !future && (!payable || slot.paid);
  return <article className={ui.visit}>
    <header><time dateTime={slot.starts_at.toISOString()}>{compact ? formatBookingTime(slot.starts_at, slot.time_zone) : clock(slot)}</time>
      <WorkStatus tone={completed ? "done" : booked ? "active" : "neutral"}>
        {completed ? "Завершена" : booked ? "Подтверждена" : "Свободно"}
      </WorkStatus>
    </header>
    <h4>{slot.service}</h4>
    <p>{duration(slot)} · {cost(slot)}{!compact && ` · ${zoneName(slot)}`}</p>
    {slot.guests ? <p>Гостей · {slot.guests}</p> : slot.seats && <p>Мест · {slot.seats}</p>}
    {slot.staff_id && <p>Принимает · {slot.staff_id}</p>}
    {slot.booking_id && <p>{cafe ? "Бронь" : "Запись"} № {slot.booking_id.slice(0, 8)}</p>}
    {payable && <Link className={styles.scheduleLink} href={sectionHref("payments", { kind: "booking", subject: payable })}>
      {slot.paid ? "Оплачено" : slot.pending ? "Проверить оплату" : customer ? "К оплате" : "Принять оплату"}
    </Link>}
    {canCancel && slot.booking_id && <Link className={styles.scheduleLink} href={href({ move: slot.booking_id })}>Перенести</Link>}
    {canCancel && <details className={styles.orderCancel}>
      <summary>{cafe ? "Отменить бронь" : "Отменить запись"}</summary>
      <p>Освободить это время для других посетителей?</p>
      <form className={styles.form} action={changeBooking}>
        <input type="hidden" name="booking" value={slot.booking_id ?? ""} />
        <button className={styles.secondaryAction} type="submit">Да, отменить</button>
      </form>
    </details>}
    {canComplete && <form className={styles.form} action={changeBooking}>
      <input type="hidden" name="booking" value={slot.booking_id ?? ""} />
      <input type="hidden" name="page" value={page} />
      <button type="submit">Завершить визит</button>
    </form>}
    {Notification && customer && slot.booking_id &&
      <Notification actor={actor.id} kind="booking" subject={slot.booking_id} />}
  </article>;
}

async function BookingHome({ actor }: Pick<ModuleViewProps, "actor">) {
  const customer = actor.role === "customer";
  const admin = actor.role === "admin";
  const filter = customer ? "mine" : "schedule";
  const [visits, free] = await Promise.all([
    listBookingSlots(actor, filter, "", { compact: true }),
    customer || admin ? hasAvailableTime() : false,
  ]);
  if (customer) {
    const slot = visits[0];
    if (!slot && !free) return null;
    return <div className={ui.home}>
      <Link href={slot ? href({ filter, focus: slot.slot_id }) : href()}>
        <CalendarDays aria-hidden="true" size={20} />
        <span>{slot ? mine : cafe ? "Забронировать столик" : "Выбрать время"}
          {slot && <small>{formatBookingTime(slot.starts_at, slot.time_zone)} · {slot.service}</small>}
        </span><ChevronRight aria-hidden="true" size={18} />
      </Link>
    </div>;
  }
  return <section className={`${styles.section} ${ui.home}`}>
    <header><h2>{cafe ? "Брони" : "Записи"}</h2><Link href={href()}>Расписание</Link></header>
    {admin && !free && <Link href={href({ add: cafe ? "manual" : "catalog" })}>Открыть время для записи<ChevronRight aria-hidden="true" size={18} /></Link>}
    {!visits.length && <p>{cafe ? "Новых броней пока нет." : "Ближайших записей пока нет."}</p>}
    {visits.map(slot => <Visit key={slot.slot_id} actor={actor} slot={slot} page={1} compact />)}
  </section>;
}

export async function BookingSection({ actor, query, hasCatalog = false, Notification }:
  ModuleViewProps & { hasCatalog?: boolean; Notification?: ModuleTransactionControl }) {
  if (query.compact === "home") return <BookingHome actor={actor} />;
  const customer = actor.role === "customer";
  const options: ReadonlyArray<readonly [BookingFilter, string]> = customer ? customerFilters : teamFilters;
  const filter = options.find(([key]) => key === query.filter)?.[0] ?? options[0][0];
  const page = Math.max(1, Math.min(1000000, Number.parseInt(value(query.page), 10) || 1));
  const status = typeof query.booking === "string" && Object.hasOwn(bookingFeedback, query.booking)
    ? bookingFeedback[query.booking] : undefined;
  const heading = customer ? cafe ? "Бронь столика" : "Онлайн-запись" : actor.role === "admin" ? "Расписание" : cafe ? "Брони" : "Записи";
  const slots = filter === "available" ? [] : await listBookingSlots(actor, filter, "", {
    offset: (page - 1) * 90, focus: value(query.focus),
  });
  return <section aria-labelledby="booking-title" className={styles.section}>
    <h2 id="booking-title">{heading}</h2>
    <WorkflowFilters section="booking" parameter="filter" current={filter} options={options} label="Вид расписания" />
    {status && (!["booked", "moved"].includes(value(query.booking)) || slots.some(slot => slot.slot_id === query.focus && slot.status === "booked")) &&
      <p role="status">{status}</p>}
    {actor.role === "admin" && <AddTime actor={actor} query={query} hasCatalog={hasCatalog} />}
    {filter === "available" ? <TimePicker actor={actor} query={query} page={page} /> : <>
      {!slots.length && <p className={styles.empty}>{filter === "mine" ? cafe ? "Здесь появятся ваши брони." : "Здесь появятся ваши записи."
        : filter === "completed" ? "Здесь появятся завершённые визиты за последние 30 дней."
        : "Пока нет записей на это время."}</p>}
      {filter === "mine" && !slots.length && <Link className={styles.primary} href={href()}>Выбрать время</Link>}
      {[...groupBookingDays(slots.slice(0, 90))].map(([date, entries]) => <div key={date} className={styles.dayGroup}>
        <h3>{date}</h3>
        {entries.map(slot => <Visit key={slot.slot_id} actor={actor} slot={slot} page={page} Notification={Notification} />)}
      </div>)}
      <Pagination page={page} more={slots.length > 90} params={{ filter, focus: value(query.focus) }} />
    </>}
  </section>;
}
