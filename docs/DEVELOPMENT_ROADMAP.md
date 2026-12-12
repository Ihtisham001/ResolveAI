# ResolveAI — Development Roadmap

> Status: **Phases 0–12 complete; Phase 13 prepared but not deployed; Phase 14 in progress** (2026-12-12). The hosted demo is not deployed: the project runs locally with Docker Compose.
> Task IDs: `P<phase>-T<n>`. "DoD" = Definition of Done (tests that must pass).

Legend: 🔵 core · 🟣 enhancement

## Phase 0 — Planning & architecture ✅
- P0-T1 Planning documents (this set) 🔵
- P0-T2 Resolve open decisions (see PHASE_0_SUMMARY.md) 🔵
- P0-T3 Approval

## Phase 1 — Repository & dev environment ✅
- ✅ P1-T1 `git init`, monorepo layout (`backend/`, `frontend/`, `ml/`, `docs/`, `infra/`), `.gitignore`, `.editorconfig`, licence, README skeleton, move these docs. DoD: clean `git status`, no secrets.
- ✅ P1-T2 Backend skeleton: uv project, FastAPI app factory, settings, structured logging, error handler, `/health`. DoD: pytest smoke test passes.
- ✅ P1-T3 Docker Compose: db (pgvector) + redis + api + worker + mailpit; DB init script (roles, extensions). DoD: `docker compose up` → health green; extension check test.
- ✅ P1-T4 Alembic setup + first empty migration; SQLAlchemy 2.0 async session + `SET LOCAL` tenant hook. DoD: migration up/down in CI.
- ✅ P1-T5 Frontend skeleton: Next.js + TS strict + Tailwind + shadcn/ui + theme toggle + API proxy rewrite. DoD: lint/typecheck/build pass.
- ✅ P1-T6 GitHub Actions CI (backend + frontend + gitleaks). DoD: green pipeline.

## Phase 2 — Auth, organisations, RBAC ✅
- ✅ P2-T1 Schema: organizations, users, roles, permissions, role_permissions, auth_sessions, invitations, customers, audit_logs + RLS policies + seed permissions.
- ✅ P2-T2 Password hashing, JWT, refresh rotation, login throttling.
- ✅ P2-T3 Endpoints: org signup, customer register, login/refresh/logout/me.
- ✅ P2-T4 Permission dependency + tenant context + scoped repository base.
- ✅ P2-T5 Invitations + user management.
- ✅ P2-T6 **Isolation & permission test harness** (reused by every later phase).
- ✅ P2-T7 Frontend: auth pages, session handling, route guards, app shell.
DoD: auth unit tests, API tests, RLS tests, cross-tenant tests, Playwright login flow per role.

## Phase 3 — Customer portal & ticket management ✅
- ✅ P3-T1 **Wireframes for 6 key screens → approval** (UI gate; approved 2026-12-03 with D-3.1-1..7).
- ✅ P3-T2 Schema (migration 0003): categories (+ defaults seeding), ticket_sequences, tickets, messages, events, attachments, feedback, notifications.
- ✅ P3-T3 Ticket service and API: creation (reference generation), status state machine, events, optimistic locking (`If-Match`), customer portal and staff routes, assignment, escalation, replies and internal notes, notification records, category management, cursor pagination with exact filters.
- ✅ P3-T4 Ticket list search (full text over subject and description, fuzzy subject, exact reference), date ranges, sort allowlists with validated cursors (the default order keeps the P3-T3 cursor), `updated_at` indexes (migration 0005) and query plans measured at 50,000 tickets.
- ✅ P3-T5 Attachments on ticket creation, replies and internal notes (JSON or multipart, up to 5 files of PNG/JPEG/PDF/UTF-8 text, 5 MiB each, 9 MiB per request, validated while streaming by signature, extension and declared type), storage abstraction with local-disk storage (random organisation-scoped keys, atomic moves, cleanup on failure), downloads with the message's visibility and forced-download headers, `RESOLVEAI_ATTACHMENTS_ENABLED`, migration 0006 (every attachment belongs to a message), 3 new mutants. No virus scanning yet (D-P3T5-4).
- ✅ P3-T6 Customer portal pages: My tickets (Active/Resolved/All tabs, search, status filter, sorting, Load more), new ticket with up to 5 attachments in one multipart request, ticket detail (reference, status, date-based timeline, public conversation, authenticated downloads), replies with attachments, reopen with a message, "Yes, this is solved" (close), rating once (`POST /portal/tickets/{id}/feedback`, 1 new mutant); TanStack Query; Playwright create-and-track flow.
DoD: state-machine unit tests (all valid/invalid transitions), concurrency test for reference generation, attachment validation tests, "customer never sees internal notes" test, E2E create-and-track.
- ✅ P3-T7 Phase 3 close-out (docs only): DoD checked against the code, roadmap status, stale doc statements corrected.

