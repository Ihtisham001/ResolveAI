#!/usr/bin/env bash
# Verifies the local Docker Compose stack: service health, database security model,
# extensions, Redis, the job queue end to end, the API and Mailpit.
# Usage (from the repo root, with the stack running):  infra/scripts/check-stack.sh
set -uo pipefail
cd "$(dirname "$0")/../.."

if [[ ! -f .env ]]; then echo "FAIL  .env not found (cp .env.example .env)"; exit 1; fi
set -a; source .env; set +a

fails=0
pass() { echo "PASS  $1"; }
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

echo "== API"
api="http://127.0.0.1:${RESOLVEAI_API_PORT:-8000}"
expect_eq "GET /health -> 200" "$(curl -s -o /dev/null -w '%{http_code}' "$api/health")" "200"
expect_eq "unknown route -> problem+json 404" \
  "$(curl -s -o /dev/null -w '%{http_code} %{content_type}' "$api/nope")" "404 application/problem+json"
curl -sI "$api/health" | grep -qi '^x-request-id:' && pass "X-Request-ID header present" || fail "X-Request-ID header present"

echo "== Mailpit"
expect_eq "Mailpit UI reachable" \
  "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${RESOLVEAI_MAILPIT_UI_PORT:-8025}/")" "200"

echo
if (( fails == 0 )); then echo "ALL STACK CHECKS PASSED"; else echo "$fails STACK CHECK(S) FAILED"; fi
exit $(( fails > 0 ))
