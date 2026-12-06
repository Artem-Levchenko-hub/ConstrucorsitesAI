import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";

export const reminderSources = {
  booking: composition.install_order.includes("booking"),
  rental: composition.install_order.includes("resources"),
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
  await pool.query(`insert into module_reminder_settings (singleton, enabled, booking_lead_minutes, rental_reminder_time)
    values (true, $1, $2, $3)
    on conflict (singleton) do update set enabled = excluded.enabled,
      booking_lead_minutes = excluded.booking_lead_minutes, rental_reminder_time = excluded.rental_reminder_time`,
  [form.get("enabled") === "yes", lead, rentalTime]);
  return true;
}

export async function loadReminderPreference(actor: ModuleActor): Promise<boolean> {
  if (actor.role !== "customer") return false;
  const result = await pool.query("select 1 from module_reminder_preferences where customer_id = $1", [actor.id]);
  return result.rowCount === 1;
}

export async function saveReminderPreference(actor: ModuleActor, optIn: boolean): Promise<boolean> {
  if (actor.role !== "customer" || !/^[1-9]\d{0,18}$/.test(actor.id) ||
      BigInt(actor.id) > 9223372036854775807n) return false;
  await pool.query(optIn
    ? "insert into module_reminder_preferences (customer_id) values ($1) on conflict do nothing"
    : "delete from module_reminder_preferences where customer_id = $1", [actor.id]);
  return true;
}

type Claim = {
  id: string;
  kind: "booking" | "rental";
  customer_id: string;
  title: string;
  event_label: string;
  expires_at: Date;
};

const bookingCandidate = `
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
    and not exists (select 1 from module_reminder_dispatches d where d.kind = 'booking' and d.subject_id = booking.id)
  order by slot.starts_at, booking.id limit 1
  for no key update of booking skip locked
  for share of slot, consent, settings skip locked
`;

const rentalCandidate = `
  select 'rental'::text as kind, rental.id as subject_id, rental.customer_id, rental.resource_name as title,
    to_char(rental.ends_on, 'DD.MM.YYYY') as event_label,
    rental.ends_on::timestamp at time zone rental.time_zone as expires_at
  from module_resource_reservations rental
  join module_reminder_preferences consent on consent.customer_id = rental.customer_id
  cross join module_reminder_settings settings
  where settings.enabled and rental.status = 'booked'
    and rental.ends_on between (statement_timestamp() at time zone 'UTC')::date
                           and (statement_timestamp() at time zone 'UTC')::date + 2
    and rental.ends_on = (statement_timestamp() at time zone rental.time_zone)::date + 1
    and settings.rental_reminder_time::time <= (statement_timestamp() at time zone rental.time_zone)::time
    and not exists (select 1 from module_reminder_dispatches d where d.kind = 'rental' and d.subject_id = rental.id)
  order by expires_at, rental.id limit 1
  for no key update of rental skip locked
  for share of consent, settings skip locked
`;

export async function claimDueReminder(attempt: string): Promise<Claim | null> {
  const candidates = [
    { name: "booking_candidate", sql: bookingCandidate, enabled: reminderSources.booking },
    { name: "rental_candidate", sql: rentalCandidate, enabled: reminderSources.rental },
  ].filter(source => source.enabled);
  if (!candidates.length) return null;
  // Select from live rows and commit the unique claim before returning any work.
  // Each source locks its rows in a CTE before the candidates can be combined.
  const locking = candidates.map(({ name, sql }) => `${name} as materialized (${sql})`).join(", ");
  const eligible = candidates.map(({ name }) => `select * from ${name}`).join(" union all ");
  const { rows } = await pool.query<Claim>(`
    with ${locking}, candidate as (
      select * from (${eligible}) as eligible
      order by expires_at, kind, subject_id limit 1
    ), claimed as (
      insert into module_reminder_dispatches (id, kind, subject_id) select $1, kind, subject_id from candidate
      on conflict do nothing returning id, kind, subject_id
    )
    select claimed.id, candidate.kind, candidate.customer_id, candidate.title, candidate.event_label, candidate.expires_at
    from claimed join candidate using (kind, subject_id)
  `, [attempt]);
  return rows[0] ?? null;
}

export async function confirmReminder(claim: string): Promise<boolean> {
  const result = await pool.query(`update module_reminder_dispatches
    set sent_at = coalesce(sent_at, now()) where id = $1`, [claim]);
  return result.rowCount === 1;
}
