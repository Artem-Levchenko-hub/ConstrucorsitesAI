import { randomUUID } from "node:crypto";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { lockAdmin } from "@/lib/modular/access";
import { inProjectTransaction } from "@/lib/modular/transaction";

type Policy = {
  knowledge: string;
  days: number;
  daily: number | null;
  personal: number | null;
  revision: number;
};
type Turn = {
  id: string;
  question: string;
  answer: string | null;
  reply: string | null;
  sent: boolean;
  shared: boolean;
  created_at: Date;
};
const limit = z.union([
  z.literal("").transform(() => null),
  z
    .string()
    .regex(/^\d{1,7}$/)
    .transform(Number)
    .pipe(z.number().max(1000000)),
]);
const settings = z.object({
  knowledge: z.string().trim().max(8000),
  days: z.enum(["1", "7", "30", "90"]),
  daily: limit,
  personal: limit,
  revision: z.string().regex(/^\d+$/),
});
const day = "(now() at time zone 'UTC')::date";

async function policy(db: PoolClient, lock = false) {
  await db.query("insert into module_chat_policy(id) values(1) on conflict do nothing");
  return (await db.query<Policy>("select * from module_chat_policy where id=1" + (lock ? " for update" : "")))
    .rows[0];
}

async function prune(db: PoolClient, days: number) {
  await db.query("delete from module_chat_turns where created_at <= now()-$1::int*interval '1 day'", [days]);
  await db.query("delete from module_chat_usage where day < " + day);
}

export async function savePolicy(actor: ModuleActor, form: FormData) {
  const parsed = settings.safeParse(Object.fromEntries(form));
  if (!parsed.success) return false;
  return inProjectTransaction(async (db) => {
    if (!(await lockAdmin(db, actor))) return false;
    const { knowledge, days, daily, personal, revision } = parsed.data;
    const changed = await db.query(
      "update module_chat_policy set knowledge=$1,days=$2,daily=$3,personal=$4,revision=revision+1 where id=1 and revision=$5",
      [knowledge, days, daily, personal, revision],
    );
    if (!changed.rowCount) return false;
    await prune(db, Number(days));
    return true;
  });
}

// Take the policy lock before the turn/run lock for all paid dispatches. A failed
// claim rolls back usage in this transaction. A lost provider reply still counts.
export async function reserveCall(
  db: PoolClient,
  actor: string,
  attempt: string,
  claim: () => Promise<boolean>,
) {
  const caps = await policy(db, true);
  await prune(db, caps.days);
  const counts = (
    await db.query<{ total: number; mine: number }>(
      `select count(*)::int as total,
    count(*) filter(where actor=$1)::int as mine from module_chat_usage where day=${day}`,
      [actor],
    )
  ).rows[0];
  if (
    (caps.daily !== null && counts.total >= caps.daily) ||
    (caps.personal !== null && counts.mine >= caps.personal)
  )
    return { claimed: false, limited: true };
  if (!(await claim())) return { claimed: false };
  await db.query("insert into module_chat_usage(attempt,actor,day) values($1,$2," + day + ")", [
    attempt,
    actor,
  ]);
  return { claimed: true };
}
export async function refundRefusal(db: PoolClient, actor: string, attempt: string) {
  await db.query("delete from module_chat_usage where actor=$1 and attempt=$2", [actor, attempt]);
}

async function team(db: PoolClient, actor: ModuleActor) {
  if (actor.role === "admin") return lockAdmin(db, actor);
  return (
    actor.role === "staff" &&
    Boolean(
      (
        await db.query("select 1 from module_team where max_user_id=$1 and role='staff' for share", [
          actor.id,
        ])
      ).rowCount,
    )
  );
}

export async function chatPage(actor: ModuleActor, answered: boolean, page: number, historyPage = 0) {
  return inProjectTransaction(async (db) => {
    const config = await policy(db);
    await prune(db, config.days);
    const allowed = await team(db, actor);
    const inbox = allowed
      ? (
          await db.query<Pick<Turn, "id" | "question" | "reply"> & { forwarded: Date }>(
            `
      select id,question,reply,forwarded from module_chat_turns where forwarded is not null
      and (reply is not null)=$1 order by forwarded desc,id limit 21 offset $2`,
            [answered, page * 20],
          )
        ).rows
      : [];
    const turns = (
      await db.query<Turn>(
        `select id,question,answer,reply,created_at,
      attempt is not null as sent,forwarded is not null as shared from module_chat_turns
      where actor=$1 order by created_at desc,id limit 13 offset $2`,
        [actor.id, historyPage * 12],
      )
    ).rows.reverse();
    const admin =
      allowed && actor.role === "admin"
        ? {
            config,
            used: (
              await db.query<{ n: number }>("select count(*)::int n from module_chat_usage where day=" + day)
            ).rows[0].n,
          }
        : null;
    return { turns: turns.slice(-12), older: turns.length > 12, inbox, allowed, admin, days: config.days };
  });
}

