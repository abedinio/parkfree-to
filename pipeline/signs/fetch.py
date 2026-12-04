"""Fetch Mapillary map features (traffic signs and point objects) in the review areas.

Usage: python -m pipeline.signs.fetch [--refresh]

Each area is cut into chunk_deg x chunk_deg boxes (the API needs < 0.01 square degrees); a box that returns the
page limit is split in four. Raw responses are cached per box in data/raw/mapillary/map_features/ and reused on
reruns (--refresh refetches). All features are merged into data/raw/mapillary/map_features.json and recorded in
data/raw/MANIFEST.csv (no token: it is only ever sent in a header).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
from collections import Counter
from pathlib import Path

import yaml

from .mly import ROOT, get

RAW = ROOT / "data" / "raw" / "mapillary"
CACHE = RAW / "map_features"
OUT = RAW / "map_features.json"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))["signs"]
FIELDS = "id,object_value,object_type,geometry,first_seen_at,last_seen_at,aligned_direction,images"
LIMIT = 2000


def boxes(area, step):
    lat0, lat1, lon0, lon1 = area
    y = lat0
    while y < lat1 - 1e-9:
        x = lon0
        while x < lon1 - 1e-9:
            yield (round(x, 6), round(y, 6), round(min(x + step, lon1), 6), round(min(y + step, lat1), 6))
            x += step
        y += step


def fetch_box(b, refresh=False, depth=0) -> list[dict]:
    name = "_".join(f"{v:.6f}" for v in b) + ".json"
    p = CACHE / name
    if p.exists() and not refresh:
        data = json.loads(p.read_text())
    else:
        data = get("map_features", {"fields": FIELDS, "bbox": ",".join(map(str, b)), "limit": LIMIT})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
    feats = data.get("data", [])
    if len(feats) >= LIMIT and depth < 4:          # page full: split the box
        x0, y0, x1, y1 = b
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        feats = []
        for q in ((x0, y0, xm, ym), (xm, y0, x1, ym), (x0, ym, xm, y1), (xm, ym, x1, y1)):
            feats += fetch_box(tuple(round(v, 6) for v in q), refresh, depth + 1)
    return feats


def manifest(path: Path, url: str):
    man = ROOT / "data" / "raw" / "MANIFEST.csv"
    rows = list(csv.DictReader(open(man))) if man.exists() else []
    name = str(path.relative_to(ROOT / "data" / "raw"))
    rows = [r for r in rows if r["name"] != name]
    b = path.read_bytes()
    rows.append({"name": name, "url": url, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest(),
                 "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "last_refreshed": ""})
    with open(man, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["name", "url", "bytes", "sha256", "fetched_at", "last_refreshed"])
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    by_id = {}
    for area, box in CFG["areas"].items():
        n = 0
        for b in boxes(box, CFG["chunk_deg"]):
            for f in fetch_box(b, a.refresh):
                f.setdefault("areas", [])
                by_id.setdefault(f["id"], f)
                if area not in by_id[f["id"]]["areas"]:
                    by_id[f["id"]]["areas"].append(area)
                n += 1
        print(f"{area}: {n} map features")
    OUT.write_text(json.dumps({"fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
                               "features": list(by_id.values())}))
    manifest(OUT, "https://graph.mapillary.com/map_features (bbox chunks, config signs.areas)")
    c = Counter(f["object_value"] for f in by_id.values())
    print(f"{len(by_id)} features, {len(c)} classes -> {OUT}")
    return c


if __name__ == "__main__":
    main()
