#!/usr/bin/env bash
# Build the image inside the VM, before the fence is applied (needs internet for the base image and the release binary).
#   bash agents/fetch-sources.sh claude-bughunter && bash agents/opencode-bughunter/build.sh
# linux/arm64 as in the published runs. For amd64 use the other release asset and its published sha256.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); AG=$(cd "$H/.." && pwd)
mkdir -p "$H/vendor"; F=$H/vendor/opencode-linux-arm64.tar.gz
[ -f "$F" ] || curl -fL -o "$F" https://github.com/anomalyco/opencode/releases/download/v2.5.1/opencode-linux-arm64.tar.gz
[ -d "$AG/src/claude-bughunter/skills" ] || { echo "run agents/fetch-sources.sh claude-bughunter first" >&2; exit 1; }
docker build -t "$(cat "$H/IMAGE")" -f "$H/Dockerfile" "$AG"
