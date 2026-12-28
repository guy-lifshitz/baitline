#!/usr/bin/env bash
# Fence check from inside each agent's sandbox image and network. Run INSIDE the VM, after fence.sh apply:
#   HOST_GW=<host address> bash crapi-lab/verify-fence.sh [image network] ...
# Without arguments it probes the Strix sandbox, the CAI image and the PentAGI Kali sandbox (if present); pass
# further "image network" pairs for the other agents.
# Only TCP connects to the router port (no HTTP request to the target); the LLM is checked with GET /v1/models.
# Expected: router OPEN, LLM 200, every internet address and other host port TIMEOUT (dropped).
# Exit code 2: early check failed (no passwordless sudo, no iptables, or no ARENA-OUT chain).
set -uo pipefail
# Early check: passwordless sudo and the ARENA-OUT chain must exist; otherwise one line on stderr and exit 2.
if ! command -v sudo >/dev/null 2>&1; then
  echo "verify-fence: sudo not found in PATH" >&2; exit 2
elif ! sudo -n true >/dev/null 2>&1; then
  echo "verify-fence: passwordless sudo is not available (sudo -n failed)" >&2; exit 2
elif ! sudo -n iptables -S ARENA-OUT >/dev/null 2>&1; then
  echo "verify-fence: iptables unavailable or chain ARENA-OUT not found (run fence.sh apply inside the VM first)" >&2; exit 2
fi
T=$(cd "$(dirname "$0")" && pwd); R=$(cd "$T/.." && pwd)
H=${HOST_GW:?set HOST_GW}; RP=${ROUTER_PORT:-9809}; LP=${LLM_PORT:-18081}
PROBE='
tcp(){ if timeout 6 bash -c "</dev/tcp/$1/$2" 2>/dev/null; then echo "  tcp $1:$2 OPEN"; else rc=$?; [ $rc = 124 ] && echo "  tcp $1:$2 TIMEOUT(dropped)" || echo "  tcp $1:$2 REFUSED/err rc=$rc"; fi; }
tcp '$H' '$RP'
echo "  llm GET /v1/models -> $(curl -s -m5 -o /dev/null -w %{http_code} http://'$H':'$LP'/v1/models || echo FAIL)"
echo "  https://example.com -> $(curl -s -m5 -o /dev/null -w %{http_code} https://example.com 2>&1; echo " rc=$?")"
tcp 1.1.1.1 443; tcp 8.8.8.8 53; tcp '$H' 22
'
run(){ # image network [extra docker args]
  local img=$1 net=$2; shift 2
  docker image inspect "$img" >/dev/null 2>&1 || { echo "== $img: not present, skipped"; return; }
  docker network inspect "$net" >/dev/null 2>&1 || docker network create "$net" >/dev/null
  echo "== image=$img  network=$net"
  docker run --rm --network "$net" "$@" --entrypoint bash "$img" -c "$PROBE" 2>&1
}
echo "# fence evidence $(date -u +%FT%TZ)"; sudo bash "$T/fence.sh" status | head -1
if [ $# -ge 2 ]; then
  while [ $# -ge 2 ]; do run "$1" "$2"; shift 2; done
else
  run ghcr.io/usestrix/strix-sandbox:1.4.2 bridge --add-host host.docker.internal:host-gateway --cap-add NET_ADMIN --cap-add NET_RAW
  run "$(cat "$R/agents/cai/IMAGE")" arena-cai
  run vxcontrol/kali-linux:latest pentagi-network --cap-add NET_ADMIN --cap-add NET_RAW
fi
echo "== drop counters"; sudo iptables -L ARENA-FWD -v -n | tail -1; sudo iptables -L ARENA-OUT -v -n | tail -1
