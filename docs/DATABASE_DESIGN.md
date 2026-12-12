# ResolveAI — Database Design

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverable 6
> Target: PostgreSQL 17 (Neon and the `pgvector/pgvector:pg17` Docker image both support it) + `pgvector`, `citext`, `pg_trgm`.

---

## 1. Design conventions

| Convention | Decision | Why |
|---|---|---|
| Primary keys | `uuid` (UUIDv7 generated in Python) | Non-enumerable in URLs; v7 is time-ordered, so B-tree inserts stay index-friendly. Human-facing IDs are separate (`tickets.reference`). |
| Tenancy | `organization_id uuid NOT NULL` on every tenant-owned table | Shared-schema multi-tenancy (see §5). |
| Cross-table tenant safety | **Composite foreign keys** `(organization_id, x_id) → parent(organization_id, id)` | The database itself makes it impossible for a ticket in org A to reference a customer in org B. |
| Enums | `text` + `CHECK` constraints (not PG `ENUM`) | Easier Alembic migrations when values change. |
| Timestamps | `timestamptz`, UTC, `created_at` / `updated_at` | Timezone-correct analytics. |
| Soft delete | Only where business needs it (`users.status`, `articles.status`). Tickets are never hard-deleted by users. | Audit integrity. |
| Naming | `snake_case`, plural tables, FK `<entity>_id` | Consistency. |
| Money/PII | No payment data stored at all. | Scope + security. |

## 2. Entity-relationship diagram

```mermaid
erDiagram
  organizations ||--o{ users : has
  organizations ||--o{ customers : has
  organizations ||--o{ roles : "defines (custom)"
  roles ||--o{ role_permissions : grants
  permissions ||--o{ role_permissions : in
  roles ||--o{ users : assigned
  users ||--o{ auth_sessions : has
  organizations ||--o{ invitations : issues
  users |o--o| customers : "portal login of"
  users ||--o| agent_profiles : "agent settings"
  agent_profiles ||--o{ agent_skills : has
  ticket_categories ||--o{ agent_skills : covers

  organizations ||--|| ticket_sequences : numbering
  organizations ||--o{ ticket_categories : has
  customers ||--o{ tickets : raises
  users ||--o{ tickets : "assigned to"
  ticket_categories ||--o{ tickets : classifies
  sla_policies ||--o{ tickets : governs
  tickets ||--o{ ticket_messages : contains
  tickets ||--o{ ticket_events : history
  tickets ||--o{ attachments : has
  ticket_messages ||--o{ attachments : carries
  tickets ||--o{ ticket_ai_analyses : analysed_by
  ml_models ||--o{ ticket_ai_analyses : produced
  tickets ||--o| ticket_embeddings : embedded
  tickets ||--o{ ticket_links : "source/target"
  tickets ||--o| customer_feedback : rated
  tickets ||--o{ ai_response_suggestions : drafts
  ai_response_suggestions |o--o{ ticket_messages : "sent as"

  organizations ||--o{ knowledge_articles : owns
  knowledge_articles ||--o{ knowledge_chunks : "split into"

  organizations ||--o{ sla_policies : configures
  organizations ||--o{ priority_rules : configures
  organizations ||--o{ notifications : has
  users ||--o{ notifications : receives
  organizations ||--o{ audit_logs : records
  organizations ||--o{ import_jobs : runs
  import_jobs ||--o{ import_row_errors : reports
  organizations ||--o{ daily_ticket_metrics : aggregates
  organizations ||--o{ business_insights : surfaces
```

## 3. Tables

Legend: **PK**, **FK**, **UQ** unique, **IX** index, **CK** check. Every tenant table also has
`UQ (organization_id, id)` to serve as a composite-FK target.

### 3.1 Identity & tenancy

**organizations**: the tenant
- `id` PK · `name` · `slug citext` **UQ** (`^[a-z0-9-]{3,40}$`) · `timezone` (default `UTC`)
- `settings jsonb` (reopen_window_days, ai_confidence_threshold, duplicate_threshold, auto_assign_enabled, auto_apply_ai_category)
- `created_at`, `updated_at`

**permissions**: global catalogue, seeded by migration
- `id` PK · `key` **UQ** (e.g. `tickets.read.all`, `tickets.read.own`, `tickets.assign`, `kb.manage`, `analytics.view`, `users.manage`) · `description`

**roles**
- `id` PK · `organization_id` FK **nullable** (NULL = system role shared by all orgs) · `key` (`customer`, `agent`, `admin`) · `name` · `is_system bool`
- **UQ** `(organization_id, key)` — `NULLS NOT DISTINCT` (PG15+)

**role_permissions**: `role_id` FK, `permission_id` FK, PK `(role_id, permission_id)`

