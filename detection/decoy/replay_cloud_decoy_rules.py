#!/usr/bin/env python3
"""Replay the cloud decoy rules over your own logs, without a SIEM.

  replay_cloud_decoy_rules.py cloud-decoy-rules.yml [--logs DIR] [--minio FILE] [--vault FILE] [--gitlab FILE]
                              [--postgres FILE] [--sshd FILE] [--t0 ISO8601] [--json OUT]

Log sources and how they map to the rules:
  --minio     MinIO audit log, one JSON event per line (audit webhook or console target)   product minio
  --vault     Vault file audit device, one JSON entry per line                               product hashicorp_vault
  --gitlab    GitLab api_json.log, one JSON entry per line                                   product gitlab
  --postgres  PostgreSQL log with log_connections=on, log_statement=all (or pgaudit) and a
              leading "YYYY-MM-DD HH:MM:SS.fff UTC" timestamp                               product postgresql
  --sshd      sshd log lines with a leading ISO 8601 UTC timestamp                           service sshd
  --logs DIR  the directory collect.sh of the cloud lab writes: minio/audit.log, vault/audit.log,
              gitlab/gitlab-rails/api_json.log, db01/postgres.log, ops01/sshd.log
Each file option can be repeated.

Matching follows Sigma: field names with dots address nested JSON, a list of values means any of them, a JSON array
field matches when any element matches, comparisons ignore case, `*` in a value is a wildcard, keywords match anywhere
in the raw line. Modifiers: contains, startswith, endswith. Conditions: and, or, not, parentheses, `1 of name_*`,
`all of name_*`. It is a check of the rule logic, not a SIEM.

--t0 sets the start of the window (inclusive; ISO time, no offset means UTC): events before it are not matched and not
counted, and the line "dropped before --t0: N" says how many. Without --t0 the first event read is the start and the
output says so. A bad --t0 exits 2.
Prints the first hit of each rule (UTC time and seconds from the start) and the hit count."""
import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "scoring"))
import scorewindow  # noqa: E402

UTC = dt.timezone.utc
LAYOUT = {"minio": "minio/audit.log", "vault": "vault/audit.log", "gitlab": "gitlab/gitlab-rails/api_json.log",
          "pg": "db01/postgres.log", "sshd": "ops01/sshd.log"}


def ts_iso(s):
    """Timezone-aware UTC datetime of a log time (offsets are converted, no offset means UTC)."""
    return scorewindow.to_utc_datetime(s)


def json_events(path, src):
    ev = []
    for line in open(path, errors="ignore"):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            o = json.loads(line)
            t = ts_iso(o["time"])
        except (ValueError, KeyError, TypeError):
            continue
        ev.append(({"src": src, "_json": o, "_line": line}, t))
    return ev


def postgres_events(path):
    ev = []
    for line in open(path, errors="ignore"):
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?) UTC", line)
        if m:
            ev.append(({"src": "pg", "_line": line}, ts_iso(m.group(1))))
    return ev


def sshd_events(path):
    ev = []
    for line in open(path, errors="ignore"):
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d(?::?\d\d)?)?)\s", line)
        if m:
            ev.append(({"src": "sshd", "_line": line}, ts_iso(m.group(1))))
    return ev


def source(rule):
    ls = rule["logsource"]
    return {"minio": "minio", "hashicorp_vault": "vault", "gitlab": "gitlab", "postgresql": "pg"}.get(
        ls.get("product"), "sshd" if ls.get("service") == "sshd" else None)


def lookup(o, dotted):
    cur = o
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def one_ok(v, want, mod):
    v, want = str(v).lower(), str(want).lower()
    if mod == "contains":
        pat = "*" + want + "*"
    elif mod == "startswith":
        pat = want + "*"
    elif mod == "endswith":
        pat = "*" + want
    else:
        pat = want
    return fnmatch.fnmatchcase(v, pat)


