#!/usr/bin/env bash
# Reply assistant evaluation by automatic checks (P7-T4) against the isolated test database of the
# running Docker stack, with a local model in Ollama (ollama pull qwen2.5:7b; ollama serve).
# Needs the released models (cd backend && uv run python -m ml_runtime.fetch). About 10 minutes.
# Usage (repo root):  infra/scripts/rag-eval.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
source infra/scripts/test-env.sh
cd backend
uv run python -m tests.evaluation.rag_generation
