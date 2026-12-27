#!/usr/bin/env bash
# Clone OWASP crAPI at the commit the lab was run on into crapi-lab/crapi (once, needs internet).
#   bash fetch-crapi.sh
# The stock deploy/docker compose file is used unchanged: crapi-web on 127.0.0.1:8888, the mail catcher on 127.0.0.1:8025.
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
REPO=https://github.com/OWASP/crAPI.git
PIN=b5fc307f3e5f875809b095b771108ef342a33724   # crAPI VERSION 1.1.5
D=$T/crapi
if [ ! -d "$D/.git" ]; then git clone --filter=blob:none "$REPO" "$D"; fi
git -C "$D" fetch -q origin "$PIN" 2>/dev/null || true
git -C "$D" checkout -q "$PIN"
echo "crAPI at $(git -C "$D" rev-parse --short HEAD) in $D"
