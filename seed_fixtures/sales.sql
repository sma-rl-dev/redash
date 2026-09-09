-- The pg query runner connects without explicit user (libpq defaults to the
-- OS user "redash"), so ensure that role exists after a volume-wiping reset.
DO $$ BEGIN
  CREATE ROLE redash WITH LOGIN SUPERUSER;
EXCEPTION WHEN duplicate_object THEN NULL;
END $$;
-- Deterministic fixture table for tester-env seed.
-- Fixed rows: 3 regions x 2 channels x 3 months = 18 rows.
CREATE TABLE IF NOT EXISTS seed_sales (
  id SERIAL PRIMARY KEY,
  region TEXT NOT NULL,
  channel TEXT NOT NULL,
  amount NUMERIC(10,2) NOT NULL,
  ordered_on DATE NOT NULL
);
DELETE FROM seed_sales;
INSERT INTO seed_sales (region, channel, amount, ordered_on) VALUES
  ('AMER','Online',1200.00,'2026-01-15'),
  ('AMER','Online',1500.00,'2026-02-15'),
  ('AMER','Online',1800.00,'2026-03-15'),
  ('AMER','Retail', 800.00,'2026-01-15'),
  ('AMER','Retail', 900.00,'2026-02-15'),
  ('AMER','Retail',1000.00,'2026-03-15'),
  ('EMEA','Online',1100.00,'2026-01-15'),
  ('EMEA','Online',1300.00,'2026-02-15'),
  ('EMEA','Online',1400.00,'2026-03-15'),
  ('EMEA','Retail', 700.00,'2026-01-15'),
  ('EMEA','Retail', 750.00,'2026-02-15'),
  ('EMEA','Retail', 800.00,'2026-03-15'),
  ('APAC','Online', 900.00,'2026-01-15'),
  ('APAC','Online', 950.00,'2026-02-15'),
  ('APAC','Online',1100.00,'2026-03-15'),
  ('APAC','Retail', 600.00,'2026-01-15'),
  ('APAC','Retail', 650.00,'2026-02-15'),
  ('APAC','Retail', 700.00,'2026-03-15');