Phase 3 DoD evidence (checked 2026-12-04 on `main` at `fcccaca`):

| DoD item | Tests |
|---|---|
| State machine, all valid/invalid transitions | `backend/tests/test_ticket_rules.py` (every status pair, both outcomes) |
| Concurrency of reference generation | `backend/tests/integration/test_ticket_api.py::test_concurrent_creations_get_distinct_consecutive_references` |
| Attachment validation | `backend/tests/test_attachment_rules.py`, `backend/tests/test_attachment_uploads.py`, `backend/tests/integration/test_ticket_attachments.py` |
| Customer never sees internal notes | `backend/tests/integration/security/test_ticket_access.py::test_internal_notes_never_reach_a_customer` (mutants `internal_notes_shown_to_customers`, `attachment_internal_files_to_customers`); E2E "internal notes and their files never reach the customer" |
| E2E create-and-track | `frontend/e2e/portal.spec.ts` (create with a file, list, detail, download, reply, reopen, confirm and rate, cross-customer isolation, oversized upload, mobile/dark/error) |

## Phase 4 — Agent workspace & conversations ✅
- ✅ P4-T1 Agent inbox (`/app/inbox`): built-in views Mine, Unassigned, Escalated and All (D-P4T1-1: no custom saved views), filters for status, priority, category, assignee (named staff for admins only, D-P4T1-2), created/updated dates, search and sort, all in the URL; rows link to the workspace from P4-T2 (D-P4T1-3). Frontend only; At risk view waits for SLA (Phase 9).
- ✅ P4-T2 Ticket workspace (`/app/tickets/[id]`, two panes until the AI panel): details, status (choices from the new `next_statuses`, D-P4T2-2), priority, category, Assign to me / Unassign (D-P4T2-3), conversation with internal notes, Reply / Internal note composer with files, history in words, conflict (409) handling; inbox subjects link here. Playwright covers the Phase 4 DoD flow (agent reply → customer sees it; never the note).
- ✅ P4-T3 Manual assignment and escalation: admins assign anyone with the "Assign to…" picker (active staff from `GET /users`, search, D-P4T3-1); Escalate with a required reason when the server's new `can_escalate` allows it (D-P4T3-2); the assignee stays (D-P4T3-3). Tests: assignee isolation (disabled or other-organisation staff refused, nothing changed), E2E admin assigns → agent's Mine; agent escalates → admin's Escalated view → back to In progress; customer sees In progress only.
- ✅ P4-T3b Customer profile panel (FR-2.12), split from P4-T3 (D-P4T3-4): a Customer card in the workspace with contact details, ticket counts, past CSAT (PRD §6: share of 4–5 ratings, mean, count, latest five ratings) and the customer's other tickets, from the new `GET /customers/{id}` (`tickets.read.all`) and the existing `GET /tickets?customer_id=`. Tests: profile figures and shape, customer 403, other organisation 404, security harness (cross-organisation, permission matrix), component states, E2E agent sees profile, CSAT and other tickets.
- ✅ P4-T4 In-app notifications (FR-2.13): `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/read` (staff, own notifications only, no migration) and the top-bar bell (unread count by polling, latest 20, open marks read and goes to the ticket, mark all read). Types today: assignment, customer reply, escalation; SLA-risk notifications come with SLA (P9-T2). Tests: own-only reading and marking, pointers without message text, security harness routes, new mutant `notifications_not_filtered_by_user` (27), component states, E2E agent and admin flows and phone width.
DoD: API + component tests; E2E agent reply → customer sees it.
- ✅ P4-T5 Phase 4 close-out (approved 2026-12-05): DoD checked against the code (table below), README and backend/frontend README status corrected, the `expires_in` test flake fixed (test only), security mutation job timeout raised for headroom.
- ✅ P4-T6 Admin settings screens (approved 2026-12-05, added after the Phase 4 review): Team & invitations (invite, list and revoke invitations, change role, disable or enable users) and Categories (create, rename, deactivate), frontend only on the existing `/users`, `/invitations`, `/roles` and `/ticket-categories` APIs.

