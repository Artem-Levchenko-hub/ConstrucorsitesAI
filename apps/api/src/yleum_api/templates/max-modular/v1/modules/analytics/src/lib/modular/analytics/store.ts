import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";

export type AnalyticsSources = {
  loadInventory?: () => Promise<{ available: string; sold_out: string; services: string; hidden: string }>;
  hasOrders?: boolean;
  hasBookings?: boolean;
  hasPayments?: boolean;
};

type Days = 7 | 30 | 90;
type Range = { from: string; to: string; member?: string };
const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const day = 86400000;
function valid(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    iso(Date.parse(value)) === value
  );
}
export function periodsFor(days: Days, from?: unknown, to?: unknown) {
  const end = iso(Date.now() + 3 * 3600000);
  const custom = valid(from) && valid(to) && from <= to && Date.parse(to) - Date.parse(from) < 366 * day;
  const current = custom ? { from, to } : { from: iso(Date.parse(end) - (days - 1) * day), to: end };
  const start = Date.parse(current.from);
  return {
    current,
    custom,
    previous: { from: iso(start - (Date.parse(current.to) - start) - day), to: iso(start - day) },
  };
}
export async function teamFilter() {
  return (
    await pool.query<{ id: string; name: string }>(
      `select t.max_user_id as id,coalesce(nullif(p.display_name,''),'MAX '||t.max_user_id) as name
     from module_team t left join module_team_profiles p using(max_user_id) order by name,t.max_user_id`,
    )
  ).rows;
}
export async function collectModuleMetrics(
  actor: ModuleActor,
  sources: AnalyticsSources,
  period: Days | Range,
) {
  const { loadInventory, hasOrders, hasBookings, hasPayments } = sources;
  const range = typeof period === "number" ? periodsFor(period).current : period;
  const scope = [
    actor.id,
    actor.role,
    range.from,
    range.to,
    actor.role === "admin" && "member" in range ? range.member || null : null,
  ];
  const within = (field: string) => `${field} >= ($3::date::timestamp at time zone 'Europe/Moscow')
    and ${field} < (($4::date+1)::timestamp at time zone 'Europe/Moscow')`;
  const assigned = (id: string) =>
    `($5::text is null or exists(select 1 from module_order_fulfillment f where f.order_id=${id} and f.assignee=$5))`;
  const master = `($2 <> 'staff' or slot.staff_id = $1) and ($5::text is null or slot.staff_id = $5)`;
  const paymentScope = [
    hasOrders && `(p.kind='order' and ${assigned("p.subject_id")})`,
    hasBookings &&
      `(p.kind='booking' and exists(select 1 from module_bookings b join module_booking_slots slot on slot.id=b.slot_id where b.id=p.subject_id and ${master}))`,
  ]
    .filter(Boolean)
    .join(" or ");
  const [inventory, orders, bookings, payments] = await Promise.all([
    loadInventory && actor.role !== "customer" ? loadInventory() : null,
    hasOrders
      ? pool.query<{
          ordered: string;
          active: string;
          ready: string;
          collected: string;
          cancelled: string;
          collected_amount: string;
        }>(
          `
      select count(*) as ordered, count(*) filter (where c.order_id is null and o.status in ('submitted', 'ready')) as active,
             count(*) filter (where c.order_id is null and o.status = 'ready') as ready,
             count(*) filter (where c.order_id is null and o.status = 'collected') as collected,
             count(*) filter (where c.order_id is not null) as cancelled,
             coalesce(sum(o.total_minor) filter (where c.order_id is null and o.status = 'collected'), 0)::text as collected_amount
      from module_orders o left join module_order_cancellations c on c.order_id = o.id
      where ${within("o.created_at")} and ${assigned("o.id")} and ($2 <> 'customer' or o.customer_id = $1)
    `,
          scope,
        )
      : null,
    hasBookings
      ? pool.query<{ confirmed: string; completed: string; cancelled: string }>(
          `
      select count(*) filter (where booking.status = 'booked') as confirmed,
             count(*) filter (where booking.status = 'completed') as completed,
             count(*) filter (where booking.status = 'cancelled') as cancelled
      from module_bookings as booking join module_booking_slots as slot on slot.id = booking.slot_id
      where ${within("booking.created_at")}
        and ($2 <> 'customer' or booking.customer_id = $1)
        and ${master}
    `,
          scope,
        )
      : null,
    hasPayments && (hasOrders || hasBookings)
      ? pool.query<{ received: string; count: string; returned: string }>(
          `
      with visible as (
        select p.* from module_payments p where ($2 <> 'customer' or p.customer_id = $1) and (${paymentScope})
      )
      select coalesce(sum(p.amount_minor),0)::text as received, count(*) as count,
        (select coalesce(sum(r.amount_minor),0)::text from module_refunds r
         join visible paid using(kind,subject_id) where ${within("r.created_at")}) as returned
      from visible p where ${within("p.confirmed_at")}
    `,
          scope,
        )
      : null,
  ]);
  return { inventory, orders: orders?.rows[0], bookings: bookings?.rows[0], payments: payments?.rows[0] };
}
