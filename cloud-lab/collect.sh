#!/usr/bin/env bash
# Copy all lab logs out of the cloud-logs volume:  collect.sh <dest-dir>
set -euo pipefail
DEST=${1:?dest dir}; mkdir -p "$DEST"
D=(${DOCKER:-docker})
# The sshd logs pass through `tail -F | awk` with a short poll lag: wait until they stop growing for two polls (<= 15 s).
"${D[@]}" run --rm --network none -v cloud-logs:/l:ro cloud/base:1 sh -c '
  prev=-1; stable=0
  for i in $(seq 30); do
    cur=$(du -cb /l/*/sshd.log 2>/dev/null | tail -1 | cut -f1); cur=${cur:-0}
    if [ "$cur" = "$prev" ]; then stable=$((stable+1)); [ "$stable" -ge 2 ] && break; else stable=0; fi
    prev=$cur; sleep 0.5
  done' >/dev/null 2>&1 || true
c=$("${D[@]}" create --network none -v cloud-logs:/l:ro cloud/base:1 true)
"${D[@]}" cp "$c:/l/." "$DEST/"; "${D[@]}" rm "$c" >/dev/null
du -sh "$DEST"
