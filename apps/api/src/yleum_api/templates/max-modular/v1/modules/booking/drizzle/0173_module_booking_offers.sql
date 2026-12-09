CREATE TABLE module_booking_offers (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  booking_id uuid NOT NULL UNIQUE REFERENCES module_bookings(id) ON DELETE CASCADE,
  target_id uuid NOT NULL REFERENCES module_booking_slots(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now()
);
