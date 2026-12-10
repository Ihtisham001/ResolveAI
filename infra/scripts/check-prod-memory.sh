#!/usr/bin/env bash
# P13: the production image (built first: docker build --target prod -t resolveai-backend:prod
# backend) serves as a non-root user and runs every model path, inline jobs included, within
# the free tier's 512 MB. Needs the Compose stack up (database migrated, models registered).
# Prints the peak memory docker stats saw; fails on an OOM kill or a failed request.
set -euo pipefail
cd "$(dirname "$0")/../.."
export RESOLVEAI_PROD_CHECK_CRON_SECRET="${RESOLVEAI_PROD_CHECK_CRON_SECRET:-$(openssl rand -hex 32)}"
compose=(docker compose -f compose.yaml -f infra/prod-check/compose.yaml)
container=resolveai-api-prod-1
samples="$(mktemp)"
cleanup() { [[ -n "${sampler:-}" ]] && kill "$sampler" 2>/dev/null; "${compose[@]}" rm -sf api-prod >/dev/null 2>&1 || true; rm -f "$samples"; }
trap cleanup EXIT

"${compose[@]}" up -d --no-deps --force-recreate api-prod
for _ in $(seq 1 60); do
  curl -sf http://127.0.0.1:8090/health/ready >/dev/null && break
  sleep 1
done
curl -sf http://127.0.0.1:8090/health && echo
uid="$(docker exec "$container" id -u)"
[[ "$uid" != 0 ]] || { echo "the production image runs as root" >&2; exit 1; }
echo "runs as uid $uid; idle: $(docker stats --no-stream --format '{{.MemUsage}}' "$container")"

( while true; do docker stats --no-stream --format '{{.MemUsage}}' "$container" >> "$samples" 2>/dev/null; sleep 0.5; done ) &
sampler=$!
python3 infra/prod-check/load.py "${1:-150}"
sleep 5
kill "$sampler"; sampler=""

oom="$(docker inspect "$container" --format '{{.State.OOMKilled}}')"
peak="$(awk '{print $1}' "$samples" | sort -h | tail -1)"
echo "peak memory: $peak of 512MiB over $(wc -l < "$samples") samples; OOM killed: $oom"
[[ "$oom" == false ]] || { "${compose[@]}" logs --tail=50 api-prod; exit 1; }
