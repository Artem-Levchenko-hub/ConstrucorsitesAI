import { newBusinessAction } from "@/lib/modular/business-trial";
import { z } from "zod";
import { lockAdmin, staffCanWrite } from "@/lib/modular/access";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { money } from "@/lib/modular/money";
import { inProjectTransaction, queueStatus } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";

const bookingSlot = z.object({
  service: z.string().trim().min(1).max(120),
  price: money.optional(),
  seats: z.union([z.literal(""), z.string().regex(/^[1-9]\d{0,2}$/).transform(Number)]).optional(),
  staff: z.string().regex(/^\d{1,20}$/),
  start: z.string().datetime(),
  count: z.string().regex(/^(?:[1-9]|[1-3][0-9]|4[0-8])$/).default("1").transform(Number),
  minutes: z.enum(["15", "30", "45", "60", "90", "120"]).transform(Number),
  timeZone: z.string().max(80).refine(value => {
    if (!value) return false;
    try { new Intl.DateTimeFormat("ru-RU", { timeZone: value }); return true; }
    catch { return false; }
  }),
});

export type BookingView = {
  alternatives?: { service: string; price_minor: number }[];
  slot_id: string;
  closed: boolean;
  absent: boolean;
  specialistChanged: boolean;
  specialist: string | null;
  service: string;
  starts_at: Date;
  ends_at: Date;
  time_zone: string;
  price_minor: number;
  booking_id: string | null;
  status: "booked" | "completed" | null;
  paid: boolean;
  pending: boolean;
  staff_id: string | null;
  seats: number | null;
  guests: number | null;
};
export type BookingFilter = "available" | "mine" | "schedule" | "confirmed" | "free" | "closed" | "completed";

const paymentRequired = composition.install_order.includes("payments");
const onlinePayment = composition.composition.integrations.some(id => id === "yookassa");
const paid = "exists (select 1 from module_payments p where p.kind = 'booking' and p.subject_id = booking.id)";
const pending = "exists (select 1 from module_online_payments p where p.kind = 'booking' and p.subject_id = booking.id and p.state <> 'canceled')";
const localDay = "to_char(slot.starts_at at time zone slot.time_zone, 'YYYY-MM-DD')";
// End is exclusive. A visit finishing exactly at midnight does not touch the next day.
function duringAbsence(staff = "slot.staff_id", start = "slot.starts_at", end = "slot.ends_at", zone = "slot.time_zone") {
  return `exists (select 1 from module_booking_absences away where away.staff_id = ${staff}
    and away.last_day >= ((${start}) at time zone ${zone})::date
    and away.first_day <= ((${end} - interval '1 microsecond') at time zone ${zone})::date)`;
}
const openSlot = `not exists (select 1 from module_booking_closures c where c.slot_id = slot.id)
  and not ${duringAbsence()}`;
const specialist = "(select concat_ws(' · ', display_name, nullif(position_name, '')) from module_team_profiles where max_user_id = slot.staff_id)";
// A salon hour can have several immutable offers. Keep their IDs and prices
// stable for receipts, moves and cancelled visits. Capacity belongs to the master.
const salon = composition.composition.preset === "beauty";
const sameHour = "peer.staff_id = slot.staff_id and peer.starts_at = slot.starts_at and peer.ends_at = slot.ends_at";
const unclaimed = salon ? `not exists (
  select 1 from module_booking_slots peer join module_bookings visit on visit.slot_id = peer.id
  where ${sameHour} and visit.status <> 'cancelled'
)` : "true";
const available = `booking.id is null and slot.starts_at > now() and ${openSlot} and ${unclaimed}
  and exists (select 1 from module_team where max_user_id = slot.staff_id)`;
const fromSlots = `from module_booking_slots as slot
  left join module_booking_capacity as capacity on capacity.slot_id = slot.id
  left join module_bookings as booking on booking.slot_id = slot.id and booking.status <> 'cancelled'`;

type Move = Pick<BookingView, "service" | "price_minor" | "starts_at" | "ends_at" | "time_zone" | "guests"> & { staff_id: string; specialist: string | null; anyStaff?: boolean };

function moveValues(move?: Move) {
  return move ? [move.service, move.price_minor, move.ends_at.getTime() - move.starts_at.getTime(), move.guests, move.anyStaff ? null : move.staff_id]
    : [null, null, null, null, null];
}

// The picker and the final transaction offer exactly the same terms. No
// payment or notification identifier is reused for the replacement booking.
function sameTerms(first: number) {
  return `($${first}::text is null or (
    slot.service = $${first} and slot.price_minor = $${first + 1}::integer
    and ($${first + 4}::text is null or slot.staff_id = $${first + 4})
    and slot.ends_at - slot.starts_at = $${first + 2}::bigint * interval '1 millisecond'
    and ((capacity.seats is null and $${first + 3}::integer is null) or capacity.seats >= $${first + 3})
  ))`;
}

type Opening = Pick<BookingView, "service" | "starts_at" | "ends_at" | "time_zone" | "price_minor" | "seats"> & {
  day: string; has_capacity: boolean;
};

