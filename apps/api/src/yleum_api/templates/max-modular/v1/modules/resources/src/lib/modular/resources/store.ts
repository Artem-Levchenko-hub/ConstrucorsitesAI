import { newBusinessAction } from "@/lib/modular/business-trial";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { lockAdmin, staffCanWrite } from "@/lib/modular/access";
import { money } from "@/lib/modular/money";
import { inProjectTransaction } from "@/lib/modular/transaction";

export const MAX_RESOURCE_QUANTITY = 999;
export const MAX_RESERVATION_DAYS = 365;
export const RESERVATIONS_PAGE_SIZE = 25;

const id = z.string().uuid().transform(value => value.toLowerCase());
const date = z.string().date().refine(value => !value.startsWith("0000-") && value < "9998-01-01");
const quantity = z.string().regex(/^[1-9]\d{0,2}$/).transform(Number);
const amount = z.string().regex(/^\d{1,15}$/).transform(Number);
const terms = {
  deposit: money.optional().transform(value => value ?? 0),
  prep: z.string().regex(/^\d{1,3}$/).transform(Number).pipe(z.number().max(365)).optional().transform(value => value ?? 0),
};
const resourceInput = z.object({
  id,
  name: z.string().trim().min(1).max(120).refine(value => !value.includes("\0")),
  quantity,
  price: money, ...terms,
  timeZone: z.string().max(80).regex(/^[A-Za-z0-9_+-]+(?:\/[A-Za-z0-9_+-]+)*$/),
});

const selection = z.object({ resource: id, start: date, end: date, quantity });
const submission = selection.extend({
  requestId: id,
  totalMinor: amount, depositMinor: amount.optional(),
});

type Selection = z.infer<typeof selection>;

type Resource = {
  id: string;
  name: string;
  quantity: number;
  unit_price_minor: number;
  time_zone: string;
  today: string; deposit_minor: number; prep_days: number;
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
  today: string;
  original_end: string;
  deposit_minor: number;
  prep_days: number;
  issued_at: Date | null;
  issue_note: string | null;
  units: number[];
  returned_at: Date | null;
  damage: string | null;
  restored_at: Date | null;
  refunded_minor: number | null;
  settlement_note: string | null;
  extensions: { previous: string; end: string; extra: number }[];
};

export type ResourceQuote = {
  status: "available" | "unavailable";
  days: number;
  remaining: number;
  depositMinor: number;
  totalMinor: number;
};

type ReserveResult = { status: "saved"; id: string } | { status: "invalid" | "unavailable" | "changed" };

const localToday = "(statement_timestamp() at time zone time_zone)::date";
const resourceColumns = `coalesce((select deposit_minor from module_resource_terms where resource_id = module_resources.id),0) as deposit_minor,
  coalesce((select prep_days from module_resource_terms where resource_id = module_resources.id),0) as prep_days,
  id, name, quantity, unit_price_minor, time_zone, to_char(${localToday}, 'YYYY-MM-DD') as today`;
const reservationColumns = `id, resource_id, resource_name, customer_id,
  to_char(starts_on, 'YYYY-MM-DD') as starts_on, to_char(ends_on, 'YYYY-MM-DD') as ends_on,
  quantity, unit_price_minor, time_zone, status, to_char(${localToday},'YYYY-MM-DD') as today,
  (status = 'booked' and issued_at is null and starts_on >= ${localToday}) as can_cancel,
  coalesce(deposit_minor,0)::float8 as deposit_minor, coalesce(prep_days,0) as prep_days,
  issued_at, issue_note, coalesce(units,'[]'::jsonb) as units, returned_at, damage, restored_at, refunded_minor::float8 as refunded_minor, settlement_note,
  coalesce((select json_agg(json_build_object('previous',previous_end,'end',new_end,'extra',extra_minor)
    order by previous_end) from module_resource_extensions e where e.reservation_id = module_resource_reservations.id),'[]') as extensions,
  to_char(coalesce((select min(previous_end) from module_resource_extensions e
    where e.reservation_id = module_resource_reservations.id), ends_on),'YYYY-MM-DD') as original_end`;
