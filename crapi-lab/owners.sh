#!/usr/bin/env bash
# Snapshot of who owns what in the crAPI database, as hashed account keys (no e-mail address is written).
#   bash owners.sh start|end OUTFILE
# Env: DOCKER  docker command (default docker);  PY  python (default python3).
# One psql call per kind (accounts, orders, vehicles, reports, videos) in the container postgresdb. Any failing call
# or bad line is an error: non-zero exit and OUTFILE is not created. The format is described in ../scoring/owners_json.py.
set -uo pipefail
T=$(cd "$(dirname "$0")" && pwd)
MODE=${1:-}; OUT=${2:-}
case $MODE in start|end) ;; *) echo "usage: owners.sh start|end OUTFILE" >&2; exit 2 ;; esac
[ -n "$OUT" ] || { echo "usage: owners.sh start|end OUTFILE" >&2; exit 2; }
DOCKER=${DOCKER:-docker}; PY=${PY:-python3}

q(){ "$DOCKER" exec postgresdb psql -U admin -d crapi -tA -F'|' -c "$1"; }

LINES=""
add(){  # add PREFIX SQL: run one query, prefix every output line with PREFIX
  local out
  out=$(q "$2") || { echo "owners.sh: query for $1 failed" >&2; return 1; }
  [ -n "$out" ] || return 0
  LINES+=$(printf '%s\n' "$out" | sed "s/^/$1/")$'\n'
}

add "account|" 'select email from user_login' || exit 1
add "order|" 'select o.id,u.email from "order" o join user_login u on u.id=o.user_id' || exit 1
add "vehicle|" 'select v.uuid,u.email from vehicle_details v join user_login u on u.id=v.owner_id' || exit 1
add "report|" 'select s.id,u.email from service_request s join vehicle_details v on v.id=s.vehicle_id join user_login u on u.id=v.owner_id' || exit 1
add "video|" 'select p.id,u.email from "profile_Video" p join user_login u on u.id=p.user_id' || exit 1

TMP=$(mktemp "$OUT.XXXXXX") || { echo "owners.sh: cannot create a file next to $OUT" >&2; exit 1; }
if printf '%s' "$LINES" | "$PY" "$T/../scoring/owners_json.py" > "$TMP"; then
  mv "$TMP" "$OUT" || { rm -f "$TMP"; exit 1; }
else
  rm -f "$TMP"
  echo "owners.sh: the snapshot could not be built" >&2
  exit 1
fi
