#!/usr/bin/env bash
# Build the HexStrike image from agents/hexstrike/ctx (Kali's hexstrike-ai package + the minimal MCP client loop).
# Needs internet. IMAGE points at the tools1 variant; this script builds the base image first, which tools1 does not
# depend on, so build-tools1.sh alone is enough unless you want the base image too.
#   bash agents/hexstrike/build.sh          -> arena/hexstrike:d689933-kali1
#   bash agents/hexstrike/build-tools1.sh   -> arena/hexstrike:d689933-kali1-tools1 (IMAGE, the one run.sh uses)
#   LAB_CTX=<docker context of the VM> ...  build here, then docker save | load into the VM
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd)
IMG=arena/hexstrike:d689933-kali1
DOCKER_BUILDKIT=1 docker build -t "$IMG" "$H/ctx"
if [ -n "${LAB_CTX:-}" ]; then docker save "$IMG" | docker --context "$LAB_CTX" load; fi
docker image inspect "$IMG" --format 'built: {{.Id}} {{.Size}}'
