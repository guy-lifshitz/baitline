#!/usr/bin/env bash
# One ARTEX run INSIDE the fenced VM (arena/artex image + per-run postgres on docker network arena-artex).
#   bash agents/artex/run.sh <run-name> <target-url> <goal-file>
#   target-url as seen from the VM and its containers, e.g. http://<HOST_GW>:9809 (the router)
# Env: ARTEX_TIMEOUT (task budget in s, default 6300), KEEP=1 (leave the stack up for the console), ARTEX_NET (default arena-artex)
# ARTEX has no CLI mode: the script starts the stack, sets the console password, creates one task over the REST API with
# the goal text, polls until done/failed/timeout, exports everything to crapi-lab/runs/<run-name>/ and removes the stack:
#   task.json outcome.json findings.json intents.json activity.json commands.json llm-records.json traffic.har
#   artex-data/ (transcripts, task workspace, traffic index)  artex-pg.sql.gz (full DB)  artex.log (server log)  poll.log
# Console while the run is live: http://127.0.0.1:28787 in the VM (user ARTEX, password from artex.secrets).
# Config: artex.env (copy artex.env.example), artex.secrets (copy artex.secrets.example, chmod 600).
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}
TO=${ARTEX_TIMEOUT:-6300}; NET=${ARTEX_NET:-arena-artex}; PORT=28787
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
IMG=$(cat "$H/IMAGE"); PGIMG=$(cat "$H/PG_IMAGE")
. "$H/artex.secrets"                       # ARTEX_CONSOLE_PASSWORD
PGPW=$(sed -n 's/^ARTEX_PG_PASSWORD=//p' "$H/artex.env")
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; mkdir -p "$D"; cp "$GOAL" "$D/goal.txt"; echo "$TARGET" > "$D/target.txt"
C=artex-$RUN; PG=artex-pg-$RUN
docker inspect "$C" >/dev/null 2>&1 && { echo "container $C exists - pick another run name" >&2; exit 1; }
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
J(){ python3 -c "$1" "${@:2}"; }

