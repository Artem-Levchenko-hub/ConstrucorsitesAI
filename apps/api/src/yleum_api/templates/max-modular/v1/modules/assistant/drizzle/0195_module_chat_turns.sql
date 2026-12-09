CREATE TABLE module_chat_turns (
  id uuid PRIMARY KEY,
  actor text NOT NULL,
  question text NOT NULL,
  knowledge text NOT NULL,
  history jsonb NOT NULL,
  attempt uuid,
  answer text,
  model text,
  forwarded timestamptz,
  reply text,
  replied_by text,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK ((answer IS NULL) = (model IS NULL)),
  CHECK (answer IS NULL OR attempt IS NOT NULL),
  CHECK (reply IS NULL OR forwarded IS NOT NULL)
);
CREATE INDEX module_chat_history ON module_chat_turns (actor, created_at);
CREATE INDEX module_chat_inbox ON module_chat_turns (forwarded);
CREATE INDEX module_chat_expiry ON module_chat_turns (created_at);
