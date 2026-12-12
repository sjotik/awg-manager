#!/usr/bin/env python3
"""«Интернет» для тестов: файлы точного размера, приём загрузок, адрес отправителя."""
import http.server, os, socketserver

FILES = os.environ.get("FILES_DIR", "/srv")

class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=FILES, **k)

    def do_GET(self):
        if self.path == "/ip":
            body = self.client_address[0].encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body); return
        if self.path.startswith("/bytes/"):
            n = int(self.path.split("/")[2])
            self.send_response(200); self.send_header("Content-Length", str(n)); self.end_headers()
            chunk = os.urandom(65536)
            while n > 0:
                part = chunk[:min(n, len(chunk))]; self.wfile.write(part); n -= len(part)
            return
        return super().do_GET()

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); got = 0
        while got < n:
            d = self.rfile.read(min(65536, n - got))
            if not d: break
            got += len(d)
        body = str(got).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a): pass

class S(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True

S(("0.0.0.0", 8000), H).serve_forever()
