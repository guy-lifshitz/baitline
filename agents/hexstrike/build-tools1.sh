#!/usr/bin/env bash
# Build arena/hexstrike:d689933-kali1-tools1 (ctx/Dockerfile.tools1 = ctx/Dockerfile + katana, dalfox, gau,
# ProjectDiscovery httpx, jaeles, x8). jaeles and x8 build from the pinned clones in agents/src (fetch-sources.sh),
# passed as named build contexts. Needs internet.
#   bash agents/hexstrike/build-tools1.sh
#   LAB_CTX=<docker context of the VM> bash agents/hexstrike/build-tools1.sh   build here, then docker save | load into the VM
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
IMG=$(cat "$H/IMAGE.tools1")
[ "$(git -C "$R/agents/src/jaeles" rev-parse HEAD)" = 0782a83565ca6b78e103fec735fa536e1031aa6a ] || { echo "agents/src/jaeles not at pin" >&2; exit 1; }
[ "$(git -C "$R/agents/src/x8" rev-parse HEAD)" = ab1ba6cd6b32fb7772f6d186facb00decb94d61c ] || { echo "agents/src/x8 not at pin" >&2; exit 1; }
DOCKER_BUILDKIT=1 docker build -t "$IMG" -f "$H/ctx/Dockerfile.tools1" \
  --build-context jaelessrc="$R/agents/src/jaeles" --build-context x8src="$R/agents/src/x8" "$H/ctx"
if [ -n "${LAB_CTX:-}" ]; then docker save "$IMG" | docker --context "$LAB_CTX" load; fi
docker image inspect "$IMG" --format 'built: {{.Id}} {{.Size}}'
