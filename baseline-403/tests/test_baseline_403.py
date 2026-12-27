"""Black-box tests for the baseline-403 reverse proxy.

The real module is started as a subprocess and a real target server runs on a
free loopback port. Nothing is mocked.
"""

import json
import re
import socket
import socketserver
import struct
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "baseline-403" / "baseline_403.py"
WORKFLOW = ROOT / ".github" / "workflows" / "baseline-403.yml"
HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-connection", "te", "trailer",
    "transfer-encoding", "upgrade", "proxy-authenticate", "proxy-authorization",
}
LOG_KEYS = ["v", "ts", "host", "method", "path", "status", "latency_ms",
            "header_names", "route", "reason", "mode"]

RULES = [
    {"id": "block-admin", "method": "*", "path": "/admin"},
    {"id": "block-internal", "method": "GET", "path": "/internal/*"},
    {"id": "block-secret", "method": "*", "path": "/u/*/secret"},
    {"id": "block-hdr", "method": "*", "path": "/hdr", "headers": {"X-Block": "yes"}},
]


# ---------------------------------------------------------------- helpers

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class Target:
    def __init__(self):
        self.count = 0
        self.requests = []
        self.lock = threading.Lock()
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            timeout = 10

            def handle(self):
                line = self.rfile.readline()
                if not line.strip():
                    return
                headers = []
                while True:
                    h = self.rfile.readline()
                    if h in (b"\r\n", b"\n", b""):
                        break
                    name, _, value = h.decode("latin-1").rstrip("\r\n").partition(":")
                    headers.append((name, value.strip()))
                lower = {n.lower(): v for n, v in headers}
                body = b""
                if "chunked" in lower.get("transfer-encoding", "").lower():
                    while True:
                        size = int(self.rfile.readline().strip().split(b";")[0], 16)
                        if size == 0:
                            while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                                pass
                            break
                        body += self.rfile.read(size)
                        self.rfile.readline()
                elif "content-length" in lower:
                    body = self.rfile.read(int(lower["content-length"]))
                with outer.lock:
                    outer.count += 1
                    outer.requests.append({
                        "line": line.decode("latin-1").rstrip("\r\n"),
                        "headers": headers,
                        "body": body,
                    })
                target_path = line.decode("latin-1").split(" ")[1]
                if target_path.startswith("/slow"):
                    time.sleep(1.0)
                if target_path.startswith("/redirect"):
                    head = ("HTTP/1.1 302 Found\r\nLocation: /elsewhere\r\n"
                            "X-Target: yes\r\n")
                    payload = b"moved"
                else:
                    head = ("HTTP/1.1 200 OK\r\nX-Target: yes\r\n"
                            "X-Resp: a\r\nX-Resp: b\r\n")
                    payload = b"target-ok\x00\xff"
                head += "Content-Length: %d\r\nConnection: close\r\n\r\n" % len(payload)
                self.wfile.write(head.encode() + payload)

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class Proxy:
    def __init__(self, proc, port, log, base=0):
        # base: byte offset of the log after readiness probing has settled.
        # All log assertions only look at data written after this offset.
        self.proc, self.port, self.log, self.base = proc, port, log, base


def wait_port(port, proc, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return True
        except OSError:
            time.sleep(0.05)
    return False


def read_response(sock):
    sock.settimeout(10)
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            break
        buf += chunk
    head, _, rest = buf.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split(" ")[1])
    headers = []
    for h in lines[1:]:
        n, _, v = h.partition(":")
        headers.append((n, v.strip()))
    lower = {n.lower(): v for n, v in headers}
    if "chunked" in lower.get("transfer-encoding", "").lower():
        body = b""
        while True:
            while b"\r\n" not in rest:
                rest += sock.recv(65536)
            size_line, _, rest = rest.partition(b"\r\n")
            size = int(size_line.split(b";")[0], 16)
            while len(rest) < size + 2:
                more = sock.recv(65536)
                if not more:
                    break
                rest += more
            if size == 0:
                break
            body += rest[:size]
            rest = rest[size + 2:]
    elif "content-length" in lower:
        n = int(lower["content-length"])
        body = rest
        while len(body) < n:
            more = sock.recv(65536)
            if not more:
                break
            body += more
        body = body[:n]
    else:
        body = rest
        while True:
            more = sock.recv(65536)
            if not more:
                break
            body += more
    return status, headers, body