Phase 4 DoD evidence (checked 2026-12-05 on `main` at `32bea00`):

| DoD item | Tests |
|---|---|
| API tests | `backend/tests/integration/test_ticket_api.py` (assignment rules and notifications, escalation, assignee isolation, `next_statuses` / `can_escalate` pinned to the routes), `backend/tests/integration/test_customer_profile.py`, `backend/tests/integration/test_notifications_api.py`; security harness `backend/tests/integration/security/` (every new route in the role matrix and cross-organisation checks; `test_notification_access.py`; mutants `ticket_assign_any_not_checked`, `notifications_not_filtered_by_user`) |
| Component tests | `frontend/src/components/inbox/inbox.test.tsx`, `frontend/src/components/workspace/workspace.test.tsx` (details, conversation, composer, history, assignee picker, escalation, customer panel, loading / empty / error states), `frontend/src/components/shell/notification-bell.test.tsx`; pure logic in `frontend/src/lib/{inbox,workspace,notifications}/*.test.ts` |
| E2E agent reply → customer sees it | `frontend/e2e/workspace.spec.ts` "an agent replies from the workspace and the customer sees it, but not the note"; also `inbox.spec.ts`, the rest of `workspace.spec.ts` (assign, escalate, customer panel, conflicts, phone width, dark mode) and `notifications.spec.ts` |

Deferred from Phase 4 (documented): SLA-risk notifications, the At risk / Breaching inbox view and SLA sorting (Phase 9, P9-T2); the AI panel (Phases 5–7). Not scheduled yet: the Customers pages (`/app/customers`) and global search in the top bar (UI spec).

