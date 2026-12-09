# ResolveAI — Product Requirements Document

> Status: **Phase 0 — approved 2026-12-01**  ·  Version 0.1  ·  Last updated 2026-12-01
>
> Covers Phase 0 deliverables 1–4: refined PRD, functional and non-functional requirements,
> user stories with acceptance criteria, and the module breakdown with its dependencies.

---

## 1. Problem statement

Support teams receive large volumes of unstructured complaints. Today, triage is manual: someone
reads each message, guesses a category and urgency, picks an agent, and searches policy documents
to write a reply. That is slow and inconsistent. Worse, the *aggregate* signal is lost: no one
notices that payment complaints rose 3× this week until customers churn.

**ResolveAI** is a multi-tenant support platform that:

1. **Handles tickets reliably.** Ticket management works even when every AI component is offline.
2. **Speeds up triage.** ML classification, sentiment, priority suggestions and duplicate detection,
   each shown with its confidence and the model version that produced it.
3. **Speeds up replies.** Retrieval-grounded draft responses, with cited sources, that an agent must approve before sending.
4. **Explains *why* customers have problems.** Analytics, SLA tracking and statistically verified
   anomaly insights.

### Product principles

| Principle | Consequence |
|---|---|
| Core first, AI second | AI failures degrade to "no suggestion", never to a broken ticket flow. |
| Human in the loop | AI never sends messages, merges tickets, or changes priority without a human. |
| Honest AI | Every prediction shows its confidence and model version. Low confidence → "needs review". No invented policies. |
| Verified numbers | Every dashboard figure and insight comes from SQL over real records, with a defined formula. |
| Tenant isolation is absolute | No query path, including AI and background jobs, can cross organisations. |
| ₹0 budget | Only free/open-source tooling. Paid services are never mandatory. |

### Goals and non-goals (v1)

**Goals:** a complete demoable product for three roles; real trained/evaluated ML models with
documented metrics; RAG with source citation; analytics and anomaly insights from real data;
professional repository, tests and docs.

**Non-goals (v1):** email/WhatsApp/social inbound channels (tickets come from the portal and from
CSV import), live chat, billing/subscriptions for ResolveAI itself, mobile apps, SSO/SAML,
multilingual models, fully automatic replies.

---

## 2. Users and roles

| Role | Who | Scope |
|---|---|---|
| **Customer** | End customer of a business using ResolveAI | Only their own tickets within one organisation |
| **Agent** | Support staff | Tickets in their organisation (assigned + queues), no org configuration |
| **Admin** | Support manager / organisation owner | Everything inside their organisation |

RBAC is **permission-based** (roles are bundles of permissions), so a fourth role such as
*Manager* (analytics + assignment, no user management) can be added later as data, not code.
See [SECURITY_DESIGN.md](SECURITY_DESIGN.md).

**Organisation model (recommended):** a user account belongs to exactly one organisation. A
person who is a customer of two businesses has two accounts. This removes a whole class of
cross-tenant bugs. (Alternative: global users with memberships, which is more flexible and has more
ways to leak data. Listed as open decision D-03.)

---

## 3. Release scoping

Every feature is tagged:

- **[CORE]**: required for the first complete release (v1.0).
- **[ENH]**: enhancement, built after core is stable (v1.x). Still planned, not optional forever.

---

## 4. Functional requirements

IDs are stable and referenced by user stories, tests and the roadmap.

### M1 — Authentication & Organisation Management

| ID | Requirement | Tag |
|---|---|---|
| FR-1.1 | A visitor can create an organisation; the creator becomes its first Admin. | CORE |
| FR-1.2 | A customer can self-register on an organisation's portal (`/portal/{org-slug}`). | CORE |
| FR-1.3 | Login with email + password; passwords hashed with Argon2id. | CORE |
| FR-1.4 | Short-lived access token + rotating refresh token (httpOnly cookie); logout revokes the session. | CORE |
| FR-1.5 | Admin invites agents/admins by email; invitation is a single-use, expiring token. | CORE |
| FR-1.6 | Admin can deactivate users (sessions revoked immediately) and change roles. | CORE |
| FR-1.7 | Every API request is authorised by permission and scoped to the caller's organisation. | CORE |
| FR-1.8 | Account lockout / throttling after repeated failed logins. | CORE |
| FR-1.9 | Password reset via emailed token (requires SMTP; dev uses a local mail catcher). | ENH |
| FR-1.10 | Custom roles editable by Admin. | ENH |

