# ResolveAI — Phase 0 Summary, Checklist & Open Decisions

> Status: **Approved 2026-12-01**  ·  No application code has been written.

## 1. Deliverable index

| # | Deliverable | Document |
|---|---|---|
| 1 | Refined PRD | [PRODUCT_REQUIREMENTS.md](PRODUCT_REQUIREMENTS.md) §1–3 |
| 2 | Functional & non-functional requirements (+ metric definitions) | PRODUCT_REQUIREMENTS.md §4–6 |
| 3 | User stories & acceptance criteria | PRODUCT_REQUIREMENTS.md §7 |
| 4 | Module breakdown & dependencies | PRODUCT_REQUIREMENTS.md §8 |
| 5 | System architecture + flows (auth, ticket, AI/ML, RAG, analytics) | [SYSTEM_ARCHITECTURE.md](SYSTEM_ARCHITECTURE.md) |
| 6 | ER diagram & schema | [DATABASE_DESIGN.md](DATABASE_DESIGN.md) |
| 7 | AI/ML strategy | [AI_ML_STRATEGY.md](AI_ML_STRATEGY.md) §1, §3–5 |
| 8 | Dataset strategy | AI_ML_STRATEGY.md §2 |
| 9 | API plan | [API_DESIGN.md](API_DESIGN.md) |
| 10 | UI/UX spec | [UI_UX_SPECIFICATION.md](UI_UX_SPECIFICATION.md) |
| 11 | Security & multi-tenancy | [SECURITY_DESIGN.md](SECURITY_DESIGN.md) |
| 12 | Zero-cost dev & deployment | [DEPLOYMENT_STRATEGY.md](DEPLOYMENT_STRATEGY.md) |
| 13 | Roadmap | [DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md) |
| 14 | Risks & mitigations | [RISK_REGISTER.md](RISK_REGISTER.md) |

## 2. Key decisions taken in this draft (approve or challenge)

| # | Decision | Main alternative |
|---|---|---|
| K-01 | Modular monolith; `api` + `worker` processes from one image | Separate ML microservice |
| K-02 | Shared schema + `organization_id` + **Postgres RLS** + composite FKs | Schema-per-tenant |
| K-03 | ARQ (async, Redis) job queue with an `inline` fallback backend | Celery, RQ |
| K-04 | JWT access (memory) + rotating refresh cookie; Next.js same-origin `/api` proxy | Session cookies only; NextAuth |
| K-05 | UUIDv7 PKs + per-org human ticket references | bigint PKs |
| K-06 | Internal notes = messages with `visibility='internal'` | Separate notes table |
| K-07 | Priority = transparent weighted rules + ML signals, with reasons | Learned priority model (no labels available) |
| K-08 | One embedding model (all-MiniLM-L6-v2, 384-d) for duplicates + RAG | bge-small; separate models |
| K-09 | Hybrid retrieval (pgvector + Postgres FTS, RRF) with a sufficiency gate | Vector-only |
| K-10 | `full` (local) vs `lite` (free hosted) runtime profiles | Paid hosting (rejected: ₹0) |
| K-11 | Hosted: Vercel + Render + Neon + GitHub Actions cron; **not** HF Spaces | HF Spaces, Supabase, Oracle Free |
| K-12 | Model registry = DB table + versioned artifacts (no MLflow) | MLflow |

## 3. Open decisions: **resolved 2026-12-01**

All recommendations below were **accepted** by the project owner on 2026-12-01. The recommendation
column is now the decision of record.

**D-01 conservative assumption (hardware not specified):** development assumes **8 GB RAM, CPU-only
inference** (no discrete GPU assumed). Consequences: default local LLM = a 3–4B 4-bit quantised
model via Ollama; the transformer sentiment model is run for evaluation and is optional at runtime;
every heavy model is behind a config flag. If more capable hardware is confirmed later, only
configuration changes (e.g. switch to a 7B model).

| ID | Question | Decision |
|---|---|---|
| D-01 | **Your machine's specs** (Apple Silicon? RAM?). This determines the local LLM size and whether the transformer sentiment model is practical. | Tell me RAM; ≥ 16 GB → 7B model, 8 GB → 3B. |
| D-02 | **Hand-labelling effort:** are you willing to label ~600 gold tickets + ~500 duplicate pairs + ~300 priority examples (roughly 8–12 hours in total)? Without it, model metrics are only on synthetic data. | Yes. This is what makes the ML section credible. |
| D-03 | User belongs to **exactly one org** (simple, safer) vs global users with memberships. | One org. |
| D-04 | Add a 4th **Manager** role now, or keep 3 roles (permission model supports adding later). | Keep 3 roles now. |
| D-05 | Hosted demo LLM: **passages-only** (pure ₹0, no third party) vs optionally using a free-tier OpenAI-compatible API (no card, but text leaves the system and free terms can change). | Passages-only by default + recorded video of full local RAG; optional provider supported in code. |
| D-06 | Hosted embeddings: ONNX runtime on Render vs precomputed demo embeddings (new tickets on the demo then get no similarity). | ONNX if it fits in memory (test in Phase 13), else precompute. **Decided 2026-12-06 (P6-T1): ONNX.** The official ONNX export of the pinned embedder runs with `onnxruntime` + `tokenizers` (no torch); the Phase 13 memory test still applies. |
| D-07 | Hosted attachments: disable on demo vs free S3-compatible storage (most require a card). | Disable on demo; full support locally. |
| D-08 | Public or private GitHub repo? Public = unlimited free Actions minutes + CodeQL, and suits a portfolio. | Public from Phase 1 (no secrets ever committed). |
| D-09 | Demo company/brand and domain for KB articles (e.g. a fictional e-commerce store "Northwind Goods"). | Fictional e-commerce store (matches categories). |
| D-10 | Is self-serve organisation signup needed on the public demo, or only pre-seeded demo orgs + one-click role logins? | Pre-seeded demo orgs + one-click logins on the demo; signup works locally. |

## 4. Phase 0 completion checklist

- [x] Product requirements refined with CORE/ENH scoping
- [x] Functional & non-functional requirements with stable IDs
- [x] Metric definitions written
- [x] User stories + acceptance criteria for Customer, Agent, Admin
- [x] Module dependency map
- [x] Architecture + 6 flow diagrams (auth, ticket, AI/ML, RAG, analytics, deployment)
- [x] ER diagram + table-level schema + relationship rationale
- [x] Multi-tenancy design (4 layers) + isolation test plan
- [x] AI/ML strategy per component with evaluation protocol
- [x] Dataset candidates with sources (**licences still to be verified in P5-T1**)
- [x] API endpoint plan
- [x] UI page/navigation spec + workflows (**wireframes deferred to P3-T1**)
- [x] Security design
- [x] Zero-cost deployment plan with free tiers checked on 2026-12-01
- [x] Task-level roadmap with DoD per phase
- [x] Risk register
- [x] Open decisions D-01 … D-10 resolved (recommendations accepted 2026-12-01)
- [x] Phase 0 document set approved (2026-12-01)

Once both are done, Phase 1 starts with **P1-T1: initialise repository & monorepo layout**.
