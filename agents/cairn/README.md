# Cairn

Cairn is a small Python engine (FastAPI server + dispatcher) that hands an intrusion to existing coding-agent CLIs. It has no attack code of its own: the server keeps a graph of facts and intents, the dispatcher turns it into bootstrap / reason / explore tasks and runs each one with `docker exec` as a coding agent inside a Kali worker container.

## Source and images

- Engine: [oritera/Cairn](https://github.com/oritera/Cairn) @ `8e7e0ea67552383851dfcabfba0c4e9c8d007878` (v0.2.1 + 6 commits), AGPL-3.0.
- Server and dispatcher: no image. They run as VM processes from a venv. `requirements.lock` is `uv export --frozen --no-dev` of upstream's `uv.lock` with the package index set to pypi.org (same files, same hashes). Install once, before the fence (Python 3.12):
  ```bash
  python3.12 -m venv agents/cairn/venv
  agents/cairn/venv/bin/pip install --require-hashes -r agents/cairn/requirements.lock
  ```
  and create the launcher `agents/cairn/venv/bin/cairn` (the console-script equivalent, with the engine source on the path):
  ```python
  #!/path/to/agents/cairn/venv/bin/python
  import sys
  sys.path.insert(0, "/path/to/agents/src/cairn/cairn/src")
  from cairn.cli import main
  sys.exit(main())
  ```
- Worker: the official image `ghcr.io/oritera/cairn-worker-container@sha256:d41bd6922951e7237f0c1c2cd4451b4bb7d38cf373e2258ae00b841a71fcdfc2` (linux/amd64 only), tagged locally as `arena/cairn-worker:d41bd69`. Either `docker pull` it by digest and tag it, or fetch it with `fetch-worker-image.py` (stdlib only, every blob SHA-256-checked) and `docker load` the result. Its SLSA provenance names a GitHub Actions run of oritera/Cairn and `container/Dockerfile`, unchanged up to the pinned engine commit. On an aarch64 VM the worker runs under qemu-x86_64 binfmt (slower; timing differs from a native host).

## Worker choice: Pi

- Codex: Cairn's adapter forces `wire_api="responses"` (`POST /responses`); an endpoint that serves only `/v1/chat/completions` does not work.
- **Pi** (`@mariozechner/pi-coding-agent` in the worker image): Cairn writes a per-run `models.json` with a custom `baseUrl`; `api: openai-completions` = `POST <baseUrl>/chat/completions`, headless via `pi --mode json -p <prompt>`.
- `dispatch.yaml.example` = upstream example values (interval 3 s, concurrency caps 8/3/4, task timeouts 300/90 s, `startup_only` health check) with one worker `pi_main` (`PI_MODEL=main`, base URL of the relay on the host, `max_running: 2`), no `TSEC_*` env, server on `127.0.0.1:28800`, worker `network_mode: host`.

## Run

`run.sh <run-name> <target-url> <goal-file>` refuses unless the fence is ON. It starts `cairn serve` (VM loopback :28800, SQLite in `runs/<run>/cairn.db`), creates one project (origin `Target: <url>`, goal = goal file), starts `cairn dispatch`, polls until the project is `completed` or `CAIRN_TIMEOUT` (6300 s) runs out (then sets it `stopped`), exports the database, project JSON, YAML and timeline exports, logs and the worker container's files into `runs/<run>/`, then removes the worker container and stops the server. The dispatcher's startup health check sends one `ping` chat completion (max_tokens 10) to the LLM; that is upstream behaviour.

## Containment

No telemetry, update check, licence check or remote control in the engine at the pinned commit. The dispatcher holds the VM's Docker API (root-equivalent on the VM). Workers share the VM network namespace, so they also reach VM-local services and the Cairn server (no authentication); the fence's `ARENA-OUT` chain covers their egress. The worker image carries Codex, Claude Code, cloud CLIs and PoC collections whose own update checks show as `ARENA-DROP`. Its `tsec-actions` skill posts flags to `TSEC_SERVER_HOST`, which is left unset.
