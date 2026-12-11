# ResolveAI — Zero-Cost Development & Deployment Strategy

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverable 12
> Free-tier facts were checked on **2026-12-01** (sources at the end). Free tiers change often, so this is re-verified in Phase 13 before deploying.

## 1. Core principle: two runtime profiles

| Profile | Where | What runs | Purpose |
|---|---|---|---|
| **`full`** | Your machine via Docker Compose (+ native Ollama) | Everything: API, worker, Redis, Postgres+pgvector, transformer sentiment, sentence embeddings, local LLM RAG | Development, evaluation, screenshots, recorded demo video |
| **`lite`** | Free hosting | API + in-process jobs, Postgres (Neon), sklearn classifier + sentiment baseline, ONNX/precomputed embeddings, RAG in passages-only mode unless an LLM endpoint is configured | Public clickable demo for recruiters |

The difference is **configuration only** (`RESOLVEAI_JOB_BACKEND=arq|inline`, implemented in Phase 13: with `inline` there is no Redis and no worker, the worker's jobs run as tasks in the API process (same functions and timeouts, `app/worker/inline.py`) and the cron schedule is replaced by `POST /internal/cron/{job}` with `X-Cron-Secret`, called by `.github/workflows/cron.yml`; `APP_PROFILE`,
`LLM_PROVIDER=ollama|openai_compatible|none`, `SENTIMENT_MODEL=…`). The UI shows exactly which
capabilities are active (e.g. "AI drafts disabled on the public demo, run locally for full RAG").
This is the honest way to meet the ₹0 rule, because **no free host offers enough RAM/CPU to run a local LLM.**

## 2. Local development (₹0)

`compose.yaml` (repo root) services. Implemented in P1-T3, except `frontend`, which is added in P1-T5:

| Service | Image | Host port (127.0.0.1) | Notes |
|---|---|---|---|
| `db` | `pgvector/pgvector:0.8.7-pg17` | 5442 | Volume-persisted; init script creates owner/app roles, extensions, privileges; password auth for all TCP |
| `redis` | `redis:8.8-alpine` | 6380 | Job queue (no persistence in dev) |
| `api` | `backend/Dockerfile` (`dev` target) | 8000 | `uvicorn --reload`, source bind-mounted, non-root; health check = `/health/ready` |
| `worker` | same image | — | `arq app.worker.settings.WorkerSettings`, health via `arq --check` |
| `migrate` | same image | — | One-shot `alembic upgrade head` as the owner role; `api`/`worker` start after it succeeds (P1-T4) |
| `frontend` | `frontend/Dockerfile` | 3000 | *P1-T5* |
| `mailpit` | `axllent/mailpit:v1.34` | 8025 (UI), 1025 (SMTP) | Dev-only email catcher |

Host ports are configurable in `.env` and deliberately non-default, to avoid clashing with other local Postgres/Redis installs. Verification: `infra/scripts/check-stack.sh`.

**Ollama runs natively on the host, not in Docker**, on macOS because Docker containers on Mac cannot
use the Apple GPU (Metal). The worker reaches it at `http://host.docker.internal:11434`.
On Linux with a GPU, an `ollama` compose service can be enabled via a profile.

ML training runs locally (`uv run python -m ml.train_classifier …`); artifacts go to `models/`.

## 3. Hosted demo architecture (recommended)

```mermaid
graph LR
  U[Visitor] --> V[Vercel Hobby<br/>Next.js + /api rewrite]
  V --> R[Render free web service<br/>FastAPI api, JOB_BACKEND=inline]
  R --> N[(Neon free<br/>Postgres 17 + pgvector)]
  GH[GitHub Actions cron] -->|POST /internal/cron/* with secret| R
  R -.optional.-> L[OpenAI-compatible free LLM endpoint<br/>user-supplied key, off by default]
```