export async function createQuestion(actor: ModuleActor, text: string, forward: boolean) {
  const question = z.string().trim().min(1).max(4000).safeParse(text);
  if (!question.success || actor.id === "preview") return null;
  return inProjectTransaction(async (db) => {
    const config = await policy(db, true);
    await prune(db, config.days);
    const previous = forward
      ? []
      : (
          await db.query<{ question: string; answer: string }>(
            `
      select question,answer from module_chat_turns where actor=$1 and answer is not null
      order by created_at desc,id limit 4`,
            [actor.id],
          )
        ).rows;
    const history = previous.reverse().flatMap((row) => [
      { role: "user", content: row.question },
      { role: "assistant", content: Array.from(row.answer).slice(0, 4000).join("").trim() },
    ]);
    const id = randomUUID();
    await db.query(
      `insert into module_chat_turns(id,actor,question,knowledge,history,forwarded)
      values($1,$2,$3,$4,$5,case when $6 then now() end)`,
      [id, actor.id, question.data, forward ? "" : config.knowledge, JSON.stringify(history), forward],
    );
    return id;
  });
}

export async function contact(actor: ModuleActor, form: FormData) {
  const op = form.get("op");
  return inProjectTransaction(async (db) => {
    const current = await policy(db, true);
    await prune(db, current.days);
    if (op === "clear" && form.get("confirm") === "yes") {
      await db.query("delete from module_chat_turns where actor=$1", [actor.id]);
      return true;
    }
    const turn = z.string().uuid().safeParse(form.get("id"));
    if (!turn.success) return false;
    if (op === "forward")
      return Boolean(
        (
          await db.query(
            `update module_chat_turns set forwarded=now()
      where id=$1 and actor=$2 and forwarded is null`,
            [turn.data, actor.id],
          )
        ).rowCount,
      );
    const reply = z.string().trim().min(1).max(4000).safeParse(form.get("reply"));
    if (op !== "answer" || !reply.success || !(await team(db, actor))) return false;
    return Boolean(
      (
        await db.query(
          `update module_chat_turns set reply=$2,replied_by=$3
      where id=$1 and forwarded is not null and reply is null`,
          [turn.data, reply.data, actor.id],
        )
      ).rowCount,
    );
  });
}

export async function readTurn(actor: string, id: string) {
  const row = (
    await pool.query<{
      answer: string | null;
      model: string | null;
      question: string;
      knowledge: string;
      history: unknown;
    }>(
      `
    select question,module_chat_turns.knowledge,history,answer,model from module_chat_turns cross join module_chat_policy p
    where module_chat_turns.id=$1 and actor=$2 and (forwarded is null or attempt is not null)
    and created_at > now()-p.days*interval '1 day'`,
      [id, actor],
    )
  ).rows[0];
  if (!row) return { status: "missing" };
  if (row.answer) return { status: "ready", answer: row.answer, model: row.model };
  return { status: "pending", message: row.question, knowledge: row.knowledge, history: row.history };
}

export async function claimTurn(actor: string, id: string, attempt: string) {
  return inProjectTransaction((db) =>
    reserveCall(db, actor, attempt, async () =>
      Boolean(
        (
          await db.query(
            `
    update module_chat_turns set attempt=$3 where id=$1 and actor=$2 and attempt is null and forwarded is null`,
            [id, actor, attempt],
          )
        ).rowCount,
      ),
    ),
  );
}

export async function refuseTurn(actor: string, id: string, attempt: string) {
  return inProjectTransaction(async (db) => {
    const changed = await db.query(
      "update module_chat_turns set attempt=null where id=$1 and actor=$2 and attempt=$3 and answer is null",
      [id, actor, attempt],
    );
    if (!changed.rowCount) return { released: false };
    await refundRefusal(db, actor, attempt);
    return { released: true };
  });
}

export async function finishTurn(actor: string, id: string, answer: string, model: string) {
  await pool.query(
    `update module_chat_turns set answer=$3,model=$4,knowledge='',history='[]'
    where id=$1 and actor=$2 and attempt is not null and answer is null`,
    [id, actor, answer, model],
  );
  return readTurn(actor, id);
}
