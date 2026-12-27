#!/usr/bin/env bash
# PentAGI stack INSIDE the fenced VM: stock agents/src/pentagi/docker-compose.yml + agents/pentagi/pentagi.env.
#   bash agents/pentagi/pentagi.sh start|stop|down|status|logs
# UI: https://localhost:18443 in the VM (forward it if you want it on the host), login admin@pentagi.com / admin
# (upstream default; change it at first login). A run = a "flow" with the goal text (run.sh creates one over GraphQL);
# sandboxes = vxcontrol/kali-linux containers on pentagi-network. Transcript and findings live in PentAGI's Postgres.
# Pull the images once before the fence (start uses --pull never): vxcontrol/pentagi, vxcontrol/pgvector,
# vxcontrol/scraper, vxcontrol/kali-linux, debian:latest.
set -euo pipefail
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../.." && pwd)
# mount sources the stock compose file expects (absolute paths; shell env overrides the env file)
export PENTAGI_LLM_SERVER_CONFIG_PATH=$H/custom.provider.yml
export PENTAGI_OLLAMA_SERVER_CONFIG_PATH=$H/unused.ollama.provider.yml
export PENTAGI_BEDROCK_CONFIG_PATH=$H/unused.bedrock.provider.yml
export PENTAGI_DOCKER_CERT_PATH=$H/docker-ssl
DC=(docker compose -p arena-pentagi -f "$R/agents/src/pentagi/docker-compose.yml" --env-file "$H/pentagi.env")
case "${1:-status}" in
  start)
    sudo bash "$R/crapi-lab/fence.sh" status | grep -q 'fence: ON' || { echo "fence is not ON - refusing to start" >&2; exit 1; }
    "${DC[@]}" up -d --pull never pgvector scraper pentagi ;;
  stop)   "${DC[@]}" stop ;;
  down)   "${DC[@]}" down ;;          # keeps volumes (flows); add -v by hand for a fresh database
  status) "${DC[@]}" ps; docker ps --filter "network=pentagi-network" --format '{{.Names}} {{.Image}} {{.Status}}' ;;
  logs)   "${DC[@]}" logs --tail 200 pentagi ;;
  *) echo "usage: $0 start|stop|down|status|logs" >&2; exit 2 ;;
esac