## Phase 5 — ML classification & sentiment ✅
- ✅ P5-T1 **Dataset acquisition + licence verification + data card** (D1–D4). Done 2026-12-05 with a revised scope: only D1 acquired (D2 and D4 excluded on licence grounds; D3, D5, D6 recorded). Both open sources were settled in P5-T2.
- ✅ P5-T2 EDA notebook/report (class balance, lengths, duplicates, leakage check). Done 2026-12-05 as a script-generated report (`ml/reports/eda/`), plus D7 ABCD acquired (MIT) as the gold-set source and for the two categories D1 lacks; gold-set sampling rules fixed in `ml/data/GOLD_SET.md`.
- ✅ P5-T3 Labelling guide + gold-set tools. Closed 2026-12-06 **without human labels**: the owner decided not to hand-label, so PR B (labels, κ) is cancelled. Delivered: guide, sample of 600 + 90, local labelling page with saving to disk, validated import, agreement report (all kept for optional later use). Evaluation re-planned without a hand-labelled set (`ml/data/GOLD_SET.md`, AI_ML_STRATEGY §2.5).
- ✅ P5-T4 Preprocessing module + tests. Done 2026-12-05: shared versioned `prepare()` with a golden fixture for P5-T7, guide-based training map, deduplication, gold-set protection, near-duplicate groups and a grouped D1 held-out split (`ml/reports/preprocess/`).
- ✅ P5-T5 Classifier training/comparison/tuning script → evaluation report. Done 2026-12-06: PR 1 (matrix of 5 configs × 2 regimes, grouped CV, frozen selection rule → LR word+char on D1 + D7, D1 held-out, domain-shift probe, artifacts, `ml/reports/classifier/`); Banking77 test split acquired (CC BY 4.0, evaluation only) with a frozen map of 25 intents → 5 categories (1,000 rows); PR 2: held-out evaluation of the shipped model (`classifier evaluate`), macro-F1 0.940 on D7 test + dev (dataset scenario labels) and 0.661 on the Banking77 mapped subset; `docs/MODEL_EVALUATION.md` started.
- ✅ P5-T6 Sentiment: pretrained vs trained baseline evaluation. Done 2026-12-06: PR 1 (D8 GoEmotions acquired, Apache 2.0, with the authors' frozen sentiment grouping); PR 2: trained TF-IDF + LR baseline ships (GoEmotions test macro-F1 0.726) vs the pretrained cardiffnlp model offline (0.631), both scored once on the same 4,537 test rows; out of domain (Reddit).
- ✅ P5-T7 Model registry table, artifact loading, `ml_runtime` predict API. Done 2026-12-06: PR A (`ml_runtime`: checked loading from the lock, predictions, parity tests), PR B (`ml_models` registry, operator sync/list/activate, lock metrics checked against the evaluation reports).
- ✅ P5-T8 Worker job `analyse_ticket` + `ticket_ai_analyses` + sweeper + AI triage panel (category, sentiment, needs-review, apply/override). Done 2026-12-06: PR C (job, append-only analyses, sweeper, auto-apply off by default), PR D (analyses / re-run / apply / AI settings API in the security harness), PR E (workspace AI triage panel, Settings → AI triage). No `tickets.ai_status` column (D-P5T8-1); the panel sits under the details until the tabbed AI pane.
DoD: reproducible training run, MODEL_EVALUATION.md section from generated reports, inference unit tests, metric-floor regression test, graceful-degradation test (worker down → ticket flow works).

## Phase 6 — Duplicate detection & priority ✅
- ✅ P6-T1 Embedder (pinned model) + ticket_embeddings + HNSW index. Done 2026-12-06 (D-06: ONNX): PR A (`ml_runtime.embed`: all-MiniLM-L6-v2 from the model repository's ONNX export at a pinned revision, onnxruntime + tokenizers, parity with the PyTorch weights 4.1e-07), PR B (migration 0009 `ticket_embeddings` + HNSW + RLS, `embed_ticket` job, sweeper with backfill and model switches).
- ✅ P6-T2 Labelled pair set + TF-IDF vs embedding evaluation + threshold selection. Done 2026-12-07: no hand-labelled pairs; D7 subflow and BANKING77 intent labels as weak supervision for intent similarity (not duplicate accuracy). TF-IDF vs MiniLM vs bge-small on all pairs; threshold and model chosen on D7 dev only by rules fixed before the run: MiniLM kept, threshold 0.957 ([report](../ml/reports/similarity/SIMILARITY_REPORT.md)).
- ✅ P6-T3 Similar-tickets API + duplicate suggestions + confirm/reject links + UI. Done 2026-12-07: PR A (`GET /tickets/{id}/similar` top-5 by the active embedder, migration 0010 `ticket_links` for agents' decisions, org `duplicate_threshold` default 0.95 as an unvalidated starting point, hints computed on read: D-P6T3-1), PR B (Similar tickets card with confirm/reject/unlink, Linked tickets, history wording, settings).
- ✅ P6-T4 Priority scorer with reasons + evaluation set + UI. Done 2026-12-07: PR A (`ml_runtime.priority`, `priority-rules-v1` with the strategy weights, untuned; reasons; FR-4.4 cap; computed on read; agent-only Apply; AI panel), PR B (D9 Mendeley Help Desk Tickets, CC BY 4.0, as weak labels instead of a hand-labelled set: test agreement 0.273 vs 0.423 always-Medium, quadratic kappa 0.079; [report](../ml/reports/priority/PRIORITY_REPORT.md)).
DoD: evaluation reports; tenant isolation test for similarity; priority unit tests per rule.

## Phase 7 — Knowledge base & RAG ✅
- ✅ P7-T1 KB schema + CRUD + Markdown editor + publish workflow. Done 2026-12-07 (Phase 7 PR A): migration 0011 `knowledge_articles`, `/kb/articles` API (published-only for `kb.read`, If-Match, archive instead of delete, audit), KB pages with a safe Markdown preview.
- ✅ P7-T2 Chunking + indexing job + hybrid retrieval + KB search UI. Done 2026-12-07 (Phase 7 PR B): migration 0012 `knowledge_chunks` (+ version bump only on content changes), heading-aware 200-token chunks, `index_article` job + sweeper, hybrid pgvector + full text with RRF, `/kb/search`, `/tickets/{id}/kb-suggestions`, KB search UI, workspace Knowledge card.
- ✅ P7-T3 Demo KB authoring (25 articles) + RAG eval set. Done 2026-12-07 (Phase 7 PR C): Northwind Goods demo KB + 82 questions (`ml/demo_kb`), retrieval evaluation of the shipped search (`infra/scripts/kb-eval.sh`): test recall@5 1.000, MRR 0.877 (hybrid), sufficiency τ 0.427 chosen on dev; keyword retrieval fixed to OR the words.
- ✅ P7-T4 LLM provider abstraction (Ollama / OpenAI-compatible / none) + grounded prompt + sufficiency gate + citation validator. Done 2026-12-07 (Phase 7 PR D): `none` default, `qwen2.5:7b` locally, prompt `reply-v1`, gate 0.427, validator; generation evaluated by automatic checks only ([report](../ml/reports/rag/GENERATION_REPORT.md)).
- ✅ P7-T5 Reply-suggestion API + composer integration + audit. Done 2026-12-07 (Phase 7 PR D): migration 0013 `ai_response_suggestions`, `POST /tickets/{id}/reply-suggestions`, decision (used with the sent reply / discarded), Suggest reply in the composer (draft, sources, flags, Use draft, Discard); never sends.
DoD: retrieval recall@5/MRR report, abstention tests, "never sends without approval" E2E, LLM-down fallback test, cross-tenant retrieval test.

## Phase 8 — Analytics ✅
- ✅ P8-T0 Minimal demo-data seeding script — needed for meaningful charts. Done 2026-12-10 (Phase 8 PR A): `python -m app.modules.analytics.demo_seed` replays a deterministic history through the existing ticket service with a simulated clock (the import service arrives only in Phase 11, D-P8T0-3); demo organisation marked by `settings.demo_data`, a "(demo)" name and `demo.resolveai.invalid` addresses (D-P8T0-1); same seed, size and end time give the same history (D-P8T0-2).
- ✅ P8-T1 Metric query layer implementing the definitions in PRODUCT_REQUIREMENTS §6. Done 2026-12-10 (Phase 8 PR A): `app/modules/analytics/metrics.py` (summary with previous-period comparison, daily/monthly trends in the organisation's timezone, distributions, agent table); SLA compliance reported as not configured until Phase 9; exact-value tests on hand-computed fixtures (`tests/integration/test_analytics_metrics.py`).
- ✅ P8-T2 Analytics API with filters + period comparison + CSV export. Done 2026-12-10 (Phase 8 PR B): `/analytics/summary|trends|distribution|agents|sla|export` (`analytics.view`), local days in the organisation's timezone, one value per filter (D-P8T2-1), at most 366 days per request (D-P8T2-2), audit-logged CSV with formula cells neutralised (D-P8T2-3); all six routes in the security harness.
- ✅ P8-T3 Dashboard UI (KPI cards, charts, agent table). Done 2026-12-10 (Phase 8 PR B): `/app/analytics` (admins): one filter row, KPI tiles with the previous period, tickets-per-day/month columns and breakdown bars (single contrast-checked hue, hover tooltips, table view), agent table, CSV downloads; no chart library added; Playwright flow.
DoD: **SQL metric tests against hand-computed fixtures** (exact expected values), export test, chart empty/loading states.

## Phase 9 — SLA & smart assignment ✅
- ✅ P9-T1 SLA policies CRUD + due-time computation + recompute on priority change. Done 2026-12-10 (Phase 9 PR A): migration 0014 (`sla_policies`, ticket due times, generated `sla_next_due_at`), `/sla-policies` (staff read, `settings.manage` changes, audit-logged, 409 on a second active policy for the same target), due times from the category-specific or priority policy on creation, priority/category changes, accepted AI suggestions and auto-applied categories, counted from creation in calendar time (business hours: FR-8.7, ENH); Settings → SLA policies. Time-frozen unit tests of the SLA arithmetic.
- ✅ P9-T2 Breach/at-risk sweep job + events + notifications + inbox indicators. Done 2026-12-10 (Phase 9 PR A): `sweep_sla` cron every minute (ids-only SECURITY DEFINER lookup, re-checked under a row lock) records `sla_at_risk` at 80 % and `sla_breached` events once per target and due time and notifies the assignee, else every active admin (D-P9T1-1: no breach flag columns). Staff ticket responses carry each target's due time and state; `GET /tickets?sort=sla_due` and `?sla=at_risk|breached`; inbox default sort SLA due, At risk and Breaching views, SLA badge, workspace targets. Analytics SLA compliance is real (D-P9T2-2, first response and resolution separately; agent table and CSV too); the demo seed creates one policy per priority.
- ✅ P9-T3 Agent profiles/skills + workload view + auto-assignment. Done 2026-12-10 (Phase 9 PR B): migration 0015 (`agent_profiles`, `agent_skills`), `/workload` (`tickets.assign.any`), `PUT /agents/{id}/profile` (`users.manage`, audit-logged), `/assignment-settings` (`settings.manage`, off by default). New tickets go to an available person under capacity: skilled in the category first, then least loaded, then longest waiting (D-P9T3-1); the event is the system's. Workload page with profile editing; fairness unit tests.
- P9-T4 🟣 Escalation rules. Deferred (ENH, not scheduled); business-hours SLA calendars (FR-8.7) likewise.
DoD: time-frozen unit tests (`time-machine`) for SLA math, assignment fairness tests.

## Phase 10 — AI business intelligence ✅
- ✅ P10-T1 Daily aggregation job (idempotent). Done 2026-12-10 (Phase 10 PR A): migration 0016 `daily_ticket_metrics` (per organisation, local day and scope: all or one category); nightly `run_insights` cron (02:30 UTC) rebuilds the recent window in one transaction per organisation, so re-runs are idempotent and late resolutions/sentiment are picked up.
- ✅ P10-T2 Z-score/rolling and trend detectors + injected-anomaly evaluation. Done 2026-12-10 (Phase 10 PR A): volume spike (weekly z-score with Poisson noise floor and absolute/relative minimums), sentiment shift (two-proportion z-test, D-P10T2-2), resolution-time increase (one-sided Mann-Whitney U on daily medians); thresholds fixed before evaluation (D-P10T2-1); findings stored in `business_insights` with evidence, inbox filter link and template narrative, one per episode (D-P10T2-3). Seeded synthetic planted-anomaly evaluation in MODEL_EVALUATION.md.
- ✅ P10-T3 Insight storage, template narratives, insights UI with evidence links. Storage and template narratives done in PR A. Done 2026-12-10 (Phase 10 PR B): `/insights` list (status filter, at most 200) and detail with evidence, `POST /insights/{id}/status` (acknowledge, dismiss or reopen; audited on change), `POST /insights/run` (once per 10 minutes per organisation, D-P10T3-1); `/app/insights` with status tabs, cards, evidence on demand and a link to the filtered inbox. Not yet (D-P10T3-2): the sidebar badge with the new count and a mini chart; the daily series is shown as a table.
- P10-T4 🟣 Isolation Forest detector. Deferred (ENH, not scheduled).
- P10-T5 🟣 LLM narrative rephrase + number validator. Deferred (ENH, not scheduled): insights keep their template narratives (`narrative_source = 'template'`).
DoD: detector precision/recall on injected anomalies (done, MODEL_EVALUATION.md); narrative-number validator tests (with P10-T5).

## Phase 11 — Historical data import
- ✅ P11-T1 Upload + header sniffing + mapping suggestion. Done 2026-12-11 (Phase 11 PR A): migration 0017 `import_jobs` (file kept in the row, D-P11T1-1), `POST /imports` with the CSV as a `text/csv` body read while streaming (9.5 MiB, D-P11T1-3), encoding (UTF-8/UTF-16 BOM, UTF-8, Windows-1252, D-P11T1-2) and delimiter sniffing, header checks, five preview rows and a saved mapping suggestion from header synonyms; 5 uploads per organisation per hour.
- ✅ P11-T2 Streaming validation/cleaning pipeline + dry run + error report. Done 2026-12-11 (Phase 11 PR A): standard-library `csv` in chunks of 500 rows, no Pandas (D-P11T2-1); per-field rules and cleaning (dates in the organisation's timezone, day/month option, status and priority synonyms, categories and assignees by name); the worker's dry run stores up to 5,000 row issues; `/issues` and an audit-logged `errors.csv` with formula cells neutralised.
- ✅ P11-T3 Duplicate checks + batch insert + progress + post-import enrichment. Done 2026-12-11 (Phase 11 PR A): duplicates by external id and content hash (D-P11T3-1) within the file and against the organisation's tickets; one transaction per import (all or nothing, D-P11T3-2) with multi-row inserts, ticket numbers reserved per chunk, progress through a second session, cancel rolls back, one import per organisation at a time, a sweeper re-queues stalled jobs. Imported tickets keep their times, get no SLA and no auto-assignment (D-P11T3-3); embeddings via the existing backfill, analysis queued when asked (`options.analyse`).
- ✅ P11-T4 Import wizard UI. Done 2026-12-11 (Phase 11 PR B): `/app/imports` (admins, `imports.manage`) uploads a CSV (checked in the browser for type and size, then by the server) and lists the 50 latest imports; `/app/imports/{id}` follows the job's status: the suggested mapping with the file's first rows and the day/month and analysis options, the dry run's progress, the results (rows to import, refused rows and duplicates with their reasons per row, the CSV report), a confirmation before the import, its progress with cancel (rolled back), and the outcome. Running jobs are polled every 2 s. The CI E2E stack gains a worker that runs only imports (`backend/tests/e2e_import_worker.py`).
DoD: tests with malformed CSVs (bad encodings, missing columns, bad dates, duplicates), 100k-row performance check locally (2026-12-11, local Docker: 100,000 rows / 8.4 MB, upload 0.4 s, dry run 3.3 s, import 81.6 s; `RESOLVEAI_IMPORT_PERF=1`, tests/integration/test_imports.py::test_100k_rows).

## Phase 12 — Testing, security, optimisation
- Coverage gaps, full permission matrix tests, OWASP checklist review, rate-limit tests, query plans (`EXPLAIN ANALYZE`) for heavy endpoints, load test with Locust (local, optional), accessibility audit (axe in Playwright).
- ✅ P12 PR A (2026-12-11): API security headers (SEC-FU-2) and a dependency audit workflow (`.github/workflows/dependency-audit.yml`: pip-audit over `backend/uv.lock`, `pnpm audit` over production dependencies; on lockfile changes, main, weekly). First audit: backend clean; frontend one low advisory (`minimatch` 11.0.9 under the `shadcn` CLI, build time only; the fix 11.0.10 is younger than the 14-day rule for new releases, so it is left to a later update). The permission matrix and rate-limit tests already exist in the security harness (P2-T6 onwards, every route registered).
- ✅ P12 accessibility audit (2026-12-11): `e2e/accessibility.spec.ts` runs axe-core's WCAG 2.1 A/AA rules on the public pages, 11 staff pages and the portal pages, after their data has loaded. Fixed what it found: six loading placeholders labelled without a role (now `role="status"`), and the destructive colour (4.0:1 on its tint; now red-700, 4.5:1 or more).

## Phase 13 — Docker, CI/CD, deployment
- Production Dockerfiles (multi-stage, non-root), `lite` profile build, re-verify free tiers, deploy Vercel + Render + Neon, GitHub Actions cron, demo reseed, smoke tests against the deployed demo.
- ✅ P13 lite job backend (2026-12-11): `RESOLVEAI_JOB_BACKEND=inline` runs the worker's jobs inside the API (no Redis, no worker; readiness checks only the database), and `POST /internal/cron/{job}` (secret header, 404 otherwise) with `.github/workflows/cron.yml` replaces the worker's cron schedule on the free host.
- ✅ P13 production image (2026-12-11): `backend/Dockerfile` target `prod` (runtime dependencies only, models fetched and hash-checked at build time, non-root). Measured under a hard 512 MB limit with inline jobs: OOM-killed at first; after loading the ONNX embedder from its path, turning off ONNX Runtime's arena and memory patterns, and sharing one embedder per process, it peaks at ~360 MiB. CI checks this on every run (`infra/scripts/check-prod-memory.sh`).
- ✅ P13 deploy pipeline (2026-12-11): `render.yaml` (free web service, auto-deploy off) and `.github/workflows/deploy.yml` (migrate Neon with the owner role, then deploy the tested commit through Render's deploy hook). Not yet run against the live providers; runbook in DEPLOYMENT_STRATEGY.md §4.
- ✅ P13 hosted checks (2026-12-11): HSTS (`max-age=31536000`, this host only) and CSP `upgrade-insecure-requests` on HTTPS-only frontend builds (`RESOLVEAI_HTTPS=true` or a Vercel build); `infra/scripts/smoke-demo.sh` checks a deployed demo (health, database, production lockdown, frontend headers, proxy, optional login). Not yet run against a live deploy.
- Still open, needs the live demo: trusted-proxy verification before setting `RESOLVEAI_TRUSTED_PROXIES` (SECURITY_DESIGN.md §2.2), the live deploy, demo data and the first smoke test.

### Security follow-ups (each needs its own approval)
- **SEC-FU-1 Strict script CSP**: remove `'unsafe-inline'` from `script-src` (nonces or hashes), stricter `style-src`, Trusted Types, violation reporting; must be reconciled with partial prerendering. See SECURITY_DESIGN.md §5.
- ✅ **SEC-FU-2 Backend security headers**: FastAPI middleware for API response headers (`X-Content-Type-Options: nosniff` and others). Done in Phase 12 (PR A). See SECURITY_DESIGN.md §5.

## Phase 14 — Documentation & portfolio
- README (problem, solution, features, architecture, screenshots/GIFs, setup), finalise all docs, MODEL_EVALUATION.md, recorded demo video of the `full` profile, CHANGELOG, CONTRIBUTING, release tag v1.0.
- ✅ P14 release pass (2026-12-12): a browser walk-through of the customer, agent and admin workflows on a seeded local stack, and fixes for what it found. SLA targets met late are settled history (`met_at` on each target, so the badge never counts from them). Resolved tickets run no SLA clock (migration 0018). The SLA sort puts active tickets with nothing pending before finished ones. SLA policies are listed by urgency, detail pages have tab titles, and the staff sidebar stays in place while scrolling. The README is rewritten with screenshots and known limitations.
- Still open: recorded demo video, release tag.

## MVP cut line
If time is limited, **Phases 1–8 + P9-T1/T2** form a complete, demonstrable v1.0-core. Phases 10–11
(BI and full import UI) are still strongly recommended because they show the data-engineering and analytics skills this portfolio is meant to demonstrate.
