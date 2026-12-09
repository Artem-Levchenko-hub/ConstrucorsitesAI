CREATE TABLE module_pickup_policy (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  scheduled boolean NOT NULL DEFAULT false,
  lead_minutes integer NOT NULL DEFAULT 30 CHECK (lead_minutes BETWEEN 0 AND 1440)
);
