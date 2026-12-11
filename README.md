<div align="center">

# ResolveAI

**AI-Powered Customer Support & Intelligence Platform**

Full-stack development · Machine learning · NLP · Data analytics · Generative AI (RAG)

[![CI](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml)
![Status](https://img.shields.io/badge/status-in%20development-orange)
![Phase](https://img.shields.io/badge/phases%200--10-complete-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Budget](https://img.shields.io/badge/budget-%E2%82%B90%20%2F%20open%20source-brightgreen)

</div>

> [!IMPORTANT]
> **This project is under active development.** Phases 0–10 are complete: the multi-tenant
> ticketing core, customer portal, agent workspace, AI/ML features, analytics, SLA management and
> business insights work end to end. **Data import, hardening and deployment (Phases 11–13) are
> not done yet.** The *Features* table below marks which is which, and progress is tracked in the
> [roadmap](#roadmap--status) and the [CHANGELOG](#changelog).

---

## The problem

Businesses receive hundreds or thousands of support complaints. Triage is mostly manual: someone
reads each message, guesses the category and urgency, picks an agent, and searches policy
documents to write a reply. It is slow and inconsistent. Worse, the **aggregate signal is lost**:
nobody notices that payment complaints tripled this week until customers have already churned.

## The solution

ResolveAI is a **multi-tenant customer support platform** that pairs a reliable ticketing core with
machine learning and analytics:

1. **Triage faster.** Trained models classify complaints, analyse sentiment, recommend priority (with reasons) and flag likely duplicates.
2. **Reply faster.** A retrieval-augmented assistant drafts responses grounded in the company knowledge base, with cited sources. It says so when it does not know, and a human must approve every reply.
3. **Understand *why*.** Analytics, SLA tracking and statistical anomaly detection turn ticket data into verified business insights ("Payment Issues up 2.9× vs the previous 4 weeks").

The goal is not just closing tickets. It is finding the recurring problems behind them.

## Features

| Area | Capability | Status |
|---|---|---|
| **Accounts & tenancy** | Organisations, customer / agent / admin roles, permission-based RBAC, invitations, strict tenant isolation (app layer + PostgreSQL Row-Level Security), security test harness with mutation testing | ✅ Implemented (with Team & invitations and Categories settings screens) |
| **Ticketing** | Customer portal, unique references, status workflow, conversations, internal notes, attachments, full audit history, search and filters, escalation, CSAT feedback | ✅ Implemented |
| **Agent workspace** | Inbox views and filters, ticket workspace, assignment, escalation, customer profile with past CSAT, in-app notifications | ✅ Implemented |
| **ML classification** | TF-IDF + Logistic Regression / Naive Bayes / Linear SVM, compared and tuned; confidence scores, model versions and human-review flags | ✅ Implemented (evaluated on public datasets, no hand-labelled set; see [MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md)) |
| **Sentiment & priority** | Pretrained vs self-trained sentiment models; transparent priority scoring that combines business rules and ML signals | ✅ Implemented (priority rules untuned; weak agreement with D9 operational priorities, reported as is) |
| **Duplicate detection** | Sentence-Transformer embeddings + pgvector similarity, threshold chosen on weakly labelled intent pairs (not duplicate accuracy), human-confirmed linking | ✅ Implemented |
| **RAG assistant** | Knowledge-base chunking, hybrid (vector + full-text) retrieval, local open-source LLM via Ollama, citations, abstention when evidence is missing; drafts only, never sent | ✅ Implemented (automatic checks only, no faithfulness score; only 55% of drafts cite every policy-like sentence) |
| **Analytics** | Resolution rate, first-response time, CSAT, escalation and reopen rates against the previous period, category/priority/status/sentiment breakdowns, daily and monthly trends, agent performance, CSV export, all from documented SQL definitions; deterministic demo data | ✅ Implemented (demo figures are synthetic) |
| **SLA & assignment** | Configurable SLA policies, breach detection, workload- and skill-based auto-assignment | ✅ Implemented (escalation rules and business-hours calendars are optional enhancements) |
| **Business intelligence** | Daily aggregates, rolling z-score / trend tests, Isolation Forest; every insight carries its evidence and comparison period | ✅ Daily metrics, statistical detectors, stored insights with evidence, insights API and page (Phase 10); Isolation Forest and LLM rephrasing deferred |
| **Data import** | CSV ingestion with column mapping, validation, cleaning, de-duplication and error reports, processed in the background | ✅ Upload, mapping, dry run with row-level errors and duplicates, all-or-nothing background import with progress and cancel, import wizard (Phase 11) |

## Technology stack

| Layer | Technologies |
|---|---|
| Frontend | Next.js, React, TypeScript, Tailwind CSS, shadcn/ui, Recharts, Lucide |
| Backend | Python, FastAPI, SQLAlchemy 2, Pydantic, Alembic |
| Database | PostgreSQL 17, pgvector, full-text search |
| ML / NLP | scikit-learn, Sentence Transformers, Hugging Face, PyTorch (where justified), Pandas, NumPy |
| Generative AI | Retrieval-Augmented Generation, Ollama (local open-source LLMs) |
| Background jobs | Redis + ARQ workers |
| Testing | Pytest, Vitest, Playwright |
| DevOps | Docker, Docker Compose, GitHub Actions |
| Hosting (demo) | Vercel (frontend) · Render free tier (API) · Neon free tier (Postgres + pgvector) |

Everything is free and open source. **The project is designed for a ₹0 budget**, with no paid API as a mandatory dependency.

## Architecture

A **modular monolith**: one FastAPI codebase with strictly separated domain modules, run as an
API process and a background worker that hosts the ML models. AI features degrade gracefully, so
ticket management keeps working even if every model is offline.

```mermaid
graph LR
  C[Customer / Agent / Admin] --> FE[Next.js frontend<br/>same-origin /api proxy]
  FE --> API[FastAPI API]
  API --> PG[(PostgreSQL + pgvector<br/>Row-Level Security)]
  API --> R[(Redis)]
  W[Worker: ML inference,<br/>embeddings, RAG indexing,<br/>imports, SLA, BI jobs] --> R
  W --> PG
  W -.optional.-> LLM[Ollama local LLM]
```

Full details: [System architecture](docs/SYSTEM_ARCHITECTURE.md) · [Database design & ER diagram](docs/DATABASE_DESIGN.md) · [Security & multi-tenancy](docs/SECURITY_DESIGN.md)

## AI/ML approach

- **Real, evaluated models only.** Each model is trained or evaluated on documented public datasets, and reports accuracy, macro precision/recall/F1 and confusion matrices on held-out data.
- **Honest metrics.** Synthetic datasets inflate scores, so the headline metric comes from a separately hand-labelled, realistic evaluation set.
- **Humans stay in control.** AI suggests; agents accept, override, or send. No automatic replies or merges.
- **Grounded generation.** RAG answers cite their sources and abstain when retrieval is insufficient.

See [AI/ML strategy & dataset plan](docs/AI_ML_STRATEGY.md). Model evaluation reports will be published in `MODEL_EVALUATION.md` once models are trained.

## Roadmap & status

| Phase | Scope | Status |
|---|---|---|
| 0 | Product planning & architecture | ✅ Complete |
| 1 | Repository & development environment | ✅ Complete |
| 2 | Authentication, organisations, RBAC | ✅ Complete |
| 3 | Customer portal & ticket management | ✅ Complete |
| 4 | Agent workspace & conversations | ✅ Complete (plus admin settings screens, P4-T6) |
| 5 | ML classification & sentiment | ✅ Complete |
| 6 | Duplicate detection & priority | ✅ Complete |
| 7 | Knowledge base & RAG assistant | ✅ Complete |
| 8 | Support analytics | ✅ Complete |
| 9 | SLA management & smart assignment | ✅ Complete (escalation rules deferred, P9-T4) |
| 10 | AI business intelligence & anomaly detection | ✅ Complete (Isolation Forest P10-T4 and LLM narrative rephrasing P10-T5 deferred) |
| 11 | Historical data import | Planned |
| 12 | Testing, security & optimisation | Planned |
| 13 | Docker, CI/CD & deployment | Planned |
| 14 | Documentation & portfolio release | Planned |

Task-level plan: [DEVELOPMENT_ROADMAP.md](docs/DEVELOPMENT_ROADMAP.md)

## Documentation

| Document | Contents |
|---|---|
| [Product requirements](docs/PRODUCT_REQUIREMENTS.md) | Problem, scope, functional & non-functional requirements, metric definitions, user stories |
| [System architecture](docs/SYSTEM_ARCHITECTURE.md) | Components, auth/ticket/AI/RAG/analytics flows |
| [Database design](docs/DATABASE_DESIGN.md) | ER diagram, tables, constraints, multi-tenancy |
| [AI/ML strategy](docs/AI_ML_STRATEGY.md) | Datasets, models, evaluation protocols |
| [API design](docs/API_DESIGN.md) | Endpoint plan and conventions |
| [UI/UX specification](docs/UI_UX_SPECIFICATION.md) | Pages, navigation, workflows |
| [Security design](docs/SECURITY_DESIGN.md) | Threat model, auth, RBAC, tenant isolation |
| [Deployment strategy](docs/DEPLOYMENT_STRATEGY.md) | Zero-cost local and hosted setup |
| [Risk register](docs/RISK_REGISTER.md) | Risks, limitations, mitigations |
| [Phase 0 summary](docs/PHASE_0_SUMMARY.md) | Decisions log and checklist |

## Repository structure

```
ResolveAI/
├── backend/     # FastAPI modular monolith (auth, tickets, customers, notifications; ML runtime from Phase 5)
├── frontend/    # Next.js customer portal, agent workspace and admin settings
├── ml/          # Offline ML: datasets, licence records, EDA report; training next
├── infra/       # Docker Compose, PostgreSQL init, stack and test scripts
├── docs/        # Approved planning & design documentation
├── CONTRIBUTING.md · CHANGELOG.md · LICENSE
└── README.md
```

Each folder's README describes what it contains and what comes next.

## Getting started

What runs today: the **local stack** (PostgreSQL + pgvector, Redis, API, background worker,
Mailpit), the **API** (authentication, organisations and roles, invitations, tickets with search,
attachments and feedback, assignment and escalation, customer profiles, notifications) and the
**web app** (organisation signup and staff login, the customer portal, and the agent inbox and
ticket workspace, and admin settings for the team and categories). There is no demo-data script yet (planned in P8-T0): sign up an organisation at
`/signup`, then register a customer at `/portal/<your-org-slug>/register`. Invite agents from
**Settings → Team & invitations** (the email arrives in Mailpit at http://localhost:8025; the
link is also shown to the admin once).

Requires Docker (Docker Desktop on macOS/Windows).

```bash
cp .env.example .env                 # set the passwords (e.g. openssl rand -hex 24)
docker compose up -d --build --wait  # start the stack
infra/scripts/check-stack.sh         # verify it
infra/scripts/test-backend.sh        # run all backend tests (unit + database integration)
```

Frontend (runs on the host, needs Node.js ≥ 22.12):

```bash
cd frontend && corepack enable pnpm && pnpm install
pnpm dev                             # http://localhost:3000, /api/* proxied to the API on :8000
pnpm check                           # lint, typecheck, format, unit tests, production build
```

Details: [infra/README.md](infra/README.md) · backend development without Docker: [backend/README.md](backend/README.md). · frontend: [frontend/README.md](frontend/README.md).

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE) · Contribution conventions: [CONTRIBUTING.md](CONTRIBUTING.md)

The MIT licence covers this repository's code. Datasets are not part of the repository and keep
their own licences: the classifier's training data is the
[Bitext customer support dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(© Bitext, CDLA-Sharing-1.0) together with the
[Action-Based Conversations Dataset](https://github.com/asappresearch/abcd) (© 2021 ASAPP Research,
MIT), both downloaded by a script. See [ml/data/LICENSES.md](ml/data/LICENSES.md).
