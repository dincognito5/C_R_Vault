-- C&R Vault — database role for the web application
--
-- Run by the db-init service (db/init-app-role.sh) as the database superuser
-- on every `docker compose up`, before the web app starts. Idempotent.
--
-- The web app connects as an ordinary role (no SUPERUSER, CREATEDB,
-- CREATEROLE, REPLICATION or BYPASSRLS) that owns the application's tables,
-- so it can do everything C&R Vault needs (including backup and restore of
-- its own data), but a compromised web app can't use superuser-only features
-- such as COPY ... TO PROGRAM to run commands in the database container.
--
-- psql variables (set by init-app-role.sh): app_user, app_password.
-- Copyright 2026 dincognito5 — PolyForm Noncommercial License 1.0.0

-- 1. The role: create it if missing, then (re)set its attributes and password.
SELECT format('CREATE ROLE %I LOGIN', :'app_user')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'app_user') \gexec

ALTER ROLE :"app_user" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';

-- 2. What it may do: connect, use temp tables, create objects in public.
GRANT CONNECT, TEMPORARY ON DATABASE :"DBNAME" TO :"app_user";
GRANT USAGE, CREATE ON SCHEMA public TO :"app_user";

-- 3. Ownership of the app's existing objects (installs from before v1.8.0,
--    where everything was created by the superuser). Tables first: that also
--    moves the sequences that belong to their id columns.
SELECT format('ALTER TABLE %I.%I OWNER TO %I', schemaname, tablename, :'app_user')
  FROM pg_tables
 WHERE schemaname = 'public' AND tableowner <> :'app_user' \gexec

SELECT format('ALTER SEQUENCE %I.%I OWNER TO %I', schemaname, sequencename, :'app_user')
  FROM pg_sequences
 WHERE schemaname = 'public' AND sequenceowner <> :'app_user' \gexec

SELECT format('ALTER VIEW %I.%I OWNER TO %I', schemaname, viewname, :'app_user')
  FROM pg_views
 WHERE schemaname = 'public' AND viewowner <> :'app_user' \gexec

-- Enum and domain types (firearmtype, acquisitiontype, ...).
SELECT format('ALTER TYPE %I.%I OWNER TO %I', n.nspname, t.typname, :'app_user')
  FROM pg_type t
  JOIN pg_namespace n ON n.oid = t.typnamespace
 WHERE n.nspname = 'public' AND t.typtype IN ('e', 'd')
   AND pg_get_userbyid(t.typowner) <> :'app_user' \gexec
