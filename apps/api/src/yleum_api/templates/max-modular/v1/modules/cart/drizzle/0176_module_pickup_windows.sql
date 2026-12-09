CREATE TABLE module_pickup_windows (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
  capacity integer NOT NULL CHECK (capacity BETWEEN 1 AND 500),
  closed boolean NOT NULL DEFAULT false
);

CREATE INDEX module_pickup_upcoming ON module_pickup_windows (starts_at);
