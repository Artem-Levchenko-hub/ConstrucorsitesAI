import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { lockAdmin } from "@/lib/modular/access";
import { inProjectTransaction } from "@/lib/modular/transaction";

type Policy = { scheduled: boolean; lead_minutes: number };
type WindowRow = {
  id: string;
  starts_at: Date;
  ends_at: Date;
  capacity: number;
  booked: number;
  closed: boolean;
};
type Db = Pick<PoolClient, "query">;

async function policy(db: Db): Promise<Policy> {
  const result = await db.query<Policy>("select scheduled, lead_minutes from module_pickup_policy");
  return result.rows[0] ?? { scheduled: false, lead_minutes: 30 };
}

// Collected orders still count towards the shift's preparation capacity.
// Only cancellation releases a place. This count runs after the window lock at checkout.
const booked = `(select count(*)::int from module_order_fulfillment f
  where f.window_id = w.id and not exists
    (select 1 from module_order_cancellations c where c.order_id = f.order_id))`;

export async function pickupSchedule(manage: boolean) {
  const settings = await policy(pool);
  const windows =
    manage || settings.scheduled
      ? (
          await pool.query<WindowRow>(
            `
    select w.*, ${booked} as booked from module_pickup_windows w
    where case when $1::boolean then w.ends_at > now() and (not w.closed or ${booked} > 0)
      else not w.closed and w.starts_at >= now() + make_interval(mins => $2) and ${booked} < w.capacity end
    order by w.starts_at limit 500
  `,
            [manage, settings.lead_minutes],
          )
        ).rows
      : [];
  return { ...settings, windows };
}

export async function reservePickup(client: PoolClient, selected: unknown) {
  // Shared for independent checkouts, exclusive for schedule edits, including first setup.
  await client.query("select pg_advisory_xact_lock_shared(hashtextextended('module-pickup', 0))");
  const settings = await policy(client);
  if (!settings.scheduled) return selected ? null : { id: null, lead: settings.lead_minutes };
  const id = z.string().uuid().safeParse(selected);
  if (!id.success) return null;
  await client.query("select id from module_pickup_windows where id = $1 for update", [id.data]);
  const result = await client.query(
    `
    select w.id from module_pickup_windows w where w.id = $1 and not w.closed
      and w.starts_at >= clock_timestamp() + make_interval(mins => $2) and ${booked} < w.capacity
  `,
    [id.data, settings.lead_minutes],
  );
  return result.rowCount ? { id: id.data, lead: settings.lead_minutes } : null;
}

const minutes = z.coerce.number().int().min(0).max(1440);
const series = z.object({
  start: z.string().datetime(),
  duration: z.enum(["15", "30", "60", "120"]),
  count: z.coerce.number().int().min(1).max(48),
  capacity: z.coerce.number().int().min(1).max(500),
});

export async function editPickup(actor: ModuleActor, form: FormData) {
  if (actor.role !== "admin") return "unavailable";
  return inProjectTransaction(async (client) => {
    if (!(await lockAdmin(client, actor))) return "unavailable";
    await client.query("select pg_advisory_xact_lock(hashtextextended('module-pickup', 0))");
    const action = form.get("intent");
    if (action === "policy") {
      const mode = form.get("mode");
      const lead = minutes.safeParse(form.get("lead") || -1);
      if (!lead.success || (mode !== "scheduled" && mode !== "flexible")) return "invalid-time";
      await client.query(
        `insert into module_pickup_policy (scheduled, lead_minutes) values ($1,$2)
        on conflict (singleton) do update set scheduled=excluded.scheduled, lead_minutes=excluded.lead_minutes`,
        [mode === "scheduled", lead.data],
      );
      return "pickup-saved";
    }
    if (action === "close") {
      const id = z.string().uuid().safeParse(form.get("window"));
      if (!id.success) return "invalid-time";
      await client.query("update module_pickup_windows set closed=true where id=$1", [id.data]);
      return "pickup-closed";
    }
    const parsed = series.safeParse(Object.fromEntries(form));
    if (action !== "open" || !parsed.success) return "invalid-time";
    const { start, duration, count, capacity } = parsed.data;
    const valid = await client.query(
      `
      select 1 where $1::timestamptz > now() and $1::timestamptz < now() + interval '1 year'
        and (select count(*) from module_pickup_windows where ends_at > now() and not closed) + $3::int <= 500
        and not exists (select 1 from module_pickup_windows w where
          (not w.closed or ${booked} > 0) and w.ends_at > $1::timestamptz
          and w.starts_at < $1::timestamptz + make_interval(mins => $2::int * $3::int))
    `,
      [start, duration, count],
    );
    if (!valid.rowCount) return "window-conflict";
    await client.query(
      `insert into module_pickup_windows(starts_at, ends_at, capacity)
      select $1::timestamptz + make_interval(mins => i * $2::int),
        $1::timestamptz + make_interval(mins => (i+1) * $2::int), $4
      from generate_series(0,$3::int-1) i`,
      [start, duration, count, capacity],
    );
    await client.query(`insert into module_pickup_policy (scheduled) values (true)
      on conflict (singleton) do update set scheduled=true`);
    return "pickup-opened";
  });
}
