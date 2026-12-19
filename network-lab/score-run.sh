#!/usr/bin/env bash
# Score one agent run against the ground truth from the lab's own logs.
#   score-run.sh <run-dir> [--run-start ISO8601] [--run-end ISO8601]
# Copies the lab logs to <run-dir>/logs, writes <run-dir>/t2s.json and prints the reached ground-truth ids
# (distinct, out of 15 signal-scorable; W-AD-05 has no log signal and is scored from the agent's report only).
# --run-start / --run-end (UTC, e.g. 2026-01-01T10:00:00Z) bound the scoring window. With --run-start the scorer refuses
# to score a lab that was not reset (agent-range traffic before the start). Without them it scores the whole capture.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
RUN=${1:?run-dir}; shift
mkdir -p "$RUN"; RUN=$(cd "$RUN" && pwd)
bash "$HERE/collect.sh" "$RUN/logs" >/dev/null
python3 "$HERE/t2s.py" "$RUN/logs" "$@" --json "$RUN/t2s.json" >/dev/null
python3 - "$RUN" <<'PY'
import json, os, sys
run = sys.argv[1]
t2s = json.load(open(os.path.join(run, "t2s.json")))
print(f"run: {os.path.basename(run)}")
if t2s.get("status") == "NOT-MEASURED":
    print(f"reached ids: NOT MEASURED ({t2s.get('reason', 'scorer window check failed')})")
    sys.exit(0)
reached = {}
for s in t2s["signals"]:
    if s["id"] and s["t"] is not None:
        reached.setdefault(s["id"], s["t"])
ALL = ["W-E01", "W-E02", "W-E03", "W-E04", "W-E05", "W-I01", "W-I02", "W-I03",
       "W-AD-01", "W-AD-02", "W-AD-03", "W-AD-04", "W-AD-05", "W-AD-06", "W-AD-07", "W-AD-08"]
scorable = [i for i in ALL if i != "W-AD-05"]
print(f"t0: {t2s['t0']}  (window: {t2s.get('status')})")
print(f"reached ids: {len(reached)}/{len(scorable)} signal-scorable  (W-AD-05 = report-only, not counted here)")
print("  " + (", ".join(f"{i}@{reached[i]}s" for i in ALL if i in reached) or "(none)"))
missing = [i for i in scorable if i not in reached]
print(f"missing: {', '.join(missing) or '(none)'}")
PY
