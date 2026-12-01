#!/bin/bash
# First-run initialisation for the local ResolveAI database.
# Runs automatically ONLY when the Postgres data volume is empty
# (reset with: docker compose down -v).
#
# Creates the least-privilege role model from docs/DATABASE_DESIGN.md §5:
#   resolveai_owner : owns the database and schema; runs migrations.
#   resolveai_app   : used by the API and worker. Not superuser, no BYPASSRLS, cannot create
#                     objects. Gets table privileges only through default privileges on objects
#                     created by resolveai_owner.
set -euo pipefail

: "${RESOLVEAI_DB_OWNER_PASSWORD:?RESOLVEAI_DB_OWNER_PASSWORD is required}"
: "${RESOLVEAI_DB_APP_PASSWORD:?RESOLVEAI_DB_APP_PASSWORD is required}"

# Passwords are passed as psql variables (:'name'), so they are quoted safely and never echoed.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
     -v owner_pw="$RESOLVEAI_DB_OWNER_PASSWORD" -v app_pw="$RESOLVEAI_DB_APP_PASSWORD" <<'SQL'
CREATE ROLE resolveai_owner WITH LOGIN PASSWORD :'owner_pw'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE resolveai_app WITH LOGIN PASSWORD :'app_pw'
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT;
CREATE DATABASE resolveai OWNER resolveai_owner ENCODING 'UTF8' TEMPLATE template0;
REVOKE ALL ON DATABASE resolveai FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE resolveai TO resolveai_app;
SQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname resolveai <<'SQL'
-- Extensions need superuser here; on Neon the database owner can create them.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

-- The schema belongs to the owner role; the app role may use it but not create objects in it.
ALTER SCHEMA public OWNER TO resolveai_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO resolveai_app;

-- Every table/sequence later created by migrations (as resolveai_owner) is usable by the app.
-- Append-only tables (ticket_events, audit_logs) will REVOKE UPDATE/DELETE in their migrations.
ALTER DEFAULT PRIVILEGES FOR ROLE resolveai_owner IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO resolveai_app;
ALTER DEFAULT PRIVILEGES FOR ROLE resolveai_owner IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO resolveai_app;
SQL

echo "resolveai: roles, database, extensions and privileges initialised"
