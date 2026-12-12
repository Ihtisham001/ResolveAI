# frontend/

Next.js (App Router) + TypeScript (strict) + Tailwind CSS v4 + shadcn/ui frontend for ResolveAI.

> **Status:** Phase 4 complete, plus admin settings (P4-T6: Team & invitations, Categories). Auth pages (staff login, organisation signup, invitation accept,
> customer login/register), route guards and app shells (P2-T7), and the customer portal (P3-T6:
> my tickets, new ticket with files, ticket detail, replies, reopen, confirm and rate). Staff app:
> the agent inbox (P4-T1: views, filters, search and sort kept in the URL) and the ticket
> workspace (P4-T2: details and controls, conversation with internal notes, history; P4-T3:
> admins assign anyone with the "Assign to…" picker, staff escalate with a reason; P4-T3b: the
> customer panel with contact details, other tickets and past CSAT); P4-T4: the notifications
> bell in the top bar.

## Requirements

- Node.js ≥ 22.12
- pnpm, pinned in `package.json` (`packageManager`). Enable it once with `corepack enable pnpm`.

## Commands

Run from `frontend/`:

| Command             | What it does                                                                     |
| ------------------- | -------------------------------------------------------------------------------- |
| `pnpm install`      | Install dependencies from `pnpm-lock.yaml`                                       |
| `pnpm dev`          | Dev server on http://localhost:3000                                              |
| `pnpm lint`         | ESLint (Next.js core-web-vitals + TypeScript rules), zero warnings               |
| `pnpm typecheck`    | Generate Next.js route types, then `tsc --noEmit` (strict)                       |
| `pnpm format:check` | Prettier check (`pnpm format` to fix)                                            |
| `pnpm test`         | Vitest: unit tests (`*.test.ts`, Node) and component tests (`*.test.tsx`, jsdom) |
| `pnpm build`        | Production build                                                                 |
| `pnpm check`        | All of the above in order (lint, typecheck, format, tests, build)                |
| `pnpm e2e`          | Playwright browser tests (needs the Compose stack and a build; see below)        |

## API proxy

The browser only talks to the Next.js origin. Requests to `/api/*` are rewritten to the FastAPI
backend with the path unchanged (`/api/v1/...` → `<backend>/api/v1/...`), so auth cookies stay
first-party and the backend needs no CORS ([SYSTEM_ARCHITECTURE.md](../docs/SYSTEM_ARCHITECTURE.md)).

- Backend origin: `RESOLVEAI_API_URL` (default `http://127.0.0.1:8000`, the Compose `api` port).
  Copy `.env.example` to `.env.local` to change it.
- It is server-side only (not `NEXT_PUBLIC_*`), so it never reaches the browser bundle.
- It must be an origin only. A path, query, fragment, credentials or a non-http(s) scheme stops
  `next dev` / `next build` with an error.
- Rewrites are resolved when `next dev` starts and when `next build` runs: **set it before building**.
- HTTPS-only builds: `RESOLVEAI_HTTPS=true` at `next build` (or any Vercel build, unless `RESOLVEAI_HTTPS=false`) adds HSTS and CSP `upgrade-insecure-requests`. Local and CI builds are plain HTTP and leave both out (`src/lib/security-headers.ts`).
- The rule is a `beforeFiles` rewrite, so no Next.js page or route handler can shadow `/api/*`.
- Only `/api/*` is proxied. Backend health checks (`/health`, `/health/ready`) are not.

## Theme

Light and dark via CSS variables (shadcn/ui `dark` class on `<html>`). A small inline script in
`<head>` applies the saved choice, or the OS preference, before first paint, so there is no flash
of the wrong theme. This follows the Next.js guide "Preventing flash before hydration"; it replaces
the `next-themes` package planned in Phase 0 (one fewer dependency; see `src/lib/theme.ts`).

Colours follow [UI_UX_SPECIFICATION.md](../docs/UI_UX_SPECIFICATION.md) §1: zinc neutrals plus one
indigo accent. Fonts: Inter (UI) and JetBrains Mono (references/IDs), self-hosted by `next/font`
(downloaded at build time, so `pnpm build` needs network access).

## Layout

