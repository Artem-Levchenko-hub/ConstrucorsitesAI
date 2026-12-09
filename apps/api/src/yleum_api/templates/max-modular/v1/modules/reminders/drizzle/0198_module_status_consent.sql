CREATE TABLE module_status_consent (
  customer_id text PRIMARY KEY REFERENCES module_reminder_preferences(customer_id) ON DELETE CASCADE
);
