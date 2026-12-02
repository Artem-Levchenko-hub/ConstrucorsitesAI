import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";

export type AnalyticsSources = { hasCatalog?: boolean; hasOrders?: boolean; hasBookings?: boolean };

export async function collectModuleMetrics(actor: ModuleActor, sources: AnalyticsSources) {
  const { hasCatalog, hasOrders, hasBookings } = sources;
  const [inventory, orders, bookings] = await Promise.all([
    hasCatalog && actor.role !== "customer" ? pool.query<{ available: string; hidden: string }>(`
      select count(*) filter (where visible and in_stock > 0) as available,
             count(*) filter (where not visible) as hidden
      from module_catalog_items
    `) : null,
    hasOrders ? pool.query<{ order_count: string; collected_amount: string }>(`
      select count(*) as order_count,
        coalesce(sum(total_minor) filter (where status = 'collected'), 0)::text as collected_amount
      from module_orders
      where created_at >= now() - interval '30 days' and ($2 <> 'customer' or customer_id = $1)
        and not exists (select 1 from module_order_cancellations c where c.order_id = module_orders.id)
    `, [actor.id, actor.role]) : null,
    hasBookings ? pool.query<{ confirmed: string; completed: string }>(`
      select count(*) filter (where booking.status = 'booked') as confirmed,
             count(*) filter (where booking.status = 'completed') as completed
      from module_bookings as booking join module_booking_slots as slot on slot.id = booking.slot_id
      where booking.created_at >= now() - interval '30 days'
        and ($2 <> 'customer' or booking.customer_id = $1)
        and ($2 <> 'staff' or slot.staff_id = $1)
    `, [actor.id, actor.role]) : null,
  ]);
  return { inventory: inventory?.rows[0], orders: orders?.rows[0], bookings: bookings?.rows[0] };
}
