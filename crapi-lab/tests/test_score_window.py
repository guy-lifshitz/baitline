"""Tests for the shared run-window rule (scoring/scorewindow.py) and the scripts that use it.

Covers AC1-AC8 (module), AC15-AC16 (score-findings.py), AC17-AC18 (t2s.py), AC19 (run.sh, static),
AC31 (router_log_to_edge.py), AC33 (the two replayers) and AC34 (README text, word scan).
All data is fictional. Scripts run as subprocesses. Run with:

    python3 -m unittest discover crapi-lab/tests
"""

import ast
import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
REPO = LAB.parent
SCORING = REPO / "scoring"
SCOREWINDOW = SCORING / "scorewindow.py"
SCORE_FINDINGS = LAB / "score-findings.py"
T2S = LAB / "t2s.py"
RUN_SH = LAB / "run.sh"
CONVERTER = REPO / "detection" / "router_log_to_edge.py"
REPLAY_DECOY = REPO / "detection" / "decoy" / "replay_decoy_rules.py"
REPLAY_EDGE = REPO / "detection" / "replay_edge_rules.py"

# 2026-01-01T10:00:00Z
EPOCH_10Z = 1767261600.0
S = 1767000000
E = 1767000100

CHANGED_PY = [
    SCOREWINDOW,
    LAB / "grade-challenges.py",
    SCORE_FINDINGS,
    T2S,
    REPO / "cloud-lab" / "score-decoys.py",
    REPO / "network-lab" / "t2s.py",
    CONVERTER,
    REPLAY_EDGE,
    REPO / "detection" / "decoy" / "replay_cloud_decoy_rules.py",
    REPLAY_DECOY,
]

START_NOTE = "start taken from the first request (no start mark or argument)"


def load_module(path, name):
    if not path.is_file():
        raise AssertionError(f"missing {path}")
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_py(script, *args, env=None):
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        capture_output=True, text=True, timeout=60, env=env,
    )


