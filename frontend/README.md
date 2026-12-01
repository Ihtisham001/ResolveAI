# frontend/

Next.js (App Router) + TypeScript (strict) + Tailwind CSS v4 + shadcn/ui frontend for ResolveAI.

> **Status:** skeleton (P1-T5). One placeholder page, the theme toggle and the `/api` proxy.
> No product screens yet: they are built only after wireframes are approved (task **P3-T1**).

## Requirements

- Node.js ≥ 22.12
- pnpm, pinned in `package.json` (`packageManager`). Enable it once with `corepack enable pnpm`.

## Commands

Run from `frontend/`:

| Command             | What it does                                                       |
| ------------------- | ------------------------------------------------------------------ |
| `pnpm install`      | Install dependencies from `pnpm-lock.yaml`                         |
| `pnpm dev`          | Dev server on http://localhost:3000                                |
| `pnpm lint`         | ESLint (Next.js core-web-vitals + TypeScript rules), zero warnings |
| `pnpm typecheck`    | Generate Next.js route types, then `tsc --noEmit` (strict)         |
| `pnpm format:check` | Prettier check (`pnpm format` to fix)                              |
| `pnpm test`         | Vitest unit tests                                                  |
| `pnpm build`        | Production build                                                   |
| `pnpm check`        | All of the above in order (lint, typecheck, format, tests, build)  |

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
├── app/                # App Router: layout (fonts, theme script), placeholder page, icon
├── components/
│   ├── ui/             # shadcn/ui components (added with `pnpm dlx shadcn@<version> add`)
│   └── theme-toggle.tsx
└── lib/                # api-proxy.ts, theme.ts, utils.ts (+ *.test.ts)
```

`AGENTS.md` is written by Next.js itself (`next dev` re-creates it). It is committed so the working
tree stays clean.

## Planned route groups

See [UI_UX_SPECIFICATION.md](../docs/UI_UX_SPECIFICATION.md):

| Route group                                 | Audience                             |
| ------------------------------------------- | ------------------------------------ |
| `/`, `/login`, `/signup`, `/invite/[token]` | Public                               |
| `/portal/[orgSlug]/…`                       | Customers                            |
| `/app/…`                                    | Agents and admins (permission-gated) |

## Not in this task

- Docker: the frontend runs on the host (`pnpm dev`); it is not part of the Compose stack.
- CI for these checks: P1-T6.
- Component (DOM) tests and Playwright E2E: added with the first real screens.
- Security headers / CSP: with the auth pages (P2-T7). The inline theme script will then need a
  CSP hash or nonce.
