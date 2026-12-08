import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { loadOwnFormSubmission } from "@/lib/modular/forms/store";

const settings = z.object({
  title: z.string().trim().min(1).max(100),
  instructions: z.string().trim().min(1).max(1400),
  format: z.enum(["text", "meal_plan"]),
}).strict();
export type TaskSettings = z.infer<typeof settings>;

type TaskRun = TaskSettings & { submission_id: string; message: string; answer: string | null; model: string | null };
export type TaskPlan = { status: "unconfigured" | "missing" | "too_long" }
  | { status: "pending"; instructions: string; format: TaskSettings["format"]; message: string }
  | { status: "ready"; answer: string; model: string };

export async function readTaskSettings() {
  const { rows } = await pool.query<TaskSettings>("select title, instructions, format from module_ai_task_settings where id = 1");
  return rows[0] ?? null;
}

export async function saveTaskSettings(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return false;
  const parsed = settings.safeParse({
    title: form.get("title"), instructions: form.get("instructions"), format: form.get("format"),
  });
  if (!parsed.success) return false;
  const { title, instructions, format } = parsed.data;
  await pool.query(`
    insert into module_ai_task_settings (id, title, instructions, format)
    values (1, $1, $2, $3)
    on conflict (id) do update set title = excluded.title, instructions = excluded.instructions, format = excluded.format
  `, [title, instructions, format]);
  return true;
}

export async function ownTaskRuns(actor: ModuleActor, ids: string[]) {
  const { rows } = await pool.query<Pick<TaskRun, "submission_id" | "title" | "answer">>(`
    select submission_id, title, answer from module_ai_task_runs
    where actor_id = $1 and submission_id = any($2::uuid[])
  `, [actor.id, ids]);
  return new Map(rows.map(row => [row.submission_id, row]));
}

function planFromRun(row: TaskRun): TaskPlan {
  if (row.answer !== null && row.model !== null) return { status: "ready", answer: row.answer, model: row.model };
  return { status: "pending", instructions: row.instructions, format: row.format, message: row.message };
}

export async function planTask(actor: ModuleActor, id: string): Promise<TaskPlan> {
  async function previous() {
    const { rows } = await pool.query<TaskRun>(`
      select submission_id, title, instructions, format, message, answer, model
      from module_ai_task_runs where submission_id = $1 and actor_id = $2
    `, [id, actor.id]);
    return rows[0];
  }
  const entry = await loadOwnFormSubmission(actor, id);
  if (!entry) return { status: "missing" };
  const found = await previous();
  if (found) return planFromRun(found);
  const config = await readTaskSettings();
  if (!config) return { status: "unconfigured" };
  const message = JSON.stringify({ form: entry.title, answers: entry.answers });
  if (Array.from(message).length > 4000) return { status: "too_long" };
  const { rows } = await pool.query<TaskRun>(`
    insert into module_ai_task_runs (submission_id, actor_id, title, instructions, format, message)
    values ($1, $2, $3, $4, $5, $6)
    on conflict (submission_id) do nothing
    returning submission_id, title, instructions, format, message, answer, model
  `, [entry.id, actor.id, config.title, config.instructions, config.format, message]);
  const created = rows[0] ?? await previous();
  return created ? planFromRun(created) : { status: "missing" };
}

export async function claimTaskDispatch(actor: ModuleActor, id: string, attempt: string): Promise<boolean> {
  const result = await pool.query(`
    update module_ai_task_runs set dispatch_id = $3, dispatched_at = now()
    where submission_id = $1 and actor_id = $2 and dispatched_at is null
  `, [id, actor.id, attempt]);
  return result.rowCount === 1;
}

export async function releaseRefusedDispatch(actor: ModuleActor, id: string, attempt: string): Promise<boolean> {
  const result = await pool.query(`
    update module_ai_task_runs set dispatch_id = null, dispatched_at = null
    where submission_id = $1 and actor_id = $2 and dispatch_id = $3 and answer is null
  `, [id, actor.id, attempt]);
  return result.rowCount === 1;
}

export async function completeTask(actor: ModuleActor, id: string, answer: string, model: string): Promise<TaskPlan> {
  const { rows } = await pool.query<TaskRun>(`
    update module_ai_task_runs
    set answer = coalesce(answer, $3), model = coalesce(model, $4), completed_at = coalesce(completed_at, now())
    where submission_id = $1 and actor_id = $2 and dispatched_at is not null
    returning submission_id, title, instructions, format, message, answer, model
  `, [id, actor.id, answer, model]);
  return rows[0] ? planFromRun(rows[0]) : { status: "missing" };
}