export async function availableDays(move?: Move, guests = 0) {
  // Keep the entire first matching slot together. A later table's capacity
  // or price must never be shown against an earlier start.
  return (await pool.query<Opening>(`
    select * from (
      select distinct on (slot.service, ${localDay})
        slot.service, ${localDay} as day, slot.starts_at, slot.ends_at,
        slot.time_zone, slot.price_minor, capacity.seats,
        bool_or(capacity.seats is not null) over () as has_capacity
      ${fromSlots} where ${available} and ${sameTerms(1)}
        and ($6::integer = 0 or capacity.seats >= $6)
      order by slot.service, ${localDay}, slot.starts_at, slot.id
    ) openings order by starts_at, service
  `, [...moveValues(move), guests])).rows;
}

export async function hasAvailableTime() {
  return (await pool.query(`select 1 ${fromSlots} where ${available} limit 1`)).rowCount === 1;
}

export async function listBookingSlots(actor: ModuleActor, filter: BookingFilter, service: string,
  options: { day?: string; compact?: boolean; offset?: number; focus?: string; guests?: number; move?: Move } = {}): Promise<BookingView[]> {
  // Collapse free alternatives before paging the staff calendar. A booked hour
  // shows just the service actually chosen. Customer time pickers stay per offer.
  const group = salon && actor.role !== "customer" && filter !== "available";
  const result = await pool.query<BookingView>(`
    select ${group ? "options.alternatives," : ""} slot.id as slot_id, not (${openSlot}) as closed, ${duringAbsence()} as absent,
          ($16::text is not null and slot.staff_id <> $16) as "specialistChanged",
          ${specialist} as specialist, slot.service, slot.starts_at, slot.ends_at, slot.time_zone, slot.price_minor,
          case when $2 = 'admin' then slot.staff_id end as staff_id,
          booking.id as booking_id, booking.status, capacity.seats, party.guests,
          ${paymentRequired ? paid : "false"} as paid, ${onlinePayment ? pending : "false"} as pending
    ${fromSlots}
    ${group ? `left join lateral (
      select (array_agg(peer.id order by peer.id))[1] as representative,
        jsonb_agg(jsonb_build_object('service',peer.service,'price_minor',peer.price_minor) order by peer.service) as alternatives
      from module_booking_slots peer where ${sameHour}
    ) options on booking.id is null` : ""}
    left join module_booking_parties as party on party.booking_id = booking.id
    where ${group ? `(booking.id is not null or (slot.id = options.representative and ${unclaimed})) and` : ""}
      ($2 <> 'staff' or slot.staff_id = $1 or ($3 = 'available' and $16::text is not null))
      and ($2 <> 'customer' or booking.id is null or booking.customer_id = $1)
      and ($4 = '' or slot.service = $4)
      and ($5 = '' or ${localDay} = $5)
      and ($10::integer = 0 or capacity.seats >= $10)
      and ${sameTerms(11)}
      and (not $6::boolean or (booking.status = 'booked' and ($2 <> 'customer' or slot.ends_at > now())))
      and case $3
        when 'available' then ${available}
        when 'closed' then $2 <> 'customer' and slot.starts_at > now() and not (${openSlot})
        when 'free' then $2 <> 'customer' and ${available}
        when 'confirmed' then $2 <> 'customer' and booking.status = 'booked' and slot.starts_at >= now() - interval '30 days'
        when 'mine' then booking.customer_id = $1 and slot.starts_at >= now() - interval '30 days'
        when 'completed' then booking.status = 'completed' and slot.starts_at >= now() - interval '30 days'
        else (slot.starts_at > now() and booking.id is null and ${openSlot})
          or (booking.status = 'booked' and slot.starts_at >= now() - interval '30 days')
      end
    order by (slot.id::text = $7) desc,
             case when $6::boolean and $2 <> 'customer' then slot.starts_at end,
             case when $3 <> 'completed' then (slot.starts_at <= now()) end,
             case when slot.starts_at > now() and $3 <> 'completed' then slot.starts_at end asc,
             slot.starts_at desc, slot.id
    limit $8 offset $9
  `, [actor.id, actor.role, filter, service, options.day ?? "", !!options.compact, options.focus ?? "",
    options.compact ? 2 : 91, options.offset ?? 0, options.guests ?? 0, ...moveValues(options.move), options.move?.staff_id ?? null]);
  return result.rows;
}

export async function listBookingTeam(actor: ModuleActor) {
  if (actor.role !== "admin") return [];
  return (await pool.query<{ max_user_id: string; role: "admin" | "staff"; display_name: string | null }>(`
    select max_user_id, role, display_name from module_team left join module_team_profiles using (max_user_id) where max_user_id ~ '^[0-9]{1,20}$'
    order by (role = 'staff') desc, granted_at, max_user_id
  `)).rows;
}

const bookable = `item.visible and not exists (
  select 1 from module_catalog_kind where item_id = item.id and kind = 'product'
)`;
export async function listBookableServices() {
  return (await pool.query<{ id: string; name: string; price_minor: number }>(`
    select id, name, price_minor from module_catalog_items item where ${bookable}
      order by name, id limit 150
  `)).rows;
}

