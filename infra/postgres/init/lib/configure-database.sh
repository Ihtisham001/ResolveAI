#!/bin/bash
# Idempotently create and configure ONE ResolveAI database for the existing roles.
# Usage (as the postgres superuser, inside the db container):
#   configure-database.sh <database_name>
# Safe to re-run: existing databases, extensions and grants are left as they are, and no data is
# touched. Called by 01-roles-and-database.sh on first start and by infra/scripts/ensure-test-db.sh.
# (The Postgres entrypoint ignores sub-directories of /docker-entrypoint-initdb.d, so this helper
# is never run on its own.)
set -euo pipefail

db_name="${1:?database name required}"
if [[ ! "$db_name" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
  echo "invalid database name: $db_name" >&2; exit 1
fi
superuser="${POSTGRES_USER:-postgres}"

exists=$(psql -v ON_ERROR_STOP=1 -U "$superuser" -d postgres -tAX \
  -c "SELECT 1 FROM pg_database WHERE datname = '$db_name'")
if [[ "$exists" != "1" ]]; then
  psql -v ON_ERROR_STOP=1 -U "$superuser" -d postgres \
    -c "CREATE DATABASE $db_name OWNER resolveai_owner ENCODING 'UTF8' TEMPLATE template0"
fi

psql -v ON_ERROR_STOP=1 -U "$superuser" -d postgres <<SQL
REVOKE ALL ON DATABASE $db_name FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE $db_name TO resolveai_app;
SQL

psql -v ON_ERROR_STOP=1 -U "$superuser" -d "$db_name" <<'SQL'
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

echo "resolveai: database '$db_name' configured"
