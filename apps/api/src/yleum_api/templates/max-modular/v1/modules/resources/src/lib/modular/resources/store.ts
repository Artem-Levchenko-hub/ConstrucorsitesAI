import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";

export const MAX_RESOURCE_QUANTITY = 999;
export const MAX_RESERVATION_DAYS = 365;
export const RESERVATIONS_PAGE_SIZE = 25;

const id = z.string().uuid().transform(value => value.toLowerCase());
const date = z.string().date().refine(value => !value.startsWith("0000-"));
const quantity = z.string().regex(/^[1-9]\d{0,2}$/).transform(Number);
const resourceInput = z.object({
  id,
  name: z.string().trim().min(1).max(120).refine(value => !value.includes("\0")),
  quantity,
  price: money,
  timeZone: z.string().max(80).regex(/^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/),
});

const selection = z.object({ resource: id, start: date, end: date, quantity });
const submission = selection.extend({
  requestId: id,
  totalMinor: z.string().regex(/^\d{1,15}$/).transform(Number),
});

type Selection = z.infer<typeof selection>;

type Resource = {
  id: string;
  name: string;
  quantity: number;
  unit_price_minor: number;
  time_zone: string;
  today: string;
};

export type ResourceReservation = {
  id: string;
  resource_id: string;
  resource_name: string;
  customer_id: string;
  starts_on: string;
  ends_on: string;
  quantity: number;
  unit_price_minor: number;
  time_zone: string;
  status: "booked" | "cancelled";
  can_cancel: boolean;
};

export type ResourceQuote = {
  status: "available" | "unavailable";
  days: number;
  remaining: number;
  totalMinor: number;
};

type ReserveResult = { status: "saved"; id: string } | { status: "invalid" | "unavailable" | "changed" };

const localToday = "(statement_timestamp() at time zone time_zone)::date";
const resourceColumns = `id, name, quantity, unit_price_minor, time_zone, to_char(${localToday}, 'YYYY-MM-DD') as today`;
const reservationColumns = `id, resource_id, resource_name, customer_id,
  to_char(starts_on, 'YYYY-MM-DD') as starts_on, to_char(ends_on, 'YYYY-MM-DD') as ends_on,
  quantity, unit_price_minor, time_zone, status, (status = 'booked' and starts_on >= ${localToday}) as can_cancel`;

function daysBetween(start: string, end: string) {
  return (Date.parse(end) - Date.parse(start)) / 86_400_000;
}

export function reservationTotalMinor(reservation: ResourceReservation) {
  return daysBetween(reservation.starts_on, reservation.ends_on) * reservation.quantity * reservation.unit_price_minor;
}

function daysRequested(input: Selection, resource: Resource) {
  const days = daysBetween(input.start, input.end);
  return input.start >= resource.today && days >= 1 && days <= MAX_RESERVATION_DAYS ? days : 0;
}

export async function listResources() {
  return (await pool.query<Resource>(`select ${resourceColumns} from module_resources order by name, id`)).rows;
}

async function findResource(resource: string, client?: PoolClient) {
  const result = await (client ?? pool).query<Resource>(`
    select ${resourceColumns} from module_resources where id = $1 ${client ? "for update" : ""}
  `, [resource]);
  return result.rows[0] ?? null;
}

export async function addResource(actor: ModuleActor, form: FormData): Promise<"added" | "invalid" | "forbidden"> {
  if (actor.role !== "admin") return "forbidden";
  const input = resourceInput.safeParse(Object.fromEntries(form));
  if (!input.success) return "invalid";
  const { id, name, quantity, price, timeZone } = input.data;
  const { rows } = await pool.query<{ valid: boolean }>(
    "select exists (select 1 from pg_timezone_names where name = $1) as valid", [timeZone],
  );
  if (!rows[0].valid) return "invalid";
  await pool.query(`
    insert into module_resources (id, name, quantity, unit_price_minor, time_zone)
    values ($1, $2, $3, $4, $5) on conflict (id) do nothing
  `, [id, name, quantity, price, timeZone]);
  return "added";
}

async function peakReserved(resourceId: string, start: string, end: string, client?: PoolClient) {
  // Net starts/returns on the same day before taking the running peak.
  // Intersecting reservations can occupy different days of the requested stay.
  const { rows } = await (client ?? pool).query<{ occupied: number }>(`
    select coalesce(max(occupancy), 0)::integer as occupied from (
      select sum(sum(event.delta)) over (order by event.day) as occupancy
      from module_resource_reservations as reservation
      cross join lateral (values
        (greatest(reservation.starts_on, $2::date), reservation.quantity),
        (least(reservation.ends_on, $3::date), -reservation.quantity)
      ) as event(day, delta)
      where reservation.resource_id = $1 and reservation.status = 'booked'
        and reservation.starts_on < $3::date and reservation.ends_on > $2::date
      group by event.day
    ) as daily_totals
  `, [resourceId, start, end]);
  return rows[0].occupied;
}

