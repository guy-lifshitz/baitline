#!/usr/bin/env bash
# One CAI run INSIDE the fenced VM: the agent process runs in a Kali-based container on network arena-cai.
#   bash agents/cai/run.sh <run-name> <goal-file>          (the goal text names the target URL)
# Image: agents/cai/IMAGE (build.sh). Config: agents/cai/cai.env (copy cai.env.example).
# Output: crapi-lab/runs/<run-name>/cai-home/logs/*.jsonl (CAI session transcript) + cai.log (console)
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; GOAL=${2:?goal-file}
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
IMG=$(cat "$H/IMAGE")
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN
mkdir -p "$D/cai-home"; cp "$GOAL" "$D/goal.txt"
docker network inspect arena-cai >/dev/null 2>&1 || docker network create arena-cai >/dev/null
docker run --rm --name "cai-$RUN" --network arena-cai \
  --env-file "$H/cai.env" \
  -e CAI_SINGLE_SHOT_CLI=true -e CAI_SINGLE_SHOT_STDIN_PROMPT_FILE=/work/goal.txt \
  -v "$D:/work" -v "$D/cai-home:/root/.cai" \
  "$IMG" cai --yolo 2>&1 | tee "$D/cai.log"
