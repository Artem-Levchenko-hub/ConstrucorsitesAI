import { createHash } from "node:crypto";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { lockAdmin, staffCanWrite } from "@/lib/modular/access";
import { inProjectTransaction } from "@/lib/modular/transaction";
import installed from "@/lib/modular/composition.json";
import * as targets from "./targets";

type Item = { kind: "order"; id: string; name: string; price: number; quantity: number };
type Visit = {
  kind: "booking";
  id: string;
  name: string;
  price: number;
  start: string;
  end: string;
  zone: string;
  seats: number | null;
  host: string | null;
};
export type Target = (Item | Visit) & { result?: string };
type Slot = {
  slot_id: string;
  service: string;
  price_minor: number | null;
  starts_at: Date;
  ends_at: Date;
  time_zone: string;
  seats: number | null;
  specialist: string | null;
};
type Order = (
  client: PoolClient,
  actor: ModuleActor,
  request: string,
  item: Item,
  selected: unknown,
) => Promise<{ id: string } | null>;
type Reserve = (
  client: PoolClient,
  customer: string,
  slot: string,
  guests: number | null,
) => Promise<boolean>;
type Schedule = (
  manage: boolean,
) => Promise<{ scheduled: boolean; windows: { id: string; starts_at: Date; ends_at: Date }[] }>;
type Slots = (
  actor: ModuleActor,
  filter: "available",
  service: string,
  options: { focus?: string; offset?: number },
) => Promise<Slot[]>;
function adapters(): {
  order: Order | null;
  book: Reserve | null;
  schedule: Schedule | null;
  slots: Slots | null;
} {
  return {
    order: targets.orderFromRequest,
    book: targets.book,
    schedule: targets.pickupSchedule,
    slots: targets.listBookingSlots,
  };
}
export function pickup() {
  return adapters().schedule?.(false);
}
export function token(target: Target) {
  return createHash("sha256").update(JSON.stringify(target)).digest("hex");
}
function visit(row: Slot): Visit {
  return {
    kind: "booking",
    id: row.slot_id,
    name: row.service,
    price: row.price_minor ?? 0,
    start: row.starts_at.toISOString(),
    end: row.ends_at.toISOString(),
    zone: row.time_zone,
    seats: row.seats,
    host: row.specialist,
  };
}
export async function offers(actor: ModuleActor, page: number) {
  const { order, slots } = adapters();
  const offset = page * 60;
  const items = order
    ? (
        await pool.query<Item>(
          `select 'order' as kind,item.id,item.name,item.price_minor as price,1 as quantity
    from module_catalog_items item where (${targets.sellingSql}) and item.in_stock>0 order by item.name,item.id limit 61 offset $1`,
          [offset],
        )
      ).rows
    : [];
  const visits = slots ? (await slots(actor, "available", "", { offset })).map(visit) : [];
  return {
    items: items.slice(0, 60),
    visits: visits.slice(0, 60),
    more: items.length > 60 || visits.length > 60,
  };
}
type Event = {
  author: string;
  version: number;
  action: string;
  assignee: string | null;
  assigned_grant: string | null;
  person: string | null;
  deadline: Date | null;
  note: string;
  reason: string;
  target: Target | null;
  created_at: Date;
  late: boolean;
};
const eventQuery = `select e.author,e.version,e.action,t.max_user_id as assignee,e.assigned_grant::text,
  case when e.assignee='preview' then 'Владелец' when t.max_user_id is not null then coalesce(p.display_name,'Участник '||right(t.max_user_id,4)) end as person,
  e.assignee='preview' as preview,e.deadline,e.deadline<now() as late,e.note,e.reason,e.target,e.created_at
  from module_request_events e left join module_team t on t.max_user_id=e.assignee and t.granted_at=e.assigned_grant
  left join module_team_profiles p on p.max_user_id=t.max_user_id
  where e.submission_id=$1 order by e.version desc`;
