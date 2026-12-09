CREATE TABLE module_delivery_errors (
  claim uuid PRIMARY KEY,
  reason text NOT NULL CHECK (reason IN ('token','rejected','unknown','expired')),
  recorded_at timestamptz NOT NULL DEFAULT now(),
  retried_at timestamptz
);