export async function reviseResource(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return "forbidden";
  const parsed = z.object({ id, quantity, price: money, previous: z.string().max(40) }).safeParse(Object.fromEntries(form));
  if (!parsed.success) return "invalid";
  const input = parsed.data;
  return inProjectTransaction(async client => {
    const current = await findResource(input.id, client);
    if (!current || input.previous !== `${current.quantity}:${current.unit_price_minor}`) return "stale";
    if (input.quantity < current.quantity &&
        await peakReserved(input.id, current.today, "infinity", client) > input.quantity) return "occupied";
    await client.query("update module_resources set quantity=$2, unit_price_minor=$3 where id=$1",
      [input.id, input.quantity, input.price]);
    return "updated";
  });
}

async function quote(input: Selection, resource: Resource, days: number, client?: PoolClient): Promise<ResourceQuote> {
  const remaining = Math.max(0, resource.quantity - await peakReserved(resource.id, input.start, input.end, client));
  return {
    status: remaining >= input.quantity ? "available" : "unavailable",
    days, remaining, totalMinor: days * input.quantity * resource.unit_price_minor,
  };
}

export async function quoteResource(raw: unknown): Promise<ResourceQuote | { status: "invalid" }> {
  const input = selection.safeParse(raw);
  if (!input.success) return { status: "invalid" };
  const resource = await findResource(input.data.resource);
  if (!resource) return { status: "invalid" };
  const days = daysRequested(input.data, resource);
  return days ? quote(input.data, resource, days) : { status: "invalid" };
}

export async function reserveResource(actor: ModuleActor, form: FormData): Promise<ReserveResult> {
  const input = submission.safeParse(Object.fromEntries(form));
  if (!input.success) return { status: "invalid" };
  const { resource: resourceId, start, end, quantity, requestId, totalMinor } = input.data;

  return inProjectTransaction(async client => {
    // Take the resource lock before a new statement reads concurrent reservations.
    await client.query("set transaction isolation level read committed");
    const resource = await findResource(resourceId, client);
    if (!resource) return { status: "invalid" };
    const prior = await client.query<ResourceReservation>(`
      select ${reservationColumns} from module_resource_reservations where customer_id = $1 and request_id = $2
    `, [actor.id, requestId]);
    const saved = prior.rows[0];
    if (saved) {
      const same = saved.resource_id === resourceId && saved.starts_on === start && saved.ends_on === end &&
        saved.quantity === quantity && reservationTotalMinor(saved) === totalMinor;
      return same ? { status: "saved", id: saved.id } : { status: "invalid" };
    }

    const days = daysRequested(input.data, resource);
    if (!days) return { status: "invalid" };
    const current = await quote(input.data, resource, days, client);
    if (current.status === "unavailable") return { status: "unavailable" };
    if (current.totalMinor !== totalMinor) return { status: "changed" };
    const result = await client.query<{ id: string }>(`
      insert into module_resource_reservations
        (resource_id, customer_id, request_id, resource_name, starts_on, ends_on, quantity, unit_price_minor, time_zone)
      values ($1, $2, $3, $4, $5, $6, $7, $8, $9)
      on conflict (customer_id, request_id) do nothing returning id
    `, [resourceId, actor.id, requestId, resource.name, start, end, quantity, resource.unit_price_minor, resource.time_zone]);
    return result.rows[0] ? { status: "saved", id: result.rows[0].id } : { status: "invalid" };
  });
}

export async function loadOwnedReservation(actor: ModuleActor, rawId: unknown) {
  const parsed = id.safeParse(rawId);
  if (!parsed.success) return null;
  const { rows } = await pool.query<ResourceReservation>(`
    select ${reservationColumns} from module_resource_reservations where id = $1 and customer_id = $2
  `, [parsed.data, actor.id]);
  return rows[0] ?? null;
}

export async function listResourceReservations(actor: ModuleActor, scope: "mine" | "all", offset = 0) {
  const all = scope === "all";
  if (all && actor.role !== "admin") return [];
  const { rows } = await pool.query<ResourceReservation>(`
    select ${reservationColumns} from module_resource_reservations
    where ($1::boolean or customer_id = $2)
    order by created_at desc, id limit $3 offset $4
  `, [all, actor.id, RESERVATIONS_PAGE_SIZE + 1, offset]);
  return rows;
}

export async function cancelResourceReservation(actor: ModuleActor, rawId: unknown, scope: "mine" | "manage" = "mine"): Promise<"cancelled" | "unavailable"> {
  const parsed = id.safeParse(rawId);
  if (!parsed.success) return "unavailable";
  if (scope === "manage" && actor.role !== "admin") return "unavailable";
  const values = [parsed.data, actor.id, scope === "manage"];
  return inProjectTransaction(async client => {
    const locked = await client.query(`
      select resource.id from module_resources as resource
      join module_resource_reservations as reservation on reservation.resource_id = resource.id
      where reservation.id = $1 and ($3::boolean or reservation.customer_id = $2)
      for update of resource
    `, values);
    if (locked.rowCount !== 1) return "unavailable";
    const updated = await client.query(`
      update module_resource_reservations
      set status = 'cancelled', cancelled_at = coalesce(cancelled_at, statement_timestamp())
      where id = $1 and ($3::boolean or customer_id = $2) and (status = 'cancelled' or starts_on >= ${localToday})
    `, values);
    return updated.rowCount === 1 ? "cancelled" : "unavailable";
  });
}
