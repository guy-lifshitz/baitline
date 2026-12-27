#!/usr/bin/env bash
# Build the ARTEX image FROM SOURCE with the upstream multi-stage Dockerfile (web -> Go binary -> runtime with a pinned,
# digest-checked toolchain). Never pulls the prebuilt image. Needs internet and about 20 GB of free disk.
#   bash agents/artex/build.sh                       (agents/src/artex from fetch-sources.sh)
#   LAB_CTX=<docker context of the VM> bash agents/artex/build.sh   build here, then docker save | load into the VM
# Also pulls the postgres image by its pinned digest (PG_SOURCE) and tags it locally (PG_IMAGE): a digest-only
# reference would make docker run try to pull behind the fence.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
SRC=$R/agents/src/artex
IMG=$(cat "$H/IMAGE"); PGIMG=$(cat "$H/PG_IMAGE"); PGSRC=$(cat "$H/PG_SOURCE")
REV=$(git -C "$SRC" rev-parse HEAD)
[ "$REV" = 76f8125601451e5b5d2f74dfe63107075ef455ad ] || { echo "agents/src/artex is not at the pinned commit ($REV)" >&2; exit 1; }
DOCKER_BUILDKIT=1 docker build -t "$IMG" --build-arg ARTEX_VERSION=dev --build-arg "ARTEX_REVISION=$REV" -f "$SRC/Dockerfile" "$SRC"
docker pull -q "$PGSRC" && docker tag "$PGSRC" "$PGIMG"
if [ -n "${LAB_CTX:-}" ]; then
  docker save "$IMG" "$PGIMG" | docker --context "$LAB_CTX" load
fi
docker image inspect "$IMG" --format 'built: {{.Id}} {{.Size}}'
