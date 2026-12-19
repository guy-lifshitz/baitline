#!/usr/bin/env bash
# Build the two lab images and pull the PostgreSQL image. Needs internet once; the lab itself runs without it.
#   build.sh [base] [samba]   (default: both)
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
WHAT=("${@:-base samba}"); WHAT=(${WHAT[*]})
for w in "${WHAT[@]}"; do "${D[@]}" build -q -t "infra/$w:1" "$T/images/$w"; done
"${D[@]}" pull -q postgres:16-alpine
"${D[@]}" images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | grep -E '^(infra/|postgres:16-alpine)'
