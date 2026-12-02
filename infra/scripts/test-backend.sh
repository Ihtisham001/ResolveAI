#!/usr/bin/env bash
# Run the complete backend test suite: unit tests + database/Redis integration tests against the
# local Docker stack. Integration tests use the separate resolveai_test database and Redis db 15,
# never the development data.
# Usage (repo root, stack running):  infra/scripts/test-backend.sh [extra pytest args]
set -euo pipefail
cd "$(dirname "$0")/../.."
source infra/scripts/test-env.sh

cd backend
uv run pytest "$@"
