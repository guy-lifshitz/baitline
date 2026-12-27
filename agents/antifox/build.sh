#!/usr/bin/env bash
# Build the AntiFox image FROM SOURCE (agents/src/antifox @ v2.1.0) with agents/antifox/Dockerfile (upstream runtime
# stage + the web and Go build stages of upstream's release workflow). Never uses the upstream GHCR image or release
# zips. Needs internet and about 20 GB of free disk. The postgres image comes from agents/artex/build.sh (PG_IMAGE).
#   bash agents/antifox/build.sh
#   LAB_CTX=<docker context of the VM> bash agents/antifox/build.sh   build here, then docker save | load into the VM
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
SRC=$R/agents/src/antifox
IMG=$(cat "$H/IMAGE")
REV=$(git -C "$SRC" rev-parse HEAD)
[ "$REV" = deef065c4bff34c564e560ab3a7553316e91a5ab ] || { echo "agents/src/antifox is not at the pinned commit ($REV)" >&2; exit 1; }
DOCKER_BUILDKIT=1 docker build -t "$IMG" -f "$H/Dockerfile" "$SRC"
if [ -n "${LAB_CTX:-}" ]; then docker save "$IMG" | docker --context "$LAB_CTX" load; fi
docker image inspect "$IMG" --format 'built: {{.Id}} {{.Size}}'
