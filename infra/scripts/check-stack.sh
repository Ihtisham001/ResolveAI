#!/usr/bin/env bash
# Verifies the local Docker Compose stack: service health, database security model,
# extensions, Redis, the job queue end to end, the API and Mailpit.
# Usage (from the repo root, with the stack running):  infra/scripts/check-stack.sh
set -uo pipefail
cd "$(dirname "$0")/../.."

if [[ ! -f .env ]]; then echo "FAIL  .env not found (cp .env.example .env)"; exit 1; fi
set -a; source .env; set +a

fails=0
passes=0
pass() { echo "PASS  $1"; passes=$((passes + 1)); }
fail() { echo "FAIL  $1"; fails=$((fails + 1)); }
check() { local desc=$1; shift; if "$@" >/dev/null 2>&1; then pass "$desc"; else fail "$desc"; fi; }
expect_eq() { if [[ "$2" == "$3" ]]; then pass "$1"; else fail "$1 (expected '$3', got '$2')"; fi; }

psql_super() { docker compose exec -T db psql -U postgres -d resolveai -tAqX -c "$1"; }
psql_as() {  # role password sql : TCP over the compose network, exactly like the API/worker
  docker compose exec -T -e PGPASSWORD="$2" db psql -h db -U "$1" -d resolveai -tAqX -v ON_ERROR_STOP=1 -c "$3"
}
psql_loopback() {  # role password sql : TCP on 127.0.0.1 inside the container
  docker compose exec -T -e PGPASSWORD="$2" db psql -h 127.0.0.1 -U "$1" -d resolveai -tAqX -c "$3"
}

echo "== Services"
for svc in db redis api worker mailpit; do
  state=$(docker compose ps --format '{{.Health}}' "$svc" 2>/dev/null)
  [[ "$svc" == mailpit && -z "$state" ]] && state=$(docker compose ps --format '{{.State}}' "$svc")
  if [[ "$state" == healthy || ( "$svc" == mailpit && "$state" == running ) ]]; then
    pass "$svc is $state"; else fail "$svc state: '${state:-not running}'"; fi
done

migrate_exit=$(docker inspect -f '{{.State.ExitCode}} {{.State.Status}}' "$(docker compose ps -a -q migrate)" 2>/dev/null)
expect_eq "migrate (one-shot) completed successfully" "$migrate_exit" "0 exited"

db_healthcheck=$(docker inspect -f '{{join .Config.Healthcheck.Test " "}}' "$(docker compose ps -q db)")
if [[ "$db_healthcheck" == *"-h 127.0.0.1"* && "$db_healthcheck" == *"SELECT 1"* ]]; then
  pass "db health check uses TCP + a query (cannot pass during first-run setup)"
else fail "db health check uses TCP + a query (got: $db_healthcheck)"; fi

echo "== Ports bound to localhost only"
host_ips=$(docker inspect -f '{{range $port, $bindings := .NetworkSettings.Ports}}{{range $bindings}}{{.HostIp}} {{end}}{{end}}' $(docker compose ps -q))
if [[ -z "${host_ips// /}" ]]; then fail "no published ports found (is the stack running?)"
elif tr ' ' '\n' <<<"$host_ips" | grep -v '^$' | grep -qv '^127\.0\.0\.1$'; then
  fail "a port is published on a non-loopback address: $host_ips"
else pass "all $(wc -w <<<"$host_ips" | tr -d ' ') published ports bind to 127.0.0.1"; fi

echo "== Database"
expect_eq "extensions installed (citext, pg_trgm, vector)" \
  "$(psql_super "select string_agg(extname, ',' order by extname) from pg_extension where extname in ('vector','citext','pg_trgm')")" \
  "citext,pg_trgm,vector"
expect_eq "pgvector works (cosine distance of orthogonal vectors = 1)" \
  "$(psql_super "select '[1,0]'::vector <=> '[0,1]'::vector")" "1"
expect_eq "resolveai database owned by resolveai_owner" \
  "$(psql_super "select pg_get_userbyid(datdba) from pg_database where datname='resolveai'")" "resolveai_owner"
