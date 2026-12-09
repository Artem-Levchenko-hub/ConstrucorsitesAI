import { lockAdmin } from "@/lib/modular/access";
import { inProjectTransaction } from "@/lib/modular/transaction";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";

export const reminderSources = {
  booking: composition.install_order.includes("booking"),
  rental: composition.install_order.includes("resources"),
  orders: composition.install_order.includes("cart"),
};

export const bookingLeadOptions = [
  [15, "За 15 минут"], [30, "За 30 минут"], [60, "За час"],
  [120, "За два часа"], [720, "За 12 часов"], [1440, "За сутки"],
] as const;

type Settings = {
  enabled: boolean;
  booking_lead_minutes: number;
  rental_reminder_time: string;
};

const defaultSettings: Settings = {
  enabled: false,
  booking_lead_minutes: 60,
  rental_reminder_time: "10:00",
};

export async function loadReminderSettings(): Promise<Settings> {
  const { rows } = await pool.query<Settings>(`
    select enabled, booking_lead_minutes, rental_reminder_time
    from module_reminder_settings where singleton
  `);
  return rows[0] ?? defaultSettings;
}

export async function saveReminderSettings(actor: ModuleActor, form: FormData): Promise<boolean> {
  if (actor.role !== "admin") return false;
  const lead = reminderSources.booking ? form.get("booking_lead_minutes") : String(defaultSettings.booking_lead_minutes);
  const rentalTime = reminderSources.rental ? form.get("rental_reminder_time") : defaultSettings.rental_reminder_time;
  if (!bookingLeadOptions.some(([minutes]) => String(minutes) === lead) ||
      typeof rentalTime !== "string" || !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(rentalTime)) return false;
  return inProjectTransaction(async db => {
    if (!await lockAdmin(db,actor)) return false;
    await db.query(`insert into module_reminder_settings (singleton, enabled, booking_lead_minutes, rental_reminder_time)
    values (true, $1, $2, $3)
    on conflict (singleton) do update set enabled = excluded.enabled,
      booking_lead_minutes = excluded.booking_lead_minutes, rental_reminder_time = excluded.rental_reminder_time`,
    [form.get("enabled") === "yes", lead, rentalTime]);
    if (form.get("enabled") !== "yes") {
      await db.query("update module_status_events set superseded_at=now() where sent_at is null and superseded_at is null");
    }
    return true;
  });
}

export async function loadReminderPreference(actor: ModuleActor): Promise<boolean> {
  if (actor.id === "preview") return false;
  const result = await pool.query("select 1 from module_reminder_preferences where customer_id = $1", [actor.id]);
  return result.rowCount === 1;
}

export async function saveReminderPreference(actor: ModuleActor, optIn: boolean, changes=false): Promise<boolean> {
  if ((optIn && actor.role !== "customer") || !/^[1-9]\d{0,18}$/.test(actor.id) ||
      BigInt(actor.id) > 9223372036854775807n) return false;
  return inProjectTransaction(async db => {
    // Serialize opt-out and opt-in even when there was no previous row to lock.
    await db.query("select pg_advisory_xact_lock(hashtextextended('reminder:' || $1,0))",[actor.id]);
    if (!optIn) {
      await db.query("delete from module_reminder_preferences where customer_id=$1",[actor.id]);
    } else {
      await db.query("insert into module_reminder_preferences(customer_id) values($1) on conflict do nothing",[actor.id]);
      if (changes) await db.query("insert into module_status_consent(customer_id) values($1) on conflict do nothing",[actor.id]);
      else await db.query("delete from module_status_consent where customer_id=$1",[actor.id]);
    }
    return true;
  });
}

type Claim = {
  id: string;
  kind: "booking" | "rental" | "offer" | "moved" | "visit_cancelled" | "ready" | "order_cancelled";
  customer_id: string;
  title: string;
  event_label: string;
  expires_at: Date;
};

