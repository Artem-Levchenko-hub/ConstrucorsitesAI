CREATE TABLE module_booking_waitlist (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id text NOT NULL CHECK (char_length(btrim(customer_id)) BETWEEN 1 AND 128),
  service text NOT NULL DEFAULT '' CHECK (char_length(service) <= 120),
  first_day date NOT NULL,
  last_day date NOT NULL CHECK (last_day >= first_day),
  earliest text NOT NULL CHECK (earliest ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$'),
  latest text NOT NULL CHECK (latest ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$') CHECK (latest >= earliest),
  guests integer CHECK (guests BETWEEN 1 AND 999),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX module_waitlist_customer ON module_booking_waitlist (customer_id);
CREATE INDEX module_waitlist_until ON module_booking_waitlist (last_day);
