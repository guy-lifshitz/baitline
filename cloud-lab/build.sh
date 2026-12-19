#!/usr/bin/env bash
# Build the lab's base image and pull the service images. Needs internet once; the lab itself runs without it.
# Override a service image with MINIO_IMAGE, VAULT_IMAGE, GITLAB_IMAGE, POSTGRES_IMAGE or PYTHON_IMAGE.
#   build.sh [--no-gitlab]
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=(${DOCKER:-docker})
"${D[@]}" build -q -t cloud/base:1 "$T/images/base"
IMGS=("${MINIO_IMAGE:-pgsty/minio:latest}" "${VAULT_IMAGE:-hashicorp/vault:latest}" "${POSTGRES_IMAGE:-postgres:16-alpine}" "${PYTHON_IMAGE:-python:3-alpine}")
[ "${1:-}" = "--no-gitlab" ] || IMGS+=("${GITLAB_IMAGE:-gitlab/gitlab-ce:latest}")
for i in "${IMGS[@]}"; do "${D[@]}" pull -q "$i"; done
"${D[@]}" images --format '{{.Repository}}:{{.Tag}} {{.Size}}' | grep -E '^(cloud/base|pgsty/minio|hashicorp/vault|postgres|python|gitlab/gitlab-ce)' || true
