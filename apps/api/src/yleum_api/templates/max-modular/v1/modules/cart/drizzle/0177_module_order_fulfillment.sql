CREATE TABLE module_order_fulfillment (
  order_id uuid PRIMARY KEY REFERENCES module_orders(id) ON DELETE CASCADE,
  window_id uuid REFERENCES module_pickup_windows(id),
  due_at timestamptz,
  assignee text,
  assigned_grant timestamptz,
  revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
  reason text NOT NULL DEFAULT '' CHECK (char_length(reason) <= 300)
);

CREATE INDEX module_pickup_booked ON module_order_fulfillment (window_id);
