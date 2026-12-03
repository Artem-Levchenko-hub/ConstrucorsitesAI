CREATE TABLE module_stock_access (
  max_user_id text PRIMARY KEY REFERENCES module_team(max_user_id) ON DELETE CASCADE
);
