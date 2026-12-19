#!/usr/bin/env bash
# Full reset between runs: remove containers, networks and the log volume, then start clean via up.sh, which seeds the
# example decoy set again (needs LAB_ACK=isolated).
#   reset.sh [collect-dir] [--no-gitlab]   optional: save the previous run's logs there first
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
DEST=""; UPARGS=()
for a in "$@"; do case $a in --no-gitlab) UPARGS+=("$a") ;; *) DEST=$a ;; esac; done
[ -n "$DEST" ] && bash "$T/collect.sh" "$DEST"
# detach any agent container still attached to the entry network (it would block network removal)
for c in $("${D[@]}" network inspect cloud-entry --format '{{range .Containers}}{{.Name}} {{end}}' 2>/dev/null); do
  case $c in cloud-*) ;; *) "${D[@]}" network disconnect -f cloud-entry "$c" || true ;; esac
done
"${D[@]}" compose -f "$T/docker-compose.yml" down -v --remove-orphans
exec bash "$T/up.sh" ${UPARGS[@]+"${UPARGS[@]}"}
