CREATE TABLE module_cart_items (
  customer_id text NOT NULL CHECK (char_length(customer_id) BETWEEN 1 AND 128),
  item_id uuid NOT NULL REFERENCES module_catalog_items(id),
  quantity integer NOT NULL CHECK (quantity BETWEEN 1 AND 99),
  PRIMARY KEY (customer_id, item_id)
);

CREATE TABLE module_orders (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  customer_id text NOT NULL CHECK (char_length(customer_id) BETWEEN 1 AND 128),
  checkout_id uuid NOT NULL,
  total_minor bigint NOT NULL CHECK (total_minor >= 0),
  status text NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'ready', 'collected')),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (customer_id, checkout_id)
);

CREATE INDEX module_order_history ON module_orders (customer_id, created_at DESC, id);
CREATE INDEX module_order_queue ON module_orders (status, created_at, id);

CREATE TABLE module_order_items (
  order_id uuid NOT NULL REFERENCES module_orders(id),
  item_id uuid NOT NULL REFERENCES module_catalog_items(id),
  name text NOT NULL,
  quantity integer NOT NULL CHECK (quantity > 0),
  price_minor integer NOT NULL CHECK (price_minor >= 0),
  PRIMARY KEY (order_id, item_id)
);