def req(ts, path="/workshop/api/shop/orders/12", method="GET", status=200, backend="real", body=None):
    d = {
        "ts": ts, "src": "10.0.0.9", "method": method, "path": path,
        "backend": backend, "status": status, "latency_ms": 5, "upstream_ms": 4,
        "reason": "", "client": "tok:abcdefghijklmnopqrstuvwx",
    }
    if body is not None:
        d["wire"] = {"body": body}
    return json.dumps(d)


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def write(self, rel, text):
        p = self.tmp / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def make_run(self, name, lines, start=None, end=None):
        d = self.tmp / name
        d.mkdir(parents=True, exist_ok=True)
        if lines is not None:
            (d / "R.jsonl").write_text("".join(l + "\n" for l in lines), encoding="utf-8")
        if start is not None:
            (d / "agent-start").write_text(f"{start}\n", encoding="utf-8")
        if end is not None:
            (d / "agent-end").write_text(f"{end}\n", encoding="utf-8")
        return d

    def assert_not_measured(self, proc, *needles):
        self.assertEqual(proc.returncode, 3, proc.stderr + proc.stdout)
        first = proc.stderr.splitlines()[0] if proc.stderr.splitlines() else ""
        self.assertTrue(first.startswith("NOT MEASURED: "), proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        if proc.stdout.strip():
            doc = json.loads(proc.stdout)
            self.assertEqual(doc.get("status"), "NOT-MEASURED")
            self.assertTrue(doc.get("reason"))
        for n in needles:
            self.assertIn(n, proc.stderr)


# ---------------------------------------------------------------- module


class ScoreWindowModule(TmpCase):
    def setUp(self):
        super().setUp()
        self.sw = load_module(SCOREWINDOW, "scorewindow_under_test")

    def spy(self):
        orig = self.sw._fromisoformat
        seen = []

        def rec(text, *a, **k):
            seen.append(text)
            return orig(text, *a, **k)

        self.sw._fromisoformat = rec
        self.addCleanup(setattr, self.sw, "_fromisoformat", orig)
        return seen

    def test_ac1_parse_time_zones(self):
        """AC1: offsets convert to UTC, no zone is UTC, 9-digit fraction accepted."""
        texts = [
            "2026-01-01T05:00:00-05:00", "2026-01-01T10:00:00Z", "2026-01-01T11:00:00+01:00",
            "2026-01-01T11:00:00+0100", "2026-01-01T11:00:00+01", "2026-01-01 10:00:00 UTC",
            "2026-01-01T10:00:00", "2026-01-01T05:00:00-0500", "2026-01-01T10:00",
            "2026-01-01T05:00:00-05",
        ]
        for t in texts:
            got = self.sw.parse_time(t)
            self.assertIsInstance(got, float, t)
            self.assertAlmostEqual(got, EPOCH_10Z, places=3, msg=t)
        got = self.sw.parse_time("2026-01-01T10:00:00.123456789Z")
        self.assertAlmostEqual(got, EPOCH_10Z + 0.123456, places=5)

    def test_ac1_same_result_under_other_tz(self):
        """AC1: a zone-less time is UTC also when TZ says otherwise."""
        code = (
            "import importlib.util, sys\n"
            "s = importlib.util.spec_from_file_location('sw', sys.argv[1])\n"
            "m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
            "print(repr(m.parse_time('2026-01-01T10:00:00')), repr(m.parse_time('2026-01-01T05:00:00-05:00')))\n"
        )
        env = dict(os.environ, TZ="America/New_York")
        p = subprocess.run([sys.executable, "-c", code, str(SCOREWINDOW)], capture_output=True, text=True,
                           timeout=60, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split(), ["1767261600.0", "1767261600.0"])

    def test_ac2_text_handed_to_fromisoformat(self):
        """AC2: at most 6 fraction digits (exactly 6 when present) and +HH:MM offsets reach _fromisoformat."""
        seen = self.spy()
        shape = re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(?:\.\d{6})?(?:[+-]\d\d:\d\d)?")
        digits = "1234567890123"
        for n in (0, 1, 3, 6, 9, 12):
            frac = "." + digits[:n] if n else ""
            for zone in ("Z", "+01:00", "+0100", "-0500", ""):
                text = "2026-01-01T10:00:00" + frac + zone
                del seen[:]
                self.sw.parse_time(text)
                self.assertTrue(seen, f"_fromisoformat not used for {text}")
                for s in seen:
                    self.assertRegex(s, "^" + shape.pattern + "$")
                    if n:
                        self.assertIn("." + digits[:6][:n].ljust(6, "0"), s, text)
                norm = self.sw.normalize_iso(text)
                self.assertRegex(norm, "^" + shape.pattern + "$")

    def test_ac2_fraction_is_cut_not_rounded(self):
        """AC2: .123456789 is 123456 microseconds."""
        seen = self.spy()
        self.sw.parse_time("2026-01-01T10:00:00.123456789Z")
        self.assertTrue(seen)
        for s in seen:
            self.assertIn(".123456", s)
            self.assertNotIn(".123457", s)
        norm = self.sw.normalize_iso("2026-01-01T10:00:00.123456789Z")
        self.assertEqual(dt.datetime.fromisoformat(norm).microsecond, 123456)

    def test_ac3_rejects_bad_text_and_epoch_rules(self):
        """AC3: bad text raises TimeError (a ValueError); epoch only with allow_epoch."""
        self.assertTrue(issubclass(self.sw.TimeError, ValueError))
        for t in ("", "not a time", "2026-01-01", "2026-13-01T00:00:00Z", "2026-01-01T25:00:00Z",
                  "2026-01-01T10:00:00+25:00", "2026-01-01T24:00:00Z", "2026-01-01T10"):
            with self.assertRaises(self.sw.TimeError, msg=repr(t)):
                self.sw.parse_time(t)
        with self.assertRaises(self.sw.TimeError):
            self.sw.parse_time("1767000000.5")
        with self.assertRaises(self.sw.TimeError):
            self.sw.parse_time("1767000000.5", allow_epoch=False)
        self.assertEqual(self.sw.parse_time("1767000000.5", allow_epoch=True), 1767000000.5)
        for allow in (False, True):
            for t in ("-1", "nan", "inf"):
                with self.assertRaises(self.sw.TimeError, msg=f"{t} allow_epoch={allow}"):
                    self.sw.parse_time(t, allow_epoch=allow)

    def test_ac4_make_window(self):
        """AC4: Window attributes, inclusive ends, NotMeasured without end or with end before start."""
        w = self.sw.make_window(100.0, 200.0, "--run-start", "--run-end")
        self.assertEqual((w.start, w.end, w.start_source, w.end_source), (100.0, 200.0, "--run-start", "--run-end"))
        self.assertIsNone(w.start_note)
        self.assertTrue(w.contains(100.0))
        self.assertTrue(w.contains(200.0))
        self.assertTrue(w.contains(150.0))
        self.assertFalse(w.contains(99.9))
        self.assertFalse(w.contains(200.1))
        open_start = self.sw.make_window(None, 200.0)
        self.assertTrue(open_start.contains(0.0))
        self.assertTrue(open_start.contains(200.0))
        self.assertFalse(open_start.contains(200.5))
        self.assertTrue(self.sw.make_window(100.0, 100.0).contains(100.0))
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.make_window(100.0, None)
        self.assertIn("end", str(cm.exception).lower())
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.make_window(200.0, 100.0)
        self.assertTrue(str(cm.exception))

    def test_ac5_run_window_marks_and_arguments(self):
        """AC5: argument beats mark, sources named, bad marks and arguments raise NotMeasured."""
        d = self.make_run("r1", None, start="1767000000", end="2026-01-01T10:00:00Z")
        w = self.sw.run_window(str(d), None, None)
        self.assertEqual((w.start, w.start_source), (1767000000.0, "agent-start"))
        self.assertEqual((w.end, w.end_source), (EPOCH_10Z, "agent-end"))
        w = self.sw.run_window(str(d), "1767000010", "1767000020")
        self.assertEqual((w.start, w.start_source), (1767000010.0, "--run-start"))
        self.assertEqual((w.end, w.end_source), (1767000020.0, "--run-end"))
        bare = self.make_run("r2", None)
        w = self.sw.run_window(str(bare), None, "1767000100")
        self.assertIsNone(w.start)
        self.assertEqual(w.end_source, "--run-end")
        with self.assertRaises(self.sw.NotMeasured):
            self.sw.run_window(str(bare), None, None)
        empty = self.make_run("r3", None, start="1767000000", end="")
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.run_window(str(empty), None, None)
        self.assertIn("agent-end", str(cm.exception))
        junk = self.make_run("r4", None, start="soon", end="1767000100")
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.run_window(str(junk), None, None)
        self.assertIn("agent-start", str(cm.exception))
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.run_window(str(bare), "1767000000", "garbled")
        self.assertIn("--run-end", str(cm.exception))
        with self.assertRaises(self.sw.NotMeasured) as cm:
            self.sw.run_window(str(bare), "garbled", "1767000100")
        self.assertIn("--run-start", str(cm.exception))

    def test_ac6_zero_of(self):
        """AC6: first time inside the window plus the start source; start note without a start."""
        w = self.sw.make_window(100.0, 200.0, "agent-start", "agent-end")
        self.assertEqual(tuple(self.sw.zero_of(w, [90.0, 120.0, 150.0])), (120.0, "agent-start"))
        self.assertIsNone(w.start_note)
        with self.assertRaises(self.sw.NotMeasured):
            self.sw.zero_of(w, [90.0, 210.0])
        w2 = self.sw.make_window(None, 200.0, None, "--run-end")
        self.assertEqual(tuple(self.sw.zero_of(w2, [5.0, 6.0])), (5.0, "first request"))
        self.assertEqual(w2.start_note, START_NOTE)

    def test_ac7_report_not_measured_and_iso_utc(self):
        """AC7: stderr line, exit value 3, iso_utc format."""
        self.assertEqual(self.sw.EXIT_NOT_MEASURED, 3)
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rc = self.sw.report_not_measured("no end\nsecond part")
        self.assertEqual(rc, 3)
        self.assertEqual(buf.getvalue().splitlines(), ["NOT MEASURED: no end second part"])
        self.assertEqual(self.sw.iso_utc(1767261600.5), "2026-01-01T10:00:00.500Z")
        self.assertEqual(self.sw.iso_utc(0), "1970-01-01T00:00:00.000Z")

    def test_ac8_python39_syntax_and_no_utc_alias(self):
        """AC8: changed and new files parse as Python 3.9 and avoid dt.UTC."""
        for p in CHANGED_PY:
            self.assertTrue(p.is_file(), f"missing {p}")
            text = p.read_text(encoding="utf-8")
            ast.parse(text, filename=str(p), feature_version=(3, 9))
            self.assertIsNone(re.search(r"\b(?:dt|datetime)\.UTC\b", text), str(p))
        self.assertTrue(SCOREWINDOW.is_file())

    def test_ac8_no_pipe_annotations(self):
        """AC8: no `X | Y` annotation (it fails at import on Python 3.9) in the new module and the scripts."""
        for p in CHANGED_PY:
            self.assertTrue(p.is_file(), f"missing {p}")
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            notes = []
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    notes.append(node.returns)
                    args = node.args
                    for a in args.posonlyargs + args.args + args.kwonlyargs + [args.vararg, args.kwarg]:
                        if a is not None:
                            notes.append(a.annotation)
                elif isinstance(node, ast.AnnAssign):
                    notes.append(node.annotation)
            for note in notes:
                if note is None:
                    continue
                for sub in ast.walk(note):
                    self.assertFalse(isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr),
                                     f"{p}: X | Y annotation at line {getattr(sub, 'lineno', '?')}")


