# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) once the first release is tagged.

## [Unreleased]

### Added
- Monorepo layout: `backend/`, `frontend/`, `ml/`, `infra/` placeholders, each documenting its planned contents (P1-T1).
- `.editorconfig`, `.gitattributes`, `CONTRIBUTING.md` and this changelog (P1-T1).

- Backend skeleton (P1-T2): FastAPI app factory, typed settings, structlog JSON/console logging,
  `X-Request-ID` middleware, RFC 9457 problem+json error handling, `GET /health`, 21 tests,
  Ruff and strict mypy configuration. Managed with uv on Python 3.12.
- Local Docker Compose stack (P1-T3): PostgreSQL 17 + pgvector 0.8.7, Redis 8.8, API, ARQ worker
  (diagnostic `ping` job) and Mailpit. Loopback-only ports, no default passwords, non-root containers,
  hot reload.
- Database init script (P1-T3): `resolveai_owner` (migrations) and `resolveai_app` (runtime: no
  superuser, no BYPASSRLS, cannot create or drop tables), extensions `vector`, `citext`, `pg_trgm`,
  default privileges.
- `infra/scripts/check-stack.sh` (P1-T3): 25 checks covering health, port binding, roles and
  privileges, password authentication, pgvector, Redis, the queue round trip, the API and Mailpit.
- API error-type catalogue in `docs/API_DESIGN.md` §4 (P1-T2).

### Security
- The Postgres image trusts passwordless TCP connections on 127.0.0.1 inside the container by default.
  All TCP connections now require SCRAM passwords (P1-T3).

### Fixed
- ARQ log lines were printed twice (P1-T3).
- HTTP-client libraries (`httpx`, `httpcore`) logged full URLs, including query strings, at INFO level.
  They are now limited to WARNING to keep personal data out of logs (P1-T2).
- `.gitignore` used unanchored `data/` and `models/` patterns that would have hidden `ml/data/README.md` and any source package named `models` (P1-T1).

## 2026-12-01: Phase 0 complete

### Added
- Approved planning documentation: product requirements, system architecture, database design, AI/ML and dataset strategy, API design, UI/UX specification, security design, deployment strategy, development roadmap, risk register and Phase 0 summary.
- README, MIT licence and `.gitignore`.