### M2 — Ticket Management

| ID | Requirement | Tag |
|---|---|---|
| FR-2.1 | Customer creates a ticket (subject, description, optional attachments). | CORE |
| FR-2.2 | Each ticket gets a unique, human-readable, per-org reference, e.g. `ACME-000123`. | CORE |
| FR-2.3 | Statuses: Open, In Progress, Pending, Resolved, Closed, Escalated, with an explicit allowed-transition table (§4.1). | CORE |
| FR-2.4 | Ticket list with filters (status, priority, category, assignee, date range, SLA state), full-text search, sort, pagination. | CORE |
| FR-2.5 | Conversation thread: public messages (customer ↔ agent) and internal notes (agents only). | CORE |
| FR-2.6 | Every change (status, priority, category, assignee, escalation, AI acceptance) is written to an immutable ticket event history. | CORE |
| FR-2.7 | Attachments: allow-listed types (png, jpg, pdf, txt), size limit (default 5 MB), content-type sniffing, randomised storage keys. | CORE |
| FR-2.8 | Manual assignment and reassignment. | CORE |
| FR-2.9 | Escalation with mandatory reason. | CORE |
| FR-2.10 | Customer can reopen a Resolved ticket within N days (org setting, default 7); Closed is final. | CORE |
| FR-2.11 | Customer can rate a Resolved/Closed ticket (1–5 + comment), once. | CORE |
| FR-2.12 | Customer profile panel for agents: contact details, ticket history, past CSAT. | CORE |
| FR-2.13 | In-app notifications (assignment, customer reply, SLA risk). | CORE |
| FR-2.14 | Auto-close Resolved tickets after N days of inactivity. | ENH |
| FR-2.15 | Email notifications. | ENH |

#### 4.1 Ticket status transitions

```
Open ──► In Progress ──► Pending ──► In Progress
  │           │              │
  │           ├──► Resolved ◄┘──► Closed
  │           │        │
  │           │        └──► Open   (customer reopen, within window)
  └──► Escalated ◄──────┘ (from Open / In Progress / Pending)
         └──► In Progress / Resolved
```

- *Pending* = waiting on the customer; SLA clock pauses (ENH: until then, the clock does not pause; this is documented).
- *Resolved* → *Closed* by agent, customer confirmation, or auto-close.
- Invalid transitions return `409 Conflict`.

### M3 — ML Ticket Classification

| ID | Requirement | Tag |
|---|---|---|
| FR-3.1 | On ticket creation, a background job predicts one of 8 categories using a trained model. | CORE |
| FR-3.2 | The result stores label, probability/score, top-3 alternatives, model name + version. | CORE |
| FR-3.3 | Confidence below a configurable threshold (default 0.60) sets `needs_review = true`. | CORE |
| FR-3.4 | Agent can accept or override the category; overrides are recorded (future training data). | CORE |
| FR-3.5 | Offline training pipeline compares LR, MNB, Linear SVM with TF-IDF; reports accuracy, macro P/R/F1, confusion matrix. | CORE |
| FR-3.6 | Models versioned and registered; the active version is switchable without code changes. | CORE |
| FR-3.7 | Admin page shows live model performance (override rate, confidence distribution). | ENH |
| FR-3.8 | Retraining with agent-corrected labels. | ENH |

### M4 — Sentiment & Priority

| ID | Requirement | Tag |
|---|---|---|
| FR-4.1 | Sentiment (Positive/Neutral/Negative) with score for each customer message. | CORE |
| FR-4.2 | Priority recommendation (Low/Medium/High/Critical) from a transparent scoring model combining category, urgency/security signals, sentiment, repeat-contact count and duplicate-cluster size. | CORE |
| FR-4.3 | Each priority recommendation lists the reasons that contributed (e.g. "+30 security keyword: 'unauthorised charge'"). | CORE |
| FR-4.4 | Sentiment alone can never raise priority above Medium. | CORE |
| FR-4.5 | Admin-configurable priority rules (keyword lists, category base scores, thresholds). | ENH |