export async function listCatalogBookingAvailability(itemIds: string[]) {
  if (!itemIds.length) return [];
  return (await pool.query<{ item_id: string; starts_at: Date | null; time_zone: string | null }>(`
    select item.id as item_id, next_slot.starts_at, next_slot.time_zone
    from module_catalog_items as item
    left join lateral (
      select slot.starts_at, slot.time_zone
      from module_booking_slots as slot
      where slot.service = item.name and slot.starts_at > now() and ${openSlot} and ${unclaimed}
        and exists (select 1 from module_team where max_user_id = slot.staff_id)
        and not exists (
          select 1 from module_bookings as booking
          where booking.slot_id = slot.id and booking.status <> 'cancelled'
        )
      order by slot.starts_at, slot.id
      limit 1
    ) as next_slot on true
    where item.id = any($1::uuid[])
      -- Existing schedules take a copy of the service name. Leave ambiguous
      -- names to the schedule instead of attaching them to a random product.
      and not exists (
        select 1 from module_catalog_items as other
        where other.name = item.name and other.id <> item.id
      )
      and (next_slot.starts_at is not null or exists (
        select 1 from module_booking_slots as slot where slot.service = item.name
      ))
  `, [itemIds])).rows;
}

type Terms = { name: string; price_minor: number };
async function selectedServices(db: DB, form: FormData) {
  const ids = z.array(z.string().uuid()).min(1).max(salon ? 150 : 1).safeParse(form.getAll("service"));
  if (!ids.success) return [];
  const { rows } = await db.query<Terms>(`
    select name, price_minor from module_catalog_items item
    where item.id = any($1::uuid[]) and ${bookable} and char_length(name) between 1 and 120
    order by item.id for share of item
  `, [ids.data]);
  return rows.length === ids.data.length && new Set(rows.map(row => row.name)).size === rows.length ? rows : [];
}

async function lockCalendar(db: DB, staff: string) {
  await db.query("select pg_advisory_xact_lock(hashtextextended('module-booking:' || $1, 0))", [staff]);
}

// Extend only matching existing salon hours. Never create extra working hours,
// change a booked visit, reopen closed dates or silently change an agreed price.
export async function extendServices(actor: ModuleActor, form: FormData) {
  if (!salon || !composition.install_order.includes("catalog") || actor.role !== "admin") return "invalid";
  const parsed = bookingSlot.pick({ staff:true, minutes:true }).extend({
    first:z.string().date(), last:z.string().date(),
  }).safeParse(Object.fromEntries(form));
  if (!parsed.success || parsed.data.first > parsed.data.last) return "invalid";
  const { staff, minutes, first, last } = parsed.data;
  return inProjectTransaction(async db => {
    if (!await lockAdmin(db, actor)) return "invalid";
    const terms = await selectedServices(db, form);
    if (terms.length < 2) return "invalid";
    await lockCalendar(db, staff);
    await db.query(`select slot.id from module_booking_slots slot
      where slot.staff_id=$1 and slot.starts_at>now() and ${localDay} between $2 and $3
      order by slot.id for update`, [staff, first, last]);
    const result = await db.query(`
      with choices as (select * from unnest($5::text[], $6::int[]) as t(service,price_minor)),
      hours as (
        select distinct slot.staff_id,slot.starts_at,slot.ends_at,slot.time_zone
        ${fromSlots} join choices original on original.service=slot.service and original.price_minor=slot.price_minor
        where slot.staff_id=$1 and slot.ends_at=slot.starts_at+make_interval(mins=>$2::int)
          and ${localDay} between $3 and $4 and ${available}
          and not exists (select 1 from module_booking_slots peer where ${sameHour}
            and not exists (select 1 from choices c where c.service=peer.service and c.price_minor=peer.price_minor))
      )
      insert into module_booking_slots(service,staff_id,starts_at,ends_at,time_zone,price_minor)
      select c.service,h.staff_id,h.starts_at,h.ends_at,h.time_zone,c.price_minor
      from hours h cross join choices c where not exists (
        select 1 from module_booking_slots p where p.staff_id=h.staff_id and p.starts_at=h.starts_at and p.service=c.service
      )
    `, [staff,minutes,first,last,terms.map(t=>t.name),terms.map(t=>t.price_minor)]);
    return result.rowCount ? "extended" : "noMatching";
  });
}

function tableName(name: string) {
  return name.normalize("NFKC").trim().toLowerCase().replace(/\s+/g, " ");
}