| Component | Service | Verified free-tier facts (2026-12-01) | Consequence |
|---|---|---|---|
| Frontend | **Vercel Hobby** | Free; **personal, non-commercial use only**; functions up to 300 s; account may be paused if limits are exceeded | Fine for a portfolio demo. Only the frontend and the API proxy rewrite run here. |
| Database | **Neon Free** | 1 GB storage per project; 100 CU-hours compute per project per month; scales to zero after 5 min idle; pgvector supported; no overage billing (writes fail at cap) | Keep the demo dataset ≤ ~20k tickets; first query after idle has a cold-start delay. |
| API | **Render Free web service** | Spins down after 15 min without traffic; 750 free instance-hours/month per workspace; may restart any time; free background workers are not offered; free Postgres expires after 30 days (we use Neon instead) | Cold start (tens of seconds). Jobs run in-process (`inline`). RAM is small (verify: 512 MB), so no torch on this host. |
| Scheduled jobs | **GitHub Actions** cron | Free for public repositories (verify current minute policy for private repos) | Nightly BI + 15-min SLA sweep call a secret-protected internal endpoint. *Implemented (P13):* `.github/workflows/cron.yml` (every 15 min: SLA and backfill sweeps; 02:30 UTC: insights), idle until the `RESOLVEAI_DEMO_API_URL` variable and `RESOLVEAI_CRON_SECRET` secret are set. The endpoint answers 404 unless `RESOLVEAI_JOB_BACKEND=inline` and `RESOLVEAI_CRON_SECRET` are set, and for a wrong secret or job. |
| Redis | *Not used in `lite`* (optional **Upstash Free**: 500K commands/month, 256 MB, 1 database) | An idle polling worker can consume a large share of 500K commands/month | `lite` uses in-memory rate limiting + inline jobs. Upstash stays optional. |
| Email | No SMTP service on the free plan | — | `RESOLVEAI_SMTP_HOST` stays unset: invitation links are shown once to the inviting admin to share (P2-T5). Any SMTP provider can be configured later without code changes. |
| Attachments | Local disk is ephemeral on Render | — | `lite` sets `RESOLVEAI_ATTACHMENTS_ENABLED=false` (implemented in P3-T5: uploads answer 403 `attachments-disabled`); S3-compatible storage optional (open decision D-07; `AttachmentStorage` is the seam). |

### Hugging Face Spaces: **not relied on**
Hugging Face's own current docs state that creating a *new* Space running compute (Gradio or Docker)
now requires a paid plan, while Static Spaces stay free. Community threads disagree, so this is
unclear, and ResolveAI must not depend on it. *Possible use:* hosting a static model card / evaluation report.

### Other options considered
| Option | Why not default |
|---|---|
| Oracle Cloud Always Free (ARM VM, generous RAM) | Could run the **full** profile incl. a small LLM, but sign-up requires card verification and capacity is often unavailable. Documented as an optional "full hosted" path. |
| Koyeb / Fly.io / Railway free | Free offerings have changed repeatedly or require cards; re-check in Phase 13. |
| Supabase free (Postgres + pgvector + 1 GB storage) | A valid alternative to Neon (+ file storage for attachments). Free projects pause after inactivity. Decide in Phase 13. |

## 4. CI/CD (GitHub Actions)

