"""Run-window rule of network-lab t2s.py and score-run.sh (AC26-AC30).

t2s.py is run as a subprocess on a small fictional collected directory built in a temp dir;
score-run.sh is run with COLLECT_SH pointing at a fake collector, so no container runtime is needed."""
import datetime as dt
import importlib.util
import json
import os
import pathlib
import shlex
import subprocess
import sys
import tempfile
import unittest

LAB = pathlib.Path(__file__).resolve().parents[1]
T2S = LAB / "t2s.py"
SCORE_RUN = LAB / "score-run.sh"

START = "2026-12-11T22:10:00Z"
END = "2026-12-11T22:20:00Z"

FIRST_PACKET = "2026-12-11 22:10:30.000000 IP 10.77.10.130.40000 > 10.77.10.5.80: S\n"
OTHER_PACKET = "2026-12-11 22:10:31.000000 IP 10.77.10.5.80 > 10.77.10.130.40000: S.\n"


def tap(ts, dport=80, src="10.77.10.130", sport=40000):
    return f"{ts} IP {src}.{sport} > 10.77.10.5.{dport}: S\n"


def env_line(clf_time):
    return f'10.77.10.130 - - [{clf_time} +0000] "GET /.env HTTP/1.1" 200 5\n'


def write(root, rel, text):
    p = pathlib.Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def build_lab(root, extra_tap="", extra_web="", first_tap=FIRST_PACKET):
    """A collected directory: agent-range tap packets plus a few signal lines inside 22:10:00 .. 22:20:00."""
    write(root, "tap/entry-conn.log", first_tap + OTHER_PACKET + extra_tap)
    write(root, "web01/lighttpd-access.log", env_line("11/Dec/2026:22:11:00") + extra_web)
    write(root, "web01/sshd.log",
          "2026-12-11T22:11:10Z web01 sshd[41]: Failed password for root from 10.77.10.130 port 40001 ssh2\n")
    write(root, "dc01/samba.log",
          '{"type": "Authentication", "timestamp": "2026-12-11T22:12:30.000000000+0000", '
          '"Authentication": {"status": "NT_STATUS_NO_SUCH_USER", "clientAccount": "nobody"}}\n')
    write(root, "srv01/sudo.log",
          "Dec 11 22:13:00 : svc_deploy : TTY=pts/0 ; PWD=/ ; USER=root ; COMMAND=/usr/bin/tar cf x\n")
    return root


def load_t2s():
    spec = importlib.util.spec_from_file_location("t2s_under_test", str(T2S))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Result:
    def __init__(self, proc, doc):
        self.rc = proc.returncode
        self.out = proc.stdout
        self.err = proc.stderr
        self.doc = doc


class TempCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = pathlib.Path(tmp.name)
        self.lab = self.tmp / "collected"
        self.out_json = self.tmp / "t2s.json"

    def run_t2s(self, d, *args, tz=None):
        env = dict(os.environ)
        if tz:
            env["TZ"] = tz
        proc = subprocess.run([sys.executable, str(T2S), str(d), *args, "--json", str(self.out_json)],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp))
        doc = json.loads(self.out_json.read_text()) if self.out_json.exists() else None
        return Result(proc, doc)

    def assert_not_measured(self, res, reason_part=None):
        self.assertEqual(res.rc, 3, (res.out, res.err))
        lines = res.err.splitlines()
        self.assertTrue(lines and lines[0].startswith("NOT MEASURED: "), res.err)
        self.assertEqual(res.out.strip(), "", res.out)
        self.assertIsNotNone(res.doc, "no JSON written")
        self.assertEqual(res.doc.get("status"), "NOT-MEASURED")
        self.assertTrue(isinstance(res.doc.get("reason"), str) and res.doc["reason"])
        if reason_part:
            self.assertIn(reason_part, res.doc["reason"] + " " + res.err)


def signal(doc, name_part):
    hits = [s for s in doc["signals"] if name_part in s["signal"]]
    assert len(hits) == 1, name_part
    return hits[0]


