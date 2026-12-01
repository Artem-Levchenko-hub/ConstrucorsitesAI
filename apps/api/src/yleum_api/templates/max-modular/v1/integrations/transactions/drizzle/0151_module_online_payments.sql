CREATE TABLE module_online_payments (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind text NOT NULL CHECK (kind IN ('order', 'booking')),
  subject_id uuid NOT NULL,
  customer_id text NOT NULL,
  amount_minor bigint NOT NULL CHECK (amount_minor > 0),
  state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'succeeded', 'canceled')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX module_online_payment_single_current ON module_online_payments (kind, subject_id)
  WHERE state <> 'canceled';
