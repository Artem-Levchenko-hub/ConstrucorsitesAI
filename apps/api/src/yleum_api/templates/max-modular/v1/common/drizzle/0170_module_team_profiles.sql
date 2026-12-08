CREATE TABLE module_team_profiles (
  max_user_id text PRIMARY KEY REFERENCES module_team(max_user_id) ON DELETE CASCADE,
  display_name text NOT NULL CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 64),
  position_name text NOT NULL DEFAULT '' CHECK (char_length(position_name) <= 64),
  changed_at timestamptz NOT NULL DEFAULT now()
);