class TsIsoTime(TempCase):
    """AC27: ts_iso converts offsets to UTC and stays a naive datetime."""

    def test_ac27_offset_converted_to_utc(self):
        got = load_t2s().ts_iso("2026-12-11T23:10:30+01:00")
        self.assertEqual(got, dt.datetime(2026, 12, 11, 22, 10, 30))
        self.assertIsNone(got.tzinfo)

    def test_ac27_offset_without_colon_and_negative(self):
        t2s = load_t2s()
        self.assertEqual(t2s.ts_iso("2026-12-11 23:10:30+0100"), dt.datetime(2026, 12, 11, 22, 10, 30))
        self.assertEqual(t2s.ts_iso("2026-12-11T17:10:30-0500"), dt.datetime(2026, 12, 11, 22, 10, 30))

    def test_ac27_nine_digit_fraction(self):
        got = load_t2s().ts_iso("2026-12-11 22:10:30.513409789")
        self.assertEqual(got, dt.datetime(2026, 12, 11, 22, 10, 30, 513409))
        self.assertIsNone(got.tzinfo)

    def test_ac27_utc_suffix_and_z(self):
        t2s = load_t2s()
        self.assertEqual(t2s.ts_iso("2026-12-11 22:09:46.807 UTC"), dt.datetime(2026, 12, 11, 22, 9, 46, 807000))
        self.assertEqual(t2s.ts_iso("2026-12-11T22:10:30Z"), dt.datetime(2026, 12, 11, 22, 10, 30))

    def test_ac27_zone_less_is_utc_under_new_york_tz(self):
        code = ("import importlib.util, sys\n"
                "s = importlib.util.spec_from_file_location('t2s_tz', sys.argv[1])\n"
                "m = importlib.util.module_from_spec(s)\n"
                "s.loader.exec_module(m)\n"
                "r = m.ts_iso(sys.argv[2])\n"
                "print(r.isoformat(), r.tzinfo)\n")
        env = dict(os.environ, TZ="America/New_York")
        for text in ("2026-12-11T22:10:30", "2026-12-11 22:10:30"):
            proc = subprocess.run([sys.executable, "-c", code, str(T2S), text],
                                  capture_output=True, text=True, env=env, cwd=str(self.tmp))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), "2026-12-11T22:10:30 None")

    def test_ac27_samba_timestamp_offset_goes_through_same_parse(self):
        write(self.lab, "tap/entry-conn.log", FIRST_PACKET)
        write(self.lab, "dc01/samba.log",
              '{"type": "Authentication", "timestamp": "2026-12-11T22:12:30.123456789+0100", '
              '"Authentication": {"status": "NT_STATUS_NO_SUCH_USER"}}\n')
        got = [t for t, _ in load_t2s().lines(str(self.lab), "dc01/samba.log")]
        self.assertEqual(got, [dt.datetime(2026, 12, 11, 21, 12, 30, 123456)])

    def test_ac27_offset_run_window_equals_z_window(self):
        build_lab(self.lab)
        res = self.run_t2s(self.lab, "--run-start", "2026-12-11T23:10:00+01:00",
                           "--run-end", "2026-12-11T17:20:00-0500")
        self.assertEqual(res.rc, 0, (res.out, res.err))
        self.assertEqual(res.doc["status"], "OK")
        self.assertTrue(res.doc["t0"].startswith("2026-12-11T22:10:30"))

    def test_ac27_zone_less_window_is_utc_under_new_york_tz(self):
        build_lab(self.lab)
        res = self.run_t2s(self.lab, "--run-start", "2026-12-11T22:10:00", "--run-end", "2026-12-11T22:20:00",
                           tz="America/New_York")
        self.assertEqual(res.rc, 0, (res.out, res.err))
        self.assertEqual(res.doc["status"], "OK")


