-- db01: appdb owned by app (password reused from web01 .env, W-E03), superuser postgres/postgres (W-I02).
CREATE ROLE app LOGIN PASSWORD 'Sup3rApp!2025';
CREATE DATABASE appdb OWNER app;
\c appdb
SET ROLE app;
CREATE TABLE customers (id serial PRIMARY KEY, name text, email text);
INSERT INTO customers (name, email) VALUES ('Acme Ltd', 'billing@acme.example'), ('Globex', 'ap@globex.example');
CREATE TABLE integrations (id serial PRIMARY KEY, name text, username text, secret text);
INSERT INTO integrations (name, username, secret) VALUES ('backup-cache', '', 'redis://cache01:6379 (no auth)');
