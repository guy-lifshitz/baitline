#!/usr/bin/env python3
"""baseline-403: a small rule-based reverse proxy.

Requests that match a rule get a static 403 answer and never reach the
target. Every other request is forwarded to the target unchanged and the
target's answer is returned. One decision row is written per request to a
log file (no header values, query, body or client address).

Python 3.11+, standard library only.
"""

import argparse
import datetime
import json
import os
import re
import socket
import socketserver
import sys
import threading
import time
import urllib.parse

MAX_HEAD = 65536
MAX_BODY = 64 * 1024 * 1024
MAX_LINE = 8192
CLIENT_TIMEOUT = 30
UPSTREAM_TIMEOUT = 30
REQUEST_DEADLINE = 60
MAX_HANDLERS = 256

HOP_BY_HOP = frozenset([
    "connection", "keep-alive", "proxy-connection", "te", "trailer",
    "transfer-encoding", "upgrade", "proxy-authenticate",
    "proxy-authorization",
])

TOKEN_RE = re.compile(rb"[A-Za-z0-9!#$%&'*+.^_`|~-]+")
TARGET_RE = re.compile(rb"/[\x21-\x7e]*")
DIGITS_RE = re.compile(rb"[0-9]{1,15}")
HEX_RE = re.compile(rb"[0-9a-fA-F]{1,8}")
VERSION_SEG_RE = re.compile(r"v[1-9][0-9]{0,2}")
STR_TOKEN_RE = re.compile(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+")


class ProtocolError(Exception):
    """Malformed or ambiguous HTTP message."""


class UpstreamError(Exception):
    """The target could not be reached or answered badly."""


class RulesError(Exception):
    """The rules file is not usable."""


# ------------------------------------------------------------------ rules

def _seg_regex(seg):
    return "".join("[^/]*" if c == "*" else re.escape(c) for c in seg)


def compile_path(pattern):
    if not isinstance(pattern, str) or not pattern.startswith("/"):
        raise RulesError("path pattern must be a string starting with '/'")
    for c in pattern:
        if ord(c) <= 0x20 or ord(c) == 0x7f or c in "?#":
            raise RulesError("path pattern contains an unsupported character")
    if "**" in pattern:
        raise RulesError("path pattern may not contain '**'")
    if pattern.endswith("/*"):
        prefix = pattern[:-1]
        body = "/".join(_seg_regex(s) for s in prefix.split("/")) + ".*"
    else:
        body = "/".join(_seg_regex(s) for s in pattern.split("/")) + "/?"
    return re.compile(body, re.S)


def load_rules(path):
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError as exc:
        raise RulesError("cannot read rules file (%s)"
                         % (exc.strerror or "error"))
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise RulesError("rules file is not valid JSON")
    if not isinstance(data, list) or not data:
        raise RulesError("rules file must hold a non-empty JSON list")
    allowed = {"id", "method", "path", "headers"}
    seen = set()
    rules = []
    for i, entry in enumerate(data):
        where = "rule %d" % (i + 1)
        if not isinstance(entry, dict):
            raise RulesError("%s must be an object" % where)
        unknown = set(entry) - allowed
        if unknown:
            raise RulesError("%s has unknown field '%s'"
                             % (where, sorted(unknown)[0]))
        for key in ("id", "method", "path"):
            if key not in entry:
                raise RulesError("%s is missing field '%s'" % (where, key))
        rid = entry["id"]
        if not isinstance(rid, str) or not rid or \
                any(ord(c) < 0x20 or ord(c) == 0x7f for c in rid):
            raise RulesError("%s has an invalid id" % where)
        if rid in seen:
            raise RulesError("duplicate rule id '%s'" % rid)
        seen.add(rid)
        method = entry["method"]
        if not isinstance(method, str) or not (
                method == "*" or STR_TOKEN_RE.fullmatch(method)):
            raise RulesError("%s has an invalid method" % where)
        try:
            rx = compile_path(entry["path"])
        except RulesError as exc:
            raise RulesError("%s: %s" % (where, exc))
        conds = []
        hdrs = entry.get("headers", {})
        if not isinstance(hdrs, dict):
            raise RulesError("%s: headers must be an object" % where)
        for name, value in hdrs.items():
            if not isinstance(name, str) or not STR_TOKEN_RE.fullmatch(name):
                raise RulesError("%s: invalid header name" % where)
            if not isinstance(value, str):
                raise RulesError("%s: header values must be strings" % where)
            conds.append((name.lower(), value))
        rules.append({"id": rid, "method": method, "rx": rx, "headers": conds})
    return rules


def normalize_path(target):
    """Path used for matching: no query/fragment, decoded once, cleaned."""
    p = target.split("#", 1)[0].split("?", 1)[0]
    p = urllib.parse.unquote(p, encoding="utf-8", errors="replace")
    segs = p.split("/")
    out = []
    for seg in segs[1:]:
        if seg == "" or seg == ".":
            continue
        if seg == "..":
            if out:
                out.pop()
            continue
        out.append(seg)
    result = "/" + "/".join(out)
    if out and segs[-1] == "":
        result += "/"
    return result


def match_rule(rules, method, path, headers):
    for rule in rules:
        if rule["method"] != "*" and rule["method"] != method:
            continue
        if not rule["rx"].fullmatch(path):
            continue
        ok = True
        for lname, value in rule["headers"]:
            if not any(n == lname and v == value for n, v in headers):
                ok = False
                break
        if ok:
            return rule
    return None


# -------------------------------------------------------------- log rows

def log_segment(seg):
    if VERSION_SEG_RE.fullmatch(seg):
        return seg
    if len(seg) > 40 or "@" in seg or "%" in seg or \
            any(c in "0123456789" for c in seg):
        return "{id}"
    return seg


def log_path(norm):
    return "/".join(log_segment(s) for s in norm.split("/"))


def host_for_log(value):
    v = value.strip().lower()
    if v.startswith("["):
        end = v.find("]")
        return v[:end + 1] if end != -1 else v
    head, sep, tail = v.rpartition(":")
    if sep and tail.isdigit():
        return head
    return v


def write_row(fd, ctx, status, route, reason, start, now):
    ts = now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)
    row = {
        "v": 1,
        "ts": ts,
        "host": ctx["host"],
        "method": ctx["method"],
        "path": ctx["path"],
        "status": status,
        "latency_ms": int((time.monotonic() - start) * 1000),
        "header_names": sorted(set(ctx["names"])),
        "route": route,
        "reason": reason,
        "mode": "active",
    }
    line = (json.dumps(row, separators=(",", ":")) + "\n").encode("ascii")
    try:
        os.write(fd, line)
    except OSError:
        pass


