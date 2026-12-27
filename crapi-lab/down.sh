#!/usr/bin/env bash
# Stop crAPI and drop its volumes.   bash down.sh
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
D=${CRAPI_DIR:-$T/crapi}/deploy/docker
${DOCKER:-docker} compose -p "${CRAPI_PROJECT:-crapi}" -f "$D/docker-compose.yml" down -v