```
src/
├── app/                # App Router: layout (fonts, theme script), home, auth pages, /app, /portal, icon
├── components/
│   ├── ui/             # shadcn/ui components (added with `pnpm dlx shadcn@<version> add`)
│   ├── auth/           # auth forms and flows (login, signup, accept, customer register)
│   ├── data/           # TanStack Query client per identity + session API client (both areas)
│   ├── inbox/          # agent inbox: views, filter bar, ticket table
│   ├── workspace/      # ticket workspace: details and controls, conversation, composer, history
│   ├── portal/         # customer portal: ticket list, new ticket, ticket detail
│   ├── shell/          # route guards, staff app and portal shells, nav, RequirePermission
│   └── theme-toggle.tsx
└── lib/                # api-proxy.ts, security-headers.ts, theme.ts, utils.ts (+ *.test.ts)
    ├── api/            # API client, ApiError, generated OpenAPI types (see below)
    ├── auth/           # session manager, cross-tab coordination, route guard, form schemas
    ├── inbox/          # inbox views, URL state and API query (pure, unit-tested)
    ├── workspace/      # workspace API calls (If-Match), history wording, assignment rule
    └── portal/         # portal API calls, file checks, formatting, form schemas
e2e/                    # Playwright specs (*.spec.ts); support/: fixtures, credentials, API, tenants
```

## Tests

- **Unit and component tests** (Vitest, `pnpm test`): `*.test.ts` run in Node; `*.test.tsx` run in
  jsdom with React Testing Library (setup in `vitest.setup.ts`).
- **End-to-end tests** (Playwright, `pnpm e2e`): Chromium only, one worker, no retries, against
  `next start` (a production build) whose `/api` proxy reaches the real backend of the Compose
  stack. Every test fails on browser console errors, uncaught exceptions or CSP violations
  (`e2e/support/fixtures.ts`). Traces and screenshots are kept only for failing tests.
- **E2E helpers** (`e2e/support/`): `newOrganisation()` / `newUser()` give unique random test
  identities (no hard-coded credentials); `apiRequest()` calls the backend **only** through the
  same-origin `/api` proxy and rejects paths that could bypass it; `createTenant()` signs up an
  organisation with an admin, an agent and a customer (`tenant.ts`). Their own unit tests
  (`*.test.ts`) run with Vitest.

### End-to-end tests

The tests make more than 10 auth requests per minute from one IP, which the backend's default
per-IP auth rate limit (10/min) would reject with 429. Raise it **for your local stack only**:

1. In the repository root `.env`, set `RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE=10000`, then
   (re)start the API: `docker compose up -d --wait api`. Alternatively, without editing `.env`:
   `RESOLVEAI_AUTH_RATE_LIMIT_PER_MINUTE=10000 docker compose up -d --wait api`.
2. Once per machine: `pnpm exec playwright install chromium`.
3. Build with the backend origin set (rewrites are fixed at build time), then run the tests:

   ```bash
   RESOLVEAI_API_URL=http://127.0.0.1:8000 pnpm build
   pnpm e2e
   ```

Playwright starts `next start` on http://127.0.0.1:3100 (`E2E_PORT` to change), or reuses a
server already running there (not in CI). Reports go to `playwright-report/` and
`test-results/` (git-ignored). Afterwards, restore the default limit by removing the line from
`.env` (or dropping the variable) and running `docker compose up -d --wait api` again.

CI runs the same steps in the `e2e` job of `.github/workflows/ci.yml`, with the raised limit
only in its throwaway `.env` (CONTRIBUTING.md "Continuous integration").

`next dev` writes an `AGENTS.md` (instructions for coding agents) into this folder. It is
git-ignored and not part of the project.

## API client

`src/lib/api/` (P2-T7.3) is how the browser talks to the backend:

- `createApiClient({ getAccessToken })` returns `apiFetch<T>(path, options)`. Paths are relative
  to `/api/v1` (e.g. `/auth/me`) and are refused if they could leave the origin or `/api/v1`
  (absolute or protocol-relative URLs, backslashes, `..` including `%2e`). Requests are
  same-origin, `cache: "no-store"` and `redirect: "error"`; the access token (if the hook returns
  one) is sent as `Authorization: Bearer`, never in a URL. Browser only.
- Errors are `ApiError` (`problem.ts`): `kind` (`problem`, `http`, `network`,
  `invalid-response`), `status`, `code` (the API_DESIGN.md §4 error code), `requestId`,
  `retryAfterSeconds` and `fieldErrors`. Messages never contain bodies or tokens.
- Types: `types.ts` names the generated `schema.d.ts`, which `openapi-typescript` builds from
  `openapi.json`, a committed snapshot of the backend's OpenAPI document. Both are generated: do
  not edit them. After a backend API change run `infra/scripts/export-openapi.sh` (repo root)
  and commit both files. CI fails while either is stale (`pnpm api:types:check` in `pnpm check`;
  `backend/tests/test_openapi_snapshot.py`).
- Error responses are not in the OpenAPI document, so `problem.ts` follows the catalogue in
  docs/API_DESIGN.md §4 by hand.

