CREATE TABLE module_order_cancellations (
  order_id uuid PRIMARY KEY REFERENCES module_orders(id),
  cancelled_by text NOT NULL CHECK (char_length(cancelled_by) BETWEEN 1 AND 128),
  cancelled_at timestamptz NOT NULL DEFAULT now()
);
