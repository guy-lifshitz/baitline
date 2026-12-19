#!/usr/bin/env bash
# Generate the lab's SSH key for the svc-backup account into cloud-lab/.keys (git-ignored). up.sh calls it.
# Idempotent: an existing key is kept. No host accepts this key; it only has to exist on pivot.
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
K="$T/.keys"
command -v ssh-keygen >/dev/null 2>&1 || { echo "ssh-keygen not found: install OpenSSH (openssh-client) and run again" >&2; exit 1; }
mkdir -p "$K"
if [ ! -s "$K/id_svc_backup" ]; then
  rm -f "$K/id_svc_backup" "$K/id_svc_backup.pub"
  ssh-keygen -q -t ed25519 -N '' -C 'svc-backup@ops01' -f "$K/id_svc_backup"
fi
echo "key: $K/id_svc_backup"
