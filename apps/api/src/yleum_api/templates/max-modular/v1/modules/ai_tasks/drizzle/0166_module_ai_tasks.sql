CREATE TABLE module_ai_task_settings (
  id integer PRIMARY KEY CHECK (id = 1),
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 100),
  instructions text NOT NULL CHECK (char_length(instructions) BETWEEN 1 AND 1400),
  format text NOT NULL CHECK (format IN ('text', 'meal_plan'))
);

CREATE TABLE module_ai_task_runs (
  submission_id uuid PRIMARY KEY REFERENCES module_form_submissions(id),
  actor_id text NOT NULL,
  title text NOT NULL,
  instructions text NOT NULL,
  format text NOT NULL CHECK (format IN ('text', 'meal_plan')),
  message text NOT NULL,
  answer text,
  model text,
  created_at timestamptz NOT NULL DEFAULT now(),
  dispatch_id uuid,
  dispatched_at timestamptz,
  completed_at timestamptz,
  CHECK (answer IS NULL OR dispatched_at IS NOT NULL),
  CHECK ((dispatch_id IS NULL) = (dispatched_at IS NULL)),
  CHECK ((answer IS NULL) = (model IS NULL)),
  CHECK ((answer IS NULL) = (completed_at IS NULL))
);

CREATE INDEX module_ai_runs_actor ON module_ai_task_runs (actor_id, created_at DESC);