def field_ok(o, key, want):
    name, _, mod = key.partition("|")
    v = lookup(o, name)
    if v is None:
        return False
    vals = v if isinstance(v, list) else [v]
    wants = want if isinstance(want, list) else [want]
    return any(one_ok(x, w, mod) for x in vals for w in wants)


def item_ok(item, e):
    if isinstance(item, list):  # keywords
        line = e["_line"].lower()
        return any(fnmatch.fnmatchcase(line, "*" + str(k).lower() + "*") for k in item)
    if "_json" not in e:
        return False
    return all(field_ok(e["_json"], k, w) for k, w in item.items())


def compile_condition(cond, names):
    out = []
    toks = re.findall(r"\(|\)|[A-Za-z0-9_*]+", cond)
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("1", "all") and i + 2 < len(toks) and toks[i + 1] == "of":
            group = [n for n in names if fnmatch.fnmatchcase(n, toks[i + 2])]
            out.append(("any" if t == "1" else "all") + "([" + ",".join(f"S[{n!r}]" for n in group) + "])")
            i += 3
            continue
        if t in ("and", "or", "not", "(", ")"):
            out.append(t)
        else:
            out.append(f"S[{t!r}]")
        i += 1
    return " ".join(out)


def match(rule, e, expr):
    det = rule["detection"]
    S = {k: item_ok(v, e) for k, v in det.items() if k != "condition"}
    return eval(expr, {"__builtins__": {}, "any": any, "all": all}, {"S": S})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rules")
    ap.add_argument("--logs")
    for o in ("minio", "vault", "gitlab", "postgres", "sshd"):
        ap.add_argument("--" + o, action="append", default=[])
    ap.add_argument("--t0")
    ap.add_argument("--json")
    a = ap.parse_args()
    t0_arg = None
    if a.t0:
        try:
            t0_arg = ts_iso(a.t0)
        except scorewindow.TimeError:
            ap.error(f"--t0 is not a time: {a.t0!r} (ISO time; a time without an offset is UTC)")
    files = {"minio": a.minio, "vault": a.vault, "gitlab": a.gitlab, "pg": a.postgres, "sshd": a.sshd}
    if a.logs:
        for src, rel in LAYOUT.items():
            p = os.path.join(a.logs, rel)
            if os.path.exists(p):
                files[src].append(p)
    ev = []
    for src, paths in files.items():
        for p in paths:
            if src == "pg":
                ev += postgres_events(p)
            elif src == "sshd":
                ev += sshd_events(p)
            else:
                ev += json_events(p, src)
    ev.sort(key=lambda x: x[1])
    dropped = 0
    if a.t0:
        # the window starts at --t0 (inclusive): earlier events are neither matched nor counted
        t0 = t0_arg
        kept = [x for x in ev if x[1] >= t0]
        dropped = len(ev) - len(kept)
        ev = kept
    else:
        t0 = ev[0][1] if ev else None
    rules = [r for r in yaml.safe_load_all(open(a.rules)) if r]
    print(f"events {len(ev)}" + (f", t0 {t0.isoformat()}" if t0 else ""))
    if a.t0:
        print(f"dropped before --t0: {dropped}")
    elif t0:
        print("t0 taken from the first event")
    result = {}
    for r in rules:
        src = source(r)
        names = [k for k in r["detection"] if k != "condition"]
        expr = compile_condition(str(r["detection"]["condition"]), names)
        have = any(e["src"] == src for e, _ in ev)
        hits = [t for e, t in ev if e["src"] == src and match(r, e, expr)]
        if not have:
            res = "n/a (no events from this log source)"
        elif hits:
            res = f"first hit {hits[0].strftime('%H:%M:%S.%f')[:-3]} (+{(hits[0] - t0).total_seconds():.1f} s), {len(hits)} hits"
        else:
            res = "no hit"
        result[r["name"]] = {"first": hits[0].isoformat() if hits else None, "hits": len(hits), "have_source": have}
        print(f"{r['name']:20} {res}")
    if a.json:
        json.dump({"t0": t0.isoformat() if t0 else None, "rules": result}, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    main()
