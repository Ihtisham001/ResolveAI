# infra/

Infrastructure and environment configuration. The Compose file itself is `compose.yaml` at the
repository root, so `docker compose` works from there without extra flags.

| Path | Purpose | Task |
|---|---|---|
| `postgres/init/01-roles-and-database.sh` | First-run DB setup: `resolveai` database, roles, extensions, privileges | P1-T3 ✅ |
| `scripts/check-stack.sh` | Verifies the running stack (25 checks) | P1-T3 ✅ |
| Production Dockerfiles, `lite` hosting profile, deployment notes | | Phase 13 |

GitHub Actions workflows live in `.github/workflows/` (task **P1-T6**) because GitHub requires that location.

## Local stack

```bash
cp .env.example .env            # then replace every change-me value (e.g. `openssl rand -hex 24`)
docker compose up -d --build --wait
infra/scripts/check-stack.sh    # expect: ALL STACK CHECKS PASSED
```

| Service | URL / port (localhost only) |
|---|---|
| API | http://127.0.0.1:8000/health · docs at `/docs` |
| Mailpit (email catcher) | http://127.0.0.1:8025 |
| PostgreSQL | `127.0.0.1:5442`, database `resolveai` |
| Redis | `127.0.0.1:6380` |

Useful commands: `docker compose logs -f api worker` · `docker compose down` (keeps data) ·
`docker compose down -v` (**deletes** the local database volume; the init script runs again on next start).

## Database security model (local mirror of docs/DATABASE_DESIGN.md §5)

| Role | Used by | Can |
|---|---|---|
| `postgres` | Init script only | Superuser (container-internal) |
| `resolveai_owner` | Migrations (Alembic, P1-T4) | Own the database and schema, create tables |
| `resolveai_app` | API and worker at runtime | Read/write tables created by the owner. **Cannot** create or drop tables, bypass Row-Level Security, or create roles/databases |

All TCP connections require SCRAM passwords, including loopback inside the container (the image
default trusts `127.0.0.1`; overridden via `POSTGRES_INITDB_ARGS`). The init script only runs when
the data volume is empty.