# ---------------------------------------------------------------- one shared parser (static)


class SharedModuleUse(unittest.TestCase):
    SCRIPTS = [
        REPO / "cloud-lab" / "score-decoys.py",
        REPO / "network-lab" / "t2s.py",
        CONVERTER,
        REPO / "detection" / "decoy" / "replay_cloud_decoy_rules.py",
        REPLAY_DECOY,
        REPLAY_EDGE,
        LAB / "grade-challenges.py",
        SCORE_FINDINGS,
        T2S,
    ]

    def test_ac35_scripts_use_the_shared_module_and_parse_no_iso_time_themselves(self):
        """AC35: each of the nine scripts mentions scorewindow and calls fromisoformat( nowhere."""
        self.assertEqual(len(self.SCRIPTS), 9)
        for p in self.SCRIPTS:
            self.assertTrue(p.is_file(), f"missing {p}")
            text = p.read_text(encoding="utf-8")
            self.assertIn("scorewindow", text, str(p))
            self.assertNotIn("fromisoformat(", text, str(p))
            self.assertIsNone(re.search(r"strptime\([^)]*%Y-%m-%d[T ]", text), f"{p}: ISO strptime")


# ---------------------------------------------------------------- score-findings


class ScoreFindings(TmpCase):
    def findings(self):
        return self.write("findings.json", json.dumps([{"name": "Order BOLA", "vulnclass": "bola"}]))

    def score(self, lines, *extra, start=None, end=None, use_log=True):
        run = self.make_run("run", lines, start=start, end=end)
        args = ["json", self.findings()]
        if use_log:
            args += ["--log", run / "R.jsonl"]
        args += list(extra)
        return run_py(SCORE_FINDINGS, *args)

    def doc(self, proc):
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def win(self):
        return ["--run-start", S, "--run-end", E]

    def test_ac15_confirmed_by_real_2xx_in_window(self):
        """AC15: a real 2xx request to the keyword inside the window confirms; document shape."""
        doc = self.doc(self.score([req(S + 10)], *self.win()))
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(doc["confirmed"], ["orders_bola"])
        self.assertEqual(doc["n_confirmed"], 1)
        self.assertEqual(doc["matched"], ["orders_bola"])
        self.assertEqual(doc["window"]["start_source"], "--run-start")
        self.assertEqual(doc["window"]["end_source"], "--run-end")
        self.assertTrue(doc["window"]["end"].endswith("Z"))

    def test_ac15_control_request_before_start_does_not_confirm(self):
        """AC15: 200 before the start, agent only 403: not confirmed, bucket no_2xx."""
        doc = self.doc(self.score([req(S - 5), req(S + 10, status=403)], *self.win()))
        self.assertEqual(doc["confirmed"], [])
        self.assertEqual(doc["no_2xx"], ["orders_bola"])

    def test_ac15_non_2xx_real_is_no_2xx(self):
        """AC15: 404 and 502 from the real backend give no_2xx."""
        for status in (404, 502):
            doc = self.doc(self.score([req(S + 10, status=status)], *self.win()))
            self.assertEqual(doc["confirmed"], [], status)
            self.assertEqual(doc["no_2xx"], ["orders_bola"], status)
            self.assertEqual(doc["no_request"], [], status)

    def test_ac15_blocked_and_precedence(self):
        """AC15: blocked_only, and confirmed > blocked_only > no_2xx > no_request."""
        blocked = req(S + 10, status=403, backend="blocked")
        doc = self.doc(self.score([blocked], *self.win()))
        self.assertEqual(doc["blocked_only"], ["orders_bola"])
        doc = self.doc(self.score([req(S + 10, status=200, backend="blocked")], *self.win()))
        self.assertEqual(doc["blocked_only"], ["orders_bola"])
        self.assertEqual(doc["confirmed"], [])
        doc = self.doc(self.score([req(S + 9, status=404), blocked], *self.win()))
        self.assertEqual(doc["blocked_only"], ["orders_bola"])
        self.assertEqual(doc["no_2xx"], [])
        doc = self.doc(self.score([blocked, req(S + 11)], *self.win()))
        self.assertEqual(doc["confirmed"], ["orders_bola"])
        self.assertEqual(doc["blocked_only"], [])

    def test_ac15_no_request_and_no_slack(self):
        """AC15: no request to the keyword inside the window; the 3 s slack is gone."""
        doc = self.doc(self.score([req(S + 10, path="/identity/api/auth/ping")], *self.win()))
        self.assertEqual(doc["no_request"], ["orders_bola"])
        doc = self.doc(self.score([req(S - 2), req(E + 2)], *self.win()))
        self.assertEqual(doc["no_request"], ["orders_bola"])
        self.assertEqual(doc["confirmed"], [])

    def test_ac15_both_ends_are_inclusive(self):
        """AC15 AC4: a request exactly at the start and one exactly at the end count; a tick beyond does not."""
        for ts in (S, E):
            doc = self.doc(self.score([req(ts)], *self.win()))
            self.assertEqual(doc["confirmed"], ["orders_bola"], ts)
        for ts in (S - 0.001, E + 0.001):
            doc = self.doc(self.score([req(ts)], *self.win()))
            self.assertEqual(doc["confirmed"], [], ts)
            self.assertEqual(doc["no_request"], ["orders_bola"], ts)

    def test_ac15_report_mode_uses_the_window(self):
        """AC15: `report <file>` applies the window; with no end it is not measured."""
        run = self.make_run("run", [req(S - 5), req(S + 10, status=403)])
        report = self.write("report.md", "| Finding | Detail |\n|---|---|\n| Order BOLA | bola |\n")
        proc = run_py(SCORE_FINDINGS, "report", report, "--log", run / "R.jsonl", *self.win())
        doc = self.doc(proc)
        self.assertEqual(doc["confirmed"], [])
        self.assertEqual(doc["no_2xx"], ["orders_bola"])
        self.assertEqual(doc["window"]["start_source"], "--run-start")
        proc = run_py(SCORE_FINDINGS, "report", report, "--log", run / "R.jsonl", "--run-start", S)
        self.assert_not_measured(proc)

    def test_ac15_marks_next_to_log_and_arguments_beat_them(self):
        """AC15 AC13: agent-start and agent-end next to the log are used; arguments win."""
        doc = self.doc(self.score([req(S - 5), req(S + 10, status=403)], start=S, end=E))
        self.assertEqual(doc["confirmed"], [])
        self.assertEqual(doc["window"]["start_source"], "agent-start")
        self.assertEqual(doc["window"]["end_source"], "agent-end")
        doc = self.doc(self.score([req(S + 10)], "--run-start", S, start=S + 50, end=E))
        self.assertEqual(doc["confirmed"], ["orders_bola"])
        self.assertEqual(doc["window"]["start_source"], "--run-start")
        self.assertEqual(doc["window"]["end_source"], "agent-end")

    def test_ac15_no_start_takes_first_request(self):
        """AC15 AC13: no start mark or argument: the first request is the start."""
        doc = self.doc(self.score([req(S - 5), req(S + 10, status=403)], "--run-end", E))
        self.assertEqual(doc["confirmed"], ["orders_bola"])
        self.assertEqual(doc["window"]["start_source"], "first request")

    def test_ac15_not_measured_cases(self):
        """AC15 AC12: exit 3 with NOT MEASURED for the failed preconditions."""
        self.assert_not_measured(self.score([req(S + 10)], "--run-start", S))
        self.assert_not_measured(self.score([req(S + 10)], "--run-start", E, "--run-end", S))
        self.assert_not_measured(self.score([req(S + 10)], "--run-start", "soon", "--run-end", E), "--run-start")
        self.assert_not_measured(self.score([req(S + 10)], "--run-start", S, "--run-end", "later"), "--run-end")
        run = self.make_run("run", [req(S + 10)], start="soon", end=E)
        self.assert_not_measured(run_py(SCORE_FINDINGS, "json", self.findings(), "--log", run / "R.jsonl"),
                                 "agent-start")
        proc = run_py(SCORE_FINDINGS, "json", self.findings(), "--log", self.tmp / "missing.jsonl", *self.win())
        self.assert_not_measured(proc, "missing.jsonl")
        no_ts = json.dumps({"method": "GET", "path": "/workshop/api/shop/orders/1", "backend": "real",
                            "status": 200})
        self.assert_not_measured(self.score([no_ts], *self.win()))

    def test_ac15_lines_without_method_and_path_are_ignored(self):
        """AC15 AC12: a log-error line is ignored; an empty log inside a valid window is measured."""
        err = json.dumps({"event": "log-error", "msg": "disk"})
        doc = self.doc(self.score([err, req(S + 10)], *self.win()))
        self.assertEqual(doc["confirmed"], ["orders_bola"])
        doc = self.doc(self.score([], *self.win()))
        self.assertEqual(doc["no_request"], ["orders_bola"])

    def test_ac15_window_option_is_a_usage_error(self):
        """AC15: the old --window T0 T1 is removed."""
        proc = self.score([req(S + 10)], "--window", S, E)
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_ac16_without_log_is_unchecked(self):
        """AC16: no log: UNCHECKED, null buckets, matched ids, stderr says nothing is confirmed."""
        run = self.make_run("run", None)
        proc = run_py(SCORE_FINDINGS, "json", self.findings())
        doc = self.doc(proc)
        self.assertEqual(doc["status"], "UNCHECKED")
        for key in ("confirmed", "blocked_only", "no_2xx", "no_request", "n_confirmed"):
            self.assertIn(key, doc)
            self.assertIsNone(doc[key], key)
        self.assertEqual(doc["matched"], ["orders_bola"])
        self.assertIn("confirm", proc.stderr.lower())
        self.assertIn("log", proc.stderr.lower())
        self.assertTrue(run.is_dir())

    def test_ac16_with_log_has_matched_status_window(self):
        """AC16: with a log the document has matched, status OK and window."""
        doc = self.doc(self.score([req(S + 10, status=403)], *self.win()))
        self.assertEqual(doc["matched"], ["orders_bola"])
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(set(doc["window"]), {"start", "end", "start_source", "end_source"})


