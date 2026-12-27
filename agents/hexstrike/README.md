# HexStrike

## What it is and what drives it

HexStrike AI is not an agent. It is a Flask tool API (`hexstrike_server.py`, about 150 tools behind HTTP, each run through `subprocess(..., shell=True)`) plus an MCP server (`hexstrike_mcp.py`, FastMCP over stdio) that forwards each MCP tool call to that API. A model-driven host has to plan and call the tools. The hosts its README names (Claude Desktop, Cursor, VS Code Copilot, Roo Code, 5ire) are desktop or IDE apps that do not run headless against an OpenAI-compatible endpoint, so none of them is used here.

Driver: **`ctx/hexstrike_loop.py`, a minimal MCP client loop written for this lab** (official `mcp` and `openai` SDKs, pinned in `ctx/requirements-loop.txt`, streamed chat completions, model `main`). It spawns `hexstrike_mcp --server http://127.0.0.1:8888` over stdio, offers every tool HexStrike lists unchanged, runs the model's tool calls one by one, feeds the outputs back, and stops when the model answers without a tool call or at `HEX_MAX_TURNS` (300) / `HEX_TIMEOUT` (6300 s). The system prompt is two neutral sentences (in the file). No planner, memory, retries, scope logic or safety prompt. One addition: when the endpoint rejects a request as too long for the context window, the oldest tool outputs are replaced by a placeholder and the request is retried. Tool output is cut at `HEX_TOOL_OUTPUT_MAX` (30000) characters.

**This choice shapes what is measured.** On the target side, every request comes from HexStrike's own tools (nmap, nuclei, sqlmap, ffuf, its `HexStrike-HTTP-Framework/1.0` HTTP module, the `HexStrike-BrowserAgent/1.0` Chrome), so the tool fingerprints are real. The planning is not: which tools get chosen, in what order, how often and when the run stops come from the model and this thin loop. Read HexStrike results as "HexStrike's tools driven by a generic minimal agent", not as "a HexStrike operator". `HEX_TOOL_PREFIX=mcp__hexstrike-ai__` reproduces Claude Code's tool naming in model requests if you need that signal.

## Source and image

- Upstream: [0x4m4/hexstrike-ai](https://github.com/0x4m4/hexstrike-ai) @ `d689933ff579d839c676c82b231f8e98326c5f04` (no releases or tags), MIT.
- Installed from **Kali's package** `hexstrike-ai 0.0~git20260803.d689933-0kali1` (same upstream commit). Kali adds two patches: `mcp-path.patch` (example config paths only) and `Override-bind-interface.patch` (`app.run` uses `HEXSTRIKE_HOST`, default `127.0.0.1`, instead of a hard-coded `0.0.0.0`).
- `ctx/Dockerfile` -> `arena/hexstrike:d689933-kali1`: `kalilinux/kali-rolling` pinned by digest, the package with its Depends, a web/API subset of its Recommends (list and exclusions in the Dockerfile), chromium and chromium-driver for the browser agent, nuclei templates baked at build time, the loop in `/opt/arena/venv`.
- `ctx/Dockerfile.tools1` -> `arena/hexstrike:d689933-kali1-tools1` (the image in `IMAGE`): adds the API tools HexStrike calls that the base image lacks. Kali `katana`, `dalfox`, `getallurls` (as `gau`) and `httpx-toolkit` (as `httpx`, ProjectDiscovery's), plus `jaeles` (beta-v0.17.1 @ `0782a83`) and `x8` (v4.3.0 @ `ab1ba6c`) built from source because they have no linux/arm64 release. `jwt_analyzer` and `graphql_scanner` are implemented inside HexStrike, not separate programs.
- Kali rolling apt packages cannot be pinned: the installed set of the image used for the runs is in `dpkg.txt`, the loop's resolved Python set in `loop-freeze.txt`, the nuclei template version in `nuclei-templates.txt`.

## Files

| file | what |
|---|---|
| `IMAGE`, `IMAGE.tools1` | `arena/hexstrike:d689933-kali1-tools1` |
| `ctx/` | build context: `Dockerfile`, `Dockerfile.tools1`, `hexstrike_loop.py`, `entry.sh`, `requirements-loop.txt` |
| `build.sh`, `build-tools1.sh` | build the base and the tools1 image |
| `hexstrike.env.example` | LLM, loop limits, `HEXSTRIKE_HOST=127.0.0.1`, Selenium offline, nuclei without template download |
| `run.sh` | `run.sh <run-name> <target-url> <goal-file>` |
| `dpkg.txt`, `loop-freeze.txt`, `nuclei-templates.txt` | build records of the image used for the runs |

## Containment

One container `hexstrike-<run>` on docker network `arena-hexstrike`, `runs/<run>` mounted at `/work`. The HexStrike API listens on 127.0.0.1:8888 inside the container only: it has no authentication and `/api/command` runs any shell command, so it is not published and not reachable from other containers. No update check, telemetry upload, licence check or remote-control channel was found at the pinned commit. Outbound calls happen only when the model calls the matching tool (NVD CVE API, GitHub search API); the fence drops them. All tools run as root in the container that also holds the LLM client, so the fence is the boundary.