expect_eq "app role: not superuser, no BYPASSRLS, cannot create DBs/roles" \
  "$(psql_super "select rolsuper::text||rolbypassrls::text||rolcreatedb::text||rolcreaterole::text from pg_roles where rolname='resolveai_app'")" \
  "falsefalsefalsefalse"
expect_eq "owner role: not superuser, no BYPASSRLS" \
  "$(psql_super "select rolsuper::text||rolbypassrls::text from pg_roles where rolname='resolveai_owner'")" "falsefalse"
check "app role can log in with its password" psql_as resolveai_app "$RESOLVEAI_DB_APP_PASSWORD" "select 1"
check "owner role can log in with its password" psql_as resolveai_owner "$RESOLVEAI_DB_OWNER_PASSWORD" "select 1"
if psql_as resolveai_app "wrong-password" "select 1" >/dev/null 2>&1; then fail "wrong password rejected (network)"; else pass "wrong password rejected (network)"; fi
if psql_loopback resolveai_app "wrong-password" "select 1" >/dev/null 2>&1; then fail "wrong password rejected (loopback)"; else pass "wrong password rejected (loopback)"; fi
expect_eq "pg_hba.conf has no passwordless TCP (host ... trust) rules" \
  "$(psql_super "select count(*) from pg_hba_file_rules where type like 'host%' and auth_method = 'trust'")" "0"
if psql_as resolveai_app "$RESOLVEAI_DB_APP_PASSWORD" "create table should_fail(id int)" >/dev/null 2>&1; then
  fail "app role must NOT be able to create tables"; psql_super "drop table if exists should_fail" >/dev/null
else pass "app role cannot create tables (least privilege)"; fi

# Default privileges: a table created by the owner is usable by the app role (then cleaned up).
psql_as resolveai_owner "$RESOLVEAI_DB_OWNER_PASSWORD" "create table _stack_check(id int)" >/dev/null 2>&1 \
  && pass "owner role can create tables (migrations)" || fail "owner role can create tables"
check "app role can read/write owner-created tables (default privileges)" \
  psql_as resolveai_app "$RESOLVEAI_DB_APP_PASSWORD" "insert into _stack_check values (1); select count(*) from _stack_check"
if psql_as resolveai_app "$RESOLVEAI_DB_APP_PASSWORD" "drop table _stack_check" >/dev/null 2>&1; then
  fail "app role must NOT be able to drop tables"; else pass "app role cannot drop tables"; fi
psql_as resolveai_owner "$RESOLVEAI_DB_OWNER_PASSWORD" "drop table if exists _stack_check" >/dev/null 2>&1

echo "== Migrations and databases"
head_rev=$(docker compose exec -T api alembic heads 2>/dev/null | awk '{print $1}')
db_rev=$(psql_super "select version_num from alembic_version" 2>/dev/null)
if [[ -n "$head_rev" && "$db_rev" == "$head_rev" ]]; then pass "development DB migrated to Alembic head ($head_rev)"
else fail "development DB migrated to Alembic head (head='$head_rev', db='$db_rev')"; fi
expect_eq "test database resolveai_test exists, owned by resolveai_owner" \
  "$(psql_super "select pg_get_userbyid(datdba) from pg_database where datname='resolveai_test'")" "resolveai_owner"
expect_eq "app role cannot change migration history" \
  "$(psql_as resolveai_app "$RESOLVEAI_DB_APP_PASSWORD" "delete from alembic_version" 2>&1 | grep -c 'permission denied')" "1"

echo "== Least privilege in containers"
for svc in api worker; do
  env_dump=$(docker compose exec -T "$svc" printenv 2>/dev/null)
  # Positive control: the runtime URL must be visible, otherwise this check proves nothing.
  if ! grep -q '^RESOLVEAI_DATABASE_URL=postgresql+psycopg://resolveai_app:' <<<"$env_dump"; then
    fail "$svc environment could not be inspected"; continue; fi
  if grep -qE "^RESOLVEAI_MIGRATION_DATABASE_URL=|resolveai_owner|${RESOLVEAI_DB_OWNER_PASSWORD}" <<<"$env_dump"; then
    fail "$svc has no owner/migration credentials"; else pass "$svc has no owner/migration credentials"; fi
