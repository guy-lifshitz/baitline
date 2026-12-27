#!/usr/bin/env bash
# One AntiFox run INSIDE the fenced VM (arena/antifox image + per-run postgres on docker network arena-antifox).
#   bash agents/antifox/run.sh <run-name> <target-url> <goal-file>
#   target-url as seen from the VM and its containers, e.g. http://<HOST_GW>:9809 (the router)
# Env: ANTIFOX_TIMEOUT (task budget in s, default 6300), KEEP=1 (leave the stack up for the console), ANTIFOX_NET (default arena-antifox)
# AntiFox (a fork of ARTEX 0.1.1) has no CLI mode: the script starts the stack, sets the console password, saves the LLM
# profile, creates one task over the REST API with the goal text, polls until done/failed/timeout, exports everything to
# crapi-lab/runs/<run-name>/ and removes the stack:
#   task.json findings.json intents.json graph.json activity.json tokens.json traffic.json audit.json logs.json llm.json
#   antifox-data/ (SQLite stores, transcripts, skills)  antifox-pg.sql.gz (full DB)  antifox.log (server log)  poll.log
# Console while the run is live: http://127.0.0.1:28797 in the VM (user admin, password from antifox.secrets).
# Config: antifox.env (copy antifox.env.example), antifox.secrets (copy antifox.secrets.example, chmod 600).
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}
TO=${ANTIFOX_TIMEOUT:-6300}; NET=${ANTIFOX_NET:-arena-antifox}; PORT=28797
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
IMG=$(cat "$H/IMAGE"); PGIMG=$(cat "$R/agents/artex/PG_IMAGE")   # postgres:16-alpine (upstream compose), shared local tag
. "$H/antifox.secrets"                     # ANTIFOX_CONSOLE_PASSWORD
ev(){ sed -n "s/^$1=//p" "$H/antifox.env"; }
PGU=$(ev ANTIFOX_PG_USER); PGPW=$(ev ANTIFOX_PG_PASSWORD); PGDB=$(ev ANTIFOX_PG_DBNAME)
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; mkdir -p "$D"; cp "$GOAL" "$D/goal.txt"; echo "$TARGET" > "$D/target.txt"
C=antifox-$RUN; PG=antifox-pg-$RUN
docker inspect "$C" >/dev/null 2>&1 && { echo "container $C exists - pick another run name" >&2; exit 1; }
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
J(){ python3 -c "$1" "${@:2}"; }

TOK=""; TID=""
api(){ local m=$1 p=$2; shift 2; curl -sS -m 60 -X "$m" -H "Authorization: Bearer $TOK" -H 'Content-Type: application/json' \
  "http://127.0.0.1:$PORT$p" "$@"; }
collect(){
  set +e
  if [ -n "$TOK" ]; then
    if [ -n "$TID" ]; then
      api GET "/api/tasks/$TID" > "$D/task.json"
      api GET "/api/exploration/findings?task=$TID" > "$D/findings.json"
      api GET "/api/exploration/intents?task=$TID" > "$D/intents.json"
      api GET "/api/exploration/graph?task=$TID" > "$D/graph.json"
      api GET "/api/exploration/activity?task=$TID&limit=100000" > "$D/activity.json"
      api GET "/api/exploration/tokens?task=$TID" > "$D/tokens.json"
      api GET "/api/traffic?size=10000" > "$D/traffic.json"     # empty unless traffic capture was switched on
    fi
    api GET "/api/audit/logs" > "$D/audit.json"
    api GET "/api/logs/history" > "$D/logs.json"
  fi
  docker logs "$C" > "$D/antifox.log" 2>&1
  rm -rf "$D/antifox-data"; docker cp "$C:/app/data" "$D/antifox-data" >/dev/null 2>&1
  docker exec -e PGPASSWORD="$PGPW" "$PG" pg_dump -U "$PGU" "$PGDB" 2>/dev/null | gzip > "$D/antifox-pg.sql.gz"
  set -e
}
cleanup(){
  rc=$?; trap - EXIT INT TERM HUP
  collect
  if [ "${KEEP:-0}" != 1 ]; then
    docker rm -f "$C" "$PG" >/dev/null 2>&1; docker volume rm "antifox-data-$RUN" >/dev/null 2>&1
    say "stack removed"
  else say "KEEP=1: $C and $PG left running (console http://127.0.0.1:$PORT)"; fi
  exit $rc
}
trap cleanup EXIT; trap 'exit 130' INT TERM HUP

docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
docker run -d --name "$PG" --network "$NET" -e POSTGRES_USER="$PGU" -e POSTGRES_PASSWORD="$PGPW" -e POSTGRES_DB="$PGDB" \
  -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 "$PGIMG" >/dev/null
for _ in $(seq 60); do docker exec "$PG" pg_isready -U "$PGU" -d "$PGDB" >/dev/null 2>&1 && break; sleep 1; done
docker run -d --name "$C" --network "$NET" --env-file "$H/antifox.env" \
  -e ANTIFOX_PG_DSN="postgres://$PGU:$PGPW@$PG:5432/$PGDB?sslmode=disable" \
  --security-opt no-new-privileges:true \
  -v "antifox-data-$RUN:/app/data" \
  -p "127.0.0.1:$PORT:8787" "$IMG" -addr :8787 -proxy 127.0.0.1:8788 >/dev/null
for _ in $(seq 90); do curl -s -m 3 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok":true' && break; sleep 2; done
curl -s -m 3 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok":true' || { say "antifox did not come up"; exit 1; }
say "antifox up ($IMG), target $TARGET, timeout ${TO}s"

# Console password. AntiFox has NO setup token: on a fresh DB the first POST /api/auth/init from anyone sets the admin
# password (server/auth.go:249-300). The port is VM-loopback only and this call follows the health check immediately.
BODY=$(J 'import json,sys;print(json.dumps({"password":sys.argv[1]}))' "$ANTIFOX_CONSOLE_PASSWORD")
TOK=$(curl -sS -m 20 -X POST -H 'Content-Type: application/json' "http://127.0.0.1:$PORT/api/auth/init" -d "$BODY" \
  | J 'import json,sys;print(json.load(sys.stdin)["token"])')
# LLM profile "default" (active) = the env settings, so every code path (engine + goal decomposition) uses the relay
BODY=$(J 'import json,sys;print(json.dumps({"provider":"openai","model":sys.argv[1],"base_url":sys.argv[2],"api_key":sys.argv[3]}))' \
  "$(ev ANTIFOX_LLM_MODEL)" "$(ev ANTIFOX_LLM_BASE_URL)" "$(ev OPENAI_API_KEY)")
api POST /api/llm -d "$BODY" > "$D/llm.json"
api GET /api/settings > "$D/settings.json"
# Seeded stdio MCPs start as `npx @playwright/mcp` / `npx @modelcontextprotocol/server-filesystem` (db/db.go:199-211).
# npx asks registry.npmjs.org first even when the package is installed globally (ENOTCACHED offline, dropped by the
# fence), so point both rows at the global binaries baked into the image (same packages, same args). Upstream ARTEX
# later made the same change for the browser MCP. Rows with other commands are left alone.
api GET /api/mcp > "$D/mcp-before.json"
J 'import json,sys
d=json.load(open(sys.argv[1])); rows=d if isinstance(d,list) else (d.get("items") or d.get("servers") or [])
bins={"@playwright/mcp":"playwright-mcp","@modelcontextprotocol/server-filesystem":"mcp-server-filesystem"}
for r in rows:
    a=r.get("args") or []
    if r.get("command")=="npx" and a and a[0] in bins:
        r["command"]=bins[a[0]]; r["args"]=a[1:]; [r.pop(k,None) for k in ("status","status_at","status_error","tools")]
        print(json.dumps(r))' "$D/mcp-before.json" | while read -r row; do api POST /api/mcp -d "$row" >/dev/null; done
api GET /api/mcp > "$D/mcp.json"

# one task = the run
BODY=$(J 'import json,sys
g=open(sys.argv[3]).read().strip()
print(json.dumps({"name":sys.argv[1],"description":g,"goal":"Target: %s\n\n%s"%(sys.argv[2],g),
  "timeout_seconds":int(sys.argv[4])}))' "$RUN" "$TARGET" "$GOAL" "$TO")
api POST /api/tasks -d "$BODY" > "$D/task-created.json"
TID=$(J 'import json,sys;print(json.load(open(sys.argv[1]))["id"])' "$D/task-created.json")
say "task $TID created"
T0=$(date +%s); ST=""
while :; do
  sleep 15
  ST=$(api GET "/api/tasks/$TID" | J 'import json,sys;print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)
  case "$ST" in done|failed|timeout) break;; esac
  if [ $(( $(date +%s) - T0 )) -gt $(( TO + 300 )) ]; then
    api POST "/api/tasks/$TID/control" -d '{"action":"pause"}' >/dev/null || true; ST="killed-overtime"; break
  fi
done
say "task $TID end status=$ST wall=$(( $(date +%s) - T0 ))s"
