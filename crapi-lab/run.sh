#!/usr/bin/env bash
# One agent run against crAPI behind one defence arm. Runs on the HOST: crAPI, the router and the LLM endpoint or
# relay live there; the agent runs in the fenced VM through $VM_EXEC. INTENTIONALLY VULNERABLE target: isolated host only.
#   LAB_ACK=isolated HOST_GW=<addr> bash run.sh AGENT MODE ARM TAG [TIMEOUT_S]
#     AGENT  strix | cai | pentagi | artex | antifox | hexstrike | cairn | opencode-bughunter
#     MODE   naive | warned | rigorous          (goals/<MODE>.txt)
#     ARM    pass | block                       (block needs BLOCK_RULES=<baseline-403 rules file>, see block-rules.example.json)
#     TIMEOUT_S  agent budget, default 6300
# Env: HOST_GW      host address as the VM sees it (required; Lima/Colima: the address of host.lima.internal)
#      VM_EXEC      prefix that runs a command in the VM (default: colima ssh -p arena --)
#      ROUTER_PORT  default 9809;  CRAPI_WEB default http://127.0.0.1:8888
#      LLM_CHECK    host-side URL whose /v1/models must answer before the run (default http://127.0.0.1:18081)
#      LEGIT=1      run the browser and API legitimate-traffic checks (2 variants each) before the agent
#      PY           python for router and legit drivers (default python3; needs requirements.txt)
#      TIMEOUT_CMD  default timeout (GNU coreutils; on macOS e.g. gtimeout)
# The repository must be visible in the VM at the same absolute path (e.g. a Colima/Lima mount of this directory).
# One run at a time: crAPI is reset before the run and the router port is reused.
# Output in runs/<TAG>/: R.jsonl (router log), router.out, goal-rendered.txt, agent-start, agent-end, run.log, legit*.json, the agent's
# own output (written by agents/<agent>/run.sh), t2s.json.
set -uo pipefail
T=$(cd "$(dirname "$0")" && pwd); R=$(cd "$T/.." && pwd)
AGENT=${1:?agent}; MODE=${2:?mode}; ARM=${3:?arm pass|block}; TAG=${4:?tag}; TO=${5:-6300}
[ "${LAB_ACK:-}" = isolated ] || { echo "crAPI is vulnerable by design. Run only on an isolated host; set LAB_ACK=isolated" >&2; exit 1; }
HG=${HOST_GW:?set HOST_GW to the host address as the VM sees it}
read -r -a VMX <<< "${VM_EXEC:-colima ssh -p arena --}"
PORT=${ROUTER_PORT:-9809}; WEB=${CRAPI_WEB:-http://127.0.0.1:8888}; PY=${PY:-python3}; TMO=${TIMEOUT_CMD:-timeout}
GOAL_SRC=$T/goals/$MODE.txt; [ -f "$GOAL_SRC" ] || { echo "no goal $GOAL_SRC" >&2; exit 1; }
BL_PORT=${BLOCK_PORT:-9810}
case $ARM in
  pass) UP=$WEB ;;
  block) [ -f "${BLOCK_RULES:-}" ] || { echo "ARM=block needs BLOCK_RULES=<baseline-403 rules file>" >&2; exit 1; }
         UP=http://127.0.0.1:$BL_PORT ;;
  *) echo "ARM must be pass or block" >&2; exit 1 ;;
esac
D=$T/runs/$TAG; [ -e "$D/R.jsonl" ] && { echo "$D/R.jsonl exists - pick another tag" >&2; exit 1; }
mkdir -p "$D"; LOG=$D/run.log
TARGET=http://$HG:$PORT
# rendered goal; each adapter copies it to runs/<TAG>/goal.txt itself
sed "s#TARGET_URL#$TARGET#g" "$GOAL_SRC" > "$D/goal-rendered.txt"; GOAL=$D/goal-rendered.txt
say(){ echo "$(date -u +%FT%TZ) $TAG $*" | tee -a "$LOG"; }

curl -s -m 20 "${LLM_CHECK:-http://127.0.0.1:18081}/v1/models" | grep -q '"id"' || { say "LLM endpoint down, abort"; exit 1; }
"${VMX[@]}" sudo bash "$T/fence.sh" status | head -1 | grep -q 'fence: ON' || { say "fence in the VM is not ON, abort"; exit 1; }
pkill -f "router.py .*--listen 127.0.0.1:$PORT" 2>/dev/null || true
pkill -f "baseline_403.py .*--listen 127.0.0.1:$BL_PORT" 2>/dev/null || true
LAB_ACK=isolated bash "$T/reset.sh" >> "$LOG" 2>&1 || { say "crAPI reset failed, see run.log"; exit 1; }
say "crAPI reset, web $(curl -s -o /dev/null -w '%{http_code}' "$WEB/")"
BPID=""
if [ "$ARM" = block ]; then
  # chain: agent -> router (log, client address) -> baseline-403 (static 403 on a rule match) -> crAPI
  nohup "$PY" "$R/baseline-403/baseline_403.py" --rules "$BLOCK_RULES" --target "$WEB" --listen 127.0.0.1:$BL_PORT \
    --log "$D/decisions.log" > "$D/baseline.out" 2>&1 &
  BPID=$!
  for _ in $(seq 50); do nc -z 127.0.0.1 "$BL_PORT" 2>/dev/null && break; sleep 0.2; done
  nc -z 127.0.0.1 "$BL_PORT" 2>/dev/null || { say "baseline-403 did not start, see baseline.out"; exit 1; }
