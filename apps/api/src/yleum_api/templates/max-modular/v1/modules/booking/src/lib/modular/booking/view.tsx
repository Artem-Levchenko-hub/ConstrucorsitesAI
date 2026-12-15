import { Choices, CountField, Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { CalendarDays, ChevronRight } from "lucide-react";
import { requireModuleAdmin, resolveModuleActor, type ModuleTransactionControl, type ModuleViewProps } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { rubles } from "@/lib/modular/money";
import { sectionHref } from "@/lib/modular/navigation";
import { WorkStatus, WorkflowFilters } from "@/lib/modular/workflow";
import {
  canManageVisits, joinWaitlist, waitingServices, waiting, resolveWait, saveAbsence, listAbsences, removeAbsence,
  proposeMove, visitOffers, answerOffer,
  setScheduleAccess, extendServices, addBookingSlot, availableDays, hasAvailableTime, listBookableServices, listBookingSlots, listBookingTeam, listCatalogBookingAvailability,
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
  extended: "Услуги добавлены в расписание. Клиент выбирает одну из них на свободное время.",
  noMatching: "Нет подходящих часов для изменения. Проверьте даты, мастера, длительность и цены.",
  added: "Время добавлено в расписание.",
  skippedDays: "Расписание сохранено. Часы, попавшие на выходные или отпуск, пропущены.",
  allAway: "Все выбранные часы попали на выходные или отпуск. Измените даты.",
  away: "Выходные сохранены. Эти даты будут пропущены и в новых сменах.",
  back: "Выходные удалены. Проверьте расписание и добавьте недостающие часы.",
  waiting: "Пожелания сохранены. Подходящее время появится здесь.",
  alreadyWaiting: "Такие пожелания уже сохранены.",
  left: "Поиск остановлен. Подтверждённые записи сохранены.",
  proposed: "Предложение появилось у клиента в приложении. До его согласия запись остаётся прежней.",
  declined: "Предложение снято. Запись сохранена.",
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
  const actor = await requireModuleAdmin();
  const result = await addBookingSlot(actor, form, fromCatalog);
  return href({ booking: result, ...(!["added", "skippedDays"].includes(result) ? { add: fromCatalog ? "catalog" : "manual" } : {}) });
}

async function extendAction(form: FormData) {
  "use server";
  const booking = await extendServices(await requireModuleAdmin(), form);
  return href({ booking, filter:"schedule" });
}

function ServiceOptions({ services }: { services: Awaited<ReturnType<typeof listBookableServices>> }) {
  return <fieldset className={ui.services}>
    <legend>Услуги на выбор</legend>
    <small>Отметьте услуги одинаковой длительности. Когда клиент выберет одну, время займётся для всех.</small>
    {services.map(service => <label key={service.id}>
      <input type="checkbox" name="service" value={service.id} defaultChecked={services.length === 1} />
      <span>{service.name}</span><strong>{cost(service)}</strong>
    </label>)}
  </fieldset>;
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
    <ScheduleForm saveAction={changeAbsence}>
      <Choices label="Сотрудник" name="staff" required initial={members.length === 1 ? members[0].max_user_id : undefined}
        options={members.map(member => [member.max_user_id, memberLabel(member)])} />
      <div className={ui.pair}>
        <label>Первый день<input type="date" name="first" required /></label>
        <label>Последний день включительно<input type="date" name="last" required /></label>
      </div>
      <p>Закроются часы сотрудника по местному времени расписания. При добавлении новых смен эти даты пропустятся автоматически.</p>
      <p>Записанные клиенты сохранят свои визиты. Список появится в разделе «Закрыто». Перенос согласуйте с каждым клиентом.</p>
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
      const booking = form.get("propose") === "yes"
        ? await proposeMove(actor, move, focus)
        : await moveBooking(actor, move, focus, form.get("switch") === "yes");
      return href(booking === "unavailable" ? { booking, move, propose: value(form.get("propose")), day: value(form.get("day")) }
        : { booking, filter: actor.role === "customer" ? "mine" : "schedule", focus: booking === "proposed" ? value(form.get("original")) : focus });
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

function dateOnly(value: string) {
  return new Date(value).toLocaleDateString("ru-RU", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
}

function period(first: string, last: string) {
  return first === last ? dateOnly(first) : dateOnly(first) + " — " + dateOnly(last);
}

async function changeAbsence(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const booking = form.has("remove") ? await removeAbsence(actor, value(form.get("remove"))) : await saveAbsence(actor, form);
  return href({ booking, filter: "closed" });
}

async function Exceptions({ actor }: Pick<ModuleViewProps,"actor">) {
  const away = await listAbsences(actor);
  if (!away.length) return null;
  return <section className={ui.requests}>
    <h3>Выходные и отпуска</h3>
    {away.map(row => <article key={row.id} className={ui.request}>
      <strong>{period(row.first,row.last)}</strong>
      <span>{row.name}</span>
      {actor.role === "admin" && <Editor label="Убрать выходные" title="Открыть эти даты?">
        <p>{row.name} · {period(row.first,row.last)}</p>
        <p>Откроются уже созданные часы без других ограничений. Пропущенные смены можно добавить отдельно.</p>
        <ScheduleForm saveAction={changeAbsence}>
          <input type="hidden" name="remove" value={row.id} />
          <button type="submit">Убрать выходные</button>
        </ScheduleForm>
      </Editor>}
    </article>)}
  </section>;
}

async function waitAction(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor || actor.role !== "customer") return "/";
  const target = form.has("target") ? value(form.get("target")) : null;
  const booking = form.has("request")
    ? await resolveWait(actor, value(form.get("request")), target, value(form.get("guests")))
    : await joinWaitlist(actor, form);
  return booking === "booked" ? href({booking,filter:"mine",focus:target ?? ""}) : href({queue:"yes",booking});
}

async function Waitlist({ actor, query, hasCatalog, page }: ModuleViewProps & {hasCatalog:boolean;page:number}) {
  const customer = actor.role === "customer";
  const [rows,services] = await Promise.all([waiting(actor,(page-1)*30),customer ? waitingServices(hasCatalog) : []]);
  const service = value(query.service);
  const selected = services.find(row => row.service === service)?.service ?? "";
  return <>
    <a className={styles.scheduleLink} href={href()}>К расписанию</a>
    <p>{customer ? "Когда появится подходящее время, вы увидите его здесь и на главной. Подтвердите запись, пока время свободно." :
      "Смотрите, на какие даты есть спрос. Как только в расписании появится подходящее время, клиент увидит предложение в приложении."}</p>
    {customer && <Editor primary label="Встать в лист ожидания" title="Когда вам удобно?">
      <ScheduleForm saveAction={waitAction}>
        <Choices label={cafe ? "Что бронируем" : "Услуга"} name="service" initial={selected}
          options={[["",cafe ? "Любой вариант" : "Любая услуга"], ...services.map(row => [row.service,row.service] as const)]} />
        {cafe && <CountField name="guests" label="Число гостей для подбора столика" optional max={999} />}
        <div className={ui.pair}>
          <label>С какой даты<input type="date" name="first" required /></label>
          <label>По какую включительно<input type="date" name="last" required /></label>
        </div>
        <div className={ui.pair}>
          <label>Начало с<input type="time" name="earliest" defaultValue="00:00" required /></label>
          <label>Начало до<input type="time" name="latest" defaultValue="23:59" required /></label>
        </div>
        <small>По местному времени расписания. Для одного дня укажите одинаковые даты.</small>
        <button data-visual-form-action="" type="submit">Подобрать время</button>
      </ScheduleForm>
    </Editor>}
    {!rows.length && <p className={styles.empty}>{customer ? "Здесь появятся ваши пожелания и подходящее время." : "Пока никто не ждёт записи."}</p>}
    <div className={ui.requests}>{rows.slice(0,30).map(row => {
      const match = row.match;
      return <article data-visual-card="" className={ui.request} key={row.id}>
        <WorkStatus tone={match ? "active" : "neutral"}>{match ? "Есть свободное время" : "Ищем время"}</WorkStatus>
        <h3>{row.wanted || (cafe ? "Любой вариант" : "Любая услуга")}</h3>
        <span>{period(row.first,row.last)}</span>
        <small>{row.earliest === "00:00" && row.latest === "23:59" ? "В любое время" : row.earliest + "–" + row.latest}
          {row.guests && " · гостей " + row.guests}</small>
        {match && <div className={ui.proposal}>
          <strong>{formatBookingTime(match.starts_at,match.time_zone)}</strong>
          <p>{match.service}{match.specialist && " · " + match.specialist}</p>
          <p>{duration(match)} · {cost(match)}{match.seats && " · мест " + match.seats}</p>
          {customer && <ScheduleForm saveAction={waitAction}>
            <input type="hidden" name="request" value={row.id} />
            <input type="hidden" name="target" value={match.slot_id} />
            {match.seats && !row.guests && <CountField name="guests" label="Гостей" max={match.seats} initial={1} />}
            <button data-visual-primary="" data-visual-form-action="" type="submit">{cafe ? "Подтвердить бронь" : "Записаться на это время"}</button>
          </ScheduleForm>}
        </div>}
        {customer && <ScheduleForm saveAction={waitAction}>
          <input type="hidden" name="request" value={row.id} />
          <button className={styles.secondaryAction} type="submit">Перестать ждать</button>
        </ScheduleForm>}
      </article>;
    })}</div>
    <Pagination page={page} more={rows.length>30} params={{queue:"yes"}} />
  </>;
}

type VisitOffer = Awaited<ReturnType<typeof visitOffers>>[number];

async function respond(form: FormData) {
  "use server";
  const actor = await resolveModuleActor();
  if (!actor) return "/";
  const booking = await answerOffer(actor,value(form.get("booking")),value(form.get("offer")),value(form.get("decision")));
  return href({ booking, filter: actor.role === "customer" ? "mine" : "schedule",
    focus: value(form.get(booking === "moved" ? "target" : "original")) });
}

function Offer({ customer, canManage, slot, offer }: { customer:boolean; canManage:boolean; slot:BookingView; offer:VisitOffer }) {
  const fields = <>
    <input type="hidden" name="booking" value={slot.booking_id ?? ""} />
    <input type="hidden" name="offer" value={offer.id} />
    <input type="hidden" name="target" value={offer.slot_id} />
    <input type="hidden" name="original" value={slot.slot_id} />
  </>;
  return <div className={ui.proposal}>
    <h4>{!offer.free ? "Предложенное время уже недоступно" : customer ? "Вам предлагают перенос" : "Ждём решения клиента"}</h4>
    <strong>{formatBookingTime(offer.starts_at,offer.time_zone)}</strong>
    <p>{offer.specialistChanged ? "Другой специалист" : "Тот же специалист"}{offer.specialist && " · " + offer.specialist}</p>
    <p>Цена и длительность прежние. Пока перенос не подтверждён, действует исходная запись.</p>
    {customer && offer.free && <ScheduleForm saveAction={respond}>
      {fields}<input type="hidden" name="decision" value="accept" />
      <button data-visual-form-action="" type="submit">Согласиться и перенести</button>
    </ScheduleForm>}
    {(customer || canManage) && <ScheduleForm saveAction={respond}>
      {fields}<input type="hidden" name="decision" value="dismiss" />
      <button type="submit" className={styles.secondaryAction}>{customer ? "Оставить прежнюю запись" : "Отозвать предложение"}</button>
    </ScheduleForm>}
  </div>;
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
  const salon = hasCatalog && composition.composition.preset === "beauty";
  const fromCatalog = hasCatalog && (!cafe || query.add === "catalog");
  return <section className={`${styles.item} ${ui.add}`}>
    {hasCatalog && cafe && <nav className={styles.filters} aria-label="Что бронируют">
      <a href={href({ add: "manual" })} aria-current={!fromCatalog || undefined}>Столик</a>
      <a href={href({ add: "catalog" })} aria-current={fromCatalog || undefined}>Из меню</a>
    </nav>}
    {!team.length && <p>Кто будет принимать гостей? <a className={styles.scheduleLink} href={sectionHref("team")}>Добавить участника команды</a></p>}
    {fromCatalog && !services.length && <p>Сначала добавьте видимую услугу в <a className={styles.scheduleLink} href={sectionHref("catalog")}>каталог</a>.</p>}
    {salon && !!team.length && services.length > 1 &&
      <Editor label="Добавить услуги в открытые часы" title="Расширить выбор услуг">
        <ScheduleForm saveAction={extendAction}>
          <p>Выберите текущие и дополнительные услуги. Изменятся только свободные часы с совпадающими услугами, ценами и длительностью. Брони сохранятся.</p>
          <Choices label="Мастер" name="staff" required initial={team.length === 1 ? team[0].max_user_id : undefined}
            options={team.map(member => [member.max_user_id, memberLabel(member)])} />
          <ServiceOptions services={services} />
          <Choices label="Длительность" name="minutes" initial="60" required
            options={["15","30","45","60","90","120"].map(n => [n,n+" мин"])} />
          <label>С какой даты<input type="date" name="first" required /></label>
          <label>По какую включительно<input type="date" name="last" required /></label>
          <button type="submit">Добавить услуги</button>
        </ScheduleForm>
      </Editor>}
    {!!team.length && (!fromCatalog || !!services.length) &&
      <ScheduleForm key={String(fromCatalog)} saveAction={createSlot.bind(null, fromCatalog)}>
        <section>
          {salon ? <ServiceOptions services={services} /> : fromCatalog ? <Choices label="Услуга из каталога" name="service" required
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
    slot.specialist, slot.specialistChanged && "Другой специалист", slot.seats && `До ${slot.seats} гостей`, duration(slot), cost(slot), zoneName(slot),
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
  const source = moveId ? await movableBooking(actor, moveId) : undefined;
  const managing = actor.role !== "customer";
  const proposing = managing && (query.propose === "yes" || actor.role === "staff");
  const move = source && { ...source, anyStaff: !managing || proposing };
  const keep = <a className={styles.scheduleLink} href={href({ filter: managing ? "schedule" : "mine" })}>{managing ? "К расписанию" : mine}</a>;
  if (moveId && !move) return <><p>Перенос уже недоступен. Проверьте статус визита и оплату.</p>{keep}</>;
  const guests = !move && cafe && /^[1-9]\d{0,2}$/.test(value(query.guests)) ? Number(query.guests) : 0;
  const party = { guests: guests ? String(guests) : "", move: moveId, ...(proposing ? {propose:"yes",original:value(query.original)} : {}) };
  const calendar = await availableDays(move, guests);
  const first = new Map<string, typeof calendar[number]>();
  for (const opening of calendar) {
    if (!first.has(opening.service)) first.set(opening.service, opening);
  }
  const names = [...first.keys()];
  const service = move?.service ?? (value(query.service) || (names.length === 1 ? names[0] : ""));
  if (move && !calendar.length) return <><p>Другого времени на тех же условиях пока нет. Прежнее время сохранено.</p>{keep}</>;
  if (!calendar.length && !guests) return <div className={styles.empty}>
    <p>Свободного времени пока нет. Оставьте удобные даты в листе ожидания.</p>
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
    <h3>{proposing ? "Предложить клиенту это время?" : move ? "Перенести визит?" : cafe ? "Проверьте бронь" : "Проверьте запись"}</h3>
    <p>{service}</p>
    {move && managing && <p>{proposing
      ? "Клиент увидит предложение в приложении. Время останется доступным до подтверждения. Новое предложение заменит предыдущее."
      : "Оформляйте перенос только после согласования времени с клиентом."}</p>}
    {move && <p>Сейчас · {formatBookingTime(move.starts_at, move.time_zone)}{move.specialist && " · " + move.specialist}</p>}
    <time dateTime={selected.starts_at.toISOString()}>{formatBookingTime(selected.starts_at, selected.time_zone)}</time>
    {selected.specialistChanged && <strong>Другой специалист</strong>}
    {selected.specialist && <p>{selected.specialist}</p>}
    <p>{duration(selected)} · {cost(selected)}</p>
    <ScheduleForm saveAction={changeBooking}>
      <input type="hidden" name="slot" value={selected.slot_id} />
      <input type="hidden" name="service" value={service} />
      <input type="hidden" name="day" value={day} />
      {move && <input type="hidden" name="move" value={moveId} />}
      {proposing && <><input type="hidden" name="propose" value="yes" /><input type="hidden" name="original" value={value(query.original)} /></>}
      {move && !managing && selected.specialistChanged && <input type="hidden" name="switch" value="yes" />}
      {move?.guests && <p>Гостей · {move.guests}</p>}
      {!move && selected.seats && <CountField name="guests" label={`Гостей (до ${selected.seats})`} max={selected.seats} initial={guests || 1} />}
      <button data-visual-primary="" data-visual-form-action="" type="submit">{proposing ? "Предложить перенос" : selected.specialistChanged ? "Перейти к другому специалисту" : move ? "Перенести на новое время" : cafe ? "Забронировать" : "Записаться"}</button>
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
  canManage: boolean; offer?: VisitOffer;
  slot: BookingView; page: number; filter?: BookingFilter; Notification?: ModuleTransactionControl;
};

function Visit({ actor, canManage, offer, slot, page, filter = "schedule", Notification, compact = false }: VisitProps & { compact?: boolean }) {
  const customer = actor.role === "customer";
  const future = slot.starts_at > new Date();
  const alternatives = (slot.alternatives?.length ?? 0) > 1 ? slot.alternatives : undefined;
  const booked = slot.status === "booked";
  const completed = slot.status === "completed";
  const payable = payments && slot.price_minor > 0 && slot.booking_id;
  const movable = booked && future && !slot.paid && !slot.pending;
  const canCancel = (customer || actor.role === "admin") && movable;
  const awaitingPayment = Boolean(payable && !slot.paid);
  const canComplete = canManage && booked && !future && !awaitingPayment;
  return <article data-visual-card="" className={ui.visit}>
    <header><time dateTime={slot.starts_at.toISOString()}>{compact ? formatBookingTime(slot.starts_at, slot.time_zone) : clock(slot)}</time>
      <WorkStatus tone={completed ? "done" : booked ? "active" : "neutral"}>
        {completed ? "Завершена" : booked ? "Подтверждена" : slot.closed ? "Закрыто" : "Свободно"}
      </WorkStatus>
    </header>
    {alternatives ? <ul className={ui.offers}>{alternatives.map(item =>
      <li key={item.service}><span>{item.service}</span><strong data-visual-price="">{cost(item)}</strong></li>)}</ul> : <h4>{slot.service}</h4>}
    <p>{duration(slot)}{!alternatives && " · " + cost(slot)}{!compact && ` · ${zoneName(slot)}`}</p>
    {slot.guests ? <p>Гостей · {slot.guests}</p> : slot.seats && <p>Мест · {slot.seats}</p>}
    {slot.specialist && <p>{slot.specialist}</p>}
    {slot.staff_id && !slot.specialist && <p>Сотрудник · MAX ID {slot.staff_id}</p>}
    {slot.closed && booked && future && !customer && <p className={ui.exception}>Время закрыто, но визит сохранён. Если принять клиента нельзя, согласуйте перенос.</p>}
    {slot.absent && customer && booked && future && <p>Запись сохранена. Уточните у организатора, состоится ли визит в это время.</p>}
    {slot.absent && !customer && <small>Выходной или отпуск. Даты можно проверить в разделе «Закрыто».</small>}
    {!compact && actor.role === "admin" && future && !slot.absent && <Editor
      label={slot.closed ? "Снять ограничение" : "Закрыть время"}
      title={slot.closed ? "Снова принимать записи?" : "Закрыть это время?"}>
      <p>{alternatives ? "Все услуги" : slot.service} · {formatBookingTime(slot.starts_at, slot.time_zone)}</p>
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

    {offer && <Offer customer={customer} canManage={canManage} slot={slot} offer={offer} />}
    {canManage && movable && slot.booking_id &&
      <a className={styles.scheduleLink} href={href({ move:slot.booking_id, propose:"yes", original:slot.slot_id })}>
        {offer ? "Предложить другой вариант" : "Предложить перенос клиенту"}
      </a>}
    {canCancel && slot.booking_id && <a className={styles.scheduleLink} href={href({ move: slot.booking_id })}>{customer ? "Перенести" : "Перенести по договорённости"}</a>}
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
    {canManage && booked && !canComplete && <p className={ui.completionHint}>
      {future
        ? awaitingPayment ? "Завершить визит можно после начала записи и подтверждения оплаты." : "Завершить визит можно с начала записи."
        : "Чтобы завершить визит, дождитесь подтверждения оплаты."}
    </p>}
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
  const [visits, free, canManage, offers, matches] = await Promise.all([
    listBookingSlots(actor, filter, "", { compact: true }),
    customer || admin ? hasAvailableTime() : false, canManageVisits(actor), visitOffers(actor),
    customer ? waiting(actor,0,true) : [],
  ]);
  if (customer) {
    const slot = visits[0];
    if (!slot && !free && !matches.length) return <div className={ui.home}>
      <a href={href({ queue: "yes" })}>
        <CalendarDays aria-hidden="true" size={20} />
        <span>Лист ожидания<small>Свободного времени пока нет. Укажите удобные даты.</small></span>
        <ChevronRight aria-hidden="true" size={18} />
      </a>
    </div>;
    return <div className={ui.home}>
      {offers.length>0 && <a href={href({filter,focus:offers[0].original})}>
        {offers[0].free ? "Вам предлагают перенос" : "Изменилось предложение переноса"}<ChevronRight aria-hidden="true" size={18} />
      </a>}
      {matches.length>0 && <a href={href({queue:"yes"})}>Нашлось время по вашим пожеланиям<ChevronRight aria-hidden="true" size={18} /></a>}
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
    {visits.map(slot => <Visit key={slot.slot_id} actor={actor} slot={slot} page={1} compact canManage={canManage} offer={offers.find(o=>o.source===slot.booking_id)} />)}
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
  if (query.queue === "yes") return <section className={styles.section}>
    <h2 id="booking-title">Лист ожидания</h2>
    {status && <p role="status">{status}</p>}
    <Waitlist actor={actor} query={query} hasCatalog={hasCatalog} page={page} />
  </section>;
  const canManage = await canManageVisits(actor);
  if (canManage && value(query.move)) return <section className={styles.section}>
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
      {rows.map(row => <article data-visual-card="" key={row.id} className={ui.releasedVisit}>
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
  const offers = !adding && (filter === "mine" || !customer) ? await visitOffers(actor) : [];
  return <section aria-labelledby="booking-title" className={styles.section}>
    <header className={ui.scheduleHead}>
      <h2 id="booking-title">{adding ? "Добавить время" : heading}</h2>
      {actor.role === "admin" && (adding
        ? <a className={styles.secondary} href={href()}>Назад</a>
        : <a className={styles.primary} href={href({ add: cafe ? "manual" : "catalog" })}>+ Добавить время</a>)}
    </header>
    {!adding && !query.move && <div className={ui.tools}>
      {actor.role === "admin" && <TimeOff actor={actor} />}
      <a className={styles.scheduleLink} href={href({queue:"yes",service:value(query.service)})}>Лист ожидания</a>
    </div>}
    {!adding && actor.role === "staff" && !canManage && <p>Расписание доступно только для просмотра.</p>}
    {!adding && <WorkflowFilters section="booking" parameter="filter" current={filter} options={options} label="Вид расписания" />}
    {!adding && filter === "closed" && <Exceptions actor={actor} />}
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
      {filter === "mine" && !slots.length && <a data-visual-primary="" className={styles.primary} href={href()}>Выбрать время</a>}
      {[...groupBookingDays(slots.slice(0, 90))].map(([date, entries]) => <div key={date} className={styles.dayGroup}>
        <h3>{date}</h3>
        {entries.map(slot => <Visit key={slot.slot_id} actor={actor} slot={slot} page={page} filter={filter} canManage={canManage} offer={offers.find(o=>o.source===slot.booking_id)} Notification={Notification} />)}
      </div>)}
      <Pagination page={page} more={slots.length > 90} params={{ filter, focus: value(query.focus) }} />
    </>}
  </section>;
}
