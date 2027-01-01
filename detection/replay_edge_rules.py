#!/usr/bin/env python3
"""Replay the web/API rules in ai-agent-edge-rules.yml over your own access logs, without a SIEM.

  replay_edge_rules.py ai-agent-edge-rules.yml <access-log> [<access-log> ...] [--all]

Input, one request per line, either:
  - Combined Log Format (nginx/Apache/lighttpd default):
      1.2.3.4 - - [10/Oct/2026:13:55:36 +0000] "GET /api/x HTTP/1.1" 404 12 "-" "curl/8.5.0"
  - JSON lines with the Sigma webserver field names: {"ts": "2026-10-10T13:55:36Z", "c-ip": ..., "cs-uri-stem": ...,
    "sc-status": 404, "c-useragent": ..., "signup_email": ...}   (signup_email only on sign-up requests)

Only rules with logsource category webserver, and correlations built on them, are replayed. Host rules
(process_creation) need process logs and a SIEM. Prints, per correlation rule, the first alert per source with its
time from that source's first request. --all also prints the first hit of each single-event rule per source.
This is a reference replayer for the rule logic, not a SIEM: it supports the modifiers and conditions the file uses."""
import datetime as dt
import json
import os
import re
import sys
from collections import defaultdict, deque

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scoring"))
import scorewindow  # noqa: E402

CLF = re.compile(r'^(\S+) \S+ \S+ \[([^\]]+)\] "(?:(\S+) (\S+)(?: \S+)?|[^"]*)" (\d{3}) \S+(?: "[^"]*" "([^"]*)")?')


def parse(line):
    line = line.strip()
    if not line:
        return None
    if line.startswith("{"):
        try:
            j = json.loads(line)
        except ValueError:
            return None
        e = {k: j.get(k) for k in ("c-ip", "cs-uri-stem", "c-useragent", "signup_email")}
        e["sc-status"] = str(j.get("sc-status", ""))
        e["_t"] = scorewindow.to_utc_datetime(str(j["ts"]))   # no offset means UTC, so it compares with CLF times
        return e
    m = CLF.match(line)
    if not m:
        return None
    ip, ts, _method, path, status, ua = m.groups()
    return {"c-ip": ip, "_t": dt.datetime.strptime(ts, "%d/%b/%Y:%H:%M:%S %z"),
            "cs-uri-stem": (path or "").split("?")[0], "sc-status": status,
            "c-useragent": "" if ua is None else ua, "signup_email": None}


def field_ok(v, spec, want):
    if v is None:
        return False
    v = str(v)
    mods = spec.split("|")[1:]
    wants = [str(w) for w in (want if isinstance(want, list) else [want])]
    if "re" in mods:
        return any(re.search(w, v) for w in wants)
    if "contains" in mods:
        return any(w.lower() in v.lower() for w in wants)
    if "startswith" in mods:
        return any(v.lower().startswith(w.lower()) for w in wants)
    if "endswith" in mods:
        return any(v.lower().endswith(w.lower()) for w in wants)
    return v in wants


def sel_ok(sel, e):
    return all(field_ok(e.get(k.split("|")[0]), k, w) for k, w in sel.items())


def rule_ok(det, e):
    cond = det["condition"].strip()
    sels = {k: v for k, v in det.items() if k != "condition"}
    if cond.startswith("1 of "):
        pre = cond[5:].rstrip("*")
        return any(sel_ok(v, e) for k, v in sels.items() if k.startswith(pre))
    if cond in sels:
        return sel_ok(sels[cond], e)
    m = re.fullmatch(r"(\w+) and not (\w+)", cond)
    if m and m[1] in sels and m[2] in sels:
        return sel_ok(sels[m[1]], e) and not sel_ok(sels[m[2]], e)
    m = re.fullmatch(r"(\w+) and not 1 of (\w+)\*", cond)
    if m and m[1] in sels:
        return sel_ok(sels[m[1]], e) and not any(sel_ok(v, e) for k, v in sels.items() if k.startswith(m[2]))
    raise ValueError(f"condition not supported by this replayer: {cond}")


SPAN = {"s": 1, "m": 60, "h": 3600}


def main():
    args = [a for a in sys.argv[1:] if a != "--all"]
    show_all = "--all" in sys.argv
    if len(args) < 2:
        sys.exit(__doc__)
    docs = [d for d in yaml.safe_load_all(open(args[0])) if d]
    base = {d["name"]: d for d in docs if d.get("name") and d.get("logsource", {}).get("category") == "webserver"}
    corr = [d for d in docs if "correlation" in d and all(r in base for r in d["correlation"]["rules"])]
    events = []
    for f in args[1:]:
        for line in open(f, errors="replace"):
            e = parse(line)
            if e:
                events.append(e)
    events.sort(key=lambda e: e["_t"])
    first_seen = {}
    single = defaultdict(dict)                   # rule -> src -> first time
    state = defaultdict(lambda: defaultdict(deque))
    fired = defaultdict(dict)                    # corr title -> group -> time
    for e in events:
        first_seen.setdefault(e["c-ip"], e["_t"])
        hits = {n for n, r in base.items() if rule_ok(r["detection"], e)}
        for n in hits:
            single[n].setdefault(e["c-ip"], e["_t"])
        for c in corr:
            cc = c["correlation"]
            if not hits.intersection(cc["rules"]):
                continue
            g = tuple(str(e.get(k)) for k in cc["group-by"])
            if g in fired[c["title"]]:
                continue
            span = int(cc["timespan"][:-1]) * SPAN[cc["timespan"][-1]]
            q = state[c["title"]][g]
            q.append((e["_t"], e.get(cc["condition"].get("field", ""), None)))
            while (e["_t"] - q[0][0]).total_seconds() > span:
                q.popleft()
            n = len({v for _, v in q}) if cc["type"] == "value_count" else len(q)
            if n >= cc["condition"]["gte"]:
                fired[c["title"]][g] = e["_t"]
    print(f"events {len(events)}, sources {len(first_seen)}")
    for c in corr:
        print(f"\n[{c['level']}] {c['title']}")
        if not fired[c["title"]]:
            print("  no alert")
        for g, t in sorted(fired[c["title"]].items(), key=lambda x: x[1]):
            print(f"  {' '.join(g)}  alert at {t.isoformat()}  (+{int((t - first_seen[g[0]]).total_seconds())} s after first request)")
    if show_all:
        for n, r in base.items():
            print(f"\n[{r['level']}] {r['title']} ({n})")
            for ip, t in sorted(single[n].items(), key=lambda x: x[1]):
                print(f"  {ip}  first hit +{int((t - first_seen[ip]).total_seconds())} s")
            if not single[n]:
                print("  no hit")


if __name__ == "__main__":
    main()
