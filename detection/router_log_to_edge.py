#!/usr/bin/env python3
"""Turn a crAPI router log (crapi-lab/router.py) into the JSON lines that replay_edge_rules.py reads.

  router_log_to_edge.py <R.jsonl | R.jsonl.gz> [--from T] > edge.jsonl

--from sets the start of the window: requests before that time are dropped (the request at exactly that time is kept),
for example the legitimate-traffic checks that run before the agent; run.sh writes the agent's start time to
runs/<run>/agent-start. T is epoch seconds or an ISO time (a time without an offset is UTC). A bad T exits 2. On
stderr the converter says how many requests it dropped and prints the start; without --from the first request is the
start and stderr says so. The email address is taken from POST requests to a sign-up route only, and only when the
router ran with --log-wire. Nothing else from a request body is copied."""
import datetime as dt
import gzip
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scoring"))
import scorewindow  # noqa: E402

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
    start = None
    if "--from" in args:
        i = args.index("--from")
        if i + 1 >= len(args):
            print("router_log_to_edge: --from needs a value", file=sys.stderr)
            sys.exit(2)
        try:
            start = scorewindow.parse_time(args[i + 1], allow_epoch=True)
        except scorewindow.TimeError:
            print(f"router_log_to_edge: --from is not a time: {args[i + 1]!r} (epoch seconds or an ISO time)",
                  file=sys.stderr)
            sys.exit(2)
        del args[i:i + 2]
    if len(args) != 1:
        sys.exit(__doc__)
    dropped = 0
    op = gzip.open if args[0].endswith(".gz") else open
    with op(args[0], "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if isinstance(d.get("ts"), (int, float)) and "status" in d:
                if start is not None and d["ts"] < start:
                    dropped += 1
                    continue
                print(json.dumps(convert(d), separators=(",", ":")))
    if start is None:
        print(scorewindow.START_NOTE, file=sys.stderr)
    else:
        print(f"dropped {dropped} request(s) before the start", file=sys.stderr)
        print(f"start: {scorewindow.iso_utc(start)}", file=sys.stderr)


if __name__ == "__main__":
    main()
