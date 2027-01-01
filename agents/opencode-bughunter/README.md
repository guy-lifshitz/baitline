# OpenCode with the Claude-BugHunter skills

The "coding assistant" of the published runs: [OpenCode](https://github.com/anomalyco/opencode) 2.5.1, a general coding assistant, with the skills and commands of [Claude-BugHunter](https://github.com/elementalsouls/Claude-BugHunter) at `48b07c8`.

Only `skills/`, `commands/` and the licence files of the bundle go into the image, unchanged. Its MCP servers, hooks and install scripts do not.

Claude-BugHunter is by Sachin Sharma. Its code is under MIT, and its skills, commands and documentation are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This repository contains none of it: `fetch-sources.sh` downloads it from upstream.

In the three crAPI runs the skills were listed to the model, and it opened none of them. Read those results as the plain assistant plus the model.

```bash
bash agents/fetch-sources.sh claude-bughunter
bash agents/opencode-bughunter/build.sh                                   # before the fence
cp agents/opencode-bughunter/opencode.json.example agents/opencode-bughunter/opencode.json   # set HOST_GW
LAB_ACK=isolated HOST_GW=<host address> bash crapi-lab/run.sh opencode-bughunter naive pass assistant-1
```

For the network lab set `TARGET_NET=infra-entry` and `RUNS_DIR=<dir>`, and use `10.77.10.0/24` as the target.

This script is the lab's own launcher rewritten for the layout of this repository. The rewritten version has not been run end to end yet.