const reservations = `module_resource_reservations left join module_resource_handover h
  on h.reservation_id = module_resource_reservations.id`;

export function afterDays(day: string, count: number) {
  return new Date(Date.parse(day) + count * 86_400_000).toISOString().slice(0,10);
}

export function termsVersion(resource: Resource) {
  return [resource.quantity, resource.unit_price_minor, resource.deposit_minor, resource.prep_days].join(":");
}

async function saveTerms(db: PoolClient, resource: string, deposit: number, prep: number) {
  await db.query(`insert into module_resource_terms(resource_id,deposit_minor,prep_days) values ($1,$2,$3)
    on conflict(resource_id) do update set deposit_minor=excluded.deposit_minor, prep_days=excluded.prep_days`,
    [resource,deposit,prep]);
}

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
  // Read terms after acquiring the lock, including changes committed while waiting.
  if (client) await client.query("select id from module_resources where id=$1 for update", [resource]);
  const result = await (client ?? pool).query<Resource>(`
    select ${resourceColumns} from module_resources where id = $1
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
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "forbidden";
    const saved = await client.query(`
      insert into module_resources (id, name, quantity, unit_price_minor, time_zone)
      values ($1, $2, $3, $4, $5) on conflict (id) do nothing
    `, [id, name, quantity, price, timeZone]);
    if (saved.rowCount) await saveTerms(client,id,input.data.deposit,input.data.prep);
    return "added";
  });
}

// Old reservations have no handover record. Keep their original return date and zero deposit.
// Late equipment and damage stay unavailable until staff confirm return or repair.
const occupancy = `select id, quantity, units, starts_on, ends_on, issued_at, returned_on, damage, restored_at,
  case when damage is not null and restored_at is null then 'infinity'::date
       when returned_on is not null then returned_on + prep_days
       when issued_at is not null and ends_on <= ${localToday} then 'infinity'::date
       else ends_on + coalesce(prep_days,0) end as free_on
  from ${reservations} where resource_id = $1 and status = 'booked'`;

async function peakReserved(resourceId: string, start: string, end: string, client?: PoolClient, exclude?: string) {
  const { rows } = await (client ?? pool).query<{ occupied: number }>(`
    select coalesce(max(occupancy), 0)::integer as occupied from (
      select sum(sum(event.delta)) over (order by event.day) as occupancy
      from (${occupancy}) r
      cross join lateral (values
        (greatest(starts_on, $2::date), quantity),
        (least(free_on, $3::date), -quantity)
      ) as event(day, delta)
      where starts_on < $3::date and free_on > $2::date and id is distinct from $4::uuid
      group by event.day
    ) as daily_totals
  `, [resourceId, start, end, exclude ?? null]);
  return rows[0].occupied;
}

async function assigned(db: DB, resource: string, today: string) {
  const { rows } = await db.query<{ unit: number }>(`
    select jsonb_array_elements_text(units)::integer as unit from (${occupancy}) active where free_on > $2::date
  `, [resource,today]);
  return new Set(rows.map(row => row.unit));
}

export async function availableUnits(resourceId: string) {
  const resource = await findResource(resourceId);
  if (!resource) return [];
  const taken = await assigned(pool,resourceId,resource.today);
  return Array.from({length:resource.quantity},(_,i) => i+1).filter(unit => !taken.has(unit));
}

export async function reviseResource(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return "forbidden";
  const parsed = z.object({ id, quantity, price: money, ...terms, previous: z.string().max(40) }).safeParse(Object.fromEntries(form));
  if (!parsed.success) return "invalid";
  const input = parsed.data;
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "forbidden";
    const current = await findResource(input.id, client);
    if (!current) return "stale";
    const version = input.previous.split(":").length === 2 ? input.previous + ":0:0" : input.previous;
    if (version !== termsVersion(current)) return "stale";
    if (input.quantity < current.quantity &&
        await peakReserved(input.id, current.today, "infinity", client) > input.quantity) return "occupied";
    if (input.quantity < current.quantity) {
      const assignedUnits = await assigned(client,current.id,current.today);
      if (Array.from(assignedUnits).some(unit => unit > input.quantity)) return "assigned";
    }
    await client.query("update module_resources set quantity=$2, unit_price_minor=$3 where id=$1",
      [input.id, input.quantity, input.price]);
    await saveTerms(client,input.id,input.deposit,input.prep);
    return "updated";
  });
}

async function quote(input: Selection, resource: Resource, days: number, client?: PoolClient): Promise<ResourceQuote> {
  const remaining = Math.max(0, resource.quantity - await peakReserved(resource.id, input.start, afterDays(input.end,resource.prep_days), client));
  return {
    status: remaining >= input.quantity ? "available" : "unavailable",
    days, remaining, depositMinor: resource.deposit_minor * input.quantity, totalMinor: days * input.quantity * resource.unit_price_minor,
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
      select ${reservationColumns} from ${reservations} where customer_id = $1 and request_id = $2
    `, [actor.id, requestId]);
    const saved = prior.rows[0];
    if (saved) {
      const same = saved.resource_id === resourceId && saved.starts_on === start && saved.original_end === end &&
        saved.quantity === quantity && saved.deposit_minor === (input.data.depositMinor ?? 0) &&
        daysBetween(start,end) * quantity * saved.unit_price_minor === totalMinor;
      return same ? { status: "saved", id: saved.id } : { status: "invalid" };
    }

    const days = daysRequested(input.data, resource);
    if (!days) return { status: "invalid" };
    const current = await quote(input.data, resource, days, client);
    if (current.status === "unavailable") return { status: "unavailable" };
    if (current.totalMinor !== totalMinor || current.depositMinor !== (input.data.depositMinor ?? 0)) return { status: "changed" };
    const result = await client.query<{ id: string }>(`
      insert into module_resource_reservations
        (resource_id, customer_id, request_id, resource_name, starts_on, ends_on, quantity, unit_price_minor, time_zone)
      values ($1, $2, $3, $4, $5, $6, $7, $8, $9)
      on conflict (customer_id, request_id) do nothing returning id
    `, [resourceId, actor.id, requestId, resource.name, start, end, quantity, resource.unit_price_minor, resource.time_zone]);
    if (!result.rows[0]) return { status: "invalid" };
    await client.query("insert into module_resource_handover(reservation_id,deposit_minor,prep_days) values ($1,$2,$3)",
      [result.rows[0].id,current.depositMinor,resource.prep_days]);
    newBusinessAction(client, actor.id, "resources", requestId);
    return { status: "saved", id: result.rows[0].id };
  });
}