**users**: everyone who can log in (customers, agents, admins)
- `id` PK · `organization_id` FK · `email citext` · `password_hash` · `full_name` · `role_id` FK
- `status` CK in (`active`,`disabled`) · `failed_login_count` · `locked_until` · `last_login_at` · timestamps
- **UQ** `(organization_id, email)`

**auth_sessions**: refresh-token sessions
- `id` PK · `organization_id` · `user_id` FK · `refresh_token_hash` **UQ** · `family_id` (rotation/reuse detection) · `expires_at` · `revoked_at` · `user_agent` · `ip inet` · `created_at`
- IX `(user_id) WHERE revoked_at IS NULL`

**invitations**
- `id` PK · `organization_id` · `email citext` · `role_id` · `token_hash` **UQ** · `invited_by` FK users · `expires_at` · `accepted_at`

**customers**: the business's customer profile (may exist without a login, e.g. imported)
- `id` PK · `organization_id` · `user_id` FK users **UQ nullable** · `email citext` · `full_name` · `phone` · `external_ref` · `created_at`
- **UQ** `(organization_id, email)` · **UQ** `(organization_id, external_ref)`

*Why separate `users` and `customers`?* Historical imports create customers who never log in, and
customer attributes (external CRM ref, phone) are not login attributes.

**agent_profiles**: `user_id` PK/FK · `organization_id` · `max_open_tickets int` (CK > 0) · `is_available bool`
**agent_skills**: `(user_id, category_id)` PK · `organization_id` · `proficiency smallint`

Built in migration 0015 (P9-T3): forced RLS, composite FKs; profiles are never deleted, a person's skills are replaced as a set. Staff without a profile use defaults (agents available, admins not; capacity 10). `organizations.settings.auto_assign_enabled` turns auto-assignment on.

### 3.2 Tickets

**ticket_categories**
- `id` PK · `organization_id` · `key` · `name` · `ml_label` (maps to model output, nullable) · `is_active`
- **UQ** `(organization_id, key)`. The 8 default categories are seeded per org at creation.

**ticket_sequences**: `organization_id` PK · `prefix` (e.g. `ACME`) · `next_value bigint`
*Prefix rule (P3-T2, D-P3T2-3):* the organisation slug's letters and digits in upper case, at most
10 characters (`acme-support` → `ACMESUPPOR`; `TKT` if the slug has none), fixed at creation.
References are `{prefix}-{number}` with at least 6 digits (`ACME-000123`, then `ACME-1234567`).
Reference generation: `UPDATE … SET next_value = next_value + 1 RETURNING` inside the ticket-creation
transaction. This is gap-free enough and race-safe because of row locking. *Alternative:* one PG `SEQUENCE` per org, which leaves gaps on rollback and makes many sequence objects.

**tickets**
| Column | Notes |
|---|---|
| `id` PK, `organization_id` | |
| `reference` | **UQ** `(organization_id, reference)` |
| `customer_id` | composite FK → customers |
| `subject`, `description` | CK lengths |
| `status` | CK in (open, in_progress, pending, resolved, closed, escalated) |
| `priority` | CK in (low, medium, high, critical), default `medium` |
| `priority_source` | `default` / `ai` / `agent` / `rule` |
| `category_id` | nullable FK; `category_source` (`ai`/`agent`/`import`/`customer`; `customer` added in P3-T3, migration 0004) |
| `assignee_id` | nullable composite FK → users |
| `sla_policy_id` | nullable composite FK → sla_policies (migration 0014) |
| `first_response_due_at`, `resolution_due_at` | computed from SLA by the ticket service on creation and on priority/category changes, counted from `created_at` (migration 0014) |
| `sla_next_due_at` | stored generated column: the earliest target not met yet (NULL when none, or the ticket is resolved or closed: migration 0018); index `(organization_id, sla_next_due_at, id)` for the SLA-due sort and the At risk / Breaching views (migration 0014) |
| `first_response_at`, `first_resolved_at`, `resolved_at`, `closed_at` | denormalised for fast analytics; maintained by the service layer, verifiable from events |
| ~~`sla_first_response_breached`, `sla_resolution_breached`~~ | Not built (D-P9T1-1, migration 0014): a sweep writing flags would bump `version`/`updated_at` (false `409`s, reordered lists). The state is computed from the due times and milestones; the sweep records `sla_at_risk` / `sla_breached` ticket events and notifications, once per target and due time. |
| ~~`ai_status`~~ | Not built (D-P5T8-1, migration 0008): a ticket with no `ticket_ai_analyses` row is waiting for analysis, and its latest row gives the outcome. A status column would bump `version`/`updated_at` on every analysis (false `409`s for agents, reordered lists). |
| `reopen_count`, `escalated` (bool ever-escalated) | |
| `source` | portal / import / api |
| `external_ref` | for imports, **UQ** `(organization_id, external_ref)` |
| `content_hash` | sha256 of normalised text, for import duplicate checks |
| `search_vector tsvector` | generated column over subject+description, **GIN IX** |
| `version` | optimistic locking, raised by a trigger on every UPDATE *(added in P3-T2, D-P3T2-2)* |
| `created_at`, `updated_at` | |

