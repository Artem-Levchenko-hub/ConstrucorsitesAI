CREATE TABLE module_form_payments (
  submission_id uuid PRIMARY KEY REFERENCES module_form_requests(submission_id),
  amount_minor integer NOT NULL CHECK (amount_minor BETWEEN 1 AND 100000000),
  approved_by text NOT NULL CHECK (char_length(approved_by) BETWEEN 1 AND 128),
  approved_at timestamptz NOT NULL DEFAULT now(),
  state text NOT NULL DEFAULT 'approved' CHECK (state IN ('approved', 'pending', 'succeeded')),
  intent_id uuid UNIQUE,
  confirmed_at timestamptz,
  CHECK ((state = 'approved') = (intent_id IS NULL)),
  CHECK ((state = 'succeeded') = (confirmed_at IS NOT NULL))
);
