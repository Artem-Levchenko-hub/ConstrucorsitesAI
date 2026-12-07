import { z } from "zod";
import type { PoolClient } from "pg";
import { ManagementError } from "@/lib/omnia/management-resources";
import composition from "@/lib/modular/composition.json";
import { inProjectTransaction, orderWasCancelled } from "@/lib/modular/transaction";

const operations = new Set(["module-notice", "module-payment-reserve", "module-payment-current", "module-payment-settle", "module-catalog-admin"]);
const maxActor = z.string().regex(/^[1-9][0-9]{0,18}$/);
const catalogAdmin = z.object({ op: z.literal("module-catalog-admin"), actor: maxActor }).strict();
const identity = z.object({
  actor: maxActor,
  subject: z.string().uuid(),
  kind: z.enum(["order", "booking", "estimate"]),
});
const settle = identity.extend({
  op: z.literal("module-payment-settle"),
  intent: z.string().uuid(),
  amount: z.string().regex(/^[1-9][0-9]{0,13}$/),
  state: z.enum(["succeeded", "canceled"]),
}).strict();
const request = identity.extend({
  op: z.enum(["module-notice", "module-payment-reserve", "module-payment-current"]),
}).strict();
type Claim = { id: string; state: "pending" | "succeeded" | "canceled"; amount: string };
type ReceiptLine = { name: string; quantity: number; unit_minor: string };

async function estimatePayment(command: z.infer<typeof request> | z.infer<typeof settle>) {
  const { actor, subject, op } = command;
  return inProjectTransaction(async client => {
    // Serialize payment with approval, cancellation and other attempts on the same request.
    const request = await client.query<{ title: string; amount: string; customer_id: string }>(`
      select s.title, s.quote_minor::text as amount, s.owner_id as customer_id
      from module_form_requests r join module_form_submissions s on s.id = r.submission_id
      where r.submission_id = $1 and r.status <> 'cancelled'
        and (s.owner_id = $2 or ($3 and exists (
          select 1 from module_team where max_user_id = $2 and role in ('staff', 'admin')
        )))
      for update of r
    `, [subject, actor, op !== "module-payment-reserve"]);
    const estimate = request.rows[0];
    if (!estimate) throw new ManagementError("not_found", 404);
    const state = await client.query<{
      id: string | null; amount: string; state: "approved" | "pending" | "succeeded";
    }>(`
      select intent_id as id, amount_minor::text as amount, state
      from module_form_payments where submission_id = $1
    `, [subject]);
    const payment = state.rows[0];
    if (!payment || payment.amount !== estimate.amount) throw new ManagementError("quote_changed", 409);
    if (command.op === "module-payment-settle") {
      const { intent, amount, state } = command;
      if (payment.id !== intent || payment.amount !== amount || (payment.state === "succeeded" && state !== "succeeded")) {
        throw new ManagementError("quote_changed", 409);
      }
      if (payment.state === "pending") {
        if (state === "succeeded") await client.query(`
          update module_form_payments set state = 'succeeded', confirmed_at = now() where submission_id = $1
        `, [subject]);
        else await client.query(`
          update module_form_payments set state = 'approved', intent_id = null where submission_id = $1
        `, [subject]);
      }
      return { id: intent, amount, state };
    }
    if (op === "module-payment-current") {
      if (!payment.id) throw new ManagementError("not_found", 404);
      return { ...payment, customer_id: estimate.customer_id };
    }
    if (payment.state === "succeeded") return { ...payment, customer_id: estimate.customer_id };
    const claim = payment.id ? payment : (await client.query<Claim>(`
      update module_form_payments set state = 'pending', intent_id = gen_random_uuid()
      where submission_id = $1 returning intent_id as id, amount_minor::text as amount, state
    `, [subject])).rows[0];
    return { ...claim, customer_id: estimate.customer_id,
      lines: [{ name: estimate.title, quantity: 1, unit_minor: claim.amount }] };
  });
}

async function receiptLines(client: PoolClient, kind: "order" | "booking", subject: string, amount: string) {
  const { rows } = kind === "order" ? await client.query<ReceiptLine>(`
    select name, quantity, price_minor::text as unit_minor
    from module_order_items where order_id = $1 and price_minor > 0 order by item_id limit 81
  `, [subject]) : await client.query<ReceiptLine>(`
    select slot.service as name, 1 as quantity, slot.price_minor::text as unit_minor
    from module_bookings booking join module_booking_slots slot on slot.id = booking.slot_id
    where booking.id = $1 and slot.price_minor > 0
  `, [subject]);
  const total = rows.reduce((sum, line) => sum + line.quantity * Number(line.unit_minor), 0);
  if (!rows.length || rows.length > 80 || total !== Number(amount)) {
    throw new ManagementError("quote_changed", 409);
  }
  return rows;
}

