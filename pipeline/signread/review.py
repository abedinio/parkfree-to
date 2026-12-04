"""Local sign review page (never deployed: it lives outside web/ and listens on 127.0.0.1 only).

Usage: python -m pipeline.signread.review [--port 8766]   then open http://127.0.0.1:8766/

Each sign the reader found is shown with its crops and the curb it was placed on, with the rule pre-filled.
Accept writes (or updates) its row in curated/curb_overrides.csv; "Not a parking sign" and "Skip" remove it again.
Decisions are kept in data/work/signread/decisions.json so a re-run of the reader keeps them.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.server
import json
import re

from ..timeparse import parse
from .candidates import CROPS, OUT, ROOT

PAGE = ROOT / "tools" / "sign_review" / "index.html"
CSV = ROOT / "curated" / "curb_overrides.csv"
DECISIONS = OUT / "decisions.json"
COLS = ["cid", "side", "a", "b", "code", "times", "max_hours", "text", "source", "source_date", "credit", "sign_id",
        "note"]
CODES = {"NO_STOPPING", "NO_STANDING", "NO_PARKING", "FREE_LIMIT", "PAID", "PERMIT"}


def load_decisions() -> dict:
    return json.loads(DECISIONS.read_text()) if DECISIONS.exists() else {}


def read_rows() -> list[dict]:
    if not CSV.exists():
        return []
    with open(CSV, newline="") as f:
        return list(csv.DictReader(f))


def write_rows(rows: list[dict]):
    with open(CSV, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def decide(sign: dict, d: dict) -> str | None:
    """Apply one decision; returns an error message or None."""
    rows = [r for r in read_rows() if r.get("sign_id") != sign["id"]]
    if d["decision"] == "accept":
        if d.get("code") not in CODES:
            return "pick a sign type"
        times = (d.get("times") or "").strip() or "Anytime"
        if not parse(times)[1]:
            return f"times not understood: {times!r} (try e.g. 7:30AM - 6:30PM MON - FRI)"
        s0 = max(sign["sightings"], key=lambda s: s["px"])
        when = dt.datetime.fromtimestamp(s0["when"] / 1000).date().isoformat()
        rows.append({"cid": sign["cid"], "side": sign["side"], "a": d.get("a", ""), "b": d.get("b", ""),
                     "code": d["code"], "times": "" if times == "Anytime" else times,
                     "max_hours": d.get("max_hours") or "", "text": (d.get("text") or "").strip(),
                     "source": f"https://www.mapillary.com/app/?pKey={s0['image_id']}", "source_date": when,
                     "credit": s0["creator"], "sign_id": sign["id"], "note": (d.get("note") or "").strip()})
    write_rows(rows)
    dec = load_decisions()
    dec[sign["id"]] = {k: d.get(k) for k in ("decision", "code", "times", "max_hours", "text", "a", "b", "note")}
    DECISIONS.write_text(json.dumps(dec, indent=1))
    return None


class Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, body: bytes, ctype: str, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _signs(self):
        return {s["id"]: s for s in json.loads((OUT / "signs.json").read_text())["signs"]}

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
        if path == "/signs.json":
            data = json.loads((OUT / "signs.json").read_text())
            data["decisions"] = load_decisions()
            return self._send(json.dumps(data).encode(), "application/json")
        m = re.fullmatch(r"/crop/(\d+_\d+(?:_ctx)?\.(?:png|jpg))", path)
        if m and (CROPS / m.group(1)).exists():
            return self._send((CROPS / m.group(1)).read_bytes(), "image/png" if m.group(1).endswith("png") else "image/jpeg")
        self._send(b"not found", "text/plain", 404)

    def do_POST(self):  # noqa: N802
        if self.path != "/decide":
            return self._send(b"not found", "text/plain", 404)
        d = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        sign = self._signs().get(d.get("id"))
        if not sign or d.get("decision") not in ("accept", "reject", "skip"):
            return self._send(json.dumps({"error": "unknown sign or decision"}).encode(), "application/json", 400)
        err = decide(sign, d)
        self._send(json.dumps({"error": err} if err else {"ok": True}).encode(), "application/json", 400 if err else 200)

    def log_message(self, *a):
        pass


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    a = ap.parse_args(argv)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"sign review: http://127.0.0.1:{a.port}/  (Ctrl-C to stop)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
