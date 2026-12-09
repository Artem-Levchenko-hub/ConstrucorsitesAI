CREATE TABLE module_staff_limits (
  max_user_id text NOT NULL REFERENCES module_team(max_user_id) ON DELETE CASCADE,
  area text NOT NULL,
  PRIMARY KEY (max_user_id, area)
);
