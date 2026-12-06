# ResolveAI — System Architecture

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverable 5

---

## 1. Architectural style: modular monolith + background worker

**Recommendation:** one FastAPI codebase with strictly separated domain modules, deployed as
**two processes from the same image**:

1. `api`: the HTTP API.
2. `worker`: background jobs (ML inference, embeddings, RAG indexing, imports, SLA sweeps, nightly BI).

Plus an optional third runtime, **Ollama**, for local LLM inference.

**Why**

- One developer, one deployable, one database. Microservices would add network failure modes,
  distributed transactions and deployment overhead without a scaling need to justify them.
- ML inference sits in the worker, so slow or heavy models never block API requests. That gives the
  "separately deployable ML" property the brief asks for without a separate service.
- Module boundaries are enforced in code (each module exposes a `service` interface; no cross-module
  imports of models/repositories). A module could be extracted later if needed.

**Alternatives considered**

| Option | Why not (now) |
|---|---|
| Separate ML inference microservice (FastAPI) | Justified only if models need a GPU or independent scaling. Kept as a future extraction path: the `ml_runtime` package already has a narrow interface. |
| Celery | Mature but heavy (broker + result backend config, beat). **ARQ** (async, Redis-only, built-in cron) is enough. RQ is a fine alternative if we prefer sync workers. |
| Supabase (BaaS) | Would hide the backend engineering this portfolio is meant to show. |

## 2. System context

```mermaid
graph LR
  C[Customer browser] -->|HTTPS| FE
  A[Agent / Admin browser] -->|HTTPS| FE
  FE[Next.js frontend<br/>+ /api proxy route] -->|REST JSON| API[FastAPI api process]
  API --> PG[(PostgreSQL 17 + pgvector)]
  API --> R[(Redis)]
  W[Worker process<br/>ARQ + ML runtime] --> R
  W --> PG
  W -->|HTTP, optional| LLM[Ollama / LLM provider]
  API --> FS[(File storage<br/>local disk / S3-compatible)]
  W --> FS
```

**Frontend → backend via a same-origin proxy.** The browser only talks to the Next.js origin;
Next.js rewrites `/api/*` to FastAPI. Auth cookies are therefore first-party, which avoids the
third-party-cookie and CORS problems that come from hosting frontend and backend on different
free domains (e.g. `*.vercel.app` and `*.onrender.com`).

## 3. Backend component architecture

```
backend/
  app/
    main.py                 # app factory, middleware, routers
    core/                   # config (pydantic-settings), security, logging, errors, db session, tenancy context
    shared/                 # pagination, base models, job enqueue abstraction, storage abstraction
    modules/
      auth/                 # login, refresh, sessions, invitations
      organizations/
      users/                # users, roles, permissions
      customers/
      tickets/              # tickets, messages, events, attachments, status machine
      ai_triage/            # orchestrates classification, sentiment, priority; stores ticket_ai_analyses
      similarity/           # embeddings + duplicate suggestions
      knowledge/            # articles, chunking, indexing, retrieval, RAG suggestions
      sla/                  # policies, due-time calc, breach sweep
      assignment/           # agent skills, workload, auto-assign
      analytics/            # metric queries, exports
      insights/             # daily aggregates, anomaly detection, narratives
      imports/              # CSV pipeline
      notifications/
      audit/
    worker/                 # ARQ settings, task registry, cron schedule
  ml/                       # OFFLINE: notebooks, training scripts, evaluation, reports (not imported by app)
  ml_runtime/               # ONLINE: model loading, predict(), embed(), llm client — imported by worker
  migrations/               # Alembic
  tests/
```

Each module has the same internal layout: `router.py` (HTTP) → `service.py` (business rules,
transactions) → `repository.py` (SQLAlchemy queries, always tenant-scoped) + `schemas.py`
(Pydantic) + `models.py` (ORM).

**Rule:** routers never touch the ORM directly; repositories never decide permissions.

## 4. Key flows

### 4.1 Authentication

```mermaid
sequenceDiagram
  participant B as Browser
  participant N as Next.js (/api proxy)
  participant A as FastAPI
  participant D as Postgres
  B->>N: POST /api/v1/auth/login {org_slug, email, password}
  N->>A: forward
  A->>D: find user by (org, email); verify Argon2id hash
  A->>D: insert auth_session (refresh token hash, expiry)
  A-->>B: Set-Cookie refresh (httpOnly, Secure, SameSite=Lax, Path=/api/v1/auth)<br/>body: access token (15 min JWT: sub, org, role, perms_version)
  B->>N: GET /api/v1/tickets (Authorization: Bearer access)
  N->>A: forward
  A->>A: verify JWT → load principal → check permission
  A->>D: BEGIN; SET LOCAL app.org_id = ...; query (RLS applies)
  Note over B,A: On 401 the client calls /auth/refresh: rotate refresh token,<br/>detect reuse → revoke the whole session family
```

