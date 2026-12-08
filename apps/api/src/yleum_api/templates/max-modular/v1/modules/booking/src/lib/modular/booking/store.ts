import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";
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
  slot_id: string;
  closed: boolean;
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
const openSlot = "not exists (select 1 from module_booking_closures c where c.slot_id = slot.id)";
const specialist = "(select concat_ws(' · ', display_name, nullif(position_name, '')) from module_team_profiles where max_user_id = slot.staff_id)";
const available = `booking.id is null and slot.starts_at > now() and ${openSlot}
  and exists (select 1 from module_team where max_user_id = slot.staff_id)`;
const fromSlots = `from module_booking_slots as slot
  left join module_booking_capacity as capacity on capacity.slot_id = slot.id
  left join module_bookings as booking on booking.slot_id = slot.id and booking.status <> 'cancelled'`;

type Move = Pick<BookingView, "service" | "price_minor" | "starts_at" | "ends_at" | "time_zone" | "guests"> & { staff_id: string };

function moveValues(move?: Move) {
  return move ? [move.service, move.price_minor, move.ends_at.getTime() - move.starts_at.getTime(), move.guests, move.staff_id]
    : [null, null, null, null, null];
}

// The picker and the final transaction offer exactly the same terms. No
// payment or notification identifier is reused for the replacement booking.
function sameTerms(first: number) {
  return `($${first}::text is null or (
    slot.service = $${first} and slot.price_minor = $${first + 1}::integer
    and slot.staff_id = $${first + 4}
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
  const result = await pool.query<BookingView>(`
    select slot.id as slot_id, not (${openSlot}) as closed, ${specialist} as specialist, slot.service, slot.starts_at, slot.ends_at, slot.time_zone, slot.price_minor,
          case when $2 = 'admin' then slot.staff_id end as staff_id,
          booking.id as booking_id, booking.status, capacity.seats, party.guests,
          ${paymentRequired ? paid : "false"} as paid, ${onlinePayment ? pending : "false"} as pending
    ${fromSlots}
    left join module_booking_parties as party on party.booking_id = booking.id
    where ($2 <> 'staff' or slot.staff_id = $1)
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
    options.compact ? 2 : 91, options.offset ?? 0, options.guests ?? 0, ...moveValues(options.move)]);
  return result.rows;
}

export async function listBookingTeam(actor: ModuleActor) {
  if (actor.role !== "admin") return [];
  return (await pool.query<{ max_user_id: string; role: "admin" | "staff"; display_name: string | null }>(`
    select max_user_id, role, display_name from module_team left join module_team_profiles using (max_user_id) where max_user_id ~ '^[0-9]{1,20}$'
    order by (role = 'staff') desc, granted_at, max_user_id
  `)).rows;
}

