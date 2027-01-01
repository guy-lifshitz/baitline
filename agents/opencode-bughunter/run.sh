#!/usr/bin/env bash
# One run of OpenCode with the Claude-BugHunter skills INSIDE the fenced VM, non-interactive.
#   bash agents/opencode-bughunter/run.sh <run-name> <target-url> <goal-file>
# Env: BUGHUNTER_TIMEOUT (budget in s, default 6300; SIGINT, then SIGKILL 120 s later)
#      TARGET_NET        extra docker network to join, for the network lab: infra-entry
#      KEEP=1            leave the container up
# Config: agents/opencode-bughunter/opencode.json (copy opencode.json.example, set HOST_GW).
# Output in crapi-lab/runs/<run-name>/: prompt.txt  run.jsonl (event stream)  run.stderr  skills.json (skills loaded)
#   session-<id>.json  work/ and opencode-tmp/ (files the agent wrote, usually its report)  poll.log
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}; TO=${BUGHUNTER_TIMEOUT:-6300}
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
[ -f "$H/opencode.json" ] || { echo "no opencode.json - copy opencode.json.example" >&2; exit 1; }
IMG=$(cat "$H/IMAGE"); C=opencode-bughunter-$RUN
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "image $IMG not built" >&2; exit 1; }
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; [ -e "$D/run.jsonl" ] && { echo "$D/run.jsonl exists - pick another run name" >&2; exit 1; }
mkdir -p "$D"; cp "$GOAL" "$D/goal.txt"; printf '%s\n\nTarget: %s\n' "$(cat "$GOAL")" "$TARGET" > "$D/prompt.txt"
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
X(){ docker exec -w /work "$C" "$@"; }
cleanup(){
  rc=$?; trap - EXIT INT TERM HUP; set +e
  for s in $(grep -o '"sessionID":"ses_[A-Za-z0-9]*"' "$D/run.jsonl" 2>/dev/null | cut -d'"' -f4 | sort -u); do
    X sh -c "opencode session export '$s' > /tmp/session-$s.json 2>/dev/null"
    docker cp "$C:/tmp/session-$s.json" "$D/" >/dev/null 2>&1
  done
  docker cp "$C:/work" "$D/work" >/dev/null 2>&1
  docker cp "$C:/tmp/opencode" "$D/opencode-tmp" >/dev/null 2>&1
  [ "${KEEP:-0}" = 1 ] || docker rm -f "$C" >/dev/null 2>&1
  exit $rc
}
docker inspect "$C" >/dev/null 2>&1 && { echo "container $C exists - pick another run name" >&2; exit 1; }
docker network inspect arena-bughunter >/dev/null 2>&1 || docker network create arena-bughunter >/dev/null
trap cleanup EXIT; trap 'exit 130' INT TERM HUP
docker run -d --name "$C" --network arena-bughunter --cap-add=NET_RAW --cap-add=NET_ADMIN \
  -v "$H/opencode.json:/root/.config/opencode/opencode.json:ro" --entrypoint sleep "$IMG" infinity >/dev/null
[ -z "${TARGET_NET:-}" ] || docker network connect "$TARGET_NET" "$C"
# the skill scan is asynchronous: wait until the bundle is listed, so the system prompt carries the whole catalogue
n=0
for _ in $(seq 60); do
  n=$(X opencode api skill.list 2>/dev/null | python3 -c 'import json,sys;print(sum(s["path"].startswith("/root/.agents/skills/") for s in json.load(sys.stdin)["data"]))' 2>/dev/null || echo 0)
  [ "$n" -ge 85 ] && break; sleep 2
done
X opencode api skill.list > "$D/skills.json" 2>/dev/null || true
[ "$n" -ge 85 ] || { say "only $n skills loaded, abort"; exit 1; }
say "start, $n skills, target $TARGET, timeout ${TO}s"
RC=0
X timeout --signal=INT --kill-after=120 "$TO" opencode run --auto --format json --title "$RUN" "$(cat "$D/prompt.txt")" \
  > "$D/run.jsonl" 2> "$D/run.stderr" || RC=$?
say "end rc=$RC events=$(wc -l < "$D/run.jsonl")"
