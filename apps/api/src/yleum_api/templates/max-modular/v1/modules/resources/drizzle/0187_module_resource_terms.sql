CREATE TABLE module_resource_terms (
  resource_id uuid PRIMARY KEY REFERENCES module_resources(id) ON DELETE CASCADE,
  deposit_minor integer NOT NULL DEFAULT 0 CHECK (deposit_minor BETWEEN 0 AND 1000000000),
  prep_days integer NOT NULL DEFAULT 0 CHECK (prep_days BETWEEN 0 AND 365)
);