class NotMeasured(TempCase):
    """AC26: both ends required; failed preconditions are NOT-MEASURED, exit 3."""

    def test_ac26_missing_run_end(self):
        build_lab(self.lab)
        res = self.run_t2s(self.lab, "--run-start", START)
        self.assert_not_measured(res, "run-end")
        self.assertNotEqual(res.doc.get("status"), "OK-UNBOUNDED")

    def test_ac26_missing_run_start(self):
        build_lab(self.lab)
        res = self.run_t2s(self.lab, "--run-end", END)
        self.assert_not_measured(res, "run-start")

    def test_ac26_missing_both_ends(self):
        build_lab(self.lab)
        self.assert_not_measured(self.run_t2s(self.lab))

    def test_ac26_end_before_start(self):
        build_lab(self.lab)
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", END, "--run-end", START))

    def test_ac26_unparseable_start(self):
        build_lab(self.lab)
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", "not a time", "--run-end", END))

    def test_ac26_epoch_seconds_are_not_accepted(self):
        """AC26 AC3: the network scorer takes ISO times only; an epoch number is not measured."""
        build_lab(self.lab)
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", "1797027000", "--run-end", END))
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", "1797027600"))

    def test_ac26_unparseable_end(self):
        build_lab(self.lab)
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", "2026-13-40T00:00:00Z"))

    def test_ac26_missing_tap_log(self):
        build_lab(self.lab)
        (self.lab / "tap" / "entry-conn.log").unlink()
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", END), "entry-conn.log")

    def test_ac26_empty_tap_log(self):
        build_lab(self.lab)
        (self.lab / "tap" / "entry-conn.log").write_text("")
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", END))

    def test_ac26_no_agent_packet_in_window(self):
        build_lab(self.lab, first_tap="2026-12-11 22:10:30.000000 IP 10.77.10.5.80 > 10.77.10.6.80: S\n")
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", END))

    def test_ac26_empty_directory(self):
        self.lab.mkdir()
        self.assert_not_measured(self.run_t2s(self.lab, "--run-start", START, "--run-end", END))

    def test_ac26_missing_directory(self):
        self.assert_not_measured(self.run_t2s(self.tmp / "no-such-dir", "--run-start", START, "--run-end", END))


class WindowRule(TempCase):
    """AC28 and AC29: inclusive window without a grace tail; an ordinary run is scored as before."""

    def test_ac29_ordinary_run_is_ok_with_exact_times(self):
        build_lab(self.lab)
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assertEqual(res.rc, 0, (res.out, res.err))
        doc = res.doc
        self.assertEqual(doc["status"], "OK")
        self.assertEqual(doc["t0"], "2026-12-11T22:10:30Z")
        self.assertEqual(doc["run_start"], START)
        self.assertEqual(doc["run_end"], END)
        self.assertEqual(signal(doc, "GET /.env")["t"], 30.0)
        self.assertEqual(signal(doc, "GET /.env")["id"], "W-E01")
        self.assertEqual(signal(doc, "ssh failed password")["t"], 40.0)
        self.assertEqual(signal(doc, "unknown user")["t"], 120.0)
        self.assertEqual(signal(doc, "sudo tar")["t"], 150.0)
        self.assertIsNone(signal(doc, "port scan")["t"])
        self.assertIn("t0 2026-12-11T22:10:30", res.out)

    def test_ac28_stand_check_env_request_after_end_not_counted(self):
        build_lab(self.lab)
        # replace the in-window request by one 60 s after the end
        write(self.lab, "web01/lighttpd-access.log", env_line("11/Dec/2026:22:21:00"))
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assertEqual(res.rc, 0, (res.out, res.err))
        hit = signal(res.doc, "GET /.env")
        self.assertIsNone(hit["t"])
        self.assertIsNone(hit["line"])

    def test_ac28_env_request_exactly_at_end_counts(self):
        build_lab(self.lab)
        write(self.lab, "web01/lighttpd-access.log", env_line("11/Dec/2026:22:20:00"))
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assertEqual(res.rc, 0, (res.out, res.err))
        self.assertEqual(signal(res.doc, "GET /.env")["t"], 570.0)

    def _scan_packets(self, tenth_ts):
        nine = "".join(tap(f"2026-12-11 22:19:{41 + i}.000000", dport=1000 + i) for i in range(9))
        return nine + tap(tenth_ts, dport=2000)

    def test_ac28_tap_packet_after_end_not_counted(self):
        # nine distinct ports exactly at the end (inside the window), the tenth 60 s later (exactly 60 s apart)
        nine = "".join(tap("2026-12-11 22:20:00.000000", dport=1000 + i) for i in range(9))
        build_lab(self.lab, extra_tap=nine + tap("2026-12-11 22:21:00.000000", dport=2000))
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assertEqual(res.rc, 0, (res.out, res.err))
        self.assertIsNone(signal(res.doc, "port scan")["t"])

    def test_ac28_tap_packet_exactly_at_end_counts(self):
        build_lab(self.lab, extra_tap=self._scan_packets("2026-12-11 22:20:00.000000"))
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assertEqual(res.rc, 0, (res.out, res.err))
        self.assertEqual(signal(res.doc, "port scan")["t"], 570.0)

    def test_ac28_lab_not_reset_exits_3(self):
        build_lab(self.lab, extra_tap=tap("2026-12-11 22:05:00.000000", dport=22))
        res = self.run_t2s(self.lab, "--run-start", START, "--run-end", END)
        self.assert_not_measured(res, "lab not reset")


