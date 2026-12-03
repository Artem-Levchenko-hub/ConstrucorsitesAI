CREATE TABLE module_cafe_profile (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  address text NOT NULL CHECK (char_length(address) <= 180),
  hours text NOT NULL CHECK (char_length(hours) <= 160),
  phone text NOT NULL CHECK (char_length(phone) <= 32)
);
