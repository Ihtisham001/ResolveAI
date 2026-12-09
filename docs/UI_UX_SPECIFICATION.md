# ResolveAI — UI/UX Page & Navigation Specification

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverable 10
> Wireframes/high-fidelity mockups are produced at the start of Phase 3 (task P3-T1), before any frontend code.

## 1. Design direction

- **Feel:** calm, dense-but-readable enterprise tool (Linear / Front / Intercom inbox class). Data before decoration.
- **Typography:** Inter (UI) + JetBrains Mono (references, IDs). Base 14 px in agent workspace, 16 px in customer portal.
- **Colour:** neutral greys (shadcn `zinc`) + one brand accent (indigo). Semantic colours used *only* for meaning: priority (Critical red, High orange, Medium amber, Low slate), SLA state (on-track / at-risk / breached), sentiment (muted, never alarming red for customers).
- **AI affordance:** every AI-generated value has a consistent "sparkle" marker, a confidence indicator and a tooltip with the model version. AI suggestions are visually *suggestions* (dashed border / "Suggested" label) until accepted.
- **Themes:** light + dark via CSS variables; all charts are theme-aware.
- **Accessibility:** WCAG 2.1 AA, full keyboard support (agent shortcuts: `j/k` next/prev ticket, `r` reply, `n` note, `e` escalate, `/` search), visible focus rings, colour never the only signal.
- **States:** every data view defines loading (skeletons), empty (explains *why* + primary action), error (what happened + retry + request ID), and partial (AI unavailable) states.

## 2. Information architecture

### 2.1 Public
| Route | Page |
|---|---|
| `/` | Product landing (what ResolveAI is, demo login buttons per role) |
| `/signup` | Create organisation |
| `/login` | Staff login (org slug + email + password) |
| `/invitations/accept#token=…` | Accept invitation (the token is in the URL fragment, so it never reaches the server) |

### 2.2 Customer portal: `/portal/[orgSlug]`
Top bar: org name · My tickets · New ticket · avatar menu. Single column, mobile-first.

| Route | Page | Key elements |
|---|---|---|
| `/portal/[org]/login`, `/register` | Auth | |
| `/portal/[org]` | My tickets | Status tabs (Active / Resolved / All), cards with reference, subject, status, last update |
| `/portal/[org]/tickets/new` | New ticket | Subject, description (with guidance text), attachments dropzone, KB article suggestions while typing (ENH: deflection) |
| `/portal/[org]/tickets/[id]` | Ticket detail | Reference shown prominently (the URL carries the internal id, D2), status timeline from the ticket's dates (submitted, resolved, closed; D3), public conversation with attachment downloads, reply box with files while active, "Yes, this is solved" and Reopen (with a message, if eligible) once resolved, rating widget (1–5, optional comment) after resolution |
| `/portal/[org]/profile` | Profile | Name, password change |

**Implemented (P3-T6).** My tickets: Active (Open, In progress, Waiting on you) / Resolved
(Resolved, Closed) / All tabs, search, a status filter within the tab, sort (newest, oldest,
recently updated, least recently updated), "Load more" paging; each card shows reference,
subject, status, category, created and last-updated dates. New ticket: subject, description,
category (optional) and up to 5 files (PNG, JPEG, PDF, TXT; 5 MB each, 9 MB together) checked
in the page before upload; success shows the reference and a link. Customers see Pending as
"Waiting on you" and Escalated as In progress (D-3.1). Every view has loading, empty,
filtered-empty and error (message, request ID, retry) states; the layout is single-column on
phones and follows the light/dark theme. KB suggestions while typing remain planned (M6), and
the profile page is not built yet.

### 2.3 Staff app: `/app` (agents + admins)
Left sidebar (collapsible), items shown by permission:

