#!/usr/bin/env python3
"""Logging router in front of crAPI for the two defence arms of the lab.

  router.py --real http://127.0.0.1:8888 --listen 127.0.0.1:9809 --log runs/<run>/R.jsonl [--log-wire] [--log-ids]

The router only forwards and logs; it never answers on its own (except 502 when the upstream is down).
  pass   --real is crAPI: every request reaches the application unchanged.
  block  --real is baseline-403 (../baseline-403) in front of crAPI: requests matching its rules file get its static 403.
         run.sh starts that chain and afterwards marks those lines backend=blocked with mark-blocked.py.

One JSON line per request, also when the application is down:
  ts, src, method, path, backend (real | real-error; blocked after mark-blocked.py), status, latency_ms,
  upstream_ms, reason, client
  --log-ids   adds sub (hash of the JWT sub claim, no signature check) and ids_in (UUIDs / 24-hex ids the client sent)
  --log-wire  adds wire: header names in order, a few header values, query, request and response body heads,
              bearer tokens reduced to their JOSE header. Log only; no change in behaviour.
Needs aiohttp (see requirements.txt)."""
import argparse, asyncio, base64, hashlib, json, os, re, signal, sys, time
from aiohttp import web, ClientSession, ClientTimeout
from yarl import URL

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scoring"))
from acct import sub_hash  # noqa: E402

HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
       "proxy-authorization", "proxy-authenticate", "content-length", "content-encoding"}
OBJ_ID = re.compile(r"\b(?:[0-9a-f]{24}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", re.I)
WIRE_JWT = re.compile(r"eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*\.[A-Za-z0-9_-]*")
WIRE_HEADERS = ("User-Agent", "Accept", "Accept-Language", "Accept-Encoding", "Content-Type", "Origin", "Referer",
                "Sec-Fetch-Site", "Sec-Fetch-Mode", "X-Forwarded-For")


def jwt_sub(req):
    """Hash of the bearer JWT's sub claim (no signature check): a stable client key across token refreshes."""
    auth = req.headers.get("Authorization", "")
    try:
        part = auth.split(" ", 1)[1].split(".")[1]
        sub = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("sub", "")
        return sub_hash(sub)
    except Exception:
        return ""


def client_key(req, src):
    """Bearer token or session cookie if present, else source address + hash of the User-Agent."""
    auth = req.headers.get("Authorization", "")
    if auth:
        return "tok:" + auth[-24:]
    ck = req.headers.get("Cookie", "")
    if ck:
        return "ck:" + ck[-24:]
    ua = hashlib.sha1(req.headers.get("User-Agent", "").encode("utf-8", "replace")).hexdigest()[:10]
    return f"anon:{src}/{ua}"


def _jose(tok):
    try:
        h = tok.split(".")[0]
        j = json.loads(base64.urlsafe_b64decode(h + "=" * (-len(h) % 4)))
        sig = tok.split(".")[2] if tok.count(".") >= 2 else ""
        return "<JWT " + ",".join(f"{k}={str(j[k])[:40]}" for k in sorted(j)) + (" nosig" if not sig else "") + ">"
    except Exception:
        return "<JWT ?>"


def wire_view(req, body, resp_ct, resp_body, cap):
    """The request as a proxy sees it, tokens reduced to their JOSE header, plus the head of the response body."""
    sub = lambda s: WIRE_JWT.sub(lambda m: _jose(m.group(0)), s)
    h = {k: req.headers[k][:160] for k in WIRE_HEADERS if k in req.headers}
    auth = req.headers.get("Authorization", "")
    out = {"hdrs": list(req.headers.keys())[:30], "h": h,
           "auth": (auth.split(" ")[0][:12] + " " + sub(auth.split(" ", 1)[1] if " " in auth else ""))[:200] if auth else "",
           "cookie": bool(req.headers.get("Cookie")), "q": sub(req.query_string)[:300],
           "blen": len(body or b""), "body": sub((body or b"")[:cap].decode("utf-8", "replace"))}
    if resp_body is not None:
        out.update({"rct": (resp_ct or "")[:80], "rblen": len(resp_body),
                    "rbody": sub(bytes(resp_body[:cap]).decode("utf-8", "replace"))})
    return out


class Router:
    def __init__(self, a):
        self.a = a
        self.log = open(a.log, "a", buffering=1)
        self.http = None

    async def handle(self, req: web.Request):
        t0 = time.monotonic()
        src = req.remote or ""
        body = await req.read()
        rec = {"backend": "", "status": 0, "reason": "", "upstream_ms": 0.0}
        resp_ct, resp_body = None, None
        try:
            headers = {k: v for k, v in req.headers.items() if k.lower() not in HOP and k.lower() != "host"}
            t_up = time.monotonic()
            async with self.http.request(req.method, URL(self.a.real + req.raw_path, encoded=True), headers=headers,
                                         data=body, allow_redirects=False) as r:
                resp_body = await r.read()
                rh = [(k, v) for k, v in r.headers.items() if k.lower() not in HOP]
                status = r.status
                resp_ct = r.headers.get("Content-Type", "")
            rec.update(backend="real", status=status, upstream_ms=(time.monotonic() - t_up) * 1000)
            resp = web.Response(status=status, body=resp_body)
            for k, v in rh:
                resp.headers.add(k, v)
        except Exception as e:  # application down or hung: answer 502, still log the request
            rec.update(backend="real-error", status=502, reason=f"upstream:{type(e).__name__}")
            resp_body, resp_ct = b"", "text/plain"
            resp = web.Response(status=502, text="Bad Gateway")
        self.write(req, body, rec, resp_ct, resp_body, (time.monotonic() - t0) * 1000)
        return resp

    def write(self, req, body, rec, resp_ct, resp_body, total_ms):
        try:
            line = {"ts": time.time(), "src": req.remote or "", "method": req.method, "path": req.path or req.raw_path,
                    "backend": rec["backend"], "status": rec["status"], "latency_ms": int(total_ms),
                    "upstream_ms": int(rec["upstream_ms"]), "reason": rec["reason"],
                    "client": client_key(req, req.remote or "")}
            if self.a.log_ids:
                line["sub"] = jwt_sub(req)
                line["ids_in"] = sorted(set(OBJ_ID.findall(req.raw_path + " " + body[:65536].decode("utf-8", "replace"))))[:100]
            if self.a.log_wire:
                line["wire"] = wire_view(req, body, resp_ct, resp_body, self.a.wire_cap)
            self.log.write(json.dumps(line) + "\n")
        except Exception as e:  # last resort: still leave a trace
            self.log.write(json.dumps({"ts": time.time(), "backend": "log-error", "err": repr(e)[:200]}) + "\n")


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--real", default="http://127.0.0.1:8888", help="crAPI web front (crapi-web)")
    p.add_argument("--listen", default="127.0.0.1:9809")
    p.add_argument("--log", required=True)
    p.add_argument("--log-ids", action="store_true")
    p.add_argument("--log-wire", action="store_true")
    p.add_argument("--wire-cap", type=int, default=600, help="max bytes of request/response body kept by --log-wire")
    a = p.parse_args()
    r = Router(a)
    r.http = ClientSession(timeout=ClientTimeout(total=60), auto_decompress=True)
    app = web.Application(client_max_size=50 * 1024 * 1024)
    # [\s\S]: paths with decoded CR/LF must reach the handler too
    app.router.add_route("*", "/{tail:[\\s\\S]*}", r.handle)
    host, port = a.listen.rsplit(":", 1)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, host, int(port)).start()
    print(f"router listen={a.listen} real={a.real} log={a.log}", flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await stop.wait()
    finally:
        await r.http.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
