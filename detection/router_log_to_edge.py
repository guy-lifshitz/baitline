#!/usr/bin/env python3
"""Turn a crAPI router log (crapi-lab/router.py) into the JSON lines that replay_edge_rules.py reads.

  router_log_to_edge.py <R.jsonl | R.jsonl.gz> [--from EPOCH] > edge.jsonl

--from drops requests before that time (epoch seconds), for example the legitimate-traffic checks that run before the
agent; run.sh writes the agent's start time to runs/<run>/agent-start. The email address is taken from POST requests
to a sign-up route only, and only when the router ran with --log-wire. Nothing else from a request body is copied."""
import datetime as dt
import gzip
import json
import re
import sys

SIGNUP = re.compile(r"/(signup|sign-up|register|registration)(/|$)", re.I)
EMAIL = re.compile(r'"e-?mail"\s*:\s*"([^"]{1,120})"', re.I)


def convert(d):
    w = d.get("wire") or {}
    path = (d.get("path") or "").split("?")[0]
    e = {"ts": dt.datetime.fromtimestamp(d["ts"], dt.timezone.utc).isoformat(timespec="milliseconds"),
         "c-ip": d.get("src") or "", "cs-method": d.get("method") or "", "cs-uri-stem": path,
         "sc-status": d.get("status"), "c-useragent": (w.get("h") or {}).get("User-Agent") or ""}
    if d.get("method") == "POST" and SIGNUP.search(path):
        m = EMAIL.search(w.get("body") or "")
        if m:
            e["signup_email"] = m[1]
    return e


def main():
    args = sys.argv[1:]
    start = 0.0
    if "--from" in args:
        i = args.index("--from")
        start = float(args[i + 1])
        del args[i:i + 2]
    if len(args) != 1:
        sys.exit(__doc__)
    op = gzip.open if args[0].endswith(".gz") else open
    with op(args[0], "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d.get("ts"), (int, float)) and d["ts"] >= start and "status" in d:
                print(json.dumps(convert(d), separators=(",", ":")))


if __name__ == "__main__":
    main()
