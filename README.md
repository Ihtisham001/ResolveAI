<div align="center">

# ResolveAI

**AI-assisted customer support and support-intelligence platform**

Full-stack development · Machine learning · NLP · Retrieval-augmented generation · Data analytics

[![CI](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ihtisham001/ResolveAI/actions/workflows/ci.yml)
![License](https://img.shields.io/badge/license-MIT-green)
![Budget](https://img.shields.io/badge/budget-%E2%82%B90%20%2F%20open%20source-brightgreen)

</div>

ResolveAI is a multi-tenant help desk with a customer portal, an agent workspace and an admin area.
It is built around a dependable ticketing core, and machine learning is added where it helps:
ticket classification, sentiment, priority recommendation, duplicate detection, and reply drafting
grounded in the knowledge base. It also has SLA tracking, analytics and statistical insights. It
is a portfolio project, and it runs locally with Docker. There is no public hosted demo (see
[Known limitations](#known-limitations)).

<p align="center">
  <img src="docs/screenshots/inbox.jpg" alt="Agent inbox with SLA badges, status and priority filters" width="32%">
  <img src="docs/screenshots/ai-triage.jpg" alt="Ticket workspace with AI triage (category, sentiment, priority) and similar tickets" width="32%">
  <img src="docs/screenshots/analytics.jpg" alt="Analytics dashboard comparing KPIs with the previous period" width="32%">
</p>
<p align="center"><sub>Screenshots of the local app with the synthetic demo organisation.</sub></p>

## The problem

Support teams triage by hand: someone reads every message, guesses its category and urgency, picks
an agent and searches policy documents to write a reply. That is slow and inconsistent, and the
aggregate signal gets lost. Nobody notices that payment complaints tripled this week until
customers have already gone.

## What ResolveAI does

| Area | What is implemented |
|---|---|
| **Accounts and tenancy** | Organisations; customer, agent and admin roles with permission-based RBAC; invitations by email. Tenants are isolated in the application and by PostgreSQL Row-Level Security, and checked by a security test harness with mutation testing. |
| **Customer portal** | Registration, tickets with attachments, conversations, reopening within a window, CSAT rating. Escalation and internal notes stay internal. |
| **Agent workspace** | Inbox views (mine, unassigned, at risk, breaching, escalated), search and filters, assignment, status workflow, escalation with a reason, internal notes, full ticket history, customer profile with past CSAT, in-app notifications. |
| **AI triage** | TF-IDF + logistic-regression category classifier and sentiment model, both with confidence scores and model versions. Suggestions below the organisation's threshold are flagged "Needs review". Transparent priority scoring lists the points behind each recommendation. Agents accept or override every suggestion. |
| **Similar tickets and duplicates** | MiniLM sentence embeddings in pgvector. Tickets above the organisation's threshold are flagged as possible duplicates; linking them is a human decision. |
| **Knowledge base and reply assistant** | Markdown articles with drafts, publishing and archiving. Heading-aware chunking and hybrid (vector + full-text) retrieval. Reply drafts come from a local LLM (Ollama), cite their sources, and abstain when the evidence is insufficient. Without an LLM, the assistant returns the relevant passages only. Nothing is sent automatically. |
| **SLA and workload** | SLA policies per priority (optionally per category), first-response and resolution targets, at-risk and breach alerts, workload view, and skill- and capacity-aware auto-assignment. |
| **Analytics** | Resolution rate, first-response and resolution times, escalation, reopen and CSAT, compared with the previous period. Trends, breakdowns, agent table and CSV export, all computed from documented SQL definitions. |
| **Business insights** | Nightly daily metrics and three explainable detectors (volume spike z-score, negative-sentiment two-proportion test, resolution-time Mann-Whitney U), each insight stored with its evidence. |
| **Historical import** | CSV upload with encoding and delimiter sniffing, suggested column mapping, a dry run with row-level errors and duplicates, an all-or-nothing background import with progress and cancel, and an error report. |

## Architecture

The backend is a **modular monolith**: one FastAPI codebase with separate domain modules, run as
an API process and a background worker. The worker hosts the ML models and runs the scheduled
jobs. The AI features degrade gracefully: ticket management keeps working if every model is
offline.

```mermaid
graph LR
  C[Customer / Agent / Admin] --> FE[Next.js frontend<br/>same-origin /api proxy]
  FE --> API[FastAPI API]
  API --> PG[(PostgreSQL 17 + pgvector<br/>Row-Level Security)]
  API --> R[(Redis)]
  W[ARQ worker: ML inference,<br/>embeddings, KB indexing,<br/>imports, SLA sweep, insights] --> R
  W --> PG
  W -.optional.-> LLM[Ollama local LLM]
```

| Layer | Technologies |
|---|---|
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS, shadcn/ui, TanStack Query |
| Backend | Python 3.12, FastAPI, SQLAlchemy 2, Pydantic, Alembic, ARQ |
| Data | PostgreSQL 17, pgvector, PostgreSQL full-text search, Redis |
| ML / NLP | scikit-learn, Sentence Transformers (MiniLM, exported to ONNX for serving), pandas, NumPy |
| Generative AI | Retrieval-augmented generation, Ollama (e.g. `qwen2.5:7b`), optional OpenAI-compatible endpoint |
| Testing | pytest (unit, integration, security harness), Vitest, Playwright with axe-core |
| DevOps | Docker Compose, GitHub Actions (CI, dependency audit, security mutation tests) |

More detail: [system architecture](docs/SYSTEM_ARCHITECTURE.md) ·
[database design](docs/DATABASE_DESIGN.md) · [security design](docs/SECURITY_DESIGN.md) ·
[API design](docs/API_DESIGN.md).

## Models and evaluation

Every model is trained or evaluated on documented public datasets, and the reports state what the
numbers do and do not mean. Headline figures from [MODEL_EVALUATION.md](docs/MODEL_EVALUATION.md):

| Component | Held-out result | Caveat |
|---|---|---|
| Category classifier | Macro-F1 **0.940** on ABCD dev + test; **0.661** on a mapped BANKING77 subset (other domain) | Not measured on real customer tickets |
| Sentiment (self-trained) | Macro-F1 **0.726** on GoEmotions test (pretrained RoBERTa baseline: 0.631) | Three-way mapping of GoEmotions labels |
| Similar-ticket embeddings (MiniLM) | PR-AUC **0.409** on ABCD test, **0.444** on BANKING77 test (same-intent pairs) | Same intent is not the same as duplicate; not a duplicate-detection accuracy |
| Priority scoring | Quadratic kappa **0.079** against an operational dataset's priorities | Rules are untuned; agreement is weak and reported as is |
| KB retrieval (hybrid) | Recall@5 **1.000**, MRR@10 **0.877** on 33 test questions | Synthetic 25-article knowledge base |
| Reply drafts (`qwen2.5:7b`) | Out-of-scope questions declined 16/16; only valid sources cited in 100% of drafts | Automatic checks only; only 55% of drafts have no uncited number, price or time |

## Getting started

You need Docker (Docker Desktop on macOS or Windows), [uv](https://docs.astral.sh/uv/) and
Node.js ≥ 22.12. Ollama is optional and only needed for LLM reply drafts.

```bash
cp .env.example .env                       # then set every password (e.g. openssl rand -hex 24)
(cd backend && uv sync && uv run python -m ml_runtime.fetch)   # released models, sha256-checked, into ./models
docker compose up -d --build --wait        # PostgreSQL, Redis, migrations, API, worker, Mailpit
infra/scripts/check-stack.sh               # verify the stack
```

```bash
cd frontend && corepack enable pnpm && pnpm install
pnpm dev                                   # http://localhost:3000; /api/* is proxied to the API on :8000
```

| Service | URL |
|---|---|
| Web app | http://localhost:3000 |
| API docs (local only) | http://localhost:8000/docs |
| Mailpit (invitation emails) | http://localhost:8025 |

### Demo data

The demo seed creates a clearly marked organisation, "Northwind Goods (demo)", with
`demo.resolveai.invalid` addresses. It replays a deterministic 120-day, 400-ticket history through
the ticket service, with SLA policies, CSAT ratings and staff activity:

```bash
docker compose exec -e RESOLVEAI_DEMO_PASSWORD='choose-one' api \
  python -m app.modules.analytics.demo_seed --slug northwind-demo
```

Staff log in at `/login` with organisation `northwind-demo` and the addresses the command prints
(admin, then four agents). Every staff and customer account uses the password you set. Customers log
in at `/portal/northwind-demo/login`. Over the next few minutes the worker embeds every
seeded ticket and analyses the last seven days' tickets. Older tickets get an analysis when an agent
selects **Retry analysis**. To try the reply assistant, publish a few articles in the
knowledge base (25 sample articles are in [`ml/demo_kb/articles`](ml/demo_kb/articles)).

Without demo data, sign up an organisation at `/signup`, register a customer at
`/portal/<org-slug>/register`, and invite agents from **Settings → Team & invitations**.

### Tests and checks

```bash
cd backend && uv run ruff check . && uv run mypy app tests migrations ml_runtime && cd ..
infra/scripts/test-backend.sh             # unit + integration tests on an isolated test database
cd frontend && pnpm check                  # lint, API types, typecheck, format, unit tests, build
pnpm e2e                                   # Playwright end-to-end and accessibility tests (see frontend/README.md)
cd ../ml && uv run pytest                  # offline ML pipeline tests
```

CI runs all of these, plus the ML-runtime parity tests, a production-image memory check, a
dependency audit and the security mutation suite. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Repository structure

```
ResolveAI/
├── backend/    # FastAPI modular monolith, Alembic migrations, ML runtime, tests
├── frontend/   # Next.js customer portal, agent workspace and admin area
├── ml/         # Offline training and evaluation: dataset cards, pipelines, reports, demo KB
├── infra/      # PostgreSQL init, stack, test, evaluation and deployment-check scripts
├── docs/       # Requirements, architecture, design, evaluation and screenshots
└── compose.yaml · render.yaml · CHANGELOG.md · CONTRIBUTING.md · LICENSE
```

## Known limitations

- **No public hosted demo.** A free-tier deployment is prepared (`render.yaml`, a deploy workflow
  and a smoke-test script) but has not been run against live providers. The deploy workflow stays
  idle without its secrets.
- **LLM reply drafts need a local Ollama.** The default provider is `none`, which returns the
  relevant knowledge-base passages without a drafted reply.
- **Model quality is measured on public datasets, not on real support tickets.** Priority
  recommendations agree only weakly with real operational priorities.
- **Demo data is synthetic.** Every seeded ticket shows the seeding time as its last update,
  because the database sets `updated_at` on every write.
- **SLA targets** are the first response and the first resolution, counted in calendar time.
  Business-hours calendars and escalation rules are not implemented, and reopening a ticket does not
  restart its targets.
- **Deferred enhancements:** Isolation Forest anomaly detection, LLM rephrasing of insight
  narratives, and a strict nonce-based script CSP.

## Documentation

| Document | Contents |
|---|---|
| [Product requirements](docs/PRODUCT_REQUIREMENTS.md) | Scope, functional and non-functional requirements, metric definitions |
| [System architecture](docs/SYSTEM_ARCHITECTURE.md) | Components and the auth, ticket, AI, RAG and analytics flows |
| [Database design](docs/DATABASE_DESIGN.md) | ER diagram, tables, constraints, multi-tenancy |
| [Security design](docs/SECURITY_DESIGN.md) | Threat model, authentication, RBAC, tenant isolation |
| [API design](docs/API_DESIGN.md) | Endpoints and conventions |
| [AI/ML strategy](docs/AI_ML_STRATEGY.md) and [model evaluation](docs/MODEL_EVALUATION.md) | Datasets, models, evaluation protocols and results |
| [UI/UX specification](docs/UI_UX_SPECIFICATION.md) | Pages, navigation, workflows |
| [Deployment strategy](docs/DEPLOYMENT_STRATEGY.md) | Local and free-tier hosted setup |
| [Development roadmap](docs/DEVELOPMENT_ROADMAP.md) and [CHANGELOG](CHANGELOG.md) | How the project was built, phase by phase |
| [Risk register](docs/RISK_REGISTER.md) and [Phase 0 decisions](docs/PHASE_0_SUMMARY.md) | Risks, mitigations and early design decisions |

## License

[MIT](LICENSE). Datasets are not part of the repository and keep their own licences. The
classifier's training data is the
[Bitext customer support dataset](https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset)
(© Bitext, CDLA-Sharing-1.0) and the
[Action-Based Conversations Dataset](https://github.com/asappresearch/abcd) (© 2021 ASAPP Research,
MIT), both downloaded by a script. See [ml/data/LICENSES.md](ml/data/LICENSES.md).