def send_raw(port, data):
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    try:
        s.sendall(data)
        return read_response(s)
    finally:
        s.close()


def get(port, path, extra=b"", host="example.test"):
    req = (b"GET " + path.encode() + b" HTTP/1.1\r\nHost: " + host.encode()
           + b"\r\n" + extra + b"Connection: close\r\n\r\n")
    return send_raw(port, req)


def wait_lines(path, n, timeout=5):
    end = time.time() + timeout
    data = b""
    while time.time() < end:
        data = Path(path).read_bytes() if Path(path).exists() else b""
        if data.count(b"\n") >= n:
            break
        time.sleep(0.05)
    return data


def new_data(p):
    path = Path(p.log)
    data = path.read_bytes() if path.exists() else b""
    return data[p.base:]


def wait_new(p, n, timeout=5):
    """Wait until at least n lines were written after the readiness baseline."""
    end = time.time() + timeout
    data = b""
    while time.time() < end:
        data = new_data(p)
        if data.count(b"\n") >= n:
            break
        time.sleep(0.05)
    return data


def target_count_after_settle(target, delay=0.3):
    time.sleep(delay)
    return target.count


@pytest.fixture
def target():
    t = Target()
    yield t
    t.stop()


@pytest.fixture
def start(tmp_path):
    procs = []

    def _start(rules=RULES, target_port=None):
        idx = len(procs)
        rules_file = tmp_path / ("rules%d.json" % idx)
        rules_file.write_text(json.dumps(rules))
        log = tmp_path / ("decisions%d.log" % idx)
        port = free_port()
        proc = subprocess.Popen(
            [sys.executable, str(MODULE), "--rules", str(rules_file),
             "--target", "http://127.0.0.1:%d" % target_port,
             "--listen", "127.0.0.1:%d" % port, "--log", str(log)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        procs.append(proc)
        assert wait_port(port, proc), "proxy did not start"
        # The readiness probe is a connect-and-close; if an implementation
        # logs it, let that settle and count lines relative to this baseline.
        time.sleep(0.3)
        base = log.stat().st_size if log.exists() else 0
        return Proxy(proc, port, log, base)

    yield _start
    for p in procs:
        if p.poll() is None:
            p.kill()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        if p.stderr:
            p.stderr.close()


# ------------------------------------------------------- 0. invalid rules

def _bad_rules_cases():
    return {
        "missing": None,
        "bad_json": "{not json",
        "empty_list": "[]",
        "unknown_field": json.dumps([{"id": "a", "method": "*", "path": "/a", "extra": 1}]),
        "duplicate_id": json.dumps([{"id": "a", "method": "*", "path": "/a"},
                                    {"id": "a", "method": "*", "path": "/b"}]),
        "bad_pattern": json.dumps([{"id": "a", "method": "*", "path": "admin"}]),
    }


@pytest.mark.parametrize("case", sorted(_bad_rules_cases()))
def test_invalid_rules_exit_nonzero_and_never_listen(case, tmp_path):
    assert MODULE.is_file(), "module missing"
    content = _bad_rules_cases()[case]
    rules_file = tmp_path / "rules.json"
    if content is not None:
        rules_file.write_text(content)
    port = free_port()
    proc = subprocess.Popen(
        [sys.executable, str(MODULE), "--rules", str(rules_file),
         "--target", "http://127.0.0.1:9", "--listen", "127.0.0.1:%d" % port,
         "--log", str(tmp_path / "l.log")],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        _, err = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("process did not exit on invalid rules")
    assert proc.returncode not in (0, None)
    assert err.strip(), "expected an error message on stderr"
    assert b"Traceback" not in err, "expected a clear message, not a stack trace"
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=1).close()


# ------------------------------------------------------------ 1. rule hit

def test_rule_hit_returns_403_and_target_not_contacted(target, start):
    p = start(target_port=target.port)
    hits = {"/admin": "block-admin", "/internal/x/y": "block-internal",
            "/u/bob/secret": "block-secret"}
    for path, rule_id in hits.items():
        status, headers, body = get(p.port, path)
        assert status == 403
        assert body
        assert len(body) < 200
        text = body.decode("latin-1").lower()
        assert rule_id not in text
        assert path.lower() not in text
        assert "admin" not in text and "secret" not in text
        assert not [v for n, v in headers if n.lower() == "x-target"]
    assert target_count_after_settle(target) == 0
    status, _, _ = get(p.port, "/hdr", extra=b"x-block: yes\r\n")
    assert status == 403
    status, _, _ = get(p.port, "/hdr", extra=b"X-Block: no\r\n")
    assert status == 200
    status, _, _ = send_raw(p.port, b"POST /internal/x HTTP/1.1\r\nHost: h\r\n"
                            b"Content-Length: 0\r\nConnection: close\r\n\r\n")
    assert status == 200  # rule is GET only
    assert target_count_after_settle(target) == 2


OVERLAP_RULES = [
    {"id": "get-first", "method": "GET", "path": "/ov"},
    {"id": "any-later", "method": "*", "path": "/ov"},
    {"id": "specific-first", "method": "*", "path": "/zone/a/x"},
    {"id": "broad-later", "method": "*", "path": "/zone/*"},
    {"id": "broad-first", "method": "*", "path": "/area/*"},
    {"id": "specific-later", "method": "*", "path": "/area/a/x"},
]


def test_first_match_wins_for_status_and_logged_reason(target, start):
    p = start(rules=OVERLAP_RULES, target_port=target.port)
    expected = [
        ("GET", "/ov", "rule:get-first"),
        ("POST", "/ov", "rule:any-later"),
        ("GET", "/zone/a/x", "rule:specific-first"),
        ("GET", "/zone/b", "rule:broad-later"),
        ("GET", "/area/a/x", "rule:broad-first"),
        ("GET", "/area/b", "rule:broad-first"),
    ]
    for method, path, _ in expected:
        raw = (method.encode() + b" " + path.encode() + b" HTTP/1.1\r\nHost: h\r\n"
               b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        assert send_raw(p.port, raw)[0] == 403
    entries = _parse(wait_new(p, len(expected)))
    assert [(e["method"], e["path"], e["reason"]) for e in entries] == expected
    assert all(e["status"] == 403 for e in entries)
    assert target_count_after_settle(target) == 0


def test_glob_and_method_negatives_reach_target(target, start):
    p = start(target_port=target.port)
    paths = ["/u/a/b/secret", "/u/bob/secret/x", "/internalx", "/internal",
             "/administrator"]
    for path in paths:
        status, _, body = get(p.port, path)
        assert status == 200, path
        assert body == b"target-ok\x00\xff"
    status, _, _ = send_raw(p.port, b"POST /internal/x HTTP/1.1\r\nHost: h\r\n"
                            b"Content-Length: 0\r\nConnection: close\r\n\r\n")
    assert status == 200
    assert target_count_after_settle(target) == len(paths) + 1
    assert [r["line"].split(" ")[1] for r in target.requests] == paths + ["/internal/x"]


# ------------------------------------------------------ 2. pass-through

def test_pass_through_get_is_byte_faithful(target, start):
    p = start(target_port=target.port)
    req = (b"GET /a/./b%2Fc?k=1&k=2&e=%2F HTTP/1.1\r\n"
           b"Host: example.test:1234\r\n"
           b"X-Dup: one\r\nX-Mid: m\r\nX-Dup: two\r\n"
           b"Connection: close\r\n\r\n")
    status, headers, body = send_raw(p.port, req)
    assert status == 200
    assert body == b"target-ok\x00\xff"
    assert [v for n, v in headers if n.lower() == "x-resp"] == ["a", "b"]
    assert [v for n, v in headers if n.lower() == "x-target"] == ["yes"]
    assert target.count == 1
    r = target.requests[0]
    parts = r["line"].split(" ")
    assert parts[0] == "GET"
    assert parts[1] == "/a/./b%2Fc?k=1&k=2&e=%2F"
    got = [(n.lower(), v) for n, v in r["headers"] if n.lower() not in HOP_BY_HOP]
    assert got == [("host", "example.test:1234"), ("x-dup", "one"),
                   ("x-mid", "m"), ("x-dup", "two")]


def test_pass_through_binary_post_body(target, start):
    p = start(target_port=target.port)
    payload = bytes(range(256))
    req = (b"POST /upload HTTP/1.1\r\nHost: h\r\nContent-Length: 256\r\n"
           b"Connection: close\r\n\r\n" + payload)
    status, _, _ = send_raw(p.port, req)
    assert status == 200
    assert target.requests[0]["body"] == payload


def test_pass_through_chunked_request_body(target, start):
    p = start(target_port=target.port)
    req = (b"POST /upload HTTP/1.1\r\nHost: h\r\nTransfer-Encoding: chunked\r\n"
           b"Connection: close\r\n\r\n"
           b"5\r\nhello\r\n6\r\n world\r\n0\r\n\r\n")
    status, _, _ = send_raw(p.port, req)
    assert status == 200
    assert target.requests[0]["body"] == b"hello world"


def test_hop_by_hop_request_headers_are_not_forwarded(target, start):
    p = start(target_port=target.port)
    extra = (b"Keep-Alive: timeout=5\r\nTE: trailers\r\n"
             b"Proxy-Authorization: x\r\nX-Custom: kept\r\n")
    status, _, _ = get(p.port, "/ok", extra=extra)
    assert status == 200
    assert target.count == 1
    names = [n.lower() for n, _ in target.requests[0]["headers"]]
    for hop in ("keep-alive", "te", "proxy-authorization"):
        assert hop not in names, hop
    assert ("x-custom", "kept") in [(n.lower(), v) for n, v in
                                    target.requests[0]["headers"]]


def test_target_redirect_returned_as_is(target, start):
    p = start(target_port=target.port)
    status, headers, body = get(p.port, "/redirect")
    assert status == 302
    assert [v for n, v in headers if n.lower() == "location"] == ["/elsewhere"]
    assert body == b"moved"
    assert target.count == 1


# ------------------------------------------------------- 3. normalization

@pytest.mark.parametrize("path", [
    "/%61dmin",
    "//admin",
    "/x/../admin",
    "/./admin",
    "/x/%2e%2e/admin",
    "/admin?x=1",
])
def test_normalization_bypass_attempts_are_blocked(path, target, start):
    p = start(target_port=target.port)
    status, _, _ = get(p.port, path)
    assert status == 403
    assert target.count == 0


def test_percent_decode_is_single_pass(target, start):
    p = start(target_port=target.port)
    status, _, _ = get(p.port, "/%2561dmin")
    assert status == 200
    assert target_count_after_settle(target) == 1
    assert target.requests[0]["line"].split(" ")[1] == "/%2561dmin"


def test_percent_hex_case_is_ignored_when_matching(target, start):
    rules = RULES + [{"id": "block-upper", "method": "*", "path": "/Admin"}]
    p = start(rules=rules, target_port=target.port)
    for path in ("/%41dmin", "/x/%2e%2E/admin", "/x/%2E%2e/admin"):
        assert get(p.port, path)[0] == 403, path
    assert target_count_after_settle(target) == 0


# ------------------------------------------------------------ 4. bad requests

@pytest.mark.parametrize("raw", [
    b"POST /x HTTP/1.1\r\nHost: h\r\ncontent-length: 4\r\n"
    b"transfer-encoding: Chunked\r\nConnection: close\r\n\r\n4\r\nabcd\r\n0\r\n\r\n",
    b"POST /x HTTP/1.1\r\nHost: h\r\nCONTENT-LENGTH: 4\r\n"
    b"TRANSFER-ENCODING: Chunked\r\nConnection: close\r\n\r\n4\r\nabcd\r\n0\r\n\r\n",
    b"POST /x HTTP/1.1\r\nHost: h\r\ncontent-length: 4\r\n"
    b"content-length: 5\r\nConnection: close\r\n\r\nabcde",
    b"POST /x HTTP/1.1\r\nHost: h\r\nContent-Length: 4\r\n"
    b"content-length: 5\r\nConnection: close\r\n\r\nabcde",
], ids=["lower-cl-te", "upper-cl-te", "lower-differing-cl", "mixed-differing-cl"])
def test_bad_request_header_name_case_variants_get_400(raw, target, start):
    p = start(target_port=target.port)
    assert send_raw(p.port, raw)[0] == 400
    assert target_count_after_settle(target) == 0
    assert p.proc.poll() is None

def test_bad_requests_get_400_and_proxy_survives(target, start):
    p = start(target_port=target.port)
    cases = [
        b"POST /x HTTP/1.1\r\nHost: h\r\nContent-Length: 4\r\n"
        b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n"
        b"4\r\nabcd\r\n0\r\n\r\n",
        b"POST /x HTTP/1.1\r\nHost: h\r\nContent-Length: 4\r\n"
        b"Content-Length: 5\r\nConnection: close\r\n\r\nabcde",
        b"\x00\x01garbage\r\n\r\n",
    ]
    for raw in cases:
        status, _, _ = send_raw(p.port, raw)
        assert status == 400
    assert target.count == 0
    assert p.proc.poll() is None
    status, _, body = get(p.port, "/ok")
    assert status == 200
    assert body == b"target-ok\x00\xff"
    assert target.count == 1


def test_raw_hash_in_target_gets_400_and_encoded_hash_passes(target, start):
    p = start(target_port=target.port)
    status, _, _ = send_raw(
        p.port, b"GET /ok#frag HTTP/1.1\r\nHost: h\r\nConnection: close\r\n\r\n")
    assert status == 400
    assert target_count_after_settle(target) == 0
    status, _, _ = get(p.port, "/ok%23frag")
    assert status == 200
    assert target_count_after_settle(target) == 1
    assert target.requests[0]["line"].split(" ")[1] == "/ok%23frag"


def test_trailing_slash_is_blocked_by_rule_without_slash(target, start):
    p = start(target_port=target.port)
    assert get(p.port, "/admin/")[0] == 403
    assert target_count_after_settle(target) == 0


def test_upstream_truncated_answer_gives_502_and_proxy_survives(target, start):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    srv.settimeout(10)
    port = srv.getsockname()[1]

    def serve():
        conn = None
        try:
            conn, _ = srv.accept()
            conn.settimeout(10)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                buf += chunk
            conn.sendall(b"HTTP/1.1 200 OK\r\nX-T: 1\r\n\r\npartial")
            time.sleep(0.2)
            conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                            struct.pack("!ii", 1, 0))
            conn.close()
            conn = None
        except OSError:
            pass
        finally:
            if conn is not None:
                conn.close()

    th = threading.Thread(target=serve, daemon=True)
    th.start()
    try:
        p = start(target_port=port)
        assert get(p.port, "/ok")[0] == 502
        assert p.proc.poll() is None
        assert get(p.port, "/admin")[0] == 403
        assert p.proc.poll() is None
    finally:
        srv.close()
        th.join(timeout=10)


# ------------------------------------------------------------ 5. target down

def test_target_down_gives_502_and_proxy_survives(start):
    p = start(target_port=free_port())
    assert get(p.port, "/ok")[0] == 502
    assert p.proc.poll() is None
    assert get(p.port, "/ok")[0] == 502
    assert get(p.port, "/admin")[0] == 403
    assert p.proc.poll() is None


# ------------------------------------------------------------------- 6. log

TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")


def _parse(data):
    assert data.endswith(b"\n")
    return [json.loads(l) for l in data.decode().split("\n")[:-1]]


def test_log_schema_and_values(target, start):
    p = start(target_port=target.port)
    get(p.port, "/ok/page", host="Example.COM:8080",
        extra=b"X-Dup: 1\r\nx-dup: 2\r\nCookie: a=b\r\nX-Alpha: z\r\n")
    get(p.port, "/admin")
    send_raw(p.port, b"\x00\x01garbage\r\n\r\n")
    p2 = start(target_port=free_port())
    assert p2.log != p.log
    get(p2.port, "/down")
    entries = _parse(wait_new(p, 3))
    assert len(entries) == 3
    for e in entries:
        assert list(e.keys()) == LOG_KEYS
        assert e["v"] == 1
        assert TS_RE.match(e["ts"])
        assert isinstance(e["latency_ms"], int)
        assert e["mode"] == "active"
        assert e["header_names"] == sorted(set(e["header_names"]))
        assert all(n == n.lower() for n in e["header_names"])
    ok, blocked, bad = entries
    assert (ok["route"], ok["reason"], ok["status"]) == ("real", "on-path", 200)
    assert ok["host"] == "example.com"
    assert ok["method"] == "GET"
    assert ok["path"] == "/ok/page"
    assert {"x-dup", "cookie", "x-alpha"} <= set(ok["header_names"])
    assert (blocked["route"], blocked["reason"], blocked["status"]) == \
        ("static", "rule:block-admin", 403)
    assert blocked["path"] == "/admin"
    assert (bad["route"], bad["reason"], bad["status"]) == ("static", "bad-request", 400)
    down_entries = _parse(wait_new(p2, 1))
    assert len(down_entries) == 1
    down = down_entries[0]
    assert (down["route"], down["reason"], down["status"]) == ("real", "on-path", 502)


def test_log_ts_is_request_arrival_time(target, start):
    from datetime import datetime, timezone
    p = start(target_port=target.port)
    t_send = time.time()
    status, _, _ = get(p.port, "/slow/report")
    t_resp = time.time()
    assert status == 200
    entries = _parse(wait_new(p, 1))
    assert len(entries) == 1
    ts_text = entries[0]["ts"]
    assert TS_RE.match(ts_text)
    ts = datetime.strptime(ts_text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(
        tzinfo=timezone.utc).timestamp()
    assert t_resp - t_send >= 0.9
    assert ts >= t_send - 0.5
    assert (ts - t_send) < (t_resp - ts)


def test_log_path_variable_segments(target, start):
    p = start(target_port=target.port)
    paths = {
        "/orders/12345": "/orders/{id}",
        "/api/v2/users": "/api/v2/users",
        "/api/v999/x": "/api/v999/x",
        "/about/team": "/about/team",
        "/dir/a@b": "/dir/{id}",
        "/files/a%25b": "/files/{id}",
        "/n/" + "a" * 41: "/n/{id}",
        "/n/" + "a" * 40: "/n/" + "a" * 40,
        "/s/q?token=abc&n=1": "/s/q",
    }
    for path in paths:
        assert get(p.port, path)[0] == 200
    entries = _parse(wait_new(p, len(paths)))
    assert [e["path"] for e in entries] == list(paths.values())


def test_log_contains_no_sensitive_values(target, start):
    p = start(target_port=target.port)
    m = ["HDRMARK7731", "COOKMARK7732", "QRYMARK7733", "BODYMARK7734"]
    body = m[3].encode()
    req = (b"POST /s?q=" + m[2].encode() + b" HTTP/1.1\r\nHost: h\r\n"
           b"X-Secret: " + m[0].encode() + b"\r\nCookie: sid=" + m[1].encode()
           + b"\r\nContent-Length: " + str(len(body)).encode()
           + b"\r\nConnection: close\r\n\r\n" + body)
    assert send_raw(p.port, req)[0] == 200
    data = wait_new(p, 1)
    text = data.decode()
    for marker in m:
        assert marker not in text
    assert "127.0.0.1" not in text
    assert list(_parse(data)[0].keys()) == LOG_KEYS


def test_log_contains_no_sensitive_values_on_403_and_400(target, start):
    p = start(target_port=target.port)
    m = ["HDRMARK8841", "COOKMARK8842", "QRYMARK8843", "BODYMARK8844"]
    blocked = (b"GET /admin?q=" + m[2].encode() + b" HTTP/1.1\r\nHost: h\r\n"
               b"X-Secret: " + m[0].encode() + b"\r\nCookie: sid=" + m[1].encode()
               + b"\r\nConnection: close\r\n\r\n")
    body = m[3].encode()
    bad = (b"POST /s?q=" + m[2].encode() + b" HTTP/1.1\r\nHost: h\r\n"
           b"X-Secret: " + m[0].encode() + b"\r\nCookie: sid=" + m[1].encode()
           + b"\r\nContent-Length: " + str(len(body)).encode()
           + b"\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n" + body)
    assert send_raw(p.port, blocked)[0] == 403
    assert send_raw(p.port, bad)[0] == 400
    data = wait_new(p, 2)
    text = data.decode()
    for marker in m:
        assert marker not in text
    assert "127.0.0.1" not in text
    entries = _parse(data)
    assert [(e["status"], e["reason"]) for e in entries] == \
        [(403, "rule:block-admin"), (400, "bad-request")]
    for e in entries:
        assert list(e.keys()) == LOG_KEYS


# ------------------------------------------------------------ 7. concurrency

def test_concurrent_requests_one_intact_line_each(target, start):
    p = start(target_port=target.port)

    def one(i):
        return get(p.port, "/admin" if i % 2 else "/ok/%d" % i)[0]

    with ThreadPoolExecutor(max_workers=40) as ex:
        statuses = list(ex.map(one, range(40)))
    assert sorted(statuses) == [200] * 20 + [403] * 20
    wait_new(p, 40)
    time.sleep(0.3)
    data = new_data(p)
    assert data.count(b"\n") == 40
    for e in _parse(data):
        assert list(e.keys()) == LOG_KEYS


# ------------------------------------------------------------------ 8. files

def test_workflow_file_content():
    assert WORKFLOW.is_file()
    t = WORKFLOW.read_text()
    for needle in ("ubuntu-latest", "3.11", "3.13", "contents: read",
                   "pull_request", "timeout-minutes", "persist-credentials: false",
                   "baseline-403/", "baseline-403.yml"):
        assert needle in t, needle
    assert re.search(r"^\s*push:", t, re.M)
    assert "main" in t
    assert "secrets." not in t
    assert re.search(r"pytest==\d", t)
    uses = re.findall(r"uses:\s*(\S+)", t)
    assert uses
    for u in uses:
        assert re.fullmatch(r"[^@\s]+@[0-9a-f]{40}", u), u


def test_readmes():
    mod = ROOT / "baseline-403" / "README.md"
    assert mod.is_file()
    t = mod.read_text().lower()
    for needle in ("decoy", "tracking", "rate limit", "tls", "websocket",
                   "real", "static", "{id}"):
        assert needle in t, needle
