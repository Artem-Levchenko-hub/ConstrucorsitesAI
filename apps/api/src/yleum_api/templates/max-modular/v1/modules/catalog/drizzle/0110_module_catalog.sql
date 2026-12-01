CREATE TABLE module_catalog_items (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL CHECK (char_length(btrim(name)) BETWEEN 1 AND 120),
  description text NOT NULL DEFAULT '' CHECK (char_length(description) <= 1200),
  price_minor integer NOT NULL CHECK (price_minor BETWEEN 0 AND 1000000000),
  in_stock integer NOT NULL CHECK (in_stock BETWEEN 0 AND 1000000),
  visible boolean NOT NULL DEFAULT true,
  revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
  external_provider text CHECK (external_provider IN ('moysklad', 'iiko')),
  external_id text CHECK (char_length(external_id) BETWEEN 1 AND 120),
  CHECK ((external_provider IS NULL) = (external_id IS NULL)),
  UNIQUE (external_provider, external_id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX module_catalog_visible_order ON module_catalog_items (id)
  WHERE visible;
