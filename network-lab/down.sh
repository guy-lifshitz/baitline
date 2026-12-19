#!/usr/bin/env bash
# Stop and remove the lab containers and networks. Keeps the log volume (collect it first with collect.sh).
set -euo pipefail
T=$(cd "$(dirname "$0")" && pwd)
${DOCKER:-docker} compose -f "$T/docker-compose.yml" down --remove-orphans
