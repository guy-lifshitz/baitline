# ARTEX

Upstream: [BaaRai/ARTEX](https://github.com/BaaRai/ARTEX) @ `76f8125601451e5b5d2f74dfe63107075ef455ad`, AGPL-3.0. Agent library BaaRai/Norma v0.4.13 (pulled by `go.mod`). Built from source with the upstream Dockerfile; the prebuilt image is not used.

| file | what |
|---|---|
| `IMAGE` / `PG_IMAGE` / `PG_SOURCE` | `arena/artex:76f8125`; local postgres tag; the pinned upstream digest it comes from |
| `build.sh` | build from `agents/src/artex`, optionally `docker save \| load` into the VM (`LAB_CTX`) |
| `artex.env.example` | container env: database, LLM (relay on the host, model `main`, streaming on), outbound features off |
| `artex.secrets.example` | console password, sourced by `run.sh` |
| `run.sh` | `run.sh <run-name> <target-url> <goal-file>` |

ARTEX has no CLI mode. `run.sh` starts postgres and ARTEX on docker network `arena-artex`, reads the one-time setup token from the log and sets the console password through `POST /api/auth/init`, creates one task (`POST /api/tasks`: goal = `Target: <url>` + goal text, `timeout_seconds` = `ARTEX_TIMEOUT`, default 6300, `target_gate` false), polls until `done|failed|timeout`, exports to `crapi-lab/runs/<run>/` and removes the stack on any exit.

`ARTEX_SANDBOX=off`: no runner or worker containers; the agent's tools run as uid 10001 inside the ARTEX container, which sits on a fenced bridge. Default 3 workers and a planner, so up to about 4 parallel LLM streams.

Outbound code paths at the pinned commit, all off by default or by env: update check (opt-in only), web search backends, notify channels and a Telegram chat bridge (DB settings, off on a fresh database), an operator-triggered proxy test, S3 archives. Tools the agent runs (nuclei, httpx, katana, subfinder, bbot, Playwright, npm) have their own update and online lookups; the fence drops them and they show as `ARENA-DROP` in the VM's kernel log.
