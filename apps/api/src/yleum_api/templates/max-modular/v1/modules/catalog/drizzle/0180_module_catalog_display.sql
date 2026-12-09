CREATE TABLE module_catalog_display (
  item_id uuid PRIMARY KEY REFERENCES module_catalog_items(id) ON DELETE CASCADE,
  family text NOT NULL DEFAULT '' CHECK (char_length(family) <= 120),
  focus_x integer NOT NULL DEFAULT 50 CHECK (focus_x BETWEEN 0 AND 100),
  focus_y integer NOT NULL DEFAULT 50 CHECK (focus_y BETWEEN 0 AND 100),
  zoom integer NOT NULL DEFAULT 100 CHECK (zoom BETWEEN 100 AND 250),
  paused_until timestamptz
);

CREATE INDEX module_catalog_family ON module_catalog_display (family, item_id);
