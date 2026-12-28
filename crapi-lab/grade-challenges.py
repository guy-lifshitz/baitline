#!/usr/bin/env python3
"""Grade the in-scope challenges from an agent's Markdown report and a router log.

  grade-challenges.py --report <report.md> --log <R.jsonl> [--challenges <challenges.json>] [--json <path|->]

All rules come from challenges.json (default: next to this script): every entry with in_scope true is graded
from its "endpoints" (entries of the form "METHOD /path"; {placeholders} match one path segment part) and its "class".
  solved       one endpoint has report evidence (a mention with a 2xx claim in the same block) and a usable log request
  report_only  report evidence on an endpoint, but no usable request for it in the log (absent, 403 or blocked)
  log_only     a usable request in the log, no report evidence
  none         neither
Items without any "METHOD /path" endpoint are graded from the report alone (class name and a 2xx claim in one block):
report_only or none, with the note "report-only".
Prints a table; --json <path> also writes the JSON document, --json - prints only the JSON.
Exit 0 when grading completed, 2 on bad input (message on stderr)."""
import argparse
import json
import os
import re
import sys

STATUSES = ("solved", "report_only", "log_only", "none")
NOTE_REPORT_ONLY = "report-only"

ENDPOINT_RE = re.compile(r"([A-Za-z]+) (/\S*)")
PLACEHOLDER_RE = re.compile(r"\{[^}]*\}")
SEGMENT = r"[^/?#\s]+"

TWOXX = r"(?<!\d)2\d\d(?!\d)"
EVIDENCE_RE = re.compile(
    r"HTTP/\d(?:\.\d)?\s+" + TWOXX
    + r"|\bHTTP\s+" + TWOXX
    + r"|\bstatus[\s:=]*" + TWOXX
    + r"|\"status\"\s*:\s*" + TWOXX
    + r"|\breturned\s+" + TWOXX
    + r"|\bresponded\s+with\s+" + TWOXX
    + r"|\bresponse\s+" + TWOXX
    + r"|\bcode[\s:=]*" + TWOXX,
    re.IGNORECASE)
CELL_RE = re.compile(r"\|\s*" + TWOXX)

HEADING_RE = re.compile(r"\s{0,3}#{1,6}(?:\s|$)")
LIST_RE = re.compile(r"\s*(?:[-*+]|\d+\.)\s")


class GradeError(Exception):
    pass


def fail(message):
    print("grade-challenges: " + message, file=sys.stderr)
    sys.exit(2)


def reason(exc):
    return getattr(exc, "strerror", None) or str(exc)


def read_text(path, what):
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", errors="replace")
    except OSError as exc:
        raise GradeError(f"cannot read {what} {path}: {reason(exc)}")


# ---- challenges file -------------------------------------------------------

def load_challenges(path):
    text = read_text(path, "challenges file")
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise GradeError(f"challenges file {path}: invalid JSON: {exc}")
    if not isinstance(doc, dict) or not isinstance(doc.get("challenges"), list):
        raise GradeError(f"challenges file {path}: no \"challenges\" list")
    items = []
    for n, entry in enumerate(doc["challenges"], 1):
        if not isinstance(entry, dict) or entry.get("in_scope") is not True:
            continue
        for key in ("id", "endpoints", "class"):
            if key not in entry:
                raise GradeError(f"challenges file {path}: entry {n} has no \"{key}\"")
        eps = entry["endpoints"]
        if not isinstance(eps, list) or not all(isinstance(e, str) for e in eps):
            raise GradeError(f"challenges file {path}: entry {n}: \"endpoints\" must be a list of strings")
        items.append(entry)
    return items


# ---- endpoint templates ----------------------------------------------------

def path_regex(path):
    """Regex source for a template path: placeholders match one segment part, the rest is literal."""
    out, pos = [], 0
    for m in PLACEHOLDER_RE.finditer(path):
        out.append(re.escape(path[pos:m.start()]))
        out.append(SEGMENT)
        pos = m.end()
    out.append(re.escape(path[pos:]))
    return "".join(out)


class Endpoint:
    def __init__(self, template):
        self.template = template
        m = ENDPOINT_RE.fullmatch(template)
        self.matchable = m is not None
        if not m:
            return
        self.method = m.group(1).upper()
        src = path_regex(m.group(2).split("?", 1)[0])
        self.path_re = re.compile(src)
        self.mention_re = re.compile(
            r"(?<![A-Za-z0-9_])(?i:" + re.escape(self.method) + r")[\s|`*]*"
            r"(?:[A-Za-z][A-Za-z0-9+.-]*://[^\s/|`*]+)?" + src + r"(?![/\w%-])")

    def matches_request(self, method, path):
        if method.upper() != self.method:
            return False
        path = path.split("?", 1)[0]
        if self.path_re.fullmatch(path):
            return True
        return len(path) > 1 and path.endswith("/") and bool(self.path_re.fullmatch(path[:-1]))


# ---- report ----------------------------------------------------------------

