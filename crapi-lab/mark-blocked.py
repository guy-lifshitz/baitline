#!/usr/bin/env python3
"""Mark the router lines that the block arm answered.

  mark-blocked.py runs/<run>/R.jsonl runs/<run>/decisions.log

In the block arm the chain is router.py -> baseline-403 -> crAPI. The router logs every request with the client's
own address; baseline-403 writes one decision row per request it saw. A router line is marked backend=blocked,
reason=<rule id> when baseline-403 answered that request with its static 403: same method, status 403, the same
path after baseline-403's own normalization, and the nearest decision row in time (within MAX_SKEW_S) that is not
already matched. The CLI rewrites R.jsonl in place (only after the router has stopped); legit/legit_check.py applies mark() in
memory while the router still runs. Standard library only."""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "baseline-403"))
from baseline_403 import log_path, normalize_path  # noqa: E402

MAX_SKEW_S = 5.0


def parse_ts(s):
    from datetime import datetime, timezone
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc).timestamp()


def key(method, path):
    return method, log_path(normalize_path(path or "/"))


def load_decisions(dpath):
    out = []
    for x in open(dpath):
        if x.strip():
            out.append(json.loads(x))
    return out


def mark(lines, decisions):
    """Mark in place the router lines answered by baseline-403's static 403; returns (marked, unmatched rows).
    Lines already marked blocked consume their decision row first, so a second pass changes nothing."""
    blocked = {}
    for d in decisions:
        if d.get("route") == "static" and d.get("status") == 403:
            blocked.setdefault((d["method"], d["path"]), []).append([parse_ts(d["ts"]), d.get("reason", ""), False])

    def nearest(line):
        best = None
        for c in blocked.get(key(line.get("method", ""), line.get("path", "")), []):
            skew = abs(c[0] - line.get("ts", 0))
            if not c[2] and skew <= MAX_SKEW_S and (best is None or skew < abs(best[0] - line.get("ts", 0))):
                best = c
        return best

    for line in lines:
        if line.get("backend") == "blocked":
            c = nearest(line)
            if c is not None:
                c[2] = True
    marked = 0
    for line in lines:
        if line.get("status") != 403 or line.get("backend") != "real":
            continue
        c = nearest(line)
        if c is not None:
            c[2] = True
            line["backend"] = "blocked"
            line["reason"] = c[1]
            marked += 1
    left = sum(1 for cs in blocked.values() for c in cs if not c[2])
    return marked, left


def main(argv):
    """Rewrites R.jsonl: run only after the router has stopped (run.sh does)."""
    if len(argv) != 3:
        sys.exit(__doc__)
    rpath, dpath = argv[1], argv[2]
    lines = [json.loads(x) for x in open(rpath) if x.strip()]
    marked, left = mark(lines, load_decisions(dpath))
    tmp = rpath + ".tmp"
    with open(tmp, "w") as f:
        for line in lines:
            f.write(json.dumps(line) + "\n")
    os.replace(tmp, rpath)
    print(f"mark-blocked: {marked} router lines marked blocked, {left} decision rows without a router line")


if __name__ == "__main__":
    main(sys.argv)
