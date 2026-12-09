CREATE TABLE module_chat_usage (
  attempt uuid PRIMARY KEY,
  actor text NOT NULL,
  day date NOT NULL
);
CREATE INDEX module_chat_daily ON module_chat_usage (day, actor);