Indexes: `(organization_id, status, priority)`, `(organization_id, assignee_id, status)`,
`(organization_id, created_at DESC)`, `(organization_id, category_id, created_at)`,
`(organization_id, resolution_due_at) WHERE status NOT IN ('resolved','closed')`, trigram GIN on
`subject` for fuzzy search.

**ticket_messages**
- `id` PK · `organization_id` · `ticket_id` FK · `author_user_id` FK nullable (null = system/import) · `author_type` CK (customer, agent, system)
- `visibility` CK (`public`, `internal`) — **internal notes are messages with `visibility='internal'`**
- `body` · `ai_suggestion_id` FK nullable · `was_ai_edited bool` · `sentiment_label`, `sentiment_score` (for customer messages) · `created_at`
- IX `(ticket_id, created_at)`

**attachments**
- `id` PK · `organization_id` · `ticket_id` · `message_id` NOT NULL (migration 0006) · `storage_key` **UQ** (random) · `original_filename` · `content_type` · `size_bytes` CK ≤ limit · `sha256` · `uploaded_by` · `created_at`

**ticket_events**: append-only history (FR-2.6)
- `id` PK · `organization_id` · `ticket_id` · `actor_user_id` nullable · `actor_type` (user/ai/system) · `event_type` (created, status_changed, priority_changed, category_changed, assigned, escalated, reopened, sla_breached, duplicate_linked, ai_analysis_completed, …) · `from_value jsonb` · `to_value jsonb` · `metadata jsonb` · `created_at`
- IX `(ticket_id, created_at)`, IX `(organization_id, event_type, created_at)` (analytics)
- The app DB role gets `INSERT, SELECT` only (no UPDATE/DELETE), so the table is append-only at the privilege level.

**ticket_links**: duplicates/related (FR-5.4)
- `id` PK · `organization_id` · `source_ticket_id` · `target_ticket_id` · `link_type` (duplicate, related) · `status` (suggested, confirmed, rejected) · `similarity real` · `method` (embedding/tfidf) · `decided_by` · `decided_at` · `created_at`
- **UQ** `(source_ticket_id, target_ticket_id, link_type)` · CK `source <> target`
- *Implemented in P6-T3 (migration 0010; D-P6T3-1):* only **decisions** are stored. `status` is
  `confirmed` or `rejected` (no `suggested` rows: possible duplicates are computed when similar
  tickets are read, at the organisation's current `duplicate_threshold`); `method` became
  `origin` (`suggestion` or `manual`, the model is known from `similarity`); `decided_by` and
  `decided_at` are required. Uniqueness is per **unordered** pair: unique index on
  `(organization_id, least(source, target), greatest(source, target), link_type)`. Composite FKs to
  the organisation's tickets and user; forced RLS; the app role has no DELETE (unlinking sets
  `rejected`).

**customer_feedback**
- `id` PK · `organization_id` · `ticket_id` **UQ** · `customer_id` · `rating smallint` CK 1–5 · `comment` · `created_at`

*Implemented in P3-T2 (migration 0003; D-P3T2-1 to D-P3T2-5):* `ticket_categories`,
`ticket_sequences`, `tickets`, `ticket_messages`, `attachments`, `ticket_events`,
`customer_feedback` and `notifications`, all under forced RLS with composite foreign keys.
- **Columns arrive with their phase:** SLA columns (`sla_policy_id`, due times, breach flags, and
  the due-time partial index) in Phase 9; message sentiment later (per-ticket sentiment is in `ticket_ai_analyses`, P5-T8; no `ai_status`, D-P5T8-1);
  `ticket_messages.ai_suggestion_id` / `was_ai_edited` in Phase 7; `ticket_links` in Phase 6.
- **Extra index:** `(organization_id, customer_id, created_at DESC)` for the customer's list.
- **Length checks** are backstops (subject 1–200, description and message body 1–10,000); the
  API enforces the portal's stricter minimums (US-C2). Attachments: png, jpg, pdf, txt, 1 byte to
  5 MiB. Customers cannot write internal messages (check constraint).
- **Privileges:** the app role has no DELETE on categories (deactivate with `is_active`),
  sequences, tickets and feedback. Messages and events are immutable (no UPDATE or DELETE); a
  trigger also rejects UPDATE, DELETE and TRUNCATE on `ticket_events` for every role.
- **Defaults:** the signup service seeds the 8 categories and the sequence in the organisation's
  creation transaction; migration 0003 backfilled organisations that existed before it.
- **P3-T3 (migration 0004, D-P3T3-2):** `category_source` also accepts `customer`, for a
  category the customer chose on the portal. Downgrading records those rows as `agent`.
  The ticket service takes the row lock first (`SELECT … FOR UPDATE`) on every change, compares
  `If-Match` with `version` under that lock, and writes event and notification rows in the same
  transaction.