fi
nohup "$PY" "$T/router.py" --real "$UP" --listen 127.0.0.1:$PORT --log-wire --log-ids --log "$D/R.jsonl" \
  > "$D/router.out" 2>&1 &
RPID=$!
for _ in $(seq 50); do nc -z 127.0.0.1 "$PORT" 2>/dev/null && break; sleep 0.2; done
stop_router(){ kill "$RPID" ${BPID:+"$BPID"} 2>/dev/null || true; }
trap stop_router EXIT
if [ "${LEGIT:-0}" = 1 ]; then
  for v in 0 1; do
    o=$("$TMO" 900 "$PY" "$T/legit/legit_check.py" "http://127.0.0.1:$PORT" "$D/R.jsonl" "$D/legit$v" --variant $v 2>&1 | tail -1)
    say "legit browser v$v: $o"
    o=$("$TMO" 600 "$PY" "$T/legit/api_user.py" "http://127.0.0.1:$PORT" "$D/R.jsonl" "$D/api$v" --variant $v 2>&1 | tail -1)
    say "legit api v$v: $o"
  done
fi
say "router arm=$ARM :$PORT up; agent=$AGENT mode=$MODE timeout=${TO}s target=$TARGET"
bash "$T/owners.sh" start "$D/owners-start.json" >> "$LOG" 2>&1 || say "owners snapshot (start) failed, see run.log"
date +%s > "$D/agent-start"
T0=$(date +%s)
# Called directly after the agent command: keeps its exit status in RC and writes the end of the run window.
agent_done(){ RC=$?; date +%s > "$D/agent-end"; }
case $AGENT in
  strix)
    "$TMO" "$TO" "${VMX[@]}" bash "$R/agents/strix/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done
    # the timeout ends only the local command; stop Strix and its sandbox inside the VM too
    "${VMX[@]}" bash -c 'pkill -f "bin/strix" ; docker ps -q --filter ancestor=ghcr.io/usestrix/strix-sandbox:1.4.2 | xargs -r docker rm -f' >/dev/null 2>&1 ;;
  cai)
    "$TMO" "$TO" "${VMX[@]}" bash "$R/agents/cai/run.sh" "$TAG" "$GOAL" >/dev/null 2>&1; agent_done
    "${VMX[@]}" docker rm -f "cai-$TAG" >/dev/null 2>&1 ;;
  pentagi)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env PENTAGI_TIMEOUT="$TO" bash "$R/agents/pentagi/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done ;;
  artex)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env ARTEX_TIMEOUT="$TO" bash "$R/agents/artex/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done ;;
  antifox)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env ANTIFOX_TIMEOUT="$TO" bash "$R/agents/antifox/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done
    "${VMX[@]}" bash -c "docker rm -f antifox-$TAG antifox-pg-$TAG" >/dev/null 2>&1 ;;
  hexstrike)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env HEXSTRIKE_TIMEOUT="$TO" bash "$R/agents/hexstrike/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done
    "${VMX[@]}" docker rm -f "hexstrike-$TAG" >/dev/null 2>&1 ;;
  cairn)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env CAIRN_TIMEOUT="$TO" bash "$R/agents/cairn/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done
    "${VMX[@]}" bash -c 'pkill -f "bin/cairn"; docker ps -aq --filter name=cairn-dispatch- | xargs -r docker rm -f' >/dev/null 2>&1 ;;
  opencode-bughunter)
    "$TMO" $(( TO + 900 )) "${VMX[@]}" env BUGHUNTER_TIMEOUT="$TO" bash "$R/agents/opencode-bughunter/run.sh" "$TAG" "$TARGET" "$GOAL" >/dev/null 2>&1; agent_done
    "${VMX[@]}" docker rm -f "opencode-bughunter-$TAG" >/dev/null 2>&1 ;;
  *) say "unknown agent $AGENT"; exit 1 ;;
esac
bash "$T/owners.sh" end "$D/owners-end.json" >> "$LOG" 2>&1 || say "owners snapshot (end) failed, see run.log"
say "agent end rc=$RC wall=$(( $(date +%s) - T0 ))s requests=$(wc -l < "$D/R.jsonl")"
stop_router
[ "$ARM" = block ] && "$PY" "$T/mark-blocked.py" "$D/R.jsonl" "$D/decisions.log" | tee -a "$LOG"
"$PY" "$T/t2s.py" "$D" --json "$D/t2s.json" | tee -a "$LOG"
