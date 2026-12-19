#!/usr/bin/env python3
# Minimal HTTP sink for the MinIO audit webhook. MinIO POSTs one JSON audit event per request; each body is appended
# as one JSON line to /var/log/lab/audit.log (the minio/ subdirectory of the log volume). No filtering: the scorer and
# the rules read the raw audit.
import http.server
import os
import sys

LOG = "/var/log/lab/audit.log"


class H(http.server.BaseHTTPRequestHandler):
    def _ingest(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(n) if n else b""
        try:
            with open(LOG, "ab") as f:
                f.write(body.rstrip() + b"\n")
        except Exception as e:
            sys.stderr.write("sink write error: %r\n" % e)
            sys.stderr.flush()
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        self._ingest()

    def do_GET(self):
        # MinIO probes the endpoint when the target is configured; answer 200.
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    open(LOG, "a").close()
    http.server.HTTPServer(("0.0.0.0", 9000), H).serve_forever()
