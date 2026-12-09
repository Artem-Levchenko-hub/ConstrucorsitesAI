import { z } from "zod";
import { ManagementError } from "@/lib/omnia/management-resources";
import { inProjectTransaction } from "@/lib/modular/transaction";
import { settleOnline } from "./integration-rpc";

const payload = z
  .object({
    op: z.literal("module-refund-sync"),
    actor: z.string().regex(/^[1-9][0-9]{0,18}$/),
    intent: z.string().uuid(),
    total: z.number().int().positive().safe(),
    // Older platforms sent refunds for already confirmed payments only.
    settlement: z
      .object({
        state: z.enum(["succeeded", "canceled"]),
        captured: z.string().datetime({ offset: true }).nullable(),
        purchase: z
          .object({ kind: z.enum(["order", "booking"]), subject: z.string().uuid() })
          .strict()
          .nullable(),
      })
      .strict()
      .optional(),
    refunds: z
      .array(
        z
          .object({
            id: z.string().regex(/^[a-zA-Z0-9_-]{10,128}$/),
            amount: z.number().int().positive().safe(),
            created: z.string().datetime({ offset: true }),
          })
          .strict(),
      )
      .max(100),
  })
  .strict();

function reject(): never {
  throw new ManagementError("invalid_request");
}

export async function handleRefundSync(raw: unknown) {
  if (!raw || typeof raw !== "object" || !("op" in raw) || raw.op !== "module-refund-sync") return;
  const parsed = payload.safeParse(raw);
  if (!parsed.success) reject();
  const { actor, intent, total, settlement, refunds } = parsed.data;
  if (
    (!settlement && !refunds.length) ||
    (settlement?.state === "canceled" && refunds.length) ||
    new Set(refunds.map((row) => row.id)).size !== refunds.length ||
    refunds.reduce((s, r) => s + r.amount, 0) > total
  )
    reject();
  const count = await inProjectTransaction(async (db) => {
    // Locate legacy purchases by the immutable intent, never by amount or name.
    const invoice = (
      await db.query<{ kind: "booking" | "order"; subject: string }>(
        `
     select kind,subject_id::text subject from module_online_payments where id=$1 and customer_id=$2 and amount_minor=$3`,
        [intent, actor, total],
      )
    ).rows[0];
    if (!invoice) reject();
    const { kind, subject } = invoice;
    if (settlement) {
      const purchase = settlement.purchase;
      if (purchase && (purchase.kind !== kind || purchase.subject !== subject)) reject();
      await settleOnline(
        db,
        { actor, kind, subject },
        intent,
        String(total),
        settlement.state,
        settlement.captured,
      );
      // A previous canceled intent can belong to a purchase paid later with
      // another intent. Never touch that later receipt or its refund ledger.
      if (settlement.state === "canceled") return 0;
    }
    const paid = await db.query(
      `select 1 from module_payments p
     join module_online_payments i using(kind,subject_id,customer_id,amount_minor)
     where i.id=$1 and p.customer_id=$2 and p.amount_minor=$3 and p.method='online'
       and i.state='succeeded' for update of p`,
      [intent, actor, total],
    );
    if (!paid.rowCount) reject();
    for (const row of refunds) {
      await db.query(
        `insert into module_refunds(provider_id,kind,subject_id,amount_minor,created_at)
       values($1,$2,$3,$4,$5) on conflict(provider_id) do nothing`,
        [row.id, kind, subject, row.amount, row.created],
      );
    }
    // Compare in PostgreSQL so two timestamps in the same millisecond do not match.
    const saved = await db.query(
      `select r.provider_id,expected.id from module_refunds r
     left join jsonb_to_recordset($3::jsonb) as expected(id text,amount bigint,created timestamptz)
     on expected.id=r.provider_id and expected.amount=r.amount_minor and expected.created=r.created_at
     where r.kind=$1 and r.subject_id=$2`,
      [kind, subject, JSON.stringify(refunds)],
    );
    if (saved.rows.length !== refunds.length || saved.rows.some((row) => !row.id)) reject();
    return saved.rows.length;
  });
  return Response.json({ count }, { headers: { "Cache-Control": "no-store" } });
}
