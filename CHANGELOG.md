# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). The Phase 0 entry at the end predates versioning.

## [Unreleased]

## [1.0.0] - 2026-12-12

First tagged release. The entries below cover the work since Phase 0.

### Fixed
- SLA badges (release pass, migration 0018). A target met late (state `breached`) no longer counts as overdue on an active ticket: each target in the API now has `met_at`, the badge counts only targets with none, and the workspace says "met late". When nothing is pending (a reopened or finished ticket), the badge is a fixed "SLA breached". Resolved tickets run no SLA clock: `sla_next_due_at` is NULL for them as for closed ones, and the SLA sweep skips them, so they no longer sort as due, appear in Breaching or raise alerts. "SLA due soonest" lists active tickets with nothing pending before finished ones. Demo seed: a crash and partial writes fixed; finished tickets get a fixed SLA badge.
- SLA policies are listed by priority (critical first), not alphabetically. Ticket, article and import pages name themselves in the browser tab. The staff sidebar stays in place while the page scrolls.
- AI triage panel: a ticket older than seven days with no analysis (imported, or created before the AI service ran) is never picked up by the sweep, yet the panel said "Analysing…" for a minute. It now offers **Retry analysis** at once and says such tickets are analysed on request. The signed-in user's name and address are truncated to one line each, so the portal header no longer wraps.

### Changed
- README rewritten for the release: what is implemented, architecture, evaluation summary, local setup with demo data, screenshots and known limitations. `frontend/AGENTS.md`, which `next dev` generates for coding agents, is no longer tracked.

### Added
- API security headers (SEC-FU-2, Phase 12 PR A): every API response carries `nosniff`, `X-Frame-Options: DENY`, a `default-src 'none'` CSP, `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy: same-origin` and `Cache-Control: no-store` unless it sets its own. Dependency audit workflow (pip-audit and pnpm audit; lockfile changes, main, weekly).
- Lite job backend for free hosting (Phase 13): `RESOLVEAI_JOB_BACKEND=inline` runs the worker's jobs (same functions and timeouts) as tasks in the API process with no Redis and no worker; `POST /internal/cron/{job}` with `X-Cron-Secret` starts a scheduled job (404 unless inline mode and a 32+ character `RESOLVEAI_CRON_SECRET` are set); `.github/workflows/cron.yml` calls it every 15 minutes and nightly once the demo URL and secret are configured. Readiness checks only the database in inline mode.
- Production image (Phase 13): `backend/Dockerfile` target `prod`, with the released models baked in and hash-checked at build time, running as a non-root user. With every model loaded and jobs inline, the API peaks at ~360 MiB under the free tier's 512 MB; CI measures this on every run.
- HSTS and `upgrade-insecure-requests` on HTTPS-only frontend builds (Phase 13): `RESOLVEAI_HTTPS=true` at build time, or any Vercel build; local, `next start` and CI builds are unchanged. `infra/scripts/smoke-demo.sh` checks a deployed demo: health, database, docs and cron locked down, frontend security headers, the HTTP-to-HTTPS redirect, the `/api` proxy and an optional login.
- Hosted demo deploy (Phase 13): `render.yaml` and `.github/workflows/deploy.yml`, which migrates the demo database and then deploys the exact commit CI tested; idle until its secrets are configured. Self-serve organisation signup is off on the demo (D-10).

### Fixed
- The API's memory use with the ONNX embedder (Phase 13): the model is loaded from its file instead of from a bytes copy, ONNX Runtime no longer keeps its arena and planned buffers, and the knowledge base search shares the jobs' embedder instead of loading a second one.

### Fixed
- Accessibility (Phase 12 axe audit): loading placeholders in the ticket workspace, knowledge base and notifications were labelled without a role, so screen readers ignored them (now status regions); the light theme's destructive colour failed WCAG AA contrast on its tinted buttons (now red-700). `e2e/accessibility.spec.ts` checks the main pages against WCAG 2.1 A/AA with axe-core (`@axe-core/playwright` 4.14.1, dev only).

### Changed
- Phase 10 closed (2026-12-11). Isolation Forest (P10-T4) and LLM narrative rephrasing with a number validator (P10-T5) are deferred as optional enhancements; insights keep their template narratives.

