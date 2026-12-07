"""GTHA part of the web export (called from pipeline.export_tiles when data/work/gtha/curbs.parquet exists).

features(): tile features in the Toronto format, street names with the city ("Elm Drive (Mississauga)"), cross-street
            names at each segment end from shared ORN nodes; GTHA rule ids are offset after Toronto's.
search():   address search from ORN house-number ranges ({"<street> <city>": [[from, to, lon0, lat0, lon1, lat1], ...]}
            in the same shards as Toronto's address points; the app interpolates) and intersections
            (web/data/search/x_gtha.json, "A / B (City)" -> [lon, lat]).
"""
from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / "data" / "work" / "gtha"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))["gtha"]
CITY = {d["key"]: k.split(" of ", 1)[-1] for k, d in CFG["municipalities"].items()}
# the app's search abbreviations (web/app.js ABBR)
ABBR = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "crescent": "cres",
        "court": "crt", "place": "pl", "west": "w", "east": "e", "north": "n", "south": "s"}


def available() -> bool:
    return (WORK / "curbs.parquet").exists() and (WORK / "rules.json").exists()


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def key(name: str, city: str) -> str:
    return " ".join(ABBR.get(w, w) for w in norm(f"{name} {city}").split())


def node_names(roads: gpd.GeoDataFrame):
    """{(rounded x, y): set of street names} over all GTHA segments, plus each segment's end keys."""
    names, ends = defaultdict(set), {}
    for rid, g, nm in zip(roads.index, roads.geometry, roads.name):
        a, b = g.coords[0], g.coords[-1]
        ka, kb = (round(a[0]), round(a[1])), (round(b[0]), round(b[1]))
        ends[int(rid)] = (ka, kb)
        if nm:
            names[ka].add(nm.title())
            names[kb].add(nm.title())
    return names, ends


def features(rule_offset: int):
    """[(lon, lat of midpoint, [cid, side, compass, street, rule ids, flat coords, a, b, from X, to X])], slim rules."""
    g = gpd.read_parquet(WORK / "curbs.parquet")
    rules = json.load(open(WORK / "rules.json"))
    roads = gpd.read_parquet(WORK / "roads.parquet")
    names, ends = node_names(roads)
    own = roads.name.str.title().to_dict()

    def cross(k, me):
        others = sorted(names.get(k, set()) - {me})
        return " / ".join(others[:2]) if others else "end"

    slim = []
    for r in rules:
        s = {k: v for k, v in r.items() if v not in (None, "", [], "nan") and k not in ("id", "kind_if_parsed", "muni")
             and not (isinstance(v, float) and math.isnan(v))}
        s["w"] = {k: v for k, v in r["w"].items() if v}
        slim.append(s)
    mids = g.geometry.to_crs(2952).interpolate(0.5, normalized=True).to_crs(4326)
    out = []
    for row, mid in zip(g.itertuples(), mids):
        cid = int(row.cid)
        me = own.get(cid, "")
        ka, kb = ends.get(cid, (None, None))
        coords = [round(c, 6) for xy in row.geometry.coords for c in xy]
        rids = ",".join(str(int(i) + rule_offset) for i in row.r.split(",")) if row.r else ""
        street = f"{row.street} ({CITY.get(row.muni, row.muni.title())})"
        out.append((mid.x, mid.y, [cid, row.side, row.compass, street, rids, coords, round(row.a), round(row.b),
                                   cross(ka, me), cross(kb, me)]))
    return out, slim


def search(shards: dict) -> dict:
    """Adds GTHA address ranges to the Toronto shards (in place); returns the GTHA intersection index."""
    roads = gpd.read_parquet(WORK / "roads.parquet").to_crs(4326)
    n = 0
    for nm, g, ml, mr, lf, lt, rf, rt in zip(roads.name, roads.geometry, roads.muni_l, roads.muni_r, roads.l_from,
                                             roads.l_to, roads.r_from, roads.r_to):
        if not nm:
            continue
        (x0, y0), (x1, y1) = g.coords[0], g.coords[-1]
        for muni, a, b in ((ml, lf, lt), (mr, rf, rt)):
            if not muni or not (a or b):
                continue
            k = key(nm, CITY.get(muni, muni))
            shards[k[0]].setdefault(k, []).append([int(a), int(b), round(x0, 5), round(y0, 5), round(x1, 5),
                                                   round(y1, 5)])
            n += 1
    names, _ = node_names(gpd.read_parquet(WORK / "roads.parquet"))
    city_at = {}
    r2 = gpd.read_parquet(WORK / "roads.parquet")
    for g, ml in zip(r2.geometry, r2.muni_l):
        for xy in (g.coords[0], g.coords[-1]):
            city_at.setdefault((round(xy[0]), round(xy[1])), CITY.get(ml, ""))
    from pyproj import Transformer
    tr = Transformer.from_crs(2952, 4326, always_xy=True)
    xs = {}
    for k, ns in names.items():
        if len(ns) < 2:
            continue
        a = sorted(ns)
        lon, lat = tr.transform(*k)
        c = city_at.get(k, "")
        xs[f"{a[0]} / {a[1]}" + (f" ({c})" if c else "")] = [round(lon, 5), round(lat, 5)]
    print(f"GTHA search: {n} address ranges, {len(xs)} intersections")
    return xs


def meta() -> dict:
    cities = sorted({v for v in CITY.values()})
    return {"cities": cities, "orn": CFG["orn_service"],
            "bylaws": ["Mississauga Traffic By-law 0555-2000", "Brampton Traffic By-law 93-93",
                       "Peel Region By-law 15-2013"]}
