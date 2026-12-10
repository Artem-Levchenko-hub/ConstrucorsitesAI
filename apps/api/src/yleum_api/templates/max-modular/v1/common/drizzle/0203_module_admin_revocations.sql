CREATE TABLE module_admin_revocations (
  operation_id uuid PRIMARY KEY,
  reference text NOT NULL CHECK (reference ~ '^[0-9a-f]{64}$'),
  project_id uuid NOT NULL,
  owner_id uuid NOT NULL,
  publication_id uuid NOT NULL,
  revoked_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
