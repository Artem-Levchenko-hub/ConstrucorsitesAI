CREATE TABLE module_resources (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
  quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 999),
  unit_price_minor integer NOT NULL CHECK (unit_price_minor BETWEEN 0 AND 1000000000),
  time_zone text NOT NULL CHECK (char_length(time_zone) BETWEEN 1 AND 80),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE module_resource_reservations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  resource_id uuid NOT NULL REFERENCES module_resources(id),
  customer_id text NOT NULL,
  request_id uuid NOT NULL,
  resource_name text NOT NULL CHECK (char_length(btrim(resource_name)) BETWEEN 1 AND 120),
  starts_on date NOT NULL,
  ends_on date NOT NULL,
  quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 999),
  unit_price_minor integer NOT NULL CHECK (unit_price_minor BETWEEN 0 AND 1000000000),
  time_zone text NOT NULL CHECK (char_length(time_zone) BETWEEN 1 AND 80),
  status text NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  cancelled_at timestamptz,
  UNIQUE (customer_id, request_id),
  CHECK (ends_on - starts_on BETWEEN 1 AND 365),
  CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);

CREATE INDEX module_resource_reservations_availability_idx
  ON module_resource_reservations (resource_id, ends_on, starts_on) WHERE status = 'booked';

CREATE INDEX module_resource_reservations_return_date_idx
  ON module_resource_reservations (ends_on) WHERE status = 'booked';

CREATE INDEX module_resource_reservations_customer_idx
  ON module_resource_reservations (customer_id, created_at DESC, id);

CREATE INDEX module_resource_reservations_recent_idx
  ON module_resource_reservations (created_at DESC, id);
