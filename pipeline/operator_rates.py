"""Rates for named-operator off-street lots (Impark, Indigo, GO Transit, ...), collected from operator websites.

Usage: python -m pipeline.operator_rates FILE.json   (make operator-rates RATES=FILE.json)

Input: {"built": date, "lots": {"way/123": {status, osm_operator, matched, match, hourly, daymax, evening_weekend,
monthly, hours, notes, source, url}}}, keyed by OpenStreetMap type/id. Output: web/data/operator_rates.json keyed by
the app's lot id (osm-w123), only for lots the off-street layer has. The rates are text as posted by the operator
(early-bird, evening and weekend deals with conditions), so the app shows them as written and does not estimate
costs from them. Lots marked "Not public" or "Not parking" are hidden from the map. Standard library only.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "web" / "data" / "offstreet" / "index.json"
OUT = ROOT / "web" / "data" / "operator_rates.json"
FIELDS = ("status", "osm_operator", "matched", "match", "hourly", "daymax", "evening_weekend", "monthly", "hours",
          "notes", "source", "url")
STATUSES = {"Rate found", "No published rate", "Customers only", "Not public", "Free", "Operator lot not found",
            "Not parking"}
TYPE = {"node": "n", "way": "w", "relation": "r"}


def app_id(key: str) -> str | None:
    m = re.fullmatch(r"(node|way|relation)/(\d+)", key.strip())
    return f"osm-{TYPE[m.group(1)]}{m.group(2)}" if m else None


def clean(v) -> str | None:
    s = re.sub(r"<[^>]*>", "", str(v or "")).strip()
    return s or None


def build(src: dict, ids: set[str]) -> tuple[dict, list[str]]:
    out, warn = {}, []
    for key, v in (src.get("lots") or {}).items():
        aid = app_id(key)
        if not aid:
            warn.append(f"skipped {key}: not an OSM type/id")
            continue
        if aid not in ids:
            warn.append(f"skipped {key}: not in the off-street layer")
            continue
        r = {k: clean(v.get(k)) for k in FIELDS if clean(v.get(k))}
        if r.get("status") not in STATUSES:
            warn.append(f"{key}: unknown status {r.get('status')!r}")
        url = r.get("url") or ""
        if url and not url.startswith("https://"):
            r.pop("url")
        out[aid] = r
    return {"built": src.get("built"), "count": len(out), "lots": out}, warn


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print(__doc__.split("\n\n")[1])
        return 2
    src = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    ids = {f["id"] for f in json.loads(INDEX.read_text())["lots"]}
    doc, warn = build(src, ids)
    for w in warn:
        print("operator rates:", w)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")))
    from collections import Counter
    print(f"operator rates: {doc['count']} lots -> {OUT}", dict(Counter(r.get("status") for r in doc["lots"].values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