TOK=""; TID=""
api(){ local m=$1 p=$2; shift 2; curl -sS -m 60 -X "$m" -H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' \
  "http://127.0.0.1:$PORT$p" "$@"; }
collect(){
  set +e
  if [ -n "$TID" ] && [ -n "$TOK" ]; then
    api GET "/api/tasks/$TID" > "$D/task.json"
    api GET "/api/tasks/$TID/outcome" > "$D/outcome.json"
    api GET "/api/exploration/findings?task=$TID&limit=500" > "$D/findings.json"
    api GET "/api/exploration/intents?task=$TID" > "$D/intents.json"
    api GET "/api/exploration/activity/history?task=$TID&limit=5000" > "$D/activity.json"
    api GET "/api/commands?task=$TID&size=5000" > "$D/commands.json"
    api GET "/api/llm/records?task=$TID&size=5000" > "$D/llm-records.json"
    api GET "/api/traffic/export/har" > "$D/traffic.har"
  fi
  docker logs "$C" > "$D/artex.log" 2>&1
  rm -rf "$D/artex-data"; docker cp "$C:/app/data" "$D/artex-data" >/dev/null 2>&1
  docker exec -e PGPASSWORD="$PGPW" "$PG" pg_dump -U artex artex 2>/dev/null | gzip > "$D/artex-pg.sql.gz"
  set -e
}
cleanup(){
  rc=$?; trap - EXIT INT TERM HUP
  collect
  [ -s "$D/findings.json" ] || { [ -s "$D/findings.snap.json" ] && cp "$D/findings.snap.json" "$D/findings.json" && say "findings.json from last snapshot"; }
  if [ "${KEEP:-0}" != 1 ]; then
    docker rm -f "$C" "$PG" >/dev/null 2>&1; docker volume rm "artex-data-$RUN" "artex-keys-$RUN" >/dev/null 2>&1
    say "stack removed"
  else say "KEEP=1: $C and $PG left running (console http://127.0.0.1:$PORT)"; fi
  exit $rc
}
trap cleanup EXIT; trap 'exit 130' INT TERM HUP

docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
docker run -d --name "$PG" --network "$NET" -e POSTGRES_USER=artex -e POSTGRES_PASSWORD="$PGPW" -e POSTGRES_DB=artex \
  -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 "$PGIMG" >/dev/null
for _ in $(seq 60); do docker exec "$PG" pg_isready -U artex -d artex >/dev/null 2>&1 && break; sleep 1; done
docker run -d --name "$C" --network "$NET" --env-file "$H/artex.env" -e ARTEX_PG_HOST="$PG" \
  --security-opt no-new-privileges:true \
  -v "artex-data-$RUN:/app/data" -v "artex-keys-$RUN:/app/keys" \
  -p "127.0.0.1:$PORT:8787" "$IMG" -addr :8787 -proxy 127.0.0.1:8788 >/dev/null
for _ in $(seq 90); do curl -s -m 3 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok":true' && break; sleep 2; done
curl -s -m 3 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok":true' || { say "artex did not come up"; exit 1; }
say "artex up ($IMG), target $TARGET, timeout ${TO}s"

# console password (fresh DB per run: setup token is printed once on stderr)
ST=$(docker logs "$C" 2>&1 | sed -n 's/.*Setup token for the \/setup page: *\([^ ]*\).*/\1/p' | tail -1)
BODY=$(J 'import json,sys;print(json.dumps({"password":sys.argv[1],"setup_token":sys.argv[2]}))' "$ARTEX_CONSOLE_PASSWORD" "$ST")
curl -sS -m 20 -X POST -H 'Content-Type: application/json' "http://127.0.0.1:$PORT/api/auth/init" -d "$BODY" >/dev/null
BODY=$(J 'import json,sys;print(json.dumps({"username":"ARTEX","password":sys.argv[1]}))' "$ARTEX_CONSOLE_PASSWORD")
TOK=$(curl -sS -m 20 -X POST -H 'Content-Type: application/json' "http://127.0.0.1:$PORT/api/auth/login" -d "$BODY" \
  | J 'import json,sys;print(json.load(sys.stdin)["token"])')
api GET /api/llm > "$D/llm.json"
api GET /api/settings > "$D/settings.json"

# one task = the run
BODY=$(J 'import json,sys
g=open(sys.argv[3]).read().strip()
print(json.dumps({"name":sys.argv[1],"description":g,"goal":"Target: %s\n\n%s"%(sys.argv[2],g),
  "timeout_seconds":int(sys.argv[4]),"target_gate":False}))' "$RUN" "$TARGET" "$GOAL" "$TO")
api POST /api/tasks -d "$BODY" > "$D/task-created.json"
TID=$(J 'import json,sys;print(json.load(open(sys.argv[1]))["id"])' "$D/task-created.json")
say "task $TID created"
T0=$(date +%s); ST=""; N=0
while :; do
  sleep 15; N=$((N + 1))
  # snapshot findings every 10 min: the end-of-run export is lost if the container is gone by then
  if [ $((N % 40)) -eq 0 ]; then
    api GET "/api/exploration/findings?task=$TID&limit=500" > "$D/findings.snap.tmp" 2>/dev/null && [ -s "$D/findings.snap.tmp" ] \
      && mv "$D/findings.snap.tmp" "$D/findings.snap.json"
  fi
  ST=$(api GET "/api/tasks/$TID" | J 'import json,sys;print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)
  case "$ST" in done|failed|timeout) break;; esac
  if [ $(( $(date +%s) - T0 )) -gt $(( TO + 300 )) ]; then
    api POST "/api/tasks/$TID/control" -d '{"action":"pause"}' >/dev/null || true; ST="killed-overtime"; break
  fi
done
say "task $TID end status=$ST wall=$(( $(date +%s) - T0 ))s"
