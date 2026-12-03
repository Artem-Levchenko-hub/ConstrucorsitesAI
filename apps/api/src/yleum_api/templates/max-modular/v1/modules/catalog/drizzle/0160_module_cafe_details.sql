CREATE TABLE module_catalog_details (
  item_id uuid PRIMARY KEY REFERENCES module_catalog_items(id) ON DELETE CASCADE,
  category text NOT NULL DEFAULT '' CHECK (char_length(category) <= 48),
  photo text NOT NULL DEFAULT '' CHECK (char_length(photo) <= 2048 AND (photo = '' OR photo LIKE 'https://%'))
);

CREATE INDEX module_catalog_category ON module_catalog_details (category, item_id);
