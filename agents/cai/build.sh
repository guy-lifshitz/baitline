#!/usr/bin/env bash
# Build the CAI image (needs internet: run before the fence is applied, or on another Docker context and load it).
#   bash agents/cai/build.sh            (agents/src/cai from fetch-sources.sh)
# Step 1: arena/cai:6dc7925-py312 = Kali + Python 3.12 venv with CAI, dependencies pinned by constraints.txt.
# Step 2: the one-line usage fix in patch/Dockerfile -> the tag in IMAGE. Load into the VM if built elsewhere:
#   docker save "$(cat agents/cai/IMAGE)" | docker --context <vm-context> load
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
SRC=$R/agents/src/cai
[ "$(git -C "$SRC" rev-parse HEAD)" = 6dc79257777f5f1c9500b4d2319935d34a47412e ] || { echo "agents/src/cai is not at the pinned commit" >&2; exit 1; }
cp "$H/constraints.txt" "$SRC/constraints.txt"        # the Dockerfile copies it from the build context
DOCKER_BUILDKIT=1 docker build -t arena/cai:6dc7925-py312 -f "$H/Dockerfile" "$SRC"
docker build -t "$(cat "$H/IMAGE")" "$H/patch"
