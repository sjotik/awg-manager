#!/usr/bin/env python3
"""The "internet" for tests: exact-size files, upload sink, sender address."""
import http.server
import os
import socketserver

FILES = os.environ.get("FILES_DIR", "/srv")
PORT = 8000
CHUNK = 65536


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=FILES, **k)

    def _head(self, length):
        self.send_response(http.HTTPStatus.OK)
        self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self):
        if self.path == "/ip":
            body = self.client_address[0].encode()
            self._head(len(body))
            self.wfile.write(body)
            return None
        if self.path.startswith("/bytes/"):
            n = int(self.path.split("/")[2])
            self._head(n)
            chunk = os.urandom(CHUNK)
            while n > 0:
                part = chunk[:min(n, len(chunk))]
                self.wfile.write(part)
                n -= len(part)
            return None
        return super().do_GET()

    def do_POST(self):
        n, got = int(self.headers.get("Content-Length", 0)), 0
        while got < n:
            d = self.rfile.read(min(CHUNK, n - got))
            if not d:
                break
            got += len(d)
        body = str(got).encode()
        self._head(len(body))
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


S(("0.0.0.0", PORT), H).serve_forever()
