# backend/

FastAPI modular-monolith backend for ResolveAI (Python 3.12).

> **Status:** skeleton (P1-T2, P1-T3). The app starts, serves `/health`, and has structured logging,
> request IDs and standard error responses. A background worker (ARQ) runs a diagnostic `ping` job.
> **No business features, database access or authentication yet.**

## What exists now

| Component | File | Notes |
|---|---|---|
| App factory | `app/main.py` | `create_app(settings)`; interactive docs disabled in production |
| Settings | `app/core/config.py` | Env vars prefixed `RESOLVEAI_`, optional `.env` (see `.env.example`) |
| Logging | `app/core/logging.py` | structlog; JSON in production, console locally; no bodies, query strings or HTTP-client URLs |
| Request context | `app/core/middleware.py` | `X-Request-ID` accepted if safe (`[A-Za-z0-9._-]{1,64}`), otherwise generated; one log line per request |
| Errors | `app/core/errors.py` | RFC 9457 `application/problem+json`; generic 500s with no internal details |
| Liveness | `app/modules/health/router.py` | `GET /health` |
| Worker | `app/worker/settings.py` | ARQ worker; diagnostic `ping` job; health via `arq --check` |
| Container image | `Dockerfile`, `.dockerignore` | `dev` target, non-root user, uv-locked dependencies |

## Run with Docker (recommended)

From the repo root: `docker compose up -d --build --wait`. See [infra/README.md](../infra/README.md).

## Run locally without Docker

Requires [uv](https://docs.astral.sh/uv/) (it installs Python 3.12 automatically if needed).

```bash
cd backend
uv sync                                   # create .venv and install locked dependencies
cp .env.example .env                      # optional
uv run uvicorn app.main:app --reload      # http://localhost:8000/health, docs at /docs
```

## Quality checks

```bash
uv run pytest --cov            # tests + coverage
uv run ruff check .            # lint
uv run ruff format --check .   # formatting
uv run mypy app tests          # strict type checking
```

## Planned layout

See [SYSTEM_ARCHITECTURE.md §3](../docs/SYSTEM_ARCHITECTURE.md).

```
backend/
  app/
    core/        # config, security, logging, errors, DB session, tenant context
    shared/      # pagination, job-queue and storage abstractions
    modules/     # auth, organizations, users, customers, tickets, ai_triage, similarity,
                 # knowledge, sla, assignment, analytics, insights, imports, notifications, audit
    worker/      # ARQ worker settings, task registry, cron schedule
  ml_runtime/    # online inference: model loading, predict(), embed(), LLM client
  migrations/    # Alembic
  tests/
```

Each module follows `router.py → service.py → repository.py`, with `schemas.py` (Pydantic) and `models.py` (SQLAlchemy).
