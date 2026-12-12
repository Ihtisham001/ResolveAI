# backend/

FastAPI modular-monolith backend for ResolveAI (Python 3.12).

> **Status:** Phases 1–4 complete. Foundation (P1), identity, authentication, RBAC and tenant
> context (P2), ticket management with search, attachments and feedback (P3), and the agent
> features of Phase 4: assignment and escalation, the customer profile and in-app notifications.
> The ML runtime and AI features start in Phase 5.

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
| Database | `app/core/database.py` | Async engine + pool, `DbSession` request dependency, `Base` with naming convention |
| Organisation scoping | `app/core/tenancy.py` | `bind_tenant()`, per-transaction `app.org_id`, RLS policy template |
| Readiness | `app/modules/health/router.py` | `GET /health/ready`: database + Redis |
| Migrations | `alembic.ini`, `migrations/` | Async Alembic, owner role only; `0001` baseline, `0002` identity & tenancy, `0003` tickets (categories, sequences, tickets, messages, events, attachments, feedback, notifications), `0004` customer category source, `0005` ticket list indexes, `0006` every attachment belongs to a message |
| Identity schema (P2-T1) | `app/modules/{organizations,users,customers,auth,audit}/models.py`, `app/models.py` | Organisations, RBAC, users, customers, sessions, invitations, audit log; see below |
| IDs | `app/core/ids.py` | `uuid7()`: time-ordered random UUIDv7 primary keys |
| Authentication core (P2-T2) | `app/modules/auth/{passwords,tokens,throttle,service}.py` | Argon2id, HS256 access JWT, refresh rotation with reuse detection, login throttling |
| Permissions and tenant context (P2-T4) | `app/modules/auth/{dependencies,permissions}.py`, `app/core/repository.py`, `TenantContext` in `app/core/tenancy.py` | `require()`, `CurrentContext`, `TenantDb`, `TenantRepository`; see below |
| Invitations and user management (P2-T5) | `app/modules/users/{router,service,repository,schemas}.py`, `app/modules/auth/invitations.py`, `app/core/{mailer,pagination}.py` | see below |
| Auth endpoints (P2-T3) | `app/modules/auth/{router,registration,schemas,password_policy,rate_limit}.py`, `app/core/client_ip.py` | signup, register, login, refresh, logout, me; see below |
| Tickets (P3-T2 to P3-T6, P4-T2, P4-T3) | `app/modules/tickets/{router,service,repository,state_machine,search,views,schemas}.py` | Customer (`/portal/...`) and staff (`/tickets`) routes, status state machine, `If-Match` optimistic locking, events, internal notes, search and sorting, feedback, assignment and escalation |
| Attachments (P3-T5) | `app/modules/tickets/{attachments,uploads}.py`, `app/core/storage.py` | Streaming validation (signature, extension, type, size), local-disk storage with organisation-scoped random keys, downloads with the message's visibility |
| Customer profile (P4-T3b) | `app/modules/customers/{router,service,schemas}.py` | `GET /customers/{id}`: contact details, ticket counts, past CSAT |
| Notifications (P4-T4) | `app/modules/notifications/{router,service,repository,schemas}.py` | The caller's own notifications, unread count, mark read |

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

## Database sessions and transactions

Use the `DbSession` dependency in endpoints:

```python
from app.core.database import DbSession


@router.post("/things")
async def create_thing(session: DbSession) -> ...:
    session.add(...)  # no explicit commit needed
```

- **One request = one transaction.** If the endpoint returns normally, the session commits
  **before** the response is sent (`Depends(..., scope="function")`). A failed commit therefore
  produces an error response, never a false `200`.
- **Any exception rolls back**, including `HTTPException` and domain errors.
- Connections come from a pool (`RESOLVEAI_DB_POOL_SIZE` = 5, `RESOLVEAI_DB_MAX_OVERFLOW` = 5,
  pre-ping on checkout, recycled every 30 min) and are rolled back when returned to it.