export async function listBookableServices() {
  return (await pool.query<{ id: string; name: string }>(`
    select id, name from module_catalog_items item where visible
      and not exists (select 1 from module_catalog_kind where item_id = item.id and kind = 'product')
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
      where slot.service = item.name and slot.starts_at > now() and ${openSlot}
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

function tableName(name: string) {
  return name.normalize("NFKC").trim().toLowerCase().replace(/\s+/g, " ");
}

export async function addBookingSlot(form: FormData, hasCatalog = false): Promise<"added" | "invalid" | "overlap"> {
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
    let serviceName = service;
    let price = input.data.price ?? 0;
    if (hasCatalog) {
      const id = z.string().uuid().safeParse(service);
      if (!id.success) return "invalid";
      const selected = await client.query<{ name: string; price_minor: number }>(
        `select name, price_minor from module_catalog_items item where id = $1 and visible
          and not exists (select 1 from module_catalog_kind where item_id = item.id and kind = 'product') for share`, [id.data],
      );
      if (!selected.rows[0]) return "invalid";
      serviceName = selected.rows[0].name;
      price = selected.rows[0].price_minor;
    }
    // Two hosts can assign the same physical table. Serialize cafe schedule edits
    // within this project before checking both the table and the staff calendar.
    if (cafe) await client.query("select pg_advisory_xact_lock(hashtext(current_database()), hashtext('cafe-schedule'))");
    await client.query("select pg_advisory_xact_lock(hashtextextended('module-booking:' || $1, 0))", [staff]);
    // Validate the entire proposal while holding the same locks as a single shift.
    // Check each interval separately so lunch and days off remain usable.
    const windows = `with proposed as (
      select day_start + make_interval(mins => step * $2::int +
        case when step >= $4::int then $5::int else 0 end) as begins
      from unnest($1::timestamptz[]) as days(day_start)
      cross join generate_series(0, $3::int - 1) as series(step)
    )`;
    const args = [days, minutes, count, after, pause];
    const overlaps = await client.query<{ service: string; same_staff: boolean; has_seats: boolean }>(`
      ${windows}
      select distinct existing.service, existing.staff_id = $6 as same_staff, capacity.seats is not null as has_seats
      from module_booking_slots existing
      left join module_booking_capacity capacity on capacity.slot_id = existing.id
      where (existing.staff_id = $6 or $7::boolean)
        and exists (select 1 from proposed where existing.starts_at < begins + make_interval(mins => $2::int)
          and existing.ends_at > begins)
    `, [...args, staff, cafe]);
    const name = tableName(serviceName);
    if (overlaps.rows.some(row => (row.same_staff && (!table || !row.has_seats)) ||
        (cafe && (table || row.has_seats) && tableName(row.service) === name))) return "overlap";
    const member = await client.query("select 1 from module_team where max_user_id = $1 and role in ('staff','admin') for share", [staff]);
    if (!member.rowCount) return "invalid";
    const result = await client.query<{ id: string }>(`
      ${windows}
      insert into module_booking_slots (service, staff_id, starts_at, ends_at, time_zone, price_minor)
      select $6, $7, begins, begins + make_interval(mins => $2::int), $8, $9
      from proposed where not exists (
        select 1 from proposed where begins <= now() or begins >= now() + interval '180 days'
      )
      returning id
    `, [...args, serviceName, staff, timeZone, price]);
    if (!result.rows.length) return "overlap";
    if (result.rows.length !== count * days.length) throw new Error("Incomplete booking schedule");
    if (table) {
      await client.query(`
        insert into module_booking_capacity (slot_id, seats)
        select id, $2 from unnest($1::uuid[]) as slots(id)
      `, [result.rows.map(row => row.id), seats]);
    }
    return "added";
  });
}

const uuid = z.string().uuid();

const changeAllowed = [paymentRequired && `and not ${paid}`, onlinePayment && `and not ${pending}`].filter(Boolean).join(" ");

export async function movableBooking(actor: ModuleActor, id: string, db: Pick<typeof pool, "query"> = pool) {
  if (actor.role === "staff" || !uuid.safeParse(id).success) return undefined;
  const result = await db.query<Move & {customer_id:string}>(`
    select booking.customer_id, slot.service, slot.price_minor, slot.starts_at, slot.ends_at, slot.time_zone, slot.staff_id, party.guests
    ${fromSlots}
    left join module_booking_parties as party on party.booking_id = booking.id
    where booking.id = $1 and ($3 = 'admin' or booking.customer_id = $2) and booking.status = 'booked'
      and slot.starts_at > now() ${changeAllowed}
  `, [id, actor.id, actor.role]);
  return result.rows[0];
}

export async function moveBooking(actor: ModuleActor, id: string, target: string) {
  if (actor.role === "staff" || !uuid.safeParse(id).success || !uuid.safeParse(target).success) return "unchanged";
  return inProjectTransaction(async client => {
    // Settlement takes the same row lock. Check payment state in the next
    // statement, after any concurrent settlement has become visible.
    await client.query("select id from module_bookings where id = $1 and ($3 = 'admin' or customer_id = $2) for update", [id, actor.id, actor.role]);
    const source = await movableBooking(actor, id, client);
    if (!source) return "unchanged";
    const inserted = await insertReservation(client, source.customer_id, target, source.guests, source);
    if (!inserted) return "unavailable";
    await client.query("update module_bookings set status = 'cancelled' where id = $1", [id]);
    return "moved";
  });
}

async function insertReservation(db: Pick<typeof pool, "query">, customer: string, slotId: string,
  guests: number | null, move?: Move) {
  // A concurrent closure takes the same lock. Read availability in a fresh
  // statement after it commits, including when moving an existing booking.
  await db.query("select id from module_booking_slots where id = $1 for update", [slotId]);
  // One statement commits the reservation and the party together. Old slots
  // have no capacity row and continue to accept bookings without a party.
  const result = await db.query(`
    with reserved as (
      insert into module_bookings (slot_id, customer_id)
      select slot.id, $2 from module_booking_slots as slot
      left join module_booking_capacity as capacity on capacity.slot_id = slot.id
      where slot.id = $1 and starts_at > now() and ${openSlot} and ${sameTerms(4)}
        and ((capacity.seats is null and $3::integer is null) or $3::integer between 1 and capacity.seats)
        and exists (select 1 from module_team where max_user_id = slot.staff_id)
      on conflict do nothing returning id
    ), party as (
      insert into module_booking_parties (booking_id, guests)
      select id, $3::integer from reserved where $3::integer is not null
    )
    select id from reserved
  `, [slotId, customer, guests, ...moveValues(move)]);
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
    if (paymentRequired) await client.query("select id from module_bookings where id = $1 for update", [booking.data]);
    const result = await client.query(`
      update module_bookings as booking set status = $4
      from module_booking_slots as slot
      where booking.id = $1 and slot.id = booking.slot_id and booking.status = 'booked' and ${allowed}
    `, [booking.data, actor.id, actor.role, cancel ? "cancelled" : "completed"]);
    return result.rowCount === 1 ? "updated" : "unavailable";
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
    const rows = await client.query<{ id: string }>(`
      select slot.id from module_booking_slots slot
      where slot.starts_at > now() and (${slot !== null ? "slot.id = $1" :
        `slot.staff_id = $1 and ${localDay} between $2 and $3`})
      order by slot.id for update
    `, slot !== null ? [slot] : [staff, first, last]);
    if (!rows.rowCount) return "noTime";
    const ids = rows.rows.map(row => row.id);
    if (action === "reopen") {
      // Only reopen the selected interval. Never clear unrelated exceptions
      // when a manager returns from leave.
      if (slot === null) return "invalid";
      const changed = await client.query("delete from module_booking_closures where slot_id = $1", [slot]);
      return changed.rowCount ? "reopened" : "unchanged";
    }
    await client.query("insert into module_booking_closures(slot_id) select unnest($1::uuid[]) on conflict do nothing", [ids]);
    const visits = await client.query("select 1 from module_bookings where slot_id = any($1::uuid[]) and status = 'booked' limit 1", [ids]);
    return visits.rowCount ? "closedVisits" : "closed";
  });
}
