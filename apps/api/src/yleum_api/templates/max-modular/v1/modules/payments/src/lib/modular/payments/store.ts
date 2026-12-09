import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";
import { staffCanWrite, lockAdmin } from "@/lib/modular/access";
import { inProjectTransaction, orderWasCancelled, orderAwaitingSubstitution } from "@/lib/modular/transaction";

export type PaymentSources = { hasOrders?: boolean; hasBookings?: boolean };
export type PaymentFilter = "unpaid" | "paid" | "all";
type Payment = {
  kind: "order" | "booking";
  subject: string;
  title: string;
  amount: string;
  slot_id: string | null;
  visit: string | null;
  completed: boolean;
  recent: boolean;
  method: "cash" | "terminal" | "online" | null;
  confirmed_at: Date | null;
  replacing: boolean;
  refunded: string;
  refund_total: string;
  online_pending: boolean;
  pending_intent:string|null;
  cash_total: string;
  terminal_total: string;
  online_total: string;
};

const orders = `select 'order'::text as kind, o.id as subject, null::uuid as slot_id, null::text as visit, exists (select 1 from module_order_substitutions proposal where proposal.order_id=o.id and proposal.state='pending') as replacing, false as completed, true as recent,
    'Заказ № ' || left(o.id::text, 8) as title, coalesce(p.amount_minor,o.total_minor)::text as amount,
    p.method, p.confirmed_at, o.created_at as created
  from module_orders o left join module_payments p on p.kind = 'order' and p.subject_id = o.id
  where ($2 <> 'customer' or o.customer_id = $1) and (p.method is not null or (o.total_minor > 0
    and not exists (select 1 from module_order_cancellations c where c.order_id = o.id)))`;
const bookings = `select 'booking'::text as kind, b.id as subject, s.id as slot_id,
    to_char(s.starts_at at time zone s.time_zone, 'DD.MM.YYYY · HH24:MI') as visit,
    false as replacing, b.status = 'completed' as completed, s.starts_at >= now() - interval '30 days' as recent, s.service as title,
    coalesce(p.amount_minor,s.price_minor)::text as amount, p.method, p.confirmed_at, b.created_at as created
  from module_bookings b join module_booking_slots s on s.id = b.slot_id
  left join module_payments p on p.kind = 'booking' and p.subject_id = b.id
  where (p.method is not null or (b.status <> 'cancelled' and s.price_minor > 0)) and ($2 <> 'customer' or b.customer_id = $1)
    and ($2 <> 'staff' or s.staff_id = $1)`;

export type PaymentTarget = Pick<Payment, "kind" | "subject">;

export type Journal = { number?:string; method?:string; day?:string };
export async function listPayments(actor: ModuleActor, sources: PaymentSources, filter: PaymentFilter, online: boolean, target?: PaymentTarget, offset = 0, limit = 60, journal: Journal = {}): Promise<Payment[]> {
  const {number = "", method = "", day = ""} = journal;
  if ((day && (!z.string().date().safeParse(day).success || day.startsWith("0000"))) ||
      !/^[0-9a-f-]{0,36}$/i.test(number) || !["","cash","terminal","online","pending"].includes(method)) return [];
  if (target && !z.string().uuid().safeParse(target.subject).success) return [];
  const queries = [sources.hasOrders ? orders : "", sources.hasBookings ? bookings : ""].filter(Boolean);
  if (!queries.length) return [];
  const pending = online ? `(select online.id from module_online_payments as online
    where online.kind = payable.kind and online.subject_id = payable.subject and online.state <> 'canceled')` : "null::uuid";
  return (await pool.query<Payment>(`
    with scoped as (
      select payable.*, coalesce((select sum(r.amount_minor) from module_refunds r where r.kind=payable.kind and r.subject_id=payable.subject),0)::text as refunded, ${pending} as pending_intent from (${queries.join(" union all ")}) as payable
    )
    select scoped.*, pending_intent is not null as online_pending, coalesce(sum(refunded::bigint) over (),0)::text as refund_total,
      coalesce(sum(amount::bigint) filter(where method='cash') over (),0)::text as cash_total,
      coalesce(sum(amount::bigint) filter(where method='terminal') over (),0)::text as terminal_total,
      coalesce(sum(amount::bigint) filter(where method='online') over (),0)::text as online_total
    from scoped
    where ($3 = 'all' or ($3 = 'paid' and method is not null) or ($3 = 'unpaid' and method is null))
      and ($4::uuid is null or (subject = $4 and kind = $5))
      and starts_with(subject::text,lower($8))
      and ($9 = '' or method = $9 or ($9 = 'pending' and method is null and pending_intent is not null))
      and ($10 = '' or (coalesce(confirmed_at,created) at time zone 'Europe/Moscow')::date = nullif($10,'')::date)
    order by coalesce(confirmed_at, created) desc, subject limit $6 offset $7
  `, [actor.id, actor.role, filter, target?.subject ?? null, target?.kind ?? null, limit, offset, number, method, day])).rows;
}

const receipt = z.object({ subject: z.string().uuid(), kind: z.enum(["order", "booking"]), method: z.enum(["cash", "terminal"]) });

export async function recordPayment(actor: ModuleActor, sources: PaymentSources, form: FormData) {
  if (actor.role === "customer") return "unavailable";
  const parsed = receipt.safeParse(Object.fromEntries(form));
  if (!parsed.success) return "unavailable";
  const { kind, subject, method } = parsed.data;
  if ((kind === "order" && !sources.hasOrders) || (kind === "booking" && !sources.hasBookings)) return "unavailable";
  return inProjectTransaction(async client => {
    if (!await staffCanWrite(client,actor,"payments") ||
        (actor.role === "admin" && !await lockAdmin(client,actor))) return "unavailable";
    const result = kind === "order" ? await client.query<{ customer_id: string; amount: string }>(`
      select customer_id, total_minor::text as amount from module_orders
      where id = $1 and total_minor > 0 for update
    `, [subject]) : await client.query<{ customer_id: string; amount: string }>(`
      select b.customer_id, s.price_minor::text as amount
      from module_bookings b join module_booking_slots s on s.id = b.slot_id
      where b.id = $1 and b.status <> 'cancelled' and s.price_minor > 0
        and ($2 = 'admin' or s.staff_id = $3) for update of b,s
    `, [subject, actor.role, actor.id]);
    const amount = result.rows[0];
    if (!amount || form.get("amount") !== amount.amount || (kind === "order" && await orderWasCancelled(client, subject))) return "unavailable";
    if (kind === "order" && await orderAwaitingSubstitution(client,subject)) return "substitution-pending";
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