### M5 — Duplicate Detection

| ID | Requirement | Tag |
|---|---|---|
| FR-5.1 | Each ticket is embedded (Sentence Transformers) and stored in pgvector. | CORE |
| FR-5.2 | Agent sees top-K similar tickets (same org only) with similarity score. | CORE |
| FR-5.3 | Above a configurable threshold, a "possible duplicate" suggestion is created. | CORE |
| FR-5.4 | Agent confirms/rejects; confirmation links tickets (no automatic merge, no data deletion). | CORE |
| FR-5.5 | TF-IDF cosine baseline evaluated against embeddings on a labelled pair set. | CORE |

### M6 — Knowledge Base & RAG Assistant

| ID | Requirement | Tag |
|---|---|---|
| FR-6.1 | Admin CRUD for articles (Markdown), with draft/published/archived states and categories. | CORE |
| FR-6.2 | Publishing an article chunks, embeds and indexes it (background job); editing re-indexes. | CORE |
| FR-6.3 | Agent sees KB suggestions relevant to the ticket. | CORE |
| FR-6.4 | Agent requests a draft reply; system retrieves chunks, generates a grounded draft, and shows cited sources. | CORE |
| FR-6.5 | If retrieval relevance is below threshold, the assistant says it lacks sufficient information instead of answering. | CORE |
| FR-6.6 | The draft goes into the composer; sending requires an explicit agent action. Draft, edits and sent version are stored for audit. | CORE |
| FR-6.7 | If the LLM is unavailable, fall back to "retrieved passages only" mode. | CORE |
| FR-6.8 | Upload PDF/TXT/MD documents as KB sources. | ENH |
| FR-6.9 | RAG evaluation set (question → expected source) with retrieval recall@k and faithfulness checks. | CORE |

### M7 — Analytics

| ID | Requirement | Tag |
|---|---|---|
| FR-7.1 | Dashboard KPIs: total, open, resolved, resolution rate, avg/median resolution time, avg/median first-response time, escalation rate, CSAT. | CORE |
| FR-7.2 | Distributions: sentiment, category, priority; daily and monthly trends. | CORE |
| FR-7.3 | Agent performance table (assigned, resolved, FRT, resolution time, CSAT, SLA compliance). | CORE |
| FR-7.4 | Filters: date range, category, priority, agent; comparison with previous equal-length period. | CORE |
| FR-7.5 | CSV export of any table view. | CORE |
| FR-7.6 | Every metric has a written definition (see §6). | CORE |
| FR-7.7 | PDF report export. | ENH |

### M8 — SLA & Assignment

| ID | Requirement | Tag |
|---|---|---|
| FR-8.1 | Admin defines SLA policies per priority (optionally per category): first-response and resolution targets. | CORE |
| FR-8.2 | Due times computed on creation and on priority change; breach detected by a periodic job and shown in UI. | CORE |
| FR-8.3 | "At risk" state when ≥ 80% of the target has elapsed. | CORE |
| FR-8.4 | Agent workload view (open tickets per agent, capacity). | CORE |
| FR-8.5 | Auto-assignment: eligible agents by category skill, then least-loaded, respecting capacity and availability; manual override always possible. | CORE |
| FR-8.6 | Configurable escalation rules (e.g. auto-escalate on resolution breach). | ENH |
| FR-8.7 | Business-hours calendars for SLA clocks. | ENH |

### M9 — AI Business Intelligence

| ID | Requirement | Tag |
|---|---|---|
| FR-9.1 | Nightly job builds daily metrics per org (and per category). | CORE |
| FR-9.2 | Detect anomalies with rolling-baseline z-scores (volume, negative-sentiment share, resolution time per category). | CORE |
| FR-9.3 | Multivariate anomaly detection with Isolation Forest over daily feature vectors. | ENH |
| FR-9.4 | Each insight stores metric, current value, baseline value, comparison periods, score, and evidence query parameters. | CORE |
| FR-9.5 | Narrative text produced by template; optionally rephrased by LLM, with a validator that rejects any number not present in the evidence. | CORE (template) / ENH (LLM) |
| FR-9.6 | Admin can acknowledge/dismiss insights. | CORE |
| FR-9.7 | Recurring-problem clustering (topic clusters over embeddings). | ENH |

