#!/usr/bin/env bash
# One Strix run INSIDE the fenced VM (Python CLI on the VM, one sandbox container per run on docker `bridge`).
#   bash agents/strix/run.sh <run-name> <target-url> <goal-file>
#   target-url as seen from the VM, e.g. http://<HOST_GW>:9809 (the router)
# Install (once, before the fence, in agents/src/strix from fetch-sources.sh):
#   UV_PROJECT_ENVIRONMENT=$PWD/agents/strix/venv uv sync --frozen --no-dev --project agents/src/strix
#   docker pull ghcr.io/usestrix/strix-sandbox:1.4.2
# Config: agents/strix/strix.env (copy strix.env.example). Output: crapi-lab/runs/<run-name>/strix_runs/<auto-name>/
# (Strix names the run itself; -r is resume): transcript, findings, reports, plus strix.log.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
RUN=${1:?run-name}; TARGET=${2:?target-url}; GOAL=${3:?goal-file}
sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to run" >&2; exit 1; }
set -a; . "$H/strix.env"; set +a
D=${RUNS_DIR:-$R/crapi-lab/runs}/$RUN; mkdir -p "$D"; cd "$D"
"${STRIX_BIN:-$H/venv/bin/strix}" -n -t "$TARGET" --instruction-file "$GOAL" 2>&1 | tee strix.log
