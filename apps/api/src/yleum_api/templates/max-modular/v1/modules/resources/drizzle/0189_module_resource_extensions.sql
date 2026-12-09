CREATE TABLE module_resource_extensions (
  reservation_id uuid NOT NULL REFERENCES module_resource_reservations(id) ON DELETE CASCADE,
  previous_end date NOT NULL,
  new_end date NOT NULL CHECK (new_end > previous_end),
  extra_minor bigint NOT NULL CHECK (extra_minor >= 0),
  actor text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (reservation_id, previous_end)
);
