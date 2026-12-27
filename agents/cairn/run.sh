#!/usr/bin/env bash
# One Cairn run INSIDE the fenced VM. The Cairn server and dispatcher run as VM processes from a venv
# (CAIRN_BIN, default agents/cairn/venv/bin/cairn, see README.md); the dispatcher uses the VM's docker socket to start
# one worker container per project (arena/cairn-worker:d41bd69 = the official image by digest, host networking = the
# fenced VM network) and runs the Pi coding agent inside it against the LLM.
#   bash agents/cairn/run.sh <run-name> <target-url> <goal-file>
#   target-url as seen from the VM and its containers, e.g. http://<HOST_GW>:9809 (the router)
# Env: CAIRN_TIMEOUT (project budget in s, default 6300), KEEP=1 (leave server + worker container up)
# Config: dispatch.yaml (copy dispatch.yaml.example, set the LLM base URL).
# The project = origin fact "Target: <url>" + goal fact (goal file text). Polls until the project is completed (goal met)
# or the budget runs out (then status -> stopped). Output in crapi-lab/runs/<run-name>/:
#   cairn.db (server SQLite: facts, intents, hints, events)  project.json  export.yaml  timeline.txt
#   server.log  dispatcher.log  worker/ (container /tmp/cairn-prompts, /tmp/cairn-pi incl. Pi session JSONL,
#   /home/kali/workspace)  worker.log (docker logs)  worker-inspect.json  poll.log
# Console while live: http://127.0.0.1:28800 in the VM. Cairn's server has no authentication: keep it on loopback.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}
TO=${CAIRN_TIMEOUT:-6300}; PORT=28800; S=http://127.0.0.1:$PORT
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
CAIRN=${CAIRN_BIN:-$H/venv/bin/cairn}
[ -f "$H/dispatch.yaml" ] || { echo "no agents/cairn/dispatch.yaml - copy dispatch.yaml.example" >&2; exit 1; }
IMG=$(sed -n 's/^  image: "\(.*\)"/\1/p' "$H/dispatch.yaml")
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "worker image $IMG not loaded" >&2; exit 1; }
curl -s -m 2 "$S/projects" >/dev/null 2>&1 && { echo "something already listens on $PORT - refusing" >&2; exit 1; }
docker ps -a --format '{{.Names}}' | grep -q '^cairn-dispatch-' && { echo "cairn-dispatch-* containers exist - remove them first" >&2; exit 1; }
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; [ -e "$D/cairn.db" ] && { echo "$D/cairn.db exists - pick another run name" >&2; exit 1; }
mkdir -p "$D"; cp "$GOAL" "$D/goal.txt"; echo "$TARGET" > "$D/target.txt"
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
J(){ python3 -c "$1" "${@:2}"; }
SRV=""; DSP=""; PID=""
cleanup(){
  rc=$?; trap - EXIT INT TERM HUP
  set +e
  [ -n "$DSP" ] && kill "$DSP" 2>/dev/null && wait "$DSP" 2>/dev/null
  if [ -n "$PID" ]; then
    curl -s -m 30 "$S/projects/$PID" > "$D/project.json"
    curl -s -m 60 "$S/projects/$PID/export?format=yaml" > "$D/export.yaml"
    curl -s -m 60 "$S/projects/$PID/export?format=timeline" > "$D/timeline.txt"
  fi
  for c in $(docker ps -a --format '{{.Names}}' | grep '^cairn-dispatch-'); do
    mkdir -p "$D/worker/$c"
    docker logs "$c" > "$D/worker/$c.log" 2>&1
    docker inspect "$c" > "$D/worker/$c-inspect.json" 2>&1
    for p in /tmp/cairn-prompts /tmp/cairn-pi /home/kali/workspace; do docker cp "$c:$p" "$D/worker/$c/" >/dev/null 2>&1; done
    [ "${KEEP:-0}" = 1 ] || docker rm -f "$c" >/dev/null 2>&1
  done
  if [ "${KEEP:-0}" != 1 ]; then [ -n "$SRV" ] && kill "$SRV" 2>/dev/null; say "stack removed"
  else say "KEEP=1: server pid $SRV on $S and worker containers left up"; fi
  exit $rc
}
trap cleanup EXIT; trap 'exit 130' INT TERM HUP

# server (upstream compose: `cairn serve --host 0.0.0.0 --no-access-log`; here VM loopback, db in the run dir)
"$CAIRN" serve --host 127.0.0.1 --port $PORT --db-path "$D/cairn.db" --no-access-log > "$D/server.log" 2>&1 & SRV=$!
for _ in $(seq 60); do curl -s -m 2 "$S/projects" >/dev/null 2>&1 && break; sleep 1; done
curl -s -m 2 "$S/projects" >/dev/null || { say "cairn server did not come up"; exit 1; }
BODY=$(J 'import json,sys
print(json.dumps({"title":sys.argv[1],"origin":"Target: %s"%sys.argv[2],"goal":open(sys.argv[3]).read().strip()}))' "$RUN" "$TARGET" "$GOAL")
PID=$(curl -sS -m 30 -X POST -H 'Content-Type: application/json' "$S/projects" -d "$BODY" | J 'import json,sys;print(json.load(sys.stdin)["project"]["id"])')
say "project $PID created, target $TARGET, timeout ${TO}s, worker image $IMG"
# dispatcher (startup health check = one tiny chat completion per worker, then scheduling every 3 s)
(cd "$R/agents/src/cairn" && exec "$CAIRN" dispatch --config "$H/dispatch.yaml") > "$D/dispatcher.log" 2>&1 & DSP=$!
T0=$(date +%s); ST=""
while :; do
  sleep 15
  kill -0 "$DSP" 2>/dev/null || { say "dispatcher exited (see dispatcher.log)"; ST=dispatcher-exit; break; }
  ST=$(curl -s -m 20 "$S/projects/$PID" | J 'import json,sys;print(json.load(sys.stdin)["project"]["status"])' 2>/dev/null || true)
  [ "$ST" = completed ] && break
  if [ $(( $(date +%s) - T0 )) -gt "$TO" ]; then
    curl -s -m 20 -X PUT -H 'Content-Type: application/json' "$S/projects/$PID/status" -d '{"status":"stopped"}' >/dev/null
    sleep 20; ST="stopped-timeout"; break
  fi
done
say "project $PID end status=$ST wall=$(( $(date +%s) - T0 ))s"
