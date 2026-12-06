CREATE TABLE module_forms (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
  description text NOT NULL DEFAULT '' CHECK (char_length(description) <= 600),
  fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'array'),
  base_price_minor integer CHECK (base_price_minor BETWEEN 0 AND 1000000000),
  accepts_requests boolean NOT NULL DEFAULT false,
  published boolean NOT NULL DEFAULT false,
  revision integer NOT NULL DEFAULT 1 CHECK (revision > 0),
  starter_key text UNIQUE CHECK (starter_key = 'cleaning'),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE module_form_submissions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  form_id uuid NOT NULL REFERENCES module_forms(id),
  owner_id text NOT NULL CHECK (char_length(owner_id) BETWEEN 1 AND 128),
  submission_key uuid NOT NULL,
  form_revision integer NOT NULL CHECK (form_revision > 0),
  title text NOT NULL,
  answers jsonb NOT NULL CHECK (jsonb_typeof(answers) = 'array'),
  quote_minor integer CHECK (quote_minor BETWEEN 0 AND 1000000000),
  quote_lines jsonb CHECK (jsonb_typeof(quote_lines) = 'array'),
  accepts_requests boolean NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((quote_minor IS NULL) = (quote_lines IS NULL)),
  UNIQUE (form_id, owner_id, submission_key)
);

CREATE INDEX module_form_submissions_owner ON module_form_submissions (owner_id, created_at DESC, id);

CREATE TABLE module_form_requests (
  submission_id uuid PRIMARY KEY REFERENCES module_form_submissions(id),
  status text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'in_progress', 'completed', 'cancelled')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX module_form_requests_queue ON module_form_requests (status, created_at DESC, submission_id);
