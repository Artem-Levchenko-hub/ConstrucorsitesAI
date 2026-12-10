CREATE TABLE module_admin_links (
  digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
  project_id uuid NOT NULL,
  owner_id uuid NOT NULL,
  publication_id uuid NOT NULL,
  max_user_id text NOT NULL CHECK (max_user_id ~ '^[1-9][0-9]{0,18}$'),
  expires_at timestamptz NOT NULL,
  operation_id uuid UNIQUE,
  membership_granted_at timestamptz,
  CHECK ((operation_id IS NULL) = (membership_granted_at IS NULL))
);
CREATE UNIQUE INDEX module_admin_link_pending_actor ON module_admin_links (max_user_id)
  WHERE operation_id IS NULL;
CREATE INDEX module_admin_link_expiry ON module_admin_links (expires_at)
  WHERE operation_id IS NULL;