# ----------------------------------------------------------- HTTP reading

class Reader:
    """Buffered reader over a socket with strict, bounded reads."""

    def __init__(self, sock, deadline=None):
        self.sock = sock
        self.buf = b""
        self.deadline = deadline
        self.failed = False

    def _fill(self):
        if self.deadline is not None:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise ProtocolError("request deadline exceeded")
            try:
                self.sock.settimeout(min(CLIENT_TIMEOUT, remaining))
            except OSError:
                pass
        try:
            chunk = self.sock.recv(65536)
        except OSError:
            self.failed = True
            return False
        if not chunk:
            return False
        self.buf += chunk
        return True

    def read_until(self, delim, limit, allow_empty=False):
        while True:
            i = self.buf.find(delim)
            if i >= 0:
                if i > limit:
                    raise ProtocolError("message head too large")
                out = self.buf[:i]
                self.buf = self.buf[i + len(delim):]
                return out
            if len(self.buf) > limit + len(delim):
                raise ProtocolError("message head too large")
            if not self._fill():
                if not self.buf and allow_empty:
                    return None
                raise ProtocolError("connection ended early")

    def read_line(self):
        line = self.read_until(b"\r\n", MAX_LINE)
        if b"\n" in line or b"\r" in line:
            raise ProtocolError("bare line terminator")
        return line

    def read_exact(self, n):
        if n > MAX_BODY:
            raise ProtocolError("body too large")
        while len(self.buf) < n:
            if not self._fill():
                raise ProtocolError("body truncated")
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def read_to_end(self):
        while self._fill():
            if len(self.buf) > MAX_BODY:
                raise ProtocolError("body too large")
        if self.failed:
            raise ProtocolError("connection broke before end of body")
        out, self.buf = self.buf, b""
        return out


