CREATE TABLE module_request_events (
  submission_id uuid NOT NULL REFERENCES module_form_requests(submission_id) ON DELETE CASCADE,
  version integer NOT NULL,
  author text NOT NULL,
  action text NOT NULL,
  assignee text,
  assigned_grant timestamptz,
  deadline timestamptz,
  note text NOT NULL,
  reason text NOT NULL,
  target jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(submission_id,version)
);
