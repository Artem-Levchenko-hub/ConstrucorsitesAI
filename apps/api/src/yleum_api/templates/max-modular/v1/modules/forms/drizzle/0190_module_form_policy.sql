CREATE TABLE module_form_policy (
  form_id uuid PRIMARY KEY REFERENCES module_forms(id) ON DELETE CASCADE,
  minimum_minor integer NOT NULL CHECK (minimum_minor BETWEEN 0 AND 1000000000),
  valid_days integer NOT NULL CHECK (valid_days BETWEEN 0 AND 365),
  retain_days integer NOT NULL CHECK (retain_days BETWEEN 0 AND 3650),
  issuer text NOT NULL CHECK (char_length(issuer) <= 500),
  logo text NOT NULL CHECK (char_length(logo) IN (0,40960))
);
