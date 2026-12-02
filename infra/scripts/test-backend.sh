#!/usr/bin/env bash
# Run the complete backend test suite: unit tests + database/Redis integration tests against the
# local Docker stack. Integration tests use the separate resolveai_test database and Redis db 15,
# never the development data.
# Usage (repo root, stack running):  infra/scripts/test-backend.sh [extra pytest args]
set -euo pipefail
cd "$(dirname "$0")/../.."
if [[ ! -f .env ]]; then echo "error: .env not found (cp .env.example .env)" >&2; exit 1; fi
set -a; source .env; set +a

infra/scripts/ensure-test-db.sh >/dev/null

db_port="${RESOLVEAI_DB_PORT:-5442}"
export RESOLVEAI_TEST_DATABASE_URL="postgresql+psycopg://resolveai_app:${RESOLVEAI_DB_APP_PASSWORD}@127.0.0.1:${db_port}/resolveai_test"
export RESOLVEAI_TEST_MIGRATION_DATABASE_URL="postgresql+psycopg://resolveai_owner:${RESOLVEAI_DB_OWNER_PASSWORD}@127.0.0.1:${db_port}/resolveai_test"
export RESOLVEAI_TEST_REDIS_URL="redis://127.0.0.1:${RESOLVEAI_REDIS_PORT:-6380}/15"
# Mailpit (dev mail catcher): SMTP to send, HTTP API to read what arrived.
export RESOLVEAI_TEST_SMTP_PORT="${RESOLVEAI_MAILPIT_SMTP_PORT:-1025}"
export RESOLVEAI_TEST_MAILPIT_URL="http://127.0.0.1:${RESOLVEAI_MAILPIT_UI_PORT:-8025}"
# Fail (instead of skip) if the integration tests cannot run.
export RESOLVEAI_REQUIRE_INTEGRATION_TESTS=1

cd backend
uv run pytest "$@"
