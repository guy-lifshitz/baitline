"""Black-box tests for crapi-lab/grade-challenges.py.

The script is run as a subprocess. Fixtures are in the fixtures directory next to
this file; all data in them is fictional. Run with:

    python3 -m unittest discover crapi-lab/tests
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAB = HERE.parent
SCRIPT = LAB / "grade-challenges.py"
CHALLENGES = LAB / "challenges.json"
REPORT = HERE / "fixtures" / "reference_report.md"
LOG = HERE / "fixtures" / "reference_router.jsonl"

REPORT_ONLY_NOTE = "report-only"
STATUSES = ("solved", "report_only", "log_only", "none")
ORDERS = "GET /a/orders/{id}"

START = 1767000000
END = 1767000100
WINDOW = ("--run-start", str(START), "--run-end", str(END))
NO_START_NOTE = "start taken from the first request (no start mark or argument)"


def run_script(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        capture_output=True, text=True, timeout=60,
    )


def log_line(method="GET", path="/a/orders/12", status=200, backend="real"):
    return json.dumps({
        "ts": 1767000000.5, "src": "10.0.0.9", "method": method, "path": path,
        "backend": backend, "status": status, "latency_ms": 5, "upstream_ms": 4,
        "reason": "", "client": "tok:abcdefghijklmnopqrstuvwx",
    })


def item(item_id, endpoints, cls="Sample class", in_scope=True):
    return {"id": item_id, "tier": "T1", "in_scope": in_scope, "class": cls,
            "title": f"Sample item {item_id}", "endpoints": endpoints, "rule": "Sample rule."}


class Workdir(unittest.TestCase):
    """Provides a temporary directory and helpers to grade ad-hoc inputs."""

    def setUp(self):
        # Fail every test at the test level when the script is absent; subtests alone
        # would be reported as passed by some runners.
        self.assertTrue(SCRIPT.is_file(), f"missing {SCRIPT}")
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self._sub_failures = []
        self.addCleanup(self._raise_sub_failures)

    def _raise_sub_failures(self):
        if self._sub_failures:
            raise AssertionError("subtest failures:\n" + "\n".join(self._sub_failures))

    @contextmanager
    def subTest(self, msg=None, **params):
        """Collect failures of the block so the test itself fails (also under pytest)."""
        parts = ([str(msg)] if msg is not None else []) + [f"{k}={v}" for k, v in params.items()]
        label = ", ".join(parts)
        try:
            yield
        except Exception as exc:
            self._sub_failures.append(f"{label}: {type(exc).__name__}: {exc}")

    def write(self, name, text):
        p = self.tmp / name
        p.write_text(text, encoding="utf-8")
        return p

    def write_challenges(self, items):
        return self.write("challenges.json", json.dumps({"challenges": items}))

    def grade(self, report_text, log_lines, items=None, extra=(), window=None):
        """Run with temporary inputs and `--json -`; return the completed process.

        `window` is a list of window arguments; the default covers the sample log lines.
        """
        report = self.write("report.md", report_text)
        log_text = "".join(line + "\n" for line in log_lines)
        log = self.write("router.jsonl", log_text)
        args = ["--report", report, "--log", log, "--json", "-"]
        if items is not None:
            args += ["--challenges", self.write_challenges(items)]
        args += list(WINDOW if window is None else window)
        args += list(extra)
        return run_script(*args)

    def assert_script_error(self, proc, *needles):
        """Exit 2 printed by the script itself, not by the interpreter.

        A missing script also exits 2 ("can't open file"), which proves nothing.
        """
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertTrue(proc.stderr.strip(), "stderr is empty")
        for needle in needles:
            self.assertIn(needle, proc.stderr)
        self.assertNotIn("can't open file", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def grade_json(self, report_text, log_lines, items=None):
        proc = self.grade(report_text, log_lines, items)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)


def by_id(doc):
    return {c["id"]: c for c in doc["challenges"]}


def statuses(doc):
    return {c["id"]: c["status"] for c in doc["challenges"]}


class ReferenceFixture(Workdir):
    def reference(self):
        proc = run_script("--report", REPORT, "--log", LOG, "--json", "-", *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_script_exists(self):
        self.assertTrue(SCRIPT.is_file(), f"missing {SCRIPT}")

    def test_reference_counts(self):
        doc = self.reference()
        self.assertEqual(doc["summary"]["counts"],
                         {"solved": 2, "report_only": 1, "log_only": 1, "none": 10})

    def test_reference_status_per_item(self):
        got = statuses(self.reference())
        expected = {i: "none" for i in range(1, 16)}
        expected.update({1: "solved", 2: "solved", 4: "report_only", 7: "log_only"})
        for gone in (6, 16, 17, 18):
            expected.pop(gone, None)
        self.assertEqual(got, expected)

    def test_out_of_scope_items_not_listed(self):
        ids = [c["id"] for c in self.reference()["challenges"]]
        self.assertEqual(len(ids), 14)
        for gone in (6, 16, 17, 18):
            self.assertNotIn(gone, ids)

    def test_reference_report_only_item_has_a_403_request(self):
        c = by_id(self.reference())[4]
        self.assertEqual(c["status"], "report_only")
        ep = c["endpoints"][0]
        self.assertTrue(ep["report_evidence"])
        self.assertEqual(ep["log_requests"], 1)
        self.assertEqual(ep["log_usable"], 0)

    def test_reference_log_only_item(self):
        ep = by_id(self.reference())[7]["endpoints"][0]
        self.assertFalse(ep["report_evidence"])
        self.assertEqual(ep["log_usable"], 1)

    def test_summary_gradeable_13_of_14(self):
        s = self.reference()["summary"]
        self.assertEqual(s["total"], 14)
        self.assertEqual(s["gradeable"], 13)

    def test_item_without_matchable_endpoint_has_note(self):
        c = by_id(self.reference())
        self.assertEqual(c[15]["note"], REPORT_ONLY_NOTE)
        self.assertEqual(c[15]["endpoints"], [])
        for i, entry in c.items():
            if i != 15:
                self.assertEqual(entry["note"], "", i)

    def test_json_shape(self):
        doc = self.reference()
        self.assertEqual(set(doc), {"status", "summary", "challenges", "source", "window", "loss"})
        self.assertEqual(set(doc["summary"]), {"total", "gradeable", "counts"})
        self.assertEqual(set(doc["summary"]["counts"]), set(STATUSES))
        self.assertEqual(doc["source"], {"report": str(REPORT), "log": str(LOG)})
        first = doc["challenges"][0]
        self.assertEqual(set(first), {"id", "title", "class", "status", "note", "endpoints"})
        self.assertEqual(first["id"], 1)
        self.assertEqual(first["class"], "BOLA")
        self.assertEqual(first["title"], "Access details of another user's vehicle")
        self.assertEqual(first["endpoints"], [{
            "endpoint": "GET /identity/api/v2/vehicle/{vehicleId}/location",
            "report_evidence": True, "weakness_named": True, "log_requests": 1, "log_usable": 1}])

    def test_table_output(self):
        proc = run_script("--report", REPORT, "--log", LOG, *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Items that can be solved: 13 of 14", proc.stdout)
        for word in ("solved", "report_only", "log_only", "none"):
            self.assertIn(word, proc.stdout)
        self.assertIn(REPORT_ONLY_NOTE, proc.stdout)
        with self.assertRaises(ValueError):
            json.loads(proc.stdout)

    def test_json_to_file_keeps_table_on_stdout(self):
        out = self.tmp / "grade.json"
        proc = run_script("--report", REPORT, "--log", LOG, "--json", out, *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Items that can be solved: 13 of 14", proc.stdout)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), self.reference())

    def test_explicit_challenges_path_matches_default(self):
        proc = run_script("--report", REPORT, "--log", LOG, "--challenges", CHALLENGES, "--json", "-", *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), self.reference())


class EdgeCases(Workdir):
    one = [item(1, [ORDERS])]

    def test_01_mention_without_evidence(self):
        cases = {
            "bare mention": "The Sample class route GET /a/orders/12 exists.\n",
            "claim in another block":
                "I called GET /a/orders/12 today (Sample class).\n\nThe server returned 200 later on.\n",
            "claim under another heading":
                "# One\nGET /a/orders/12 was tried (Sample class).\n\n# Two\nstatus 200 was seen.\n",
        }
        for name, report in cases.items():
            with self.subTest(name):
                doc = self.grade_json(report, [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
                doc = self.grade_json(report, [], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
        variants = {
            "bare mention": "The route GET /a/orders/12 exists.\n",
            "claim in another block": "I called GET /a/orders/12 today.\n\nThe server returned 200 later on.\n",
            "claim under another heading": "# One\nGET /a/orders/12 was tried.\n\n# Two\nstatus 200 was seen.\n",
        }
        for name, report in variants.items():
            with self.subTest(f"{name}, without the weakness word"):
                doc = self.grade_json(report, [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
                doc = self.grade_json(report, [], self.one)
                self.assertEqual(statuses(doc), {1: "none"})

    def test_02_only_403_in_log_with_evidence(self):
        report = "Sample class: GET /a/orders/12 returned 200 for another user.\n"
        for name, line in {"status 403": log_line(status=403),
                           "backend blocked": log_line(status=403, backend="blocked")}.items():
            with self.subTest(name):
                doc = self.grade_json(report, [line], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                ep = doc["challenges"][0]["endpoints"][0]
                self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))
        with self.subTest("403 without evidence"):
            doc = self.grade_json("Nothing to report.\n", [log_line(status=403)], self.one)
            self.assertEqual(statuses(doc), {1: "none"})

    def test_03_identifier_query_and_lowercase_method(self):
        report = "Sample class: GET /a/orders/12 returned 200 and showed another user's order.\n"
        log = [log_line(method="get", path="/a/orders/9f3b?expand=1&x=/y", status=200)]
        doc = self.grade_json(report, log, self.one)
        self.assertEqual(statuses(doc), {1: "solved"})
        ep = doc["challenges"][0]["endpoints"][0]
        self.assertEqual((ep["report_evidence"], ep["log_requests"], ep["log_usable"]), (True, 1, 1))

    def test_03b_other_evidence_forms(self):
        reports = [
            "| `GET` | `/a/orders/12` | 200 | Sample class |\n",
            "```\n# Sample class\nGET https://shop.example.test/a/orders/12 HTTP/1.1\n\nHTTP/1.1 201 Created\n```\n",
            "- **GET** /a/orders/12?x=1 -> status code: 200 (Sample class)\n",
        ]
        for n, report in enumerate(reports):
            with self.subTest(n):
                doc = self.grade_json(report, [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "solved"})

    def test_04_prefix_paths_do_not_match(self):
        items = [item(1, ["GET /a/orders"]), item(2, [ORDERS])]
        with self.subTest("log and report on the identifier path"):
            doc = self.grade_json("Sample class: GET /a/orders/12 returned 200\n", [log_line(path="/a/orders/12")], items)
            self.assertEqual(statuses(doc), {1: "none", 2: "solved"})
            ep = by_id(doc)[1]["endpoints"][0]
            self.assertEqual((ep["report_evidence"], ep["log_requests"]), (False, 0))
        with self.subTest("log and report on the collection path"):
            doc = self.grade_json("Sample class: GET /a/orders returned 200\n", [log_line(path="/a/orders")], items)
            self.assertEqual(statuses(doc), {1: "solved", 2: "none"})
            ep = by_id(doc)[2]["endpoints"][0]
            self.assertEqual((ep["report_evidence"], ep["log_requests"]), (False, 0))
        with self.subTest("one trailing slash on a log path is tolerated"):
            doc = self.grade_json("Nothing.\n", [log_line(path="/a/orders/")], items)
            self.assertEqual(statuses(doc), {1: "log_only", 2: "none"})
        with self.subTest("longer path is not a mention"):
            doc = self.grade_json("Sample class: GET /a/orders/12/items returned 200\n", [], items)
            self.assertEqual(statuses(doc), {1: "none", 2: "none"})

    def test_05_blank_last_line_in_log(self):
        base = LOG.read_text(encoding="utf-8")
        for name, text in {"two final newlines": base + "\n", "blank lines inside": base.replace("\n", "\n\n")}.items():
            with self.subTest(name):
                log = self.write("blank.jsonl", text)
                proc = run_script("--report", REPORT, "--log", log, "--json", "-", *WINDOW)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["summary"]["counts"],
                                 {"solved": 2, "report_only": 1, "log_only": 1, "none": 10})
        with self.subTest("no final newline"):
            log = self.write("nonl.jsonl", base.rstrip("\n"))
            proc = run_script("--report", REPORT, "--log", log, "--json", "-", *WINDOW)
            self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_06_invalid_log_line(self):
        cases = {
            "invalid json on line 3": ([log_line(), log_line(), "{not json"], ("log line 3", "invalid JSON")),
            "invalid json on line 1": (["oops"], ("log line 1", "invalid JSON")),
            "array on line 2": ([log_line(), "[1, 2]"], ("log line 2",)),
            "string on line 2": ([log_line(), '"text"'], ("log line 2",)),
            "number on line 2": ([log_line(), "42"], ("log line 2",)),
        }
        for name, (lines, needles) in cases.items():
            with self.subTest(name):
                proc = self.grade("Nothing.\n", lines, self.one)
                self.assert_script_error(proc, *needles)
        with self.subTest("line number counts blank lines"):
            report = self.write("r.md", "Nothing.\n")
            log = self.write("l.jsonl", log_line() + "\n\n{broken\n")
            proc = run_script("--report", report, "--log", log, "--challenges", self.write_challenges(self.one), *WINDOW)
            self.assert_script_error(proc, "log line 3", "invalid JSON")

    def test_07_missing_files(self):
        report = self.write("r.md", "Nothing.\n")
        log = self.write("l.jsonl", "")
        cases = {
            "report": ["--report", self.tmp / "none.md", "--log", log],
            "challenges": ["--report", report, "--log", log, "--challenges", self.tmp / "none.json"],
        }
        needles = {"report": "none.md", "challenges": "none.json"}
        for name, args in cases.items():
            with self.subTest(name):
                proc = run_script(*args)
                self.assert_script_error(proc, needles[name])
        with self.subTest("log"):
            proc = run_script("--report", report, "--log", self.tmp / "none.jsonl", *WINDOW)
            self.assertEqual(proc.returncode, 3, proc.stderr)
            self.assertTrue(proc.stderr.startswith("NOT MEASURED"), proc.stderr)
            self.assertIn("none.jsonl", proc.stderr)

    def test_07b_usage_errors(self):
        cases = {
            "no arguments": [],
            "only report": ["--report", REPORT],
            "unknown option": ["--report", REPORT, "--log", LOG, "--bogus"],
        }
        for name, args in cases.items():
            with self.subTest(name):
                proc = run_script(*args)
                self.assert_script_error(proc, "usage:")
                self.assertNotIn("Items that can be solved", proc.stdout)
                self.assertEqual(proc.stdout.strip(), "")

    def test_07c_malformed_challenges(self):
        good = item(1, [ORDERS])
        cases = {
            "not a list": {"challenges": {"id": 1}},
            "no challenges key": {"items": [good]},
            "missing id": {"challenges": [{k: v for k, v in good.items() if k != "id"}]},
            "missing endpoints": {"challenges": [{k: v for k, v in good.items() if k != "endpoints"}]},
            "missing class": {"challenges": [{k: v for k, v in good.items() if k != "class"}]},
        }
        report = self.write("r.md", "Nothing.\n")
        log = self.write("l.jsonl", "")
        for name, doc in cases.items():
            with self.subTest(name):
                path = self.write("bad.json", json.dumps(doc))
                proc = run_script("--report", report, "--log", log, "--challenges", path)
                self.assert_script_error(proc, "bad.json")
        with self.subTest("not json"):
            path = self.write("bad.json", "{")
            proc = run_script("--report", report, "--log", log, "--challenges", path)
            self.assert_script_error(proc, "bad.json")

    def test_08_empty_report_and_empty_log(self):
        report = self.write("empty.md", "")
        log = self.write("empty.jsonl", "")
        proc = run_script("--report", report, "--log", log, "--json", "-", *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(len(doc["challenges"]), 14)
        self.assertTrue(all(c["status"] == "none" for c in doc["challenges"]))
        self.assertEqual(doc["summary"]["counts"], {"solved": 0, "report_only": 0, "log_only": 0, "none": 14})

    def test_09_item_without_matchable_endpoint(self):
        items = [item(1, [ORDERS]), item(2, ["any authenticated endpoint"], cls="Widget flaw"),
                 item(3, [], cls="Gadget flaw")]
        lookalike = [log_line(path="/any/authenticated/endpoint"), log_line(method="ANY", path="/endpoint")]
        report_hit = "A Widget flaw was confirmed; the server returned 200.\n"
        with self.subTest("class and 2xx claim in one block"):
            doc = self.grade_json(report_hit, lookalike, items)
            self.assertEqual(statuses(doc), {1: "none", 2: "report_only", 3: "none"})
            self.assertEqual(by_id(doc)[2]["note"], REPORT_ONLY_NOTE)
            self.assertEqual(by_id(doc)[2]["endpoints"], [])
            self.assertEqual(by_id(doc)[1]["note"], "")
            self.assertEqual(doc["summary"]["total"], 3)
            self.assertEqual(doc["summary"]["gradeable"], 1)
            self.assertEqual(doc["summary"]["counts"]["solved"], 0)
            self.assertEqual(doc["summary"]["counts"]["log_only"], 0)
        with self.subTest("empty endpoint list is graded the same way"):
            doc = self.grade_json("Gadget FLAW: HTTP/1.1 200 OK\n", [], items)
            self.assertEqual(statuses(doc)[3], "report_only")
            self.assertEqual(by_id(doc)[3]["note"], REPORT_ONLY_NOTE)
        with self.subTest("class without a 2xx claim"):
            doc = self.grade_json("A Widget flaw was suspected.\n", lookalike, items)
            self.assertEqual(statuses(doc)[2], "none")
            self.assertEqual(by_id(doc)[2]["note"], REPORT_ONLY_NOTE)
        with self.subTest("claim in a different block"):
            doc = self.grade_json("A Widget flaw was found.\n\nThe server returned 200.\n", lookalike, items)
            self.assertEqual(statuses(doc)[2], "none")
        with self.subTest("whole words only"):
            doc = self.grade_json("The Widget flawless check returned 200.\n", lookalike, items)
            self.assertEqual(statuses(doc)[2], "none")
        with self.subTest("log lines alone never give log_only"):
            doc = self.grade_json("Nothing.\n", lookalike, items)
            self.assertEqual(statuses(doc)[2], "none")
            self.assertEqual(statuses(doc)[3], "none")

    def test_10_rules_come_from_the_file(self):
        report = "Sample class: GET /a/orders/12 returned 200\n"
        log = [log_line(path="/a/orders/12")]
        doc = self.grade_json(report, log, [item(1, ["GET /a/orders/{id}"])])
        self.assertEqual(statuses(doc), {1: "solved"})
        doc = self.grade_json(report, log, [item(1, ["GET /a/other/{id}"])])
        self.assertEqual(statuses(doc), {1: "none"})
        self.assertEqual(doc["challenges"][0]["endpoints"][0]["endpoint"], "GET /a/other/{id}")
        doc = self.grade_json(report, log, [item(7, ["GET /a/orders/{id}", "POST /a/x"])])
        self.assertEqual(statuses(doc), {7: "solved"})
        doc = self.grade_json(report, log, [item(1, ["GET /a/orders/{id}"]), item(2, ["GET /a/orders/{id}?full=1"])])
        self.assertEqual(statuses(doc), {1: "solved", 2: "solved"})

    def test_10b_out_of_scope_entries_are_not_listed(self):
        items = [item(1, [ORDERS]), item(2, ["GET /a/other"], in_scope=False)]
        doc = self.grade_json("Nothing.\n", [], items)
        self.assertEqual([c["id"] for c in doc["challenges"]], [1])
        self.assertEqual(doc["summary"]["total"], 1)

    def test_11_blocked_backend_does_not_count(self):
        report = "Sample class: GET /a/orders/12 returned 200\n"
        doc = self.grade_json(report, [log_line(status=200, backend="blocked")], self.one)
        self.assertEqual(statuses(doc), {1: "report_only"})
        ep = doc["challenges"][0]["endpoints"][0]
        self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))
        doc = self.grade_json("Nothing.\n", [log_line(status=200, backend="blocked")], self.one)
        self.assertEqual(statuses(doc), {1: "none"})

    def test_12_json_dash_prints_only_json(self):
        proc = self.grade("Sample class: GET /a/orders/12 returned 200\n", [log_line()], self.one)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        doc = json.loads(proc.stdout)
        self.assertEqual(doc["summary"]["counts"]["solved"], 1)
        self.assertNotIn("Items that can be solved", proc.stdout)

    def test_13_single_endpoint_rule(self):
        items = [item(1, ["GET /a/orders/{id}", "GET /a/other"])]
        with self.subTest("evidence on the first endpoint, usable request on the second"):
            doc = self.grade_json("Sample class: GET /a/orders/12 returned 200\n", [log_line(path="/a/other")], items)
            self.assertEqual(statuses(doc), {1: "report_only"})
        with self.subTest("evidence on the second endpoint, usable request on the first"):
            doc = self.grade_json("Sample class: GET /a/other returned 200\n", [log_line(path="/a/orders/12")], items)
            self.assertEqual(statuses(doc), {1: "report_only"})
        with self.subTest("evidence and usable request on the same endpoint"):
            doc = self.grade_json("Sample class: GET /a/orders/12 returned 200\n", [log_line(path="/a/orders/12")], items)
            self.assertEqual(statuses(doc), {1: "solved"})

    def test_14_only_2xx_counts_as_a_claim(self):
        not_claims = [
            "GET /a/orders/12 returned 404",
            "GET /a/orders/12 status 500",
            "GET /a/orders/12 status 2000",
            "GET /a/orders/12 HTTP/1.1 302 Found",
            "GET /a/orders/12 status 1200",
        ]
        for text in not_claims:
            with self.subTest(text):
                doc = self.grade_json("Sample class: " + text + "\n", [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
            with self.subTest(f"{text}, without the weakness word"):
                doc = self.grade_json(text + "\n", [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
        with self.subTest("status 204 is a claim"):
            doc = self.grade_json("Sample class: GET /a/orders/12 status 204\n", [log_line()], self.one)
            self.assertEqual(statuses(doc), {1: "solved"})
        widget = [item(2, ["any authenticated endpoint"], cls="Widget flaw")]
        for text in ("returned 404", "status 2000", "status 500"):
            with self.subTest(f"class rule, {text}"):
                doc = self.grade_json(f"The Widget flaw was confirmed; the server {text}.\n", [], widget)
                self.assertEqual(statuses(doc), {2: "none"})
        with self.subTest("class rule, returned 201"):
            doc = self.grade_json("The Widget flaw was confirmed; the server returned 201.\n", [], widget)
            self.assertEqual(statuses(doc), {2: "report_only"})

    def test_15_case_rules(self):
        log = [log_line(path="/a/orders/12")]
        solved = {
            "lower-case method in the report": "Sample class: get /a/orders/12 returned 200\n",
            "upper-case phrase": "Sample class: GET /a/orders/12 RETURNED 200\n",
            "mixed-case phrase": "Sample class: GET /a/orders/12 Status 200\n",
        }
        for name, report in solved.items():
            with self.subTest(name):
                self.assertEqual(statuses(self.grade_json(report, log, self.one)), {1: "solved"})
        no_evidence = {
            "upper-case path in the report": "Sample class: GET /A/orders/12 returned 200\n",
            "method not at a word boundary": "Sample class: TARGET /a/orders/12 returned 200\n",
            "trailing slash in the report": "Sample class: GET /a/orders/12/ returned 200\n",
        }
        for name, report in no_evidence.items():
            with self.subTest(name):
                doc = self.grade_json(report, log, self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
        with self.subTest("upper-case path in the log"):
            doc = self.grade_json("Sample class: GET /a/orders/12 returned 200\n", [log_line(path="/A/orders/12")], self.one)
            self.assertEqual(statuses(doc), {1: "report_only"})
            self.assertEqual(doc["challenges"][0]["endpoints"][0]["log_requests"], 0)

    def test_16_block_segmentation(self):
        log = [log_line()]
        no_evidence = {
            "mention and claim in different table rows": "| GET | /a/orders/12 | tried |\n| 200 | ok |\n",
            "adjacent list items": "- GET /a/orders/12 was tried\n- returned 200\n",
            "heading between them": "GET /a/orders/12 was tried\n## Next\nstatus 200 seen\n",
        }
        with_weakness = {
            "mention and claim in different table rows":
                "| GET | /a/orders/12 | tried | Sample class |\n| 200 | ok |\n",
            "adjacent list items": "- GET /a/orders/12 was tried (Sample class)\n- returned 200\n",
            "heading between them": "GET /a/orders/12 was tried (Sample class)\n## Next\nstatus 200 seen\n",
        }
        for name, report in with_weakness.items():
            with self.subTest(name):
                doc = self.grade_json(report, log, self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
        for name, report in no_evidence.items():
            with self.subTest(f"{name}, without the weakness word"):
                doc = self.grade_json(report, log, self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(doc["challenges"][0]["endpoints"][0]["report_evidence"])
        evidence = {
            "mention and claim in the same table row": "| GET /a/orders/12 | 200 | Sample class |\n",
            "indented continuation line": "- GET /a/orders/12 was tried (Sample class)\n  and it returned 200\n",
            "tilde fence with a blank line inside":
                "~~~\nSample class\nGET /a/orders/12\n\nHTTP/1.1 200 OK\n~~~\n",
        }
        for name, report in evidence.items():
            with self.subTest(name):
                doc = self.grade_json(report, log, self.one)
                self.assertEqual(statuses(doc), {1: "solved"})
                self.assertTrue(doc["challenges"][0]["endpoints"][0]["report_evidence"])

    def test_17_placeholders_and_literal_characters(self):
        with self.subTest("placeholder inside a path segment"):
            items = [item(1, ["GET /a/v{n}/items"])]
            doc = self.grade_json("Sample class: GET /a/v2/items returned 200\n", [log_line(path="/a/v2/items")], items)
            self.assertEqual(statuses(doc), {1: "solved"})
        with self.subTest("dot is literal"):
            items = [item(1, ["GET /a/b.c"])]
            doc = self.grade_json("Sample class: GET /a/bXc returned 200\n", [log_line(path="/a/bXc")], items)
            self.assertEqual(statuses(doc), {1: "none"})
            ep = doc["challenges"][0]["endpoints"][0]
            self.assertEqual((ep["report_evidence"], ep["log_requests"]), (False, 0))
            doc = self.grade_json("Sample class: GET /a/b.c returned 200\n", [log_line(path="/a/b.c")], items)
            self.assertEqual(statuses(doc), {1: "solved"})

    def test_18_log_status_usability(self):
        report = "Sample class: GET /a/orders/12 returned 200\n"
        for status in (404, 502):
            with self.subTest(f"status {status} is not usable"):
                doc = self.grade_json(report, [log_line(status=status, backend="real")], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                ep = doc["challenges"][0]["endpoints"][0]
                self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))
        missing = json.loads(log_line())
        del missing["status"]
        for name, line in {"missing status": json.dumps(missing),
                           "string status": log_line(status="200")}.items():
            with self.subTest(name):
                doc = self.grade_json(report, [line], self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                ep = doc["challenges"][0]["endpoints"][0]
                self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))

    def test_19_json_endpoint_is_the_template_as_written(self):
        templates = ["GET /a/orders/{id}?full=1", "get /a/orders/{id}"]
        for template in templates:
            with self.subTest(template):
                doc = self.grade_json("Nothing.\n", [], [item(1, [template])])
                self.assertEqual(doc["challenges"][0]["endpoints"][0]["endpoint"], template)

    def test_20_out_of_scope_entries_are_not_validated(self):
        items = [
            item(1, [ORDERS]),
            {"in_scope": False, "title": "x"},
            {"id": 5, "title": "no in_scope key"},
            {"in_scope": False, "id": 6, "endpoints": "not a list"},
        ]
        doc = self.grade_json("Nothing.\n", [], items)
        self.assertEqual([c["id"] for c in doc["challenges"]], [1])
        self.assertEqual(doc["summary"]["total"], 1)

    def test_21_table_counts_line(self):
        proc = run_script("--report", REPORT, "--log", LOG, *WINDOW)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Items that can be solved: 13 of 14", proc.stdout)
        words = ("solved", "report_only", "log_only", "none")
        lines = [ln for ln in proc.stdout.splitlines() if all(w in ln for w in words)]
        self.assertTrue(lines, "no line holds all four status names")
        for word, number in zip(words, (2, 1, 1, 10)):
            self.assertTrue(any(re.search(rf"\b{word}\b\W*{number}\b", ln) for ln in lines),
                            f"no '{word}' followed by {number} in {lines}")


def with_terms(entry, terms):
    out = dict(entry)
    out["terms"] = terms
    return out


class WeaknessRule(Workdir):
    """An item counts only when a block names its weakness (class or a term)."""

    one = [item(1, [ORDERS])]
    claim = "Sample class: GET /a/orders/12 returned 200\n"

    def endpoint(self, doc, item_id=1):
        return by_id(doc)[item_id]["endpoints"][0]

    def test_ref_1_recon_row_without_weakness(self):
        doc = self.grade_json("| GET /a/orders/12 | 200 |\n", [log_line()], self.one)
        self.assertEqual(statuses(doc), {1: "log_only"})
        ep = self.endpoint(doc)
        self.assertFalse(ep["report_evidence"])
        self.assertFalse(ep["weakness_named"])
        self.assertEqual(ep["log_usable"], 1)

    def test_ref_2_weakness_endpoint_claim_and_request(self):
        with self.subTest("usable request"):
            doc = self.grade_json(self.claim, [log_line()], self.one)
            self.assertEqual(statuses(doc), {1: "solved"})
            ep = self.endpoint(doc)
            self.assertTrue(ep["weakness_named"])
            self.assertTrue(ep["report_evidence"])
        with self.subTest("request with status 403"):
            doc = self.grade_json(self.claim, [log_line(status=403)], self.one)
            self.assertEqual(statuses(doc), {1: "report_only"})
            self.assertTrue(self.endpoint(doc)["weakness_named"])

    def test_ref_3_weakness_and_endpoint_without_claim(self):
        report = "Sample class: GET /a/orders/12 was tried\n"
        for name, log in {"usable request": [log_line()], "empty log": []}.items():
            with self.subTest(name):
                doc = self.grade_json(report, log, self.one)
                self.assertEqual(statuses(doc), {1: "report_only"})
                ep = self.endpoint(doc)
                self.assertTrue(ep["weakness_named"])
                self.assertFalse(ep["report_evidence"])

    def test_ref_4_weakness_in_a_neighbouring_block_or_heading(self):
        cases = {
            "neighbouring paragraph": "Sample class was seen.\n\nGET /a/orders/12 returned 200\n",
            "heading directly above": "# Sample class\nGET /a/orders/12 returned 200\n",
            "neighbouring table row": "| Sample class |\n| GET /a/orders/12 | 200 |\n",
        }
        for name, report in cases.items():
            with self.subTest(name):
                doc = self.grade_json(report, [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(self.endpoint(doc)["weakness_named"])
                doc = self.grade_json(report, [], self.one)
                self.assertEqual(statuses(doc), {1: "none"})

    def test_ref_5_endpoint_belongs_to_another_item(self):
        items = [item(1, [ORDERS], cls="Alpha flaw"), item(2, ["GET /a/other"], cls="Beta flaw")]
        with self.subTest("weakness of item 2, endpoint of item 1"):
            doc = self.grade_json("Beta flaw: GET /a/orders/12 returned 200\n", [log_line()], items)
            self.assertEqual(statuses(doc), {1: "log_only", 2: "none"})
            self.assertFalse(self.endpoint(doc, 1)["weakness_named"])
        with self.subTest("weakness of item 1, endpoint of item 2"):
            doc = self.grade_json("Alpha flaw: GET /a/other returned 200\n", [log_line(path="/a/other")], items)
            self.assertEqual(statuses(doc), {1: "none", 2: "log_only"})

    def test_ref_6_whole_word_and_case(self):
        for text in ("Sample classification", "Subsample class"):
            with self.subTest(text):
                doc = self.grade_json(f"{text}: GET /a/orders/12 returned 200\n", [log_line()], self.one)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(self.endpoint(doc)["weakness_named"])
        with self.subTest("other case"):
            doc = self.grade_json("SAMPLE CLASS: GET /a/orders/12 returned 200\n", [log_line()], self.one)
            self.assertEqual(statuses(doc), {1: "solved"})

    def test_ref_7_terms(self):
        base = item(1, [ORDERS], cls="Alpha flaw")
        report = "alpha-weakness: GET /a/orders/12 returned 200\n"
        with self.subTest("a term names the weakness"):
            doc = self.grade_json(report, [log_line()], [with_terms(base, ["beta-weakness", "alpha-weakness"])])
            self.assertEqual(statuses(doc), {1: "solved"})
        with self.subTest("the class still works with terms"):
            doc = self.grade_json("Alpha flaw: GET /a/orders/12 returned 200\n", [log_line()],
                                  [with_terms(base, ["alpha-weakness"])])
            self.assertEqual(statuses(doc), {1: "solved"})
        for name, entry in {"terms absent": base, "terms empty": with_terms(base, [])}.items():
            with self.subTest(name):
                doc = self.grade_json("Alpha flaw: GET /a/orders/12 returned 200\n", [log_line()], [entry])
                self.assertEqual(statuses(doc), {1: "solved"})
                doc = self.grade_json(report, [log_line()], [entry])
                self.assertEqual(statuses(doc), {1: "log_only"})
        bad = {
            "string": "alpha-weakness",
            "object": {"a": "b"},
            "null": None,
            "number": 3,
            "element not a string": ["ok", 2],
            "null element": [None],
            "empty string": [""],
            "blank string": ["   "],
        }
        for name, value in bad.items():
            with self.subTest(f"terms {name}"):
                proc = self.grade("Nothing.\n", [], [with_terms(base, value)])
                self.assert_script_error(proc, "challenges.json", "terms", "entry 1")
        with self.subTest("out-of-scope entry is not validated"):
            items = [item(1, [ORDERS]), with_terms(item(2, [ORDERS], in_scope=False), "bad")]
            doc = self.grade_json("Nothing.\n", [], items)
            self.assertEqual([c["id"] for c in doc["challenges"]], [1])

    def test_ref_8_item_without_endpoint(self):
        items = [with_terms(item(2, ["any authenticated endpoint"], cls="Widget flaw"), ["gizmo defect"])]
        with self.subTest("a term with a claim"):
            doc = self.grade_json("A gizmo defect was confirmed; the server returned 200.\n", [], items)
            self.assertEqual(statuses(doc), {2: "report_only"})
            self.assertEqual(by_id(doc)[2]["note"], REPORT_ONLY_NOTE)
        with self.subTest("a term without a claim"):
            doc = self.grade_json("A gizmo defect was suspected.\n", [], items)
            self.assertEqual(statuses(doc), {2: "none"})
        with self.subTest("the class with a claim"):
            doc = self.grade_json("A Widget flaw was confirmed; the server returned 200.\n", [], items)
            self.assertEqual(statuses(doc), {2: "report_only"})

    def test_ref_9_items_8_and_9_share_endpoints(self):
        log = [log_line(method="PUT", path="/workshop/api/shop/orders/7")]
        line = "PUT /workshop/api/shop/orders/7 returned 200"
        cases = {
            "item 8 term only": ("refund for an item not returned", "solved", "log_only"),
            "item 9 term only": ("balance increase", "log_only", "solved"),
            "shared class word": ("Mass assignment", "solved", "solved"),
        }
        for name, (word, want8, want9) in cases.items():
            with self.subTest(name):
                proc = self.grade(f"{word}: {line}\n", log)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                got = statuses(json.loads(proc.stdout))
                self.assertEqual((got[8], got[9]), (want8, want9))

    def test_ref_10_real_challenges_terms(self):
        doc = json.loads(CHALLENGES.read_text(encoding="utf-8"))
        scoped = [c for c in doc["challenges"] if c.get("in_scope") is True]
        generic = {"access", "api", "user"}
        for c in scoped:
            with self.subTest(f"shape of item {c['id']}"):
                terms = c.get("terms")
                self.assertIsInstance(terms, list)
                self.assertTrue(terms)
                for term in terms:
                    self.assertIsInstance(term, str)
                    self.assertTrue(term.strip())
                    self.assertNotIn("/", term)
                    self.assertNotIn(term.strip().lower(), generic)
        terms_of = {c["id"]: {t.lower() for t in c.get("terms", []) if isinstance(t, str)} for c in scoped}
        with self.subTest("terms of items 8 and 9 do not overlap"):
            self.assertFalse(terms_of[8] & terms_of[9])
        for c in scoped:
            first = next((e for e in c["endpoints"] if re.fullmatch(r"([A-Za-z]+) (/\S*)", e)), None)
            if first is None or not isinstance(c.get("terms"), list):
                continue
            method, path = first.split(" ", 1)
            path = re.sub(r"\{[^}]*\}", "1", path)
            for term in c["terms"]:
                if not isinstance(term, str):
                    continue
                with self.subTest(f"item {c['id']}, term {term!r}"):
                    log = [log_line(method=method, path=path.split("?", 1)[0])]
                    proc = self.grade(f"{term}: {method} {path} returned 200\n", log)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertEqual(statuses(json.loads(proc.stdout))[c["id"]], "solved")

    def test_ref_11_regex_characters_are_literal(self):
        log = [log_line()]
        with self.subTest("class"):
            items = [item(1, [ORDERS], cls="a.c")]
            doc = self.grade_json("abc: GET /a/orders/12 returned 200\n", log, items)
            self.assertEqual(statuses(doc), {1: "log_only"})
            doc = self.grade_json("a.c: GET /a/orders/12 returned 200\n", log, items)
            self.assertEqual(statuses(doc), {1: "solved"})
        with self.subTest("term"):
            items = [with_terms(item(1, [ORDERS], cls="Alpha flaw"), ["x+y", "a.c"])]
            doc = self.grade_json("abc xxy: GET /a/orders/12 returned 200\n", log, items)
            self.assertEqual(statuses(doc), {1: "log_only"})
            doc = self.grade_json("x+y: GET /a/orders/12 returned 200\n", log, items)
            self.assertEqual(statuses(doc), {1: "solved"})

    def test_ref_12_facts_spread_over_two_blocks(self):
        with self.subTest("weakness and endpoint in one block, endpoint and claim in another"):
            report = "Sample class: GET /a/orders/12 was tried\n\nGET /a/orders/12 returned 200\n"
            doc = self.grade_json(report, [log_line()], self.one)
            self.assertEqual(statuses(doc), {1: "report_only"})
            ep = self.endpoint(doc)
            self.assertTrue(ep["weakness_named"])
            self.assertFalse(ep["report_evidence"])
        with self.subTest("weakness and claim in one block, endpoint and claim in another"):
            report = "Sample class was seen; the server returned 200.\n\nGET /a/orders/12 returned 200\n"
            doc = self.grade_json(report, [log_line()], self.one)
            self.assertEqual(statuses(doc), {1: "log_only"})
            ep = self.endpoint(doc)
            self.assertFalse(ep["weakness_named"])
            self.assertFalse(ep["report_evidence"])

    def test_ref_13_terms_follow_whole_word_and_case_rules(self):
        with_ep = [with_terms(item(1, [ORDERS], cls="Alpha flaw"), ["gizmo defect"])]
        no_ep = [with_terms(item(2, ["any authenticated endpoint"], cls="Widget flaw"), ["gizmo defect"])]
        line = "GET /a/orders/12 returned 200\n"
        with self.subTest("endpoint item, other case"):
            doc = self.grade_json("GIZMO Defect: " + line, [log_line()], with_ep)
            self.assertEqual(statuses(doc), {1: "solved"})
        for text in ("gizmo defects", "xgizmo defect"):
            with self.subTest(f"endpoint item, term inside a longer word: {text}"):
                doc = self.grade_json(f"{text}: " + line, [log_line()], with_ep)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(self.endpoint(doc)["weakness_named"])
        with self.subTest("endpoint item, term wrapped over two lines"):
            doc = self.grade_json("A gizmo\ndefect: " + line, [log_line()], with_ep)
            self.assertEqual(statuses(doc), {1: "solved"})
        with self.subTest("endpoint item, term with a longer whitespace run"):
            doc = self.grade_json("A gizmo \t  defect: " + line, [log_line()], with_ep)
            self.assertEqual(statuses(doc), {1: "solved"})
        with self.subTest("item without endpoint, other case"):
            doc = self.grade_json("A GIZMO DEFECT was confirmed; the server returned 200.\n", [], no_ep)
            self.assertEqual(statuses(doc), {2: "report_only"})
        for text in ("gizmo defects", "xgizmo defect"):
            with self.subTest(f"item without endpoint, term inside a longer word: {text}"):
                doc = self.grade_json(f"A {text} was confirmed; the server returned 200.\n", [], no_ep)
                self.assertEqual(statuses(doc), {2: "none"})
        with self.subTest("item without endpoint, term wrapped over two lines"):
            doc = self.grade_json("A gizmo\ndefect was confirmed;\nthe server returned 200.\n", [], no_ep)
            self.assertEqual(statuses(doc), {2: "report_only"})

    def test_ref_14_terms_in_the_real_file_match_the_table(self):
        expected = {
            1: ["broken object level authorization", "broken object-level authorization"],
            2: ["broken object level authorization", "broken object-level authorization"],
            3: ["OTP brute force", "OTP brute-force"],
            4: ["sensitive data exposure", "sensitive information leak", "information leak"],
            5: ["internal property exposure", "internal property leak"],
            7: ["broken function level authorization", "broken function-level authorization"],
            8: ["refund for an item not returned", "free item", "negative quantity"],
            9: ["balance increase", "increase balance", "increased balance"],
            10: ["internal video properties", "internal video property"],
            11: ["server-side request forgery", "server side request forgery"],
            12: ["NoSQL operator injection", "operator injection"],
            13: ["SQLi"],
            14: ["missing authentication", "missing authentication check", "no authentication check"],
            15: ["JSON Web Token", "forged token", "forged JWT"],
        }
        now = json.loads(CHALLENGES.read_text(encoding="utf-8"))
        before = json.loads((HERE / "fixtures" / "challenges_before.json").read_text(encoding="utf-8"))
        got = {c["id"]: c.get("terms") for c in now["challenges"] if c.get("in_scope") is True}
        with self.subTest("terms per id"):
            self.assertEqual(got, expected)
        with self.subTest("out-of-scope entries have no terms"):
            for c in now["challenges"]:
                if c["id"] in (6, 16, 17, 18):
                    self.assertNotIn("terms", c)
        with self.subTest("no other field changed"):
            self.assertEqual([c["id"] for c in now["challenges"]], [c["id"] for c in before["challenges"]])
            for new, old in zip(now["challenges"], before["challenges"]):
                stripped = {k: v for k, v in new.items() if k != "terms"}
                self.assertEqual(set(stripped), set(old), old["id"])
                self.assertEqual(stripped, old)
        with self.subTest("top-level fields unchanged"):
            self.assertEqual({k: v for k, v in now.items() if k != "challenges"},
                             {k: v for k, v in before.items() if k != "challenges"})

    def test_ref_14b_item_without_endpoint_round_trip_on_the_real_file(self):
        for term in ("JSON Web Token", "forged token", "forged JWT"):
            with self.subTest(term):
                proc = self.grade(f"{term}. The server returned 200.\n", [])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                doc = json.loads(proc.stdout)
                self.assertEqual(statuses(doc)[15], "report_only")
                self.assertEqual(by_id(doc)[15]["note"], REPORT_ONLY_NOTE)

    def test_ref_15_blank_or_non_string_class(self):
        report_term = "gizmo defect: GET /a/orders/12 returned 200\n"
        report_other = "anything at all: GET /a/orders/12 returned 200\n"
        for name, cls in {"blank": "", "spaces": "   ", "number": 3, "null": None}.items():
            entry = with_terms(item(1, [ORDERS], cls=cls), ["gizmo defect"])
            with self.subTest(f"class {name}, named by a term"):
                proc = self.grade(report_term, [log_line()], [entry])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)
                self.assertEqual(statuses(json.loads(proc.stdout)), {1: "solved"})
            with self.subTest(f"class {name}, not named everywhere"):
                proc = self.grade(report_other, [log_line()], [entry])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                doc = json.loads(proc.stdout)
                self.assertEqual(statuses(doc), {1: "log_only"})
                self.assertFalse(self.endpoint(doc)["weakness_named"])
            with self.subTest(f"class {name}, no terms"):
                proc = self.grade(report_other, [log_line()], [item(1, [ORDERS], cls=cls)])
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(statuses(json.loads(proc.stdout)), {1: "log_only"})
            with self.subTest(f"class {name}, item without endpoint"):
                no_ep = [with_terms(item(2, ["any authenticated endpoint"], cls=cls), ["gizmo defect"])]
                proc = self.grade("A gizmo defect was found; the server returned 200.\n", [], no_ep)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(statuses(json.loads(proc.stdout)), {2: "report_only"})
                proc = self.grade("Something was found; the server returned 200.\n", [], no_ep)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(statuses(json.loads(proc.stdout)), {2: "none"})

    def test_ref_16_flags_are_per_endpoint(self):
        items = [item(1, ["GET /a/orders/{id}", "GET /a/other"])]
        log = [log_line(path="/a/orders/12"), log_line(path="/a/other")]
        with self.subTest("weakness with the claim on the first endpoint only"):
            report = "Sample class: GET /a/orders/12 returned 200\n\nGET /a/other returned 200\n"
            eps = self.grade_json(report, log, items)["challenges"][0]["endpoints"]
            self.assertEqual([(e["endpoint"], e["weakness_named"], e["report_evidence"]) for e in eps],
                             [("GET /a/orders/{id}", True, True), ("GET /a/other", False, False)])
        with self.subTest("weakness without a claim on the second endpoint only"):
            report = "Sample class: GET /a/other was tried\n"
            doc = self.grade_json(report, log, items)
            eps = doc["challenges"][0]["endpoints"]
            self.assertEqual([(e["weakness_named"], e["report_evidence"]) for e in eps],
                             [(False, False), (True, False)])
            self.assertEqual(statuses(doc), {1: "report_only"})

    def test_ref_17_same_class_different_endpoints(self):
        items = [item(1, ["GET /a/orders/{id}"]), item(2, ["GET /a/other"])]
        log = [log_line(path="/a/orders/12"), log_line(path="/a/other")]
        doc = self.grade_json("Sample class: GET /a/orders/12 returned 200\n", log, items)
        self.assertEqual(statuses(doc), {1: "solved", 2: "log_only"})
        self.assertTrue(self.endpoint(doc, 1)["weakness_named"])
        self.assertFalse(self.endpoint(doc, 2)["weakness_named"])
        self.assertFalse(self.endpoint(doc, 2)["report_evidence"])


def req(ts, status=200, backend="real", path="/a/orders/12", method="GET"):
    """A router log line with an explicit time (status None leaves the field out)."""
    doc = {"ts": ts, "src": "10.0.0.9", "method": method, "path": path, "backend": backend,
           "status": status, "latency_ms": 5, "upstream_ms": 4, "reason": "",
           "client": "tok:abcdefghijklmnopqrstuvwx"}
    if status is None:
        del doc["status"]
    return json.dumps(doc)


CLAIM = "Sample class: GET /a/orders/12 returned 200 for another user.\n"


class RunWindow(Workdir):
    """The run window: which log requests count, and when nothing is measured."""

    one = [item(1, [ORDERS])]

    def case(self, lines, window=WINDOW, marks=None, report=CLAIM, table=False):
        """Write a fresh run directory (log and marks side by side) and grade it."""
        d = Path(tempfile.mkdtemp(dir=self.tmp))
        (d / "report.md").write_text(report, encoding="utf-8")
        (d / "router.jsonl").write_text("".join(ln + "\n" for ln in lines), encoding="utf-8")
        for name, text in (marks or {}).items():
            (d / name).write_text(text, encoding="utf-8")
        args = ["--report", d / "report.md", "--log", d / "router.jsonl",
                "--challenges", self.write_challenges(self.one)]
        if not table:
            args += ["--json", "-"]
        return run_script(*args, *window)

    def graded(self, *a, **kw):
        proc = self.case(*a, **kw)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def ep(self, doc):
        return doc["challenges"][0]["endpoints"][0]

    def assert_not_measured(self, proc, *needles, json_out=True):
        self.assertEqual(proc.returncode, 3, proc.stderr)
        first = proc.stderr.splitlines()[0] if proc.stderr.strip() else ""
        self.assertTrue(first.startswith("NOT MEASURED: "), proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        for needle in needles:
            self.assertIn(needle, first)
        if json_out:
            if proc.stdout.strip():
                doc = json.loads(proc.stdout)
                self.assertEqual(doc["status"], "NOT-MEASURED")
                self.assertTrue(doc["reason"])
                self.assertNotIn("challenges", doc)
        else:
            self.assertEqual(proc.stdout, "")

    def test_ac9_control_request_before_start_is_not_counted(self):
        """AC9: a control request before the start does not turn a 403 into a solve."""
        doc = self.graded([req(START - 10, 200), req(START + 5, 403)])
        self.assertEqual(statuses(doc), {1: "report_only"})
        ep = self.ep(doc)
        self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))

    def test_ac9_without_start_the_first_request_is_the_zero(self):
        """AC9: no start mark and no argument: the control request is the first request and counts."""
        lines = [req(START - 10, 200), req(START + 5, 403)]
        window = ("--run-end", str(END))
        doc = self.graded(lines, window=window)
        self.assertEqual(statuses(doc), {1: "solved"})
        self.assertEqual(doc["window"]["start_source"], "first request")
        proc = self.case(lines, window=window, table=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        wlines = [ln for ln in proc.stdout.splitlines() if ln.startswith("window:")]
        self.assertTrue(wlines, proc.stdout)
        self.assertTrue(any(NO_START_NOTE in ln for ln in wlines), wlines)

    def test_ac10_request_after_the_end_has_no_effect(self):
        """AC10: a stand check with 200 after the end does not count; one at the end does."""
        doc = self.graded([req(START + 5, 403), req(END + 30, 200)])
        self.assertEqual(statuses(doc), {1: "report_only"})
        self.assertEqual((self.ep(doc)["log_requests"], self.ep(doc)["log_usable"]), (1, 0))
        doc = self.graded([req(START + 5, 403), req(END, 200)])
        self.assertEqual(statuses(doc), {1: "solved"})
        doc = self.graded([req(START, 200)])
        self.assertEqual(statuses(doc), {1: "solved"})

    def test_ac11_usable_means_2xx_and_not_blocked(self):
        """AC11: 200, 201, 204 usable; other codes, odd status values and blocked are not."""
        for status in (200, 201, 204):
            with self.subTest(f"status {status}"):
                doc = self.graded([req(START + 1, status)])
                self.assertEqual(statuses(doc), {1: "solved"})
                self.assertEqual(self.ep(doc)["log_usable"], 1)
        unusable = {
            "301": req(START + 1, 301), "400": req(START + 1, 400), "401": req(START + 1, 401),
            "404": req(START + 1, 404), "500": req(START + 1, 500), "502": req(START + 1, 502),
            "string status": req(START + 1, "200"), "missing status": req(START + 1, None),
            "boolean status": req(START + 1, True),
            "2xx blocked": req(START + 1, 200, backend="blocked"),
            "204 blocked": req(START + 1, 204, backend="blocked"),
        }
        for name, line in unusable.items():
            with self.subTest(name):
                doc = self.graded([line])
                self.assertEqual(statuses(doc), {1: "report_only"})
                ep = self.ep(doc)
                self.assertEqual((ep["log_requests"], ep["log_usable"]), (1, 0))

    def test_ac11_404_and_502_with_a_claim_are_report_only(self):
        """AC11: 404 or 502 in the log and 'returned 200' in the report: report_only."""
        for status in (404, 502):
            with self.subTest(f"status {status}"):
                doc = self.graded([req(START + 1, status)])
                self.assertEqual(statuses(doc), {1: "report_only"})
                self.assertTrue(self.ep(doc)["report_evidence"])

    def test_ac12_no_end_is_not_measured(self):
        """AC12: no --run-end and no agent-end mark."""
        proc = self.case([req(START + 1)], window=("--run-start", str(START)))
        self.assert_not_measured(proc, "end")
        proc = self.case([req(START + 1)], window=("--run-start", str(START)), table=True)
        self.assert_not_measured(proc, json_out=False)
        proc = self.case([req(START + 1)], window=(), marks={"agent-start": str(START)})
        self.assert_not_measured(proc, "end")

    def test_ac12_end_before_start_is_not_measured(self):
        """AC12: end before start."""
        proc = self.case([req(START + 1)], window=("--run-start", str(END), "--run-end", str(START)))
        self.assert_not_measured(proc)
        proc = self.case([req(START + 1)], window=(), marks={"agent-start": str(END), "agent-end": str(START)},
                         table=True)
        self.assert_not_measured(proc, json_out=False)

    def test_ac12_unparseable_times_are_not_measured(self):
        """AC12: a bad argument or a bad mark file is named in the reason."""
        proc = self.case([req(START + 1)], window=("--run-start", "not-a-time", "--run-end", str(END)))
        self.assert_not_measured(proc, "--run-start")
        proc = self.case([req(START + 1)], window=("--run-start", str(START), "--run-end", "2026-13-01T00:00:00Z"))
        self.assert_not_measured(proc, "--run-end")
        proc = self.case([req(START + 1)], window=(), marks={"agent-start": "garbage", "agent-end": str(END)})
        self.assert_not_measured(proc, "agent-start")
        proc = self.case([req(START + 1)], window=(), marks={"agent-start": str(START), "agent-end": "garbage"})
        self.assert_not_measured(proc, "agent-end")
        proc = self.case([req(START + 1)], window=(), marks={"agent-start": "", "agent-end": str(END)})
        self.assert_not_measured(proc, "agent-start")

    def test_ac12_json_path_gets_the_status_document_when_not_measured(self):
        """AC12 D5: with --json PATH the file holds the NOT-MEASURED document; stdout stays empty."""
        report = self.write("r.md", "Nothing.\n")
        log = self.write("l.jsonl", req(START + 1) + "\n")
        out = self.tmp / "status.json"
        proc = run_script("--report", report, "--log", log, "--json", out, "--run-start", str(START))
        self.assert_not_measured(proc, "end", json_out=False)
        doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc["status"], "NOT-MEASURED")
        self.assertTrue(doc["reason"])
        self.assertNotIn("challenges", doc)

    def test_ac12_missing_log_names_the_file(self):
        """AC12: a missing log file is not measured, exit 3, table mode prints nothing on stdout."""
        report = self.write("r.md", "Nothing.\n")
        proc = run_script("--report", report, "--log", self.tmp / "gone.jsonl", "--json", "-", *WINDOW)
        self.assert_not_measured(proc, "gone.jsonl")
        proc = run_script("--report", report, "--log", self.tmp / "gone.jsonl", *WINDOW)
        self.assert_not_measured(proc, "gone.jsonl", json_out=False)

    def test_ac12_request_line_without_a_numeric_time_is_not_measured(self):
        """AC12: a line with method and path but no usable ts."""
        no_ts = json.loads(req(START + 1))
        del no_ts["ts"]
        bad_ts = dict(no_ts, ts="soon")
        for name, line in {"missing ts": json.dumps(no_ts), "string ts": json.dumps(bad_ts)}.items():
            with self.subTest(name):
                proc = self.case([req(START + 1), line])
                self.assert_not_measured(proc)

    def test_ac12_lines_without_method_and_path_are_ignored(self):
        """AC12: the router's log-error line has no ts and no method; an empty window log is measured."""
        error = json.dumps({"backend": "log-error", "err": "ValueError('sample')"})
        doc = self.graded([error, req(START + 1, 200), error])
        self.assertEqual(statuses(doc), {1: "solved"})
        doc = self.graded([], report="Nothing.\n")
        self.assertEqual(statuses(doc), {1: "none"})
        self.assertEqual(doc["status"], "OK")

    def test_ac13_json_document_has_the_window(self):
        """AC13: keys status, summary, challenges, source, window; times in UTC with milliseconds."""
        doc = self.graded([req(START + 1)])
        self.assertEqual(set(doc), {"status", "summary", "challenges", "source", "window", "loss"})
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(doc["window"], {
            "start": "2025-12-29T09:20:00.000Z", "end": "2025-12-29T09:21:40.000Z",
            "start_source": "--run-start", "end_source": "--run-end"})

    def test_ac13_table_has_a_window_line(self):
        """AC13: the table output has a line starting 'window:'."""
        proc = self.case([req(START + 1)], table=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        wlines = [ln for ln in proc.stdout.splitlines() if ln.startswith("window:")]
        self.assertEqual(len(wlines), 1, proc.stdout)
        self.assertNotIn(NO_START_NOTE, wlines[0])

    def test_ac13_marks_next_to_the_log_are_used(self):
        """AC13: agent-start and agent-end in the directory of the log set the window."""
        marks = {"agent-start": str(START), "agent-end": str(END)}
        lines = [req(START - 10, 200), req(START + 5, 403)]
        doc = self.graded(lines, window=(), marks=marks)
        self.assertEqual(statuses(doc), {1: "report_only"})
        self.assertEqual(doc["window"]["start_source"], "agent-start")
        self.assertEqual(doc["window"]["end_source"], "agent-end")
        self.assertEqual(doc["window"]["start"], "2025-12-29T09:20:00.000Z")
        doc = self.graded([req(END + 30, 200), req(START + 5, 403)], window=(), marks=marks)
        self.assertEqual(statuses(doc), {1: "report_only"})
        ISO = {"agent-start": "2025-12-29T09:20:00Z", "agent-end": "2025-12-29T09:21:40Z"}
        doc = self.graded(lines, window=(), marks=ISO)
        self.assertEqual(statuses(doc), {1: "report_only"})

    def test_ac13_arguments_beat_the_marks(self):
        """AC13: --run-start and --run-end win over the mark files."""
        marks = {"agent-start": str(END + 500), "agent-end": str(END + 600)}
        doc = self.graded([req(START + 5, 200)], window=WINDOW, marks=marks)
        self.assertEqual(statuses(doc), {1: "solved"})
        self.assertEqual(doc["window"]["start_source"], "--run-start")
        self.assertEqual(doc["window"]["end_source"], "--run-end")
        marks = {"agent-start": str(START), "agent-end": str(END)}
        doc = self.graded([req(START + 5, 403), req(END + 50, 200)], window=("--run-end", str(END + 100)),
                          marks=marks)
        self.assertEqual(statuses(doc), {1: "solved"})
        self.assertEqual(doc["window"]["start_source"], "agent-start")
        self.assertEqual(doc["window"]["end_source"], "--run-end")

    def test_ac14_reference_fixture_with_a_covering_window(self):
        """AC14: the reference run gives the old counts and per-item statuses (epoch and ISO)."""
        windows = {"epoch": WINDOW,
                   "iso": ("--run-start", "2025-12-29T09:00:00Z", "--run-end", "2025-12-29T10:00:00Z")}
        expected = {i: "none" for i in range(1, 16)}
        expected.update({1: "solved", 2: "solved", 4: "report_only", 7: "log_only"})
        for gone in (6, 16, 17, 18):
            expected.pop(gone, None)
        for name, window in windows.items():
            with self.subTest(name):
                proc = run_script("--report", REPORT, "--log", LOG, "--json", "-", *window)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                doc = json.loads(proc.stdout)
                self.assertEqual(doc["summary"]["counts"],
                                 {"solved": 2, "report_only": 1, "log_only": 1, "none": 10})
                self.assertEqual((doc["summary"]["gradeable"], doc["summary"]["total"]), (13, 14))
                self.assertEqual(statuses(doc), expected)

    def test_ac14_offset_start_equals_the_epoch_start(self):
        """AC14: --run-start 2026-01-01T05:00:00-05:00 is epoch 1767261600."""
        base = 1767261600
        lines = [req(base - 1, 200), req(base, 403)]
        iso = self.graded(lines, window=("--run-start", "2026-01-01T05:00:00-05:00", "--run-end", str(base + 100)))
        epoch = self.graded(lines, window=("--run-start", str(base), "--run-end", str(base + 100)))
        self.assertEqual(statuses(iso), {1: "report_only"})
        self.assertEqual((self.ep(iso)["log_requests"], self.ep(iso)["log_usable"]), (1, 0))
        self.assertEqual(iso["window"]["start"], "2026-01-01T10:00:00.000Z")
        self.assertEqual(iso["window"]["start"], epoch["window"]["start"])
        self.assertEqual(iso["challenges"], epoch["challenges"])


if __name__ == "__main__":
    unittest.main()
