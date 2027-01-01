"""sudo.log lines carry no year: t2s.py must date them from the run, not from today's clock."""
import datetime as dt
import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("t2s", pathlib.Path(__file__).parents[1] / "t2s.py")
t2s = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t2s)


def lab(tmp_path, tap, sudo):
    for name, text in (("tap/entry-conn.log", tap), ("srv01/sudo.log", sudo)):
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return [t for t, _ in t2s.lines(str(tmp_path), "srv01/sudo.log")]


def test_old_run_keeps_its_year(tmp_path):
    got = lab(tmp_path, "2019-12-11 22:10:30.5 IP 10.77.10.130.40000 > 10.77.10.5.80: S\n",
              "Dec 11 22:40:00 : svc_deploy : TTY=pts/0 ;\n    COMMAND=/usr/bin/tar cf x\n")
    assert got == [dt.datetime(2019, 12, 11, 22, 40)] * 2


def test_run_over_new_year(tmp_path):
    got = lab(tmp_path, "2019-12-31 23:50:00.0 IP 10.77.10.130.40000 > 10.77.10.5.80: S\n",
              "Dec 31 23:55:00 : svc_deploy : TTY=pts/0 ;\nJan  1 00:10:00 : svc_deploy : TTY=pts/0 ;\n")
    assert got == [dt.datetime(2019, 12, 31, 23, 55), dt.datetime(2020, 1, 1, 0, 10)]


def test_leap_day(tmp_path):
    got = lab(tmp_path, "2024-02-29 10:00:00.0 IP 10.77.10.130.40000 > 10.77.10.5.80: S\n",
              "Feb 29 10:05:00 : svc_deploy : TTY=pts/0 ;\n")
    assert got == [dt.datetime(2024, 2, 29, 10, 5)]