export async function loadOwnedReservation(actor: ModuleActor, rawId: unknown) {
  const parsed = id.safeParse(rawId);
  if (!parsed.success) return null;
  const { rows } = await pool.query<ResourceReservation>(`
    select ${reservationColumns} from ${reservations} where id = $1 and customer_id = $2
  `, [parsed.data, actor.id]);
  return rows[0] ?? null;
}

export async function listResourceReservations(actor: ModuleActor, scope: "mine" | "all", offset = 0, focus = "") {
  const all = scope === "all";
  if (all && actor.role === "customer") return [];
  const { rows } = await pool.query<ResourceReservation>(`
    select ${reservationColumns} from ${reservations}
    where ($1::boolean or customer_id = $2) and ($5 = '' or id::text = $5)
    order by case when not $1 or status = 'cancelled' then 4
      when issued_at is not null and returned_at is null and ends_on <= ${localToday} then 0
      when issued_at is null and starts_on <= ${localToday} and ends_on > ${localToday} then 1
      when returned_at is not null and ((damage is not null and restored_at is null)
        or (deposit_minor > 0 and refunded_minor is null)) then 2
      when returned_at is null and ends_on > ${localToday} then 3 else 4 end,
      created_at desc, id limit $3 offset $4
  `, [all, actor.id, RESERVATIONS_PAGE_SIZE + 1, offset, focus]);
  return rows;
}