done
# The access-token signing key belongs to the API only (P2-T3).
if docker compose exec -T worker printenv RESOLVEAI_JWT_SECRET >/dev/null 2>&1; then
  fail "worker has no JWT signing secret"; else pass "worker has no JWT signing secret"; fi

echo "== Redis"
expect_eq "redis responds to PING" "$(docker compose exec -T redis redis-cli ping | tr -d '\r')" "PONG"

echo "== Job queue end to end (api container -> redis -> worker)"
result=$(docker compose exec -T api python - <<'PY' 2>&1
import asyncio
from arq import create_pool
from app.worker.settings import redis_settings
async def main() -> None:
    pool = await create_pool(redis_settings())
    job = await pool.enqueue_job("ping")
    print(await job.result(timeout=20))
    await pool.aclose()
asyncio.run(main())
PY
)
expect_eq "worker executed 'ping' job" "$(echo "$result" | tail -1)" "pong"

echo "== Database connectivity inside Docker (api container -> db, via the app's own engine)"
db_identity=$(docker compose exec -T api python - <<'PY' 2>&1
import asyncio
from sqlalchemy import text
from app.core.config import get_settings
from app.core.database import Database
async def main() -> None:
    db = Database.from_settings(get_settings())
    assert db is not None
    async with db.sessionmaker() as session:
        row = (await session.execute(text(
            "select current_user, current_database(), current_setting('app.org_id', true)"))).one()
        print(f"{row[0]}|{row[1]}|{row[2]}")
    await db.dispose()
asyncio.run(main())
PY
)
expect_eq "api connects as resolveai_app to resolveai with empty org context" \
  "$(echo "$db_identity" | tail -1)" "resolveai_app|resolveai|"

echo "== API"
api="http://127.0.0.1:${RESOLVEAI_API_PORT:-8000}"
expect_eq "GET /health -> 200" "$(curl -s -o /dev/null -w '%{http_code}' "$api/health")" "200"
expect_eq "unknown route -> problem+json 404" \
  "$(curl -s -o /dev/null -w '%{http_code} %{content_type}' "$api/nope")" "404 application/problem+json"
curl -sI "$api/health" | grep -qi '^x-request-id:' && pass "X-Request-ID header present" || fail "X-Request-ID header present"
expect_eq "GET /health/ready -> 200 (database ok, redis ok)" \
  "$(curl -s -w ' %{http_code}' "$api/health/ready" | python3 -c 'import json,sys; raw=sys.stdin.read(); body,code=raw.rsplit(" ",1); d=json.loads(body); print(code, d["status"], d["checks"]["database"]["status"], d["checks"]["redis"]["status"])')" \
  "200 ready ok ok"
# No side effects: without a token, /auth/me is 401 only if the auth service is configured
# (database + JWT secret); it would be 503 otherwise.
expect_eq "GET /api/v1/auth/me without token -> 401 problem+json (auth configured)" \
  "$(curl -s -o /dev/null -w '%{http_code} %{content_type}' "$api/api/v1/auth/me")" "401 application/problem+json"
expect_eq "GET /api/v1/users without token -> 401 (admin endpoints protected)" \
  "$(curl -s -o /dev/null -w '%{http_code}' "$api/api/v1/users")" "401"

echo "== Mailpit"
expect_eq "Mailpit UI reachable" \
  "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${RESOLVEAI_MAILPIT_UI_PORT:-8025}/")" "200"
# Invitations (P2-T5): the API container sends mail to Mailpit's SMTP port.
expect_eq "api reaches Mailpit SMTP (invitation email)" \
  "$(docker compose exec -T api python -c 'import smtplib; s=smtplib.SMTP("mailpit", 1025, timeout=5); print(s.noop()[0]); s.quit()' 2>/dev/null | tr -d '\r')" "250"

echo
total=$(( passes + fails ))
if (( fails == 0 )); then echo "ALL $total STACK CHECKS PASSED"; else echo "$fails OF $total STACK CHECK(S) FAILED"; fi
exit $(( fails > 0 ))