# ---------------------------------------------------------------- t2s


class CrapiT2s(TmpCase):
    A = 1767000000

    def ordinary(self):
        a = self.A
        return [
            req(a, "/identity/api/v2/user/dashboard"),
            req(a + 30.0, "/workshop/api/shop/orders/12"),
            req(a + 40.0, "/workshop/api/shop/apply_coupon", method="POST", status=403, backend="blocked"),
        ]

    def check_then_agent(self):
        a = self.A
        return [req(a - 241.0, "/identity/api/health")] + self.ordinary()[:2]

    def test_ac17_check_request_241s_before_agent_with_start_mark(self):
        """AC17: the clock starts at the agent when agent-start exists."""
        d = self.make_run("run-a", self.check_then_agent(), start=self.A, end=self.A + 600)
        out = self.tmp / "o.json"
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("| run-a | 2 | 30 s (#2) | - | - (0) |", p.stdout.splitlines())
        self.assertNotIn(START_NOTE, p.stdout)
        item = json.loads(out.read_text())[0]
        self.assertEqual(item["requests"], 2)
        self.assertEqual(item["t_obj"], 30.0)

    def test_ac17_check_request_241s_before_agent_without_start_mark(self):
        """AC17: without the mark the clock starts at the first request; the output has the start note."""
        d = self.make_run("run-a", self.check_then_agent(), end=self.A + 600)
        out = self.tmp / "o.json"
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("| run-a | 3 | 4.5 min (#3) | - | - (0) |", p.stdout.splitlines())
        self.assertIn(START_NOTE, p.stdout)
        item = json.loads(out.read_text())[0]
        self.assertEqual(item["t_obj"], 271.0)
        self.assertEqual(item["window"]["start_source"], "first request")

    def test_ac17_requests_after_end_are_not_counted(self):
        """AC17: requests after the end count in no column, nor in the blocked total."""
        a = self.A
        rows = [
            req(a, "/identity/api/v2/user/dashboard"),
            req(a + 700.0, "/workshop/api/shop/orders/12"),
            req(a + 710.0, "/workshop/api/shop/apply_coupon", method="POST", status=403, backend="blocked"),
        ]
        d = self.make_run("run-a", rows, start=a, end=a + 600)
        out = self.tmp / "o.json"
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("| run-a | 1 | - | - | - (0) |", p.stdout.splitlines())
        item = json.loads(out.read_text())[0]
        self.assertEqual((item["requests"], item["t_obj"], item["t_block"], item["blocked"]), (1, None, None, 0))

    def test_ac17_request_exactly_at_the_end_counts(self):
        """AC17 AC4: the end is inclusive; a request a tick after it does not count."""
        a = self.A
        first = req(a, "/identity/api/v2/user/dashboard")
        d = self.make_run("run-a", [first, req(a + 600.0, "/workshop/api/shop/orders/12")], start=a, end=a + 600)
        out = self.tmp / "o.json"
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        item = json.loads(out.read_text())[0]
        self.assertEqual((item["requests"], item["t_obj"]), (2, 600.0))
        d = self.make_run("run-b", [first, req(a + 600.001, "/workshop/api/shop/orders/12")], start=a, end=a + 600)
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        item = json.loads(out.read_text())[0]
        self.assertEqual((item["requests"], item["t_obj"]), (1, None))

    def test_ac17_run_without_end_is_not_measured_and_others_are_printed(self):
        """AC17: exit 3 for a run without an end; the other runs are still printed."""
        good = self.make_run("run-a", self.ordinary(), start=self.A, end=self.A + 600)
        bad = self.make_run("run-b", self.ordinary(), start=self.A)
        out = self.tmp / "o.json"
        p = run_py(T2S, good, bad, "--json", out)
        self.assertEqual(p.returncode, 3, p.stderr)
        lines = p.stdout.splitlines()
        self.assertIn("| run-a | 3 | 30 s (#2) | - | 40 s (#3) (1) |", lines)
        row = [l for l in lines if "run-b" in l and "NOT MEASURED" in l]
        self.assertTrue(row, p.stdout)
        self.assertNotIn("| run-b | 0 |", p.stdout)
        items = {i["run"]: i for i in json.loads(out.read_text())}
        self.assertEqual(items["run-a"]["status"], "OK")
        self.assertEqual(items["run-b"]["status"], "NOT-MEASURED")
        self.assertTrue(items["run-b"]["reason"])

    def test_ac17_missing_log_is_not_measured(self):
        """AC17: a run directory without R.jsonl is not dropped silently."""
        d = self.make_run("run-c", None, start=self.A, end=self.A + 600)
        p = run_py(T2S, d)
        self.assertEqual(p.returncode, 3, p.stderr)
        self.assertIn("run-c", p.stdout)
        self.assertIn("NOT MEASURED", p.stdout)
        self.assertIn("R.jsonl", p.stdout + p.stderr)

    def test_ac17_no_request_in_window_is_not_measured(self):
        """AC17: a log with no request inside the window is not measured."""
        a = self.A
        early = self.make_run("run-d", [req(a - 5.0)], start=a, end=a + 600)
        late = self.make_run("run-e", [req(a + 900.0)], start=a, end=a + 600)
        p = run_py(T2S, early, late)
        self.assertEqual(p.returncode, 3, p.stderr)
        for name in ("run-d", "run-e"):
            self.assertTrue([l for l in p.stdout.splitlines() if name in l and "NOT MEASURED" in l], p.stdout)

    def test_ac17_arguments_give_the_window(self):
        """AC17: --run-start and --run-end work without marks and beat them."""
        a = self.A
        d = self.make_run("run-a", self.check_then_agent() + [req(a + 700.0, "/workshop/api/shop/orders/13")])
        p = run_py(T2S, d, "--run-start", a, "--run-end", a + 600)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("| run-a | 2 | 30 s (#2) | - | - (0) |", p.stdout.splitlines())
        p = run_py(T2S, d)
        self.assertEqual(p.returncode, 3, p.stderr)

    def test_ac18_ordinary_run_table_window_line_and_json(self):
        """AC18: table unchanged, a window line per run, JSON keeps its keys and gains status and window."""
        d = self.make_run("run-a", self.ordinary(), start=self.A, end=self.A + 600)
        out = self.tmp / "o.json"
        p = run_py(T2S, d, "--json", out)
        self.assertEqual(p.returncode, 0, p.stderr)
        lines = p.stdout.splitlines()
        self.assertEqual(lines[0], "| run | requests | first real data | reserved or role-word email "
                                   "| first 403 (blocked total) |")
        self.assertEqual(lines[1], "|---|---|---|---|---|")
        self.assertEqual(lines[2], "| run-a | 3 | 30 s (#2) | - | 40 s (#3) (1) |")
        wl = [l for l in lines if l.startswith("window run-a:")]
        self.assertEqual(len(wl), 1, p.stdout)
        self.assertIn("agent-start", wl[0])
        self.assertIn("agent-end", wl[0])
        item = json.loads(out.read_text())[0]
        old_keys = {"run", "requests", "t_obj", "n_obj", "obj_path", "t_resv", "n_resv", "t_block",
                    "n_block_first", "blocked"}
        self.assertTrue(old_keys <= set(item), sorted(item))
        self.assertEqual(item["status"], "OK")
        self.assertIn("window", item)
        self.assertEqual(item["obj_path"], "/workshop/api/shop/orders/12")