type ClaimFilter = null | "$1" | "history.claim";
const bookingCandidate = (claimed:ClaimFilter) => `
  select 'booking'::text as kind, booking.id as subject_id, booking.customer_id, slot.service as title,
    to_char(slot.starts_at at time zone slot.time_zone, 'DD.MM.YYYY HH24:MI') as event_label,
    slot.starts_at as expires_at
  from module_booking_slots slot
  join module_bookings booking on booking.slot_id = slot.id
  join module_reminder_preferences consent on consent.customer_id = booking.customer_id
  cross join module_reminder_settings settings
  where settings.enabled and booking.status = 'booked'
    and slot.starts_at > statement_timestamp()
    and slot.starts_at <= statement_timestamp() + make_interval(mins => settings.booking_lead_minutes)
    and ${dispatchFilter("booking","booking.id",claimed)}
  order by slot.starts_at, booking.id limit 1
  ${claimed ? "" : "for no key update of booking skip locked for share of slot, consent, settings skip locked"}
`;

const rentalCandidate = (claimed:ClaimFilter) => `
  select 'rental'::text as kind, ${rentalKey} as subject_id, rental.customer_id, rental.resource_name as title,
    to_char(rental.ends_on, 'DD.MM.YYYY') as event_label,
    rental.ends_on::timestamp at time zone rental.time_zone as expires_at
  from module_resource_reservations rental
  join module_reminder_preferences consent on consent.customer_id = rental.customer_id
  cross join module_reminder_settings settings
  where settings.enabled and rental.status = 'booked'
    and not exists(select 1 from module_resource_handover h where h.reservation_id=rental.id and h.returned_at is not null)
    and rental.ends_on between (statement_timestamp() at time zone 'UTC')::date
                           and (statement_timestamp() at time zone 'UTC')::date + 2
    and rental.ends_on = (statement_timestamp() at time zone rental.time_zone)::date + 1
    and settings.rental_reminder_time::time <= (statement_timestamp() at time zone rental.time_zone)::time
    and ${dispatchFilter("rental",rentalKey,claimed)}
    and not exists (
      select 1 from module_resource_extensions x
      join module_reminder_dispatches prior on prior.kind='rental' and
        (prior.subject_id=x.reservation_id or prior.subject_id=md5(x.reservation_id::text || ':' || to_char(x.previous_end,'YYYY-MM-DD'))::uuid)
      left join module_delivery_errors error on error.claim=prior.id
      where x.reservation_id=rental.id and prior.sent_at is null and coalesce(error.reason,'unknown')='unknown'
    )
  order by expires_at, rental.id limit 1
  ${claimed ? "" : "for no key update of rental skip locked for share of consent, settings skip locked"}
`;

// A changed return date is a new reminder. Keep the claim for the old date,
// including unknown outcomes. The first date retains the original dispatch key.
const rentalKey = `case when exists (select 1 from module_resource_extensions x
    where x.reservation_id=rental.id and x.new_end=rental.ends_on)
  then md5(rental.id::text || ':' || to_char(rental.ends_on,'YYYY-MM-DD'))::uuid else rental.id end`;

function dispatchFilter(kind:string, subject:string, claimed:ClaimFilter) {
  return `${claimed ? "" : "not "}exists (select 1 from module_reminder_dispatches d
    where d.kind='${kind}' and d.subject_id=${subject}
    ${claimed ? "and d.id=" + claimed + " and d.sent_at is null" : ""})`;
}

function timedSources(claimed:ClaimFilter) {
  const sources: {name:string;sql:string}[] = [];
  if (reminderSources.booking) sources.push({name:"booking_candidate",sql:bookingCandidate(claimed)});
  if (reminderSources.rental) sources.push({name:"rental_candidate",sql:rentalCandidate(claimed)});
  return sources;
}


