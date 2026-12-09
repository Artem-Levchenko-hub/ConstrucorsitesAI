CREATE TABLE module_booking_absences (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  staff_id text NOT NULL CHECK (char_length(btrim(staff_id)) BETWEEN 1 AND 128),
  first_day date NOT NULL,
  last_day date NOT NULL CHECK (last_day >= first_day),
  UNIQUE (staff_id, first_day, last_day)
);