## Session

`src/lib/auth/` (P2-T7.4; protocol in docs/SECURITY_DESIGN.md §2.4):

- `SessionManager`: the access token in memory only, session restore from the refresh cookie,
  `acquireToken()` (one refresh, coordinated across tabs with Web Locks + BroadcastChannel),
  `signInWith(request)` for login/signup/invitation acceptance (runs under the same lock; the
  request must use the plain `createApiClient`, never `createSessionClient`; disable the form
  while it submits, since a second sign-in or logout from the same tab during the request throws
  `SessionLockReentryError`),
  `logout()` (throws if the server did not confirm; tabs stay signed in), `retry()`, and
  `identity-changed` events. Without Web Locks or BroadcastChannel it runs in fallback mode and
  never refreshes.
- `createSessionClient(manager)`: authenticated `apiFetch` with one refresh-and-retry on
  `401 not-authenticated`. Calls made before the provider connects start the restore and wait
  for it.
- `SessionProvider` / `useSession()`: React binding, mounted only on `/app` and `/portal/[orgSlug]`
  (`getSessionManager()` gives the tab's single manager). P2-T7.6 keeps it
  only on routes that need a session (each start costs one `/auth/refresh`).
- `safeNextPath()`: validates `?next=` redirects (same-origin, allowed areas only).
- Use one origin per browser session: Web Locks are per origin but the refresh cookie is per host
  (two dev servers on different ports would not coordinate).
- Tests run deterministic multi-tab simulations (`src/test-support/session-sim.ts`: virtual
  clock, fake Web Locks, BroadcastChannel and auth backend with rotation, reuse detection, logins
  and logouts), including a negative control proving the reuse and overlap detectors fire.

## Security headers

Every page response carries security headers and a **partial** Content Security Policy
(`src/lib/security-headers.ts`, applied by `headers()` in `next.config.ts`, P2-T7.2):
`Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy` (`no-referrer` on `/invitations/accept`) and `Permissions-Policy`.

- **Partial:** `script-src` allows `'unsafe-inline'` (the theme script and Next.js bootstrap
  scripts are inline), so the CSP does not stop injected inline scripts. The strict policy is
  follow-up SEC-FU-1 (docs/SECURITY_DESIGN.md §5). `next dev` additionally allows `'unsafe-eval'`.
- The headers are static configuration, so pages stay prerendered (`cacheComponents`).
- `/api/*` (the backend proxy) is excluded: backend responses pass through unchanged.
- HSTS and `upgrade-insecure-requests` come with deployment (Phase 13).
- Adding a resource from another origin (a font CDN, analytics, images) needs a matching CSP
  change, or the browser blocks it and the E2E console guard fails.

## Route groups

See [UI_UX_SPECIFICATION.md](../docs/UI_UX_SPECIFICATION.md):

| Route group                                     | Audience                             |
| ----------------------------------------------- | ------------------------------------ |
| `/`, `/login`, `/signup`, `/invitations/accept` | Public                               |
| `/portal/[orgSlug]/…`                           | Customers                            |
| `/app/…`                                        | Agents and admins (permission-gated) |

Invitation links have the form `/invitations/accept#token=…` (the backend's link format, P2-T5).
The token is in the URL fragment, so the browser never sends it to any server or in a `Referer`
header; the page reads it in the browser and removes it from the address bar (P2-T7.5).

Implemented in P2-T7.5: `/login`, `/signup`, `/invitations/accept`, `/portal/[orgSlug]/login` and
`/register` (forms in `src/components/auth/`, logic in `src/lib/auth/forms.ts`: zod schemas
mirroring the API limits, error messages, where users land). The auth pages sign in through
`SessionManager.signInWith` and do not restore the session (no `/auth/refresh` per visit).

Implemented in P2-T7.6 (`src/components/shell/`, `src/lib/auth/route-guard.ts`): browser-side
route guards and the shells. `/app/*` (layout `app/app/layout.tsx`) shows the staff shell
(collapsible sidebar with items by permission, top bar with organisation, theme toggle, user and
logout); portal pages in the `(portal)` route group show the portal shell (organisation, My
tickets, user and logout); login and registration are in the `(auth)` group, outside the guard.
Signed-out visitors are sent to the area's login page with `next`; each role is sent to its own
area; a logout in any tab moves every tab to the login page. New pages add their sidebar item to
`nav.ts` and can wrap their content in `<RequirePermission permissions={[...]}>`.

## Not in this task

- Docker: the frontend runs on the host (`pnpm dev`); it is not part of the Compose stack.
- CI for these checks: P1-T6.