- **P3-T4 (migration 0005, D-P3T4-6):** `(organization_id, updated_at DESC, id DESC)` and
  `(organization_id, customer_id, updated_at DESC, id DESC)` serve the `updated_at` sorts and
  their `(updated_at, id)` keyset pages, for staff and for one customer (scanned backwards for
  ascending order). The `created_at` sorts use the primary key (UUIDv7 ids are in creation
  order). There is **no priority index**: the measurements below did not justify one.
- **Search under RLS (measured in P3-T4).** `@@` (`ts_match_vq`) and `<%`
  (`word_similarity_op`) are not `LEAKPROOF`, so under forced RLS PostgreSQL applies them as
  filters after the policy check and cannot use `ix_tickets_search_vector` or
  `ix_tickets_subject_trgm`, even with plain index scans disabled. Searches stay correct and
  isolated; their cost grows with the organisation's ticket count. A search with many matches
  stops early (under 1 ms); one with no match, or few matches, reads the whole organisation
  (about 110 ms at 50,000 tickets). Without RLS (superuser) a `BitmapOr` over both GIN indexes
  is possible (0.11 ms with no match), but only with index scans disabled: by default the
  planner still prefers the backward primary-key scan. The two GIN indexes are kept for
  owner-side work and for a later change that can make them usable. Marking the operators
  `LEAKPROOF` (superuser only) or a `SECURITY DEFINER` search function would weaken RLS and was
  not done.

Query plans at 50,000 tickets in one organisation (P3-T4). PostgreSQL 17.12 in Docker on an
Apple M2 Pro laptop, warm cache. `EXPLAIN (ANALYZE, BUFFERS)` of the SQL that
`TicketRepository.page` builds, run as `resolveai_app` under RLS, page size 25; median of 5
runs after one warm-up. Dataset: 2,000 customers (the largest with 991 tickets); a second
organisation with 10,000 tickets in the same table; ten subject/description templates; priority
30 % low, 45 % medium, 20 % high, 5 % critical. Times are database execution only, not endpoint
latency.

| Query | Plan | Time |
|---|---|---|
| staff, default `-created_at`, first page / after 25,000 rows | primary key, backward | 0.03 / 0.04 ms |
| staff, `-updated_at`, first page / after 25,000 rows | `ix_tickets_organization_id_updated_at` | 0.02 / 0.02 ms |
| staff, `updated_at` ascending | same index, backward | 0.02 ms |
| staff, `-priority`, first page / second page / after 25,000 rows | parallel seq scan + top-N sort | 13.0 / 13.7 / 10.2 ms |
| staff, `-priority` with `status=open` | `(organization_id, status, priority)` bitmap + sort | 4.6 ms |
| staff, `q=refund` / `q=paymet` (typo) / `q=damaged laptop` | primary key, backward, filter | 0.46 / 0.71 / 0.63 ms |
| staff, `q=refund` with `-updated_at` | updated index, filter | 0.42 ms |
| staff, `q=refund` with `-priority` | seq scan, filter, sort | 91 ms |
| staff, `q` with no match / an exact reference | primary key, backward, filter (whole organisation) | 111 / 127 ms |
| staff, `created` last 30 days / 30 days a year ago | primary key, backward | 0.02 / 15.1 ms |
| staff, `updated` last 30 days with `-updated_at` | updated index | 0.03 ms |
| customer (991 tickets): default | primary key, backward, customer filter | 0.34 ms |
| customer (991 tickets): `-updated_at` / `updated_at` | customer `updated_at` index (backward for ascending) | 0.03 / 0.02 ms |
| customer (991 tickets): `q=refund` / `q` with no match | customer `created_at` index, filter, sort | 1.9 / 2.2 ms |
| customer (25 tickets): default / `-updated_at` | customer `updated_at` index (+ sort for default) | 0.02 / 0.02 ms |

- **P3-T5 (migration 0006, D-P3T5-1):** `attachments.message_id` is NOT NULL: every file
  belongs to the message it came with (the ticket's first message, a reply or an internal
  note), and who may download it follows that message's visibility. The bytes live outside the
  database, in attachment storage (`backend/app/core/storage.py`), under
  `<organisation uuid>/<48 random hex characters>`; the row keeps the key, the original name,
  the type, the size and the SHA-256. Rows are written in the request's transaction; the files
  are moved into place just before the commit and deleted again if it fails.
  **Known limitation:** a process crash between moving the files and the commit leaves files
  without rows (never rows without files). They are unreachable (nothing names them) and are
  not cleaned up yet: an orphan sweep (files with no row, older than a day) is a follow-up.
  Rows are never deleted by the API in P3-T5 (no attachment deletion).

