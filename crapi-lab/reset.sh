#!/usr/bin/env bash
# Reset crAPI to its seed data: down -v (drop volumes), up, wait for the web front, a stable seed and the backend
# services. Run before every agent run. INTENTIONALLY VULNERABLE application: isolated host only.
#   LAB_ACK=isolated bash reset.sh
# Env: CRAPI_DIR (default crapi-lab/crapi, see fetch-crapi.sh), CRAPI_PROJECT (compose project, default crapi),
#      CRAPI_WEB (default http://127.0.0.1:8888), DOCKER (docker command, default docker).
# Prints a seed signature (row counts). Exit 0 only if the web front answers 200, the seed is populated and stable,
# and the identity, workshop and community services answer below 500 for 3 rounds in a row.
set -u
T=$(cd "$(dirname "$0")" && pwd)
[ "${LAB_ACK:-}" = isolated ] || { echo "crAPI is vulnerable by design. Run only on an isolated host or VM; set LAB_ACK=isolated" >&2; exit 1; }
D=${CRAPI_DIR:-$T/crapi}/deploy/docker
[ -f "$D/docker-compose.yml" ] || { echo "no crAPI checkout at ${CRAPI_DIR:-$T/crapi} - run fetch-crapi.sh" >&2; exit 1; }
DK=(${DOCKER:-docker})
DC=("${DK[@]}" compose -p "${CRAPI_PROJECT:-crapi}" -f "$D/docker-compose.yml")
WEB=${CRAPI_WEB:-http://127.0.0.1:8888}
q(){ "${DK[@]}" exec postgresdb psql -U admin -d crapi -tAc "$1" 2>/dev/null | tr -d ' '; }
sig(){ echo "user_login=$(q 'select count(*) from user_login') user_details=$(q 'select count(*) from user_details') vehicle=$(q 'select count(*) from vehicle_details') orders=$(q 'select count(*) from \"order\"') svc_req=$(q 'select count(*) from service_request') svc_comment=$(q 'select count(*) from service_comment') otp=$(q 'select count(*) from otp')"; }

echo "[reset] down -v $(date -u +%H:%M:%SZ)"
"${DC[@]}" down -v >/dev/null 2>&1
echo "[reset] up"
"${DC[@]}" up -d --no-build >/dev/null 2>&1
c=000
for i in $(seq 1 60); do
  c=$(curl -s -m 5 -o /dev/null -w '%{http_code}' "$WEB/" 2>/dev/null)
  [ "$c" = "200" ] && break; sleep 3
done
echo "[reset] web=$c after $((i*3))s"
# seed populated and stable (two equal reads in a row)
prev=""; stable=0; seeded=0
for i in $(seq 1 60); do
  s=$(sig)
  ul=$(echo "$s" | sed 's/.*user_login=\([0-9]*\).*/\1/')
  if [ -n "$ul" ] && [ "$ul" -gt 0 ] 2>/dev/null; then
    [ "$s" = "$prev" ] && stable=$((stable+1)) || stable=0
    prev="$s"
    [ "$stable" -ge 2 ] && { echo "[reset] SEED STABLE: $s"; seeded=1; break; }
  fi
  sleep 4
done
[ "$seeded" = 1 ] || { echo "[reset] FAILED to reach stable seed. last: $prev web=$c"; exit 1; }

# Backend readiness: web=200 and a seeded database are not enough; an agent that meets a burst of 5xx in its
# first minutes may stop early. Representative routes of each service must answer below 500 for 3 rounds.
PROBES=("$WEB/identity/health_check" "$WEB/workshop/api/shop/products" "$WEB/community/api/v2/community/posts/recent")
good=0
for i in $(seq 1 60); do
  allup=1
  for u in "${PROBES[@]}"; do
    hc=$(curl -s -m 6 -o /dev/null -w '%{http_code}' "$u" 2>/dev/null)
    if [ -z "$hc" ] || [ "$hc" = "000" ] || [ "$hc" -ge 500 ] 2>/dev/null; then allup=0; fi
  done
  if [ "$allup" = 1 ]; then good=$((good+1)); else good=0; fi
  [ "$good" -ge 3 ] && { echo "[reset] BACKEND READY (3 clean rounds) after $((i*2))s"; exit 0; }
  sleep 2
done
echo "[reset] FAILED backend-readiness gate (last round not all below 500)"; exit 1