### M10 — Historical Import

| ID | Requirement | Tag |
|---|---|---|
| FR-10.1 | Admin uploads a CSV (size limit, default 20 MB). | CORE |
| FR-10.2 | Column-mapping step with preview of first rows and auto-suggested mapping. | CORE |
| FR-10.3 | Validation (required fields, types, enums, dates) with per-row error report. | CORE |
| FR-10.4 | Cleaning (whitespace, encoding, date normalisation, status/category mapping). | CORE |
| FR-10.5 | Duplicate check (external ID and content hash) against existing tickets and within the file. | CORE |
| FR-10.6 | Processing runs in background; progress and final report visible; downloadable error CSV. | CORE |
| FR-10.7 | Dry-run mode (validate without writing). | CORE |
| FR-10.8 | Imported tickets optionally enqueued for ML analysis and embedding. | CORE |

---

## 5. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Security | OWASP ASVS Level 1 baseline; see SECURITY_DESIGN.md. |
| NFR-2 | Isolation | 100% of tenant tables carry `organization_id`; enforced in the app layer **and** by PostgreSQL Row-Level Security. Automated cross-tenant tests on every endpoint. |
| NFR-3 | Performance (local) | p95 < 300 ms for CRUD/list endpoints at 10k tickets/org; similar-ticket query < 200 ms; dashboard < 1.5 s. |
| NFR-4 | Performance (free hosting) | Cold start ≤ 60 s is accepted and shown in the UI ("waking up demo server"). |
| NFR-5 | Availability | Core ticket flows work with Redis, LLM and ML workers all down. AI fields show "pending/unavailable". |
| NFR-6 | Reliability | Background jobs are idempotent and retry with backoff; failed jobs visible. |
| NFR-7 | Data integrity | All multi-row writes in transactions; DB constraints enforce enums, FKs, uniqueness. |
| NFR-8 | Auditability | Ticket events + security audit log; AI outputs retain model version and inputs reference. |
| NFR-9 | Accessibility | WCAG 2.1 AA: keyboard navigation, contrast, labelled controls, focus states. |
| NFR-10 | Responsiveness | Usable at 360 px (customer portal fully; agent workspace usable on tablet+). |
| NFR-11 | Maintainability | Modular monolith; typed (mypy / TS strict); lint in CI; ≥ 80% backend line coverage on domain modules. |
| NFR-12 | Reproducibility | ML training reproducible from a script with a fixed seed, pinned dataset version and recorded metrics. |
| NFR-13 | Observability | Structured JSON logs with request ID and org ID; health/readiness endpoints. |
| NFR-14 | Cost | ₹0. No mandatory paid dependency. |
| NFR-15 | Privacy | PII limited to name/email/phone; no PII in logs; sending text to external LLM APIs is disabled by default. |

---

## 6. Metric definitions (single source of truth)

All metrics are computed per organisation over a selected period `[start, end)` in the org timezone.

| Metric | Definition |
|---|---|
| Total tickets | Tickets with `created_at` in period. |
| Open tickets | Snapshot: tickets currently in Open, In Progress, Pending, Escalated. |
| Resolved tickets | Tickets whose **first** transition to Resolved occurred in period. |
| Resolution rate | Of tickets created in period, the % that reached Resolved/Closed by `end`. |
| Resolution time | `first_resolved_at − created_at`; report mean **and** median (resolution times are skewed). |
| First response time | `first public agent message − created_at`; tickets with no response are excluded and reported separately. |
| Escalation rate | % of tickets created in period with ≥ 1 escalation event. |
| CSAT | % of ratings in period that are 4 or 5; also mean rating and response count. |
| SLA compliance | % of tickets with a due time in period that met it (first response and resolution reported separately). |
| Reopen rate | % of resolved tickets later reopened. |