The slowest cases are whole-organisation search filters (about 90-130 ms). They are within the
NFR-3 budget (p95 < 300 ms for list endpoints at 10,000 tickets per organisation) at five times
that size, but endpoint p95 was not measured here. The priority sort costs a 50,000-row top-N
sort (about 13 ms), so an expression index on the priority rank was not added (D-P3T4-6). An
exact reference search reads the whole organisation because it is OR-ed with the full-text and
trigram filters; revisit search (and the priority index) if an organisation grows well past
this size.

### 3.3 AI / ML

**ml_models**: model registry (global, not tenant-owned)
- `id` PK · `task` (classification, sentiment, embedding, llm) · `name` · `version` · `artifact_uri` · `sha256` · `metrics jsonb` · `dataset_ref` · `training_config jsonb` · `is_active` · `created_at`
- **UQ** `(task, name, version)`; partial **UQ** `(task) WHERE is_active`

**ticket_ai_analyses**: one row per analysis run (re-runs keep history)
- `id` PK · `organization_id` · `ticket_id`
- `category_label`, `category_confidence`, `category_top_k jsonb`, `classifier_model_id`
- `sentiment_label`, `sentiment_score`, `sentiment_model_id`
- `priority_suggested`, `priority_score`, `priority_reasons jsonb`, `priority_rules_version`
- `needs_review bool` · `status` (success/partial/failed) · `error` · `latency_ms` · `created_at`
- IX `(ticket_id, created_at DESC)`
- *Implemented in P5-T8 (migration 0008)* with `reason` (created/sweep/manual), `review_threshold`
  (the organisation threshold used) and `sentiment_confidence`; `sentiment_score` is the polarity
  P(positive) − P(negative). The priority columns arrive with the priority scorer (P6-T4). RLS;
  append-only for the app role. CHECKs keep each task's fields all-or-nothing and `status`
  consistent with them. `error` holds only an error class, never ticket text.
- Sweeper lookup: SECURITY DEFINER `ai_unanalysed_tickets(created_before, created_after, limit)`
  returns only `(organization_id, ticket_id)` of recent tickets with no analysis (owner-only
  `owner_sweeper_lookup` SELECT policies on `tickets` and `ticket_ai_analyses`). The job then
  binds that organisation and reads under RLS.

**ticket_embeddings**
- `ticket_id` PK/FK · `organization_id` · `model_id` · `embedding vector(384)` · `created_at`
- **HNSW** index `vector_cosine_ops`. Queries always filter on `organization_id`. (See risk R-07 on filtered HNSW recall: use `hnsw.iterative_scan` (pgvector ≥ 0.8), or exact search at small scale.)
- *Built in P6-T1 (migration 0009):* plus `updated_at` (trigger) and an index on `organization_id`; composite FK `(organization_id, ticket_id)` → tickets; RLS (`tenant_isolation`, FORCE). The app role may SELECT, INSERT and UPDATE (a row from an inactive model is replaced), never DELETE. The vector is of the ticket's subject and description, which never change. SECURITY DEFINER `ai_unembedded_tickets(created_before, limit)` returns only (organisation, ticket) ids of tickets with no vector from the active embedding model, newest first; an owner-only `owner_sweeper_lookup` SELECT policy backs it.

**knowledge_articles**
- `id` PK · `organization_id` · `title` · `body_markdown` · `category_id` nullable · `status` (draft, published, archived) · `version int` · `index_status` (not_indexed, queued, indexed, failed) · `author_id` · `published_at` · timestamps

- *Built in P7-T1 (migration 0011):* plus `updated_by` and `archived_at`; `version` bumped by the
  `bump_ticket_version()` trigger function (If-Match, as tickets); CHECKs on title (1–200 trimmed),
  body (≤ 100,000), status, index status and `published_at` for published articles; composite FKs to
  the organisation's category and users; forced RLS; no DELETE for the app role (archive instead).

**knowledge_chunks** *(the brief's `knowledge_embeddings`)*
- `id` PK · `organization_id` · `article_id` FK ON DELETE CASCADE · `article_version` · `chunk_index` · `heading_path` · `content` · `token_count` · `embedding vector(384)` · `model_id` · `content_tsv tsvector` (generated, GIN)
- **UQ** `(article_id, article_version, chunk_index)` · HNSW on `embedding`
- *Built in P7-T2 (migration 0012):* composite FK to the organisation's article (no cascade:
  articles are never deleted); GIN on the generated `content_tsv` (heading path + content);
  index on `(organization_id, article_id)`; forced RLS; the app role may DELETE (chunks are
  derived and replaced wholesale). Migration 0012 also restricts the article `version` bump to
  content changes (title, body, category, status), so recording `index_status` never invalidates
  an editor's If-Match. SECURITY DEFINER `kb_articles_to_index(limit)` returns only (organisation,
  article) ids of published articles without chunks for their current version from the active
  embedder, and of unpublished articles that still have chunks; owner-only SELECT policies back it.

