import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";

const bookingSlot = z.object({
  service: z.string().trim().min(1).max(120),
  price: money.optional(),
  staff: z.string().regex(/^\d{1,20}$/),
  start: z.string().datetime(),
  minutes: z.enum(["15", "30", "45", "60", "90", "120"]).transform(Number),
  timeZone: z.string().max(80).refine(value => {
    if (!value) return false;
    try { new Intl.DateTimeFormat("ru-RU", { timeZone: value }); return true; }
    catch { return false; }
  }),
});

export type BookingView = {
  slot_id: string;
  service: string;
  starts_at: Date;
  time_zone: string;
  price_minor: number;
  booking_id: string | null;
  status: "booked" | "completed" | null;
};
export type BookingFilter = "available" | "mine" | "schedule" | "completed";

export async function listBookingSlots(actor: ModuleActor, filter: BookingFilter, service: string): Promise<BookingView[]> {
  const result = await pool.query<BookingView>(`
    select slot.id as slot_id, slot.service, slot.starts_at, slot.time_zone, slot.price_minor,
          booking.id as booking_id, booking.status
    from module_booking_slots as slot
    left join module_bookings as booking on booking.slot_id = slot.id and booking.status <> 'cancelled'
    where ($2 <> 'staff' or slot.staff_id = $1)
      and ($2 <> 'customer' or booking.id is null or booking.customer_id = $1)
      and ($4 = '' or slot.service = $4)
      and case $3
        when 'available' then booking.id is null and slot.starts_at > now()
          and exists (select 1 from module_team where max_user_id = slot.staff_id)
        when 'mine' then booking.customer_id = $1 and slot.starts_at >= now() - interval '30 days'
        when 'completed' then booking.status = 'completed' and slot.starts_at >= now() - interval '30 days'
        else (slot.ends_at > now() and booking.id is null)
          or (booking.status = 'booked' and slot.starts_at >= now() - interval '30 days')
      end
    order by case when $3 <> 'completed' then (slot.starts_at <= now()) end,
             case when slot.starts_at > now() and $3 <> 'completed' then slot.starts_at end asc,
             slot.starts_at desc, slot.id
    limit 90
  `, [actor.id, actor.role, filter, service]);
  return result.rows;
}

export async function listBookingTeam(actor: ModuleActor) {
  if (actor.role !== "admin") return [];
  return (await pool.query<{ max_user_id: string; role: "admin" | "staff" }>(`
    select max_user_id, role from module_team where max_user_id ~ '^[0-9]{1,20}$'
    order by (role = 'staff') desc, granted_at, max_user_id
  `)).rows;
}

export async function listBookableServices() {
  return (await pool.query<{ id: string; name: string }>(`
    select id, name from module_catalog_items where visible order by name, id limit 150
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
      where slot.service = item.name and slot.starts_at > now()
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

export async function addBookingSlot(form: FormData, hasCatalog = false): Promise<"added" | "invalid" | "overlap"> {
  const input = bookingSlot.safeParse(Object.fromEntries(form));
  if (!input.success) return "invalid";
  const { service, staff, start, minutes, timeZone } = input.data;
  return inProjectTransaction(async client => {
    let serviceName = service;
    let price = input.data.price ?? 0;
    if (hasCatalog) {
      const id = z.string().uuid().safeParse(service);
      if (!id.success) return "invalid";
      const selected = await client.query<{ name: string; price_minor: number }>(
        "select name, price_minor from module_catalog_items where id = $1 and visible for share", [id.data],
      );
      if (!selected.rows[0]) return "invalid";
      serviceName = selected.rows[0].name;
      price = selected.rows[0].price_minor;
    }
    await client.query("select pg_advisory_xact_lock(hashtextextended('module-booking:' || $1, 0))", [staff]);
    const result = await client.query(`
      insert into module_booking_slots (service, staff_id, starts_at, ends_at, time_zone, price_minor)
      select $1, $2, $3::timestamptz, $3::timestamptz + make_interval(mins => $4::int), $5, $6
      where $3::timestamptz > now() and $3::timestamptz < now() + interval '180 days'
        and exists (select 1 from module_team where max_user_id = $2 and role in ('staff', 'admin'))
        and not exists (
          select 1 from module_booking_slots
          where staff_id = $2 and starts_at < $3::timestamptz + make_interval(mins => $4::int)
            and ends_at > $3::timestamptz
        )
    `, [serviceName, staff, start, minutes, timeZone, price]);
    return result.rowCount === 1 ? "added" : "overlap";
  });
}

const uuid = z.string().uuid();

export async function reserveSlot(actor: ModuleActor, value: FormDataEntryValue | null) {
  if (actor.role !== "customer") return "forbidden";
  const slot = uuid.safeParse(value);
  if (!slot.success) return "invalid";
  const result = await pool.query(`
    insert into module_bookings (slot_id, customer_id)
    select id, $2 from module_booking_slots as slot where id = $1 and starts_at > now()
      and exists (select 1 from module_team where max_user_id = slot.staff_id)
    on conflict do nothing
  `, [slot.data, actor.id]);
  if (result.rowCount === 1) return "booked";
  const ownBooking = await pool.query(`
    select 1 from module_bookings as booking join module_booking_slots as slot on slot.id = booking.slot_id
    where booking.slot_id = $1 and booking.customer_id = $2 and booking.status = 'booked' and slot.starts_at > now()
  `, [slot.data, actor.id]);
  return ownBooking.rowCount === 1 ? "booked" : "unavailable";
}

export async function updateBooking(actor: ModuleActor, value: FormDataEntryValue | null) {
  const booking = uuid.safeParse(value);
  if (!booking.success) return "invalid";
  const paymentRequired = composition.install_order.includes("payments");
  const onlinePayment = composition.composition.integrations.some(id => id === "yookassa");
  return inProjectTransaction(async client => {
    const paid = "exists (select 1 from module_payments p where p.kind = 'booking' and p.subject_id = booking.id)";
    const condition = !paymentRequired ? "" : actor.role === "customer"
      ? `and not ${paid}` : `and (slot.price_minor = 0 or ${paid})`;
    const pending = onlinePayment && actor.role === "customer"
      ? `and not exists (select 1 from module_online_payments p
          where p.kind = 'booking' and p.subject_id = booking.id and p.state = 'pending')` : "";
    if (paymentRequired) await client.query("select id from module_bookings where id = $1 for update", [booking.data]);
    const result = await client.query(`
    update module_bookings as booking set status = case $3::text
      when 'customer' then 'cancelled' else 'completed' end
    from module_booking_slots as slot
    where booking.id = $1 and slot.id = booking.slot_id and booking.status = 'booked'
      and (($3 = 'customer' and booking.customer_id = $2 and slot.starts_at > now())
        or ($3 in ('staff', 'admin') and ($3 = 'admin' or slot.staff_id = $2) and slot.starts_at <= now()))
      ${condition} ${pending}
    `, [booking.data, actor.id, actor.role]);
    return result.rowCount === 1 ? "updated" : "unavailable";
  });
}
