CREATE TABLE module_refunds (
  provider_id text PRIMARY KEY,
  kind text NOT NULL,
  subject_id uuid NOT NULL,
  amount_minor bigint NOT NULL CHECK (amount_minor > 0),
  created_at timestamptz NOT NULL
);
CREATE INDEX module_refunds_payment ON module_refunds(kind, subject_id);
CREATE INDEX module_refunds_created ON module_refunds(created_at);
