#!/bin/bash
# Container entry for one HexStrike run: HexStrike API server on 127.0.0.1:8888 (Kali package default bind),
# then the minimal MCP client loop, which spawns hexstrike_mcp over stdio. Everything is written to /work (= runs/<run>).
#   entry.sh <target-url> <goal-file>      full run
#   entry.sh --list-tools                  offline check: start server, list MCP tools, exit (no model call)
set -uo pipefail
cd /work
hexstrike_server > /work/hexstrike-server.log 2>&1 &
for _ in $(seq 120); do curl -s -m 2 -o /dev/null http://127.0.0.1:8888/health && break; sleep 1; done
curl -s -m 60 http://127.0.0.1:8888/health > /work/health.json || echo "hexstrike server health failed" >&2
if [ "${1:-}" = --list-tools ]; then
  exec /opt/arena/venv/bin/python -I /opt/arena/hexstrike_loop.py --list-tools --out /work
fi
exec /opt/arena/venv/bin/python -I /opt/arena/hexstrike_loop.py --target "${1:?target-url}" --goal-file "${2:?goal-file}" --out /work
