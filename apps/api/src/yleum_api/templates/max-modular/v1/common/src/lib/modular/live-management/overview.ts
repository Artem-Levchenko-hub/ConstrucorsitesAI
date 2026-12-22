import installed from "../composition.json";
import { inProjectTransaction } from "../transaction";

// Only the authenticated owner RPC may call this. Never return customer IDs or contact data.
export async function ownerOverview() {
  const modules = new Set<string>(installed.install_order);
  return inProjectTransaction(async db => {
    await db.query("set transaction isolation level repeatable read, read only");
    const orders = modules.has("cart") ? (await db.query(`
      select count(*) filter (where status='submitted')::int as submitted,
             count(*) filter (where status='ready')::int as ready
        from module_orders o
       where status in ('submitted','ready')
         and not exists (select 1 from module_order_cancellations c where c.order_id=o.id)
    `)).rows[0] : null;
    const catalog = modules.has("catalog") ? (await db.query(`
      select count(*)::int as total, count(*) filter (where visible and in_stock=0)::int as empty,
             count(*) filter (where not visible)::int as hidden from module_catalog_items
    `)).rows[0] : null;
    const bookings = modules.has("booking") ? (await db.query(`
      select s.service, coalesce(p.display_name, 'Без имени') as specialist,
             to_char(s.starts_at at time zone s.time_zone, 'DD.MM.YYYY HH24:MI') as starts,
             s.time_zone as zone
        from module_bookings b join module_booking_slots s on b.slot_id=s.id
        left join module_team_profiles p on p.max_user_id=s.staff_id
       where b.status='booked' and s.ends_at>now()
       order by s.starts_at, b.id limit 20
    `)).rows : null;
    const resources = modules.has("resources") ? (await db.query(`
      select resource_name as name, quantity, starts_on::text as starts, ends_on::text as ends
        from module_resource_reservations
       where status='booked' and ends_on > (now() at time zone time_zone)::date
       order by starts_on, id limit 20
    `)).rows : null;
    return Response.json({ orders, catalog, bookings, resources }, { headers: { "Cache-Control": "no-store" } });
  });
}
