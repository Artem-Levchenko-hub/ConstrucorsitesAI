CREATE TABLE module_catalog_kind (
  item_id uuid PRIMARY KEY REFERENCES module_catalog_items(id) ON DELETE CASCADE,
  kind text NOT NULL CHECK (kind IN ('product', 'service'))
);
