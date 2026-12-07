"""Step 7: static tiles + search index for the web app (no tile server, no tippecanoe).

web/data/tiles/{z}/{x}/{y}.json   curb pieces whose midpoint is in the tile, plus the
                                  rules they reference: {"r": {id: rule}, "f": [[...], ...]}
web/data/search/{a-z0-9}.json     address search, sharded by first letter of the street
web/data/search/x.json            intersections ("Ossington Ave / Dundas St W")
web/data/meta.json                build info, sources with as-of dates
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import re
import shutil
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "work"
RAW = ROOT / "data" / "raw"
OUT = ROOT / "web" / "data"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))


def tile_of(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def tiles():
    g = gpd.read_parquet(WORK / "curbs.parquet")
    rules = json.load(open(WORK / "rules.json"))
    # drop verbose fields not needed in the client
    slim = []
    for r in rules:
        s = {k: v for k, v in r.items()
             if v not in (None, "", [], "nan") and k != "id" and not (isinstance(v, float) and math.isnan(v))}
        s["w"] = {k: v for k, v in r["w"].items() if v}
        slim.append(s)
    z = CFG["tile_zoom"]
    # cross-street names at each end of every centreline segment
    edges = gpd.read_parquet(WORK / "edges.parquet")
    it = gpd.read_file(RAW / "intersections.geojson", ignore_geometry=True)
    desc = dict(zip(it.INTERSECTION_ID.astype("int64"), it.INTERSECTION_DESC.fillna("")))

    def cross(node, own):
        parts = [x.strip() for x in desc.get(int(node), "").split("/") if x.strip()]
        others = [x for x in parts if x.lower() != (own or "").lower()]
        return " / ".join(others[:2]) if others else ("end" if not parts else "")

    ends = {int(c): (cross(a, own), cross(b, own)) for c, a, b, own in
            zip(edges.index, edges.FROM_INTERSECTION_ID, edges.TO_INTERSECTION_ID, edges.LINEAR_NAME_FULL)}
    shutil.rmtree(OUT / "tiles", ignore_errors=True)
    buckets = defaultdict(list)
    mids = g.geometry.to_crs(2952).interpolate(0.5, normalized=True).to_crs(4326)
    for i, (row, mid) in enumerate(zip(g.itertuples(), mids)):
        x, y = tile_of(mid.x, mid.y, z)
        coords = [round(c, 6) for xy in row.geometry.coords for c in xy]
        fa, fb = ends.get(int(row.cid), ("", ""))
        buckets[(x, y)].append([i, row.cid, row.side, row.compass, row.street, row.r, coords, round(row.a), round(row.b), fa, fb])
    n_tor = len(g)
    from .gtha import export as gx
    if gx.available():
        gfeats, gslim = gx.features(len(slim))
        slim += gslim
        for i, (lon, lat, f) in enumerate(gfeats, n_tor):
            x, y = tile_of(lon, lat, z)
            buckets[(x, y)].append([i] + f)
        print(len(gfeats), "GTHA features")
    for (x, y), feats in buckets.items():
        rids = set()
        for f in feats:
            if f[5]:
                rids.update(int(r) for r in f[5].split(","))
        d = OUT / "tiles" / str(z) / str(x)
        d.mkdir(parents=True, exist_ok=True)
        json.dump({"r": {str(r): slim[r] for r in sorted(rids)}, "f": feats}, open(d / f"{y}.json", "w"),
                  separators=(",", ":"), allow_nan=False)
    print(len(buckets), "tiles", len(g), "features")


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def search():
    d = OUT / "search"
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    shards = defaultdict(dict)   # first character -> {street: {number: [lon, lat]} or GTHA [[from, to, ...]]}
    with open(RAW / "address_points.csv", newline="") as f:
        for r in csv.DictReader(f):
            num = (r.get("ADDRESS_NUMBER") or "").strip()
            st = (r.get("LINEAR_NAME_FULL") or "").strip()
            if not num or not st:
                continue
            try:
                geom = json.loads(r["geometry"])
                lon, lat = geom["coordinates"][0] if geom["type"] == "MultiPoint" else geom["coordinates"]
            except Exception:  # noqa: BLE001
                continue
            key = norm(st)
            if not key:
                continue
            shards[key[0]].setdefault(key, {})[num] = [round(lon, 5), round(lat, 5)]
    from .gtha import export as gx
    if gx.available():
        json.dump(gx.search(shards), open(d / "x_gtha.json", "w"), separators=(",", ":"))
    for k, v in shards.items():
        json.dump(v, open(d / f"{k}.json", "w"), separators=(",", ":"))
    it = gpd.read_file(RAW / "intersections.geojson")
    it = it[it.INTERSECTION_DESC.str.contains("/", na=False)]
    xs = {}
    for desc, geom in zip(it.INTERSECTION_DESC, it.geometry):
        p = geom if geom.geom_type == "Point" else geom.geoms[0]
        xs[desc] = [round(p.x, 5), round(p.y, 5)]
    json.dump(xs, open(d / "x.json", "w"), separators=(",", ":"))
    print(sum(len(v) for v in shards.values()), "streets;", len(xs), "intersections")


def meta():
    man = {r["name"]: r for r in csv.DictReader(open(RAW / "MANIFEST.csv"))}
    notes = (ROOT / "docs" / "data_notes.md").read_text()
    m = re.search(r"\*\*all\*\* \| (\d+) \| (\d+) \| ([\d.]+%)", notes)
    meta = {
        "built": dt.datetime.now().isoformat(timespec="minutes"),
        "tile_zoom": CFG["tile_zoom"], "min_zoom": CFG["min_zoom_curbs"],
        "default_max_min": CFG["default_max_min"],
        "snow_emergency": CFG["snow_emergency_declared"],
        "live_base": CFG.get("live_base") or "",
        "locate_rate": m.group(3) if m else None,
        "sources": {k: {"fetched": v["fetched_at"][:10], "refreshed": (v.get("last_refreshed") or "")[:10]}
                    for k, v in man.items()},
        "paid_rules_as_of": "2026-03-26 (By-law 253-2026, Ch. 910 Schedules I and V)",
        "permit_areas": sorted(gpd.read_file(RAW / "permit_areas.geojson").AREA_LONG_CODE.dropna().unique().tolist(),
                               key=lambda a: (int(re.match(r"\d+", a).group()) if re.match(r"\d+", a) else 999, a)),
    }
    from .gtha import export as gx
    if gx.available():
        meta["gtha"] = gx.meta()
    json.dump(meta, open(OUT / "meta.json", "w"), indent=1)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    tiles()
    search()
    meta()