async function events(db: Pick<PoolClient, "query">, id: string, limit: number) {
  const rows = (await db.query<Event & { preview: boolean }>(eventQuery + " limit $2", [id, limit])).rows;
  return rows.map((row) => ({ ...row, assignee: row.preview ? "preview" : row.assignee }));
}
export async function customerUpdate(actor: ModuleActor, id: string) {
  if (
    actor.role !== "customer" ||
    !(await pool.query("select 1 from module_form_submissions where id=$1 and owner_id=$2", [id, actor.id]))
      .rowCount
  )
    return null;
  const event = (await events(pool, id, 1))[0];
  return event && { version: event.version, reason: event.reason, target: event.target };
}
export async function teamDetail(actor: ModuleActor, id: string) {
  if (actor.role === "customer") return [];
  return events(pool, id, 100);
}
export async function people(actor: ModuleActor) {
  if (actor.role !== "admin") return [];
  return (
    await pool.query<{
      id: string;
      name: string;
    }>(`select t.max_user_id id,coalesce(p.display_name,'Участник')||' · '||t.max_user_id as name
    from module_team t left join module_team_profiles p using(max_user_id)
    where role='admin' or not exists(select 1 from module_staff_limits l where l.max_user_id=t.max_user_id and area='requests')
    order by name`)
  ).rows;
}

async function offeredSlot(client: PoolClient, id: string, lock: boolean) {
  const result = await client.query<Slot>(
    `select s.id as slot_id,s.service,s.price_minor,s.starts_at,s.ends_at,s.time_zone,c.seats,case when p.max_user_id is not null then concat_ws(' · ',p.display_name,nullif(p.position_name,'')) end as specialist
      from module_booking_slots s left join module_booking_capacity c on c.slot_id=s.id
      left join module_team_profiles p on p.max_user_id=s.staff_id where s.id=$1 and s.starts_at>now() ${lock ? "for update of s" : ""}`,
    [id],
  );
  return result.rows[0];
}

async function propose(client: PoolClient, actor: ModuleActor, data: FormData): Promise<Target | null> {
  const id = z.string().uuid().safeParse(data.get("item"));
  if (!id.success) return null;
  const { order, slots } = adapters();
  if (data.get("kind") === "booking" && slots) {
    // Avoid a second pool checkout while holding the request lock.
    const row = await offeredSlot(client, id.data, false);
    if (!row) return null;
    const target = visit(row);
    return token(target) === data.get("token") ? target : null;
  }
  const qty = z.coerce.number().int().min(1).max(99).safeParse(data.get("quantity"));
  if (data.get("kind") !== "order" || !order || !qty.success) return null;
  const row = (
    await client.query<{ id: string; name: string; price: number }>(
      `select id,name,price_minor as price from module_catalog_items item
    where item.id=$1 and (${targets.sellingSql}) and item.in_stock >= $2`,
      [id.data, qty.data],
    )
  ).rows[0];
  if (!row) return null;
  const choice: Item = { kind: "order", ...row, quantity: 1 };
  return token(choice) === data.get("token") ? { ...choice, quantity: qty.data } : null;
}

async function convert(client: PoolClient, actor: ModuleActor, id: string, target: Target, data: FormData) {
  const { order, book } = adapters();
  if (target.kind === "order") return (await order?.(client, actor, id, target, data.get("window")))?.id;
  if (!book) return;
  const guests = target.seats === null ? null : Number(data.get("guests"));
  if (guests !== null && (!Number.isInteger(guests) || guests < 1 || guests > (target.seats ?? 0))) return;
  const row = await offeredSlot(client, target.id, true);
  if (
    !row ||
    token(visit(row)) !== tokenNormalized(target) ||
    !(await book(client, actor.id, target.id, guests))
  )
    return;
  return (
    await client.query<{ id: string }>(
      "select id from module_bookings where slot_id=$1 and customer_id=$2 and status='booked'",
      [target.id, actor.id],
    )
  ).rows[0].id;
}