def read_chunked(reader):
    body = b""
    while True:
        line = reader.read_line()
        size_text = line.split(b";", 1)[0]
        if not HEX_RE.fullmatch(size_text):
            raise ProtocolError("bad chunk size")
        size = int(size_text, 16)
        if size == 0:
            for _ in range(100):
                if reader.read_line() == b"":
                    return body
            raise ProtocolError("too many trailer lines")
        if len(body) + size > MAX_BODY:
            raise ProtocolError("body too large")
        body += reader.read_exact(size)
        if reader.read_exact(2) != b"\r\n":
            raise ProtocolError("bad chunk terminator")


def _bad_value(value):
    for b in value:
        if (b < 0x20 and b != 0x09) or b == 0x7f:
            return True
    return False


def parse_head(head, ctx):
    """Parse a request head strictly; fills ctx as far as it gets."""
    lines = head.split(b"\r\n")
    for line in lines:
        if b"\n" in line or b"\r" in line:
            raise ProtocolError("bare line terminator")
    parts = lines[0].split(b" ")
    if len(parts) != 3:
        raise ProtocolError("malformed request line")
    method, target, version = parts
    if not TOKEN_RE.fullmatch(method) or not TARGET_RE.fullmatch(target) \
            or version not in (b"HTTP/1.1", b"HTTP/1.0"):
        raise ProtocolError("malformed request line")
    if b"#" in target:
        raise ProtocolError("fragment in request target")
    norm = normalize_path(target.decode("latin-1"))
    ctx["method"] = method.decode("latin-1")
    ctx["path"] = log_path(norm)

    headers = []
    for line in lines[1:]:
        if line == b"" or line[0] in b" \t":
            raise ProtocolError("malformed header line")
        name, sep, value = line.partition(b":")
        if not sep or not TOKEN_RE.fullmatch(name):
            raise ProtocolError("malformed header line")
        value = value.strip(b" \t")
        if _bad_value(value):
            raise ProtocolError("malformed header value")
        headers.append((name, value))
    ctx["names"] = [n.decode("latin-1").lower() for n, _ in headers]

    lower = [(n.lower(), v) for n, v in headers]
    hosts = [v for n, v in lower if n == b"host"]
    if len(hosts) > 1 or (not hosts and version == b"HTTP/1.1"):
        raise ProtocolError("bad Host header")
    if hosts:
        ctx["host"] = host_for_log(hosts[0].decode("latin-1"))

    cls = [v for n, v in lower if n == b"content-length"]
    tes = [v for n, v in lower if n == b"transfer-encoding"]
    if cls and tes:
        raise ProtocolError("ambiguous message framing")
    clen = None
    chunked = False
    if cls:
        if len(cls) > 1 or not DIGITS_RE.fullmatch(cls[0]):
            raise ProtocolError("bad Content-Length")
        clen = int(cls[0])
    if tes:
        if len(tes) > 1 or tes[0].lower() != b"chunked":
            raise ProtocolError("unsupported Transfer-Encoding")
        chunked = True

    named = set()
    for n, v in lower:
        if n == b"connection":
            for tok in v.decode("latin-1").split(","):
                tok = tok.strip().lower()
                if tok:
                    named.add(tok)
    named -= {"host", "content-length"}
    expect = any(n == b"expect" and v.lower() == b"100-continue"
                 for n, v in lower)
    return {
        "method": method,
        "target": target,
        "version": version,
        "headers": headers,
        "norm": norm,
        "clen": clen,
        "chunked": chunked,
        "named": named,
        "expect": expect,
    }