The access token is held in memory only (not in localStorage). The refresh cookie restores the session after a page reload.
Several tabs share one session; their refreshes are serialised with Web Locks and the current access token is shared over
BroadcastChannel (P2-T7.4, see SECURITY_DESIGN.md §2.4).

### 4.2 Ticket processing

```mermaid
sequenceDiagram
  participant C as Customer
  participant A as API
  participant D as Postgres
  participant Q as Redis queue
  participant W as Worker
  C->>A: POST /tickets
  A->>D: TX: next reference, insert ticket + first message + event(created)<br/>+ SLA due times (default priority) + outbox row
  A-->>C: 201 {reference, status: open}
  A->>Q: enqueue analyse_ticket(ticket_id, org_id) (after commit)
  W->>D: load ticket (tenant-scoped)
  W->>W: classify → sentiment → embed → similar search → priority score
  W->>D: TX: insert ticket_ai_analyses, ticket_embeddings, duplicate suggestions;<br/>if org auto-applies: set category/priority + events(source=ai)
  W->>D: auto-assign (if enabled) + recompute SLA due times
  W->>D: notifications
```

**If Redis/worker is down:** the ticket is still created; the enqueue failure is only logged. A
sweeper (worker cron, every minute) re-queues tickets from the last 7 days that are over 2 minutes
old and have no `ticket_ai_analyses` row. It finds them through the SECURITY DEFINER lookup
`ai_unanalysed_tickets`, which returns ids only (P5-T8). There is no `ai_status` column and no
outbox table in v1 (D-P5T8-1).

**As built (P6-T1):** embedding is its own job, `embed_ticket`, queued next to `analyse_ticket`
after commit. It stores one vector per ticket in `ticket_embeddings` with the active embedder's
`ml_models` row (ONNX, `ml_runtime.embed`, D-06). Its sweeper (every minute at :30) uses the
SECURITY DEFINER lookup `ai_unembedded_tickets`. That lookup returns ids of settled tickets with
no vector from the *active* embedder, newest first, 200 a minute, with no age limit. So one path
covers lost enqueues, tickets older than the embedder (backfill) and a newly activated model.

### 4.3 AI/ML processing

```mermaid
graph LR
  T[Ticket text] --> N[Normalise<br/>lowercase, strip PII-like tokens,<br/>URLs, whitespace]
  N --> CL[TF-IDF + best linear model<br/>→ category, proba]
  N --> SE[Sentiment model<br/>→ label, score]
  T --> EM[Sentence embedding<br/>384-d]
  EM --> SIM[pgvector kNN<br/>same org, window]
  CL --> PR[Priority scorer<br/>rules + signals]
  SE --> PR
  SIM --> PR
  KW[Urgency / security<br/>lexicon] --> PR
  PR --> OUT[ticket_ai_analyses<br/>+ model versions + reasons]
```

### 4.4 RAG

```mermaid
graph TD
  subgraph Indexing [Indexing — on article publish]
    AR[Article markdown] --> CLN[Clean + split by headings<br/>~300–500 tokens, 15% overlap]
    CLN --> EMB1[Embed chunks]
    EMB1 --> KC[(knowledge_chunks<br/>vector + org_id + article_version)]
  end
  subgraph Answering [Answering — on agent request]
    Q[Ticket subject + latest customer msg] --> EMB2[Embed query]
    EMB2 --> RET[Hybrid retrieval:<br/>pgvector cosine top-20 ∪ Postgres FTS top-20<br/>→ reciprocal rank fusion → top-5]
    KC --> RET
    RET --> GATE{best score ≥ threshold?}
    GATE -- no --> INS[Return 'insufficient information' + nearest articles]
    GATE -- yes --> PROMPT[Grounded prompt:<br/>numbered sources, 'answer only from sources,<br/>cite [n], say if unknown']
    PROMPT --> LLM[LLM]
    LLM --> VAL[Validate: citations exist,<br/>no uncited policy claims heuristics]
    VAL --> DRAFT[Draft + sources → agent edits → Send]
  end
```

### 4.5 Data flow for analytics & BI

```mermaid
graph LR
  OLTP[(tickets, events, messages,<br/>analyses, feedback)] -->|SQL views / queries| DASH[Analytics API]
  OLTP -->|nightly job| AGG[(daily_ticket_metrics)]
  AGG --> DET[Detectors:<br/>rolling z-score, IsolationForest]
  DET --> INS[(business_insights<br/>+ evidence)]
  INS --> NAR[Template narrative<br/>± LLM rephrase + number validator]
  NAR --> UI[Insights page]
```