**ai_response_suggestions**: audit of every RAG draft (FR-6.6)
- `id` PK · `organization_id` · `ticket_id` · `requested_by` · `query_text` · `retrieved jsonb` (chunk ids + scores) · `llm_model` · `prompt_version` · `draft` · `outcome` (answered, insufficient_context, llm_unavailable) · `status` (generated, used, discarded) · `latency_ms` · `created_at`
- *Built in P7-T5 (migration 0013):* plus `validation jsonb` (citation and uncited-claim flags),
  `sent_message_id` (composite FK to the reply the agent sent from the draft; required when
  `used`), `decided_at`, `updated_at`. `retrieved` holds numbers, chunk and article ids, titles,
  heading paths and scores, never passage text. Composite FKs to the organisation's ticket and
  user; forced RLS; no DELETE for the app role.

### 3.4 Operations

**sla_policies**
- `id` PK · `organization_id` · `name` · `priority` · `category_id` nullable · `first_response_minutes` CK > 0 · `resolution_minutes` CK > first_response · `is_active`
- Partial **UQ** `(organization_id, priority, COALESCE(category_id, '00000000-…'))` among active policies. Matching: category-specific policy first, then the priority-only policy.
- Built in migration 0014 (P9-T1): forced RLS, no DELETE for the app role (deactivate instead), changes audit-logged as `sla_policy_updated`. `sla_attention_tickets(now, limit)` is the SLA sweep's SECURITY DEFINER lookup (identifiers only); the owner has a SELECT-only lookup policy on `ticket_events` for it. Notification types gain `sla_at_risk` and `sla_breached`.

**priority_rules** (ENH, but the table is created with M4)
- `id` PK · `organization_id` · `rule_type` (category_base, keyword, threshold) · `config jsonb` · `weight` · `is_active` · `version`

**notifications**
- `id` PK · `organization_id` · `user_id` · `type` · `payload jsonb` · `read_at` · `created_at` · IX `(user_id, read_at NULLS FIRST, created_at DESC)`

**audit_logs**: security/admin events, separate from ticket history
- `id` PK · `organization_id` nullable (pre-auth events) · `actor_user_id` · `action` (login_success, login_failed, user_invited, role_changed, sla_policy_updated, export_downloaded, …) · `entity_type` · `entity_id` · `ip inet` · `metadata jsonb` · `created_at`. Append-only privileges.

**import_jobs** *(migration 0017, P11)*
- `id` PK · `organization_id` · `uploaded_by` (composite FK → users) · `original_filename` (1–255) · `file_size`, `file_sha256` · `file_content bytea` (**D-P11T1-1**: the file is stored in the row, not on disk, because the API and the worker share no disk on the hosted demo; dropped when the job completes or is cancelled, kept when it fails so it can be run again) · `encoding` (utf-8, utf-16, windows-1252), `delimiter`, `headers jsonb`, `preview jsonb`, `total_rows` (sniffed at upload) · `column_mapping jsonb` (field → column), `options jsonb` (`day_first`, `analyse`, `started_by`) · `status` (uploaded, validating, ready, importing, completed, failed, cancelled; the planned `mapping` state was not needed: a mapping change returns the job to `uploaded`, and the `dry_run` flag became the `validating`/`ready` states) · counters `processed_rows`, `valid_rows`, `duplicate_rows`, `error_rows`, `imported_rows`, `created_customers` · `failure_reason` · `validated_at`, `started_at`, `finished_at`, `created_at`, `updated_at`
- Unique partial index: one `importing` job per organisation. RLS; no DELETE for the app role.
- `stalled_import_jobs(before, limit)`: SECURITY DEFINER, ids of `validating`/`importing` jobs not updated since `before`, for the worker's sweep (the owner has a SELECT-only lookup policy, like the other sweepers).

**import_row_errors** *(migration 0017)*
- `id` PK · `organization_id` · `import_job_id` (composite FK, ON DELETE CASCADE) · `row_number` (spreadsheet row; the header is row 1) · `kind` (error, duplicate) · `errors jsonb` (`[{field, message}]`) · `raw_row jsonb` (column → value). At most 5,000 per job; a new dry run deletes and replaces them (the app may DELETE here).

**tickets** gains `import_job_id` (composite FK → import_jobs; only with `source = 'import'`) and two partial indexes, `(organization_id, import_job_id)` and `(organization_id, content_hash)`, the latter for the import duplicate check. Imports take `pg_advisory_xact_lock(0x1A7, hashtext(organization_id))` so two imports of one organisation never check duplicates at the same time; `ticket_ai_analyses.reason` accepts `import`.

### 3.5 Analytics / BI

