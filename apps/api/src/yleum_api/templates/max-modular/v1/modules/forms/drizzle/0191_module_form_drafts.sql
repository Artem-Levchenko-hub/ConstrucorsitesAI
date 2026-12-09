CREATE TABLE module_form_drafts (
  form_id uuid NOT NULL REFERENCES module_forms(id) ON DELETE CASCADE,
  owner_id text NOT NULL,
  revision integer NOT NULL,
  submission_key uuid NOT NULL,
  sequence_no integer NOT NULL,
  step integer NOT NULL,
  answers jsonb NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(form_id,owner_id)
);
CREATE INDEX module_form_draft_age ON module_form_drafts(updated_at);
