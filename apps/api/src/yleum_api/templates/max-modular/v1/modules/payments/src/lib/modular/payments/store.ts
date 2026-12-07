import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { inProjectTransaction, orderWasCancelled } from "@/lib/modular/transaction";

export type PaymentSources = { hasOrders?: boolean; hasBookings?: boolean; hasEstimates?: boolean };
export type PaymentFilter = "unpaid" | "paid" | "all";
type Payment = {
  kind: "order" | "booking" | "estimate";
  subject: string;
  title: string;
  amount: string;
  method: "cash" | "terminal" | "online" | null;
  confirmed_at: Date | null;
  online_pending: boolean;
};

const orders = `select 'order'::text as kind, o.id as subject,
    'Заказ № ' || left(o.id::text, 8) as title, o.total_minor::text as amount,
    p.method, p.confirmed_at, o.created_at as created
  from module_orders o left join module_payments p on p.kind = 'order' and p.subject_id = o.id
  where ($2 <> 'customer' or o.customer_id = $1) and o.total_minor > 0
    and not exists (select 1 from module_order_cancellations c where c.order_id = o.id)`;
const bookings = `select 'booking'::text as kind, b.id as subject, s.service as title,
    s.price_minor::text as amount, p.method, p.confirmed_at, b.created_at as created
  from module_bookings b join module_booking_slots s on s.id = b.slot_id
  left join module_payments p on p.kind = 'booking' and p.subject_id = b.id
  where b.status <> 'cancelled' and ($2 <> 'customer' or b.customer_id = $1)
    and ($2 <> 'staff' or s.staff_id = $1) and s.price_minor > 0`;
const estimates = `select 'estimate'::text as kind, r.submission_id as subject, s.title,
    p.amount_minor::text as amount, case when p.state = 'succeeded' then 'online' end as method,
    p.confirmed_at, p.approved_at as created
  from module_form_payments p join module_form_requests r on r.submission_id = p.submission_id
  join module_form_submissions s on s.id = r.submission_id
  where r.status <> 'cancelled' and ($2 <> 'customer' or s.owner_id = $1)`;

export type PaymentTarget = Pick<Payment, "kind" | "subject">;

export async function listPayments(actor: ModuleActor, sources: PaymentSources, filter: PaymentFilter, online: boolean, target?: PaymentTarget): Promise<Payment[]> {
  if (target && !z.string().uuid().safeParse(target.subject).success) return [];
  const queries = [sources.hasOrders ? orders : "", sources.hasBookings ? bookings : "",
    sources.hasEstimates ? estimates : ""].filter(Boolean);
  if (!queries.length) return [];
  const onlinePending = online ? `exists (select 1 from module_online_payments as online
    where online.kind = payable.kind and online.subject_id = payable.subject and online.state <> 'canceled')` : "false";
  const pending = sources.hasEstimates ? `case when payable.kind = 'estimate' then exists (
    select 1 from module_form_payments where submission_id = payable.subject and state = 'pending'
  ) else ${onlinePending} end` : onlinePending;
  return (await pool.query<Payment>(`
    select payable.*, ${pending} as online_pending from (${queries.join(" union all ")}) as payable
    where ($3 = 'all' or ($3 = 'paid' and method is not null) or ($3 = 'unpaid' and method is null))
      and ($4::uuid is null or (subject = $4 and kind = $5))
    order by coalesce(confirmed_at, created) desc, subject limit 60
  `, [actor.id, actor.role, filter, target?.subject ?? null, target?.kind ?? null])).rows;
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
    const recorded = await client.query("select 1 from module_payments where kind = $1 and subject_id = $2", [kind, subject]);
    if (recorded.rowCount) return "already";
    if (composition.composition.integrations.some(id => id === "yookassa")) {
      const online = await client.query(`select 1 from module_online_payments
        where kind = $1 and subject_id = $2 and state <> 'canceled'`, [kind, subject]);
      if (online.rowCount) return "online-pending";
    }
    const inserted = await client.query(`insert into module_payments (kind, subject_id, customer_id,
      amount_minor, method, confirmed_by) values ($1,$2,$3,$4,$5,$6)
      on conflict (kind, subject_id) do nothing`, [kind, subject, amount.customer_id, amount.amount, method, actor.id]);
    return inserted.rowCount === 1 ? "paid" : "already";
  });
}