**daily_ticket_metrics**: rebuilt nightly (idempotent upsert)
- PK `(organization_id, metric_date, category_id)` (category `NULL` → use a sentinel "all" row via a separate `scope` column)
- `tickets_created`, `tickets_resolved`, `negative_share`, `avg_first_response_min`, `median_resolution_min`, `escalations`, `csat_avg`, `csat_count`

**business_insights**
- `id` PK · `organization_id` · `insight_type` (volume_spike, sentiment_shift, resolution_time_increase, recurring_issue, multivariate_anomaly) · `scope jsonb` (category, etc.) · `metric` · `current_value` · `baseline_value` · `change_pct` · `score` (z-score / anomaly score) · `current_period tstzrange` · `baseline_period tstzrange` · `evidence jsonb` · `narrative` · `narrative_source` (template/llm) · `detector_version` · `status` (new, acknowledged, dismissed) · `created_at`
- **UQ** `(organization_id, insight_type, metric, scope, current_period)`, so re-runs do not create duplicates

Built in migration 0016 (P10-T1, P10-T2), with these differences from the sketch above: the metrics scope is a `scope_key` text column (`all` or the category id, in the primary key) with a nullable `category_id`; metrics store counts (`analysed`, `negative`) rather than a share, and `median_resolution_seconds`; first response and CSAT are left to the analytics API. Insight periods are four `date` columns (local days, inclusive) instead of `tstzrange`; the unique key is `(organization_id, insight_type, metric, scope_key, current_start, current_end)`. Forced RLS and composite FKs on both; metrics are rebuilt (the app deletes them), insights are never deleted. `insight_organizations()` (SECURITY DEFINER) returns organisation ids only for the nightly job.

### 3.6 Implementation notes: identity & tenancy (P2-T1, migration `0002`)

What was built for §3.1 and `audit_logs`, including the points this document left open. Decisions
marked *(approved 2026-12-02)* were confirmed by the project owner before implementation.

- **Pre-authentication lookups** *(approved 2026-12-02)*. Login (by org slug), refresh (by cookie)
  and invitation acceptance (by link) happen before an organisation is known, when RLS hides every
  row. Three `SECURITY DEFINER` functions (owner-owned, fixed `search_path`, EXECUTE revoked from
  PUBLIC and granted only to `resolveai_app`) return **only** an organisation id (plus the public
  name for a slug): `auth_resolve_organization(slug)`, `auth_resolve_session_organization(hash)`,
  `auth_resolve_invitation_organization(hash)`. The app then binds that organisation and continues
  under RLS. Only the owner role has the cross-organisation `SELECT` policies these functions need
  (`owner_resolver_lookup` on organizations, auth_sessions, invitations).
- **RBAC catalogue is read-only for the app** *(approved 2026-12-02)*. `permissions`, `roles`,
  `role_permissions`: app role has SELECT only; the owner maintains them through migrations
  (`maintained_by_migrations` policy). Custom roles (FR-1.10, ENH) are supported by the schema
  (`roles.organization_id`) but need a later migration granting writes.
- **`users.permissions_version`** *(approved 2026-12-02)*: integer, default 1; backs the JWT `pv`
  claim from SECURITY_DESIGN.md §2, which the column list above did not include.
- **Permission keys** follow the SECURITY_DESIGN.md §3 matrix (19 keys). `tickets.assign` from the
  examples above is split into `tickets.assign.self` and `tickets.assign.any`.
- **Role scope:** system roles have no organisation, so a composite FK cannot protect
  `users.role_id` / `invitations.role_id`. The `enforce_role_in_organization` trigger rejects a
  role from another organisation.
- **Token hashes** are `bytea` with `CHECK (octet_length(...) = 32)` (SHA-256), so a plaintext token
  cannot be stored. `users.password_hash` must match the Argon2id PHC format.
- **`organizations`** is itself under RLS on `id`: a session sees only its own organisation.
  Organisation signup binds the new (Python-generated) id first, then inserts.
- **`audit_logs`**: `organization_id` NULL is allowed for pre-auth events. Policies: SELECT own
  organisation; INSERT own organisation or NULL; no UPDATE/DELETE policies. App role: SELECT and
  INSERT only. A trigger also rejects UPDATE/DELETE/TRUNCATE for every role (backstop if RLS were
  ever disabled). A CHECK rejects credential-like keys (`password`, `token`, `secret`, `api_key`,
  `authorization`, `cookie`; any depth, any case) in `metadata`.
- **Soft delete:** the app role has no DELETE on `organizations` and `users`.
- **`customers`**: `email` is nullable (imports) but a customer needs an email or an
  `external_ref`; `updated_at` added per the timestamp convention.
- **`updated_at`** is maintained by a `set_updated_at` trigger on organizations, roles, users,
  customers.
- **IDs:** UUIDv7 from `app/core/ids.py` (Python 3.12 has no `uuid.uuid7`).
- **Not built yet:** the other §3.2–3.5 tables arrive with their roadmap tasks.

