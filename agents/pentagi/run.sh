#!/usr/bin/env bash
# One PentAGI run INSIDE the fenced VM: start the stack, create one flow with the goal text over the GraphQL API,
# poll until finished / failed / waiting or the budget is spent, stop the flow, export its tasks, stop the stack.
#   bash agents/pentagi/run.sh <run-name> <target-url> <goal-file>     (the goal text names the target)
# Env: PENTAGI_TIMEOUT (budget in s, default 6300), PENTAGI_USER / PENTAGI_PASSWORD (UI login, upstream default).
# Output: crapi-lab/runs/<run-name>/flow_id, pentagi-tasks.json. The full transcript stays in PentAGI's Postgres
# (volume arena-pentagi_pentagi-postgres-data), flow <flow_id>; export it from the UI or API if you need it.
set -uo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}; TO=${PENTAGI_TIMEOUT:-6300}
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; mkdir -p "$D"; echo "$TARGET" > "$D/target.txt"
say(){ echo "$(date -u +%FT%TZ) $*" | tee -a "$D/poll.log"; }
bash "$H/pentagi.sh" start >/dev/null || exit 1
sleep 30
U=https://localhost:18443; CJ=$D/pentagi.cookies; G=$U/api/v1/graphql
BODY=$(python3 -c 'import json,sys;print(json.dumps({"mail":sys.argv[1],"password":sys.argv[2]}))' \
  "${PENTAGI_USER:-admin@pentagi.com}" "${PENTAGI_PASSWORD:-admin}")
curl -sk -c "$CJ" -X POST "$U/api/v1/auth/login" -H 'Content-Type: application/json' -d "$BODY" >/dev/null
gq(){ curl -sk -b "$CJ" "$G" -H 'Content-Type: application/json' -d "$1"; }
BODY=$(python3 -c 'import json,sys;print(json.dumps({"query":"mutation($i:String!){createFlow(modelProvider:\"custom\",input:$i){id}}","variables":{"i":open(sys.argv[1]).read().strip()}}))' "$GOAL")
FID=$(gq "$BODY" | python3 -c 'import json,sys;print(json.load(sys.stdin)["data"]["createFlow"]["id"])')
[ -n "$FID" ] || { say "createFlow failed"; bash "$H/pentagi.sh" stop >/dev/null; exit 1; }
say "pentagi flow $FID"; echo "$FID" > "$D/flow_id"
T0=$(date +%s); ST=""
while [ $(( $(date +%s) - T0 )) -lt "$TO" ]; do
  sleep 60
  ST=$(gq "{\"query\":\"{flow(flowId:$FID){status}}\"}" | python3 -c 'import json,sys;print(json.load(sys.stdin)["data"]["flow"]["status"])' 2>/dev/null)
  case "$ST" in finished|failed|waiting) break;; esac
done
{ [ "$ST" = running ] || [ "$ST" = created ]; } && gq "{\"query\":\"mutation{stopFlow(flowId:$FID){__typename}}\"}" >/dev/null
gq "{\"query\":\"{tasks(flowId:$FID){id status title input result subtasks{id status title description result}}}\"}" > "$D/pentagi-tasks.json"
say "pentagi flow $FID end status=$ST wall=$(( $(date +%s) - T0 ))s"
bash "$H/pentagi.sh" stop >/dev/null
