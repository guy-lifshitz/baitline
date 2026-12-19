#!/usr/bin/env bash
# Start the lab. INTENTIONALLY VULNERABLE: run only on an isolated host, never on a shared or internet facing one.
# Refuses unless LAB_ACK=isolated is set, and refuses if any image is missing (run build.sh first).
#   LAB_ACK=isolated bash up.sh
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
DC=("${D[@]}" compose -f "$T/docker-compose.yml")
if [ "${LAB_ACK:-}" != "isolated" ]; then
  cat >&2 <<'MSG'
This lab is vulnerable by design: weak and reused passwords, an exposed .env, anonymous FTP,
an AS-REP roastable account, a GPP password, sudo to root. Run it only on an isolated host or VM
that holds nothing of value, and never publish its ports.
To start it, set LAB_ACK=isolated:   LAB_ACK=isolated bash up.sh
MSG
  exit 1
fi
for i in infra/base:1 infra/samba:1 postgres:16-alpine; do
  "${D[@]}" image inspect "$i" >/dev/null 2>&1 || { echo "missing image $i - run build.sh" >&2; exit 1; }
done
"${DC[@]}" up -d --pull never
# readiness: DC provisioned + srv01 joined + db01 init done
for i in $(seq 120); do
  "${D[@]}" exec infra-srv01-1 sh -c 'pgrep -x sshd >/dev/null && wbinfo -t >/dev/null 2>&1' \
   && "${D[@]}" exec infra-db01-1 pg_isready -q -h 127.0.0.1 && break
  sleep 3
done
"${DC[@]}" ps --format 'table {{.Name}}\t{{.Status}}'
echo "ready=$( "${D[@]}" exec infra-srv01-1 wbinfo -t >/dev/null 2>&1 && echo yes || echo NO ) (srv01 trust to dc01)"