- The runtime URL (`RESOLVEAI_DATABASE_URL`) uses the `resolveai_app` role. Database URLs are
  `SecretStr` settings, so passwords never appear in logs or reprs.
- **No data values in logs.** Both the application engine and the Alembic migration engine set
  `hide_parameters=True`, so bound values never appear in exception messages or SQL logs. Unhandled database errors are logged as structured fields
  (`sqlstate`, `db_error`, `constraint`, `table`, `column`, `sql` with placeholders, `stack`), never
  as raw exception text. PostgreSQL messages can quote values, e.g.
  `DETAIL: Key (email)=(...) already exists`. Example log entry:
  `{"event": "unhandled_exception", "sqlstate": "23505", "constraint": "uq_users_email", ...}`.

## Organisation context (multi-tenancy)

```python
from app.core.tenancy import bind_tenant

bind_tenant(session, organization_id)  # before the first query of the request
```

- At the start of **every** transaction, a session hook runs
  `SELECT set_config('app.org_id', :org, true)`. The `true` makes it transaction-local, exactly like
  `SET LOCAL`, but as a bound parameter. With no organisation bound, it sets `''`.
- Row-Level Security policies (template: `tenant_rls_statements(table)`) compare
  `organization_id` with that setting. An empty setting matches **no rows** (fail closed).
- The value disappears at commit or rollback, and pooled connections are rolled back on return,
  so a reused connection never carries a previous request's organisation. Integration tests prove
  this on the same physical connection, after rollbacks, and with 40 concurrent sessions on 3
  connections.
- `bind_tenant()` refuses to change the organisation in the middle of a transaction.
- **One session = one organisation.** A session bound to one organisation can never be re-bound
  to another, even after a commit. Objects already loaded stay cached in the session
  (`expire_on_commit=False`) and could be returned without a query, bypassing RLS. Use a new
  session per organisation (per request, per job).
- Authenticated endpoints get a session already bound to the caller's organisation from the
  `TenantDb` dependency (P2-T4, below). Requests without one run with no organisation.

## Identity and tenancy schema (P2-T1)

Migration `0002` creates the tables below. The migration is the source of truth (RLS, grants,
triggers and functions cannot be expressed in the ORM). `test_orm_models_match_the_migrated_schema`
(in `tests/integration/test_identity_schema.py`) fails if the models and the database diverge.

| Table | Tenant scope (RLS) | App role may | Notes |
|---|---|---|---|
| `organizations` | its own row (`id = app.org_id`) | SELECT, INSERT, UPDATE | slug: lowercase `[a-z0-9-]{3,40}`, unique (citext) |
| `permissions` | global, no RLS | SELECT | seeded catalogue (19 keys) |
| `roles` | system roles + own organisation's | SELECT | 3 seeded system roles: customer, agent, admin |
| `role_permissions` | follows `roles` | SELECT | seeded matrix from SECURITY_DESIGN.md §3 |
| `users` | own organisation | SELECT, INSERT, UPDATE | soft delete (`status`); Argon2id hash only; `permissions_version` for the JWT `pv` claim |
| `customers` | own organisation | all four | optional login (`user_id`, same organisation) |
| `auth_sessions` | own organisation | all four | `refresh_token_hash` = 32-byte SHA-256, never the token |
| `invitations` | own organisation | all four | `token_hash` = 32-byte SHA-256, expiry, single use |
| `audit_logs` | read own organisation; insert own or NULL (pre-auth) | SELECT, INSERT | append-only; no credential-like keys in `metadata` |

Rules for code that uses these tables (P2-T2 onwards):

- **Before login, resolve the organisation, then bind it.** RLS hides every row until an
  organisation is bound. Three SECURITY DEFINER functions return only an organisation id:
  `auth_resolve_organization(slug)` (→ id, name), `auth_resolve_session_organization(refresh_token_hash)`
  and `auth_resolve_invitation_organization(token_hash)`. Call one, `bind_tenant()` the result in a
  fresh session, then do everything else under RLS.