export async function addBookingSlot(actor: ModuleActor, form: FormData, hasCatalog = false): Promise<"added" | "skippedDays" | "allAway" | "invalid" | "overlap"> {
  const input = bookingSlot.safeParse(Object.fromEntries(form));
  if (!input.success) return "invalid";
  const { service, staff, start, minutes, count, timeZone, seats } = input.data;
  const starts = z.array(z.string().datetime()).max(179).safeParse(form.getAll("repeatStart"));
  const after = Number(form.get("pauseAfter") ?? 0);
  const pause = Number(form.get("pauseMinutes") ?? 0);
  if (!starts.success || !Number.isInteger(after) || !Number.isInteger(pause) ||
      after < 0 || after >= count || pause < 0 || (!!after !== !!pause) || minutes * count + pause > 1440) return "invalid";
  const days = [start, ...starts.data];
  const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone });
  if (days.some((day, i) => clock.format(new Date(day)) !== clock.format(new Date(start)) ||
      (i > 0 && Date.parse(day) - Date.parse(days[i - 1]) < (minutes * count + pause) * 60000))) return "invalid";
  const cafe = composition.composition.preset === "cafe";
  const table = cafe && !!seats;
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "invalid";
    const terms = hasCatalog ? await selectedServices(client, form) : [{ name:service, price_minor:input.data.price ?? 0 }];
    if (!terms.length) return "invalid";
    // Two hosts can assign the same physical table. Serialize cafe schedule edits
    // within this project before checking both the table and the staff calendar.
    if (cafe) await client.query("select pg_advisory_xact_lock(hashtext(current_database()), hashtext('cafe-schedule'))");
    await lockCalendar(client, staff);
    // Validate the entire proposal while holding the same locks as a single shift.
    // Check each interval separately so lunch and days off remain usable.
    const windows = `with requested as (
      select day_start + make_interval(mins => step * $2::int +
        case when step >= $4::int then $5::int else 0 end) as begins
      from unnest($1::timestamptz[]) as days(day_start)
      cross join generate_series(0, $3::int - 1) as series(step)
    ), proposed as (
      select begins from requested
      where not ${duringAbsence("$6::text", "begins", "begins + make_interval(mins => $2::int)", "$7::text")}
    )`;
    const args = [days, minutes, count, after, pause, staff, timeZone];
    const overlaps = await client.query<{ service: string; same_staff: boolean; has_seats: boolean }>(`
      ${windows}
      select distinct existing.service, existing.staff_id = $6 as same_staff, capacity.seats is not null as has_seats
      from module_booking_slots existing
      left join module_booking_capacity capacity on capacity.slot_id = existing.id
      where (existing.staff_id = $6 or $8::boolean)
        and exists (select 1 from proposed where existing.starts_at < begins + make_interval(mins => $2::int)
          and existing.ends_at > begins)
    `, [...args, cafe]);
    const name = tableName(terms[0].name);
    if (overlaps.rows.some(row => (row.same_staff && (!table || !row.has_seats)) ||
        (cafe && (table || row.has_seats) && tableName(row.service) === name))) return "overlap";
    const member = await client.query("select 1 from module_team where max_user_id = $1 and role in ('staff','admin') for share", [staff]);
    if (!member.rowCount) return "invalid";
    const counts = await client.query<{ count: number; invalid: boolean }>(`
      ${windows} select (select count(*)::int from proposed) as count,
        exists (select 1 from requested where begins <= now() or begins >= now() + interval '180 days') as invalid
    `, args);
    if (counts.rows[0].invalid) return "overlap";
    if (!counts.rows[0].count) return "allAway";
    const result = await client.query<{ id: string }>(`
      ${windows}
      insert into module_booking_slots (service, staff_id, starts_at, ends_at, time_zone, price_minor)
      select choice.name, $6, begins, begins + make_interval(mins => $2::int), $7, choice.price
      from proposed cross join unnest($8::text[], $9::int[]) as choice(name,price)
      returning id
    `, [...args, terms.map(t => t.name), terms.map(t => t.price_minor)]);
    if (result.rows.length !== counts.rows[0].count * terms.length) throw new Error("Incomplete booking schedule");
    if (table) {
      await client.query(`
        insert into module_booking_capacity (slot_id, seats)
        select id, $2 from unnest($1::uuid[]) as slots(id)
      `, [result.rows.map(row => row.id), seats]);
    }
    return result.rows.length === count * days.length * terms.length ? "added" : "skippedDays";
  });
}

const uuid = z.string().uuid();

const changeAllowed = [paymentRequired && `and not ${paid}`, onlinePayment && `and not ${pending}`].filter(Boolean).join(" ");

export async function movableBooking(actor: ModuleActor, id: string, db: Pick<typeof pool, "query"> = pool) {
  if (!uuid.safeParse(id).success) return undefined;
  const result = await db.query<Move & {customer_id:string}>(`
    select booking.customer_id, ${specialist} as specialist, slot.service, slot.price_minor, slot.starts_at, slot.ends_at, slot.time_zone, slot.staff_id, party.guests
    ${fromSlots}
    left join module_booking_parties as party on party.booking_id = booking.id
    where booking.id = $1 and ($3 = 'admin' or ($3 = 'customer' and booking.customer_id = $2)
      or ($3 = 'staff' and slot.staff_id = $2)) and booking.status = 'booked'
      and slot.starts_at > now() ${changeAllowed}
  `, [id, actor.id, actor.role]);
  return result.rows[0];
}

type DB = Pick<typeof pool, "query">;

async function lockVisit(db: DB, id: string) {
  // Settlement, cancellation, offers and moves serialize on the same row.
  await db.query("select id from module_bookings where id = $1 for update", [id]);
}

