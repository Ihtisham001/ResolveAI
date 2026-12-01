#!/usr/bin/env bash
# Create/configure the resolveai_test database on an EXISTING local data volume.
# (Fresh volumes get it automatically from the init script.) Idempotent and non-destructive:
# it never drops or modifies existing data.
# Usage (repo root, stack running):  infra/scripts/ensure-test-db.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
docker compose exec -T -e PGOPTIONS="-c client_min_messages=warning" db bash /docker-entrypoint-initdb.d/lib/configure-database.sh resolveai_test
