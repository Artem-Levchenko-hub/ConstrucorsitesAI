import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { inProjectTransaction, orderWasCancelled } from "@/lib/modular/transaction";

export type PaymentSources = { hasOrders?: boolean; hasBookings?: boolean };
type Payment = {
  kind: "order" | "booking";
  subject: string;
  title: string;
  amount: string;
  method: "cash" | "terminal" | "online" | null;
};

const orders = `select 'order'::text as kind, o.id as subject,
    'Заказ № ' || left(o.id::text, 8) as title, o.total_minor::text as amount,
    p.method, o.created_at as created
  from module_orders o left join module_payments p on p.kind = 'order' and p.subject_id = o.id
  where ($2 <> 'customer' or o.customer_id = $1) and o.total_minor > 0
    and not exists (select 1 from module_order_cancellations c where c.order_id = o.id)`;
const bookings = `select 'booking'::text as kind, b.id as subject, s.service as title,
    s.price_minor::text as amount, p.method, b.created_at as created
  from module_bookings b join module_booking_slots s on s.id = b.slot_id
  left join module_payments p on p.kind = 'booking' and p.subject_id = b.id
  where b.status <> 'cancelled' and ($2 <> 'customer' or b.customer_id = $1)
    and ($2 <> 'staff' or s.staff_id = $1) and s.price_minor > 0`;

export async function listPayments(actor: ModuleActor, sources: PaymentSources): Promise<Payment[]> {
  const queries = [sources.hasOrders ? orders : "", sources.hasBookings ? bookings : ""].filter(Boolean);
  if (!queries.length) return [];
  return (await pool.query<Payment>(`${queries.join(" UNION ALL ")} order by created desc, subject limit 60`, [actor.id, actor.role])).rows;
}

const receipt = z.object({ subject: z.string().uuid(), kind: z.enum(["order", "booking"]), method: z.enum(["cash", "terminal"]) });

export async function recordPayment(actor: ModuleActor, sources: PaymentSources, form: FormData) {
  if (actor.role === "customer") return "unavailable";
  const parsed = receipt.safeParse(Object.fromEntries(form));
  if (!parsed.success) return "unavailable";
  const { kind, subject, method } = parsed.data;
  if ((kind === "order" && !sources.hasOrders) || (kind === "booking" && !sources.hasBookings)) return "unavailable";
  return inProjectTransaction(async client => {
    const result = kind === "order" ? await client.query<{ customer_id: string; amount: string }>(`
      select customer_id, total_minor::text as amount from module_orders
      where id = $1 and total_minor > 0 for update
    `, [subject]) : await client.query<{ customer_id: string; amount: string }>(`
      select b.customer_id, s.price_minor::text as amount
      from module_bookings b join module_booking_slots s on s.id = b.slot_id
      where b.id = $1 and b.status <> 'cancelled' and s.price_minor > 0
        and ($2 = 'admin' or s.staff_id = $3) for update of b
    `, [subject, actor.role, actor.id]);
    const amount = result.rows[0];
    if (!amount || (kind === "order" && await orderWasCancelled(client, subject))) return "unavailable";
    if (composition.composition.integrations.some(id => id === "yookassa")) {
      const online = await client.query(`select 1 from module_online_payments
        where kind = $1 and subject_id = $2 and state = 'pending'`, [kind, subject]);
      if (online.rowCount) return "online-pending";
    }
    const inserted = await client.query(`insert into module_payments (kind, subject_id, customer_id,
      amount_minor, method, confirmed_by) values ($1,$2,$3,$4,$5,$6)
      on conflict (kind, subject_id) do nothing`, [kind, subject, amount.customer_id, amount.amount, method, actor.id]);
    return inserted.rowCount === 1 ? "paid" : "already";
  });
}