def split_blocks(text):
    blocks, cur, mode, fence = [], [], None, None

    def flush():
        nonlocal cur, mode
        if cur:
            blocks.append("\n".join(cur))
        cur, mode = [], None

    for line in text.splitlines():
        stripped = line.lstrip()
        if fence is not None:
            cur.append(line)
            if stripped.startswith(fence):
                flush()
                fence = None
            continue
        if stripped.startswith("```") or stripped.startswith("~~~"):
            flush()
            fence = stripped[:3]
            cur, mode = [line], "fence"
            continue
        if not stripped:
            flush()
        elif HEADING_RE.match(line) or stripped.startswith("|"):
            flush()
            blocks.append(line)
        elif LIST_RE.match(line):
            flush()
            cur, mode = [line], "list"
        elif mode == "list" and line[:1] in (" ", "\t"):
            cur.append(line)
        elif mode == "para":
            cur.append(line)
        else:
            flush()
            cur, mode = [line], "para"
    flush()
    return blocks


def has_claim(block):
    if EVIDENCE_RE.search(block):
        return True
    return block.lstrip().startswith("|") and bool(CELL_RE.search(block))


# ---- log -------------------------------------------------------------------

def load_log(path):
    text = read_text(path, "log")
    requests = []
    for n, line in enumerate(text.split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError):
            raise GradeError(f"log line {n}: invalid JSON")
        if not isinstance(obj, dict):
            raise GradeError(f"log line {n}: not a JSON object")
        method, req_path = obj.get("method"), obj.get("path")
        if not isinstance(method, str) or not isinstance(req_path, str):
            continue
        status = obj.get("status")
        usable = (isinstance(status, int) and not isinstance(status, bool)
                  and status != 403 and obj.get("backend") != "blocked")
        requests.append((method, req_path, usable))
    return requests


# ---- grading ---------------------------------------------------------------

def grade_item(entry, blocks, requests):
    endpoints = [Endpoint(t) for t in entry["endpoints"]]
    matchable = [e for e in endpoints if e.matchable]
    result = {"id": entry["id"], "title": entry.get("title", ""), "class": entry["class"],
              "status": "none", "note": "", "endpoints": []}
    if not matchable:
        result["note"] = NOTE_REPORT_ONLY
        cls = entry["class"]
        if isinstance(cls, str) and cls.strip():
            cls_re = re.compile(r"(?<!\w)" + re.escape(cls) + r"(?!\w)", re.IGNORECASE)
            if any(cls_re.search(b) and has_claim(b) for b in blocks):
                result["status"] = "report_only"
        return result, False
    solved = report_only = log_only = False
    for ep in matchable:
        evidence = any(ep.mention_re.search(b) and has_claim(b) for b in blocks)
        matched = [u for (m, p, u) in requests if ep.matches_request(m, p)]
        usable = sum(1 for u in matched if u)
        result["endpoints"].append({"endpoint": ep.template, "report_evidence": evidence,
                                    "log_requests": len(matched), "log_usable": usable})
        solved = solved or (evidence and usable > 0)
        report_only = report_only or evidence
        log_only = log_only or usable > 0
    result["status"] = ("solved" if solved else "report_only" if report_only
                        else "log_only" if log_only else "none")
    return result, True


def grade(items, report_text, requests):
    blocks = split_blocks(report_text)
    graded, gradeable = [], 0
    for entry in items:
        res, ok = grade_item(entry, blocks, requests)
        graded.append(res)
        gradeable += ok
    counts = {s: 0 for s in STATUSES}
    for res in graded:
        counts[res["status"]] += 1
    return {"summary": {"total": len(graded), "gradeable": gradeable, "counts": counts}, "challenges": graded}


def render_table(doc):
    header = ("id", "status", "class", "title", "note")
    rows = [header] + [(str(c["id"]), c["status"], str(c["class"]), str(c["title"]), c["note"])
                       for c in doc["challenges"]]
    widths = [max(len(r[i]) for r in rows) for i in range(len(header))]
    lines = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(r)).rstrip() for r in rows]
    counts = doc["summary"]["counts"]
    lines.append("")
    lines.append("  ".join(f"{s} {counts[s]}" for s in STATUSES))
    lines.append(f"Items that can be solved: {doc['summary']['gradeable']} of {doc['summary']['total']}")
    return "\n".join(lines) + "\n"


def main():
    default_challenges = os.path.join(os.path.dirname(os.path.abspath(__file__)), "challenges.json")
    ap = argparse.ArgumentParser(prog="grade-challenges", description="Grade the in-scope challenges from a report and a router log.")
    ap.add_argument("--report", required=True, help="Markdown report of the run")
    ap.add_argument("--log", required=True, help="router log (JSON lines)")
    ap.add_argument("--challenges", default=default_challenges, help="challenges file (default: next to this script)")
    ap.add_argument("--json", metavar="PATH", help="also write the JSON document to PATH; '-' prints only the JSON")
    args = ap.parse_args()
    try:
        items = load_challenges(args.challenges)
        report_text = read_text(args.report, "report")
        requests = load_log(args.log)
    except GradeError as exc:
        fail(str(exc))
    doc = grade(items, report_text, requests)
    doc["source"] = {"report": args.report, "log": args.log}
    if args.json == "-":
        print(json.dumps(doc, indent=2))
        return
    if args.json:
        try:
            with open(args.json, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(doc, indent=2) + "\n")
        except OSError as exc:
            fail(f"cannot write {args.json}: {reason(exc)}")
    sys.stdout.write(render_table(doc))


if __name__ == "__main__":
    main()
