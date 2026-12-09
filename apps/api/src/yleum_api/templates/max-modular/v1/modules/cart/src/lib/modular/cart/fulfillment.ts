import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { staffCanWrite, lockAdmin } from "@/lib/modular/access";
import { inProjectTransaction, queueStatus, orderWasCancelled } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";
import { sellingSql } from "../catalog/kind";

export type Proposal = {
  id: string;
  original: string;
  replacement: string;
  original_name: string;
  replacement_name: string;
  original_price: number;
  replacement_price: number;
  quantity: number;
  state: "pending" | "accepted" | "declined" | "withdrawn";
};
export type Fulfillment = {
  revision: number;
  assignee: string | null;
  responsible: string | null;
  due_at: Date | null;
  ends_at: Date | null;
  reason: string;
  overdue: boolean;
  proposal: Proposal | null;
};

// A revoked grant cannot regain the old assignment when the same person rejoins.
const assigneeSql = `case when f.assignee='preview' or t.max_user_id is not null then f.assignee end`;
export const fulfillmentJoin = `
  left join module_order_fulfillment f on f.order_id=visible.id
  left join module_team t on t.max_user_id=f.assignee and t.granted_at=f.assigned_grant
  left join module_team_profiles p on p.max_user_id=t.max_user_id
  left join module_pickup_windows w on w.id=f.window_id
  left join lateral (select id,original,replacement,original_name,replacement_name,
    original_price,replacement_price,quantity,state from module_order_substitutions
    where order_id=visible.id order by (state='pending') desc,created_at desc,id limit 1) proposal on true`;
export const fulfillmentFields = `
  coalesce(f.revision,0) as revision, ${assigneeSql} as assignee,
  coalesce(p.display_name,case when f.assignee='preview' then 'Владелец'
    when t.max_user_id is not null then 'Сотрудник ' || right(t.max_user_id,4) end) as responsible,
  f.due_at, w.ends_at, coalesce(f.reason,'') as reason,
  coalesce(f.due_at < now() and visible.status='submitted',false) as overdue,
  to_jsonb(proposal) as proposal`;

export async function assignmentChoices() {
  return (
    await pool.query<{ id: string; name: string }>(`
    select t.max_user_id as id,coalesce(p.display_name,'Участник') || ' · ' || t.max_user_id as name
    from module_team t left join module_team_profiles p using(max_user_id)
    where t.role='admin' or not exists(select 1 from module_staff_limits l where l.max_user_id=t.max_user_id and l.area='orders')
    order by name
  `)
  ).rows;
}

export async function replacementChoices(order: string, search: string) {
  type Choice = { id: string; name: string; price_minor: number; quantity: number };
  const lines = (
    await pool.query<Choice>(
      `
    select item_id as id,name,price_minor,quantity from module_order_items where order_id=$1 order by name,item_id
  `,
      [order],
    )
  ).rows;
  const items = (
    await pool.query<Choice>(
      `
    select item.id,item.name,item.price_minor,item.in_stock as quantity from module_catalog_items item
    where (${sellingSql}) and item.in_stock > 0 and strpos(lower(item.name),lower($2)) > 0
      and not exists(select 1 from module_order_items l where l.order_id=$1 and l.item_id=item.id)
    order by item.name,item.id limit 61
  `,
      [order, search],
    )
  ).rows;
  return { lines, items: items.slice(0, 60), more: items.length > 60 };
}

async function paymentBlock(client: PoolClient, order: string) {
  if (
    composition.install_order.includes("payments") &&
    (await client.query("select 1 from module_payments where kind='order' and subject_id=$1", [order]))
      .rowCount
  )
    return "payment-recorded";
  if (
    composition.composition.integrations.some((id) => id === "yookassa") &&
    (
      await client.query(
        "select 1 from module_online_payments where kind='order' and subject_id=$1 and state <> 'canceled'",
        [order],
      )
    ).rowCount
  )
    return "online-pending";
  return null;
}

type Product = { id: string; name: string; price_minor: number; in_stock: number; selling: boolean };
async function replacementPair(client: PoolClient, order: string, original: string, replacement: string) {
  if (original === replacement) return null;
  // Read sale pauses after both stock locks, as in checkout.
  await client.query("select id from module_catalog_items where id in ($1,$2) order by id for update", [
    original,
    replacement,
  ]);
  const rows = (
    await client.query<Product>(
      `
    select item.id,item.name,item.price_minor,item.in_stock,(${sellingSql}) as selling
    from module_catalog_items item where item.id in ($1,$2)
  `,
      [original, replacement],
    )
  ).rows;
  const old = rows.find((row) => row.id === original);
  const next = rows.find((row) => row.id === replacement);
  const lines = (
    await client.query<{ item_id: string; quantity: number; name: string; price_minor: number }>(
      `
    select item_id,quantity,name,price_minor from module_order_items where order_id=$1 and item_id in ($2,$3)
  `,
      [order, original, replacement],
    )
  ).rows;
  const line = lines[0];
  if (
    !old ||
    !next?.selling ||
    lines.length !== 1 ||
    line.item_id !== original ||
    next.in_stock < line.quantity ||
    old.in_stock + line.quantity > 1_000_000
  )
    return null;
  return { line, next };
}