Comparisons use the previous period of equal length.

Implementation decisions where a definition leaves room (P8-T1, `backend/app/modules/analytics/metrics.py`):

- **D-P8T1-1** Filters (category, priority, agent) use a ticket's current values, not its values during the period.
- **D-P8T1-2** Resolution time is measured on tickets first resolved in the period. First response time is measured on tickets created in the period, counting responses up to now; tickets without a public staff reply are counted separately, not averaged.
- **D-P8T1-3** Resolution rate counts a ticket created in the period as resolved if it was first resolved, or closed, before `end`.
- **D-P8T1-4** Reopen rate: tickets first resolved in the period that have been reopened since.
- **D-P8T1-5** SLA compliance is reported as *not configured* (not 0 % or 100 %) while the organisation has no SLA policy.
- **D-P9T2-2** SLA compliance counts the targets whose due time falls in the period and whose outcome is known (met, or due time passed): met on time ÷ those. Targets still running are left out, and so is a first response that no longer applies because the ticket was closed before it was due. Resolution is met by the first resolution or by closing. Due times count calendar time from creation (business hours are FR-8.7, ENH) and do not pause while a ticket is pending.
- **D-P8T1-6** Agent table: staff are users whose role reads every ticket; a ticket counts for its current assignee.
- A rate over zero tickets is empty, never 0 %.

---

## 7. User stories and acceptance criteria

Format: *As a … I want … so that …* followed by Given/When/Then criteria. IDs map to FRs.

### 7.1 Customer

**US-C1 Register on a company portal** (FR-1.2, FR-1.3)
*As a customer I want to create an account on Acme's support portal so I can track my issues.*
- Given `/portal/acme`, when I register with a valid email and a password ≥ 12 chars, then my account is created in org *acme* with role Customer and I am logged in.
- Given the email already exists in *acme*, then I see a generic error (no account enumeration in timing or message).
- Registering on `/portal/globex` with the same email creates a separate, unrelated account.

**US-C2 Submit a ticket** (FR-2.1, FR-2.2, FR-2.7)
- When I submit subject (5–200 chars) and description (20–10,000 chars), then I see a confirmation with reference `ACME-000124` and status *Open*.
- Attachment of a `.exe` or a file > 5 MB is rejected with a clear message; the ticket is not created half-way.
- Ticket creation succeeds even if the ML service is down; AI analysis appears later.

**US-C3 Track my tickets** (FR-2.4)
- I see only my own tickets, newest first, with status and last update; I can filter by status.
- Requesting another customer's ticket ID returns `404` (not `403`, to avoid confirming existence).

**US-C4 Converse with support** (FR-2.5)
- I see public messages only; internal notes are never returned by the API to customers.
- Replying to a *Pending* ticket moves it to *In Progress* and notifies the assignee.

**US-C5 Reopen a ticket** (FR-2.10)
- A Resolved ticket within the reopen window shows "Reopen"; reopening requires a message and sets status *Open*, incrementing `reopen_count`.
- Closed tickets or tickets outside the window cannot be reopened (`409`).

**US-C6 Rate the support** (FR-2.11)
- After resolution I can submit a 1–5 rating once; a second submission returns `409`.

### 7.2 Support Agent

**US-A1 Work my queue** (FR-2.4, FR-8.3)
- My inbox defaults to "Assigned to me, not closed", sorted by SLA due time; at-risk and breached tickets are visually flagged.
- Saved views: Mine, Unassigned, Breaching, Escalated, All.

**US-A2 See AI triage** (FR-3.2, FR-3.3, FR-4.1–4.3)
- The ticket side panel shows predicted category with confidence, sentiment, recommended priority with reasons, and model versions.
- Predictions below threshold show a "Needs review" badge.
- If analysis is pending or failed, the panel says so and offers "Retry analysis".

**US-A3 Correct AI output** (FR-3.4)
- Changing the category records a `category_changed` event with `source = agent_override` and the prior AI label.

**US-A4 Review similar tickets** (FR-5.2–5.4)
- I see up to 5 similar tickets from my org with similarity %, status and resolution snippet.
- "Mark as duplicate" asks for confirmation, links both tickets, and does not delete or close either one automatically.

