"""Ontario Road Network (ORN) Composite segments for the GTHA outside Toronto.

Usage: python -m pipeline.gtha.roads [--refresh]

Pages through the ORN Composite feature service (config gtha.orn_service) for segments whose left or right
municipality is one of gtha.municipalities, caching each page in data/raw/orn/page_<n>.json, then writes
data/work/gtha/roads.parquet (EPSG:2952) with: rid (ROAD_NET_ELEMENT_ID-based segment id, unique), name, class,
jurisdiction, muni (left / right municipality keys), lanes, oneway, house-number ranges, geometry.
Licence: Open Government Licence - Ontario (data/raw/MANIFEST.csv records the source).
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
import yaml
from shapely.geometry import LineString, MultiLineString

ROOT = Path(__file__).resolve().parent.parent.parent
RAW = ROOT / "data" / "raw" / "orn"
WORK = ROOT / "data" / "work" / "gtha"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))["gtha"]
FIELDS = ("OBJECTID,ROAD_NET_ELEMENT_ID,FULL_STREET_NAME,ALT_STREET_NAME,ROAD_CLASS,ROAD_ELEMENT_TYPE,"
          "L_FIRST_HOUSE_NUMBER,L_LAST_HOUSE_NUMBER,R_FIRST_HOUSE_NUMBER,R_LAST_HOUSE_NUMBER,"
          "L_STANDARD_MUNICIPALITY,R_STANDARD_MUNICIPALITY,DIRECTION_OF_TRAFFIC_FLOW,SPEED_LIMIT,NUMBER_OF_LANES,"
          "PAVEMENT_STATUS,JURISDICTION,LENGTH")
ID_OFFSET = 2_000_000_000          # keeps GTHA segment ids apart from Toronto Centreline ids


def where() -> str:
    names = ",".join("'" + n.replace("'", "''") + "'" for n in CFG["municipalities"])
    return f"L_STANDARD_MUNICIPALITY IN ({names}) OR R_STANDARD_MUNICIPALITY IN ({names})"


def page(n: int, refresh=False) -> dict:
    p = RAW / f"page_{n:04d}.json"
    if p.exists() and not refresh:
        return json.loads(p.read_text())
    params = {"where": where(), "outFields": FIELDS, "outSR": 4326, "f": "geojson", "orderByFields": "OBJECTID",
              "resultOffset": n * CFG["page"], "resultRecordCount": CFG["page"]}
    for i in range(6):
        try:
            r = requests.post(CFG["orn_service"] + "/query", data=params, timeout=120)
            r.raise_for_status()
            d = r.json()
            if "error" in d:
                raise RuntimeError(d["error"])
            break
        except (requests.RequestException, RuntimeError, ValueError):
            if i == 5:
                raise
            time.sleep(5 * 2 ** i)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))
    return d


def fetch(refresh=False) -> list[dict]:
    feats, n = [], 0
    while True:
        d = page(n, refresh)
        fs = d.get("features", [])
        feats += fs
        if n % 10 == 0:
            print(f"  page {n}: {len(feats)} segments", flush=True)
        if len(fs) < CFG["page"] and not d.get("properties", {}).get("exceededTransferLimit"):
            break
        n += 1
    return feats


def routes(refresh=False) -> dict[int, str]:
    """{OBJECTID: route number(s)} for regional-road segments ('4', '19; 25'): regional by-laws name roads by number
    ("Regional Road 4"). Cached in data/raw/orn/routes.json."""
    p = RAW / "routes.json"
    if p.exists() and not refresh:
        return {int(k): v for k, v in json.loads(p.read_text()).items()}
    out, off = {}, 0
    while True:
        r = requests.post(CFG["orn_service"] + "/query", timeout=120, data={
            "where": "JURISDICTION LIKE '%Regional Municipality of%' AND ROUTE_NUMBER IS NOT NULL AND ROUTE_NUMBER <> ''",
            "outFields": "OBJECTID,ROUTE_NUMBER", "returnGeometry": "false", "f": "json", "orderByFields": "OBJECTID",
            "resultOffset": off, "resultRecordCount": CFG["page"]})
        r.raise_for_status()
        fs = r.json()["features"]
        out.update({int(f["attributes"]["OBJECTID"]): f["attributes"]["ROUTE_NUMBER"] for f in fs})
        off += len(fs)
        if len(fs) < CFG["page"]:
            break
    p.write_text(json.dumps(out))
    return out


def build(feats, route: dict[int, str] | None = None) -> gpd.GeoDataFrame:
    key = {k: v["key"] for k, v in CFG["municipalities"].items()}
    rows, geoms = [], []
    for f in feats:
        a, g = f["properties"], f.get("geometry")
        if not g:
            continue
        if g["type"] == "LineString":
            geom = LineString(g["coordinates"])
        elif g["type"] == "MultiLineString":
            parts = [LineString(c) for c in g["coordinates"] if len(c) >= 2]
            from shapely.ops import linemerge
            geom = linemerge(MultiLineString(parts))
            if geom.geom_type != "LineString":
                geom = max(geom.geoms, key=lambda x: x.length)
        else:
            continue
        rows.append({
            "rid": ID_OFFSET + int(a["OBJECTID"]), "orn_id": int(a["ROAD_NET_ELEMENT_ID"] or 0),
            "name": (a["FULL_STREET_NAME"] or "").strip(), "alt_name": (a["ALT_STREET_NAME"] or "").strip(),
            "class": a["ROAD_CLASS"] or "", "element": a["ROAD_ELEMENT_TYPE"] or "",
            "jurisdiction": a["JURISDICTION"] or "",
            "muni_l": key.get(a["L_STANDARD_MUNICIPALITY"], ""), "muni_r": key.get(a["R_STANDARD_MUNICIPALITY"], ""),
            "l_from": a["L_FIRST_HOUSE_NUMBER"] or 0, "l_to": a["L_LAST_HOUSE_NUMBER"] or 0,
            "r_from": a["R_FIRST_HOUSE_NUMBER"] or 0, "r_to": a["R_LAST_HOUSE_NUMBER"] or 0,
            "flow": a["DIRECTION_OF_TRAFFIC_FLOW"] or "", "lanes": a["NUMBER_OF_LANES"], "speed": a["SPEED_LIMIT"],
            "paved": a["PAVEMENT_STATUS"] or "", "route": (route or {}).get(int(a["OBJECTID"]), "")})
        geoms.append(geom)
    g = gpd.GeoDataFrame(rows, geometry=geoms, crs=4326).to_crs(2952)
    g["length_m"] = g.length
    return g.drop_duplicates("rid").set_index("rid")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    feats = fetch(a.refresh)
    g = build(feats, routes(a.refresh))
    WORK.mkdir(parents=True, exist_ok=True)
    g.to_parquet(WORK / "roads.parquet")
    from ..download import RAW as RAWROOT
    import csv
    import datetime as dt
    with open(RAWROOT / "MANIFEST.csv", "a", newline="") as f:
        csv.writer(f).writerow(["orn/page_*.json (ORN Composite, OGL-Ontario)", CFG["orn_service"],
                                sum(p.stat().st_size for p in RAW.glob("page_*.json")), "",
                                dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), ""])
    print(f"{len(g)} segments; by municipality (left side):")
    print(pd.Series(g.muni_l).replace("", "(other)").value_counts().to_string())
    print(pd.Series(g["class"]).value_counts().to_string())


if __name__ == "__main__":
    main()