### Added
- Historical ticket import backend (P11-T1 to P11-T3, Phase 11 PR A). Migration 0017 `import_jobs` and `import_row_errors` (forced RLS), `tickets.import_job_id`, the ids-only `stalled_import_jobs()`. `/imports` API for `imports.manage`: upload a CSV as a `text/csv` body (9.5 MiB, 100,000 rows, encoding and delimiter sniffed, preview and suggested mapping; 5 uploads per organisation per hour), mapping and options, a background dry run with per-row errors and duplicates (`/issues`, audit-logged `errors.csv`), then an all-or-nothing background import with progress and cancel. Duplicates by external id and content hash, within the file and against existing tickets; imported tickets keep their historical times, get no SLA due times and are not auto-assigned; analysis is queued on request. Worker `process_import` and a stall sweeper. Tests: CSV and row rules, API flow, idempotent re-import, cancel and failure rollback, organisation separation, security harness; a 100k-row timing check (opt-in).
- Import wizard (P11-T4, Phase 11 PR B): `/app/imports` with upload and the import history, and one page per import for mapping (suggested, with a preview), the dry run's results (row-level errors and duplicates, CSV report), a confirmed import with live progress and cancel, and the outcome. "Imports" in the admin sidebar. The API client sends a picked file as a raw body. Component and Playwright tests (full flow, re-import finds only duplicates, refused files, incomplete mapping, cancel, agents and other organisations refused); CI's E2E job runs an import-only worker.
- Insights API and page (P10-T3, Phase 10 PR B). `GET /insights` (status filter; newest window, then score; at most 200), `GET /insights/{id}` with evidence, `POST /insights/{id}/status` (acknowledge, dismiss, reopen; audited as `insight_status_changed` only when the status changes) and `POST /insights/run` (the nightly rebuild and detectors for the caller's organisation now, at most once per 10 minutes, 429 with `Retry-After` otherwise); admins only (`analytics.view`), all routes in the security harness. `/app/insights`: status tabs, one card per insight (what changed against its baseline, % change, periods), acknowledge / dismiss / reopen, Check now, and evidence on demand (the test and its statistics, the daily series newest first, a link to the inbox filtered to the tickets behind it). Tests: API integration, components, Playwright.
- Daily metrics and statistical insights (P10-T1, P10-T2, Phase 10 PR A). Migration 0016 `daily_ticket_metrics` and `business_insights` (forced RLS) and the ids-only `insight_organizations()`. Nightly `run_insights` job rebuilds each organisation's recent daily metrics (local days, all and per category) idempotently and runs three explainable detectors: volume spike (weekly z-score), negative-sentiment shift (two-proportion z-test) and resolution-time increase (Mann-Whitney U). Each insight stores its values, periods, score, evidence with an inbox filter link and a template narrative; one per episode, status kept on re-runs. Seeded planted-anomaly evaluation (synthetic) in MODEL_EVALUATION.md. Tests: hand-computed detectors, evaluation floors, pipeline (timezone, idempotency, isolation), security harness.
- Workload and auto-assignment (P9-T3, Phase 9 PR B). Migration 0015 `agent_profiles` and `agent_skills`; `/workload`, `PUT /agents/{id}/profile` (audited) and `/assignment-settings` (off by default). New tickets go to an available person with room, preferring the category's skilled staff, then the least loaded, then whoever waited longest; nobody with room leaves the ticket unassigned. Workload page (open vs capacity, SLA at risk/breaching, skills) with the switch and profile editing. Tests: fairness rules, API flow, security harness, components, Playwright.
- SLA management (P9-T1, P9-T2, Phase 9 PR A). Migration 0014: `sla_policies` (per priority, optionally per category; one active policy per target; never deleted), ticket due times and a generated next-due column, notification types `sla_at_risk` and `sla_breached`. `/sla-policies` API (audit-logged) and Settings → SLA policies. Due times are set on creation and recomputed from the creation time on priority or category changes, including accepted AI suggestions. A per-minute `sweep_sla` job records at-risk (80 %) and breach events once per target and notifies the assignee or, when unassigned, the admins. Inbox: SLA-due default sort, At risk and Breaching views, SLA badge; workspace shows both targets. Analytics SLA compliance (first response and resolution) replaces "not configured" once a policy exists; the demo organisation gets one policy per priority. Tests: frozen-clock SLA arithmetic, API, recomputation, sweep idempotence and recipients, hand-computed compliance, security harness, components and a Playwright flow.
- Analytics API and dashboard (P8-T2, P8-T3, Phase 8 PR B). `GET /analytics/summary`, `/trends`, `/distribution`, `/agents`, `/sla` and `/export` (CSV, audit-logged, formula cells neutralised) for `analytics.view`, with local-day periods in the organisation's timezone (at most 366 days) and category, priority and agent filters; all routes in the security harness. `/app/analytics`: filter row with 7/30/90-day presets, KPI tiles compared with the previous period, tickets created/resolved per day or month, breakdown by category, priority, status or sentiment, agent table, CSV downloads; SLA compliance shown as not configured. Charts are plain HTML in one contrast-checked hue per theme, each with hover tooltips and a table view; no chart dependency.
- Analytics metric layer and demo data (P8-T0, P8-T1, Phase 8 PR A). `app/modules/analytics/metrics.py` implements PRODUCT_REQUIREMENTS §6: totals, open snapshot, resolved, resolution rate, mean and median resolution and first-response times (unanswered tickets counted separately), escalation, reopen and CSAT, each with the previous equal-length period; daily and monthly trends in the organisation's timezone with empty days as 0; category, priority, status and sentiment distributions; agent table. Filters: category, priority, agent. SLA compliance says "not configured" until Phase 9. Tested against hand-computed fixtures, including another organisation's data never counting. `python -m app.modules.analytics.demo_seed` creates a marked demo organisation (Northwind Goods (demo), `demo.resolveai.invalid` addresses) and replays a deterministic 120-day, 400-ticket history through the ticket service with a simulated clock; ticket creation now takes its time from the service clock like messages and events.
- Reply assistant (P7-T4, P7-T5, Phase 7 PR D). LLM providers `none` (default, passages only), `ollama` and `openai_compatible` (`RESOLVEAI_LLM_*`); versioned grounded prompt `reply-v1`; sufficiency gate (0.427, from the P7-T3 dev half); citation validator (missing sources, uncited numbers/money/durations). Migration 0013 `ai_response_suggestions` audits every draft (retrieved ids and scores, model, prompt version, outcome, flags, latency) and the agent's decision (used with the sent reply, or discarded). `POST /tickets/{id}/reply-suggestions`, `GET /reply-suggestions/{id}`, `POST /reply-suggestions/{id}/decision`. Composer: Suggest reply with sources, flagged sentences, Use draft (markers removed) and Discard; nothing is sent by the assistant. Evaluation by automatic checks with `qwen2.5:7b` (`infra/scripts/rag-eval.sh`): out-of-scope declined 16/16, valid citations 100%, every policy-like sentence cited in 55% of drafts.
- Demo knowledge base and retrieval evaluation (P7-T3, Phase 7 PR C). `ml/demo_kb`: 25 synthetic Northwind Goods articles and 82 questions (66 in scope, 16 out of scope), written before any run. `infra/scripts/kb-eval.sh` indexes them with the worker's job in the test database and queries the API's `hybrid_search` in three modes: test recall@5 1.000 / MRR 0.877 hybrid, 0.929 meaning only, 0.728 keywords only; sufficiency threshold 0.427 chosen on dev for the reply assistant.

### Fixed
- Knowledge base keyword retrieval OR-s the query's words; the AND of every word (`websearch_to_tsquery`) matched almost no whole questions (found by the P7-T3 evaluation).
- Knowledge base search (P7-T2, Phase 7 PR B). Migration 0012 `knowledge_chunks` (vector, generated full text, HNSW + GIN, RLS) and the `kb_articles_to_index` sweeper lookup; the article version now moves only on content changes. Heading-aware chunking (≤ 200 embedder tokens, 40 overlap); the worker's `index_article` job indexes published articles and removes unpublished ones (sweeper every minute). Hybrid retrieval (pgvector + Postgres full text, Reciprocal Rank Fusion, keyword-only fallback): `GET /kb/search` and `GET /tickets/{id}/kb-suggestions`. UI: KB content search with passages, index state for managers, a Knowledge card in the ticket workspace. The API container mounts the models read-only to embed queries.
- Knowledge base articles (P7-T1, Phase 7 PR A). Migration 0011 `knowledge_articles` (RLS, versioned, no DELETE). `/kb/articles` API: drafts, publish, edit, archive ("delete" archives), If-Match on every change, published-only for agents (`kb.read`), every state for `kb.manage`, title search, counts; publish/archive audited. Staff app: Knowledge base list, new article, Markdown editor with preview (react-markdown + remark-gfm, no raw HTML, no remote images) and a read view for agents. Routes and table in the security harness; Playwright flow.
- Priority scorer evaluation (P6-T4, PR B). D9 Mendeley "Help Desk Tickets" (CC BY 4.0, evaluation only, pinned sha256): 356 real B2B help-desk tickets with the company's operational priority as weak labels, mapping fixed before the run. `python -m resolveai_ml.priority evaluate` scores the backend's `priority.py` file as shipped, untuned, with the shipped models: test agreement 0.273 [0.211–0.340] vs 0.423 for always-Medium, quadratic kappa 0.079 [0.001–0.154]; reported as agreement, not accuracy.
- Priority recommendation (P6-T4, PR A). `ml_runtime.priority` scores category, security and urgency terms, negative sentiment, repeat contacts (7 days) and other customers' similar tickets (24 hours) with the AI_ML_STRATEGY §3.3 weights, versioned `priority-rules-v1`, not tuned; sentiment alone never lifts a ticket above Medium (FR-4.4). `GET /tickets/{id}/ai-analysis` returns the level, score, every reason and the signals not counted; `POST .../apply-priority` (If-Match and the level the agent saw) sets it as the agent's choice with the reasons in the event. The AI triage card shows it with Set priority. Unit tests per rule.
- Similar tickets in the ticket workspace (P6-T3, PR B). A "Similar tickets" card lists the five most similar tickets (status, similarity, category, dates, latest agent reply) with "Possible duplicate" hints at the organisation's threshold, Mark as duplicate (after a confirmation dialog), Not a duplicate, Unlink and a Linked tickets list; the history words link events. Settings → AI triage adds the hint switch and threshold (70–99 %, default 95, labelled a starting point rather than a validated value). Unit tests and a Playwright flow (stubbed similar list, real links API).
- Similar tickets and ticket links API (P6-T3, PR A). `GET /tickets/{id}/similar` returns the organisation's top-5 (up to 10) nearest tickets by the active embedder (pgvector HNSW, iterative scan, 365-day window) with similarity, status, category and the latest public agent reply. Possible-duplicate hints are computed on read from new organisation settings `duplicate_threshold` (0.70–0.99, default 0.95: a starting point, not a validated threshold) and `duplicate_suggestions_enabled`, in `/ai-settings`. Migration 0010 `ticket_links` stores agents' decisions (confirmed or rejected, one row per unordered pair, RLS, no DELETE). `POST /tickets/{id}/links` and `/links/reject` record `ticket_linked`, `ticket_unlinked` or `duplicate_suggestion_rejected` events and never close, merge or change either ticket. Routes and table are in the security harness.
- Similar-ticket evaluation (P6-T2): `python -m resolveai_ml.similarity evaluate` compares TF-IDF, MiniLM (shipped) and bge-small (pinned ONNX export, MIT) on every ticket pair of D7 ABCD dev/test and D6 BANKING77 test. Relevance is the datasets' authors' intent labels (weak supervision for intent similarity, not duplicate-detection accuracy). Threshold (precision ≥ 0.85) and model rule fixed before the run, applied on D7 dev only: MiniLM kept at 0.957. D7 test PR-AUC 0.409 [0.375–0.448] vs bge-small 0.383 and TF-IDF 0.292; ticket-level bootstrap CIs; ONNX/PyTorch parity checked. Report in `ml/reports/similarity/`.
- Ticket embeddings (P6-T1, PR B). Migration 0009 adds `ticket_embeddings`: one 384-d vector per
  ticket with its `ml_models` row, an HNSW cosine index and RLS (no DELETE for the app role). New
  tickets queue `embed_ticket` after commit. A per-minute sweeper uses the ids-only SECURITY
  DEFINER `ai_unembedded_tickets` to embed tickets with no vector from the active embedder
  (newest first, 200 a minute). That covers lost enqueues, backfill and model switches. In the
  security harness (table, INSERT probe, guards, least privilege).
- Embedder runtime (P6-T1, PR A; D-06 decided: ONNX). `ml_runtime.embed` runs
  `sentence-transformers/all-MiniLM-L6-v2` (Apache-2.0) from the model repository's own ONNX export
  at a pinned revision with `onnxruntime` + `tokenizers`, no torch: 384-d mean-pooled, unit-length
  vectors. The lock's new `embedding` entry fetches the publisher's files (sha256 checked) and
  carries the model's config; `ml_models sync` registers it. Parity fixture from the PyTorch
  weights (max |Δ| 4.1e-07). onnxruntime telemetry off. CI caches fetched models by lock hash.
- AI triage panel (P5-T8, PR E). The ticket workspace shows the latest analysis to staff with
  `ai.view`: suggested category with confidence, needs-review and alternatives, sentiment, model
  versions, Apply (If-Match) and Retry analysis, with pending (polling up to a minute), failed and
  partial states. History shows AI-made changes as "AI" and accepted suggestions in words.
  Settings gains an AI triage tab for auto-apply and the confidence threshold.
- AI triage API (P5-T8, PR D). Staff can read a ticket's analyses
  (`GET /tickets/{id}/ai-analysis`, latest or `?all=true`) with the mapped organisation category
  and the model versions used. They can queue a re-run (`POST .../rerun`, 202) and accept the
  suggested category (`POST .../apply`, If-Match), recorded as the agent's `category_changed`
  event with the analysis id. Admins manage `GET/PATCH /ai-settings` (auto-apply, confidence
  threshold 0.5–0.99). All five routes are in the security harness (role matrix and
  cross-organisation checks). OpenAPI snapshot and frontend types regenerated.
- Ticket analysis job (P5-T8, PR C). New tickets are queued for `analyse_ticket` after commit. The
  worker stores category (top 3, confidence, needs-review at the organisation threshold) and
  sentiment in the new append-only `ticket_ai_analyses` (migration 0008, RLS), with the
  `ml_models` rows used. Advisory by default: `auto_apply_ai_category` (off) sets only an empty
  category, and records it as an `ai` event. Prediction errors are stored as `failed` with the
  error class only. A one-minute sweeper re-queues recent unanalysed tickets through an ids-only
  SECURITY DEFINER lookup, so ticket creation works with Redis or the worker down. No
  `tickets.ai_status` column (D-P5T8-1). Compose `migrate` registers fetched models, and the
  worker mounts `./models`.
- Model registry (P5-T7, PR B). Migration 0007 adds `ml_models`, a global table the app role
  can only read: one active version per task, and hash, URI, metrics, dataset and training
  config taken from `models.lock.json` and each model's checked `metadata.json`. Operator command
  `python -m app.modules.ml_models sync|list|activate` uses the owner role. Only locked versions
  can be registered, activated or loaded, and a row that differs from the lock is refused. Lock
  metrics are tested against the evaluation reports. CI's backend job fetches the released
  models, so the registry tests run there instead of skipping.
- Sentiment baseline (P5-T6, PR 2). `python -m resolveai_ml.sentiment train` tunes S0–S3
  (dummy, ComplementNB, LR word, LR word + char) by grouped 5-fold CV on GoEmotions train,
  applies the rule frozen in `d094dd5`, and scores the test split once: **S3 ships**, macro-F1
  0.726 [0.713–0.739]. `sentiment compare`
  runs the pinned cardiffnlp RoBERTa offline (optional `pretrained` dependency group; weights
  sha256-checked) on the same rows: 0.631. Report, model card, MODEL_EVALUATION
  section, 30 authored behaviour sentences (28/30). Out of domain.
- D8 GoEmotions (P5-T6, PR 1): train and test splits (Apache 2.0, google-research `7951440`,
  sha256 in the manifest) for sentiment only, with `GOEMOTIONS_SENTIMENT` (the authors' own
  grouping) frozen in `labels.py` before acquisition. Usable rows: train 36,172, test 4,539.
  Licence record lists the sentiment candidates not used (EmoWOZ non-commercial; others
  unverifiable). Data card, mapping page, strategy §3.2 revision, tests.
- Held-out classifier evaluation (P5-T5 PR 2). `python -m resolveai_ml.classifier evaluate`
  scores the shipped artifacts (sha256 checked against the report; no refitting or tuning) on
  ABCD dev + test (2,005 tickets, dataset scenario labels via the frozen map; also the
  provisional-map subset and rows with no near-duplicate in training) and the BANKING77 mapped
  subset (1,000 rows, independent human labels). Selected model: macro-F1 0.940 [0.928–0.952]
  and 0.661 [0.623–0.692]; D1-only model 0.282 and 0.441. Writes `heldout.json`, report §6,
  model card rows and two confusion figures; new `docs/MODEL_EVALUATION.md`. No human-labelled
  score exists or is claimed.
- D6 BANKING77 test split (CC BY 4.0, the authors' CSV pinned to `57ec275`, sha256 in the
  manifest) for **evaluation only**, with `BANKING77_EVAL` in `labels.py`: 25 intents → 5
  categories (1,000 of 3,080 rows), committed before any model run. Data card, licence record
  and mapping page; tests check every intent is decided and preprocessing never reads D6.

### Changed
- Gold-set labelling deferred (P5-T3, owner's decision 2026-12-06): no human labels exist and
  PR B (labels, κ) is cancelled. The classifier will be evaluated on D7 test + dev (the dataset's
  scenario labels, mapped) and an independent Banking77 subset (human intent labels, mapped);
  no model output or AI-generated label is used as ground truth. `ml/data/GOLD_SET.md`,
  AI_ML_STRATEGY §2.5, roadmap and ML READMEs updated.

### Added
- Easier gold-set labelling (P5-T3). `python -m resolveai_ml.gold label [--pass N]` serves the
  labelling page on 127.0.0.1 only (standard library) and saves every label to a git-ignored
  `ml/labelling/progress-passN.json`, merged label by label so a save never removes one; no
  download is needed and progress survives a cleared browser. `gold import --pass N` reads that
  file by default. The page gains a "saved to disk" line, first-visit instructions and a key
  table (**?**). Labels, categories, sample and blind design are unchanged.
- Ticket classifier training and evaluation (P5-T5, PR 1). `python -m resolveai_ml.classifier
  train` runs the approved matrix (dummy, ComplementNB, LR word, LR word+char, LinearSVC
  word+char; D1 only vs D1 + D7 train) with 5-fold grouped CV on the P5-T4 near-duplicate groups,
  class weights and macro-F1, applies the selection rule frozen in `configs.py` before the first
  run (selected: LR word 1–2 + char 3–5 on D1 + D7), evaluates the sealed D1 held-out split once,
  probes D1-only models on D7, and writes `ml/reports/classifier/` (EVAL_REPORT.md, MODEL_CARD.md,
  stats.json, figures) and git-ignored `ml/artifacts/<version>/` (joblib + metadata.json with
  sha256, checked before loading). Gold labels are never read; gold evaluation is PR 2.
- Preprocessing (P5-T4). `resolveai_ml.preprocess.text.prepare` (standard library only,
  `PREPROCESS_VERSION` 1, pinned by `ml/tests/fixtures/preprocess_golden.json` for the online
  runtime) maps URLs, emails, phone numbers, long numbers, D1 placeholders and D7 scrubbing tokens
  to one neutral token. `python -m resolveai_ml.preprocess` builds git-ignored
  `ml/data/processed/train.jsonl` (30,943 rows, deterministic) and the committed
  `ml/reports/preprocess/` report: training map from the guide's rules (`labels.TRAINING_D1/D7`;
  provisional map frozen for the gold strata), per-source deduplication, 30 rows dropped as
  near-duplicates of gold-set tickets, near-duplicate group ids, and a grouped D1 held-out split
  (≥ 0.9 similarity to training: 3.4% vs 47.9% for a random split).
- Gold-set labelling tools (P5-T3, PR A). `ml/labelling/GUIDE.md` (8 categories plus unclear,
  boundary rules 1–7, sentiment, examples from ABCD train, recorded ambiguities); an offline
  keyboard-driven labelling page (`ml/labelling/index.html`: no network by CSP, autosave and
  resume, JSON export and restore; shows only ticket text). `python -m resolveai_ml.gold sample`
  draws the 600-ticket sample (75 per category, seed 42) and the 90-ticket second pass, commits
  `ml/data/gold/sample.csv` (ids only) and writes git-ignored batches; `import` validates an export
  (batch, completeness, values, no quoted ticket text, three-day gap for pass 2); `report` writes
  label distribution, agreement with the provisional mapping and Cohen's κ.
- EDA and gold-set source (P5-T2). D7 ABCD (Action-Based Conversations Dataset, MIT, pinned to
  `6b8700c`, 10,042 conversations: train 8,034, dev 1,004, test 1,004) acquired as the gold-set
  source (test and dev splits; human-written role-play, not real tickets) and for the two
  categories D1 lacks (train split). `uv run python -m resolveai_ml.eda` generates
  `ml/reports/eda/` (Markdown report, stats.json, three figures; byte-identical on re-run):
  class balance, text lengths, duplicates and conflicting labels, label-revealing placeholders,
  near-duplicate leakage (D1 random split: 57% of test texts have a training text with
  similarity ≥ 0.9; D7 official split: 3.7%), and evidence for the open D1 intents. Label maps
  in `resolveai_ml.labels` (tested to cover every label in the files), LABEL_MAPPING.md with D7
  and preprocessing rules, GOLD_SET.md (75 per category from D7 test + dev, seed 42), D7 data
  card and licence record. New ML dependencies: scikit-learn, matplotlib.
- Dataset acquisition, licence record and data card (P5-T1). Licences of the six candidate
  datasets verified against their sources and recorded in `ml/data/LICENSES.md`. Only D1 (Bitext
  customer support, CDLA-Sharing-1.0) is acquired. D2 (CC BY-NC-SA 4.0) and D4 (licence
  unverified) are excluded; D3, D5 and D6 are recorded only. New `ml/` uv project (standard library
  only; pytest and ruff for development): `resolveai_ml.data.acquire` downloads a pinned upstream
  revision and moves it into git-ignored `ml/data/raw/` only if its sha256 matches the committed
  `ml/data/manifest.json`; `resolveai_ml.data.verify` re-checks offline. Measured D1: 26,872 rows,
  11 categories, 27 intents (the upstream card says 10 categories). Data card, provisional label
  mapping (with the two uncovered categories and the gold set's open text source recorded) and
  AI_ML_STRATEGY §2.4. CI gains an "ML (ruff, pytest)" job.
- Admin settings screens (P4-T6), frontend only on the existing APIs: a Settings item in the
  staff sidebar (shown to holders of `users.manage` or `settings.manage`) with tabs.
  **Team & invitations** lists staff with role, status and last sign-in; admins make others
  admin or agent and disable or enable them, each after a confirmation (disabling signs the
  person out everywhere), and the server's refusals (yourself, the last active admin) are shown
  in the dialog. Invite takes an email and role, checks them inline and shows the single-use link
  once (useful when email is off); invitations show status, inviter and expiry, and pending or
  expired ones can be revoked. What each staff role can do is listed from `GET /roles`.
  **Categories** lists active and inactive categories; admins add one (key suggested from the
  name), rename it (the key never changes) and deactivate or reactivate it. Loading, empty and
  error (retry) states throughout; phone and dark-mode layouts covered by E2E. No backend change,
  no migration, no new dependency.
- In-app notifications (P4-T4, FR-2.13): a bell in the staff top bar with the unread count
  (polled every 30 seconds and on window focus) and the latest 20 notifications in words, for
  assignments, customer replies and escalations; opening one marks it read and opens the ticket,
  and "Mark all read" clears them, with loading, empty and error (retry) states. Backend:
  `GET /notifications` (own, newest first, cursor paging, `?unread=true`),
  `GET /notifications/unread-count` and `POST /notifications/read` (`ids` or `all`), staff only;
  every query filters on the caller, other ids are ignored, and payloads stay pointers (no
  message text). Security harness routes and a new mutant (`notifications_not_filtered_by_user`,
  27 in total). shadcn `popover` added (no new package). No migration.
- Customer profile panel in the ticket workspace (P4-T3b, FR-2.12): agents and admins see the
  customer's contact details (email and phone links, external reference, portal account, customer
  since), ticket counts (total, open, resolved), past CSAT as PRODUCT_REQUIREMENTS §6 defines it
  (share of ratings at 4 or 5, mean, count) with the latest five ratings and comments, and the
  customer's other tickets (latest five, linked), with loading, empty and error (retry) states.
  On phones the panel follows the conversation. Backend: `GET /customers/{id}` (needs
  `tickets.read.all`; another organisation's customer is 404), registered in the security
  harness; the ticket list comes from the existing `GET /tickets?customer_id=`. No migration.
- Assigning others and escalation in the ticket workspace (P4-T3, D-P4T3-1..4): admins (who
  hold `tickets.assign.any` and `users.manage`) get "Assign to…", a dialog listing active staff
  from `GET /users` with search by name or email, an Unassigned choice, the current assignee
  marked, and loading, error (retry) and no-match states; a colleague disabled meanwhile is
  refused by the server (422) and the list reloads. Agents keep Assign to me / Unassign. Staff
  with `tickets.escalate` get "Escalate" with a required reason (up to 1,000 characters); the
  ticket moves to Escalated, keeps its assignee, the admins are notified and the customer still
  sees In progress. Tickets escalated before show "Escalated: Earlier". Backend: staff ticket
  responses carry `can_escalate`; new tests that a disabled colleague or another
  organisation's staff cannot be assigned (nothing changes, nobody is notified) and that an
  escalating admin is not notified. shadcn `dialog` added (no new package). The customer
  profile panel (FR-2.12) follows as P4-T3b.
- Ticket workspace (P4-T2, D-P4T2-1..3): `/app/tickets/[id]` (needs `tickets.read.all`; inbox
  subjects link here). Left pane: status, priority, category, assignee, customer and dates;
  a status select offering only the moves the server allows, priority and category selects, and
  Assign to me / Unassign following the agent rule (FR-2.8). Centre: Conversation (internal
  notes amber-tinted and labelled, attachment downloads) with a Reply / Internal note composer
  with up to 5 files (notes only once the ticket is closed), and History with every event in
  words. Every change sends `If-Match`; a refused change (409) shows the server's message and
  reloads the ticket. Loading, not-found, error (request ID, retry) states; responsive and
  dark-mode ready. Backend: staff ticket responses carry `next_statuses` (the targets of
  `POST /tickets/{id}/status` from the current status). E2E helpers for tenants moved to
  `e2e/support/tenant.ts`.
- Agent inbox (P4-T1, D-P4T1-1..3): `/app/inbox` (needs `tickets.read.all`; "Inbox" in the
  staff sidebar) with the views Mine (assigned to me, not closed; the default), Unassigned (not
  closed), Escalated and All; toggles for status and priority, category (inactive ones marked),
  assignee (Anyone, Me, Unassigned, and for admins every active staff member from `GET /users`),
  created and updated date ranges (local days, half-open; a reversed range is flagged and not
  sent), debounced search and six sort orders (highest priority first by default). The whole
  state is in the URL, so a filtered inbox can be bookmarked and the back button works; invalid
  URL values are dropped. Plain table with Load more, columns hidden on small screens; loading,
  empty, filtered-empty and error states. The TanStack Query data layer (one client per
  identity) moved to `components/data/` and now serves the staff app too. No backend change.
- Customer portal pages (P3-T6, D1–D5): `/portal/[orgSlug]` lists the customer's tickets with
  Active / Resolved / All tabs, search (2+ characters, debounced), a status filter, four sort
  orders and cursor paging ("Load more"); `/tickets/new` creates a ticket with subject,
  description, optional category and up to 5 files in one multipart request, then confirms with
  the reference and a link; `/tickets/[id]` (internal id in the URL, reference shown) shows the
  status, a timeline built from the ticket's dates, the public conversation with attachment
  downloads, a reply box with files while the ticket is active, "Yes, this is solved" and
  "Reopen" (with a required message, only while `can_reopen`) on resolved tickets, and a 1–5
  rating with an optional comment on resolved or closed tickets. Loading, empty, filtered-empty
  and error states (with request ID and retry); responsive and dark-mode ready. New
  `POST /portal/tickets/{id}/feedback` (one rating per Resolved or Closed ticket; 409 for a
  second one, 404 for another customer's ticket); customer tickets carry `can_rate` and
  `feedback`. API client: `FormData` bodies (browser-set boundary) and `responseType: "blob"`.
  New dependency `@tanstack/react-query` 5.108.1. shadcn-style `textarea`, `badge`, native
  `select`. Unit, component, backend, security-harness and Playwright tests; 1 new mutant
  (`feedback_customer_scope_dropped`, 26 in total).
- Ticket attachments (P3-T5, D-P3T5-1 to D-P3T5-4): ticket creation, customer replies, staff
  replies and internal notes accept `multipart/form-data` with up to 5 `files` (JSON bodies work
  as before). PNG, JPEG, PDF and UTF-8 text only; the declared type, extension and file
  signature must agree; 5 MiB per file, 9 MiB per request, 9.5 MiB per body, enforced while the
  body streams (below the Next.js proxy's measured 10 MiB). Safe file names (no paths, `..`,
  control or bidi characters). Storage abstraction with local-disk storage on a Docker volume:
  random organisation-scoped keys, staging files moved into place atomically, every file removed
  again if the request fails. Downloads at `/attachments/{id}/download` (staff) and
  `/portal/attachments/{id}/download` (customers) follow the message's visibility (customers
  never get internal notes' files) and force a download with no sniffing, scripts, framing or
  caching. Messages list their attachments. `RESOLVEAI_ATTACHMENTS_ENABLED=false` refuses
  uploads (`403 attachments-disabled`). Migration 0006: every attachment belongs to a message.
  New dependency `python-multipart` 0.0.34. Unit, integration and security tests; 3 new mutants
  (25 in total). No virus scanning yet (residual risk documented in SECURITY_DESIGN.md §3.2).
- Ticket schema (P3-T2, migration 0003): `ticket_categories`, `ticket_sequences`, `tickets`,
  `ticket_messages`, `attachments`, `ticket_events`, `customer_feedback`, `notifications`, with
  forced RLS, composite foreign keys (cross-organisation references are constraint violations),
  check constraints, full-text and trigram search indexes, and a `version` column raised by a
  trigger (optimistic locking). Least privilege: no DELETE on tickets, categories, sequences or
  feedback; messages and events immutable, events also guarded by an append-only trigger.
  Signup seeds the 8 default categories and the ticket sequence (prefix from the slug, e.g.
  `ACME-000123`); the migration backfills existing organisations. ORM models; security harness
  covers all 8 tables; 2 new mutants (16/16 caught); schema, constraint, cross-organisation,
  trigger, backfill and signup tests.
- Route guards and shells (P2-T7.6): browser-side guards for `/app/*` and the customer portal
  (signed-out visitors go to the area's login page with `next`, customers to their own portal,
  staff to `/app`; re-decided on every session change, so a logout in another tab moves this one
  too); staff app shell (collapsible sidebar with permission-filtered items, only existing
  pages; top bar with organisation, theme toggle, user and logout) and portal shell
  (organisation, My tickets, user and logout); `RequirePermission`; `useMe()`. Logout reports
  failures and keeps the user signed in. Portal login and registration moved into an `(auth)`
  route group (URLs unchanged). The P2-T7.5 signed-in placeholders are removed. Unit tests and
  Playwright tests of the login flow per role (admin, agent, customer) and every redirect.
- Auth pages (P2-T7.5): `/login`, `/signup`, `/invitations/accept` (token read from the URL
  fragment, then removed from the address bar), `/portal/[orgSlug]/login` and `/register`, built
  with react-hook-form and zod (client checks mirror the API limits). Sign-in runs under the
  session lock (`signInWith`); errors are mapped per flow (one generic login error, the
  `Retry-After` wait on 429, signup disabled, conflicts, password-policy field errors, request id
  on unexpected errors); customers land on their portal, staff on a safe `next` page under `/app`.
  Minimal signed-in placeholders at `/app` and `/portal/[orgSlug]` (the first routes that mount
  the session) with logout that reports failures. Home page links to log in and sign up. shadcn
  `input`, `label`, `card`, `alert`. Unit, component and Playwright tests.
- Browser session core (P2-T7.4, `frontend/src/lib/auth/`): `SessionManager` with the access token
  in memory only, restore from the refresh cookie, cross-tab coordination (one Web Lock serialises
  every refresh, sign-in and logout; tokens shared over BroadcastChannel and checked with
  `/auth/me` before any refresh), logout that reports failure instead of claiming success,
  sign-in generations (sign-in times) so late messages from older logins are ignored,
  `signed-out` messages that make every tab of that session re-check its token, a re-entrancy
  guard for the sign-in request (other calls from the same tab wait their turn), identity changes
  propagated to all tabs, a re-check when a page resumes from the back/forward cache,
  and a fallback mode that never refreshes when either browser API is missing;
  `createSessionClient` (one refresh-and-retry on `401 not-authenticated`); `safeNextPath` (no
  open redirects); `SessionProvider` / `useSession` (not mounted yet). Deterministic multi-tab
  simulation tests, including 300 seeded random schedules (100 with reordered logins) and a
  negative control for the reuse and overlap detectors. Protocol documented in SECURITY_DESIGN.md §2.4 and
  SYSTEM_ARCHITECTURE.md §6.
- Typed API client for the frontend (P2-T7.3, `frontend/src/lib/api/`): `createApiClient` /
  `apiFetch` (same-origin `/api/v1` paths only, encoded `..` and absolute URLs refused,
  `no-store`, `redirect: "error"`, access token from a hook as `Authorization: Bearer`,
  browser only) and `ApiError` built from Problem Details (code, status, request id,
  `Retry-After`, field errors; messages never contain bodies or tokens). TypeScript types are
  generated by `openapi-typescript` 7.13.0 (dev dependency) from a committed OpenAPI snapshot;
  `infra/scripts/export-openapi.sh` regenerates both, and CI fails on drift
  (`backend/tests/test_openapi_snapshot.py`, `pnpm api:types:check`). The snapshot is built from
  default settings only, so `.env` values cannot leak into it.
- Security headers and a **partial** Content Security Policy for every frontend page (P2-T7.2,
  `frontend/src/lib/security-headers.ts` via `next.config.ts` `headers()`): CSP (`'unsafe-inline'`
  scripts still allowed; `eval` only under `next dev`), `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy` (`no-referrer` on `/invitations/accept`),
  `Permissions-Policy`. `/api/*` proxied responses are unchanged; pages stay prerendered. Unit
  tests and browser tests (headers present, page works under the policy, `data:` scripts and
  `eval` blocked with a no-CSP control). Strict CSP (SEC-FU-1), backend headers (SEC-FU-2), HSTS
  and `upgrade-insecure-requests` (Phase 13) are recorded as follow-ups.
- Frontend test and E2E foundation (P2-T7.1): Vitest component tests in jsdom with React Testing
  Library (`*.test.tsx`; `*.test.ts` stay in Node), Playwright (Chromium, one worker, no retries)
  against `next start` and the Compose stack, with a fixture that fails tests on console errors or
  CSP violations, and three smoke tests (page renders, `/api` proxy reaches the backend, CI-only
  rate limit active). New blocking `e2e` job in `ci.yml` on every pull request and push to `main`
  (read-only token, pinned actions, no secrets, artifacts only on failure for 3 days).
  `RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE` is now passed to the API container by Docker Compose
  (default unchanged at 10; the E2E job sets 10000 in its throwaway `.env`). Dev dependencies only:
  `@playwright/test`, `@testing-library/react`, `@testing-library/dom`, `@vitejs/plugin-react`,
  `jsdom` (pinned).
- Isolation & permission test harness (P2-T6, `backend/tests/integration/security/`): a registry
  of every route and every relation (tables, views, materialized views, foreign tables; all
  non-system schemas) that CI enforces (undeclared objects, unsafe views, or route dependencies
  that differ from the declaration fail the build); route x role matrix over the real routes
  against the role matrix written out from SECURITY_DESIGN.md §3 (not read from the app),
  alternative path spellings, org A / org B cross-tenant checks for every id route and read
  response (with own-data positive controls), RLS probes for every tenant table as the app role,
  signed tokens with mismatched claims, tenant-context contracts and source scans. 255 tests, all
  real PostgreSQL/Redis.
- Security mutation testing (P2-T6): `infra/scripts/security-mutation.sh` and workflow
  `security-mutation.yml` (PRs touching the backend, the harness or its dependencies, weekly, on
  demand; read-only token, no secrets). 14 mutants, including a role-grant escalation; a mutant
  counts as caught when at least one of its detector tests fails with no setup errors. The
  manifest is validated (never empty, every patch listed and present); each run is classified
  caught / survived / broken patch / invalid.
- Invitations and user management (P2-T5): `POST/GET /invitations`, `DELETE /invitations/{id}`,
  public `POST /auth/invitations/accept`, `GET /users`, `PATCH /users/{id}`, `GET /roles`.
  Single-use 72-hour invitation tokens (SHA-256 stored), staff roles only; acceptance creates the
  account and logs in. Role changes and deactivation apply immediately (deactivation revokes all
  sessions); admins cannot change themselves and the last active admin cannot be removed.
- Outgoing email (P2-T5): SMTP mailer (Mailpit locally) with a disabled mode; without SMTP the
  invitation link is returned once to the inviting admin. Settings `RESOLVEAI_PUBLIC_APP_URL`,
  `RESOLVEAI_INVITATION_TTL_SECONDS`, `RESOLVEAI_SMTP_*`, `RESOLVEAI_MAIL_FROM`.
- Cursor pagination helper (`{items, next_cursor}`) for list endpoints (P2-T5).
- Stack checks: the API reaches Mailpit's SMTP port; `/api/v1/users` requires authentication.
- Authorisation and tenant context (P2-T4): `require(*permissions)` dependency (401 / 403, unknown
  keys rejected at route definition), `CurrentContext` (`TenantContext` with the role's permission
  keys, checked against the database on every request), `TenantDb` (request session bound to the
  caller's organisation) and the `TenantRepository` base (organisation filter on every query,
  no unscoped queries, cross-organisation writes rejected). Tests cover the full permission ×
  role matrix, cross-organisation 404s, rollback on error and RLS as a second layer.
- Auth endpoints (P2-T3) under `/api/v1/auth`: organisation signup (switchable with
  `RESOLVEAI_ORG_SIGNUP_ENABLED`), customer self-registration (links an existing customer profile
  with the same email), login, refresh, logout and `/me`. Refresh token only in an httpOnly,
  SameSite=Lax, path-restricted cookie; `X-Requested-With` required on refresh/logout; access-token
  checks include session, user status, role and permissions version on every request.
- Password policy for new passwords (P2-T3): 12+ characters, bundled common-password list (from
  SecLists, MIT), not the email or organisation slug; no composition rules.
- Per-IP rate limit on public auth endpoints (10/min, P2-T3), `Retry-After` on 429 responses, and
  trusted-proxy client IP resolution (`RESOLVEAI_TRUSTED_PROXIES`).
- Docker Compose now requires `RESOLVEAI_JWT_SECRET` for the API container (the worker never
  receives it), and the `.env.example` `change-me` placeholder is rejected at startup with a clear
  message until replaced.
- Authentication core (P2-T2, `backend/app/modules/auth/`): Argon2id password hashing (pwdlib +
  argon2-cffi, OWASP floor enforced, rehash on login), HS256 access JWTs with strict claim
  validation (PyJWT), opaque refresh tokens stored as SHA-256 with rotation, row locking and
  family-wide revocation on reuse, 7-day sliding / 30-day absolute session lifetime, logout and
  revoke-all primitives, and security audit events. No HTTP endpoints yet (P2-T3).
- Login throttling (P2-T2): per-account and per-IP failure counters in Redis (HMAC-keyed),
  exponential backoff capped at 15 minutes, identical behaviour for unknown accounts, and an
  in-memory fallback when Redis is unavailable.
- New settings: `RESOLVEAI_JWT_SECRET` (required in production) and the auth/throttling settings
  listed in `backend/README.md`.
- Identity and tenancy schema (P2-T1, migration `0002`): `organizations`, `permissions`, `roles`,
  `role_permissions`, `users`, `customers`, `auth_sessions`, `invitations`, `audit_logs`, with
  ORM models and UUIDv7 keys (`app/core/ids.py`).
- Forced Row-Level Security on every organisation-owned table, composite foreign keys for
  same-organisation references, and a trigger that rejects assigning another organisation's role.
- Pre-authentication resolver functions (`auth_resolve_organization`,
  `auth_resolve_session_organization`, `auth_resolve_invitation_organization`): return only an
  organisation id so login, refresh and invitation acceptance can bind the tenant before querying.
- Seeded permission catalogue (19 permissions) and system roles customer / agent / admin with the
  SECURITY_DESIGN.md §3 matrix.
- Append-only audit log (no UPDATE/DELETE privilege or policy, plus a trigger), pre-auth events
  with no organisation, and a CHECK rejecting credential-like metadata keys.
- 132 new backend tests: cross-organisation read/insert/update/delete/move attempts on every
  table, composite FKs, role scoping, pooled-connection reuse, secret storage, audit integrity,
  resolvers, privileges, seeds, migration up/down and ORM-to-database drift.
- GitHub Actions CI (P1-T6): `.github/workflows/ci.yml` on pull requests to `main` and pushes to
  `main`, with three parallel jobs. Backend: ruff, ruff format, mypy (strict), the full test suite
  and the 35 stack checks against the Docker Compose stack (random per-run passwords, no
  repository secrets). Frontend: `pnpm check` on Node.js 24 with a frozen lockfile. Secrets:
  gitleaks 8.30.1 (checksum-verified) over the full git history, values redacted. Read-only token,
  actions pinned to commit SHAs, job timeouts. Local reproduction in CONTRIBUTING.md.
- Frontend skeleton (P1-T5): Next.js 16 (App Router, Turbopack) + React 19 + TypeScript strict +
  Tailwind CSS v4 + shadcn/ui, managed with pnpm. Placeholder home page only.
- Same-origin API proxy (P1-T5): `/api/*` is rewritten (`beforeFiles`) to the backend origin in
  `RESOLVEAI_API_URL` (server-side only, validated: origin only, http/https, no credentials).
- Light/dark theme toggle (P1-T5) with no flash before hydration (inline `<head>` script), zinc +
  indigo tokens and Inter / JetBrains Mono fonts per the UI specification.
- Frontend tooling (P1-T5): ESLint (zero warnings), `tsc --noEmit`, Prettier, Vitest unit tests,
  `pnpm check` running all of them plus the production build.
- Database layer (P1-T4): async SQLAlchemy 2 engine with psycopg 3, connection pool configured
  from settings, request-scoped sessions (`DbSession`) that commit before the response is sent and
  roll back on any error.
- Organisation scoping (P1-T4): every transaction sets `app.org_id` transaction-locally
  (`set_config(..., true)`, equivalent to `SET LOCAL`) via an `after_begin` hook. Fail-closed RLS
  policy template `tenant_rls_statements()`.
- Alembic (P1-T4): async migrations that run only with the owner role, baseline revision `0001`
  (revokes the app role's write access to `alembic_version`), one-shot `migrate` Compose service.
  The API and worker never receive owner credentials.
- `GET /health/ready` (P1-T4): checks the database and Redis with timeouts. 200 or 503, no
  connection details exposed. The API container health check now uses it.
- Separate `resolveai_test` database; `infra/scripts/ensure-test-db.sh` (idempotent, for existing
  volumes) and `infra/scripts/test-backend.sh` (unit + integration tests) (P1-T4).
- 46 integration tests (P1-T4): tenant isolation (including pooled-connection reuse, rollback and
  concurrency), app-role permission limits, migrations, session commit/rollback, readiness, and
  sensitive-data logging regressions.
  Stack checks extended to 35.
- Monorepo layout: `backend/`, `frontend/`, `ml/`, `infra/` placeholders, each documenting its planned contents (P1-T1).
- `.editorconfig`, `.gitattributes`, `CONTRIBUTING.md` and this changelog (P1-T1).

- Backend skeleton (P1-T2): FastAPI app factory, typed settings, structlog JSON/console logging,
  `X-Request-ID` middleware, RFC 9457 problem+json error handling, `GET /health`, 21 tests,
  Ruff and strict mypy configuration. Managed with uv on Python 3.12.
- Local Docker Compose stack (P1-T3): PostgreSQL 17 + pgvector 0.8.7, Redis 8.8, API, ARQ worker
  (diagnostic `ping` job) and Mailpit. Loopback-only ports, no default passwords, non-root containers,
  hot reload.
- Database init script (P1-T3): `resolveai_owner` (migrations) and `resolveai_app` (runtime: no
  superuser, no BYPASSRLS, cannot create or drop tables), extensions `vector`, `citext`, `pg_trgm`,
  default privileges.
- `infra/scripts/check-stack.sh` (P1-T3): 26 checks covering health, port binding, roles and
  privileges, password authentication, pgvector, Redis, the queue round trip, the API and Mailpit.
  (Originally reported as 25 in error; corrected in P1-T4.)
- API error-type catalogue in `docs/API_DESIGN.md` §4 (P1-T2).

### Changed
- Phase 4 closed (P4-T5): the roadmap marks Phase 4 done, lists the tests behind each Phase 4 DoD
  item and the deferred items, and adds P4-T6 (admin settings screens). The README no longer says
  that no code exists: a status column separates implemented features (accounts and tenancy,
  ticketing, agent workspace) from planned AI/ML features, and the badges, status table, folder
  tree and getting-started text match the code. The backend and frontend READMEs say Phase 4 is
  complete. The security mutation job's timeout went from 30 to 45 minutes (27 mutants took
  20.5 minutes).
- Phase 3 closed (P3-T7, docs only): the roadmap marks Phases 0–3 and P2-T7, P3-T1, P3-T2 as done
  and lists the tests behind each Phase 3 DoD item. Corrected stale statements: SECURITY_DESIGN.md
  §5 no longer lists a sanitising Markdown renderer as a current protection (planned; messages are
  plain text), UI_UX_SPECIFICATION.md §2.1 gives the real invitation route `/invitations/accept`,
  and `frontend/README.md` describes the current pages and layout.
- SECURITY_DESIGN.md §2.2 trusted-proxy guidance corrected (P2-T7.2): the Next.js rewrite proxy
  forwards client-supplied `X-Forwarded-For` unchanged, so the Next.js server must not be listed
  in `RESOLVEAI_TRUSTED_PROXIES` unless a verified edge proxy sits in front of it.
- `infra/scripts/test-backend.sh` reads its test environment from the new shared
  `infra/scripts/test-env.sh` (also used by the mutation runner). No behaviour change (P2-T6).
- Error catalogue (API_DESIGN.md §4) now documents every error type the API returns
  (`invalid-credentials`, `invalid-session`, `not-authenticated`, `forbidden`,
  `invalid-invitation`, `too-many-requests`, `service-unavailable`); the first six were missing.
- Invitation links are no longer planned to be logged when SMTP is absent (SYSTEM_ARCHITECTURE.md
  §7); they are shown once to the inviting admin instead (P2-T5, approved 2026-12-02).
- `GET /api/v1/auth/me` uses the shared `CurrentContext` dependency (P2-T4); `Principal` was
  replaced by `TenantContext`. No API change.
- Backend lint: S105/S106 (hard-coded password heuristics) are ignored in `tests/`, which use
  fake passwords by design (P2-T2).

### Security
- Database errors no longer put data values into logs (P1-T4, found in PR #4 review). The engine
  uses `hide_parameters=True`, which removes SQLAlchemy's `[parameters: ...]` section. Unhandled
  database errors are logged as structured fields (SQLSTATE, constraint, table, column, SQL with
  placeholders, stack frames) instead of the raw exception text, because PostgreSQL messages
  can quote values (e.g. `DETAIL: Key (email)=(...) already exists`).
  The Alembic migration engine (owner role) also sets `hide_parameters=True`, so a failing data
  migration cannot print row values into migration output or CI logs.
- The runtime app role can no longer modify `alembic_version` (default privileges had granted it
  INSERT/UPDATE/DELETE) (P1-T4).
- The Postgres image trusts passwordless TCP connections on 127.0.0.1 inside the container by default.
  All TCP connections now require SCRAM passwords (P1-T3).

### Fixed
- `test_signup_creates_organisation_admin_and_session` failed on a slow CI runner (`expires_in`
  898, test expected 899–900): the response counts from when it is built, so over a second can
  pass after the token is issued. The test now accepts 890–900 (P4-T5, test only).
- The db health check could report healthy during first-run setup (socket-only temporary server),
  letting `migrate` start too early on a fresh volume. It now requires TCP plus a query against
  `resolveai` (P1-T4, review finding M3; reproduced 3/3 before, 0/3 after).
- `bind_tenant()` allowed re-binding a session to another organisation after a commit, which could
  serve cached objects without RLS. One session is now bound to one organisation (P1-T4, M4).
- Migration tests now reset the test database to a never-migrated state, so the `alembic_version`
  REVOKE is exercised on every run, not only the first (P1-T4, M2).
- ARQ log lines were printed twice (P1-T3).
- HTTP-client libraries (`httpx`, `httpcore`) logged full URLs, including query strings, at INFO level.
  They are now limited to WARNING to keep personal data out of logs (P1-T2).
- `.gitignore` used unanchored `data/` and `models/` patterns that would have hidden `ml/data/README.md` and any source package named `models` (P1-T1).

## 2026-12-01: Phase 0 complete

### Added
- Approved planning documentation: product requirements, system architecture, database design, AI/ML and dataset strategy, API design, UI/UX specification, security design, deployment strategy, development roadmap, risk register and Phase 0 summary.
- README, MIT licence and `.gitignore`.

[Unreleased]: https://github.com/Ihtisham001/ResolveAI/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/Ihtisham001/ResolveAI/releases/tag/v1.0.0
