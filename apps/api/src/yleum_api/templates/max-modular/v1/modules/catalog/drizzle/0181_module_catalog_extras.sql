CREATE TABLE module_catalog_extras (
  item_id uuid NOT NULL REFERENCES module_catalog_items(id) ON DELETE CASCADE,
  extra_id uuid NOT NULL REFERENCES module_catalog_items(id) ON DELETE CASCADE,
  PRIMARY KEY (item_id, extra_id),
  CHECK (item_id <> extra_id)
);

CREATE INDEX module_catalog_extra_item ON module_catalog_extras (extra_id);
