CREATE TABLE module_booking_closures (
  slot_id uuid PRIMARY KEY REFERENCES module_booking_slots(id),
  closed_at timestamptz NOT NULL DEFAULT now()
);
