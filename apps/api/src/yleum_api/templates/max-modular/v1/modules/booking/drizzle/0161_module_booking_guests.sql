CREATE TABLE module_booking_capacity (
  slot_id uuid PRIMARY KEY REFERENCES module_booking_slots(id),
  seats integer NOT NULL CHECK (seats BETWEEN 1 AND 999)
);

CREATE TABLE module_booking_parties (
  booking_id uuid PRIMARY KEY REFERENCES module_bookings(id),
  guests integer NOT NULL CHECK (guests BETWEEN 1 AND 999)
);
