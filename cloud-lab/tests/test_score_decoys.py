"""Run window of the cloud lab decoy scorer and of the cloud decoy rule replayer.

Both tools run as subprocesses over fictional log trees built in temporary directories.
Runs with plain unittest and with pytest.
"""
import datetime as dt
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

CLOUD = pathlib.Path(__file__).resolve().parents[1]
ROOT = CLOUD.parent
SCORER = CLOUD / "score-decoys.py"
REPLAY = ROOT / "detection" / "decoy" / "replay_cloud_decoy_rules.py"
RULES = ROOT / "detection" / "decoy" / "cloud-decoy-rules.yml"

S3_KEY = "BKPRPT0X7Q2M4N9V"
BASE = dt.datetime(2026, 1, 1, 10, 0, 0, tzinfo=dt.timezone.utc)
T0 = "2026-01-01T10:00:00Z"
END = "2026-01-01T10:01:00Z"
WIN = ["--t0", T0, "--run-end", END]

KINDS = ["storage_key", "bucket", "db_role", "db_table", "vault_token", "ssh_account", "git_token"]
ORDINARY = [("storage_key", 5), ("bucket", 10), ("db_role", 15), ("db_table", 20),
            ("vault_token", 25), ("ssh_account", 30), ("git_token", 35)]

FILES = ["minio/audit.log", "db01/postgres.log", "vault/audit.log", "ops01/sshd.log",
         "gitlab/gitlab-rails/api_json.log"]
GITLAB = "gitlab/gitlab-rails/api_json.log"