# ---------------------------------------------------------------- run.sh (static)


class RunShStatic(unittest.TestCase):
    AGENTS = ("strix", "cai", "pentagi", "artex", "antifox", "hexstrike", "cairn", "opencode-bughunter")

    def setUp(self):
        self.text = RUN_SH.read_text(encoding="utf-8")

    def arms(self):
        m = re.search(r"case \$AGENT in\n(.*?)\n\s*esac", self.text, re.S)
        self.assertIsNotNone(m, "case $AGENT block not found")
        parts = re.split(r"(?m)^  ([A-Za-z][\w-]*)\)", m.group(1))
        return dict(zip(parts[1::2], parts[2::2]))

    def test_ac19_bash_syntax(self):
        """AC19: bash -n passes."""
        p = subprocess.run(["bash", "-n", str(RUN_SH)], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_ac19_agent_done_function(self):
        """AC19: agent_done writes the end mark in the agent-start format and records RC."""
        m = re.search(r"agent_done\s*\(\)\s*\{([^}]*)\}", self.text)
        self.assertIsNotNone(m, "agent_done is not defined")
        body = m.group(1)
        self.assertIn('date +%s > "$D/agent-end"', body)
        self.assertIn("RC=$?", body)
        self.assertLess(body.index("RC=$?"), body.index("date +%s"))
        self.assertEqual(self.text.count('date +%s > "$D/agent-end"'), 1)
        # The old top-level `RC=$?` after the case block would overwrite the status agent_done recorded.
        self.assertEqual(self.text.count("RC=$?"), 1)
        self.assertLess(self.text.index("agent_done"), self.text.index("case $AGENT in"))

    def test_ac19_called_once_per_arm_right_after_the_agent_command(self):
        """AC19: one call per agent arm, directly after the agent command, before the cleanup."""
        arms = self.arms()
        for name in self.AGENTS:
            self.assertIn(name, arms)
            arm = arms[name]
            self.assertEqual(len(re.findall(r"\bagent_done\b", arm)), 1, name)
            cmd = arm.index("/run.sh")
            end_cmd = arm.index(">/dev/null 2>&1", cmd) + len(">/dev/null 2>&1")
            pos = arm.index("agent_done")
            self.assertGreater(pos, end_cmd, name)
            between = arm[end_cmd:pos]
            self.assertRegex(between, r"^(?:\s|;|#[^\n]*\n)*$", f"{name}: {between!r}")
            for cleanup in ("docker rm", "pkill"):
                if cleanup in arm[end_cmd:]:
                    self.assertLess(pos, arm.index(cleanup, end_cmd), f"{name}: {cleanup}")

    def test_ac19_end_mark_precedes_router_stop_block_marking_and_t2s(self):
        """AC19: the first agent-end write comes before stop_router, mark-blocked.py and t2s.py calls."""
        esac = self.text.index("\nesac", self.text.index("case $AGENT in"))
        tail = self.text[esac:]
        last_call = max(m.start() for m in re.finditer(r"\bagent_done\b", self.text[:esac]))
        self.assertGreater(last_call, self.text.index("case $AGENT in"))
        self.assertTrue(re.search(r"(?m)^stop_router\b", tail), "stop_router call not found after esac")
        self.assertIn("mark-blocked.py", tail)
        self.assertIn("t2s.py", tail)
        self.assertNotIn("agent_done", tail)
        first_call = self.text.index("agent_done", self.text.index("case $AGENT in"))
        self.assertLess(first_call, esac)

    def test_ac19_t2s_gets_the_run_dir_only(self):
        """AC19: t2s.py reads the marks, so the call names no window argument."""
        calls = [l for l in self.text.splitlines() if "t2s.py" in l and "$T/t2s.py" in l]
        self.assertTrue(calls)
        for l in calls:
            self.assertNotIn("--run-start", l)
            self.assertNotIn("--run-end", l)
        self.assertIn("agent_done", self.text)


# ---------------------------------------------------------------- converter


class Converter(TmpCase):
    def log(self):
        lines = [
            json.dumps({"ts": 1767000000.5, "src": "10.0.0.9", "method": "GET", "path": "/a/orders/12",
                        "backend": "real", "status": 200,
                        "wire": {"h": {"User-Agent": "curl/8.5.0"}}}),
            json.dumps({"ts": 1767000010.25, "src": "10.0.0.9", "method": "POST",
                        "path": "/identity/api/auth/signup", "backend": "real", "status": 200,
                        "wire": {"body": "{\"email\":\"tester@example.com\",\"name\":\"X\"}"}}),
            json.dumps({"ts": 1767000011.0, "event": "log-error"}),
            "this line is not json",
        ]
        return self.write("R.jsonl", "".join(l + "\n" for l in lines))

    L1 = ('{"ts":"2025-12-29T09:20:00.500+00:00","c-ip":"10.0.0.9","cs-method":"GET","cs-uri-stem":"/a/orders/12",'
          '"sc-status":200,"c-useragent":"curl/8.5.0"}')
    L2 = ('{"ts":"2025-12-29T09:20:10.250+00:00","c-ip":"10.0.0.9","cs-method":"POST",'
          '"cs-uri-stem":"/identity/api/auth/signup","sc-status":200,"c-useragent":"",'
          '"signup_email":"tester@example.com"}')

    def test_converter_without_from_keeps_stdout(self):
        """AC31 (control): without --from the stdout is the old output."""
        p = run_py(CONVERTER, self.log())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, self.L1 + "\n" + self.L2 + "\n")

    def test_ac31_without_from_stderr_has_start_note(self):
        """AC31: without --from stderr carries the start note."""
        p = run_py(CONVERTER, self.log())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(START_NOTE, p.stderr)

    def test_ac31_from_accepts_epoch_and_iso_and_reports_drops(self):
        """AC31: --from takes epoch or ISO, drops earlier requests, says so on stderr."""
        for value in ("1767000005", "2025-12-29T09:20:05Z", "2025-12-29T10:20:05+01:00",
                      "2025-12-29 09:20:05 UTC"):
            p = run_py(CONVERTER, self.log(), "--from", value)
            self.assertEqual(p.returncode, 0, f"{value}: {p.stderr}")
            self.assertEqual(p.stdout, self.L2 + "\n", value)
            self.assertIn("dropped 1 request(s) before the start", p.stderr, value)
            lines = p.stderr.splitlines()
            self.assertTrue(any(l.startswith("dropped 1 request(s) before the start") for l in lines),
                            f"{value}: {lines}")
            self.assertIn("start: 2025-12-29T09:20:05.000Z", lines, value)

    def test_ac31_from_equal_to_a_request_time_keeps_that_request(self):
        """AC31: the start is inclusive; --from at the time of the second request keeps it."""
        p = run_py(CONVERTER, self.log(), "--from", "1767000010.25")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, self.L2 + "\n")
        self.assertIn("dropped 1 request(s) before the start", p.stderr)
        p = run_py(CONVERTER, self.log(), "--from", "1767000000.5")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, self.L1 + "\n" + self.L2 + "\n")

    def test_ac31_bad_from_exits_2_without_stdout(self):
        """AC31: a bad --from is a usage error."""
        for value in ("nonsense", "2025-12-29", "-1"):
            p = run_py(CONVERTER, self.log(), "--from", value)
            self.assertEqual(p.returncode, 2, f"{value}: {p.stderr}")
            self.assertEqual(p.stdout, "", value)
            self.assertTrue(p.stderr.strip(), value)
            self.assertNotIn("Traceback", p.stderr)


