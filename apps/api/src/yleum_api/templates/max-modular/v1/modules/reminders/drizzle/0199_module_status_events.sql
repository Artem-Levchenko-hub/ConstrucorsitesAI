CREATE TABLE module_status_events (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id text NOT NULL REFERENCES module_status_consent(customer_id) ON DELETE CASCADE,
  subject_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('offer','moved','visit_cancelled','ready','order_cancelled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  claim uuid UNIQUE,
  claimed_at timestamptz,
  superseded_at timestamptz,
  sent_at timestamptz
);
CREATE INDEX module_status_pending ON module_status_events(claim,created_at);