async function propose(client: PoolClient, actor: ModuleActor, order: string, form: FormData) {
  const ids = z
    .object({ original: z.string().uuid(), replacement: z.string().uuid() })
    .safeParse(Object.fromEntries(form));
  if (!ids.success) return "unavailable";
  const pair = await replacementPair(client, order, ids.data.original, ids.data.replacement);
  if (!pair) return "replacement-unavailable";
  const { line, next } = pair;
  await client.query(
    `insert into module_order_substitutions
    (order_id,original,replacement,original_name,replacement_name,original_price,replacement_price,quantity,proposed_by,created_at)
    values ($1,$2,$3,$4,$5,$6,$7,$8,$9,clock_timestamp())`,
    [
      order,
      line.item_id,
      next.id,
      line.name,
      next.name,
      line.price_minor,
      next.price_minor,
      line.quantity,
      actor.id,
    ],
  );
  return "proposed";
}

async function decide(
  client: PoolClient,
  order: string,
  offer: Proposal,
  action: "accept" | "decline" | "withdraw",
) {
  if (action === "accept") {
    const pair = await replacementPair(client, order, offer.original, offer.replacement);
    if (
      !pair ||
      pair.line.quantity !== offer.quantity ||
      pair.line.name !== offer.original_name ||
      pair.line.price_minor !== offer.original_price ||
      pair.next.name !== offer.replacement_name ||
      pair.next.price_minor !== offer.replacement_price
    )
      return "replacement-unavailable";
    await client.query(
      `update module_catalog_items set revision=revision+1,
      in_stock=in_stock + case when id=$1 then $3::int else -$3::int end where id in ($1,$2)`,
      [offer.original, offer.replacement, offer.quantity],
    );
    await client.query(
      `update module_order_items set item_id=$3,name=$4,price_minor=$5 where order_id=$1 and item_id=$2`,
      [order, offer.original, offer.replacement, offer.replacement_name, offer.replacement_price],
    );
    await client.query(
      `update module_orders set total_minor=(select sum(quantity::bigint*price_minor)
      from module_order_items where order_id=$1) where id=$1`,
      [order],
    );
  }
  const state = { accept: "accepted", decline: "declined", withdraw: "withdrawn" }[action];
  await client.query("update module_order_substitutions set state=$2,decided_at=now() where id=$1", [
    offer.id,
    state,
  ]);
  return state;
}

async function assign(client: PoolClient, order: string, user: string) {
  const grant =
    user && user !== "preview"
      ? (
          await client.query<{ stamp: string; role: "staff" | "admin" }>(
            "select granted_at::text as stamp,role from module_team where max_user_id=$1 for share",
            [user],
          )
        ).rows[0]
      : null;
  if (
    user &&
    user !== "preview" &&
    (!grant || !(await staffCanWrite(client, { id: user, role: grant.role }, "orders")))
  )
    return "unavailable";
  await client.query("update module_order_fulfillment set assignee=$2,assigned_grant=$3 where order_id=$1", [
    order,
    user || null,
    grant?.stamp ?? null,
  ]);
  return user ? "assigned" : "released";
}

async function cancelAndRestock(client: PoolClient, order: string, actor: ModuleActor, reason: string) {
  const lines = await client.query<{ in_stock: number; quantity: number }>(
    `
    select item.in_stock, line.quantity from module_order_items as line
    join module_catalog_items as item on item.id = line.item_id
    where line.order_id = $1 order by item.id for update of item
  `,
    [order],
  );
  if (lines.rows.some((line) => line.in_stock + line.quantity > 1_000_000)) return "stock-limit";
  await queueStatus(client, composition.install_order, order, "order_cancelled");
  await client.query("insert into module_order_cancellations (order_id,cancelled_by) values ($1,$2)", [
    order,
    actor.id,
  ]);
  await client.query("update module_order_fulfillment set reason=$2 where order_id=$1", [order, reason]);
  await client.query(
    "update module_order_substitutions set state='withdrawn',decided_at=now() where order_id=$1 and state='pending'",
    [order],
  );
  await client.query(
    `
    update module_catalog_items as item set in_stock = item.in_stock + line.quantity, revision = item.revision + 1
    from module_order_items as line where line.order_id = $1 and item.id = line.item_id
  `,
    [order],
  );
  return "cancelled";
}