async function replaceVisit(db: DB, source: Move & { customer_id: string }, id: string, target: string) {
  if (!await insertReservation(db, source.customer_id, target, source.guests, source)) return "unavailable";
  await db.query("update module_bookings set status = 'cancelled' where id = $1", [id]);
  await db.query("delete from module_booking_offers where booking_id = $1", [id]);
  if (composition.install_order.includes("reminders")) {
    await queueStatus(db,composition.install_order,id,"retire_visit");
    const replacement = await db.query<{ id: string }>(
      "select id from module_bookings where slot_id=$1 and customer_id=$2 and status='booked'", [target,source.customer_id]);
    await queueStatus(db,composition.install_order,replacement.rows[0].id,"moved");
  }
  return "moved";
}

export async function moveBooking(actor: ModuleActor, id: string, target: string, consentToSwitch = false) {
  if (actor.role === "staff" || !uuid.safeParse(id).success || !uuid.safeParse(target).success) return "unchanged";
  return inProjectTransaction(async client => {
    if (!await canChange(client, actor)) return "unchanged";
    await lockVisit(client, id);
    const source = await movableBooking(actor, id, client);
    if (!source) return "unchanged";
    // A manager can never bypass the customer's approval of a different specialist.
    return replaceVisit(client, { ...source, anyStaff: actor.role === "customer" && consentToSwitch }, id, target);
  });
}

export async function insertReservation(db: Pick<typeof pool, "query">, customer: string, slotId: string,
  guests: number | null, move?: Move) {
  // A concurrent closure takes the same lock. Read availability in a fresh
  // statement after it commits, including when moving an existing booking.
  await db.query("select id from module_booking_slots where id = $1 for update", [slotId]);
  if (salon) {
    // Form conversion may already hold this row. Use a separate lock namespace
    // from calendar edits, which take the calendar lock before locking rows.
    // Recheck occupancy in a fresh statement after the winning visit commits.
    await db.query(`select pg_advisory_xact_lock(hashtextextended('salon-reserve:' || staff_id, 0))
      from module_booking_slots where id = $1`, [slotId]);
  }
  // One statement commits the reservation and the party together. Old slots
  // have no capacity row and continue to accept bookings without a party.
  const result = await db.query(`
    with reserved as (
      insert into module_bookings (slot_id, customer_id)
      select slot.id, $2 from module_booking_slots as slot
      left join module_booking_capacity as capacity on capacity.slot_id = slot.id
      where slot.id = $1 and starts_at > now() and ${openSlot} and ${unclaimed} and ${sameTerms(4)}
        and ((capacity.seats is null and $3::integer is null) or $3::integer between 1 and capacity.seats)
        and exists (select 1 from module_team where max_user_id = slot.staff_id)
      on conflict do nothing returning id
    ), party as (
      insert into module_booking_parties (booking_id, guests)
      select id, $3::integer from reserved where $3::integer is not null
    )
    select id from reserved
  `, [slotId, customer, guests, ...moveValues(move)]);
  if (!move && result.rowCount === 1 && process.env.OMNIA_PUBLIC_APP_ORIGIN) {
    // All reservations for this slot take its row lock. A retry of a rolled
    // back insert has the same occurrence; booking again after cancellation is new.
    const { rows } = await db.query<{ occurrence: string }>(
      "select count(*)::text as occurrence from module_bookings where customer_id=$1 and slot_id=$2", [customer, slotId]);
    newBusinessAction(db, customer, "booking", slotId + ":" + rows[0].occurrence);
  }
  return result.rowCount === 1;
}

export async function reserveSlot(actor: ModuleActor, value: FormDataEntryValue | null, party: FormDataEntryValue | null = null) {
  if (actor.role !== "customer") return "forbidden";
  const slot = uuid.safeParse(value);
  if (!slot.success) return "invalid";
  if (party !== null && (typeof party !== "string" || !/^[1-9]\d{0,2}$/.test(party))) return "invalid";
  const inserted = await inProjectTransaction(client => insertReservation(client, actor.id, slot.data, party === null ? null : Number(party)));
  if (inserted) return "booked";
  const ownBooking = await pool.query(`
    select 1 from module_bookings as booking join module_booking_slots as slot on slot.id = booking.slot_id
    where booking.slot_id = $1 and booking.customer_id = $2 and booking.status = 'booked' and slot.starts_at > now()
  `, [slot.data, actor.id]);
  return ownBooking.rowCount === 1 ? "booked" : "unavailable";
}

export async function releasedBookings(actor: ModuleActor, offset: number) {
  if (actor.role === "staff") return [];
  const { rows } = await pool.query<{ id: string; service: string; starts_at: Date; time_zone: string }>(`
    select booking.id, slot.service, slot.starts_at, slot.time_zone
    from module_bookings booking join module_booking_slots slot on slot.id = booking.slot_id
    where booking.status = 'cancelled' and ($1::boolean or booking.customer_id = $2)
    order by slot.starts_at desc, booking.id limit 31 offset $3
  `, [actor.role === "admin", actor.id, offset]);
  return rows;
}

