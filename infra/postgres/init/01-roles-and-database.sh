#!/bin/bash
# First-run initialisation for the local ResolveAI databases.
# Runs automatically ONLY when the Postgres data volume is empty
# (reset with: docker compose down -v).
#
# Creates the least-privilege role model from docs/DATABASE_DESIGN.md §5:
#   resolveai_owner : owns the databases and schema; runs migrations.
#   resolveai_app   : used by the API and worker. Not superuser, no BYPASSRLS, cannot create
#                     objects. Gets table privileges only through default privileges on objects
#                     created by resolveai_owner.
# Then configures two databases with the same setup:
#   resolveai       : development data
#   resolveai_test  : automated tests (tests refuse to run against a database not ending in _test)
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
SQL

lib="$(dirname "${BASH_SOURCE[0]}")/lib/configure-database.sh"
bash "$lib" resolveai
bash "$lib" resolveai_test

echo "resolveai: roles and databases initialised"
