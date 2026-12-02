#!/usr/bin/env bash
# Regenerate the frontend's API types after a backend API change (P2-T7.3):
#   1. backend: write frontend/src/lib/api/openapi.json (built from default settings only, so the
#      local .env never leaks in; see backend/tests/openapi_snapshot.py);
#   2. frontend: regenerate frontend/src/lib/api/schema.d.ts from it (openapi-typescript).
# Commit both files. CI fails while either is stale (backend test_openapi_snapshot.py and the
# frontend `pnpm api:types:check` step of `pnpm check`). Needs no running services.
# Usage (repo root):  infra/scripts/export-openapi.sh
set -euo pipefail
cd "$(dirname "$0")/../.."

(cd backend && uv run python -m tests.openapi_snapshot --write)
(cd frontend && pnpm api:types)
