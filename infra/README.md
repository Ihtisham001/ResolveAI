# infra/

Infrastructure and environment configuration. The Compose file itself is `compose.yaml` at the
repository root, so `docker compose` works from there without extra flags.

| Path | Purpose | Task |
|---|---|---|
| `postgres/init/01-roles-and-database.sh` | First-run setup: roles, then the `resolveai` and `resolveai_test` databases | P1-T3, P1-T4 ✅ |
| `postgres/init/lib/configure-database.sh` | Idempotent per-database setup: extensions, schema ownership, privileges | P1-T4 ✅ |
| `scripts/check-stack.sh` | Verifies the running stack (34 checks; the script prints the total) | P1-T3, P1-T4 ✅ |
| `scripts/ensure-test-db.sh` | Adds `resolveai_test` to an **existing** volume (non-destructive) | P1-T4 ✅ |
| `scripts/test-backend.sh` | Runs all backend tests, including integration tests against the stack | P1-T4 ✅ |
| Production Dockerfiles, `lite` hosting profile, deployment notes | | Phase 13 |

GitHub Actions workflows live in `.github/workflows/` (task **P1-T6**) because GitHub requires that location.

## Local stack

```bash
cp .env.example .env            # then replace every change-me value (e.g. `openssl rand -hex 24`)
docker compose up -d --build --wait
infra/scripts/check-stack.sh    # expect: ALL 34 STACK CHECKS PASSED
infra/scripts/test-backend.sh   # unit + integration tests (uses resolveai_test, never dev data)
```

Startup order: `db` and `redis` become healthy → `migrate` applies migrations and exits →
`api` and `worker` start. The `api` health check is `/health/ready`, so it is only healthy when
the database and Redis are reachable.

**Upgrading an existing volume (created before P1-T4):** run `infra/scripts/ensure-test-db.sh`
once to add the test database. No data is changed.

| Service | URL / port (localhost only) |
|---|---|
| API | http://127.0.0.1:8000/health · docs at `/docs` |
| Mailpit (email catcher) | http://127.0.0.1:8025 |
| PostgreSQL | `127.0.0.1:5442`, databases `resolveai` (development) and `resolveai_test` (tests) |
| Redis | `127.0.0.1:6380` |

Useful commands: `docker compose logs -f api worker` · `docker compose down` (keeps data) ·
`docker compose down -v` (**deletes** the local database volume; the init script runs again on next start).

## Database security model (local mirror of docs/DATABASE_DESIGN.md §5)

| Role | Used by | Can |
|---|---|---|
| `postgres` | Init script only | Superuser (container-internal) |
| `resolveai_owner` | The `migrate` service only (Alembic) | Own the databases and schema, create tables, write `alembic_version` |
| `resolveai_app` | API and worker at runtime | Read/write tables created by the owner. **Cannot** create or drop tables, disable or bypass Row-Level Security, change `alembic_version`, switch to the owner role, or create roles/databases |

The owner credentials are given only to the `migrate` container; `check-stack.sh` verifies that
`api` and `worker` do not have them. All TCP connections require SCRAM passwords, including loopback inside the container (the image
default trusts `127.0.0.1`; overridden via `POSTGRES_INITDB_ARGS`). The init script only runs when
the data volume is empty.
