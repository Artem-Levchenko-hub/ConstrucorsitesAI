CREATE TABLE module_customer_notes (
  customer_id text PRIMARY KEY,
  name text NOT NULL CHECK (char_length(name)<=80),
  note text NOT NULL CHECK (char_length(note)<=800),
  editor text NOT NULL,
  revision integer NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now()
);