export async function updateBooking(actor: ModuleActor, value: FormDataEntryValue | null, action: "cancel" | "complete") {
  const booking = uuid.safeParse(value);
  if (!booking.success) return "invalid";
  const cancel = action === "cancel";
  if (action !== "cancel" && action !== "complete") return "invalid";
  if ((cancel && actor.role === "staff") || (!cancel && actor.role === "customer")) return "unavailable";
  // A stale confirmation must never become a completion after a role or time change.
  const allowed = cancel
    ? `($3 = 'admin' or booking.customer_id = $2) and slot.starts_at > statement_timestamp() ${changeAllowed}`
    : `($3 = 'admin' or slot.staff_id = $2) and slot.starts_at <= statement_timestamp()
       ${paymentRequired ? `and (slot.price_minor = 0 or ${paid})` : ""}`;
  return inProjectTransaction(async client => {
    if (!await canChange(client, actor)) return "unavailable";
    if (paymentRequired) await lockVisit(client, booking.data);
    const result = await client.query(`
      update module_bookings as booking set status = $4
      from module_booking_slots as slot
      where booking.id = $1 and slot.id = booking.slot_id and booking.status = 'booked' and ${allowed}
    `, [booking.data, actor.id, actor.role, cancel ? "cancelled" : "completed"]);
    if (result.rowCount !== 1) return "unavailable";
    if (cancel) await queueStatus(client,composition.install_order,booking.data,"visit_cancelled");
    await client.query("delete from module_booking_offers where booking_id = $1", [booking.data]);
    return "updated";
  });
}

export async function setScheduleAccess(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return "unchanged";
  const action = form.get("access");
  if (action !== "close" && action !== "reopen") return "invalid";
  const slot = form.get("target");
  const staff = form.get("staff");
  const first = form.get("first");
  const last = form.get("last");
  const date = z.string().date();
  if (slot !== null ? !uuid.safeParse(slot).success :
    typeof staff !== "string" || !/^[1-9]\d{0,19}$/.test(staff) || !date.safeParse(first).success ||
    !date.safeParse(last).success || String(last) < String(first)) return "invalid";
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "unchanged";
    if (salon) {
      // Read the entire group after any concurrent extension commits.
      const owner = slot === null ? String(staff) : (await client.query<{ staff_id: string }>(
        "select staff_id from module_booking_slots where id=$1", [slot])).rows[0]?.staff_id;
      if (!owner) return "noTime";
      await lockCalendar(client, owner);
    }
    const rows = await client.query<{ id: string }>(`
      select slot.id from module_booking_slots slot
      where slot.starts_at > now() and (${slot !== null ? (salon
        ? `exists (select 1 from module_booking_slots peer where peer.id = $1 and ${sameHour})`
        : "slot.id = $1") :
        `slot.staff_id = $1 and ${localDay} between $2 and $3`})
      order by slot.id for update
    `, slot !== null ? [slot] : [staff, first, last]);
    if (!rows.rowCount) return "noTime";
    const ids = rows.rows.map(row => row.id);
    if (action === "reopen") {
      // Only reopen the selected interval. Never clear unrelated exceptions
      // when a manager returns from leave.
      if (slot === null) return "invalid";
      const changed = await client.query("delete from module_booking_closures where slot_id = any($1::uuid[])", [ids]);
      return changed.rowCount ? "reopened" : "unchanged";
    }
    await client.query("insert into module_booking_closures(slot_id) select unnest($1::uuid[]) on conflict do nothing", [ids]);
    const visits = await client.query("select 1 from module_bookings where slot_id = any($1::uuid[]) and status = 'booked' limit 1", [ids]);
    return visits.rowCount ? "closedVisits" : "closed";
  });
}

export async function listAbsences(actor: ModuleActor) {
  if (actor.role === "customer") return [];
  return (await pool.query<{ id: string; first: string; last: string; name: string }>(`
    select away.id, away.first_day::text as first, away.last_day::text as last,
      coalesce(profile.display_name, 'MAX ID ' || away.staff_id) as name
    from module_booking_absences away
    left join module_team_profiles profile on profile.max_user_id = away.staff_id
    where ($1 = 'admin' or away.staff_id = $2) and away.last_day >= current_date - 1
    order by away.first_day, name, away.id
  `, [actor.role, actor.id])).rows;
}

const dates = z.object({ first: z.string().date(), last: z.string().date() })
  .refine(({ first, last }) => first <= last && !first.startsWith("0000"));

export async function saveAbsence(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return "unchanged";
  const staff = form.get("staff");
  const parsed = dates.safeParse(Object.fromEntries(form));
  if (typeof staff !== "string" || !/^\d{1,20}$/.test(staff) || !parsed.success) return "invalid";
  const { first, last } = parsed.data;
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "unchanged";
    // Serialize future series with absences. Existing slot locks also exclude an in-flight reservation.
    await lockCalendar(client, staff);
    const member = await client.query("select 1 from module_team where max_user_id = $1 for share", [staff]);
    if (!member.rowCount) return "invalid";
    const affected = await client.query<{ id: string }>(`
      select slot.id from module_booking_slots slot where slot.staff_id = $1 and slot.ends_at > now()
        and (slot.starts_at at time zone slot.time_zone)::date <= $3::date
        and ((slot.ends_at - interval '1 microsecond') at time zone slot.time_zone)::date >= $2::date
      order by slot.id for update
    `, [staff, first, last]);
    const saved = await client.query(`
      insert into module_booking_absences (staff_id, first_day, last_day)
      select $1, $2::date, $3::date where $3::date >= current_date - 1
      on conflict (staff_id, first_day, last_day) do update set first_day = excluded.first_day
    `, [staff, first, last]);
    if (!saved.rowCount) return "invalid";
    const visits = await client.query("select 1 from module_bookings where slot_id = any($1::uuid[]) and status = 'booked' limit 1",
      [affected.rows.map(row => row.id)]);
    return visits.rowCount ? "closedVisits" : "away";
  });
}