Dashboards query OLTP tables directly (fine at portfolio scale with proper indexes). BI uses the
pre-aggregated daily table so detectors run quickly and reproducibly.

## 5. Cross-cutting concerns

| Concern | Approach |
|---|---|
| Configuration | `pydantic-settings`; `.env` locally (git-ignored), `.env.example` committed. |
| Errors | Domain exceptions → consistent problem-JSON `{type, title, status, detail, request_id}`. |
| Logging | `structlog` JSON logs; request ID middleware; never log bodies/PII. |
| Transactions | One unit of work per request (session per request); jobs open their own sessions. |
| Tenancy | `TenantContext` set by auth dependency; repositories require it; RLS as second layer. |
| Jobs | `enqueue(job, payload)` abstraction with backends `arq` (Redis) and `inline` (runs in-process, for tests and Redis-less hosting). |
| Storage | `Storage` interface: `LocalStorage` (dev) / `S3Storage` (any S3-compatible, optional). |
| LLM | `LLMProvider` interface: `OllamaProvider` (default local), `OpenAICompatibleProvider` (optional, any free-tier endpoint the user configures), `NullProvider` (passages-only). |
| Embeddings | `Embedder` interface with one pinned model; model name/dimension stored with every vector to prevent mixing. |
| Rate limiting | Redis fixed-window limiter middleware; in-memory fallback. |
| API docs | FastAPI OpenAPI → generated TypeScript client for the frontend (`openapi-typescript`). |

## 6. Frontend architecture

- Next.js (App Router) + TypeScript strict + Tailwind + shadcn/ui + Recharts + Lucide.
- Route groups: `(public)`, `portal/[orgSlug]` (customer), `app/` (agent + admin, permission-gated).
- Data fetching: TanStack Query on the client against the typed API client. *Why another dependency:*
  caching, retries, pagination and optimistic updates would otherwise be hand-written.
  Alternative: Server Components with fetch, which is awkward with in-memory access tokens.
- Forms: react-hook-form + zod (shadcn/ui's standard pairing).
- Theming: light/dark via the shadcn `dark` class, applied before first paint by a small inline
  script (the Next.js "preventing flash before hydration" pattern). Changed in P1-T5 from the
  planned `next-themes` package, to avoid a dependency for ~40 lines of code.
- No business logic in the frontend; it never computes metrics.
- Session (P2-T7.4): `src/lib/auth/`. A framework-free `SessionManager` (in-memory token, restore, one refresh
  and retry on 401, cross-tab coordination, fallback mode), `createSessionClient` for authenticated calls, and a
  thin React binding (`SessionProvider`, `useSession`, built on `useSyncExternalStore`). Server rendering sees an
  unknown session; guards and data loading happen in the browser. Protocol: SECURITY_DESIGN.md §2.4.
- Shells and guards (P2-T7.6): `src/components/shell/`. `app/app/layout.tsx` wraps every `/app`
  page in `StaffApp` (session, guard, sidebar and top bar); the `(portal)` route group under
  `/portal/[orgSlug]` wraps the portal pages in `CustomerPortal`, while login and registration
  sit in the `(auth)` group without a session. Sidebar items are listed in `nav.ts` with the
  permissions they need; only pages that exist are listed. `useMe()` gives guarded pages the
  signed-in user; `RequirePermission` shows a "no access" state.

## 7. Technology additions beyond the brief (and why)

| Addition | Reason | Alternative |
|---|---|---|
| ARQ | Async Redis job queue with cron; small. | RQ, Celery |
| uv | Fast reproducible Python env + lockfile. | pip-tools, Poetry |
| Ruff + mypy | Lint/format/type check. | flake8+black |
| structlog | Structured logs. | stdlib logging JSON formatter |
| pnpm | Fast, disk-efficient JS package manager. | npm |
| TanStack Query, react-hook-form, zod | Standard shadcn/Next ecosystem pieces. | Hand-rolled |
| Vitest + Testing Library | Frontend component tests (Playwright covers E2E only). | Jest |
| Mailpit (dev only, Docker) | Catch invitation emails locally, no SMTP account. | Without SMTP the admin gets the link once in the API response; links are never logged *(changed in P2-T5, approved 2026-12-02)* |
| MLflow? **No.** | Model registry = `ml_models` table + versioned artifacts + JSON metrics. Simpler and sufficient. | MLflow if experiments grow |

## 8. Deployment architecture

See [DEPLOYMENT_STRATEGY.md](DEPLOYMENT_STRATEGY.md). Summary: the **full** system (including LLM)
runs locally with Docker Compose. The **hosted demo** is a reduced-footprint profile on free tiers
in which the heavy AI features degrade gracefully.