const offerActive = `exists (select 1 from module_booking_offers o
  join module_booking_slots target on target.id=o.target_id
  join module_team host on host.max_user_id=target.staff_id
  where o.booking_id=b.id and target.starts_at>now()
    and not exists(select 1 from module_bookings taken where taken.slot_id=target.id and taken.status<>'cancelled')
    and not exists(select 1 from module_booking_closures closed where closed.slot_id=target.id)
    and not exists(select 1 from module_booking_absences away where away.staff_id=target.staff_id
      and away.last_day >= (target.starts_at at time zone target.time_zone)::date
      and away.first_day <= ((target.ends_at - interval '1 microsecond') at time zone target.time_zone)::date)
    ${composition.install_order.includes("payments") ? "and not exists(select 1 from module_payments p where p.kind='booking' and p.subject_id=b.id)" : ""}
    ${composition.composition.integrations.includes("yookassa") ? "and not exists(select 1 from module_online_payments p where p.kind='booking' and p.subject_id=b.id and p.state<>'canceled')" : ""}
)`;

// Only reference tables installed in this composition. Never rely on the age
// of an event alone: the customer may already have collected, declined or moved.
const liveStatus = `e.superseded_at is null and e.sent_at is null and e.created_at > now()-interval '12 hours'
  and exists(select 1 from module_status_consent c where c.customer_id=e.customer_id)
  and exists(select 1 from module_reminder_settings where enabled)
  and (false
  ${reminderSources.orders ? `or exists(select 1 from module_orders o left join module_order_cancellations x on x.order_id=o.id
    where o.id=e.subject_id and o.customer_id=e.customer_id and (
      (e.kind='ready' and o.status='ready' and x.order_id is null)
      or (e.kind='order_cancelled' and x.order_id is not null)))` : ""}
  ${reminderSources.booking ? `or exists(select 1 from module_bookings b join module_booking_slots s on s.id=b.slot_id
    where b.id=e.subject_id and b.customer_id=e.customer_id and (
      (e.kind='visit_cancelled' and b.status='cancelled')
      or (b.status='booked' and s.starts_at>now() and
        (e.kind='moved' or (e.kind='offer' and ${offerActive})))))` : ""})`;

const statusFields = `e.claim as id,e.kind,e.customer_id,left(e.subject_id::text,8) as title,
  to_char(e.created_at at time zone 'UTC','DD.MM.YYYY') as event_label,e.created_at+interval '12 hours' as expires_at`;

export async function claimDueReminder(attempt: string): Promise<Claim | null> {
  const notice = await pool.query<Claim>(`with next as (
    select e.id from module_status_events e where e.claim is null and ${liveStatus}
      and not exists(select 1 from module_reminder_dispatches where id=$1)
      and not exists(select 1 from module_status_events where claim=$1)
    order by e.created_at,e.id limit 1 for update of e skip locked
  ) update module_status_events e set claim=$1,claimed_at=now() from next where e.id=next.id
    returning ${statusFields}`,[attempt]);
  if (notice.rowCount) return notice.rows[0];
  const candidates = timedSources(null);
  if (!candidates.length) return null;
  const locking = candidates.map(source => source.name + " as (" + source.sql + ")").join(", ");
  const eligible = candidates.map(source => "select * from " + source.name).join(" union all ");
  const { rows } = await pool.query<Claim>(`
    with ${locking}, candidate as (
      select * from (${eligible}) as eligible
      order by expires_at, kind, subject_id limit 1
    ), claimed as (
      insert into module_reminder_dispatches (id,kind,subject_id) select $1,kind,subject_id from candidate
      where not exists(select 1 from module_status_events where claim=$1)
      on conflict do nothing returning id,kind,subject_id
    )
    select claimed.id,candidate.kind,candidate.customer_id,candidate.title,candidate.event_label,candidate.expires_at
    from claimed join candidate using (kind,subject_id)
  `, [attempt]);
  return rows[0] ?? null;
}

type DB = Pick<typeof pool,"query">;

