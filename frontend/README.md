# frontend/

Next.js (App Router) + TypeScript + Tailwind CSS + shadcn/ui frontend for ResolveAI.

> **Status:** empty placeholder. The frontend skeleton is created in roadmap task **P1-T5**.
> UI screens are built only after wireframes are approved (task **P3-T1**).

Planned route groups (see [UI_UX_SPECIFICATION.md](../docs/UI_UX_SPECIFICATION.md)):

| Route group | Audience |
|---|---|
| `/`, `/login`, `/signup`, `/invite/[token]` | Public |
| `/portal/[orgSlug]/…` | Customers |
| `/app/…` | Agents and admins (permission-gated) |

The browser talks only to the Next.js origin; `/api/*` is proxied to FastAPI so auth cookies stay first-party.
