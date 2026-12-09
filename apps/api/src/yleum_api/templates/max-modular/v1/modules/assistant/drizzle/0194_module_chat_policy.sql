CREATE TABLE module_chat_policy (
  id integer PRIMARY KEY CHECK (id = 1),
  knowledge text NOT NULL DEFAULT '' CHECK (char_length(knowledge) <= 8000),
  days integer NOT NULL DEFAULT 30 CHECK (days IN (1, 7, 30, 90)),
  daily integer CHECK (daily BETWEEN 0 AND 1000000),
  personal integer CHECK (personal BETWEEN 0 AND 1000000),
  revision integer NOT NULL DEFAULT 1
);