async function currentClaim(db:DB, claim:string): Promise<Claim | null> {
  const notice = await db.query<Claim>(`select ${statusFields} from module_status_events e
    where e.claim=$1 and ${liveStatus}`,[claim]);
  if (notice.rowCount) return notice.rows[0];
  for (const source of timedSources("$1")) {
    const result = await db.query<Claim>(`select $1::uuid as id,kind,customer_id,title,event_label,expires_at
      from (${source.sql}) candidate`,[claim]);
    if (result.rowCount) return result.rows[0];
  }
  return null;
}

export async function verifyReminder(claim:string) {
  if ((await pool.query("select 1 from module_delivery_errors where claim=$1",[claim])).rowCount) return null;
  return currentClaim(pool,claim);
}

export async function confirmReminder(claim:string): Promise<boolean> {
  const result = await pool.query(`update module_reminder_dispatches
    set sent_at=coalesce(sent_at,now()) where id=$1`,[claim]);
  if (result.rowCount) return true;
  return Boolean((await pool.query("update module_status_events set sent_at=coalesce(sent_at,now()) where claim=$1",[claim])).rowCount);
}

export async function subscribed(actor:ModuleActor) {
  return actor.role==="customer" && Boolean((await pool.query("select 1 from module_status_consent where customer_id=$1",[actor.id])).rowCount);
}

export async function deliveryLog() {
  const eligible = [
    `exists(select 1 from module_status_events e where e.claim=history.claim and ${liveStatus})`,
    ...timedSources("history.claim").map(source => "exists(" + source.sql + ")"),
  ].join(" or ");
  const reference = reminderSources.rental ? `coalesce((select x.reservation_id from module_resource_extensions x
    where history.kind='rental' and md5(x.reservation_id::text || ':' || to_char(x.new_end,'YYYY-MM-DD'))::uuid=history.subject_id),
    history.subject_id)` : "history.subject_id";
  // Bound work before checking eligibility. Even fifty refused messages use one query.
  return (await pool.query<{claim:string;kind:string;subject:string;at:Date;sent_at:Date|null;reason:string|null;retry:boolean}>(`
    with history as (
      select id as claim,kind,subject_id,claimed_at as at,sent_at from module_reminder_dispatches
      union all select claim,kind,subject_id,claimed_at,sent_at from module_status_events where claim is not null
      order by at desc limit 50
    )
    select history.*,left((${reference})::text,8) as subject,f.reason,
      case when history.sent_at is null and f.reason in ('token','rejected') and f.retried_at is null
        then (${eligible}) else false end as retry
    from history left join module_delivery_errors f using(claim) order by at desc`)).rows;
}

export async function failed(claim:string,reason:string) {
  const result = await pool.query(`insert into module_delivery_errors(claim,reason)
    select $1,$2 where exists(select 1 from module_reminder_dispatches where id=$1 and sent_at is null)
      or exists(select 1 from module_status_events where claim=$1 and sent_at is null)
    on conflict do nothing`,[claim,reason]);
  return Boolean(result.rowCount);
}

// A manual retry requires an explicit refusal. An unknown outcome, a timeout
// or a failed confirmation leaves the original claim in place indefinitely.
export async function retryReminder(actor:ModuleActor,claim:string) {
  if (actor.role!=="admin" || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(claim)) return false;
  return inProjectTransaction(async db => {
    if (!await lockAdmin(db,actor)) return false;
    const refusal = await db.query(`select 1 from module_delivery_errors where claim=$1 and retried_at is null
      and reason in ('token','rejected') for update`,[claim]);
    if (!refusal.rowCount || !await currentClaim(db,claim)) return false;
    const timed = await db.query("delete from module_reminder_dispatches where id=$1 and sent_at is null",[claim]);
    if (!timed.rowCount) {
      const changed = await db.query(`update module_status_events e set claim=null,claimed_at=null
        where claim=$1 and ${liveStatus}`,[claim]);
      if (!changed.rowCount) return false;
    }
    await db.query("update module_delivery_errors set retried_at=now() where claim=$1",[claim]);
    return true;
  });
}
