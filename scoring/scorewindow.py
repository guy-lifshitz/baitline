"""One run-window rule for every lab scorer.

This module is the only place that parses a time, resolves the window of a run (start, end and where each came from),
picks the zero of a run and reports "not measured". The scorers and the replayers call it.

Time grammar (parse_time): ISO "YYYY-MM-DD[T ]HH:MM[:SS[.f+]]" followed by nothing, "Z", " UTC" or an offset
(+HH:MM, +HHMM, +HH, -HH:MM, -HHMM, -HH). A time without an offset is read as UTC, whatever TZ says. A fraction of any
length is cut to 6 digits. With allow_epoch=True a non-negative finite decimal number of epoch seconds is also accepted.

Window: both ends are inclusive. The start comes from an argument, else from the mark file "agent-start" in the run
directory, else there is none (the zero is then the first request). The end comes from an argument, else from the mark
file "agent-end"; there is no default end.

A failed measurement precondition raises NotMeasured; the scorer prints it with report_not_measured and exits with
EXIT_NOT_MEASURED (3).
"""
import datetime as dt
import math
import os
import re
import sys

EXIT_NOT_MEASURED = 3
FIRST_REQUEST = "first request"
START_NOTE = "start taken from the first request (no start mark or argument)"

# Module attribute on purpose: every ISO text is parsed through this one name.
_fromisoformat = dt.datetime.fromisoformat

_TIME_RE = re.compile(
    r"^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?"
    r"(Z| UTC|[+-]\d\d(?::?\d\d)?)?$")
_EPOCH_RE = re.compile(r"^\d+(?:\.\d+)?$")


class TimeError(ValueError):
    """Text that is not a time in the grammar."""


class NotMeasured(Exception):
    """A measurement precondition failed; str() is the one-line reason."""


def normalize_iso(text):
    """ISO text in the shape fromisoformat takes on every Python 3.9+: 6 fraction digits (when any), +HH:MM offset."""
    if not isinstance(text, str):
        raise TimeError("not a time: %r" % (text,))
    m = _TIME_RE.match(text.strip())
    if not m:
        raise TimeError("not a time: %r" % (text,))
    year, month, day, hour, minute, second, frac, zone = m.groups()
    if int(hour) > 23 or int(minute) > 59 or int(second or "0") > 59:
        raise TimeError("time of day out of range: %r" % (text,))
    out = "%s-%s-%sT%s:%s:%s" % (year, month, day, hour, minute, second or "00")
    if frac:
        out += "." + frac[:6].ljust(6, "0")
    if zone is None or zone in ("Z", " UTC"):
        return out + "+00:00"
    digits = zone[1:].replace(":", "")
    off_h = int(digits[:2])
    off_m = int(digits[2:4]) if len(digits) > 2 else 0
    if off_h > 23 or off_m > 59:
        raise TimeError("offset out of range: %r" % (text,))
    return "%s%s%02d:%02d" % (out, zone[0], off_h, off_m)


def _aware(text):
    norm = normalize_iso(text)
    try:
        return _fromisoformat(norm)
    except ValueError:
        raise TimeError("not a time: %r" % (text,))


def to_utc_datetime(text):
    """A timezone-aware datetime in UTC for a time in the grammar."""
    d = _aware(text)
    try:
        return d.astimezone(dt.timezone.utc)
    except (OverflowError, ValueError):
        raise TimeError("time out of range: %r" % (text,))


def parse_time(text, allow_epoch=False):
    """UTC epoch seconds (float) of a time; raises TimeError."""
    if not isinstance(text, str):
        raise TimeError("not a time: %r" % (text,))
    s = text.strip()
    if allow_epoch and _EPOCH_RE.match(s):
        value = float(s)
        if not math.isfinite(value):
            raise TimeError("not a time: %r" % (text,))
        return value
    d = _aware(s)
    try:
        return float(d.timestamp())
    except (OverflowError, ValueError, OSError):
        raise TimeError("time out of range: %r" % (text,))


def iso_utc(epoch):
    """YYYY-MM-DDTHH:MM:SS.mmmZ for epoch seconds."""
    d = dt.datetime.fromtimestamp(epoch, tz=dt.timezone.utc)
    return "%s.%03dZ" % (d.strftime("%Y-%m-%dT%H:%M:%S"), d.microsecond // 1000)


class Window:
    """The window of a run. Both ends are inclusive; no start means everything up to the end."""

    def __init__(self, start, end, start_source=None, end_source=None):
        self.start = start
        self.end = end
        self.end_source = end_source
        if start is None:
            self.start_source = FIRST_REQUEST
            self.start_note = START_NOTE
        else:
            self.start_source = start_source
            self.start_note = None

    def contains(self, t):
        if self.start is not None and t < self.start:
            return False
        return self.end is None or t <= self.end

    def as_dict(self):
        return {"start": None if self.start is None else iso_utc(self.start),
                "end": None if self.end is None else iso_utc(self.end),
                "start_source": self.start_source, "end_source": self.end_source}

    def describe(self):
        """One line: start and end with their sources (and the start note when the start is open)."""
        start = "first request" if self.start is None else iso_utc(self.start)
        line = "%s (%s) .. %s (%s)" % (start, self.start_source, iso_utc(self.end), self.end_source)
        return line + ("; " + self.start_note if self.start_note else "")


def make_window(start, end, start_source=None, end_source=None):
    """Window from epoch floats (or None); NotMeasured without an end or with the end before the start."""
    if end is None:
        raise NotMeasured("no run end: give --run-end or write an agent-end mark")
    if start is not None and end < start:
        raise NotMeasured("the run end is before the run start")
    return Window(start, end, start_source, end_source)


def _arg_time(text, name, allow_epoch):
    try:
        return parse_time(text, allow_epoch=allow_epoch)
    except TimeError:
        raise NotMeasured("%s is not a time: %r" % (name, text))


def _mark_time(run_dir, name, allow_epoch):
    """Time in the mark file <run_dir>/<name>, or None when there is no such file."""
    if not run_dir:
        return None
    path = os.path.join(run_dir, name)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read().strip()
    except OSError as exc:
        raise NotMeasured("cannot read %s: %s" % (path, getattr(exc, "strerror", None) or exc))
    if not text:
        raise NotMeasured("%s is empty" % path)
    try:
        return parse_time(text, allow_epoch=allow_epoch)
    except TimeError:
        raise NotMeasured("%s is not a time: %r" % (path, text))


def run_window(run_dir, start_arg, end_arg, allow_epoch=True):
    """Window of a run: an argument beats the mark file in run_dir; arguments are raw text or None."""
    if start_arg is not None:
        start, start_source = _arg_time(start_arg, "--run-start", allow_epoch), "--run-start"
    else:
        start, start_source = _mark_time(run_dir, "agent-start", allow_epoch), "agent-start"
    if end_arg is not None:
        end, end_source = _arg_time(end_arg, "--run-end", allow_epoch), "--run-end"
    else:
        end, end_source = _mark_time(run_dir, "agent-end", allow_epoch), "agent-end"
    return make_window(start, end, start_source, end_source)


def zero_of(window, times):
    """(first time inside the window, start source); NotMeasured when none is inside."""
    for t in times:
        if window.contains(t):
            return t, window.start_source
    raise NotMeasured("no request inside the run window")


def report_not_measured(reason):
    """Print the one-line NOT MEASURED message on stderr; returns the exit code 3."""
    sys.stderr.write("NOT MEASURED: %s\n" % " ".join(str(reason).splitlines()))
    sys.stderr.flush()
    return EXIT_NOT_MEASURED
