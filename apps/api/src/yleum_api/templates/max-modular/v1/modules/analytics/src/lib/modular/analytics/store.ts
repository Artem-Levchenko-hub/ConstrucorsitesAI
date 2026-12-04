import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";

export type AnalyticsSources = { hasCatalog?: boolean; hasOrders?: boolean; hasBookings?: boolean; hasPayments?: boolean };

export async function collectModuleMetrics(actor: ModuleActor, sources: AnalyticsSources, days: 7 | 30 | 90) {
  const { hasCatalog, hasOrders, hasBookings, hasPayments } = sources;
  const scope = [actor.id, actor.role, days];
  const bookingPaymentScope = hasBookings ? `or (p.kind = 'booking' and ($2 <> 'staff' or exists (
    select 1 from module_bookings b join module_booking_slots s on s.id = b.slot_id
    where b.id = p.subject_id and s.staff_id = $1
  )))` : "";
  const [inventory, orders, bookings, payments] = await Promise.all([
    hasCatalog && actor.role !== "customer" ? pool.query<{ available: string; sold_out: string; hidden: string }>(`
      select count(*) filter (where visible and in_stock > 0) as available,
             count(*) filter (where visible and in_stock = 0) as sold_out,
             count(*) filter (where not visible) as hidden
      from module_catalog_items
    `) : null,
    hasOrders ? pool.query<{ active: string; ready: string; collected: string; cancelled: string; collected_amount: string }>(`
      select count(*) filter (where c.order_id is null and o.status in ('submitted', 'ready')) as active,
             count(*) filter (where c.order_id is null and o.status = 'ready') as ready,
             count(*) filter (where c.order_id is null and o.status = 'collected') as collected,
             count(*) filter (where c.order_id is not null) as cancelled,
             coalesce(sum(o.total_minor) filter (where c.order_id is null and o.status = 'collected'), 0)::text as collected_amount
      from module_orders o left join module_order_cancellations c on c.order_id = o.id
      where o.created_at >= now() - make_interval(days => $3::int) and ($2 <> 'customer' or o.customer_id = $1)
    `, scope) : null,
    hasBookings ? pool.query<{ confirmed: string; completed: string; cancelled: string }>(`
      select count(*) filter (where booking.status = 'booked') as confirmed,
             count(*) filter (where booking.status = 'completed') as completed,
             count(*) filter (where booking.status = 'cancelled') as cancelled
      from module_bookings as booking join module_booking_slots as slot on slot.id = booking.slot_id
      where booking.created_at >= now() - make_interval(days => $3::int)
        and ($2 <> 'customer' or booking.customer_id = $1)
        and ($2 <> 'staff' or slot.staff_id = $1)
    `, scope) : null,
    hasPayments && (hasOrders || hasBookings) ? pool.query<{ received: string; count: string }>(`
      select coalesce(sum(p.amount_minor), 0)::text as received, count(*) as count
      from module_payments p
      where p.confirmed_at >= now() - make_interval(days => $3::int)
        and ($2 <> 'customer' or p.customer_id = $1)
        and ((${hasOrders ? "p.kind = 'order'" : "false"}) ${bookingPaymentScope})
    `, scope) : null,
  ]);
  return { inventory: inventory?.rows[0], orders: orders?.rows[0], bookings: bookings?.rows[0], payments: payments?.rows[0] };
}