const changes = z.object({
  order: z.string().uuid(),
  revision: z.string().regex(/^\d{1,9}$/),
  status: z.enum(["submitted", "ready"]),
  intent: z.enum([
    "claim",
    "release",
    "assign",
    "propose",
    "withdraw",
    "accept",
    "decline",
    "advance",
    "cancel",
  ]),
});
const succeeded = new Set([
  "assigned",
  "released",
  "proposed",
  "withdrawn",
  "accepted",
  "declined",
  "updated",
  "cancelled",
]);

export async function changeOrder(actor: ModuleActor, form: FormData) {
  const parsed = changes.safeParse(Object.fromEntries(form));
  if (!parsed.success) return "unavailable";
  const { order, status, intent } = parsed.data;
  const customer = actor.role === "customer";
  if (customer && (status !== "submitted" || !["cancel", "accept", "decline"].includes(intent)))
    return "unavailable";
  return inProjectTransaction(async (client) => {
    if (actor.role === "admin" && !(await lockAdmin(client, actor))) return "unavailable";
    if (!(await staffCanWrite(client, actor, "orders"))) return "read-only";
    const locked = await client.query<{ status: string; total_minor: string }>(
      `
      select status,total_minor::text from module_orders where id=$1 and ($2 <> 'customer' or customer_id=$3) for update
    `,
      [order, actor.role, actor.id],
    );
    const current = locked.rows[0];
    if (!current || current.status !== status || (await orderWasCancelled(client, order)))
      return "unavailable";
    await client.query("insert into module_order_fulfillment(order_id) values ($1) on conflict do nothing", [
      order,
    ]);
    const work = (
      await client.query<{ revision: number; assignee: string | null }>(
        `
      select f.revision,${assigneeSql} as assignee from module_order_fulfillment f
      left join module_team t on t.max_user_id=f.assignee and t.granted_at=f.assigned_grant where f.order_id=$1
    `,
        [order],
      )
    ).rows[0];
    if (actor.role === "staff" && work.assignee && work.assignee !== actor.id) return "taken";
    if (work.revision !== Number(parsed.data.revision)) return "stale";
    const apply = async (): Promise<string> => {
      if (intent === "claim") return work.assignee ? "taken" : assign(client, order, actor.id);
      if (intent === "release") return assign(client, order, "");
      if (intent === "assign") {
        const user = form.get("assignee");
        if (actor.role !== "admin" || typeof user !== "string" || !/^[1-9]\d{0,19}$/.test(user))
          return "unavailable";
        return assign(client, order, user);
      }
      const offer = (
        await client.query<Proposal>(
          "select * from module_order_substitutions where order_id=$1 and state='pending'",
          [order],
        )
      ).rows[0];
      if (intent === "decline" || intent === "accept" || intent === "withdraw") {
        if ((intent !== "withdraw") !== customer || !offer || offer.id !== form.get("proposal"))
          return "unavailable";
        if (intent === "accept") {
          const denied = await paymentBlock(client, order);
          if (denied) return denied;
        }
        return decide(client, order, offer, intent);
      }
      if (intent === "cancel") {
        const reason = z
          .string()
          .trim()
          .max(300)
          .safeParse(form.get("reason") ?? "");
        if (!reason.success || (!customer && !reason.data)) return "reason-required";
        const denied = await paymentBlock(client, order);
        return denied ?? cancelAndRestock(client, order, actor, reason.data);
      }
      if (offer) return "awaiting-choice";
      if (intent === "propose") {
        if (status !== "submitted") return "unavailable";
        const denied = await paymentBlock(client, order);
        return denied ?? propose(client, actor, order, form);
      }
      if (status === "ready") {
        if (form.get("handover") !== order) return "confirm-required";
        if (
          composition.install_order.includes("payments") &&
          Number(current.total_minor) > 0 &&
          !(await client.query("select 1 from module_payments where kind='order' and subject_id=$1", [order]))
            .rowCount
        ) {
          return "payment-required";
        }
      }
      if (!work.assignee && (await assign(client, order, actor.id)) !== "assigned") return "unavailable";
      await queueStatus(
        client,
        composition.install_order,
        order,
        status === "submitted" ? "ready" : "collected",
      );
      await client.query("update module_orders set status=$1 where id=$2", [
        status === "submitted" ? "ready" : "collected",
        order,
      ]);
      return "updated";
    };
    const result = await apply();
    if (succeeded.has(result))
      await client.query("update module_order_fulfillment set revision=revision+1 where order_id=$1", [
        order,
      ]);
    return result;
  });
}