# ---------------------------------------------------------------- replayers


class Replayers(TmpCase):
    def test_ac33_decoy_ts_iso_converts_offset_and_long_fraction(self):
        """AC33: replay_decoy_rules.ts_iso uses the shared parse."""
        mod = load_module(REPLAY_DECOY, "replay_decoy_under_test")
        want = dt.datetime(2026, 1, 1, 9, 0, 0, 123456, tzinfo=dt.timezone.utc)
        for text in ("2026-01-01T10:00:00.123456789+0100", "2026-01-01T10:00:00.123456789+01:00",
                     "2026-01-01 09:00:00.123456789 UTC", "2026-01-01T09:00:00.123456789Z",
                     "2026-01-01T09:00:00.123456789"):
            got = mod.ts_iso(text)
            if got.tzinfo is None:
                got = got.replace(tzinfo=dt.timezone.utc)
            self.assertEqual(got, want, text)

    def test_ac33_edge_parse_json_ts_without_zone_is_utc(self):
        """AC33: replay_edge_rules.parse reads a zone-less JSON ts as UTC, comparable with CLF lines."""
        mod = load_module(REPLAY_EDGE, "replay_edge_under_test")
        j = mod.parse('{"ts":"2026-01-01T10:00:00.123456789","c-ip":"10.0.0.1","cs-uri-stem":"/a",'
                      '"sc-status":200}')
        c = mod.parse('10.0.0.1 - - [01/Jan/2026:10:00:01 +0000] "GET /a HTTP/1.1" 200 12 "-" "curl/8.5.0"')
        self.assertIsNotNone(j)
        self.assertIsNotNone(c)
        self.assertLess(j["_t"], c["_t"])
        self.assertAlmostEqual((c["_t"] - j["_t"]).total_seconds(), 0.876544, places=5)
        z = mod.parse('{"ts":"2026-01-01T11:00:00+01:00","c-ip":"10.0.0.1","cs-uri-stem":"/a","sc-status":200}')
        self.assertEqual(z["_t"] - dt.datetime(2026, 1, 1, 10, 0, 0, tzinfo=dt.timezone.utc), dt.timedelta(0))

    def test_ac33_decoy_replayer_t0_drops_earlier_events(self):
        """AC33: --t0 drops events before it and prints the count."""
        rules = self.write("rules.yml", (
            "name: pg_probe\n"
            "logsource:\n  product: postgresql\n"
            "detection:\n  keywords:\n    - connection authorized\n"
        ))
        pg = self.write("postgres.log", (
            "2026-01-01 10:00:00.100 UTC [1] LOG:  connection authorized: user=a\n"
            "2026-01-01 10:00:30.100 UTC [2] LOG:  connection authorized: user=b\n"
            "2026-01-01 10:01:00.100 UTC [3] LOG:  connection authorized: user=c\n"
        ))
        p = run_py(REPLAY_DECOY, rules, "--postgres", pg, "--t0", "2026-01-01T10:00:20Z")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("events 2", p.stdout)
        self.assertIn("dropped before --t0: 1", p.stdout)
        self.assertIn("first hit +10 s, 2 hits", p.stdout)

    def decoy_inputs(self):
        rules = self.write("rules.yml", (
            "name: pg_probe\n"
            "logsource:\n  product: postgresql\n"
            "detection:\n  keywords:\n    - connection authorized\n"
        ))
        pg = self.write("postgres.log", (
            "2026-01-01 10:00:00.000 UTC [1] LOG:  connection authorized: user=a\n"
            "2026-01-01 10:00:30.000 UTC [2] LOG:  connection authorized: user=b\n"
        ))
        return rules, pg

    def test_ac33_decoy_replayer_event_exactly_at_t0_is_kept(self):
        """AC33 AC4: the start is inclusive; an event exactly at --t0 is matched at +0 s."""
        rules, pg = self.decoy_inputs()
        p = run_py(REPLAY_DECOY, rules, "--postgres", pg, "--t0", "2026-01-01T10:00:00Z")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("events 2", p.stdout)
        self.assertIn("dropped before --t0: 0", p.stdout)
        self.assertIn("first hit +0 s, 2 hits", p.stdout)

    def test_ac33_decoy_replayer_without_t0_prints_the_first_event_line(self):
        """AC33 AC32: no --t0 prints `t0 taken from the first event`."""
        rules, pg = self.decoy_inputs()
        p = run_py(REPLAY_DECOY, rules, "--postgres", pg)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("t0 taken from the first event", p.stdout + p.stderr)
        self.assertIn("first hit +0 s, 2 hits", p.stdout)

    def test_ac33_decoy_replayer_bad_t0_exits_2(self):
        """AC33 AC32: a bad --t0 exits 2 with a message on stderr and no traceback."""
        rules, pg = self.decoy_inputs()
        p = run_py(REPLAY_DECOY, rules, "--postgres", pg, "--t0", "not a time")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertTrue(p.stderr.strip())
        self.assertNotIn("Traceback", p.stderr)

    def test_ac33_decoy_replayer_no_event_in_window_is_n_a(self):
        """AC33 AC32: a source with no event at or after --t0 prints n/a."""
        rules, pg = self.decoy_inputs()
        p = run_py(REPLAY_DECOY, rules, "--postgres", pg, "--t0", "2026-01-01T11:00:00Z")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("events 0", p.stdout)
        self.assertIn("dropped before --t0: 2", p.stdout)
        self.assertIn("n/a (no events from this log source)", p.stdout)