// JSONB does not preserve key order.
function tokenNormalized(t: Visit) {
  return token({
    kind: t.kind,
    id: t.id,
    name: t.name,
    price: t.price,
    start: t.start,
    end: t.end,
    zone: t.zone,
    seats: t.seats,
    host: t.host,
  });
}

export async function updateRequest(
  actor: ModuleActor,
  id: string,
  version: number,
  action: string,
  data: FormData,
) {
  if (!installed.install_order.includes("requests") || !z.string().uuid().safeParse(id).success)
    return "changed";
  const customer = actor.role === "customer";
  if (customer !== ["decline", "convert"].includes(action)) return "changed";
  return inProjectTransaction(async (client) => {
    if (actor.role === "admin" && !(await lockAdmin(client, actor))) return "changed";
    if (!(await staffCanWrite(client, actor, "requests"))) return "changed";
    const row = (
      await client.query<{ status: string }>(
        `select r.status from module_form_requests r
      join module_form_submissions s on s.id=r.submission_id where r.submission_id=$1 and ($2<>'customer' or s.owner_id=$3) for update of r`,
        [id, actor.role, actor.id],
      )
    ).rows[0];
    const last = (await events(client, id, 1))[0];
    if (!row || !["new", "in_progress"].includes(row.status) || (last?.version ?? 0) !== version)
      return "changed";
    if (actor.role === "staff" && last?.assignee && last.assignee !== actor.id) return "changed";
    let status = row.status,
      assignee = last?.assignee ?? null,
      grant = last?.assigned_grant ?? null,
      deadline = last?.deadline ?? null;
    let target: Target | null = last?.target ?? null,
      note = "",
      reason = "";
    if (customer) {
      if (!target || target.result || status !== "in_progress") return "changed";
      if (action === "decline") target = null;
      else {
        const result = await convert(client, actor, id, target, data);
        if (!result) return "unavailable";
        target = { ...target, result };
        status = "completed";
      }
    } else if (action === "cancelled") {
      reason = String(data.get("reason") ?? "").trim();
      if (!reason || reason.length > 300) return "changed";
      status = "cancelled";
      target = null;
    } else if (action === "take" || action === "assign") {
      if (action === "assign" && actor.role !== "admin") return "changed";
      assignee = action === "take" ? actor.id : String(data.get("assignee") ?? "");
      if (assignee === "preview" && actor.id === "preview") grant = null;
      else {
        const member = (
          await client.query<{ role: "staff" | "admin"; stamp: string }>(
            "select role,granted_at::text stamp from module_team where max_user_id=$1 for share",
            [assignee],
          )
        ).rows[0];
        if (!member || !(await staffCanWrite(client, { id: assignee, role: member.role }, "requests")))
          return "changed";
        grant = member.stamp;
      }
      status = "in_progress";
    } else if (action === "note") {
      note = String(data.get("note") ?? "").trim();
      if (!note || note.length > 800) return "changed";
    } else if (action === "deadline") {
      const raw = data.get("deadline");
      if (raw !== "" && !z.string().datetime().safeParse(raw).success) return "changed";
      deadline = raw ? new Date(String(raw)) : null;
    } else if (action === "completed" && status === "in_progress" && !target) status = "completed";
    else if (action === "propose" && status === "in_progress" && !target) {
      target = await propose(client, actor, data);
      if (!target) return "unavailable";
    } else if (action === "withdraw" && target) target = null;
    else return "changed";
    await client.query("update module_form_requests set status=$2,updated_at=now() where submission_id=$1", [
      id,
      status,
    ]);
    await client.query(
      `insert into module_request_events
      (submission_id,version,author,action,assignee,assigned_grant,deadline,note,reason,target)
      values ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)`,
      [id, version + 1, actor.id, action, assignee, grant, deadline, note, reason, target],
    );
    return "updated";
  });
}
