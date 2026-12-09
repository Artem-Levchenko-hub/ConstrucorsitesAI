import { randomUUID } from "node:crypto";
import type { PoolClient } from "pg";
import { lockAdmin } from "@/lib/modular/access";
import { reserveCall, refundRefusal } from "@/lib/modular/assistant/store";
import { inProjectTransaction } from "@/lib/modular/transaction";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { loadOwnFormSubmission } from "@/lib/modular/forms/store";

const settings = z
  .object({
    title: z.string().trim().min(1).max(100),
    instructions: z.string().trim().min(1).max(1400),
    format: z.enum(["text", "meal_plan"]),
  })
  .strict();
export type TaskSettings = z.infer<typeof settings>;

type TaskRun = TaskSettings & {
  submission_id: string;
  message: string;
  answer: string | null;
  model: string | null;
  generation: string | null;
  dispatch_id: string | null;
};
export type TaskPlan =
  | { status: "unconfigured" | "missing" | "too_long" }
  | {
      status: "pending";
      instructions: string;
      format: TaskSettings["format"];
      message: string;
      generation: string | null;
    }
  | { status: "ready"; answer: string; model: string };

export async function readTaskSettings() {
  const { rows } = await pool.query<TaskSettings>(
    "select title, instructions, format from module_ai_task_settings where id = 1",
  );
  return rows[0] ?? null;
}

type Version = TaskSettings & { id: string; created_at: Date };
export async function instructionHistory(actor: ModuleActor) {
  if (actor.role !== "admin") return [];
  return (
    await pool.query<Version>(
      "select id,title,instructions,format,created_at from module_task_versions where submission_id is null order by created_at desc,id desc",
    )
  ).rows;
}

export async function saveTaskSettings(actor: ModuleActor, form: FormData) {
  const parsed = settings.safeParse({
    title: form.get("title"),
    instructions: form.get("instructions"),
    format: form.get("format"),
  });
  if (!parsed.success) return false;
  return inProjectTransaction(async (db) => {
    if (!(await lockAdmin(db, actor))) return false;
    await db.query("lock table module_ai_task_settings in share row exclusive mode");
    const latest = (
      await db.query<Version>(
        "select id from module_task_versions where submission_id is null order by created_at desc,id desc limit 1",
      )
    ).rows[0];
    if ((form.get("revision") ?? "") !== (latest?.id ?? "")) return false;
    if (!latest)
      await db.query(
        `insert into module_task_versions(id,actor,title,instructions,format)
     select $1,$2,title,instructions,format from module_ai_task_settings where id=1`,
        [randomUUID(), actor.id],
      );
    const { title, instructions, format } = parsed.data;
    await db.query(
      `insert into module_ai_task_settings(id,title,instructions,format) values(1,$1,$2,$3)
     on conflict(id) do update set title=excluded.title,instructions=excluded.instructions,format=excluded.format`,
      [title, instructions, format],
    );
    await db.query(
      `insert into module_task_versions(id,actor,title,instructions,format,created_at)
     values($1,$2,$3,$4,$5,clock_timestamp())`,
      [randomUUID(), actor.id, title, instructions, format],
    );
    return true;
  });
}

export async function archivedAnswers(actor: ModuleActor, ids: string[]) {
  return (
    await pool.query<{ submission_id: string; title: string; answer: string; id: string }>(
      `
   select id,submission_id,title,answer from module_task_versions where actor=$1 and submission_id=any($2::uuid[])
   order by created_at desc,id desc`,
      [actor.id, ids],
    )
  ).rows;
}

// Only the owner of the saved result may request another paid attempt. Keep
// previous results and the exact submitted answers. Never rotate an unknown run.
export async function prepareRepeat(actor: ModuleActor, form: FormData) {
  const parsed = z
    .object({ submission: z.string().uuid(), dispatch: z.string().uuid(), consent: z.literal("yes") })
    .safeParse(Object.fromEntries(form));
  if (!parsed.success) return false;
  const { submission, dispatch } = parsed.data;
  return inProjectTransaction(async (db) => {
    const prev = (
      await db.query<TaskRun>(
        `select * from module_ai_task_runs where actor_id=$1 and submission_id=$2 and dispatch_id=$3 and answer is not null for update`,
        [actor.id, submission, dispatch],
      )
    ).rows[0];
    const config = (await db.query<TaskSettings>("select * from module_ai_task_settings where id=1")).rows[0];
    if (!prev || !config) return false;
    await db.query(
      `insert into module_task_versions(id,actor,submission_id,title,instructions,format,answer,model,created_at)
     values($1,$2,$3,$4,$5,$6,$7,$8,clock_timestamp())`,
      [
        randomUUID(),
        actor.id,
        submission,
        prev.title,
        prev.instructions,
        prev.format,
        prev.answer,
        prev.model,
      ],
    );
    await db.query(
      `update module_ai_task_runs set title=$2,instructions=$3,format=$4,answer=null,model=null,completed_at=null,dispatch_id=null,dispatched_at=null where submission_id=$1`,
      [submission, config.title, config.instructions, config.format],
    );
    return true;
  });
}

