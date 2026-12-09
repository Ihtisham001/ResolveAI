#!/usr/bin/env bash
# Knowledge base retrieval evaluation (P7-T3) against the isolated test database of the running
# Docker stack. Needs the released models (cd backend && uv run python -m ml_runtime.fetch) and a
# migrated test database (any run of infra/scripts/test-backend.sh migrates it).
# Usage (repo root):  infra/scripts/kb-eval.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
source infra/scripts/test-env.sh
cd backend
uv run python -m tests.evaluation.kb_retrieval
