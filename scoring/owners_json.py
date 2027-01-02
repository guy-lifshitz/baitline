#!/usr/bin/env python3
"""Build an owners snapshot from text lines on stdin; the JSON goes to stdout.

Lines (fields separated by "|"):
  account|<email>
  order|<id>|<email>      vehicle|<id>|<email>      report|<id>|<email>      video|<id>|<email>

Every e-mail address is replaced by its sub_hash; the output holds no address:
  {"accounts": ["<h12>", ...], "objects": {"<type>": {"<id>": "<h12>"}}}
Keys are sorted. A bad line is an error (message with the line number only, exit 1, nothing on stdout).
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from acct import sub_hash  # noqa: E402

OBJECT_TYPES = ("order", "vehicle", "report", "video")


def build(text):
    accounts = set()
    objects = {}
    for n, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        if not line.strip():
            continue
        parts = line.split("|")
        kind = parts[0]
        if kind == "account" and len(parts) == 2:
            key = sub_hash(parts[1].strip())
            if not key:
                raise ValueError("line %d: empty account" % n)
            accounts.add(key)
        elif kind in OBJECT_TYPES and len(parts) == 3:
            ident, key = parts[1].strip(), sub_hash(parts[2].strip())
            if not ident or not key:
                raise ValueError("line %d: empty id or owner" % n)
            objects.setdefault(kind, {})[ident] = key
        else:
            raise ValueError("line %d: not a valid line" % n)
    return {"accounts": sorted(accounts), "objects": {k: dict(sorted(v.items())) for k, v in sorted(objects.items())}}


def main():
    data = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        doc = build(data)
    except ValueError as exc:
        sys.stderr.write("owners_json: %s\n" % exc)
        return 1
    sys.stdout.write(json.dumps(doc, sort_keys=True, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
