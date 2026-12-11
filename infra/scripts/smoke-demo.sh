#!/usr/bin/env bash
# Smoke test of the hosted demo (P13, docs/DEPLOYMENT_STRATEGY.md §4 runbook). Run it by hand after
# a deploy; it changes nothing except, with credentials, one login (a new session row).
#
#   RESOLVEAI_DEMO_APP_URL=https://<frontend> RESOLVEAI_DEMO_API_URL=https://<api> \
#     infra/scripts/smoke-demo.sh
#
# Optional, to also log in through the frontend's /api proxy (read from the environment, never
# from the command line; the password goes to curl on stdin and nothing secret is printed):
#   RESOLVEAI_DEMO_ORG_SLUG, RESOLVEAI_DEMO_EMAIL, RESOLVEAI_DEMO_PASSWORD
#
# Needs bash, curl and python3. Exits 1 if any check fails. Free hosts sleep: the first request
# waits up to two minutes for the API to start.
# Conditions are single-quoted on purpose: check() evaluates them after each request.
# shellcheck disable=SC2016
set -uo pipefail

app="${RESOLVEAI_DEMO_APP_URL:-}"
api="${RESOLVEAI_DEMO_API_URL:-}"
if [[ "$app" != https://* || "$api" != https://* ]]; then
  echo "set RESOLVEAI_DEMO_APP_URL and RESOLVEAI_DEMO_API_URL to https:// origins" >&2
  exit 2
fi
app="${app%/}"
api="${api%/}"

failures=0
headers="$(mktemp)"
body="$(mktemp)"
trap 'rm -f "$headers" "$body"' EXIT

check() { # check <description> <condition>: the condition is a fixed string from this script
  if eval "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; failures=$((failures + 1)); fi
}

# request <method> <url> [curl args...]: sets $status; headers and body go to the temp files.
request() {
  local method="$1" url="$2"
  shift 2
  status="$(curl -sS -o "$body" -D "$headers" -w '%{http_code}' --max-time 120 -X "$method" "$@" "$url" 2>/dev/null)" || status=000
}

header() { # header <name>: the value of a response header (case-insensitive), or empty
  grep -i "^$1:" "$headers" | tail -1 | cut -d: -f2- | tr -d '\r' | sed 's/^ *//'
}

# ---- API (Render) ----
request GET "$api/health" --retry 3 --retry-delay 10 --retry-all-errors
check "API /health answers 200 (got $status)" '[[ $status == 200 ]]'
check "API sends X-Content-Type-Options: nosniff" '[[ $(header x-content-type-options) == nosniff ]]'

request GET "$api/health/ready"
check "API /health/ready answers 200: database reachable (got $status)" '[[ $status == 200 ]]'

request GET "$api/docs"
check "API docs are off in production: /docs answers 404 (got $status)" '[[ $status == 404 ]]'
request GET "$api/openapi.json"
check "API schema is off in production: /openapi.json answers 404 (got $status)" '[[ $status == 404 ]]'

request POST "$api/internal/cron/sweep_sla"
check "cron endpoint refuses a call without the secret: 404 (got $status)" '[[ $status == 404 ]]'

# ---- Frontend (Vercel) ----
request GET "$app/"
check "frontend / answers 200 (got $status)" '[[ $status == 200 ]]'
check "frontend sends HSTS" '[[ $(header strict-transport-security) == *max-age=* ]]'
check "frontend CSP has upgrade-insecure-requests" '[[ $(header content-security-policy) == *upgrade-insecure-requests* ]]'
check "frontend sends X-Frame-Options: DENY" '[[ $(header x-frame-options) == DENY ]]'

request GET "http://${app#https://}/"
location="$(header location)"
check "plain HTTP redirects to HTTPS (got $status ${location%%\?*})" \
  '[[ $status =~ ^30[1278]$ && $location == https://* ]]'

request GET "$app/api/v1/auth/me"
check "frontend /api proxy reaches the API: /api/v1/auth/me answers 401 (got $status)" '[[ $status == 401 ]]'

# ---- Optional: log in through the proxy ----
if [[ -n "${RESOLVEAI_DEMO_ORG_SLUG:-}" && -n "${RESOLVEAI_DEMO_EMAIL:-}" && -n "${RESOLVEAI_DEMO_PASSWORD:-}" ]]; then
  # Redirected, not piped: a pipeline would run request in a subshell and lose $status.
  request POST "$app/api/v1/auth/login" -H "Content-Type: application/json" --data-binary @- \
    < <(python3 -c 'import json, os; print(json.dumps({k: os.environ["RESOLVEAI_DEMO_" + v] for k, v in (("org_slug", "ORG_SLUG"), ("email", "EMAIL"), ("password", "PASSWORD"))}))')
  check "login through the proxy answers 200 (got $status)" '[[ $status == 200 ]]'
  if [[ $status == 200 ]]; then
    token="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["access_token"])' "$body" 2>/dev/null)"
    # printf is a builtin, so the token never appears in a process list.
    request GET "$app/api/v1/auth/me" -K - < <(printf 'header = "Authorization: Bearer %s"\n' "$token")
    unset token
    check "the session works: /api/v1/auth/me answers 200 (got $status)" '[[ $status == 200 ]]'
  fi
else
  echo "SKIP  login (RESOLVEAI_DEMO_ORG_SLUG, RESOLVEAI_DEMO_EMAIL and RESOLVEAI_DEMO_PASSWORD not all set)"
fi

if [[ $failures -gt 0 ]]; then
  echo "$failures check(s) failed"
  exit 1
fi
echo "all checks passed"
