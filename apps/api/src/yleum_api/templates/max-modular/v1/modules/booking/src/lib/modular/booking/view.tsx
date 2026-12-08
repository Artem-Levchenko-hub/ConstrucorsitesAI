import { Choices, CountField, Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { CalendarDays, ChevronRight } from "lucide-react";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import {
  setScheduleAccess, addBookingSlot, availableDays, hasAvailableTime, listBookableServices, listBookingSlots, listBookingTeam, listCatalogBookingAvailability,
  movableBooking, moveBooking, releasedBookings, reserveSlot, updateBooking, type BookingFilter, type BookingView,
} from "./store";
import { BookingForm } from "./booking-form";
import { BookingTimeInput } from "./time-input";
import styles from "@/app/module-app.module.css";
import ui from "./booking.module.css";

const cafe = composition.composition.preset === "cafe";
const payments = composition.install_order.includes("payments");
const mine = cafe ? "Мои брони" : "Мои записи";
const customerFilters = [["available", "Выбрать время"], ["mine", mine]] as const;
const teamFilters = [
  ["schedule", "Ближайшие"], ["confirmed", "С записью"], ["free", "Свободное время"], ["closed", "Закрыто"], ["completed", "Завершённые"],
] as const;
const bookingFeedback: Record<string, string> = {
  added: "Время добавлено в расписание.",
  closed: "Время закрыто для новых записей.",
  closedVisits: "Новые записи закрыты. Существующие визиты сохранены. Согласуйте перенос с клиентами.",
  reopened: "Ограничение снято. Занятое время остаётся за клиентом.",
  noTime: "В этом периоде нет будущих интервалов. Проверьте даты и сотрудника.",
  invalid: "Проверьте заполнение полей.",
  overlap: "Время не добавлено. Проверьте расписание сотрудника и дату в ближайшие 180 дней. Если один из интервалов занят, вся серия остаётся без изменений.",
  booked: cafe ? "Бронь подтверждена." : "Запись подтверждена.",
  moved: "Время изменено. Новая запись сохранена.",
  cancelled: cafe ? "Бронь отменена." : "Запись отменена.",
  updated: "Визит завершён.",
  unavailable: "Это время уже недоступно. Выберите другое.",
  unchanged: "Статус не изменился. Проверьте время визита и оплату.",
  forbidden: "Откройте запись из клиентского кабинета.",
};

function value(raw: unknown) {
  return typeof raw === "string" ? raw.trim().slice(0, 120) : "";
}

// Booking links load the live schedule on every date, slot and move transition.
function href(values: Record<string, string> = {}, anchor = "booking-title") {
  return sectionHref("booking", values, anchor);
}

// Keep a normal server redirect for submissions before hydration.
function ScheduleForm({ saveAction, children }: {
  saveAction: (form: FormData) => Promise<string>; children: React.ReactNode;
}) {
  async function submit(form: FormData) {
    "use server";
    redirect(await saveAction(form));
  }
  return <BookingForm saveAction={saveAction} fallbackAction={submit}>{children}</BookingForm>;
}

async function createSlot(fromCatalog: boolean, form: FormData) {
  "use server";
  await requireModuleAdmin();
  const result = await addBookingSlot(form, fromCatalog);
  return href({ booking: result, ...(result !== "added" ? { add: fromCatalog ? "catalog" : "manual" } : {}) });
}

async function changeAccess(form: FormData) {
  "use server";
  const result = await setScheduleAccess(await requireModuleAdmin(), form);
  return href({ booking: result, filter: result === "reopened" ? "schedule" : "closed" });
}

type Member = Awaited<ReturnType<typeof listBookingTeam>>[number];

function memberLabel(member: Member) {
  return (member.display_name || (member.role === "admin" ? "Администратор" : "Сотрудник")) + " · " + member.max_user_id;
}

async function TimeOff({ actor }: Pick<ModuleViewProps, "actor">) {
  const members = await listBookingTeam(actor);
  if (!members.length) return null;
  return <Editor label="Закрыть даты" title="Выходной или отпуск">
    <ScheduleForm saveAction={changeAccess}>
      <Choices label="Сотрудник" name="staff" required initial={members.length === 1 ? members[0].max_user_id : undefined}
        options={members.map(member => [member.max_user_id, memberLabel(member)])} />
      <div className={ui.pair}>
        <label>Первый день<input type="date" name="first" required /></label>
        <label>Последний день включительно<input type="date" name="last" required /></label>
      </div>
      <p>Закроются уже добавленные часы этого сотрудника по местному времени расписания. Для новых смен эти даты пропустите при составлении графика.</p>
      <p>Записанные клиенты сохранят свои визиты. Список появится в разделе «Закрыто». Перенос согласуйте с каждым клиентом.</p>
      <input type="hidden" name="access" value="close" />
      <button type="submit" className={styles.primary}>Закрыть для новых записей</button>
    </ScheduleForm>
  </Editor>;
}

async function changeBooking(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return "/";
  if (form.has("slot")) {
    if (form.has("move")) {
      const move = value(form.get("move"));
      const focus = value(form.get("slot"));
      const booking = await moveBooking(actor, move, focus);
      return href(booking === "unavailable" ? { booking, move, day: value(form.get("day")) }
        : { booking, filter: actor.role === "admin" ? "schedule" : "mine", focus });
    }
    const result = await reserveSlot(actor, form.get("slot"), form.get("guests"));
    if (result === "booked") return href({ booking: result, filter: "mine", focus: value(form.get("slot")) });
    return href({ booking: result, service: value(form.get("service")), day: value(form.get("day")), guests: value(form.get("guests")) });
  }
  const action = form.get("action");
  if (action !== "cancel" && action !== "complete") return href({ booking: "unchanged" });
  const result = await updateBooking(actor, form.get("booking"), action);
  const customer = actor.role === "customer";
  const booking = result === "updated" ? action === "cancel" ? "cancelled" : "updated" : "unchanged";
  const filter = customer ? "mine" : form.get("filter") === "confirmed" ? "confirmed" : "schedule";
  return href({ booking, filter, page: value(form.get("page")) || "1" });
}

function formatBookingTime(startsAt: Date, timeZone: string, includeYear = false) {
  return new Intl.DateTimeFormat("ru-RU", {
    year: includeYear ? "numeric" : undefined,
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

function duration(slot: Pick<BookingView, "starts_at" | "ends_at">) {
  return Math.round((slot.ends_at.getTime() - slot.starts_at.getTime()) / 60000) + " мин";
}

function cost(slot: Pick<BookingView, "price_minor">) {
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
  return <section className={`${styles.item} ${ui.add}`}>
    {hasCatalog && cafe && <nav className={styles.filters} aria-label="Что бронируют">
      <a href={href({ add: "manual" })} aria-current={!fromCatalog || undefined}>Столик</a>
      <a href={href({ add: "catalog" })} aria-current={fromCatalog || undefined}>Из меню</a>
    </nav>}
    {!team.length && <p>Кто будет принимать гостей? <a className={styles.scheduleLink} href={sectionHref("team")}>Добавить участника команды</a></p>}
    {fromCatalog && !services.length && <p>Сначала добавьте видимую услугу в <a className={styles.scheduleLink} href={sectionHref("catalog")}>каталог</a>.</p>}
    {!!team.length && (!fromCatalog || !!services.length) &&
      <ScheduleForm key={String(fromCatalog)} saveAction={createSlot.bind(null, fromCatalog)}>
        <section>
          {fromCatalog ? <Choices label="Услуга из каталога" name="service" required
            initial={services.length === 1 ? services[0].id : undefined}
            options={services.map(service => [service.id, service.name])} /> :
            <label>{cafe ? "Название столика" : "Услуга"}<input name="service" maxLength={120} required
              placeholder={cafe ? "Столик у окна" : "Название услуги"} /></label>}
          <div className={ui.pair}>
            {cafe && <CountField name="seats" label="Мест" max={999} optional />}
            {!fromCatalog && <label>{cafe ? "Бронь, ₽" : "Стоимость, ₽"}<input name="price" inputMode="decimal" defaultValue="0" required /></label>}
          </div>
          {!fromCatalog && <small>{cafe ? "Без оплаты — 0 ₽. Места можно не указывать." : "Без оплаты — 0 ₽."}</small>}
        </section>
        <section><h4>Когда</h4><BookingTimeInput /></section>
        <section><Choices label={cafe ? "Кто встретит гостей" : "Кто принимает запись"} name="staff" required
          initial={team.length === 1 ? team[0].max_user_id : undefined}
          options={team.map(member => [member.max_user_id,
            memberLabel(member)])} /></section>
        <button type="submit">Открыть время для записи</button>
      </ScheduleForm>}
  </section>;
}

function Pagination({ page, more, params }: { page: number; more: boolean; params: Record<string, string> }) {
  if (page === 1 && !more) return null;
  return <nav className={styles.pagination} aria-label="Страницы расписания">
    {page > 1 && <a href={href({ ...params, page: String(page - 1) })}>Назад</a>}
    {more && <a href={href({ ...params, page: String(page + 1) })}>Дальше</a>}
  </nav>;
}

const dayFormat = new Intl.DateTimeFormat("ru-RU", {
  weekday: "short", day: "numeric", month: "short", timeZone: "UTC",
});

function AvailableTimes({ slots, params }: { slots: BookingView[]; params: Record<string, string> }) {
  if (!slots.length) return null;
  const terms = (slot: BookingView) => [
    slot.specialist, slot.seats && `До ${slot.seats} гостей`, duration(slot), cost(slot), zoneName(slot),
  ].filter(Boolean).join(" · ");
  const first = terms(slots[0]);
  const shared = slots.every(slot => terms(slot) === first);
  return <>
    {shared && <p className={ui.terms}>{first}</p>}
    <div className={ui.times} data-compact={shared}>
      {slots.map(slot => <a key={slot.slot_id} href={href({ ...params, slot: slot.slot_id })}>
        <time dateTime={slot.starts_at.toISOString()}>{clock(slot)}</time>
        {!shared && <small>{terms(slot)}</small>}
      </a>)}
    </div>
  </>;
}

async function TimePicker({ actor, query, page }: ModuleViewProps & { page: number }) {
  const moveId = value(query.move);
  const move = moveId ? await movableBooking(actor, moveId) : undefined;
  const managing = actor.role === "admin";
  const keep = <a className={styles.scheduleLink} href={href({ filter: managing ? "schedule" : "mine" })}>{managing ? "К расписанию" : mine}</a>;
  if (moveId && !move) return <><p>Перенос уже недоступен. Проверьте статус визита и оплату.</p>{keep}</>;
  const guests = !move && cafe && /^[1-9]\d{0,2}$/.test(value(query.guests)) ? Number(query.guests) : 0;
  const party = { guests: guests ? String(guests) : "", move: moveId };
  const calendar = await availableDays(move, guests);
  const first = new Map<string, typeof calendar[number]>();
  for (const opening of calendar) {
    if (!first.has(opening.service)) first.set(opening.service, opening);
  }
  const names = [...first.keys()];
  const service = move?.service ?? (value(query.service) || (names.length === 1 ? names[0] : ""));
  if (move && !calendar.length) return <><p>Другого времени на тех же условиях пока нет. Прежнее время сохранено.</p>{keep}</>;
  if (!calendar.length && !guests) return <div className={styles.empty}>
    <p>Свободного времени пока нет. Загляните позже.</p>
    {keep}
  </div>;
  const partyPicker = !move && cafe && (guests > 0 || calendar[0]?.has_capacity) && <form className={`${styles.form} ${ui.party}`} action="/">
    <input type="hidden" name="section" value="booking" />
    <CountField key={guests} name="guests" label="Гостей" max={999} initial={guests} optional />
    <button type="submit" className={styles.secondaryAction}>Подобрать</button>
    {!!guests && <a className={styles.scheduleLink} href={href()}>Без фильтра</a>}
  </form>;
  if (!calendar.length) return <>{partyPicker}<p>Нет свободных столиков с указанным числом мест.</p></>;
  if (!service) return <div className={ui.choice}>
    {partyPicker}
    <h3>{cafe ? "Выберите столик" : "Выберите услугу"}</h3>
    <p className={ui.nextLabel}>Ближайшее свободное время</p>
    {[...first.values()].map(slot => <a key={slot.service} className={ui.opening}
      href={href({ service: slot.service, day: slot.day, ...party })}>
      <span>
        <strong>{slot.service}</strong>
        <time dateTime={slot.starts_at.toISOString()}>{formatBookingTime(slot.starts_at, slot.time_zone)}</time>
        <small>{duration(slot)} · {cost(slot)}{slot.seats ? ` · до ${slot.seats} чел.` : ""}</small>
      </span>
      <ChevronRight aria-hidden="true" size={20} />
    </a>)}
  </div>;

  const days = calendar.filter(entry => entry.service === service).map(entry => entry.day);
  const day = days.find(candidate => candidate === query.day) ?? days[0];
  const back = (names.length > 1 || !day) && <a className={styles.scheduleLink} href={href(party)}>
    {cafe ? "Все столики" : "Все услуги"}
  </a>;
  if (!day) return <><p>Для «{service}» свободного времени пока нет.</p>{back}</>;
  const params = { service, day, ...party };
  const slots = await listBookingSlots(actor, "available", service, { day, guests, move, offset: (page - 1) * 90 });
  const visible = slots.slice(0, 90);
  const selected = visible.find(slot => slot.slot_id === query.slot && slot.starts_at > new Date());
  if (selected) return <div className={`${styles.item} ${ui.review}`}>
    <h3>{move ? "Перенести визит?" : cafe ? "Проверьте бронь" : "Проверьте запись"}</h3>
    <p>{service}</p>
    {move && managing && <p>Согласуйте время с клиентом. Запись останется на его имя.</p>}
    {move && <p>Сейчас · {formatBookingTime(move.starts_at, move.time_zone)}</p>}
    <time dateTime={selected.starts_at.toISOString()}>{formatBookingTime(selected.starts_at, selected.time_zone)}</time>
    {selected.specialist && <p>{selected.specialist}</p>}
    <p>{duration(selected)} · {cost(selected)}</p>
    <ScheduleForm saveAction={changeBooking}>
      <input type="hidden" name="slot" value={selected.slot_id} />
      <input type="hidden" name="service" value={service} />
      <input type="hidden" name="day" value={day} />
      {move && <input type="hidden" name="move" value={moveId} />}
      {move?.guests && <p>Гостей · {move.guests}</p>}
      {!move && selected.seats && <CountField name="guests" label={`Гостей (до ${selected.seats})`} max={selected.seats} initial={guests || 1} />}
      <button type="submit">{move ? "Перенести на новое время" : cafe ? "Забронировать" : "Записаться"}</button>
    </ScheduleForm>
    <a className={styles.scheduleLink} href={href({ ...params, page: String(page) })}>Выбрать другое время</a>
    {move && <div>{keep}</div>}
  </div>;

  const start = Math.max(0, Math.min(days.indexOf(day) - 2, days.length - 5));
  return <div className={ui.picker}>
    {partyPicker}
    <header><h3>{service}</h3>{back}</header>
    {move && <p>Выберите новое время. До подтверждения прежняя запись сохранится. {keep}</p>}
    {query.slot && <p role="status">Время уже недоступно. Выберите другое.</p>}
    {days.length === 1 ? <p className={ui.onlyDay}>{new Date(day).toLocaleDateString("ru-RU", {
      weekday: "long", day: "numeric", month: "long", timeZone: "UTC",
    })}</p> : <nav className={ui.days} aria-label="Дни со свободным временем">
      {days.slice(start, start + 5).map(date =>
        <a key={date} aria-current={date === day ? "date" : undefined}
          href={href({ service, day: date, ...party })}>{dayFormat.format(new Date(date))}</a>)}
    </nav>}
    {days.length > 5 && <nav className={ui.dayPages} aria-label="Другие даты">
      {start > 0 && <a href={href({ service, day: days[start - 1], ...party })}>Раньше</a>}
      {start + 5 < days.length && <a href={href({ service, day: days[start + 5], ...party })}>Позже</a>}
    </nav>}
    {!visible.length && <p>На этой странице свободного времени уже нет. <a className={styles.scheduleLink} href={href({ service, ...party })}>Ближайшее время</a></p>}
    <AvailableTimes slots={visible} params={{ ...params, page: String(page) }} />
    <Pagination page={page} more={slots.length > 90} params={params} />
  </div>;
}

type VisitProps = Pick<ModuleViewProps, "actor"> & {
  slot: BookingView; page: number; filter?: BookingFilter; Notification?: ModuleTransactionControl;
};

function Visit({ actor, slot, page, filter = "schedule", Notification, compact = false }: VisitProps & { compact?: boolean }) {
  const customer = actor.role === "customer";
  const future = slot.starts_at > new Date();
  const booked = slot.status === "booked";
  const completed = slot.status === "completed";
  const payable = payments && slot.price_minor > 0 && slot.booking_id;
  const canCancel = (customer || actor.role === "admin") && booked && future && !slot.paid && !slot.pending;
  const canComplete = !customer && booked && !future && (!payable || slot.paid);
  return <article className={ui.visit}>
    <header><time dateTime={slot.starts_at.toISOString()}>{compact ? formatBookingTime(slot.starts_at, slot.time_zone) : clock(slot)}</time>
      <WorkStatus tone={completed ? "done" : booked ? "active" : "neutral"}>
        {completed ? "Завершена" : booked ? "Подтверждена" : slot.closed ? "Закрыто" : "Свободно"}
      </WorkStatus>
    </header>
    <h4>{slot.service}</h4>
    <p>{duration(slot)} · {cost(slot)}{!compact && ` · ${zoneName(slot)}`}</p>
    {slot.guests ? <p>Гостей · {slot.guests}</p> : slot.seats && <p>Мест · {slot.seats}</p>}
    {slot.specialist && <p>{slot.specialist}</p>}
    {slot.staff_id && !slot.specialist && <p>Сотрудник · MAX ID {slot.staff_id}</p>}
    {slot.closed && booked && future && !customer && <p className={ui.exception}>Время закрыто, но визит сохранён. Если принять клиента нельзя, согласуйте перенос.</p>}
    {!compact && actor.role === "admin" && future && <Editor
      label={slot.closed ? "Снять ограничение" : "Закрыть время"}
      title={slot.closed ? "Снова принимать записи?" : "Закрыть это время?"}>
      <p>{slot.service} · {formatBookingTime(slot.starts_at, slot.time_zone)}</p>
      {booked && <p>Текущая запись клиента сохранится.</p>}
      <ScheduleForm saveAction={changeAccess}>
        <input type="hidden" name="target" value={slot.slot_id} />
        <input type="hidden" name="access" value={slot.closed ? "reopen" : "close"} />
        <button type="submit">{slot.closed ? "Да, снять ограничение" : "Закрыть для новых записей"}</button>
      </ScheduleForm>
    </Editor>}
    {slot.booking_id && <p>{cafe ? "Бронь" : "Запись"} № {slot.booking_id.slice(0, 8)}</p>}
    {payable && <a className={styles.scheduleLink} href={sectionHref("payments", { kind: "booking", subject: payable })}>
      {slot.paid ? "Оплачено" : slot.pending ? "Проверить оплату" : customer ? "К оплате" : "Принять оплату"}
    </a>}

    {canCancel && slot.booking_id && <a className={styles.scheduleLink} href={href({ move: slot.booking_id })}>Перенести</a>}
    {canCancel && <Editor label={cafe ? "Отменить бронь" : "Отменить запись"}>
      <p><strong>{slot.service}</strong> · {formatBookingTime(slot.starts_at, slot.time_zone)}</p>
      <p>Эта запись останется в истории отмен и переносов.</p>
      {!customer && <p>Предупредите клиента об отмене.</p>}
      <ScheduleForm saveAction={changeBooking}>
        <input type="hidden" name="booking" value={slot.booking_id ?? ""} />
        <input type="hidden" name="action" value="cancel" />
        <input type="hidden" name="filter" value={filter} />
        <input type="hidden" name="page" value={page} />
        <button className={styles.secondaryAction} type="submit">Да, отменить</button>
      </ScheduleForm>
    </Editor>}
    {!customer && booked && future && <small>Завершить визит можно с начала записи.</small>}
    {canComplete && <ScheduleForm saveAction={changeBooking}>
      <input type="hidden" name="booking" value={slot.booking_id ?? ""} />
      <input type="hidden" name="action" value="complete" />
      <input type="hidden" name="filter" value={filter} />
      <input type="hidden" name="page" value={page} />
      <button type="submit">Завершить визит</button>
    </ScheduleForm>}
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
    if (!slot && !free) return cafe ? <div className={ui.home}>
      <a href={href()}>
        <CalendarDays aria-hidden="true" size={20} />
        <span>Расписание столиков<small>Свободного времени пока нет</small></span>
        <ChevronRight aria-hidden="true" size={18} />
      </a>
    </div> : null;
    return <div className={ui.home}>
      <a href={slot ? href({ filter, focus: slot.slot_id }) : href()}>
        <CalendarDays aria-hidden="true" size={20} />
        <span>{slot ? mine : cafe ? "Забронировать столик" : "Выбрать время"}
          {slot && <small>{formatBookingTime(slot.starts_at, slot.time_zone)} · {slot.service}</small>}
        </span><ChevronRight aria-hidden="true" size={18} />
      </a>
    </div>;
  }
  return <section className={`${styles.section} ${ui.home}`}>
    <header><h2>{cafe ? "Брони" : "Записи"}</h2><a href={href()}>Расписание</a></header>
    {admin && !free && <div className={ui.closedSchedule}>
      <strong>Нет свободного времени для записи</strong>
      <p>Добавьте свободное время в расписание. Оно появится у клиентов сразу после сохранения.</p>
      <a className={styles.primary} href={href({ add: cafe ? "manual" : "catalog" })}>Открыть время для записи</a>
    </div>}
    {!visits.length && (!admin || free) && <p>{cafe ? "Новых броней пока нет." : "Ближайших записей пока нет."}</p>}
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
  if (actor.role === "admin" && value(query.move)) return <section className={styles.section}>
    <h2 id="booking-title">Перенос записи</h2>
    {status && <p role="status">{status}</p>}
    <TimePicker actor={actor} query={query} page={page} />
  </section>;
  const adding = actor.role === "admin" && !!query.add;
  const history = actor.role !== "staff" && (customer ? filter === "mine" : filter === "completed");
  if (!adding && history && query.history === "released") {
    const rows = await releasedBookings(actor, (page - 1) * 30);
    return <section className={styles.section}>
      <a className={styles.scheduleLink} href={href({ filter })}>Назад к записям</a>
      <h2>Отмены и переносы</h2>
      <p>Здесь указано прежнее время. При переносе новая запись появится в разделе «{customer ? cafe ? "Мои брони" : "Мои записи" : "Расписание"}».</p>
      {!rows.length && <p>На этой странице нет отмен или переносов.</p>}
      {rows.map(row => <article key={row.id} className={ui.releasedVisit}>
        <strong>{row.service}</strong>
        <time dateTime={row.starts_at.toISOString()}>{formatBookingTime(row.starts_at, row.time_zone, true)}</time>
        <small>№ {row.id.slice(0, 8)} · Время освобождено</small>
      </article>)}
      <Pagination page={page} more={rows.length > 30} params={{ filter, history: "released" }} />
    </section>;
  }
  const slots = adding || filter === "available" ? [] : await listBookingSlots(actor, filter, "", {
    offset: (page - 1) * 90, focus: value(query.focus),
  });
  return <section aria-labelledby="booking-title" className={styles.section}>
    <header className={ui.scheduleHead}>
      <h2 id="booking-title">{adding ? "Добавить время" : heading}</h2>
      {actor.role === "admin" && (adding
        ? <a className={styles.secondary} href={href()}>Назад</a>
        : <a className={styles.primary} href={href({ add: cafe ? "manual" : "catalog" })}>+ Добавить время</a>)}
    </header>
    {!adding && actor.role === "admin" && <TimeOff actor={actor} />}
    {!adding && <WorkflowFilters section="booking" parameter="filter" current={filter} options={options} label="Вид расписания" />}
    {!adding && history && <a className={styles.scheduleLink} href={href({ filter, history: "released" })}>Отмены и переносы</a>}
    {status && (!["booked", "moved"].includes(value(query.booking)) || slots.some(slot => slot.slot_id === query.focus && slot.status === "booked")) &&
      <p role="status">{status}</p>}
    {adding ? <AddTime actor={actor} query={query} hasCatalog={hasCatalog} /> : filter === "available" ? <TimePicker actor={actor} query={query} page={page} /> : <>
      {!slots.length && <p className={styles.empty}>{filter === "mine" ? cafe ? "Здесь появятся ваши брони." : "Здесь появятся ваши записи."
        : filter === "closed" ? "Закрытых интервалов на этой странице нет."
        : filter === "confirmed" ? "На этой странице нет подтверждённых записей."
        : filter === "free" ? "На этой странице нет свободного времени для записи."
        : filter === "completed" ? "Здесь появятся завершённые визиты за последние 30 дней."
        : page > 1 || query.focus ? "Пока нет записей на это время."
        : actor.role === "admin" ? "Расписание пусто. Нажмите «Добавить время», чтобы открыть запись для клиентов."
        : "Ближайших записей нет. Здесь появятся время визита и детали записи."}</p>}
      {filter === "mine" && !slots.length && <a className={styles.primary} href={href()}>Выбрать время</a>}
      {[...groupBookingDays(slots.slice(0, 90))].map(([date, entries]) => <div key={date} className={styles.dayGroup}>
        <h3>{date}</h3>
        {entries.map(slot => <Visit key={slot.slot_id} actor={actor} slot={slot} page={page} filter={filter} Notification={Notification} />)}
      </div>)}
      <Pagination page={page} more={slots.length > 90} params={{ filter, focus: value(query.focus) }} />
    </>}
  </section>;
}
