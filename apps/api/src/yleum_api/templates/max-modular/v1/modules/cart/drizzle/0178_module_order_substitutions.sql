CREATE TABLE module_order_substitutions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id uuid NOT NULL REFERENCES module_orders(id) ON DELETE CASCADE,
  original uuid NOT NULL REFERENCES module_catalog_items(id),
  replacement uuid NOT NULL REFERENCES module_catalog_items(id),
  original_name text NOT NULL,
  replacement_name text NOT NULL,
  original_price integer NOT NULL CHECK (original_price >= 0),
  replacement_price integer NOT NULL CHECK (replacement_price >= 0),
  quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 99),
  proposed_by text NOT NULL,
  state text NOT NULL DEFAULT 'pending' CHECK (state IN ('pending','accepted','declined','withdrawn')),
  created_at timestamptz NOT NULL DEFAULT now(),
  decided_at timestamptz,
  CHECK (original <> replacement)
);

CREATE INDEX module_order_proposals ON module_order_substitutions (order_id, created_at);
