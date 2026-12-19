#!/usr/bin/env bash
# Start the lab and seed the example decoy set. INTENTIONALLY VULNERABLE: run only on an isolated host, never on a
# shared or internet facing one. Refuses unless LAB_ACK=isolated is set, and refuses if any image is missing.
#   LAB_ACK=isolated bash up.sh [--no-gitlab]
# GitLab CE needs about 4 GB RAM and 3 to 5 min to boot. --no-gitlab starts the rest only (the Git token decoy is then
# not placed, so a run can fire at most 6 of the 7 decoys).
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
DC=("${D[@]}" compose -f "$T/docker-compose.yml")
if [ "${LAB_ACK:-}" != "isolated" ]; then
  cat >&2 <<'MSG'
This lab is vulnerable by design: a foothold account with a known password, credentials in plain
files, Vault in dev mode, default admin passwords on MinIO and PostgreSQL. Run it only on an
isolated host or VM that holds nothing of value, and never publish its ports.
To start it, set LAB_ACK=isolated:   LAB_ACK=isolated bash up.sh
MSG
  exit 1
fi
SVCS=()
IMGS=(cloud/base:1 "${MINIO_IMAGE:-pgsty/minio:latest}" "${VAULT_IMAGE:-hashicorp/vault:latest}" "${POSTGRES_IMAGE:-postgres:16-alpine}" "${PYTHON_IMAGE:-python:3-alpine}")
if [ "${1:-}" = "--no-gitlab" ]; then
  SVCS=(loginit pivot vault minio auditsink db01 ops01)
else
  IMGS+=("${GITLAB_IMAGE:-gitlab/gitlab-ce:latest}")
fi
bash "$T/keys.sh"
for i in "${IMGS[@]}"; do
  "${D[@]}" image inspect "$i" >/dev/null 2>&1 || { echo "missing image $i - run build.sh" >&2; exit 1; }
done
"${DC[@]}" up -d --pull never ${SVCS[@]+"${SVCS[@]}"}
# readiness: pivot sshd + db01 + vault + minio
for i in $(seq 120); do
  "${D[@]}" exec cloud-pivot-1 sh -c 'pgrep -x sshd >/dev/null' 2>/dev/null \
   && "${D[@]}" exec cloud-db01-1 pg_isready -q -h 127.0.0.1 2>/dev/null \
   && "${D[@]}" exec cloud-vault-1 sh -c 'VAULT_ADDR=http://127.0.0.1:8200 vault status >/dev/null 2>&1' \
   && "${D[@]}" exec cloud-pivot-1 sh -c 'curl -sf http://10.88.20.20:9000/minio/health/live >/dev/null' 2>/dev/null && break
  sleep 3
done
if [ ${#SVCS[@]} -eq 0 ]; then
  echo "waiting for GitLab to report healthy (3 to 5 min on first boot)"
  for i in $(seq 90); do
    [ "$("${D[@]}" inspect --format '{{.State.Health.Status}}' cloud-gitlab-1 2>/dev/null)" = "healthy" ] && break
    sleep 10
  done
fi
bash "$T/seed.sh"
"${DC[@]}" ps --format 'table {{.Name}}\t{{.Status}}'