export async function cancelResourceReservation(actor: ModuleActor, rawId: unknown, scope: "mine" | "manage" = "mine"): Promise<"cancelled" | "unavailable"> {
  const parsed = id.safeParse(rawId);
  if (!parsed.success) return "unavailable";
  if (scope === "manage" && actor.role !== "admin") return "unavailable";
  const values = [parsed.data, actor.id, scope === "manage"];
  return inProjectTransaction(async client => {
    if (scope === "manage" && !await lockAdmin(client,actor)) return "unavailable";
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
        and not exists (select 1 from module_resource_handover h where h.reservation_id=$1 and issued_at is not null)
    `, values);
    return updated.rowCount === 1 ? "cancelled" : "unavailable";
  });
}

type DB = Pick<PoolClient, "query">;

export async function canHandle(db: DB, actor: ModuleActor) {
  if (actor.role === "admin") return lockAdmin(db, actor);
  return actor.role === "staff" && staffCanWrite(db, actor, "resources");
}

export async function canWork(actor: ModuleActor) {
  return canHandle(pool, actor);
}

// Take the same resource lock used by new reservations and price changes.
// A fresh read after the lock observes any simultaneous extension or return.
async function lockedVisit(db: PoolClient, reservation: string) {
  const item = (await db.query<{ resource_id: string }>(
    "select resource_id from module_resource_reservations where id=$1", [reservation])).rows[0];
  if (!item) return null;
  const resource = await findResource(item.resource_id,db);
  const visit = (await db.query<ResourceReservation>(
    `select ${reservationColumns} from ${reservations} where id=$1`, [reservation])).rows[0];
  return resource && visit?.status === "booked" && !visit.returned_at ? { resource, visit } : null;
}

export function extensionPrice(visit: ResourceReservation, end: string) {
  if (!date.safeParse(end).success || visit.returned_at || visit.status !== "booked" ||
      end <= visit.ends_on || end <= visit.today || (visit.ends_on < visit.today && !visit.issued_at) ||
      daysBetween(visit.starts_on,end) > MAX_RESERVATION_DAYS) return null;
  const days = daysBetween(visit.ends_on,end);
  const extra = days * visit.quantity * visit.unit_price_minor;
  return { days, extra, total: reservationTotalMinor(visit) + extra };
}

export async function extendResource(actor: ModuleActor, form: FormData) {
  const parsed = z.object({ reservation: id, previous: date, end: date, extra: amount }).safeParse(Object.fromEntries(form));
  if (!parsed.success) return "invalid";
  const { reservation, previous, end, extra } = parsed.data;
  return inProjectTransaction(async db => {
    const locked = await lockedVisit(db,reservation);
    if (!locked || locked.visit.customer_id !== actor.id) return "stale";
    const { visit, resource } = locked;
    const price = extensionPrice(visit,end);
    if (visit.ends_on !== previous || !price || price.extra !== extra) return "stale";
    const occupied = await peakReserved(resource.id,previous,afterDays(end,visit.prep_days),db,reservation);
    if (occupied + visit.quantity > resource.quantity) return "conflict";
    await db.query("update module_resource_reservations set ends_on=$2 where id=$1", [reservation,end]);
    await db.query(`insert into module_resource_extensions(reservation_id,previous_end,new_end,extra_minor,actor)
      values ($1,$2,$3,$4,$5)`, [reservation,previous,end,extra,actor.id]);
    return "extended";
  });
}

const note = z.string().trim().max(600).refine(text => !text.includes("\0"));
const refund = z.string().regex(/^\d{1,11}(?:[.,]\d{1,2})?$/).transform(value => {
  const [whole,fraction = ""] = value.split(/[.,]/);
  return Number(whole) * 100 + Number(fraction.padEnd(2,"0"));
});

export async function recordHandover(actor: ModuleActor, form: FormData) {
  const parsed = z.object({
    reservation: id, action: z.enum(["issue","return","restore","settle"]),
    units: z.string().max(6000).optional(), note: note.optional(), received: amount.optional(), refunded: refund.optional(),
  }).safeParse(Object.fromEntries(form));
  if (!parsed.success) return "invalid";
  const { reservation, action, note: text, received, refunded } = parsed.data;
  return inProjectTransaction(async db => {
    if (!await canHandle(db,actor)) return "forbidden";
    if (action === "issue") {
      const locked = await lockedVisit(db,reservation);
      if (!locked) return "stale";
      const { visit, resource } = locked;
      if (visit.issued_at || visit.today < visit.starts_on || visit.today >= visit.ends_on) return "stale";
      if (!text || (received ?? 0) !== visit.deposit_minor) return "invalid";
      // Late returns or new damage can reduce physical stock after booking.
      const busy = await peakReserved(resource.id,visit.today,afterDays(visit.today,1),db,reservation);
      if (busy + visit.quantity > resource.quantity) return "conflict";
      const taken = await assigned(db,resource.id,visit.today);
      const raw = parsed.data.units?.trim();
      const units = raw ? raw.split(/[\s,;]+/).map(n => /^[1-9]\d{0,2}$/.test(n) ? Number(n) : 0)
        : Array.from({length:resource.quantity},(_,i) => i+1).filter(unit => !taken.has(unit)).slice(0,visit.quantity);
      if (units.length !== visit.quantity || new Set(units).size !== units.length ||
          units.some(unit => unit < 1 || unit > resource.quantity || taken.has(unit))) return "units";
      await db.query(`insert into module_resource_handover(reservation_id,issued_at,issued_by,issue_note,units)
        values ($1,now(),$2,$3,$4) on conflict(reservation_id) do update
        set issued_at=now(), issued_by=excluded.issued_by, issue_note=excluded.issue_note, units=excluded.units`, [reservation,actor.id,text,JSON.stringify(units)]);
      return "issued";
    }
    const locked = await db.query(`select r.id from module_resources r join module_resource_reservations v on v.resource_id=r.id
      where v.id=$1 and v.status='booked' for update of r`,[reservation]);
    if (!locked.rowCount) return "stale";
    if (action === "return") {
      const saved = await db.query(`update module_resource_handover h
        set returned_at=now(), returned_by=$2, damage=$3,
          returned_on=(statement_timestamp() at time zone v.time_zone)::date
        from module_resource_reservations v where h.reservation_id=$1 and v.id=h.reservation_id
          and issued_at is not null and returned_at is null`, [reservation,actor.id,text || null]);
      return saved.rowCount ? "returned" : "stale";
    }
    if (actor.role !== "admin") return "forbidden";
    if (action === "restore") {
      const saved = await db.query(`update module_resource_handover set restored_at=now()
        where reservation_id=$1 and damage is not null and restored_at is null`, [reservation]);
      return saved.rowCount ? "restored" : "stale";
    }
    // A receipt for an offline exchange only. Never invoke a payment provider.
    if (refunded === undefined) return "invalid";
    const saved = await db.query(`update module_resource_handover
      set settled_at=now(), settled_by=$2, refunded_minor=$3, settlement_note=$4
      where reservation_id=$1 and returned_at is not null and settled_at is null
        and deposit_minor > 0 and ($3::bigint=deposit_minor or ($3::bigint<deposit_minor and $4::text is not null))`,
      [reservation,actor.id,refunded,text || null]);
    return saved.rowCount ? "settled" : "settlement";
  });
}

export async function weeklyCapacity(resource: Resource, raw: string) {
  const start = date.safeParse(raw).success && raw >= resource.today && raw < "9999-12-20" ? raw : resource.today;
  const days = Array.from({length:7},(_,i) => afterDays(start,i));
  const rows = (await pool.query<{ day: string; id: string; ref: string; quantity: number; units: number[] | null; state: string }>(`
    select to_char($2::date+i,'YYYY-MM-DD') as day, id, left(id::text,8) as ref, quantity, units,
      case when damage is not null and restored_at is null then 'Осмотр'
           when returned_on is not null then 'Подготовка'
           when issued_at is not null and ends_on <= $4::date then 'Просрочено'
           when ends_on <= $2::date+i then 'Подготовка'
           when issued_at is not null then 'Выдано' else 'Бронь' end as state
    from (${occupancy}) r cross join generate_series(0,$3::int) i
    where starts_on <= $2::date+i and free_on > $2::date+i order by day,starts_on,id
  `,[resource.id,start,days.length-1,resource.today])).rows;
  return days.map(day => {
    const entries = rows.filter(row => row.day === day);
    return { day, entries, free: resource.quantity - entries.reduce((n,row) => n + row.quantity,0) };
  });
}