**US-A5 Draft a reply with AI** (FR-6.3–6.7)
- "Suggest reply" produces a draft within 30 s locally, with numbered citations linking to KB articles.
- When no chunk passes the relevance threshold, the draft area shows "Not enough information in the knowledge base to answer this. Consider escalating or adding an article."
- The draft is inserted into the composer and is never sent without clicking "Send".
- The stored message records `ai_suggestion_id` and whether it was edited.

**US-A6 Internal notes** (FR-2.5)
- Notes are visually distinct, visible to agents/admins only, and are excluded from customer API responses (tested).

**US-A7 Update status / escalate** (FR-2.3, FR-2.9)
- Only valid transitions are offered; escalation requires a reason and notifies admins.

### 7.3 Administrator

**US-M1 Manage team** (FR-1.5, FR-1.6)
- I can invite a user by email with a role; the invite link expires in 72 h and works once.
- Deactivating a user revokes their sessions; their tickets remain and can be reassigned.

**US-M2 Configure categories, SLA and priority rules** (FR-8.1, FR-4.5)
- Creating an SLA policy for *Critical* = 1 h first response / 8 h resolution updates due times for new tickets only (existing tickets are unchanged; documented).

**US-M3 Manage knowledge base** (FR-6.1, FR-6.2)
- Publishing an article shows indexing status (Queued → Indexed / Failed) and chunk count.

**US-M4 View analytics** (FR-7.x)
- All KPIs respond to filters; each KPI has an info tooltip with its definition; values match SQL test fixtures exactly.

**US-M5 Review insights** (FR-9.x)
- Each insight card shows: what changed, by how much, current vs baseline period, and a link to the filtered ticket list that backs it.

**US-M6 Import history** (FR-10.x)
- Uploading a CSV shows a mapping screen; a dry run reports valid/invalid/duplicate counts; the real import shows progress and a downloadable error file.

**US-M7 Monitor AI** (FR-3.7)
- I can see active model versions, offline evaluation metrics, override rate and the low-confidence share over time.

---

## 8. Module breakdown and dependencies

```mermaid
graph TD
  M1[M1 Auth & Orgs & RBAC] --> M2[M2 Tickets]
  M2 --> M3[M3 Classification]
  M2 --> M4[M4 Sentiment & Priority]
  M3 --> M4
  M2 --> M5[M5 Duplicates]
  EMB[Shared: Embedding service] --> M5
  EMB --> M6[M6 KB & RAG]
  M1 --> M6
  M2 --> M7[M7 Analytics]
  M3 --> M7
  M4 --> M7
  M2 --> M8[M8 SLA & Assignment]
  M4 --> M8
  M7 --> M9[M9 BI & Anomalies]
  M2 --> M10[M10 Import]
  JOBS[Shared: Job queue] --> M3
  JOBS --> M6
  JOBS --> M9
  JOBS --> M10
```

| Module | Hard dependencies | Soft dependencies (degrades without) |
|---|---|---|
| M1 Auth | DB | Redis (rate limiting falls back to in-memory) |
| M2 Tickets | M1 | M3–M5 (AI panel empty) |
| M3 Classification | M2, job queue, trained model artifact | — |
| M4 Sentiment/Priority | M2 | M3 (priority uses category; without it, rules on text only), M5 (repeat signal) |
| M5 Duplicates | M2, embedding service, pgvector | — |
| M6 KB/RAG | M1, embedding service, pgvector | LLM (falls back to passages only) |
| M7 Analytics | M2 | M3/M4 (category/sentiment charts show "unclassified") |
| M8 SLA/Assignment | M2 | M3 (category-based routing) |
| M9 BI | M7 aggregates, job scheduler | LLM (template narratives) |
| M10 Import | M2, job queue | M3–M5 (post-import enrichment) |

Key implication: **M10 Import is useful earlier than its phase number suggests**, because analytics and BI
need months of history to show anything. Phase 8 will use a minimal seed importer (a script);
the full admin-facing import UI stays in Phase 11. See DEVELOPMENT_ROADMAP.md.
