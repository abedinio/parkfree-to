"""Local review page for the curb observation flags. Never deployed (it lives outside web/).

Usage: python -m pipeline.observe.review [--port 8765]   then open http://127.0.0.1:8765/

Serves tools/observe_review/index.html, data/work/observe/review.json and the thumbnails in
data/work/mapillary_img/ (from `python -m pipeline.observe.report --images`) on localhost only.
"""
from __future__ import annotations

import argparse
import http.server
import re

from .compare import OUT
from .fetch import ROOT
from .report import IMG_DIR

PAGE = ROOT / "tools" / "observe_review" / "index.html"


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, body: bytes, ctype: str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/review.json":
            return self._send((OUT / "review.json").read_bytes(), "application/json")
        m = re.fullmatch(r"/img/(\d+)\.jpg", path)
        if m and (IMG_DIR / f"{m.group(1)}.jpg").exists():
            return self._send((IMG_DIR / f"{m.group(1)}.jpg").read_bytes(), "image/jpeg")
        self._send(b"not found", "text/plain", 404)

    def log_message(self, *a):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args(argv)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"review page: http://127.0.0.1:{a.port}/  (Ctrl-C to stop)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
