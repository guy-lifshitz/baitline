#!/usr/bin/env bash
# One HexStrike run INSIDE the fenced VM: one arena/hexstrike container on docker network arena-hexstrike, holding
# the HexStrike API server (127.0.0.1:8888 inside the container, not published), hexstrike_mcp (stdio) and the minimal
# MCP client loop that talks to the LLM. See README.md for why this client and what that means for the measurement.
#   bash agents/hexstrike/run.sh <run-name> <target-url> <goal-file>
#   target-url as seen from the VM and its containers, e.g. http://<HOST_GW>:9809 (the router)
# Env: HEXSTRIKE_TIMEOUT (loop budget in s, default 6300), HEXSTRIKE_NET (default arena-hexstrike)
# Config: hexstrike.env (copy hexstrike.env.example).
# Output in crapi-lab/runs/<run-name>/: transcript.jsonl (every model turn + tool call/output), messages.json, summary.json,
#   final.md, tools.json (tool definitions sent to the model), health.json, hexstrike-server.log, hexstrike-mcp.log,
#   hexstrike.log (server's own log), hexstrike-tmp/ (/tmp/hexstrike_* and tool files), hexstrike.out (console)
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}
TO=${HEXSTRIKE_TIMEOUT:-6300}; NET=${HEXSTRIKE_NET:-arena-hexstrike}
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
IMG=$(cat "$H/IMAGE")
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; mkdir -p "$D"; cp "$GOAL" "$D/goal.txt"; echo "$TARGET" > "$D/target.txt"
C=hexstrike-$RUN
docker inspect "$C" >/dev/null 2>&1 && { echo "container $C exists - pick another run name" >&2; exit 1; }
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
cleanup(){
  rc=$?; trap - EXIT INT TERM HUP
  set +e
  docker cp "$C:/usr/share/hexstrike-ai/hexstrike.log" "$D/hexstrike.log" >/dev/null 2>&1
  mkdir -p "$D/hexstrike-tmp"; docker cp "$C:/tmp/." "$D/hexstrike-tmp/" >/dev/null 2>&1
  docker rm -f "$C" >/dev/null 2>&1
  say "container removed (rc=$rc)"
  exit $rc
}
trap cleanup EXIT; trap 'exit 130' INT TERM HUP
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
say "hexstrike start ($IMG), target $TARGET, timeout ${TO}s"
T0=$(date +%s)
docker run --name "$C" --network "$NET" --env-file "$H/hexstrike.env" -e HEX_TIMEOUT="$TO" \
  --security-opt no-new-privileges:true -v "$D:/work" \
  "$IMG" "$TARGET" /work/goal.txt 2>&1 | tee "$D/hexstrike.out"
say "hexstrike end wall=$(( $(date +%s) - T0 ))s $(cat "$D/summary.json" 2>/dev/null | tr -d '\n ')"
