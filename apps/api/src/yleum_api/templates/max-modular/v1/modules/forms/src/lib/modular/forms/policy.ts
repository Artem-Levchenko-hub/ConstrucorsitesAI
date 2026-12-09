import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { inProjectTransaction } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";
import { visibleFormFields, type FormDefinition } from "./model";

export type Draft = { key: string; sequence: number; step: number; answers: Record<string, string> };
const draftInput = z.object({
  key: z.string().uuid(),
  sequence: z.number().int().positive().max(2147483646),
  step: z.number().int().min(0).max(16),
  answers: z.record(
    z.string().uuid(),
    z
      .string()
      .max(600)
      .refine((s) => !s.includes("\0")),
  ),
});

// Retention is opt-in per new submission. Requests and AI histories are
// separate business records, never cascade through them when expiring a form.
export async function expireStandalone() {
  const ai = composition.install_order.includes("ai_tasks");
  const unlinked = ai
    ? `and not exists(select 1 from module_ai_task_runs where submission_id=s.id)
    and not exists(select 1 from module_task_versions where submission_id=s.id)`
    : "";
  await inProjectTransaction(async (client) => {
    await client.query("delete from module_form_drafts where updated_at<now()-interval '7 days'");
    const expired = await client.query<{ id: string }>(`
      select s.id from module_form_receipts r join module_form_submissions s on s.id=r.submission_id
      where r.purge_after<=now() and not exists(select 1 from module_form_requests where submission_id=s.id)
      ${unlinked}
      order by s.id for update of s`);
    if (!expired.rowCount) return;
    await client.query(
      `delete from module_form_submissions s where id=any($1::uuid[])
      and not exists(select 1 from module_form_requests where submission_id=s.id)
      ${unlinked}`,
      [expired.rows.map((row) => row.id)],
    );
  });
}

export async function readDraft(actor: ModuleActor, id: string, revision: number) {
  if (actor.role !== "customer") return null;
  await expireStandalone();
  return (
    (
      await pool.query<Draft>(
        `select submission_key as key,sequence_no as sequence,step,answers
    from module_form_drafts where form_id=$1 and owner_id=$2 and revision=$3 and updated_at>=now()-interval '7 days'`,
        [id, actor.id, revision],
      )
    ).rows[0] ?? null
  );
}

export async function writeDraft(actor: ModuleActor, id: string, revision: number, input: unknown) {
  const parsed = draftInput.safeParse(input);
  if (actor.role !== "customer" || !z.string().uuid().safeParse(id).success || !parsed.success) return false;
  const { key, sequence, step, answers } = parsed.data;
  return inProjectTransaction(async (client) => {
    await lockResponses(client, id, actor.id);
    const form = (
      await client.query<Pick<FormDefinition, "fields">>(
        "select fields from module_forms where id=$1 and published and revision=$2 for share",
        [id, revision],
      )
    ).rows[0];
    if (
      !form ||
      (
        await client.query(
          "select 1 from module_form_submissions where form_id=$1 and owner_id=$2 and submission_key=$3",
          [id, actor.id, key],
        )
      ).rowCount
    )
      return false;
    const visible = visibleFormFields(form.fields, (k) => answers[k]);
    const safe = Object.fromEntries(
      visible.filter((field) => field.id in answers).map((field) => [field.id, answers[field.id]]),
    );
    const result = await client.query(
      `
      insert into module_form_drafts(form_id,owner_id,revision,submission_key,sequence_no,step,answers)
      values ($1,$2,$3,$4,$5,$6,$7)
      on conflict(form_id,owner_id) do update set revision=$3,submission_key=$4,sequence_no=$5,step=$6,answers=$7,updated_at=now()
      where module_form_drafts.revision<>$3 or module_form_drafts.updated_at<now()-interval '7 days'
        or (module_form_drafts.submission_key=$4 and module_form_drafts.sequence_no<$5)
    `,
      [id, actor.id, revision, key, sequence, step, JSON.stringify(safe)],
    );
    return result.rowCount === 1;
  });
}

export async function lockResponses(client: PoolClient, id: string, owner: string) {
  await client.query("select pg_advisory_xact_lock(hashtextextended('form-response:'||$1||':'||$2,0))", [
    id,
    owner,
  ]);
}

export async function confirmQuote(actor: ModuleActor, id: string) {
  if (actor.role !== "customer" || !z.string().uuid().safeParse(id).success) return false;
  await expireStandalone();
  const result = await pool.query(
    `
    update module_form_receipts r set confirmed_at=coalesce(confirmed_at,now())
    from module_form_submissions s where s.id=r.submission_id and s.id=$1 and s.owner_id=$2 and s.quote_minor is not null
      and (confirmed_at is not null or valid_until is null or valid_until>now())
  `,
    [id, actor.id],
  );
  return result.rowCount === 1;
}
