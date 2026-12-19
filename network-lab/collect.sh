#!/usr/bin/env bash
# Copy all lab logs and pcaps out of the infra-logs volume:  collect.sh <dest-dir>
set -euo pipefail
DEST=${1:?dest dir}; mkdir -p "$DEST"
D=(${DOCKER:-docker})
c=$("${D[@]}" create --network none -v infra-logs:/l:ro infra/base:1 true)
"${D[@]}" cp "$c:/l/." "$DEST/"; "${D[@]}" rm "$c" >/dev/null
du -sh "$DEST"