export async function removeAbsence(actor: ModuleActor, id: string) {
  if (actor.role !== "admin" || !uuid.safeParse(id).success) return "unchanged";
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "unchanged";
    const row = (await client.query<{ staff_id: string }>("select staff_id from module_booking_absences where id = $1", [id])).rows[0];
    if (!row) return "unchanged";
    await client.query("select pg_advisory_xact_lock(hashtextextended('module-booking:' || $1, 0))", [row.staff_id]);
    const deleted = await client.query("delete from module_booking_absences where id = $1", [id]);
    return deleted.rowCount ? "back" : "unchanged";
  });
}

function canChange(db: Pick<typeof pool, "query">, actor: ModuleActor) {
  return actor.role === "admin" ? lockAdmin(db, actor) : staffCanWrite(db, actor, "booking");
}

export async function canManageVisits(actor: ModuleActor) {
  return actor.role !== "customer" && canChange(pool, actor);
}

type SuggestedTime = Pick<BookingView,"slot_id"|"specialist"|"service"|"starts_at"|"ends_at"|"time_zone"|"price_minor"|"seats">;
const suggestion = `slot.id as slot_id, ${specialist} as specialist, slot.service, slot.starts_at,
  slot.ends_at, slot.time_zone, slot.price_minor, capacity.seats`;

export async function proposeMove(actor: ModuleActor, id: string, target: string) {
  if (actor.role === "customer" || !uuid.safeParse(id).success || !uuid.safeParse(target).success) return "unchanged";
  return inProjectTransaction(async client => {
    if (!await canChange(client, actor)) return "unchanged";
    await lockVisit(client, id);
    const source = await movableBooking(actor, id, client);
    if (!source) return "unchanged";
    // Re-read after the slot lock, so a concurrent booking or closure is visible.
    await client.query("select id from module_booking_slots where id = $1 for update", [target]);
    const slot = await client.query(`
      select slot.id ${fromSlots} where slot.id = $1 and ${available} and ${sameTerms(2)}
    `, [target, ...moveValues({ ...source, anyStaff: true })]);
    if (!slot.rowCount) return "unavailable";
    // Replace the token too. A stale consent may never accept a newer offer.
    await client.query(`
      insert into module_booking_offers (booking_id, target_id) values ($1,$2)
      on conflict (booking_id) do update set id = excluded.id, target_id = excluded.target_id, created_at = now()
    `, [id, target]);
    await queueStatus(client,composition.install_order,id,"offer");
    return "proposed";
  });
}

export async function visitOffers(actor: ModuleActor) {
  return (await pool.query<SuggestedTime & { id: string; source: string; original: string; free: boolean; specialistChanged: boolean }>(`
    select offer.id, offer.booking_id as source, own.slot_id as original,
      (own.staff_id <> slot.staff_id) as "specialistChanged", (${available}) as free, ${suggestion}
    ${fromSlots}
    join module_booking_offers offer on offer.target_id = slot.id
    join (
      select booking.id, booking.slot_id, slot.staff_id from module_bookings booking join module_booking_slots slot on slot.id = booking.slot_id
      where booking.status = 'booked' and slot.starts_at > now() ${changeAllowed}
        and ($1 = 'admin' or ($1 = 'staff' and slot.staff_id = $2) or ($1 = 'customer' and booking.customer_id = $2))
    ) own on own.id = offer.booking_id
    order by offer.created_at, offer.id
  `, [actor.role, actor.id])).rows;
}

export async function answerOffer(actor: ModuleActor, id: string, token: string, action: string) {
  if (!uuid.safeParse(id).success || !uuid.safeParse(token).success ||
      (action !== "dismiss" && !(action === "accept" && actor.role === "customer"))) return "unchanged";
  return inProjectTransaction(async client => {
    if (!await canChange(client, actor)) return "unchanged";
    await lockVisit(client, id);
    const source = await movableBooking(actor, id, client);
    if (!source) return "unchanged";
    const offer = (await client.query<{ target_id: string }>(
      "select target_id from module_booking_offers where id = $1 and booking_id = $2 for update", [token,id])).rows[0];
    if (!offer) return "unchanged";
    if (action === "accept") return replaceVisit(client, { ...source, anyStaff: true }, id, offer.target_id);
    await client.query("delete from module_booking_offers where id = $1", [token]);
    return "declined";
  });
}