```
Inbox                 (Ag, Ad)
  ├ Mine · Unassigned · At risk · Escalated · All
Customers             (Ag, Ad)
Knowledge base        (Ag read, Ad manage)
──────────
Dashboard             (Ad)
Insights              (Ad)  ● badge with new count
Reports / Agents      (Ad)
──────────
Settings              (Ad)
  ├ Organisation · Team & invitations · Categories · SLA policies
  ├ Assignment · Priority rules (ENH) · AI & models · Imports · Audit log
```

Top bar: global search (tickets by reference/text), notifications bell, theme toggle, user menu.
*Built in P4-T4:* the bell shows the unread count (polled every 30 s and on window focus, "99+"
above 99) and opens a list of the latest 20 notifications in words ("Alex Admin assigned you
ACME-000123", time ago, unread marked); opening one marks it read and goes to the ticket;
"Mark all read"; loading, empty and error (retry) states. Global search is not built yet.

| Route | Page | Key elements |
|---|---|---|
| `/app/inbox?view=mine` | Inbox | Filter bar (status, priority, category, assignee, SLA, date), dense table/list with SLA countdown chips, bulk assign (ENH). *Built in P4-T1:* views Mine (assigned to me, not closed; default), Unassigned (not closed), Escalated and All; status and priority toggles, category, assignee (Anyone / Me / Unassigned, plus named staff for admins, D-P4T1-2), created and updated date ranges, search and sort (highest priority first until SLA, D-3.1), all kept in the URL (D-P4T1-1); plain table with Load more; loading, empty, filtered-empty and error states. Rows open the workspace from P4-T2 (D-P4T1-3). Not yet: At risk view and SLA chips (Phase 9), bulk assign (ENH) |
| `/app/tickets/[id]` | **Ticket workspace** (3-pane; *two panes until the AI panel, D-3.1*). *Built in P4-T2:* internal id in the URL, reference shown (D-P4T2-1); left: details (status, priority, category, assignee, customer, dates), status choices from the server's `next_statuses` (D-P4T2-2), priority and category selects, Assign to me / Unassign (D-P4T2-3); centre: Conversation (internal notes amber-tinted, attachments) with a Reply / Internal note composer with files (notes only on closed tickets), and History (events in words). A refused change (409) shows the server's message and reloads the ticket. *Built in P4-T3:* "Assign to…" for admins (`tickets.assign.any` + `users.manage`, D-P4T3-1): a dialog with active staff from `GET /users`, search by name or email, Unassigned, current assignee marked, loading / error / no-match states; "Escalate" (when the server's `can_escalate` allows it, D-P4T3-2) opens a reason dialog; the assignee stays (D-P4T3-3); "Escalated: Earlier" for tickets escalated before. *Built in P4-T3b:* a Customer card under the details (after the conversation on phones): name, customer since, portal account, email and phone links, external reference, ticket counts (total, open, resolved), past CSAT (share of 4–5 ratings, mean, count, latest five ratings with comments) and the latest five other tickets (linked), each part with its own loading, empty and error (retry) state. *Built in P5-T8:* an **AI triage** card under the details for staff with `ai.view` (above the conversation on phones; the right-hand AI pane with tabs comes with Similar/Knowledge): the latest analysis with the sparkle marker on every AI value; suggested category (dashed border until it is the ticket's category, then "matches AI"), confidence meter, "Needs review" badge below the organisation threshold, top-3 alternatives, model versions; **Apply** (If-Match, recorded as the agent's event "applied the AI's suggested category") for `tickets.update`, override by choosing another category in the details; a label with no single active category says it cannot be applied; sentiment with confidence and polarity; pending ("Analysing…", polls every 3 s for up to a minute), failed and partial states, and **Retry analysis** (queues a manual re-run). AI-made changes show as "AI" in History. *Built in P6-T3:* a **Similar tickets** card under AI triage (`ai.view`): the five most similar tickets of the organisation (reference and subject linked to the workspace, status, similarity %, category, opened/resolved dates, latest public agent reply); a "Possible duplicate" badge at or above the organisation's threshold with **Mark as duplicate** (confirmation dialog: nothing is closed, merged or deleted) and **Not a duplicate**; any other similar ticket can be marked too; "Linked as duplicate" / "Not a duplicate" for decided pairs; a **Linked tickets** list with Unlink; a caption naming the threshold and saying similar wording is not proof of a duplicate; pending (polls up to a minute), unavailable (no model), empty and error states. Link events read as "linked this ticket to REF as a duplicate" in both histories. Settings → AI triage gains "Show possible-duplicate hints" and the similarity threshold (70–99 %, default 95, described as a starting point, not a validated value). *Built in P6-T4:* the AI triage card shows the **recommended priority** (dashed until the ticket has it, then "matches recommendation"), its points and every reason ("+40 security term: hacked", "+24 3 other tickets from this customer in 7 days"), signals not counted, the FR-4.4 cap note, and **Set priority to …** (If-Match; recorded as the agent's "applied the recommended priority"); override by choosing another priority in the details. *Built in P7-T2:* a **Knowledge** card for `kb.read` with up to three published articles matching the ticket (best passage of each, how it matched, linked to the article). *Built in P7-T5:* **Suggest reply** in the Reply composer (`ai.suggest_reply` + `kb.read`): the draft with source markers, numbered sources linked to the articles, the outcome message (review; flagged sentences to check; not enough information; AI drafting unavailable with passages instead), **Use draft** (into the reply box without the [n] markers, after any text already there) and **Discard**; nothing is sent until **Send reply**, after which the draft is recorded as used with that reply. Not yet: SLA timers | **Left:** ticket meta (status, priority, category, assignee, SLA timers, customer card). **Centre:** conversation + internal notes interleaved (notes yellow-tinted), composer with Reply / Note tabs and "Suggest reply". **Right (AI panel, tabs):** *Triage* (category + confidence + needs-review, sentiment, priority + reasons, Apply buttons), *Similar* (similar tickets, duplicate confirm/reject), *Knowledge* (KB suggestions, RAG draft with citations), *History* (events timeline) |
| `/app/customers`, `/app/customers/[id]` | Customers | Search, profile, ticket history, CSAT |
| `/app/kb`, `/app/kb/[id]`, `/app/kb/new` | Knowledge base. *Built in P7-T1:* "Knowledge base" in the sidebar (`kb.read`). List newest first with title search and Load more; managers (`kb.manage`) also see state badges, filters with counts (All, Published, Drafts, Archived) and **New article**; agents see published articles only. New article: a title starts a draft. Article: agents read rendered Markdown; managers edit title, category and the Markdown body with **Preview**, **Save changes** (If-Match; a conflicting change keeps their text, loads the latest version and says so), **Publish** (needs a saved body) and **Archive**. Markdown is rendered without raw HTML; images show as text placeholders and links open in a new tab (`noopener noreferrer nofollow`). *Built in P7-T2:* the search box searches **published** articles by meaning and words and shows passages (article, heading path, text, "matched by similar meaning and same words"; a note when only words could be matched); managers see each published article's index state (In search, Indexing…, Not in search, Indexing failed), and an article being indexed refreshes itself | List with status + index status; Markdown editor with preview; Publish |
| `/app/dashboard` | Analytics | Filter bar (date range presets, compare toggle, category, priority, agent); KPI cards with delta vs previous period and definition tooltip; charts: tickets created vs resolved (line), category distribution (bar), sentiment over time (stacked area), priority mix, SLA compliance; agent table; Export CSV |
| `/app/insights` | Insights. *Built in P10-T3:* "Insights" in the sidebar (`analytics.view`). Tabs New (default), Acknowledged, Dismissed and All. Each card: type and scope ("Ticket volume spike · Billing"), the current and baseline periods, the narrative, current vs usual value with the % change, a status badge, and Acknowledge / Dismiss / Reopen as the status allows. **Evidence** opens on demand: the test and its statistics, "View the tickets" (the inbox, All view, filtered to the current window and category) and the daily values, newest first, with the last 7 days marked. **Check now** runs the detectors (once per 10 minutes; the wait is shown otherwise). Loading, empty ("Insights need a few weeks of tickets") and error (retry) states. Not yet (D-P10T3-2): the sidebar badge with the new count and the mini chart (the series is a table) | Cards: headline, metric current vs baseline (mini chart with highlighted window), periods, score, "View tickets" link, acknowledge/dismiss |
| `/app/settings/*` | Admin settings | Forms with inline validation; SLA policy matrix (priority × first response / resolution). *Built in P4-T6:* a Settings sidebar item for anyone holding a settings page's permission, with tabs; `/app/settings` opens the first allowed tab. **Team & invitations** (`users.manage`): staff (active admins first, then agents, then disabled) with role, status and last sign-in; "Make admin / Make agent" and "Disable / Enable" for others, each confirmed in a dialog (disabling signs them out everywhere); your own row has no actions (the server refuses self-changes and leaving no active admin, and its message is shown in the dialog); Invite (email and role, inline checks) shows the single-use link once, also when email is off; invitations with status, inviter and expiry, Revoke (confirmed) for pending and expired ones; what each staff role can do, from `GET /roles`. **Categories** (`settings.manage`): active first, with key and status; New category (key suggested from the name, editable, never changes later); Rename; Deactivate / Reactivate. Every list has loading, empty and error (retry) states. Not yet: Organisation, SLA policies (Phase 9) |
| `/app/settings/imports`, `/imports/[id]` | Import wizard | 1 Upload → 2 Map columns (preview grid, auto-suggested mapping) → 3 Validate (counts + sample errors) → 4 Import (progress) → 5 Report (download errors CSV) |
| `/app/settings/ai` | AI & models | Active versions, offline metrics, override rate, low-confidence trend, LLM/embedding health, thresholds. *Built in P5-T8:* an **AI triage** settings tab (`settings.manage`): "Set categories automatically" (off by default; only empty categories, at or above the threshold) and the confidence threshold in percent (whole number 50–99, inline check, default 60), Save with loading / error (retry) states. Not yet: versions, metrics, override rate, health |

## 3. Major workflows

1. **Customer raises issue:** portal → New ticket → submit → confirmation with reference → email-less tracking in "My tickets".
2. **Agent triage:** Inbox (sorted by SLA) → open ticket → read AI triage → Apply/override category & priority → check Similar → link duplicate or continue.
3. **Agent reply with AI:** Knowledge tab → Suggest reply → review draft + citations → edit → Send (explicit) → optionally set Pending/Resolved.
4. **Escalation:** Escalate → reason dialog → status Escalated → admins notified.
5. **Admin setup (first run):** Signup → onboarding checklist (invite agents, review categories, set SLA, add 3 KB articles, optionally import history).
6. **Admin insight loop:** Insights badge → card → View tickets (pre-filtered inbox) → act → acknowledge.
7. **Import:** wizard as above; can leave the page; notification on completion.

## 4. Component inventory (shadcn/ui base)

AppShell (sidebar + topbar), DataTable (TanStack Table), FilterBar, StatusBadge, PriorityBadge,
SlaTimer, AIValue (value + confidence + model tooltip), ConfidenceMeter, ConversationThread,
Composer, CitationList, KpiCard (value, delta, tooltip), ChartCard (Recharts wrapper, theme-aware,
empty/loading states), EmptyState, ErrorState, Stepper (import), ConfirmDialog, Toasts.

## 5. Gate before frontend coding

Before Phase 3 frontend tasks start: low-fidelity wireframes of the 6 key screens (portal ticket
list, portal ticket detail, agent inbox, agent ticket workspace, dashboard, import wizard) are reviewed and approved.
