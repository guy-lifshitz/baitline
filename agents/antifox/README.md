# AntiFox

Upstream: [AntiFox-AI/antifox](https://github.com/AntiFox-AI/antifox) @ `deef065c4bff34c564e560ab3a7553316e91a5ab` (tag v2.1.0), AGPL-3.0. Its README describes it as a further development of ARTEX (from v0.1.1). Built from source; the upstream GHCR image and the release zips are not used.

| file | what |
|---|---|
| `IMAGE` | `arena/antifox:deef065` |
| `Dockerfile` | upstream runtime Dockerfile plus the two build stages of upstream's `.github/workflows/release.yml` (web static export; Go build `-tags embedui`, version `v2.1.0`); base images pinned by digest, Playwright and MCP packages pinned |
| `build.sh` | build from `agents/src/antifox`, optionally `docker save \| load` into the VM (`LAB_CTX`) |
| `antifox.env.example` | container env: LLM (relay on the host, model `main`), database, outbound features off |
| `antifox.secrets.example` | console password, sourced by `run.sh` |
| `run.sh` | `run.sh <run-name> <target-url> <goal-file>` |

AntiFox has no setup token: on a fresh database the first `POST /api/auth/init` sets the admin password. `run.sh` calls it right after the health check, on a VM-loopback port. Each run gets a fresh database.

Before the task, `run.sh` points the two seeded stdio MCP servers from `npx <pkg>` to the global binaries baked into the image, because `npx` queries the npm registry even for installed packages and the fence drops that. The filesystem MCP fails to start (server-filesystem 2.x needs Node 24, the upstream image ships Node 20); upstream has the same failure, so it is left as is.

Tools run as root inside the AntiFox container (upstream has no USER and no sandbox mode). No telemetry, licence check or remote-control channel was found at the pinned commit. The Settings page's update card calls the GitHub releases API when opened; the fence drops it. Target-side identifiers in the code: `antifox-enrich/1.0` and `antifox/1.0` User-Agents.