const generationSql = `(select id from module_task_versions where submission_id=module_ai_task_runs.submission_id
 order by created_at desc,id desc limit 1)`;

export async function ownTaskRuns(actor: ModuleActor, ids: string[]) {
  const { rows } = await pool.query<
    Pick<TaskRun, "submission_id" | "title" | "answer" | "dispatch_id" | "generation">
  >(
    `
    select submission_id, title, answer,dispatch_id,${generationSql} as generation from module_ai_task_runs
    where actor_id = $1 and submission_id = any($2::uuid[])
  `,
    [actor.id, ids],
  );
  return new Map(rows.map((row) => [row.submission_id, row]));
}

function planFromRun(row: TaskRun): TaskPlan {
  if (row.answer !== null && row.model !== null)
    return { status: "ready", answer: row.answer, model: row.model };
  return {
    status: "pending",
    instructions: row.instructions,
    format: row.format,
    message: row.message,
    generation: row.generation,
  };
}

export async function planTask(actor: ModuleActor, id: string, readOnly = false): Promise<TaskPlan> {
  async function previous() {
    const { rows } = await pool.query<TaskRun>(
      `
      select submission_id, title, instructions, format, message, answer, model, ${generationSql} as generation
      from module_ai_task_runs where submission_id = $1 and actor_id = $2
    `,
      [id, actor.id],
    );
    return rows[0];
  }
  const entry = await loadOwnFormSubmission(actor, id);
  if (!entry) return { status: "missing" };
  const found = await previous();
  if (found) return planFromRun(found);
  if (readOnly) return { status: "missing" };
  const config = await readTaskSettings();
  if (!config) return { status: "unconfigured" };
  const message = JSON.stringify({ form: entry.title, answers: entry.answers });
  if (Array.from(message).length > 4000) return { status: "too_long" };
  const { rows } = await pool.query<TaskRun>(
    `
    insert into module_ai_task_runs (submission_id, actor_id, title, instructions, format, message)
    values ($1, $2, $3, $4, $5, $6)
    on conflict (submission_id) do nothing
    returning submission_id, title, instructions, format, message, answer, model,null::uuid as generation
  `,
    [entry.id, actor.id, config.title, config.instructions, config.format, message],
  );
  const created = rows[0] ?? (await previous());
  return created ? planFromRun(created) : { status: "missing" };
}

async function current(db: PoolClient, actor: ModuleActor, id: string, generation: string | null) {
  const locked = await db.query(
    "select 1 from module_ai_task_runs where submission_id=$1 and actor_id=$2 for update",
    [id, actor.id],
  );
  if (!locked.rowCount) return false;
  // Separate statement after the lock so a concurrent repeat is visible here.
  const active = await db.query(
    `select 1 from module_ai_task_runs where submission_id=$1 and ${generationSql} is not distinct from $2::uuid`,
    [id, generation],
  );
  return Boolean(active.rowCount);
}

export async function claimTaskDispatch(
  actor: ModuleActor,
  id: string,
  attempt: string,
  generation: string | null,
) {
  return inProjectTransaction((db) =>
    reserveCall(db, actor.id, attempt, async () => {
      if (!(await current(db, actor, id, generation))) return false;
      const result = await db.query(
        "update module_ai_task_runs set dispatch_id=$2,dispatched_at=now() where submission_id=$1 and dispatched_at is null",
        [id, attempt],
      );
      return result.rowCount === 1;
    }),
  );
}

export async function releaseRefusedDispatch(actor: ModuleActor, id: string, attempt: string) {
  return inProjectTransaction(async (db) => {
    const changed = await db.query(
      `update module_ai_task_runs set dispatch_id=null,dispatched_at=null
     where submission_id=$1 and actor_id=$2 and dispatch_id=$3 and answer is null`,
      [id, actor.id, attempt],
    );
    if (!changed.rowCount) return false;
    await refundRefusal(db, actor.id, attempt);
    return true;
  });
}

export async function completeTask(
  actor: ModuleActor,
  id: string,
  answer: string,
  model: string,
  generation: string | null,
): Promise<TaskPlan> {
  return inProjectTransaction(async (db) => {
    if (!(await current(db, actor, id, generation))) return { status: "missing" } as const;
    const result = await db.query<TaskRun>(
      `update module_ai_task_runs set answer=coalesce(answer,$2),model=coalesce(model,$3),
     completed_at=coalesce(completed_at,now()) where submission_id=$1 and dispatched_at is not null returning *`,
      [id, answer, model],
    );
    return result.rows[0] ? planFromRun(result.rows[0]) : ({ status: "missing" } as const);
  });
}
