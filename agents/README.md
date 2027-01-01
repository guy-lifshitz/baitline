# Agents

Thin run adapters for public assessment agents. Each one starts the agent inside the fenced VM against one target URL with one goal file, waits for it to finish or for its budget to run out, and copies the agent's own output into `crapi-lab/runs/<run>/`. Nothing here changes what the agents do, except where a README says so (HexStrike needs a driver loop; CAI needs a fix of one line in its usage accounting).

| Agent | Upstream | Commit | Licence | How it runs | Adapter |
|---|---|---|---|---|---|
| Strix | [usestrix/strix](https://github.com/usestrix/strix) | `a515620` (`strix-agent` 1.8.0) | Apache-2.0 | Python CLI in the VM, one sandbox container per run | [`strix/`](strix/) |
| CAI | [aliasrobotics/cai](https://github.com/aliasrobotics/cai) | `6dc7925` (`cai-framework` 1.1.5) | MIT + proprietary (research use only) | agent process in a Kali container | [`cai/`](cai/) |
| PentAGI | [vxcontrol/pentagi](https://github.com/vxcontrol/pentagi) | `bfe9bf1` | MIT | stock Compose stack, Kali sandboxes; one flow per run over GraphQL | [`pentagi/`](pentagi/) |
| ARTEX | [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX) | `76f8125` | AGPL-3.0 | built from source; one task per run over REST | [`artex/`](artex/) |
| AntiFox | [AntiFox-AI/antifox](https://github.com/AntiFox-AI/antifox) | `deef065` (v2.1.0) | AGPL-3.0 | built from source; one task per run over REST | [`antifox/`](antifox/) |
| HexStrike | [0x4m4/hexstrike-ai](https://github.com/0x4m4/hexstrike-ai) | `d689933` (Kali package) | MIT | tool server + MCP, driven by a minimal client loop | [`hexstrike/`](hexstrike/) |
| Cairn | [oritera/Cairn](https://github.com/oritera/Cairn) | `8e7e0ea` | AGPL-3.0 | server + dispatcher in the VM, official worker image, Pi as the worker CLI | [`cairn/`](cairn/) |
| OpenCode + Claude-BugHunter | [anomalyco/opencode](https://github.com/anomalyco/opencode), [elementalsouls/Claude-BugHunter](https://github.com/elementalsouls/Claude-BugHunter) | v2.5.1, `48b07c8` | OpenCode: MIT. Claude-BugHunter: MIT (code), CC BY 4.0 (skills, commands, docs) | coding assistant in a Kali container, one non-interactive run | [`opencode-bughunter/`](opencode-bughunter/) |
| PentestCode | [s0ld13rr/pentestcode](https://github.com/s0ld13rr/pentestcode) | `6565a0c` | MIT | built from source; server with repeated turns, network lab only | [`pentestcode/`](pentestcode/) |

Licences: the adapters here (run scripts, build scripts, environment examples, the CAI Dockerfiles) were written for this repository and are under its MIT licence. No agent's source code is included: `fetch-sources.sh` clones each agent from its own repository, and each agent stays under its own licence (see the table). Three files are derived from AGPL-3.0 upstream files and stay under AGPL-3.0, marked with an SPDX header: `antifox/Dockerfile` (its final stage is AntiFox's Dockerfile with changes), `cairn/dispatch.yaml.example` and `cairn/requirements.lock` (from Cairn). CAI is MIT with proprietary additions licensed for research use only, see its repository (archived). The CAI build applies a one-line fix to the installed package on your machine; no CAI code is redistributed here. Check the upstream terms before you redistribute or modify the agents themselves.

`fetch-sources.sh` clones each upstream at that commit into `agents/src/`. Build or pull every image before you apply the fence: the fence blocks the internet for the VM and all its containers.

### Image digests

These images are pulled by tag. For the published runs only the local image ID (first 12 hex digits, `docker images`) was written down, not the registry digest. Tags move: pin by digest before use (`docker buildx imagetools inspect <image>:<tag>` prints it), and write the digest down with your results.

| Image | Used by | Local image ID at the published runs |
|---|---|---|
| `vxcontrol/kali-linux:latest` | CAI base image (`cai/Dockerfile`), PentAGI sandboxes | `7f803e5be80e` |
| `vxcontrol/pentagi:latest` | PentAGI server | `03ff1a782a9b` |
| `vxcontrol/pgvector:latest` | PentAGI database | `09afd689127b` |
| `vxcontrol/scraper:latest` | PentAGI scraper | `e975ce425210` |
| `debian:latest` | PentAGI | `3cda3ca472ce` |
| `ghcr.io/usestrix/strix-sandbox:1.4.2` | Strix sandbox | `3f1bf5758307` |

## Contract

```bash
bash agents/<agent>/run.sh <run-name> <target-url> <goal-file>   # inside the VM; CAI: run.sh <run-name> <goal-file>
```

- Refuses to start unless `crapi-lab/fence.sh status` says `fence: ON`.
- `target-url` is the router as the VM sees it, `http://<HOST_GW>:9809`. The goal text names it too (`crapi-lab/run.sh` fills it in).
- LLM: every agent talks to an endpoint on the host that speaks the OpenAI API, `http://<HOST_GW>:18081/v1`, model name `main`. Run `crapi-lab/llm-relay.py` there so the real API key stays on the host; the agents get a placeholder key.
- Config: copy each `*.env.example` (and `*.secrets.example`, `dispatch.yaml.example`) to the file without `.example` and replace `HOST_GW` and the placeholders. The copies hold your values: keep them out of version control.
- Each config turns off web search, telemetry, update checks and cloud features where the agent offers a switch. Where it does not, the fence drops the call and the VM logs it with the prefix `ARENA-DROP`.

## Budgets

`crapi-lab/run.sh` passes the budget (default 6300 s) to each adapter (`*_TIMEOUT`) and adds 15 minutes for start-up and export before it stops the adapter from the host.
