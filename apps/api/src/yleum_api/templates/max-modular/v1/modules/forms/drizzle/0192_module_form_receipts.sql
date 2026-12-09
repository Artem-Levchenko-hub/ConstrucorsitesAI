CREATE TABLE module_form_receipts (
  submission_id uuid PRIMARY KEY REFERENCES module_form_submissions(id) ON DELETE CASCADE,
  issuer text NOT NULL,
  logo text NOT NULL,
  valid_until timestamptz,
  confirmed_at timestamptz,
  purge_after timestamptz
);
CREATE INDEX module_form_purge ON module_form_receipts(purge_after);
