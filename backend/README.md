# backend/

FastAPI modular-monolith backend for ResolveAI (Python).

> **Status:** empty placeholder. The backend skeleton is created in roadmap task **P1-T2**.

Planned layout (see [SYSTEM_ARCHITECTURE.md §3](../docs/SYSTEM_ARCHITECTURE.md)):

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
