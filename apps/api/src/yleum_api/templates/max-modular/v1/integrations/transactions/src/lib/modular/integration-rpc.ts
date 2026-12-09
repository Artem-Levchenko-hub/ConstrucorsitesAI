import { z } from "zod";
import type { PoolClient } from "pg";
import { ManagementError } from "@/lib/omnia/management-resources";
import composition from "@/lib/modular/composition.json";
import { inProjectTransaction, orderWasCancelled, orderAwaitingSubstitution } from "@/lib/modular/transaction";

const operations = new Set(["module-notice", "module-payment-reserve", "module-payment-current", "module-payment-settle", "module-catalog-admin"]);
const maxActor = z.string().regex(/^[1-9][0-9]{0,18}$/);
const catalogAdmin = z.object({ op: z.literal("module-catalog-admin"), actor: maxActor }).strict();
const identity = z.object({
  actor: maxActor,
  subject: z.string().uuid(),
  kind: z.enum(["order", "booking"]),
});
const settle = identity.extend({
  op: z.literal("module-payment-settle"),
  intent: z.string().uuid(),
  amount: z.string().regex(/^[1-9][0-9]{0,13}$/),
  state: z.enum(["succeeded", "canceled"]),
}).strict();
const request = identity.extend({
  op: z.enum(["module-notice", "module-payment-current"]),
}).strict();
const reserve=identity.extend({
  op:z.literal("module-payment-reserve"),
  expected_amount:z.string().regex(/^[1-9][0-9]{0,13}$/),
  pending_intent:z.string().uuid().nullable(),
}).strict();
type Claim = { id: string; state: "pending" | "succeeded" | "canceled"; amount: string };
type ReceiptLine = { name: string; quantity: number; unit_minor: string };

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

type Subject=z.infer<typeof identity>;
function changed():never {throw new ManagementError("quote_changed",409);}

async function lockSubject(client:PoolClient,{kind,subject,actor}:Subject){
    const records = kind === "order" ? await client.query<{ status: string; amount: string }>(`
      select status, total_minor::text as amount from module_orders where id = $1 and customer_id = $2 for update
    `, [subject, actor]) : await client.query<{ status: string; amount: string }>(`
      select b.status, s.price_minor::text as amount from module_bookings b join module_booking_slots s on s.id = b.slot_id
      where b.id = $1 and b.customer_id = $2 for update of b,s
    `, [subject, actor]);
    const row = records.rows[0];
    if (!row) throw new ManagementError("not_found", 404);
    const status = kind === "order" && await orderWasCancelled(client, subject) ? "cancelled" : row.status;
    return {status,amount:row.amount};
}

async function verifyPayable(client:PoolClient,{kind,subject}:Subject,{amount,status}:{amount:string;status:string}){
    if (kind === "order" && await orderAwaitingSubstitution(client,subject)) throw new ManagementError("quote_changed",409);
    if (status === "cancelled" || Number(amount) <= 0 || Number(amount) > 100_000_000) {
      throw new ManagementError("quote_changed", 409);
    }

}

export async function settleOnline(client:PoolClient,who:Subject,intent:string,amount:string,state:"succeeded"|"canceled",captured:string|null=null){
 const {kind,subject,actor}=who;
 const row=await lockSubject(client,who);
 const claim=(await client.query<Claim>(`select id,state,amount_minor::text amount from module_online_payments
   where id=$1 and kind=$2 and subject_id=$3 and customer_id=$4 for update`,[intent,kind,subject,actor])).rows[0];
 if(!claim||claim.amount!==amount||row.amount!==amount|| (claim.state!=="pending"&&claim.state!==state))changed();
 if(claim.state==="pending")await verifyPayable(client,who,row);
 if(state==="succeeded"){
   if(claim.state==="pending")await client.query(`insert into module_payments
     (kind,subject_id,customer_id,amount_minor,method,confirmed_by,confirmed_at)
     values ($1,$2,$3,$4,'online','yookassa',coalesce($5::timestamptz,now())) on conflict (kind,subject_id) do nothing`,
     [kind,subject,actor,amount,captured]);
   const paid=await client.query(`select 1 from module_payments where kind=$1 and subject_id=$2 and customer_id=$3
      and amount_minor=$4 and method='online' for update`,[kind,subject,actor,amount]);
   if(!paid.rowCount)changed();
 }else if(claim.state==="pending"&&(await client.query("select 1 from module_payments where kind=$1 and subject_id=$2",[kind,subject])).rowCount)changed();
 if(claim.state==="pending")await client.query("update module_online_payments set state=$1 where id=$2",[state,intent]);
 return {id:intent,state,amount};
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
  const parsed = z.union([settle,reserve,request]).safeParse(raw);
  if (!parsed.success) throw new ManagementError("invalid_request");
  const { kind, subject, actor, op } = parsed.data;
  const required = op === "module-notice" ? "max-notifications" : "yookassa";
  if (!composition.composition.integrations.includes(required) ||
      !composition.install_order.includes(kind === "order" ? "cart" : "booking")) {
    throw new ManagementError("unsupported", 409);
  }
  const result = await inProjectTransaction(async client => {
    if(parsed.data.op==="module-payment-settle"){
      const {intent,amount,state}=parsed.data;
      return settleOnline(client,parsed.data,intent,amount,state);
    }
    const row=await lockSubject(client,parsed.data);
    if(op==="module-notice")return {status:row.status};
    await verifyPayable(client,parsed.data,row);
    const current = await client.query<Claim>(`select id, state, amount_minor::text as amount
      from module_online_payments where kind = $1 and subject_id = $2 and customer_id = $3 and state <> 'canceled'`,
    [kind, subject, actor]);
    const claim = current.rows[0];
    if(claim&&claim.amount!==row.amount)changed();
    if(parsed.data.op!=="module-payment-reserve"){
      if(!claim)throw new ManagementError("not_found",404);
      return claim;
    }
    if(parsed.data.expected_amount!==row.amount||parsed.data.pending_intent!==(claim?.id??null))changed();
    if (claim?.state === "succeeded") return claim;
    const lines = await receiptLines(client, kind, subject, row.amount);

    const paid = await client.query("select 1 from module_payments where kind = $1 and subject_id = $2", [kind, subject]);
    if (paid.rowCount) throw new ManagementError("quote_changed", 409);
    if (claim) return { ...claim, lines };
    const added = await client.query<Claim>(`insert into module_online_payments (kind, subject_id, customer_id, amount_minor)
      values ($1,$2,$3,$4) returning id, state, amount_minor::text as amount`, [kind, subject, actor, row.amount]);
    return { ...added.rows[0], lines };
  });
  return Response.json(result, { headers: { "Cache-Control": "no-store" } });
}
