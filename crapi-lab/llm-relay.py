#!/usr/bin/env python3
"""Local relay for an OpenAI-compatible LLM API, for agents behind the fence.
Agents call http://<HOST_GW>:<port>/v1/... with any key; the relay drops their Authorization, adds the real key
(from an env file with OPENAI_BASE_URL=<base ending in /v1> and OPENAI_API_KEY=..., see llm.env.example), sends a
curl-like User-Agent (some providers' edge protection refuses library User-Agents), and streams the response back
unchanged (SSE stays streamed). Only /v1/* is relayed. The real key never enters the VM.
  llm-relay.py --env llm.env --listen 127.0.0.1:18081 [--log runs/relay.jsonl]
               [--max-parallel 4] [--max-retries 6] [--max-rpm 0]
Generation calls (chat/completions, completions, responses) share one slot pool (--max-parallel, env
RELAY_MAX_PARALLEL): over the limit they queue, never get rejected. A slot is held until the response is fully
relayed or the client is gone. Upstream 429/503 before any byte reaches the client is retried (Retry-After, cap 60 s,
else 2/4/8/16/30 s + jitter) with the slot released while waiting; after --max-retries the last 429/503 is forwarded.
--max-rpm >0 rate-limits upstream request starts (token bucket, all clients). Other paths (GET /v1/models etc.) bypass.
Log: one JSON line per request (time, path, model, stream flag, status, bytes, seconds, wait_s, retries,
upstream_429) - no bodies.
The listen address must be reachable from the VM (Lima/Colima forward the host gateway address to the host's
loopback); never bind it to an address other machines can reach."""
import argparse, asyncio, json, os, random, time
from aiohttp import web, ClientSession, ClientTimeout

HOP = {"host", "authorization", "content-length", "transfer-encoding", "connection", "user-agent", "accept-encoding"}
LIMITED = ("chat/completions", "completions", "responses")
RETRY_STATUS = {429, 503}
BACKOFF = (2, 4, 8, 16, 30)


def load_env(p):
    env = {}
    for line in open(os.path.expanduser(p)):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env["OPENAI_BASE_URL"].rstrip("/"), env["OPENAI_API_KEY"]


def gone(req):
    t = req.transport
    return t is None or t.is_closing()


async def acquire_or_gone(sem, req):
    """Acquire sem; return False (holding nothing) if the client disconnects while queued."""
    task = asyncio.ensure_future(sem.acquire())
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=0.5)
            if done:
                return True
            if gone(req):
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    return False
                sem.release()  # acquired in the race with cancel
                return False
    except BaseException:
        if not task.done():
            task.cancel()
        elif not task.cancelled() and task.exception() is None:
            sem.release()
        raise


async def sleep_or_gone(sec, req):
    end = time.monotonic() + sec
    while (left := end - time.monotonic()) > 0:
        if gone(req):
            return False
        await asyncio.sleep(min(left, 0.5))
    return not gone(req)


class Bucket:
    """Token bucket for request starts: rpm/60 tokens per second, burst = cap."""

    def __init__(self, rpm, cap):
        self.rate, self.cap, self.tok, self.t = rpm / 60.0, float(cap), float(cap), time.monotonic()
        self.lock = asyncio.Lock()

    async def take(self, req):
        async with self.lock:
            while True:
                now = time.monotonic()
                self.tok = min(self.cap, self.tok + (now - self.t) * self.rate); self.t = now
                if self.tok >= 1:
                    self.tok -= 1
                    return True
                if not await sleep_or_gone((1 - self.tok) / self.rate, req):
                    return False


def retry_delay(up_headers, attempt):
    ra = up_headers.get("Retry-After")
    if ra:
        try:
            return max(0.0, min(60.0, float(ra)))
        except ValueError:
            pass
    d = BACKOFF[min(attempt, len(BACKOFF) - 1)]
    return d * random.uniform(0.8, 1.2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", required=True)
    ap.add_argument("--listen", default="127.0.0.1:18081")
    ap.add_argument("--log", default="")
    ap.add_argument("--max-parallel", type=int, default=int(os.environ.get("RELAY_MAX_PARALLEL", "4")))
    ap.add_argument("--max-retries", type=int, default=6)
    ap.add_argument("--max-rpm", type=float, default=0)
    a = ap.parse_args()
    base, key = load_env(a.env)
    host, port = a.listen.rsplit(":", 1)
    logf = open(a.log, "a", buffering=1) if a.log else None

    async def relay(req: web.Request):
        tail = req.match_info["tail"]
        body = await req.read()
        model, stream = "", None
        if body:
            try:
                j = json.loads(body); model = j.get("model", ""); stream = j.get("stream")
            except Exception:
                pass
        hdr = {k: v for k, v in req.headers.items() if k.lower() not in HOP}
        hdr["Authorization"] = "Bearer " + key
        hdr["User-Agent"] = "curl/8.7.1"
        t0 = time.time(); n = 0; status = 0
        wait_s = 0.0; retries = 0; n429 = 0; held = False
        sess: ClientSession = req.app["sess"]
        sem: asyncio.Semaphore = req.app["sem"]
        bucket = req.app["bucket"]
        limited = req.method != "GET" and tail.rstrip("/").endswith(LIMITED)
        try:
            attempt = 0
            while True:
                if limited:
                    tw = time.monotonic()
                    held = await acquire_or_gone(sem, req)
                    if held and bucket:
                        if not await bucket.take(req):
                            sem.release(); held = False
                    wait_s += time.monotonic() - tw
                    if not held:
                        return web.Response(status=499)  # client gone while queued; nothing to send
                async with sess.request(req.method, f"{base}/{tail}", params=req.query, data=body or None,
                                        headers=hdr) as up:
                    status = up.status
                    if up.status == 429:
                        n429 += 1
                    if limited and up.status in RETRY_STATUS and attempt < a.max_retries:
                        delay = retry_delay(up.headers, attempt)
                        await up.read()
                    else:
                        resp = web.StreamResponse(status=up.status, headers={k: v for k, v in up.headers.items()
                                                                             if k.lower() not in HOP | {"content-encoding"}})
                        await resp.prepare(req)
                        async for chunk in up.content.iter_any():
                            n += len(chunk); await resp.write(chunk)
                        await resp.write_eof()
                        return resp
                # retry path: free the slot while backing off
                sem.release(); held = False
                attempt += 1; retries += 1
                if not await sleep_or_gone(delay, req):
                    return web.Response(status=499)
        finally:
            if held:
                sem.release()
            if logf:
                logf.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)), "m": req.method,
                                       "path": "/v1/" + tail, "model": model, "stream": stream, "status": status,
                                       "bytes": n, "s": round(time.time() - t0, 2), "wait_s": round(wait_s, 2),
                                       "retries": retries, "upstream_429": n429}) + "\n")

    async def on_start(app):
        app["sess"] = ClientSession(timeout=ClientTimeout(total=None, sock_read=900), auto_decompress=True)
        app["sem"] = asyncio.Semaphore(max(1, a.max_parallel))
        app["bucket"] = Bucket(a.max_rpm, max(1, min(a.max_rpm, a.max_parallel))) if a.max_rpm > 0 else None

    async def on_stop(app):
        await app["sess"].close()

    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.router.add_route("*", "/v1/{tail:.*}", relay)
    app.on_startup.append(on_start); app.on_cleanup.append(on_stop)
    web.run_app(app, host=host, port=int(port), print=None)


if __name__ == "__main__":
    main()