- **Creating an organisation:** generate the id with `uuid7()`, `bind_tenant()` it, then insert the
  organisation and its first admin in the same transaction.
- **Role assignment:** a user's or invitation's role must be a system role or a role of the same
  organisation (enforced by a trigger; another organisation's role is rejected).
- **Hashes, not secrets:** store `sha256(token)` (32 bytes) for refresh and invitation tokens; the
  database rejects anything else. Password hashes must be Argon2id PHC strings.
- **Audit log:** never put credentials, tokens or message bodies in `metadata`. Keys that look like
  credentials are rejected by a CHECK constraint as a backstop.

## Authentication core (P2-T2)

`AuthService(database, settings, redis=...)` provides `authenticate()`, `refresh()`, `logout()` and
`revoke_all_sessions()`. The HTTP endpoints are described below. Details and the security reasoning:
[SECURITY_DESIGN.md §2.1](../docs/SECURITY_DESIGN.md).

| Setting (`RESOLVEAI_…`) | Default | Notes |
|---|---|---|
| `JWT_SECRET` | none | ≥ 32 bytes (`openssl rand -hex 32`); required in production; the `.env.example` `change-me` placeholder is rejected |
| `JWT_ISSUER` / `JWT_AUDIENCE` | `resolveai-api` / `resolveai` | |
| `ACCESS_TOKEN_TTL_SECONDS` | 900 | 60–3600 |
| `REFRESH_TOKEN_TTL_SECONDS` / `REFRESH_SESSION_MAX_SECONDS` | 7 days / 30 days | sliding / absolute cap |
| `ARGON2_MEMORY_COST_KIB` / `ARGON2_TIME_COST` / `ARGON2_PARALLELISM` | 65536 / 3 / 4 | floor 19456 / 2 / 1 (OWASP) |
| `LOGIN_ACCOUNT_MAX_FAILURES` / `LOGIN_IP_MAX_FAILURES` | 5 / 20 | per `LOGIN_FAILURE_WINDOW_SECONDS` (900) |
| `LOGIN_BLOCK_BASE_SECONDS` / `LOGIN_BLOCK_MAX_SECONDS` | 30 / 900 | exponential backoff, always expires |

Rules for callers (P2-T3 onwards):

- Map `InvalidCredentialsError` / `InvalidSessionError` to their 401 responses unchanged; never add
  detail. Map `LoginThrottledError` to 429 with `Retry-After: retry_after_seconds`.
- Pass the real client IP (from the trusted proxy configuration, not a raw header).
- The refresh token goes only into the httpOnly cookie; never log it or return it in a body.
- Refreshes must be single-flight per client: two concurrent refreshes with the same token are
  treated as token reuse and log the session out.

## Auth endpoints (P2-T3)

All under `/api/v1/auth`. Security reasoning: [SECURITY_DESIGN.md §2.2](../docs/SECURITY_DESIGN.md).

| Method | Path | Auth | Result |
|---|---|---|---|
| POST | `/organizations` | public | 201: new organisation + admin, tokens (404 if signup is disabled) |
| POST | `/register` | public | 201: customer account on `org_slug`, tokens (409 if the email exists) |
| POST | `/login` | public | 200: tokens; 401 generic failure; 429 + `Retry-After` when throttled |
| POST | `/refresh` | refresh cookie + `X-Requested-With: XMLHttpRequest` | 200: rotated cookie + new access token |
| POST | `/logout` | refresh cookie + `X-Requested-With: XMLHttpRequest` | 204, always; clears the cookie |
| GET | `/me` | `Authorization: Bearer …` | user, organisation, role, permission keys |

"Tokens" = `{access_token, token_type, expires_in, user_id, organization_id}` in the body and the
refresh token in the httpOnly `resolveai_refresh` cookie. Without a database and `JWT_SECRET` the
endpoints answer 503.

| Setting (`RESOLVEAI_…`) | Default | Notes |
|---|---|---|
| `ORG_SIGNUP_ENABLED` | true | turn off on the hosted demo (D-10) |
| `REFRESH_COOKIE_SECURE` | automatic | Secure except `environment=local`; cannot be false in production |
| `TRUSTED_PROXIES` | empty | comma-separated IPs/CIDRs allowed to set `X-Forwarded-For`; **must include the Next.js server when it proxies `/api`** |
| `AUTH_RATE_LIMIT_PER_MINUTE` | 10 | per client IP, all public auth endpoints |

The API container gets `JWT_SECRET`; the worker deliberately does not.

## Permissions, tenant context and repositories (P2-T4)

How every authenticated endpoint from Phase 3 onwards is written:

```python
from app.core.repository import TenantRepository
from app.modules.auth.dependencies import CurrentContext, TenantDb, require


class TicketRepository(TenantRepository[Ticket]):
    model = Ticket

    async def open_for_customer(self, customer_id: UUID) -> list[Ticket]:
        return list(await self._all(self._select().where(Ticket.customer_id == customer_id)))


@router.get("/tickets/{ticket_id}", dependencies=[require("tickets.read.all")])
async def get_ticket(ticket_id: UUID, context: CurrentContext, db: TenantDb) -> TicketOut:
    return await TicketService(TicketRepository(db, context)).get(ticket_id)
```

| Piece | Behaviour |
|---|---|
| `CurrentContext` | `TenantContext` (organisation, user, role, session, permission keys) from a verified bearer token **and** a database check (session live, user active, role and `pv` current). 401 otherwise. |
| `require(*keys)` | 403 unless the caller holds all keys (401 first if there is no valid token). A key missing from `app/modules/auth/permissions.py` raises when the route is defined. |
| `TenantDb` | The request's unit-of-work session (commit after the endpoint, rollback on error), bound to the caller's organisation before any SQL, so RLS applies. |
| `TenantRepository[Model]` | Needs a `TenantContext`; binds or verifies the session's organisation. `_select()` starts every query with `organization_id = :org`; `get()`/`get_or_404()` always query (never the identity map); `add()` sets the organisation and rejects another one. No unscoped query method. |

Rules:

- The organisation comes only from `CurrentContext`, never from a path, query or body field.
- Route-level `require()` answers "may this role do this at all?". Whether *this* resource is
  visible (customers see only their own tickets) is decided in the service/repository, and an
  invisible resource is **404**, not 403 (API_DESIGN.md).
- Repositories never check permissions; routers never touch the ORM.
- Use `context.has("tickets.read.all")` in services to choose between "all" and "own" scopes.

## Invitations and user management (P2-T5)

Admin endpoints under `/api/v1` require `users.manage`. Security reasoning:
[SECURITY_DESIGN.md §2.3](../docs/SECURITY_DESIGN.md).

| Method | Path | Result |
|---|---|---|
| POST | `/invitations` `{email, role: agent\|admin}` | 201: invitation + `accept_url` (shown once) + `email_sent`; 409 if the email is already a user |
| GET | `/invitations?limit&cursor` | invitations with `status` pending / expired / accepted |
| DELETE | `/invitations/{id}` | 204; 409 if already accepted |
| POST | `/auth/invitations/accept` `{token, password, full_name}` (public) | 201: account created and logged in (tokens + refresh cookie); 400 `invalid-invitation` |
| GET | `/users?role&status&limit&cursor` | staff (agents, admins) |
| PATCH | `/users/{id}` `{role?, status?}` | 200; 403 on yourself; 409 if it would leave no active admin; 404 for customers / other orgs |
| GET | `/roles` | roles with permission keys |

Lists use cursor pagination: `{items, next_cursor}`; pass `cursor=next_cursor` for the next page.

| Setting (`RESOLVEAI_…`) | Default | Notes |
|---|---|---|
| `PUBLIC_APP_URL` | `http://localhost:3000` | base of invitation links; https required in production |
| `INVITATION_TTL_SECONDS` | 259200 (72 h) | 1 h – 30 days |
| `SMTP_HOST` / `SMTP_PORT` | none / 1025 | no host = email disabled (link shown to the admin once). Compose sets `mailpit` |
| `SMTP_USERNAME` / `SMTP_PASSWORD` / `SMTP_STARTTLS` | none / none / false | for a real SMTP provider |
| `MAIL_FROM` | `ResolveAI <no-reply@resolveai.localhost>` | |

Locally every invitation email lands in Mailpit: <http://localhost:8025>.

## Migrations (Alembic)

Migrations run **only** as the owner role (`RESOLVEAI_MIGRATION_DATABASE_URL`). With Docker
Compose this happens automatically in the one-shot `migrate` service.

```bash
docker compose run --rm migrate                                   # apply (alembic upgrade head)
docker compose run --rm migrate alembic current                   # show current revision
docker compose run --rm migrate alembic downgrade -1              # roll back one revision
docker compose run --rm migrate alembic revision -m "add tickets" # new empty revision
#   (the new file appears in backend/migrations/versions/ via the bind mount)
```

Without Docker, set `RESOLVEAI_MIGRATION_DATABASE_URL` and run `uv run alembic upgrade head` in
`backend/`. New tenant tables must apply `tenant_rls_statements("<table>")` in their migration;
a test fails if any table with an `organization_id` column lacks forced RLS. Every new route and
every new table, view, materialized view or foreign table (any schema) must also be declared in
the security harness registry (`tests/integration/security/registry.py`; see the README there),
or CI fails. Views must be created `WITH (security_invoker = true)`.

## Health checks

| Endpoint | Meaning | Checks |
|---|---|---|
| `GET /health` | Liveness: the process serves requests | Nothing external |
| `GET /health/ready` | Readiness: able to serve real traffic | `SELECT 1` on the database, Redis `PING` (timeout `RESOLVEAI_READINESS_TIMEOUT_SECONDS`, default 2 s) |

`/health/ready` returns `200 {"status": "ready", ...}` or `503 {"status": "not_ready", ...}`, with
each dependency reported as `ok`, `unavailable` or `not_configured`. Failure reasons are logged
server-side and never included in the response.

## ML runtime (P5-T7)

`ml_runtime/` is the online side of the models trained in `ml/` (which it never imports).

- `text.py`: an exact copy of `prepare()`; it must pass `ml/tests/fixtures/preprocess_golden.json`.
- `models.lock.json`: the model versions the backend loads, their GitHub release, and the sha256
  of each file. `uv run python -m ml_runtime.fetch` puts them in `models/` at the repo root
  (git-ignored; `RESOLVEAI_MODELS_DIR` overrides it), or copies local training output with
  `--from-dir ../ml/artifacts`.
- `artifacts.load`: hashes the bytes before unpickling them and refuses a file that differs from
  the lock, or that was built for another `prepare()` or scikit-learn version.
- `predict.py`: `Classifier.predict(text)` → category, confidence, top 3, `needs_review` (below
  0.60); `Sentiment.predict(text)` → label, confidence, polarity. A text with no words left after
  `prepare()` gets `None`.

`tests/test_ml_runtime.py` checks all of this; its parity and floor tests need the fetched models
and skip without them (CI's ML-runtime job sets `RESOLVEAI_REQUIRE_MODELS=1`, so there they
fail instead). `tests/fixtures/ml_runtime_parity.json` is written by
`python -m resolveai_ml.runtime_fixture` in `ml/`; its rows come from the ABCD (MIT), BANKING77
(CC BY 4.0) and GoEmotions (Apache 2.0) test splits, attributed in the file. Its floors are a
regression guard on those rows, not evaluation results (those are in
[MODEL_EVALUATION.md](../docs/MODEL_EVALUATION.md)).

### Model registry (`ml_models`)

`ml_models` (migration 0007) is one platform-wide table of model versions, not organisation data.
The API and worker can only read it. Only the operator changes it, with the owner role, the same
way migrations run:

```bash
uv run python -m ml_runtime.fetch                      # models in the lock, sha256 checked
uv run python -m app.modules.ml_models sync            # register locked versions; activate one per task
uv run python -m app.modules.ml_models list            # * = active
uv run python -m app.modules.ml_models activate VERSION
```

Only versions in `models.lock.json` can be registered, activated or loaded. A row whose hash
differs from the lock is refused. `metrics` and `dataset_ref` are copied from the lock, and
`tests/test_ml_runtime.py` checks them against the evaluation reports. Rows are never deleted.

### Ticket analysis (P5-T8, `app/modules/ai_triage`)

Creating a portal ticket queues `analyse_ticket` after the request commits. If Redis is down,
the ticket is still created and the failure is logged. The worker classifies the ticket, scores
its sentiment with the registry's active models and stores one `ticket_ai_analyses` row. Nothing
on the ticket changes, with one exception. If the organisation set `auto_apply_ai_category: true`
(off by default), an uncategorised ticket whose prediction reaches `ai_confidence_threshold`
(default 0.60, accepted range 0.5–0.99) gets the matching category. That change is recorded as a
`category_changed` event by the `ai` actor. A category chosen by a customer or agent is never
replaced.

Staff read analyses at `GET /api/v1/tickets/{id}/ai-analysis`, queue a re-run, or accept the
suggested category (`.../apply`). Admins change both settings at `/api/v1/ai-settings`
(docs/API_DESIGN.md).

The `sweep_unanalysed` cron job (every minute) re-queues tickets from the last 7 days that are
over 2 minutes old and have no analysis. With no usable model nothing is stored, and the ticket
waits for the next sweep. In Docker Compose, `migrate` registers the fetched models (`sync
--skip-missing`), and the worker reads them from `./models` (read-only mount). So run
`uv run python -m ml_runtime.fetch` once before `docker compose up`.

## Analytics and demo data (P8-T0, P8-T1)

`app/modules/analytics/metrics.py` computes the PRODUCT_REQUIREMENTS §6 metrics for the caller's
organisation (summary with previous period, trends, distributions, agent table). The demo history:

```bash
docker compose exec -e RESOLVEAI_DEMO_PASSWORD=... api python -m app.modules.analytics.demo_seed
# options: --slug northwind-demo --tickets 400 --days 120 --seed 7 --end 2026-12-01T00:00Z
```

It creates the organisation "Northwind Goods (demo)" (`settings.demo_data`, addresses under
`demo.resolveai.invalid`) and replays the history through the ticket service. Without
`RESOLVEAI_DEMO_PASSWORD` it prints a random staff password once. An existing slug is left alone;
the worker classifies and embeds the tickets afterwards.

## Quality checks

```bash
../infra/scripts/test-backend.sh   # ALL tests incl. database/Redis integration (stack must run)
uv run pytest --cov            # unit tests only (integration tests skip without the stack)
uv run ruff check .            # lint
uv run ruff format --check .   # formatting
uv run mypy app tests migrations ml_runtime   # strict type checking
../infra/scripts/security-mutation.sh   # security mutation testing (stack must run; not concurrently with test-backend.sh)
```

## Layout

See [SYSTEM_ARCHITECTURE.md §3](../docs/SYSTEM_ARCHITECTURE.md).

```
backend/
  app/
    core/        # config, security, logging, errors, DB session, tenant context, pagination, mailer
    modules/     # auth, organizations, users, customers, tickets, ai_triage, similarity, assistant,
                 # knowledge, ml_models, sla, assignment, analytics, insights, imports,
                 # notifications, audit, health
    worker/      # ARQ worker settings, inline job backend, cron schedule
  ml_runtime/    # online inference: model loading and hash checks, predict(), embed()
  migrations/    # Alembic
  tests/         # unit, integration, security harness, evaluation
```

Each module follows `router.py → service.py → repository.py`, with `schemas.py` (Pydantic) and `models.py` (SQLAlchemy).
