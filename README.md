<div align="center">

# ResolveAI

**AI-Powered Customer Support & Intelligence Platform**

Full-stack development · Machine learning · NLP · Data analytics · Generative AI (RAG)

[![CI](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml)
![Status](https://img.shields.io/badge/status-in%20development-orange)
![Phase](https://img.shields.io/badge/phase-1%20dev%20environment-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Budget](https://img.shields.io/badge/budget-%E2%82%B90%20%2F%20open%20source-brightgreen)

</div>

> [!IMPORTANT]
> **This project is under active development.** Phase 0 (product planning and architecture) is complete.
> **No application code has been written yet.** Everything under *Features* below is **planned**, not implemented.
> Progress is tracked in the [roadmap](#roadmap--status) and the [CHANGELOG](#changelog) as each phase ships.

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

## Planned features

| Area | Planned capability |
|---|---|
| **Accounts & tenancy** | Organisations, customer / agent / admin roles, permission-based RBAC, invitations, strict tenant isolation (app layer + PostgreSQL Row-Level Security) |
| **Ticketing** | Customer portal, unique references, status workflow, conversations, internal notes, attachments, full audit history, escalation, CSAT feedback |
| **ML classification** | TF-IDF + Logistic Regression / Naive Bayes / Linear SVM, compared and tuned; confidence scores, model versions and human-review flags |
| **Sentiment & priority** | Pretrained vs self-trained sentiment models; transparent priority scoring that combines business rules and ML signals |
| **Duplicate detection** | Sentence-Transformer embeddings + pgvector similarity, thresholds chosen from labelled data, human-confirmed linking |
| **RAG assistant** | Knowledge-base chunking, hybrid (vector + full-text) retrieval, local open-source LLM via Ollama, citations, abstention when evidence is missing |
| **Analytics** | Resolution rate, first-response time, SLA compliance, CSAT, sentiment/category trends, agent performance, all from documented SQL definitions |
| **SLA & assignment** | Configurable SLA policies, breach detection, workload- and skill-based auto-assignment |
| **Business intelligence** | Daily aggregates, rolling z-score / trend tests, Isolation Forest; every insight carries its evidence and comparison period |
| **Data import** | CSV ingestion with column mapping, validation, cleaning, de-duplication and error reports, processed in the background |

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
| 1 | Repository & development environment | 🚧 In progress |
| 2 | Authentication, organisations, RBAC | Planned |
| 3 | Customer portal & ticket management | Planned |
| 4 | Agent workspace & conversations | Planned |
| 5 | ML classification & sentiment | Planned |
| 6 | Duplicate detection & priority | Planned |
| 7 | Knowledge base & RAG assistant | Planned |
| 8 | Support analytics | Planned |
| 9 | SLA management & smart assignment | Planned |
| 10 | AI business intelligence & anomaly detection | Planned |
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
├── backend/     # FastAPI modular monolith + online ML runtime   (placeholder; P1-T2)
├── frontend/    # Next.js customer portal, agent workspace, admin (skeleton; screens from P2)
├── ml/          # Offline datasets, training, evaluation reports   (placeholder; Phase 5)
├── infra/       # Docker Compose, DB init, deployment config       (placeholder; P1-T3)
├── docs/        # Approved planning & design documentation
├── CONTRIBUTING.md · CHANGELOG.md · LICENSE
└── README.md
```

Each folder's README describes what it will contain and which roadmap task creates it.

## Getting started

The project is in early development. What runs today is the **local infrastructure** (PostgreSQL +
pgvector, Redis, API, background worker, Mailpit), the **backend skeleton** (health endpoints,
logging, error handling, database layer) and the **frontend skeleton** (one placeholder page, theme
toggle, `/api` proxy). There are no product features yet.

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
