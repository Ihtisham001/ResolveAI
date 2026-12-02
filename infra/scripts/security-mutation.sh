#!/usr/bin/env bash
# Security mutation testing (P2-T6): apply each deliberately weakened control from
# backend/tests/integration/security/mutants/ to a temporary copy of backend/ and check that the
# security harness fails. The working tree is never modified. See security_mutation.py.
# Usage (repo root, stack running):  infra/scripts/security-mutation.sh [--only NAME ...]
set -euo pipefail
cd "$(dirname "$0")/../.."
source infra/scripts/test-env.sh

(cd backend && uv sync --frozen --quiet)
python3 -I infra/scripts/security_mutation.py --python "$PWD/backend/.venv/bin/python" "$@"