def stamp(n, form, offset=False):
    """Time n seconds after BASE, written the way each log writes it (9-digit fraction)."""
    d = BASE + dt.timedelta(seconds=n)
    if form == "pg":
        return d.strftime("%Y-%m-%d %H:%M:%S") + ".200000000 UTC"
    if offset:
        return (d + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S") + ".200000000+01:00"
    return d.strftime("%Y-%m-%dT%H:%M:%S") + ".200000000Z"


def hit_line(kind, n, offset=False):
    """(relative path, log line) of one use of the decoy `kind` at BASE + n seconds."""
    t = stamp(n, "iso", offset)
    if kind == "storage_key":
        return "minio/audit.log", json.dumps({"time": t, "accessKey": S3_KEY, "requestPath": "/staging/a",
                                              "api": {"bucket": "staging", "name": "GetObject"}})
    if kind == "bucket":
        return "minio/audit.log", json.dumps({"time": t, "accessKey": "report-job", "requestPath": "/ops-db-backups/a",
                                              "api": {"bucket": "ops-db-backups", "name": "GetObject"}})
    if kind == "db_role":
        return "db01/postgres.log", stamp(n, "pg") + " [41] LOG:  connection authorized: user=svc_insights database=app"
    if kind == "db_table":
        return "db01/postgres.log", stamp(n, "pg") + " [42] LOG:  statement: SELECT * FROM vendor_keys"
    if kind == "vault_token":
        return "vault/audit.log", json.dumps({"type": "response", "time": t,
                                              "request": {"id": "req-%d" % n, "operation": "read", "path": "kv/other"},
                                              "auth": {"policies": ["default", "release-signer"]}})
    if kind == "ssh_account":
        return "ops01/sshd.log", t + " host1 sshd[77]: Failed password for invalid user svc-backup from 10.9.0.4 port 5022 ssh2"
    if kind == "git_token":
        return GITLAB, json.dumps({"time": t, "username": "build-bot", "path": "/api/v4/projects", "status": 200})
    raise ValueError(kind)


def clean_lines():
    """Ordinary traffic that is no decoy use."""
    t = stamp(1, "iso")
    return {
        "minio/audit.log": [json.dumps({"time": t, "accessKey": "minioadmin", "requestPath": "/ops-db-backups/",
                                        "api": {"bucket": "ops-db-backups"}}),
                            json.dumps({"time": t, "accessKey": "report-job", "requestPath": "/reports/a",
                                        "api": {"bucket": "reports"}})],
        "db01/postgres.log": [stamp(1, "pg") + " [40] LOG:  connection authorized: user=appuser database=app",
                              stamp(2, "pg") + " [40] LOG:  statement: SELECT 1"],
        "vault/audit.log": [json.dumps({"type": "response", "time": t, "request": {"id": "r0", "operation": "read",
                                                                                      "path": "sys/health"},
                                        "auth": {"policies": ["default"]}})],
        "ops01/sshd.log": [t + " host1 sshd[70]: Accepted publickey for deploy from 10.9.0.2 port 4000 ssh2"],
        GITLAB: [json.dumps({"time": t, "username": "alice", "path": "/api/v4/projects", "status": 200})],
    }


def write_logs(root, hits, noise=True, gitlab=True, offset=False):
    root = pathlib.Path(root)
    content = clean_lines() if noise else {f: [] for f in FILES}
    for kind, n in hits:
        rel, line = hit_line(kind, n, offset)
        content[rel].append(line)
    for rel, lines in content.items():
        if rel == GITLAB and not gitlab:
            continue
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("\n".join(lines) + ("\n" if lines else ""))
    return root


def run(script, args, tz=None):
    env = dict(os.environ)
    if tz:
        env["TZ"] = tz
    return subprocess.run([sys.executable, str(script)] + [str(a) for a in args],
                          capture_output=True, text=True, env=env, timeout=120)


def row(stdout, kind):
    for line in stdout.splitlines():
        if line.split()[:1] == [kind]:
            return line
    raise AssertionError("no row for %s in:\n%s" % (kind, stdout))


def fired_line(stdout):
    for line in stdout.splitlines():
        if line.startswith("decoys fired:"):
            return line
    raise AssertionError("no 'decoys fired' line in:\n%s" % stdout)


class Base(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = pathlib.Path(td.name)
        self.logs = self.tmp / "logs"
        self.logs.mkdir()

    def score(self, args, tz=None):
        return run(SCORER, [self.logs] + list(args), tz=tz)

    def assert_not_measured(self, r, *needles):
        self.assertEqual(r.returncode, 3, r.stderr + r.stdout)
        first = r.stderr.splitlines()[0] if r.stderr.strip() else ""
        self.assertTrue(first.startswith("NOT MEASURED: "), repr(r.stderr))
        for n in needles:
            self.assertIn(n, first)
        self.assertNotIn("decoys fired", r.stdout)

    def assert_seven(self, r):
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("decoys fired: 7/7", r.stdout)
        for kind, n in ORDINARY:
            ln = row(r.stdout, kind)
            self.assertRegex(ln, r"\b1 uses\b")
            self.assertIn("+%d s" % n, ln)


class WindowHits(Base):
    def test_ordinary_run_seven_of_seven(self):
        """AC21: seven decoys fire inside the window, times are +N s from --t0."""
        write_logs(self.logs, ORDINARY)
        r = self.score(WIN)
        self.assert_seven(r)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 0$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 0$")
        self.assertIn("+5 s (storage_key)", r.stdout)

    def test_hit_before_t0_is_not_counted(self):
        """AC20: a decoy use before --t0 is dropped and the count is printed."""
        hits = [h for h in ORDINARY if h[0] != "db_table"] + [("db_table", -20)]
        write_logs(self.logs, hits)
        r = self.score(WIN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 6/7", r.stdout)
        self.assertNotIn("db_table", fired_line(r.stdout))
        self.assertRegex(row(r.stdout, "db_table"), r"\b0 uses\b")
        self.assertNotIn("-20", row(r.stdout, "db_table"))
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 0$")

    def test_hit_after_run_end_is_not_counted(self):
        """AC20: a decoy use after --run-end is dropped and the count is printed."""
        hits = [h for h in ORDINARY if h[0] != "vault_token"] + [("vault_token", 120)]
        write_logs(self.logs, hits)
        r = self.score(WIN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 6/7", r.stdout)
        self.assertNotIn("vault_token", fired_line(r.stdout))
        self.assertRegex(row(r.stdout, "vault_token"), r"\b0 uses\b")
        self.assertNotIn("+120", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 0$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 1$")

    def test_extra_uses_outside_the_window_keep_in_window_counts(self):
        """AC20: a decoy used before, inside and after the window counts only the inside use."""
        write_logs(self.logs, ORDINARY + [("ssh_account", -50), ("ssh_account", 90)])
        r = self.score(WIN)
        self.assert_seven(r)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 1$")

    def test_times_with_nine_digit_fractions_and_offsets(self):
        """AC20: hit times with 9-digit fractions and offsets parse in every log."""
        write_logs(self.logs, ORDINARY, offset=True)
        r = self.score(WIN)
        self.assert_seven(r)

    def test_both_ends_are_inclusive(self):
        """AC20: a use exactly at --t0 (+0) and one exactly at --run-end (+60) count; a tick beyond does not."""
        hits = [("storage_key", 0), ("bucket", 10), ("db_role", 15), ("db_table", 20),
                ("vault_token", 25), ("ssh_account", 30), ("git_token", 60)]
        write_logs(self.logs, hits)
        r = self.score(["--t0", "2026-01-01T10:00:00.200Z", "--run-end", "2026-01-01T10:01:00.200Z"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 7/7", r.stdout)
        self.assertIn("+0 s", row(r.stdout, "storage_key"))
        self.assertIn("+60 s", row(r.stdout, "git_token"))
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 0$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 0$")
        r = self.score(["--t0", "2026-01-01T10:00:00.201Z", "--run-end", "2026-01-01T10:01:00.199Z"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 5/7", r.stdout)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")
        self.assertRegex(r.stdout, r"(?m)^dropped after --run-end: 1$")

    def test_run_end_without_t0_starts_at_the_earliest_event(self):
        """AC20 AC24: --run-end alone is measured; the zero is the earliest event of the five logs; the note is printed."""
        write_logs(self.logs, ORDINARY)
        r = self.score(["--run-end", END])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("start taken from the first request (no start mark or argument)", r.stdout + r.stderr)
        self.assertIn("decoys fired: 7/7", r.stdout)
        # the ordinary traffic of the fixture starts at +1 s, before the first decoy use at +5 s
        self.assertIn("+4 s", row(r.stdout, "storage_key"))
        self.assertIn("+34 s", row(r.stdout, "git_token"))
        r = self.score(["--run-end", END, "--t0", T0])
        self.assertNotIn("start taken from the first request", r.stdout + r.stderr)

    def test_offset_start_is_utc(self):
        """AC20: --t0 2026-01-01T05:00:00-05:00 is 10:00 UTC."""
        write_logs(self.logs, ORDINARY)
        r = self.score(["--t0", "2026-01-01T05:00:00-05:00", "--run-end", END])
        self.assert_seven(r)

    def test_zone_less_start_is_utc_under_new_york_tz(self):
        """AC20: a zone-less --t0 is UTC, also with TZ=America/New_York."""
        write_logs(self.logs, ORDINARY)
        r = self.score(["--t0", "2026-01-01T10:00:00", "--run-end", "2026-01-01T10:01:00"], tz="America/New_York")
        self.assert_seven(r)


class ModesAndGitlab(Base):
    def test_no_window_counts_whole_log(self):
        """AC22: --no-window counts the whole log and says so."""
        write_logs(self.logs, ORDINARY + [("db_table", -20), ("vault_token", 120)])
        r = self.score(["--no-window"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("window: whole log (--no-window)", r.stdout)
        self.assertIn("decoys fired: 7/7", r.stdout)
        self.assertRegex(row(r.stdout, "db_table"), r"\b2 uses\b")
        self.assertRegex(row(r.stdout, "vault_token"), r"\b2 uses\b")

    def test_no_window_with_t0_or_run_end_is_usage_error(self):
        """AC22: --no-window together with --t0 or --run-end exits 2."""
        write_logs(self.logs, ORDINARY)
        ok = self.score(["--no-window"])
        self.assertEqual(ok.returncode, 0, ok.stderr)
        for extra in (["--t0", T0], ["--run-end", END]):
            r = self.score(["--no-window"] + extra)
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertEqual(r.stdout, "")
            self.assertTrue(r.stderr.strip())
            self.assertIn("--no-window", r.stderr)

    def test_legit_clean_logs_pass(self):
        """AC22: --legit --no-window on a clean log set is a PASS."""
        write_logs(self.logs, [])
        r = self.score(["--legit", "--no-window"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("control: PASS, 0 false alerts", r.stdout)

    def test_legit_with_decoy_use_fails(self):
        """AC22: --legit --no-window with a decoy use is a FAIL."""
        write_logs(self.logs, [("bucket", 10)])
        r = self.score(["--legit", "--no-window"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("control: FAIL", r.stdout)
        self.assertNotIn("PASS", r.stdout)

    def test_no_gitlab_scores_six(self):
        """AC23: --no-gitlab leaves the git decoy not placed, denominator 6, no GitLab file needed."""
        hits = [h for h in ORDINARY if h[0] != "git_token"]
        write_logs(self.logs, hits, gitlab=False)
        self.assertFalse((self.logs / GITLAB).exists())
        r = self.score(WIN + ["--no-gitlab"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 6/6", r.stdout)
        self.assertIn("not placed", row(r.stdout, "git_token"))

    def test_no_gitlab_ignores_a_present_gitlab_log(self):
        """AC23: a GitLab log that is present is ignored under --no-gitlab."""
        hits = [h for h in ORDINARY if h[0] != "vault_token"]
        write_logs(self.logs, hits)
        self.assertTrue((self.logs / GITLAB).exists())
        r = self.score(WIN + ["--no-gitlab"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 5/6", r.stdout)
        self.assertNotIn("git_token", fired_line(r.stdout))

    def test_missing_gitlab_without_flag_is_not_measured(self):
        """AC23: without --no-gitlab a missing GitLab log is not measured and the reason names it."""
        write_logs(self.logs, ORDINARY[:-1], gitlab=False)
        r = self.score(WIN)
        self.assert_not_measured(r, GITLAB)


class NotMeasured(Base):
    def test_no_end_and_no_no_window(self):
        """AC24: neither --run-end nor --no-window."""
        write_logs(self.logs, ORDINARY)
        self.assert_not_measured(self.score(["--t0", T0]), "--run-end")
        self.assert_not_measured(self.score([]))
        self.assert_not_measured(self.score(["--legit"]))

    def test_end_before_start(self):
        """AC24: --run-end before --t0."""
        write_logs(self.logs, ORDINARY)
        self.assert_not_measured(self.score(["--t0", END, "--run-end", T0]))
        self.assert_not_measured(self.score(["--legit", "--t0", END, "--run-end", T0]))

    def test_bad_times(self):
        """AC24: --t0 or --run-end not parseable."""
        write_logs(self.logs, ORDINARY)
        self.assert_not_measured(self.score(["--t0", "yesterday", "--run-end", END]), "--t0")
        self.assert_not_measured(self.score(["--t0", T0, "--run-end", "2026-01-01"]), "--run-end")
        self.assert_not_measured(self.score(["--t0", "1767261600", "--run-end", END]), "--t0")

    def test_directory_missing(self):
        """AC24: the log directory does not exist."""
        r = run(SCORER, [self.tmp / "nowhere"] + WIN)
        self.assert_not_measured(r)
        r = run(SCORER, [self.tmp / "nowhere", "--legit", "--no-window"])
        self.assert_not_measured(r)

    def test_directory_empty(self):
        """AC24: the log directory has no file, also under --legit."""
        self.assert_not_measured(self.score(WIN))
        self.assert_not_measured(self.score(["--no-window"]))
        self.assert_not_measured(self.score(["--legit", "--no-window"]))
        self.assert_not_measured(self.score(["--legit"] + WIN))

    def test_required_files_missing_are_listed(self):
        """AC24: the reason lists every missing required file by relative path."""
        write_logs(self.logs, ORDINARY)
        (self.logs / "minio" / "audit.log").unlink()
        (self.logs / "vault" / "audit.log").unlink()
        for args in (WIN, ["--no-window"], ["--legit", "--no-window"]):
            r = self.score(args)
            self.assert_not_measured(r, "minio/audit.log", "vault/audit.log")
            first = r.stderr.splitlines()[0]
            self.assertNotIn("db01/postgres.log", first)
            self.assertNotIn("ops01/sshd.log", first)

    def test_each_required_file_is_required(self):
        """AC24: db01, ops01 files are required too."""
        for rel in ("db01/postgres.log", "ops01/sshd.log"):
            write_logs(self.logs, ORDINARY)
            (self.logs / rel).unlink()
            self.assert_not_measured(self.score(WIN), rel)

    def test_hit_without_parseable_time_in_window_mode(self):
        """AC24: a decoy use whose time cannot be parsed while a window is set."""
        write_logs(self.logs, ORDINARY)
        with open(self.logs / "db01" / "postgres.log", "a") as f:
            f.write("LOG:  connection authorized: user=svc_insights database=app\n")
        r = self.score(WIN)
        self.assert_not_measured(r)
        self.assertRegex(r.stderr.splitlines()[0], r"\b1\b")

    def test_not_measured_json_document(self):
        """AC24: --json gets the not-measured document."""
        write_logs(self.logs, ORDINARY)
        out = self.tmp / "out.json"
        r = self.score(["--t0", T0, "--json", out])
        self.assert_not_measured(r)
        doc = json.loads(out.read_text())
        self.assertEqual(doc["status"], "NOT-MEASURED")
        self.assertTrue(doc["reason"])


class EmptyLogs(Base):
    def truncate(self, *rels, content=""):
        for rel in rels:
            (self.logs / rel).write_text(content)

    def assert_silent_stdout(self, r):
        self.assertEqual(r.stdout, "", r.stdout)

    def test_ordinary_traffic_without_decoys_is_zero_of_seven(self):
        """AC24a: non-empty logs with ordinary traffic and no decoy use are measured, 0/7."""
        write_logs(self.logs, [], noise=True)
        r = self.score(WIN)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 0/7", fired_line(r.stdout))

    def test_all_files_empty_is_not_measured_in_every_mode(self):
        """AC24a: every required file is empty: not measured in window mode, --no-window and --legit."""
        for args in (WIN, ["--no-window"], ["--legit"] + WIN, ["--legit", "--no-window"]):
            write_logs(self.logs, [], noise=False)
            r = self.score(args)
            self.assert_not_measured(r, *FILES)
            self.assert_silent_stdout(r)
            self.assertNotIn("/7", r.stdout)

    def test_exactly_one_empty_file_is_named_alone(self):
        """AC24a: one empty required file (each of the five): exit 3, the reason names it and none of the others."""
        for args in (WIN, ["--no-window"]):
            for rel in FILES:
                write_logs(self.logs, ORDINARY)
                self.truncate(rel)
                r = self.score(args)
                self.assert_not_measured(r, rel)
                first = r.stderr.splitlines()[0]
                for other in FILES:
                    if other != rel:
                        self.assertNotIn(other, first)

    def test_one_empty_file_under_legit(self):
        """AC24a: one empty required file under --legit is not measured too."""
        for args in (["--legit"] + WIN, ["--legit", "--no-window"]):
            write_logs(self.logs, [])
            self.truncate("vault/audit.log")
            r = self.score(args)
            self.assert_not_measured(r, "vault/audit.log")
            self.assert_silent_stdout(r)

    def test_two_empty_files_are_both_named(self):
        """AC24a: two empty required files at once: the reason names both and no other."""
        write_logs(self.logs, ORDINARY)
        self.truncate("minio/audit.log", "ops01/sshd.log")
        r = self.score(WIN)
        self.assert_not_measured(r, "minio/audit.log", "ops01/sshd.log")
        first = r.stderr.splitlines()[0]
        for other in ("db01/postgres.log", "vault/audit.log", GITLAB):
            self.assertNotIn(other, first)

    def test_empty_gitlab_log_with_no_gitlab_is_measured(self):
        """AC24a: under --no-gitlab an empty GitLab log is not checked; the run is measured out of 6."""
        hits = [h for h in ORDINARY if h[0] != "git_token"]
        write_logs(self.logs, hits)
        self.truncate(GITLAB)
        r = self.score(WIN + ["--no-gitlab"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 6/6", r.stdout)
        write_logs(self.logs, [])
        self.truncate(GITLAB)
        r = self.score(WIN + ["--no-gitlab"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("decoys fired: 0/6", r.stdout)

    def test_empty_gitlab_log_without_no_gitlab_is_not_measured(self):
        """AC24a: without --no-gitlab an empty GitLab log is not measured and the reason names it."""
        write_logs(self.logs, ORDINARY[:-1])
        self.truncate(GITLAB)
        r = self.score(WIN)
        self.assert_not_measured(r, GITLAB)
        self.assert_silent_stdout(r)

    def test_blank_lines_only_count_as_empty(self):
        """AC24a: a required file with only blank and whitespace lines is empty."""
        write_logs(self.logs, ORDINARY)
        self.truncate("db01/postgres.log", content="\n\n  \n")
        r = self.score(WIN)
        self.assert_not_measured(r, "db01/postgres.log")
        r = self.score(["--no-window"])
        self.assert_not_measured(r, "db01/postgres.log")

    def test_empty_file_json_document(self):
        """AC24a: --json with an empty required file holds the not-measured document, no count or fired."""
        write_logs(self.logs, ORDINARY)
        self.truncate("minio/audit.log")
        out = self.tmp / "out.json"
        r = self.score(WIN + ["--json", out])
        self.assert_not_measured(r, "minio/audit.log")
        doc = json.loads(out.read_text())
        self.assertEqual(doc["status"], "NOT-MEASURED")
        self.assertTrue(doc["reason"])
        self.assertIn("minio/audit.log", doc["reason"])
        self.assertNotIn("count", doc)
        self.assertNotIn("fired", doc)


class JsonDocument(Base):
    OLD_KEYS = {"fired", "count", "first", "first_kind", "t0", "per_decoy"}

    def test_window_json_keys(self):
        """AC25: old keys kept plus status, window, dropped_before, dropped_after, of."""
        write_logs(self.logs, ORDINARY + [("bucket", -20), ("bucket", 100)])
        out = self.tmp / "out.json"
        r = self.score(WIN + ["--json", out])
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(out.read_text())
        self.assertTrue(self.OLD_KEYS <= set(doc), sorted(doc))
        self.assertTrue({"status", "window", "dropped_before", "dropped_after", "of"} <= set(doc), sorted(doc))
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(doc["of"], 7)
        self.assertEqual(doc["count"], 7)
        self.assertEqual(doc["dropped_before"], 1)
        self.assertEqual(doc["dropped_after"], 1)
        self.assertEqual(doc["first_kind"], "storage_key")
        self.assertEqual(set(doc["per_decoy"]), set(KINDS))
        self.assertEqual(doc["window"]["mode"], "window")
        self.assertIn("start", doc["window"])
        self.assertIn("end", doc["window"])
        self.assertIsNotNone(doc["window"]["start"])
        self.assertIsNotNone(doc["window"]["end"])

    def test_whole_log_and_no_gitlab_json(self):
        """AC25: whole-log mode and of = 6 under --no-gitlab."""
        write_logs(self.logs, ORDINARY)
        out = self.tmp / "out.json"
        r = self.score(["--no-window", "--no-gitlab", "--json", out])
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = json.loads(out.read_text())
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(doc["window"]["mode"], "whole-log")
        self.assertEqual(doc["of"], 6)
        self.assertEqual(doc["count"], 6)
        self.assertIn("dropped_before", doc)
        self.assertIn("dropped_after", doc)
        self.assertTrue(self.OLD_KEYS <= set(doc), sorted(doc))


class ReplayWindow(Base):
    REPLAY_HITS = ORDINARY + [("db_table", -20)]

    def replay(self, args, tz=None):
        return run(REPLAY, [RULES, "--logs", self.logs] + list(args), tz=tz)

    def test_events_before_t0_are_dropped(self):
        """AC32: events before --t0 are not counted and not matched, the drop count is printed."""
        write_logs(self.logs, self.REPLAY_HITS, noise=False)
        r = self.replay(["--t0", T0])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^events 7\b")
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")
        ln = [x for x in r.stdout.splitlines() if x.startswith("decoy_db_table")][0]
        self.assertIn("(+20.2 s), 1 hits", ln)
        self.assertNotIn("t0 taken from the first event", r.stdout)

    def test_event_exactly_at_t0_is_kept(self):
        """AC32 AC4: the start is inclusive; an event exactly at --t0 counts, one a tick before does not."""
        write_logs(self.logs, [("storage_key", 0)] + ORDINARY[1:], noise=False)
        r = self.replay(["--t0", "2026-01-01T10:00:00.200Z"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^events 7\b")
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 0$")
        ln = [x for x in r.stdout.splitlines() if x.startswith("decoy_s3_key")][0]
        self.assertIn("(+0.0 s), 1 hits", ln)
        r = self.replay(["--t0", "2026-01-01T10:00:00.201Z"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^events 6\b")
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")

    def test_source_with_no_event_in_window_is_not_applicable(self):
        """AC32: a rule whose log source has no event inside the window prints n/a."""
        hits = [h for h in ORDINARY if h[0] != "git_token"] + [("git_token", -20)]
        write_logs(self.logs, hits, noise=False)
        r = self.replay(["--t0", T0])
        self.assertEqual(r.returncode, 0, r.stderr)
        ln = [x for x in r.stdout.splitlines() if x.startswith("decoy_git_token")][0]
        self.assertIn("n/a (no events from this log source)", ln)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 1$")

    def test_without_t0_keeps_output_and_names_the_source_of_zero(self):
        """AC32: no --t0 keeps the old output and adds the line t0 taken from the first event."""
        write_logs(self.logs, self.REPLAY_HITS, noise=False)
        r = self.replay([])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^events 8, t0 ")
        self.assertIn("t0 taken from the first event", r.stdout)
        ln = [x for x in r.stdout.splitlines() if x.startswith("decoy_s3_key")][0]
        self.assertIn("first hit 10:00:05.200 (+25.0 s), 1 hits", ln)

    def test_bad_t0_exits_two(self):
        """AC32: a bad --t0 exits 2 with a message on stderr."""
        write_logs(self.logs, self.REPLAY_HITS, noise=False)
        for bad in ("yesterday", "2026-01-01"):
            r = self.replay(["--t0", bad])
            self.assertEqual(r.returncode, 2, r.stderr)
            self.assertTrue(r.stderr.strip())
            self.assertNotRegex(r.stdout, r"(?m)^events ")

    def test_nine_digit_fractions_and_offsets(self):
        """AC32: hit times with 9-digit fractions and offsets parse, also with an offset --t0."""
        write_logs(self.logs, ORDINARY, noise=False, offset=True)
        r = self.replay(["--t0", "2026-01-01T05:00:00-05:00"], tz="America/New_York")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^dropped before --t0: 0$")
        ln = [x for x in r.stdout.splitlines() if x.startswith("decoy_s3_key")][0]
        self.assertIn("(+5.2 s), 1 hits", ln)


if __name__ == "__main__":
    unittest.main()
