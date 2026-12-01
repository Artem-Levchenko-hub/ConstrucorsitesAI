CREATE TABLE module_payments (
  kind text NOT NULL CHECK (kind IN ('order', 'booking')),
  subject_id uuid NOT NULL,
  customer_id text NOT NULL CHECK (char_length(customer_id) BETWEEN 1 AND 128),
  amount_minor bigint NOT NULL CHECK (amount_minor > 0),
  method text NOT NULL CHECK (method IN ('cash', 'terminal', 'online')),
  confirmed_by text NOT NULL CHECK (char_length(confirmed_by) BETWEEN 1 AND 128),
  confirmed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, subject_id)
);

CREATE INDEX module_payment_customer ON module_payments (customer_id, confirmed_at DESC);
