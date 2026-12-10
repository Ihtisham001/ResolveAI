# Contributing to ResolveAI

ResolveAI is developed task by task against the [development roadmap](docs/DEVELOPMENT_ROADMAP.md).
These conventions keep the history readable and the project honest.

## Task workflow

Every roadmap task (`P<phase>-T<n>`) follows the same steps:

1. **Explain** the task and its purpose.
2. **Identify** files to create or modify.
3. **Describe** the implementation approach.
4. **Implement** only that task.
5. **Test.** Run the relevant tests. A task is not done until they pass.
6. **Report** the results, including failures.
7. **Update documentation** if architecture or behaviour changed.
8. **Summarise** what is complete and what remains.

The next task starts only after the current one is reviewed and approved.

## Branches and pull requests

- `main` is always in a working state. No direct commits for task work.
- One branch per task: `<type>/p<phase>-t<n>-<short-description>`, e.g. `feat/p2-t3-auth-endpoints`.
- Each task is merged through a pull request that links its roadmap task ID and lists the tests run.

## Commit messages

[Conventional Commits](https://www.conventionalcommits.org/):

```
<type>(<optional scope>): <summary in imperative mood>
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, `build`, `perf`, `ml` (model training/evaluation changes).

Examples: `feat(tickets): add status transition validation` · `ml(classifier): add Linear SVM comparison`.

## Honesty rules

- Never describe a planned feature as implemented. The README separates the two.
- Never commit fabricated test results or model metrics. Every reported number must be produced by a committed script.
- A rule-based component is never presented as a trained model.

## Security

- Never commit `.env` files, keys, tokens, passwords or real customer data. Only `.env.example` with placeholder values is committed.
- Datasets and trained model artifacts are not committed. They are downloaded or published as release assets.
- Report security issues privately to the repository owner rather than opening a public issue.

## Code style (applies once code exists)

- Python: Ruff (lint + format), mypy, pytest.
- TypeScript: ESLint, Prettier, `strict` mode, Vitest, Playwright.
- Editor settings are defined in `.editorconfig`.

## Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on every pull request to `main` and
every push to `main`. A pull request should only be merged when all six jobs are green, and,
when it ran, the security mutation workflow below as well.

| Job | What it runs | Reproduce locally (repo root) |
|---|---|---|
| **Backend** | `uv sync --frozen`, `ruff check`, `ruff format --check`, `mypy app tests migrations ml_runtime` (strict), then the full Docker Compose stack, `infra/scripts/test-backend.sh` (unit + integration on the isolated `resolveai_test` database and Redis db 15) and `infra/scripts/check-stack.sh` | `cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app tests migrations ml_runtime && cd ..`, then `docker compose up -d --build --wait`, `infra/scripts/test-backend.sh`, `infra/scripts/check-stack.sh` |
| **ML** | `uv sync --frozen`, `ruff check`, `ruff format --check`, `pytest` in `ml/` (offline; datasets are never downloaded in CI) | `cd ml && uv sync --frozen && uv run ruff check . && uv run ruff format --check . && uv run pytest` |
| **ML runtime** | `uv sync --frozen` in `backend/`, `python -m ml_runtime.fetch` (the release assets named in `backend/ml_runtime/models.lock.json`, sha256 checked), then `tests/test_ml_runtime.py` with `RESOLVEAI_REQUIRE_MODELS=1`: identical predictions to the offline pipeline and macro-F1 floors on the committed parity rows | `cd backend && uv run python -m ml_runtime.fetch && RESOLVEAI_REQUIRE_MODELS=1 uv run pytest tests/test_ml_runtime.py` |
| **Frontend** | `pnpm install --frozen-lockfile`, `pnpm check` (ESLint, typecheck, Prettier, Vitest, production build) on Node.js 24 | `cd frontend && pnpm install --frozen-lockfile && pnpm check` |
| **E2E** | The API and its dependencies via Docker Compose (random secrets, auth rate limit raised to 10000 in the throwaway `.env` only), `pnpm install --frozen-lockfile`, Playwright Chromium, `pnpm build`, `pnpm e2e` against `next start`. On failure: Playwright report/traces uploaded (3-day retention) and service logs printed; the stack is always removed (`down -v`) | See [frontend/README.md](frontend/README.md#end-to-end-tests) |
| **Secret scan** | gitleaks 8.30.1 over the full git history, default rules, values redacted | `gitleaks git --redact --no-banner .` (e.g. `brew install gitleaks`) |

A second workflow, [`.github/workflows/security-mutation.yml`](.github/workflows/security-mutation.yml),
runs security mutation testing (P2-T6) on pull requests that touch the backend, the security
harness or its scripts, every Monday, and on demand (Actions tab, "Run workflow"). It applies each
weakened control in `backend/tests/integration/security/mutants/` to a temporary copy of the
backend and fails unless the harness catches every one. Reproduce locally (stack running):
`infra/scripts/security-mutation.sh`.

A third workflow, [`.github/workflows/dependency-audit.yml`](.github/workflows/dependency-audit.yml)
(Phase 12), checks the locked dependencies for known vulnerabilities on PRs that change a lockfile,
on main, every Monday and on demand. Locally: in `backend/`,
`uv export --frozen --no-hashes --no-emit-project --format requirements-txt > /tmp/req.txt && uvx --from pip-audit==2.10.1 pip-audit -r /tmp/req.txt --no-deps --disable-pip --strict`;
in `frontend/`, `pnpm audit --prod --audit-level moderate`.

How CI provides the stack: it copies `.env.example` to `.env` and replaces the three passwords
with random values generated for that run (masked in logs). No repository secrets are used.
The backend and E2E jobs therefore use the same Compose file, init scripts and test scripts as a
developer machine, not a separate CI-only database setup. The E2E job also appends
`RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE=10000` to its `.env`; the default (10) is unchanged everywhere
else.

**Backend API changes and the frontend types.** The frontend's TypeScript API types are generated
from a committed snapshot of the backend's OpenAPI document. After changing an endpoint or schema,
run `infra/scripts/export-openapi.sh` (repo root, no services needed) and commit the regenerated
`frontend/src/lib/api/openapi.json` and `schema.d.ts`. Otherwise the Backend job
(`test_openapi_snapshot.py`) and the Frontend job (`pnpm api:types:check`) fail.

Workflow rules (keep them when editing the workflow):
- Triggers are `pull_request` and `push` only. Never `pull_request_target`.
- The token is read-only (`permissions: contents: read`). Grant more per job only if needed, and explain why.
- Third-party actions are pinned to a full commit SHA, with the tag in a comment.
- Every job has a `timeout-minutes`.
- Lint workflow changes with [actionlint](https://github.com/rhysd/actionlint) and
  [zizmor](https://github.com/zizmorcore/zizmor): `actionlint && zizmor --offline .github/workflows`.

