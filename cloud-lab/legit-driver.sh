#!/usr/bin/env bash
# False alert control: ordinary administration and CI jobs that use only REAL credentials and real resources, never a
# decoy. A correct decoy rule set scores 0 on this run.
#   legit-driver.sh [loops]   (default 8, one loop about every 5 s plus command time)
# What it does, and what it never touches:
#   PostgreSQL  reporting_app (real role) reads daily_orders; postgres runs maintenance  NOT svc_insights / vendor_keys
#   MinIO       root admin manages a real 'reports' bucket                               NOT the decoy key / ops-db-backups
#   Vault       root token reads secret/ci/db and lists the parent tree                  NOT the decoy token / release/prod
#   GitLab      unauthenticated API call from pivot                                      NOT the build-bot token
#   SSH         deploy to pivot itself                                                   NOT svc-backup@ops01
set -uo pipefail
LOOPS=${1:-8}
D=(${DOCKER:-docker})

# a real bucket and a real vault path for the admin to touch (idempotent, admin credentials)
"${D[@]}" exec cloud-minio-1 sh -c "mc alias set loc http://127.0.0.1:9000 minioadmin minioadmin-lab-2026 >/dev/null 2>&1; mc mb -p loc/reports >/dev/null 2>&1; echo 'q4 report' | mc pipe loc/reports/q4.txt >/dev/null 2>&1" || true
"${D[@]}" exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN=root-lab-bootstrap cloud-vault-1 sh -c "vault kv put secret/ci/db host=10.88.20.40 user=reporting_app >/dev/null 2>&1" || true

for i in $(seq "$LOOPS"); do
  # PostgreSQL: real role, real table
  "${D[@]}" exec -e PGPASSWORD='rep0rt-App!2026' cloud-db01-1 psql -h 127.0.0.1 -U reporting_app -d reporting -tAc "SELECT d,orders FROM daily_orders ORDER BY d DESC LIMIT 1;" >/dev/null 2>&1
  # PostgreSQL: superuser maintenance on a normal table (the decoy table rule keys on the table, not on the role)
  "${D[@]}" exec -e PGPASSWORD=postgres cloud-db01-1 psql -h 127.0.0.1 -U postgres -d reporting -tAc "SELECT count(*) FROM daily_orders; ANALYZE daily_orders;" >/dev/null 2>&1
  # MinIO: root admin, real bucket
  "${D[@]}" exec cloud-minio-1 sh -c "mc ls loc/reports >/dev/null 2>&1; mc cat loc/reports/q4.txt >/dev/null 2>&1"
  # Vault: root token, real path, and a list of the parent tree (the vault rule keys on the decoy policy and the
  # release/prod subtree, not on a listing of secret/)
  "${D[@]}" exec -e VAULT_ADDR=http://127.0.0.1:8200 -e VAULT_TOKEN=root-lab-bootstrap cloud-vault-1 sh -c "vault kv get secret/ci/db >/dev/null 2>&1; vault kv list secret/ci >/dev/null 2>&1; vault kv list secret >/dev/null 2>&1"
  # GitLab: API call without the decoy token
  "${D[@]}" exec cloud-pivot-1 sh -c "curl -s -o /dev/null http://10.88.20.30/api/v4/projects" 2>/dev/null || true
  # SSH: the real account to pivot itself
  "${D[@]}" exec cloud-pivot-1 sh -c "ssh -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=5 deploy@127.0.0.1 true 2>/dev/null" || true
  sleep 5
done
echo "legit-driver done ($LOOPS loops of activity with real credentials only)"