export async function handleModuleIntegration(raw: unknown) {
  if (!raw || typeof raw !== "object" || !("op" in raw) || typeof raw.op !== "string" || !operations.has(raw.op)) return;
  if (raw.op === "module-catalog-admin") {
    const parsed = catalogAdmin.safeParse(raw);
    if (!parsed.success) throw new ManagementError("invalid_request");
    const allowed = await inProjectTransaction(async client => {
      const result = await client.query("select 1 from module_team where max_user_id = $1 and role = 'admin'", [parsed.data.actor]);
      return result.rowCount === 1;
    });
    return Response.json({ allowed }, { headers: { "Cache-Control": "no-store" } });
  }
  const parsed = (raw.op === "module-payment-settle" ? settle : request).safeParse(raw);
  if (!parsed.success) throw new ManagementError("invalid_request");
  const { kind, subject, actor, op } = parsed.data;
  const required = op === "module-notice" ? "max-notifications" : "yookassa";
  const supportsPaymentSubject = kind === "estimate"
    ? op !== "module-notice" && composition.install_order.includes("calculator") && composition.install_order.includes("requests")
    : composition.install_order.includes(kind === "order" ? "cart" : "booking");
  if (!composition.composition.integrations.includes(required) || !supportsPaymentSubject) {
    throw new ManagementError("unsupported", 409);
  }
  if (kind === "estimate") {
    const result = await estimatePayment(parsed.data);
    return Response.json(result, { headers: { "Cache-Control": "no-store" } });
  }
  const result = await inProjectTransaction(async client => {
    const records = kind === "order" ? await client.query<{ status: string; amount: string }>(`
      select status, total_minor::text as amount from module_orders where id = $1 and customer_id = $2 for update
    `, [subject, actor]) : await client.query<{ status: string; amount: string }>(`
      select b.status, s.price_minor::text as amount from module_bookings b join module_booking_slots s on s.id = b.slot_id
      where b.id = $1 and b.customer_id = $2 for update of b
    `, [subject, actor]);
    const row = records.rows[0];
    if (!row) throw new ManagementError("not_found", 404);
    const status = kind === "order" && await orderWasCancelled(client, subject) ? "cancelled" : row.status;
    if (op === "module-notice") return { status };
    if (status === "cancelled" || Number(row.amount) <= 0 || Number(row.amount) > 100_000_000) {
      throw new ManagementError("quote_changed", 409);
    }
    const current = await client.query<Claim>(`select id, state, amount_minor::text as amount
      from module_online_payments where kind = $1 and subject_id = $2 and customer_id = $3 and state <> 'canceled'`,
    [kind, subject, actor]);
    const claim = current.rows[0];
    if (parsed.data.op === "module-payment-settle") {
      const { intent, amount, state } = parsed.data;
      if (!claim || claim.id !== intent || claim.amount !== amount || row.amount !== amount || (claim.state === "succeeded" && state !== "succeeded")) {
        throw new ManagementError("quote_changed", 409);
      }
      if (state === "succeeded") await client.query(`insert into module_payments
        (kind, subject_id, customer_id, amount_minor, method, confirmed_by)
        values ($1,$2,$3,$4,'online','yookassa') on conflict (kind, subject_id) do nothing`,
      [kind, subject, actor, amount]);
      await client.query("update module_online_payments set state = $1 where id = $2", [state, intent]);
      return { id: intent, state, amount };
    }
    if (op === "module-payment-current") {
      if (!claim) throw new ManagementError("not_found", 404);
      return claim;
    }
    if (claim?.state === "succeeded") return claim;
    const lines = await receiptLines(client, kind, subject, row.amount);
    if (claim) return { ...claim, lines };
    const paid = await client.query("select 1 from module_payments where kind = $1 and subject_id = $2", [kind, subject]);
    if (paid.rowCount) throw new ManagementError("quote_changed", 409);
    const added = await client.query<Claim>(`insert into module_online_payments (kind, subject_id, customer_id, amount_minor)
      values ($1,$2,$3,$4) returning id, state, amount_minor::text as amount`, [kind, subject, actor, row.amount]);
    return { ...added.rows[0], lines };
  });
  return Response.json(result, { headers: { "Cache-Control": "no-store" } });
}