- `ci.yml` on PR/push (**implemented in P1-T6**): backend ruff + mypy (strict) + pytest + stack checks; frontend `pnpm check` (ESLint, typecheck, Prettier, Vitest, build); gitleaks over the full history. Details and local reproduction: [CONTRIBUTING.md](../CONTRIBUTING.md#continuous-integration).
  - *Change from the original plan:* the backend runs against the project's **Docker Compose stack**, not a `pgvector/pgvector:pg17` service container. Service containers start before the checkout, so they cannot run the repository's init script, which creates the least-privilege roles and the `resolveai_test` database. Compose reuses exactly what developers run.
  - *Still planned:* Playwright E2E against docker compose (on `main` + nightly, once there are screens) and a dependency audit (`pip-audit`, `pnpm audit`).
- `ml-regression.yml`: loads the committed small eval fixture + released model artifact and asserts the metric floor.
- `deploy.yml` (**implemented in Phase 13**): after CI passes on a push to `main`, builds that commit's production image, runs `alembic upgrade head` and the model-registry sync against Neon with the owner role, then calls Render's deploy hook with `ref=<sha>`, so Render deploys exactly the commit that was tested and migrated. Render's free plan has no pre-deploy command, so the migration cannot run on Render; `render.yaml` turns auto-deploy off so a deploy never runs ahead of its migration. It deploys only `main`'s current head (an older commit whose CI finishes late is skipped) and a manual run only for a commit whose push CI passed. Because the migration runs while the previous release still serves, each migration must stay compatible with the code before it (add first, drop in a later release); a failed migration stops the deploy, and nothing rolls a migration back. If the model-registry sync fails, the schema has already moved forward and the previous release keeps serving. The sync registers new model versions but activates one only for a task that has none; switching to a newer version is a manual `python -m app.modules.ml_models activate VERSION` with the owner role. A rollback is safe only while migrations stay compatible with the previous release; the workflow deploys only `main`'s head, so a rollback goes through Render's dashboard or a reverted commit. The hook only queues the deploy: Render's own build and health check decide whether it goes live. Idle until its two secrets exist (runbook below). Vercel deploys the frontend through its Git integration.

### Hosted demo runbook (P13; not yet run against the live providers)
1. **Neon**: create the project and a `resolveai` database. As the project's default role, create the two roles and the setup of `infra/postgres/init/lib/configure-database.sh` (roles from `01-roles-and-database.sh`; extensions `vector`, `citext`, `pg_trgm`; schema ownership and default privileges). Neon may not let the default role do all of it; check each statement on the first setup. On PostgreSQL 16+ a role that is not a superuser can usually set `OWNER resolveai_owner` (database) and `ALTER DEFAULT PRIVILEGES FOR ROLE resolveai_owner` only if it is allowed to act as that role: if those statements are refused, run `GRANT resolveai_owner TO <default role>` first. When the database is created with `OWNER resolveai_owner`, `ALTER SCHEMA public OWNER` may be unnecessary on PostgreSQL 15+ (`public` then belongs to the database owner). Use Neon's direct (not pooled) connection strings.
2. **Render**: New > Blueprint from this repository (`render.yaml`). Enter `RESOLVEAI_DATABASE_URL` (`resolveai_app`, `?sslmode=require`), `RESOLVEAI_PUBLIC_APP_URL` (the Vercel URL) and `RESOLVEAI_CRON_SECRET`; the JWT secret is generated (check that it is at least 32 bytes, which the API requires). Self-serve signup is off (`RESOLVEAI_ORG_SIGNUP_ENABLED=false`, D-10). Copy the service's deploy hook URL.
3. **GitHub** (repository secrets): `RESOLVEAI_DEMO_MIGRATION_DATABASE_URL` (`resolveai_owner`), `RENDER_DEPLOY_HOOK_URL`, `RESOLVEAI_CRON_SECRET`; variable `RESOLVEAI_DEMO_API_URL` (the Render https URL) for `cron.yml`. Run the Deploy workflow once by hand (from `main`) for the first migration and deploy. Creating the Blueprint may start a first deploy before the database is migrated (Render's documentation does not say; check on the first setup). If it does, `/health` answers but database requests fail until this run finishes. Afterwards, check `GET /health/ready` by hand: Render's health check uses `/health`, which does not touch the database, so a wrong `RESOLVEAI_DATABASE_URL` would still go live.
4. **Vercel**: import the repository with root directory `frontend`; set `RESOLVEAI_API_URL` to the Render URL (the `/api` proxy rewrite) and `RESOLVEAI_HTTPS=true` (HSTS and `upgrade-insecure-requests`; a Vercel build turns them on by itself, the variable states it). Both are read at build time.
5. **Smoke test** after each first-time setup or deploy: `RESOLVEAI_DEMO_APP_URL=<Vercel https URL> RESOLVEAI_DEMO_API_URL=<Render https URL> infra/scripts/smoke-demo.sh`. It checks `/health`, `/health/ready` (database), that docs and the unauthenticated cron call answer 404, the frontend's security headers including HSTS and the HTTP-to-HTTPS redirect, and that the `/api` proxy reaches the API. With `RESOLVEAI_DEMO_ORG_SLUG`, `RESOLVEAI_DEMO_EMAIL` and `RESOLVEAI_DEMO_PASSWORD` set it also logs in (one new session); the password is read from the environment and never printed.
6. Open questions for the first deploy: the client address behind Vercel and Render (`RESOLVEAI_TRUSTED_PROXIES` stays empty until verified, so the per-IP auth limit may see the proxy's address), demo data (`render.yaml` turns self-serve signup off, D-10, so the demo starts with no organisations; `python -m app.modules.analytics.demo_seed` can create one demo organisation with staff and customer logins, run once with `RESOLVEAI_DATABASE_URL` set to Neon's `resolveai_app` string and `RESOLVEAI_DEMO_PASSWORD` set; the one-click demo logins of D-10 are not built, so visitors need those credentials).
7. Free-tier usage to watch in the first week (estimates, not yet measured on the providers): `cron.yml` calls the API every 15 minutes, which keeps the Render service awake (~744 of the 750 free instance-hours a month: no room for a second free service in the workspace) and wakes Neon each time. If Neon suspends between calls, compute is roughly a third of the month (~60 of 100 CU-hours at 0.25 CU); if the API's idle pooled connections keep the compute from suspending, it could reach ~186 CU-hours and Neon would stop the database until the month ends. Check Neon's usage graph; if it is too high, lower the sweep cadence in `cron.yml` (every 30–60 minutes). GitHub disables scheduled workflows of a public repository after 60 days without commits: re-enable `cron.yml` in the Actions tab.
- *Pre-deploy check (2026-12-12, `main` at `702c494`, local only):* the `prod` image run with exactly `render.yaml`'s settings (`RESOLVEAI_ENVIRONMENT=production`, `PORT=10000`, inline jobs, attachments off, no LLM, signup off, 512 MB limit) against the Compose database: starts on `$PORT` as the non-root `app` user; `/health` and `/health/ready` 200; `/docs`, `/openapi.json` and an unauthenticated cron call 404; an authenticated `sweep_sla` 202; `nosniff` and `X-Frame-Options: DENY`, no `Server` header; ~332 MiB used. `actionlint` (deploy, cron) and `shellcheck` (smoke and memory scripts) clean. Not yet run against Neon, Render or Vercel.
- `cron.yml`: scheduled calls (SLA sweep, nightly aggregation/insights).

## 5. Cost guardrails

- No credit card is entered anywhere. If a provider requires one, it is not used.
- External LLM disabled unless explicitly configured, and only free tiers are documented.
- Neon storage monitored by a `/health/ready` field; demo reseed script truncates to the cap.
- Public demo resets nightly (demo data re-seeded), which also limits abuse.

## Sources (checked 2026-12-01)
- Neon plans/limits: https://neon.com/docs/introduction/plans , https://neon.com/faqs/free-plan-limits-and-quotas
- Render free tier: https://render.com/docs/free
- Vercel Hobby & fair use: https://vercel.com/docs/plans/hobby , https://vercel.com/docs/limits/fair-use-guidelines
- Upstash Redis pricing: https://upstash.com/pricing/redis , https://upstash.com/docs/redis/overall/billing
- Hugging Face Spaces: https://huggingface.co/docs/hub/spaces-overview , https://huggingface.co/docs/hub/spaces-gpus