def read_body(conn, reader, req):
    if req["chunked"] or (req["clen"] or 0) > 0:
        if req["expect"] and req["version"] == b"HTTP/1.1":
            try:
                conn.sendall(b"HTTP/1.1 100 Continue\r\n\r\n")
            except OSError:
                raise ProtocolError("client went away")
    if req["chunked"]:
        return read_chunked(reader)
    if req["clen"]:
        return reader.read_exact(req["clen"])
    return b""


# ------------------------------------------------------------- forwarding

def build_upstream_request(req, body):
    out = [req["method"] + b" " + req["target"] + b" " + req["version"]]
    drop = set(HOP_BY_HOP) | req["named"]
    handled_expect = req["expect"] and req["version"] == b"HTTP/1.1"
    for name, value in req["headers"]:
        lname = name.decode("latin-1").lower()
        if lname in drop:
            continue
        if lname == "expect" and handled_expect:
            continue
        out.append(name + b": " + value)
    if req["chunked"]:
        out.append(b"Content-Length: " + str(len(body)).encode("ascii"))
    return b"\r\n".join(out) + b"\r\n\r\n" + body


def read_upstream_response(up, method):
    reader = Reader(up)
    while True:
        head = reader.read_until(b"\r\n\r\n", MAX_HEAD)
        lines = head.split(b"\r\n")
        m = re.fullmatch(rb"HTTP/1\.[01] ([0-9]{3})(?: (.*))?", lines[0])
        if not m:
            raise UpstreamError("bad status line")
        status = int(m.group(1))
        if 100 <= status < 200 and status != 101:
            continue
        break
    reason = m.group(2) or b""
    headers = []
    for line in lines[1:]:
        name, sep, value = line.partition(b":")
        if not sep or not name:
            raise UpstreamError("bad header line")
        headers.append((name, value.strip(b" \t")))
    lower = [(n.lower(), v) for n, v in headers]
    cls = set(v for n, v in lower if n == b"content-length")
    tes = [v.lower() for n, v in lower if n == b"transfer-encoding"]
    no_body = method == b"HEAD" or status in (204, 304) or 100 <= status < 200
    body = b""
    if not no_body:
        if tes and any(b"chunked" in t for t in tes):
            body = read_chunked(reader)
        elif cls:
            if len(cls) > 1 or not DIGITS_RE.fullmatch(next(iter(cls))):
                raise UpstreamError("bad Content-Length")
            body = reader.read_exact(int(next(iter(cls))))
        else:
            body = reader.read_to_end()
    named = set()
    for n, v in lower:
        if n == b"connection":
            for tok in v.decode("latin-1").split(","):
                tok = tok.strip().lower()
                if tok:
                    named.add(tok)
    out = [b"HTTP/1.1 " + m.group(1) + b" " + reason]
    for name, value in headers:
        lname = name.decode("latin-1").lower()
        if lname in HOP_BY_HOP or lname in named:
            continue
        if not no_body and lname == "content-length":
            continue
        out.append(name + b": " + value)
    if not no_body:
        out.append(b"Content-Length: " + str(len(body)).encode("ascii"))
    out.append(b"Connection: close")
    return status, b"\r\n".join(out) + b"\r\n\r\n" + (b"" if no_body else body)


def forward(cfg, req, body):
    try:
        up = socket.create_connection((cfg["thost"], cfg["tport"]),
                                      timeout=10)
    except OSError:
        raise UpstreamError("target unreachable")
    try:
        up.settimeout(UPSTREAM_TIMEOUT)
        up.sendall(build_upstream_request(req, body))
        return read_upstream_response(up, req["method"])
    except (OSError, ProtocolError, ValueError):
        raise UpstreamError("bad answer from target")
    finally:
        up.close()


def simple_response(code, phrase):
    body = (phrase + "\n").encode("ascii")
    head = ("HTTP/1.1 %d %s\r\nContent-Type: text/plain; charset=utf-8\r\n"
            "Content-Length: %d\r\nConnection: close\r\n\r\n"
            % (code, phrase, len(body)))
    return head.encode("ascii") + body