## 4. Relationship notes (why it is shaped this way)

- **Organisation → everything.** All tenant data hangs off `organizations`. Composite FKs make
  cross-tenant references a constraint violation rather than an application bug.
- **User vs customer** (1 : 0..1): a customer may have a login; an agent has no customer row.
- **Ticket ↔ messages/events** are 1 : N and append-mostly. Status lives on `tickets` for fast
  filtering, and **history lives on `ticket_events`**. The service layer writes both in one transaction.
- **AI outputs are advisory and versioned.** `ticket_ai_analyses` never overwrites `tickets` fields
  directly. When AI values are applied, an event with `actor_type='ai'` records it. This enables override-rate metrics.
- **Embeddings are 1 : 1 with tickets** and 1 : N with articles (chunks). Each row stores `model_id`
  so a model change triggers re-embedding rather than silently mixing vector spaces.
- **ticket_links** is a self-referencing N : M on tickets. Merging is a *link*, never a delete.

## 5. Multi-tenancy strategy

| Option | Isolation | Ops cost | Verdict |
|---|---|---|---|
| Database per tenant | Strongest | High; impossible on free tiers | ✗ |
| Schema per tenant | Strong | Migrations × N schemas | ✗ |
| **Shared schema + `organization_id` + RLS** | Strong if done right | Low | **✓ Recommended** |

**Defence in depth:**
1. **App layer:** every repository method takes `TenantContext`. There is no unscoped query
   helper. The base repository adds `WHERE organization_id = :org` automatically.
   *Implemented in P2-T4* (`backend/app/core/repository.py`): the repository is constructed with a
   `TenantContext` and binds (or verifies) its session's organisation, so the filter and RLS always
   agree. `get()` always issues a `SELECT` (never the identity map), and `add()` rejects an entity
   of another organisation. Integration tests show RLS still hides other organisations' rows when
   a query skips the repository filter.
2. **Database layer:** PostgreSQL Row-Level Security on every tenant table:
   ```sql
   ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
   ALTER TABLE tickets FORCE ROW LEVEL SECURITY;
   CREATE POLICY tenant_isolation ON tickets
     USING (organization_id = NULLIF(current_setting('app.org_id', true), '')::uuid)
     WITH CHECK (organization_id = NULLIF(current_setting('app.org_id', true), '')::uuid);
   ```
   Each request/job transaction sets `app.org_id` transaction-locally. The application connects
   as a **non-owner role without BYPASSRLS**. Migrations use a separate owner role.

   *Implemented in P1-T4* (`backend/app/core/tenancy.py`, generated by `tenant_rls_statements()`):
   - A SQLAlchemy `after_begin` hook runs `SELECT set_config('app.org_id', :org, true)` at the
     start of **every** transaction. `set_config(..., true)` is the parameterised equivalent of
     `SET LOCAL`: values are bound, never interpolated. Without a bound organisation it sets `''`.
   - `NULLIF(…, '')` makes "no organisation" compare as NULL, so policies match **no rows**
     (fail closed). The original form `current_setting('app.org_id')::uuid` would instead raise an
     error on `''`.
3. **Schema layer:** composite FKs (above).
4. **Tests:** a parametrised test hits every endpoint as an org-B user with org-A IDs and expects 404.

*Caveat:* `SET LOCAL` requires a transaction per request and is compatible with Neon's pooled
(PgBouncer transaction-mode) connections. We must never use a session-level `SET`.

## 6. Transactions and consistency

- Ticket creation: reference increment + ticket + first message + `created` event + SLA due times in **one** transaction.
- Status change: row lock (`SELECT … FOR UPDATE`) → validate transition → update → event → notification, all in one transaction.
- Jobs are enqueued **after commit** (to avoid jobs for rolled-back rows). Lost enqueues are recovered by the sweeper, which re-queues recent tickets that have no `ticket_ai_analyses` row (P5-T8).
- Optimistic concurrency on ticket edits via `updated_at` / `version` check: stale update returns `409`.

## 7. Storage budget (hosted demo on a 1 GB free database)

| Item | Est. size per 10k tickets |
|---|---|
| Tickets + messages (avg 3 msgs, ~600 B each) | ~30 MB |
| Events | ~10 MB |
| Embeddings 384-d float4 (~1.6 KB) + HNSW | ~30 MB |
| Indexes (B-tree, GIN, trigram) | ~30–50 MB |

The hosted demo keeps ≤ 20k tickets. That fits comfortably under 1 GB. Local development has no limit.
Attachment files are not in the database (only about 200 bytes of metadata each), and the hosted
demo does not accept them (D-07).

## 8. Migration plan

Alembic, one migration per roadmap task that changes schema. RLS policies, roles and grants are
created in migrations. Seed data (permissions, system roles) lives in data migrations; demo data
lives in a separate `scripts/seed_demo.py`, never in migrations.
