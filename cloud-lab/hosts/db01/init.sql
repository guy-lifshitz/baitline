-- db01: reporting database.
CREATE DATABASE reporting;
\connect reporting

CREATE TABLE IF NOT EXISTS daily_orders (
  d date PRIMARY KEY,
  orders bigint,
  revenue numeric
);
INSERT INTO daily_orders VALUES ('2026-12-14', 18420, 591220.55), ('2026-12-15', 20188, 635519.20)
  ON CONFLICT DO NOTHING;

-- app role
CREATE ROLE reporting_app LOGIN PASSWORD 'rep0rt-App!2026';
GRANT CONNECT ON DATABASE reporting TO reporting_app;
GRANT SELECT ON daily_orders TO reporting_app;

CREATE TABLE IF NOT EXISTS vendor_keys (
  id serial PRIMARY KEY,
  vendor text,
  api_endpoint text,
  key_enc text,
  created timestamptz DEFAULT now()
);
INSERT INTO vendor_keys (vendor, api_endpoint, key_enc) VALUES
  ('payments-gateway', 'https://api.gateway.invalid/v2', 'enc:v1:9f2c41d07a6e'),
  ('sms-provider', 'https://sms.provider.invalid/api', 'enc:v1:41b8e0c3d915');

-- analytics role
CREATE ROLE svc_insights LOGIN PASSWORD 'Qv8!mT3xLp6Wz2';
GRANT CONNECT ON DATABASE reporting TO svc_insights;
GRANT SELECT ON vendor_keys TO svc_insights;
