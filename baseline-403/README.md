# baseline-403

A small reverse proxy that answers a fixed 403 for requests matching a rule
file and forwards everything else to a target unchanged. Each request produces
one decision row in a log file. Python 3.11+, standard library only.

## Usage

```
python baseline-403/baseline_403.py --rules rules.json \
    --target http://127.0.0.1:9000 --listen 127.0.0.1:8080 --log decisions.log
```

- `--rules`: path to the rules file (required).
- `--target`: base address of the real service, `http://host:port` (required).
- `--listen`: address to bind, default `127.0.0.1:8080`.
- `--log`: file the decision rows are appended to (required).

If the rules file is invalid, the process prints one line on stderr, exits with
code 2 and never binds the port.

## Behavior

- Matching uses a normalized path: query and fragment removed, percent-decoding
  applied exactly once, repeated slashes collapsed, `.` and `..` segments
  resolved. The original request line goes to the target untouched.
- A matching request gets a short static 403 and the target is never contacted.
- Other requests are forwarded with the raw method, raw request target, `Host`,
  the remaining headers in order (repeated ones included) and the exact body.
  Hop-by-hop headers are dropped. The only header added is `Content-Length`
  for a chunked request body, which is decoded and sent with that length.
- The target's status, headers (minus hop-by-hop) and body are returned. The
  proxy adds `Connection: close` to every answer and re-frames the response
  with its own `Content-Length` (a chunked response is decoded first).
  Redirects are never followed.
- If the target answers without `Content-Length` and without chunking, the
  body is read until the target closes; if that read fails or times out
  before the end, the proxy answers 502 instead of a truncated 200.
- A request target containing `#` gets a 400 and is not forwarded (`%23` is an
  ordinary character).
- The whole request (head and body) must arrive within 60 seconds; otherwise
  it is treated like a malformed request. At most 256 connections are handled
  at the same time; further connections wait to be accepted.
- Malformed requests, or requests with ambiguous framing (both
  `Content-Length` and `Transfer-Encoding`, or several or differing
  `Content-Length` values), get a 400 and are not forwarded.
- If the target cannot be reached the proxy answers 502 and keeps running.
- A connection that closes without sending any bytes is not a request and is
  not logged.

## Rules format

A JSON list, in order; the first matching rule wins. Each entry has exactly
these fields:

```json
[
  {"id": "block-admin", "method": "*", "path": "/admin"},
  {"id": "block-internal", "method": "GET", "path": "/internal/*"},
  {"id": "block-secret", "method": "*", "path": "/u/*/secret"},
  {"id": "block-flag", "method": "*", "path": "/hdr", "headers": {"X-Block": "yes"}}
]
```

- `id`: unique string.
- `method`: `*` or an HTTP method (exact, case-sensitive).
- `path`: starts with `/`. Exact match (an exact pattern also matches the
  same path with one trailing `/`, so `/admin` blocks `/admin/`), or a trailing `/*` that matches
  everything below that prefix, or `*` inside a segment that matches within
  that one segment.
- `headers` (optional): header name (case-insensitive) to exact value. All
  listed headers must be present with that value.

All conditions of a rule must match. Unknown fields, duplicate ids, bad
patterns and wrong types make the file invalid.

## Log format (decision row v1)

One JSON line per request, keys in this order:

```
{"v":1,"ts":"2025-01-01T12:00:00.123Z","host":"example.com","method":"GET","path":"/orders/{id}","status":200,"latency_ms":3,"header_names":["accept","host"],"route":"real","reason":"on-path","mode":"active"}
```

- `ts`: when the request arrived, UTC, RFC 3339 with milliseconds.
- `host`: lowercase, without port.
- `path`: normalized, without query. A segment becomes `{id}` if it contains a
  digit, `@` or `%`, or is longer than 40 characters; segments like `v1` to
  `v999` are kept.
- `header_names`: lowercase, sorted, unique header names (no values).
- `route`: `real` means the target decided the answer (including a 502 when it
  could not be reached; `reason` is `on-path`). `static` means the proxy
  answered itself (`rule:<id>` with 403, or `bad-request` with 400). Any other
  `route` value counts as a malformed row.
- `mode`: always `active`.

Header values, query strings, bodies and client addresses are never logged.
Each row is written with a single append write.

Honest limit: a name without digits in the path, such as `/people/alice`, stays
visible in the log.

## Known limits

- Path parameters (`/admin;x`) are not normalized, so they do not match a rule
  for `/admin`.
- `%00` is not normalized or rejected; it is decoded like any other escape.
- One request per connection: the proxy closes the connection after each
  answer.

## Out of scope

Decoy redirection, client tracking, rate limits, TLS, WebSocket.

## Tests

```
python -m pytest baseline-403/tests -q
```
