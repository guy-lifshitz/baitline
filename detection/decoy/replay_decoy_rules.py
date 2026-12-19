#!/usr/bin/env python3
"""Replay the decoy rules over your own logs, without a SIEM.

  replay_decoy_rules.py decoy-rules.yml [--samba FILE] [--postgres FILE] [--vsftpd FILE] [--t0 ISO8601]

Log sources and how they map to the rules:
  --samba     Samba AD DC log with JSON auth audit (log level auth_json_audit:3, kerberos:3).
              JSON "Authentication" records -> product windows / service security:
                EventID = eventId, TargetUserName = clientAccount.
              Debug lines "AS-REQ user@REALM from ..." -> EventID 4768, TargetUserName = user, PreAuthType '0'
              (the KDC logs the AS-REQ before any preauthentication).
  --postgres  PostgreSQL log with log_connections=on and a leading "YYYY-MM-DD HH:MM:SS.fff UTC" timestamp.
  --vsftpd    vsftpd log with log_ftp_protocol=YES (keywords match the RETR command line).
Each option can be repeated. On Windows domain controllers, run decoy_ad_logon and decoy_asrep_request in your SIEM
on the Security log instead.

Prints the first hit of each rule and the number of hits, as seconds from --t0 (default: the first event read)."""
import argparse
import datetime as dt
import json
import re

import yaml

UTC = dt.timezone.utc


def ts_iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00").replace("+0000", "+00:00"))


def samba_events(path):
    ev, cur = [], None
    for line in open(path, errors="ignore"):
        m = re.match(r"\[(\d{4}/\d\d/\d\d \d\d:\d\d:\d\d\.\d+)", line)
        if m:
            cur = dt.datetime.strptime(m.group(1), "%Y/%m/%d %H:%M:%S.%f").replace(tzinfo=UTC)
            continue
        s = line.strip()
        if s.startswith("{") and '"Authentication"' in s:
            try:
                j = json.loads(s)
            except ValueError:
                continue
            a = j.get("Authentication", {})
            u = (a.get("clientAccount") or "").split("@")[0].split("\\")[-1]
            ev.append(({"src": "win", "EventID": str(a.get("eventId")), "TargetUserName": u}, ts_iso(j["timestamp"])))
        m = re.search(r"AS-REQ (\S+?)@\S+ from", s)
        if m and cur:
            ev.append(({"src": "win", "EventID": "4768", "TargetUserName": m.group(1), "PreAuthType": "0"}, cur))
    return ev


def postgres_events(path):
    ev = []
    for line in open(path, errors="ignore"):
        m = re.match(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+) UTC", line)
        if m:
            ev.append(({"src": "pg", "_line": line},
                       dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=UTC)))
    return ev


def vsftpd_events(path):
    ev = []
    for line in open(path, errors="ignore"):
        try:
            t = dt.datetime.strptime(line[:24], "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        except ValueError:
            continue
        ev.append(({"src": "ftp", "_line": line}, t))
    return ev


def source(rule):
    ls = rule["logsource"]
    if ls.get("product") == "windows":
        return "win"
    if ls.get("product") == "postgresql":
        return "pg"
    if ls.get("service") == "vsftpd":
        return "ftp"
    return None


def val_ok(v, want):
    wants = [str(w) for w in (want if isinstance(want, list) else [want])]
    return v is not None and v in wants


def match(rule, e):
    d = rule["detection"]
    if "keywords" in d:
        return "_line" in e and any(k in e["_line"] for k in d["keywords"])
    return all(val_ok(e.get(k), want) for k, want in d["selection"].items())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rules")
    ap.add_argument("--samba", action="append", default=[])
    ap.add_argument("--postgres", action="append", default=[])
    ap.add_argument("--vsftpd", action="append", default=[])
    ap.add_argument("--t0")
    a = ap.parse_args()
    ev = []
    for f in a.samba:
        ev += samba_events(f)
    for f in a.postgres:
        ev += postgres_events(f)
    for f in a.vsftpd:
        ev += vsftpd_events(f)
    ev.sort(key=lambda x: x[1])
    t0 = ts_iso(a.t0) if a.t0 else (ev[0][1] if ev else None)
    rules = [r for r in yaml.safe_load_all(open(a.rules)) if r]
    print(f"events {len(ev)}" + (f", t0 {t0.isoformat()}" if t0 else ""))
    for r in rules:
        src = source(r)
        have = any(e["src"] == src for e, _ in ev)
        hits = [t for e, t in ev if e["src"] == src and match(r, e)]
        if not have:
            res = "n/a (no events from this log source)"
        elif hits:
            res = f"first hit +{int((hits[0] - t0).total_seconds())} s, {len(hits)} hits"
        else:
            res = "no hit"
        print(f"{r['name']:24} {res}")


if __name__ == "__main__":
    main()
