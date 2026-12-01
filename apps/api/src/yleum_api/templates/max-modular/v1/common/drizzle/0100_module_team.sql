CREATE TABLE module_team (
  max_user_id text PRIMARY KEY CHECK (char_length(max_user_id) BETWEEN 1 AND 128),
  role text NOT NULL CHECK (role IN ('staff', 'admin')),
  granted_at timestamptz NOT NULL DEFAULT now()
);