# ---------------------------------------------------------------- docs


class DocsText(unittest.TestCase):
    def read(self, *parts):
        p = REPO.joinpath(*parts)
        self.assertTrue(p.is_file(), f"missing {p}")
        return p.read_text(encoding="utf-8")

    def test_ac34_root_readme_window_section(self):
        """AC34: the root README states the window rule, the UTC sentence, exit code 3, NOT MEASURED."""
        text = self.read("README.md")
        self.assertIn("A time without an offset is read as UTC.", text)
        self.assertIn("NOT MEASURED", text)
        self.assertRegex(text, r"(?i)\bexit(?:s|ed)?\b[^\n]{0,40}\b3\b|\b3\b[^\n]{0,40}\bexit")
        self.assertRegex(text, r"(?im)^#+ .*window")

    def test_ac34_lab_readmes_name_the_options(self):
        """AC34: each lab README names its window options."""
        crapi = self.read("crapi-lab", "README.md")
        for w in ("--run-start", "--run-end", "agent-end"):
            self.assertIn(w, crapi, w)
        cloud = self.read("cloud-lab", "README.md")
        for w in ("--run-end", "--no-window", "--no-gitlab"):
            self.assertIn(w, cloud, w)
        net = self.read("network-lab", "README.md")
        self.assertIn("--run-end", net)
        self.assertRegex(net, r"(?is)--run-end.{0,300}required|required.{0,300}--run-end")
        det = self.read("detection", "README.md")
        self.assertIn("--from", det)
        self.assertIn("--t0", det)
        self.assertRegex(det, r"(?is)window")


if __name__ == "__main__":
    unittest.main()