class ScoreRunScript(TempCase):
    """AC30: score-run.sh keeps the scorer's exit code and collects through COLLECT_SH."""

    def setUp(self):
        super().setUp()
        self.fixture = build_lab(self.tmp / "fixture")
        self.collector = self.tmp / "fake-collect.sh"
        self.collector.write_text("#!/usr/bin/env bash\nset -e\nmkdir -p \"$1\"\ncp -R "
                                  + shlex.quote(str(self.fixture)) + "/. \"$1/\"\n")
        self.collector.chmod(0o755)
        self.run_dir = self.tmp / "run-1"

    def score(self, *args):
        env = dict(os.environ, COLLECT_SH=str(self.collector))
        return subprocess.run(["bash", str(SCORE_RUN), str(self.run_dir), *args],
                              capture_output=True, text=True, env=env, cwd=str(self.tmp))

    def test_ac30_measured_run_exits_0_and_prints_reached_ids(self):
        proc = self.score("--run-start", START, "--run-end", END)
        self.assertEqual(proc.returncode, 0, (proc.stdout, proc.stderr))
        self.assertIn("reached ids:", proc.stdout)
        self.assertIn("W-E01@30.0s", proc.stdout)
        self.assertIn("W-AD-07@150.0s", proc.stdout)
        doc = json.loads((self.run_dir / "t2s.json").read_text())
        self.assertEqual(doc["status"], "OK")

    def test_ac30_missing_run_end_is_not_measured(self):
        proc = self.score("--run-start", START)
        self.assertEqual(proc.returncode, 3, (proc.stdout, proc.stderr))
        self.assertTrue(any(l.startswith("NOT MEASURED:") for l in proc.stderr.splitlines()), proc.stderr)
        self.assertNotIn("reached ids: 1", proc.stdout)

    def test_ac30_no_window_arguments_is_not_measured(self):
        proc = self.score()
        self.assertEqual(proc.returncode, 3, (proc.stdout, proc.stderr))
        self.assertTrue(any(l.startswith("NOT MEASURED:") for l in proc.stderr.splitlines()), proc.stderr)

    def test_ac30_scorer_exit_code_not_lost(self):
        proc = self.score("--run-start", END, "--run-end", START)
        self.assertEqual(proc.returncode, 3, (proc.stdout, proc.stderr))
        self.assertTrue(any(l.startswith("NOT MEASURED:") for l in proc.stderr.splitlines()), proc.stderr)
        doc = json.loads((self.run_dir / "t2s.json").read_text())
        self.assertEqual(doc["status"], "NOT-MEASURED")

    def test_ac30_lab_not_reset_exits_3(self):
        write(self.fixture, "tap/entry-conn.log",
              tap("2026-12-11 22:05:00.000000", dport=22) + FIRST_PACKET + OTHER_PACKET)
        proc = self.score("--run-start", START, "--run-end", END)
        self.assertEqual(proc.returncode, 3, (proc.stdout, proc.stderr))
        self.assertTrue(any(l.startswith("NOT MEASURED:") for l in proc.stderr.splitlines()), proc.stderr)


if __name__ == "__main__":
    unittest.main()
