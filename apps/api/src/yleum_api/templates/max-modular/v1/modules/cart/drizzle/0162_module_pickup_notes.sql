CREATE TABLE module_pickup_notes (
  order_id uuid PRIMARY KEY REFERENCES module_orders(id) ON DELETE CASCADE,
  preferred_time text NOT NULL DEFAULT '' CHECK (char_length(preferred_time) <= 64),
  note text NOT NULL DEFAULT '' CHECK (char_length(note) <= 300)
);