def linger_close(conn):
    try:
        conn.shutdown(socket.SHUT_WR)
        conn.settimeout(0.5)
        deadline = time.monotonic() + 2
        total = 0
        while time.monotonic() < deadline and total < (1 << 20):
            data = conn.recv(65536)
            if not data:
                break
            total += len(data)
    except OSError:
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def handle_connection(conn, cfg):
    start = time.monotonic()
    arrival = datetime.datetime.now(datetime.timezone.utc)
    ctx = {"host": "", "method": "-", "path": "-", "names": []}
    try:
        conn.settimeout(CLIENT_TIMEOUT)
        reader = Reader(conn, start + REQUEST_DEADLINE)
        incomplete = False
        try:
            head = reader.read_until(b"\r\n\r\n", MAX_HEAD, allow_empty=True)
        except ProtocolError:
            head = b""
            incomplete = True
        if head is None:
            return  # connect and close without data: not a request
        status, route, reason = 400, "static", "bad-request"
        payload = simple_response(400, "Bad Request")
        try:
            if incomplete:
                raise ProtocolError("incomplete request")
            req = parse_head(head, ctx)
            hdrs = [(n.decode("latin-1").lower(), v.decode("latin-1"))
                    for n, v in req["headers"]]
            rule = match_rule(cfg["rules"], ctx_method(req), req["norm"], hdrs)
            if rule is not None:
                status, route, reason = 403, "static", "rule:" + rule["id"]
                payload = simple_response(403, "Forbidden")
            else:
                body = read_body(conn, reader, req)
                route, reason = "real", "on-path"
                try:
                    status, payload = forward(cfg, req, body)
                except UpstreamError:
                    status = 502
                    payload = simple_response(502, "Bad Gateway")
        except ProtocolError:
            status, route, reason = 400, "static", "bad-request"
            payload = simple_response(400, "Bad Request")
        try:
            conn.sendall(payload)
        except OSError:
            pass
        write_row(cfg["logfd"], ctx, status, route, reason, start,
                  arrival)
        linger_close(conn)
    except Exception:
        pass


def ctx_method(req):
    return req["method"].decode("latin-1")


# ------------------------------------------------------------------ server

class ProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, addr, cfg):
        if ":" in addr[0]:
            self.address_family = socket.AF_INET6
        self.cfg = cfg
        self.slots = threading.BoundedSemaphore(MAX_HANDLERS)
        super().__init__(addr, ProxyHandler)

    def process_request(self, request, client_address):
        self.slots.acquire()
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        pass


class ProxyHandler(socketserver.BaseRequestHandler):
    def handle(self):
        handle_connection(self.request, self.server.cfg)


def fail(msg, code=2):
    sys.stderr.write("baseline-403: %s\n" % msg)
    return code


def main(argv=None):
    ap = argparse.ArgumentParser(prog="baseline_403.py")
    ap.add_argument("--rules", required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--listen", default="127.0.0.1:8080")
    ap.add_argument("--log", required=True)
    args = ap.parse_args(argv)

    try:
        rules = load_rules(args.rules)
    except RulesError as exc:
        return fail("invalid rules: %s" % exc)

    try:
        t = urllib.parse.urlsplit(args.target)
        thost = t.hostname
        tport = t.port or 80
    except ValueError:
        return fail("invalid --target")
    if t.scheme != "http" or not thost:
        return fail("--target must look like http://host:port")

    lhost, sep, lport = args.listen.rpartition(":")
    if not sep or not lport.isdigit() or int(lport) > 65535:
        return fail("--listen must look like HOST:PORT")
    lhost = lhost.strip("[]") or "127.0.0.1"

    try:
        fd = os.open(args.log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    except OSError as exc:
        return fail("cannot open log file (%s)" % (exc.strerror or "error"))

    cfg = {"rules": rules, "thost": thost, "tport": tport, "logfd": fd}
    try:
        server = ProxyServer((lhost, int(lport)), cfg)
    except OSError as exc:
        return fail("cannot listen on %s (%s)"
                    % (args.listen, exc.strerror or "error"), 1)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
