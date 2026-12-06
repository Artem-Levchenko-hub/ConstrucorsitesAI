CREATE TABLE module_reminder_settings (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  enabled boolean NOT NULL DEFAULT false,
  booking_lead_minutes smallint NOT NULL DEFAULT 60 CHECK (booking_lead_minutes IN (15, 30, 60, 120, 720, 1440)),
  rental_reminder_time text NOT NULL DEFAULT '10:00'
    CHECK (rental_reminder_time ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$')
);

CREATE TABLE module_reminder_preferences (
  customer_id text PRIMARY KEY CHECK (customer_id ~ '^[1-9][0-9]{0,18}$')
);

CREATE TABLE module_reminder_dispatches (
  id uuid PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('booking', 'rental')),
  subject_id uuid NOT NULL,
  claimed_at timestamptz NOT NULL DEFAULT now(),
  sent_at timestamptz,
  UNIQUE (kind, subject_id)
);
