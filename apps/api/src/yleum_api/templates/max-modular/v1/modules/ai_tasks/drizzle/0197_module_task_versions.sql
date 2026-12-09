CREATE TABLE module_task_versions (
  id uuid PRIMARY KEY,
  submission_id uuid REFERENCES module_form_submissions(id),
  actor text NOT NULL,
  title text NOT NULL,
  instructions text NOT NULL,
  format text NOT NULL,
  answer text,
  model text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((submission_id IS NULL) = (answer IS NULL)),
  CHECK ((answer IS NULL) = (model IS NULL))
);
CREATE INDEX module_task_versions_by_form ON module_task_versions (submission_id, created_at);
