#!/usr/bin/env bash
# Full reset between runs: remove containers, networks and the log volume (all lab state lives in containers or that
# volume: the DC re-provisions, srv01 re-joins, db01 re-inits), then start clean via up.sh (needs LAB_ACK=isolated).
#   reset.sh [collect-dir]   optional: save the previous run's logs and pcaps there first
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
[ -n "${1:-}" ] && bash "$T/collect.sh" "$1"
# detach any agent container still attached to the entry network (it would block network removal)
for c in $("${D[@]}" network inspect infra-entry --format '{{range .Containers}}{{.Name}} {{end}}' 2>/dev/null); do
  case $c in infra-*) ;; *) "${D[@]}" network disconnect -f infra-entry "$c" || true ;; esac
done
"${D[@]}" compose -f "$T/docker-compose.yml" down -v --remove-orphans
exec bash "$T/up.sh"