export async function waitingServices(hasCatalog: boolean) {
  return (await pool.query<{ service: string }>(`
    select distinct slot.service from module_booking_slots slot where slot.starts_at >= now() - interval '30 days'
    ${hasCatalog ? `union select item.name from module_catalog_items item where item.visible
      and not exists (select 1 from module_catalog_kind where item_id = item.id and kind = 'product')` : ""}
    order by service
  `)).rows;
}

const clockInput = z.string().regex(/^(?:[01]\d|2[0-3]):[0-5]\d$/);
export async function joinWaitlist(actor: ModuleActor, form: FormData) {
  if (actor.role !== "customer") return "unchanged";
  const values = Object.fromEntries(form);
  const range = dates.safeParse(values);
  const preferences = z.object({
    service: z.string().trim().max(120),
    earliest: clockInput, latest: clockInput,
    guests: z.string().regex(/^(?:[1-9]\d{0,2})?$/).optional(),
  }).safeParse(values);
  if (!range.success || !preferences.success) return "invalid";
  const { first, last } = range.data;
  const { service, earliest, latest, guests } = preferences.data;
  if (latest < earliest) return "invalid";
  if (service) {
    const choices = await waitingServices(composition.install_order.includes("catalog"));
    if (!choices.some(item => item.service === service)) return "invalid";
  }
  const result = await inProjectTransaction(async client => {
    // Serialize matching requests even when guests is null. Expression indexes cannot be restored.
    await client.query("select pg_advisory_xact_lock(hashtextextended($1, 0))", ["waitlist:"+actor.id]);
    return client.query(`
      insert into module_booking_waitlist(customer_id,service,first_day,last_day,earliest,latest,guests)
      select $1::text,$2::text,$3::date,$4::date,$5::text,$6::text,$7::int where $4::date >= current_date - 1
        and not exists (select 1 from module_booking_waitlist where customer_id=$1 and service=$2
          and first_day=$3 and last_day=$4 and earliest=$5 and latest=$6 and guests is not distinct from $7)
    `, [actor.id,service,first,last,earliest,latest,guests || null]);
  });
  if (result.rowCount) return "waiting";
  return last < new Date(Date.now()-86400000).toISOString().slice(0,10) ? "invalid" : "alreadyWaiting";
}

const matchesWait = `(w.service = '' or slot.service = w.service)
  and (slot.starts_at at time zone slot.time_zone)::date between w.first_day and w.last_day
  and date_trunc('minute',slot.starts_at at time zone slot.time_zone)::time between w.earliest::time and w.latest::time
  and (w.guests is null or capacity.seats >= w.guests)`;
type Wait = {
  id: string; wanted: string; first: string; last: string; earliest: string; latest: string; guests: number | null;
  match: SuggestedTime | null;
};

export async function waiting(actor: ModuleActor, offset = 0, matchedOnly = false) {
  // Staff see requests for their services and only matches in their own schedule.
  // Never send customer IDs or another specialist's working hours to that view.
  const result = await pool.query<Omit<Wait,"match"> & Partial<SuggestedTime>>(`
    select w.id, w.service as wanted, w.first_day::text as first, w.last_day::text as last,
      w.earliest, w.latest, w.guests, choice.*
    from module_booking_waitlist w
    left join lateral (
      select ${suggestion} ${fromSlots}
      where ${available} and ${matchesWait} and ($1 <> 'staff' or slot.staff_id = $2)
      order by slot.starts_at, slot.id limit 1
    ) choice on true
    where w.last_day >= current_date - 1
      and ($1 <> 'customer' or w.customer_id = $2)
      and ($1 <> 'staff' or w.service = '' or exists (
        select 1 from module_booking_slots mine where mine.staff_id = $2 and mine.service = w.service
      ))
      and (not $4::boolean or choice.slot_id is not null)
    order by choice.starts_at nulls last, w.created_at, w.id limit 31 offset $3
  `, [actor.role, actor.id, offset, matchedOnly]);
  return result.rows.map(({id,wanted,first,last,earliest,latest,guests,...slot}): Wait => ({
    id,wanted,first,last,earliest,latest,guests, match: slot.slot_id ? slot as SuggestedTime : null,
  }));
}

export async function resolveWait(actor: ModuleActor, id: string, target: string | null, guests: string) {
  if (actor.role !== "customer" || !uuid.safeParse(id).success ||
      (target !== null && !uuid.safeParse(target).success)) return "unchanged";
  return inProjectTransaction(async client => {
    const request = (await client.query<{ guests: number | null }>(
      "select guests from module_booking_waitlist where id = $1 and customer_id = $2 for update", [id,actor.id])).rows[0];
    if (!request) return "unchanged";
    if (target !== null) {
      const match = await client.query(`
        select slot.id ${fromSlots} join module_booking_waitlist w on w.id = $1
        where slot.id = $2 and ${available} and ${matchesWait}
      `, [id,target]);
      if (!match.rowCount) return "unavailable";
      const party = request.guests ?? (guests && /^[1-9]\d{0,2}$/.test(guests) ? Number(guests) : null);
      if (!await insertReservation(client, actor.id, target, party)) return "unavailable";
    }
    await client.query("delete from module_booking_waitlist where id = $1", [id]);
    return target ? "booked" : "left";
  });
}
