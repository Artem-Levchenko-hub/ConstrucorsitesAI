CREATE TABLE module_booking_slots (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service text NOT NULL CHECK (char_length(btrim(service)) BETWEEN 1 AND 120),
  staff_id text NOT NULL CHECK (char_length(staff_id) BETWEEN 1 AND 128),
  starts_at timestamptz NOT NULL,
  ends_at timestamptz NOT NULL,
  time_zone text NOT NULL,
  price_minor integer NOT NULL CHECK (price_minor BETWEEN 0 AND 1000000000),
  CHECK (starts_at < ends_at)
);

CREATE INDEX module_booking_slot_time ON module_booking_slots (starts_at, id);
CREATE INDEX module_booking_staff_time ON module_booking_slots (staff_id, starts_at);

CREATE TABLE module_bookings (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  slot_id uuid NOT NULL REFERENCES module_booking_slots(id),
  customer_id text NOT NULL CHECK (char_length(customer_id) BETWEEN 1 AND 128),
  status text NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'cancelled', 'completed')),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX module_booking_single_reservation ON module_bookings (slot_id)
  WHERE status <> 'cancelled';
CREATE INDEX module_booking_customer_history ON module_bookings (customer_id, created_at DESC);
