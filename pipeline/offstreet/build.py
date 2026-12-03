"""Off-street build: Green P + OpenStreetMap + curated overrides -> web/data/offstreet/.

web/data/offstreet/index.json          every facility (no outlines): small enough to filter and list client-side
web/data/offstreet/poly/14/x/y.json    outlines by z14 tile, loaded only when zoomed in
web/data/export/toronto-offstreet.geojson   open export (ODbL: contains OpenStreetMap data)
docs/offstreet_report.md               counts, match rates, what couldn't be read

Usage: python -m pipeline.offstreet.build
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point, mapping

from pipeline.export_tiles import tile_of
from pipeline.offstreet import greenp, osm
from pipeline.offstreet.osm import DROP_ACCESS, DROP_PARKING, PUBLIC_ACCESS

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "offstreet"
CURATED = ROOT / "curated" / "offstreet_overrides.csv"
OUT = ROOT / "web" / "data" / "offstreet"
EXPORT = ROOT / "web" / "data" / "export" / "toronto-offstreet.geojson"
REPORT = ROOT / "docs" / "offstreet_report.md"
CRS = "EPSG:2952"
MATCH_M = 60            # Green P point -> OSM lot outline
CONTEXT_M = 100         # lot -> shop / venue it serves
ENTRANCE_M = 80
MIN_UNKNOWN_M2 = 1000   # keep lots with unknown access only if at least this big (about 35 spaces)
Z = 14

LABEL = {"underground": "Underground parking", "multistorey": "Parking garage", "surface": "Parking lot",
         "plaza": "Plaza parking", "retail": "Customer parking", "municipal": "Green P", "private": "Paid lot",
         "other": "Parking"}


def _v(x):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else x


def _sources():
    p = RAW / "SOURCES.json"
    return json.loads(p.read_text()) if p.exists() else {}


def load_context():
    els = json.load(open(RAW / "osm_context.json"))["elements"]
    rows = []
    for e in els:
        t = e.get("tags", {})
        c = e.get("center") or ({"lat": e["lat"], "lon": e["lon"]} if "lat" in e else None)
        if not c:
            continue
        kind = t.get("shop") or t.get("amenity") or t.get("leisure") or ("station" if t.get("railway") else None)
        rows.append({"kind": kind, "cname": t.get("name") or t.get("brand"), "geometry": Point(c["lon"], c["lat"])})
    return gpd.GeoDataFrame(rows, crs=4326).to_crs(CRS)


def load_osm(as_of: str):
    els = json.load(open(RAW / "osm_parking.json"))["elements"]
    lots, ents = [], []
    dropped = Counter()
    for e in els:
        t = e.get("tags", {})
        if t.get("amenity") == "parking_entrance":
            if "lat" in e:
                ents.append({"geometry": Point(e["lon"], e["lat"]), "eacc": t.get("access")})
            continue
        acc = t.get("access")
        if acc in DROP_ACCESS:
            dropped["access=" + acc] += 1
            continue
        if t.get("parking") in DROP_PARKING:
            dropped["on-street (" + t["parking"] + ")"] += 1
            continue
        g = osm.geometry(e)
        if g is None or g.is_empty:
            dropped["no geometry"] += 1
            continue
        lots.append({"oid": f"osm-{e['type'][0]}{e['id']}", "tags": t, "geometry": g})
    gl = gpd.GeoDataFrame(lots, crs=4326)
    ge = gpd.GeoDataFrame(ents, crs=4326) if ents else gpd.GeoDataFrame(columns=["geometry"], crs=4326)
    return gl, ge, dropped


def osm_record(row, near, as_of):
    t = row.tags
    form = osm.form_of(t)
    ty = osm.category(t, near, form)
    acc_tag = t.get("access")
    acc = "customers" if acc_tag == "customers" else ("public" if acc_tag in PUBLIC_ACCESS else "unknown")
    if ty in ("retail", "plaza") and acc == "unknown":
        acc = "customers"       # a lot beside a supermarket or mall with no access tag is a customer lot
    fee = {"no": "free", "yes": "paid"}.get(t.get("fee"), "unknown")
    hrs_raw = t.get("opening_hours")
    oh = osm.parse_opening_hours(hrs_raw)
    hrs = oh if isinstance(oh, dict) else None
    charge = osm.parse_charge(t.get("charge"))
    r = {"u": charge[0], "c": charge[1], "p": []} if charge else None
    if r and fee == "unknown":
        fee = "paid"
    notes = []
    if hrs_raw and oh is None:
        notes.append(f"Opening hours (not machine-readable): {hrs_raw}")
    if t.get("charge") and not charge:
        notes.append(f"Price as tagged: {t['charge']}")
    if t.get("maxstay") and osm.parse_maxstay(t["maxstay"]) is None:
        notes.append(f"Maximum stay as tagged: {t['maxstay']}")
    if t.get("park_ride") in ("yes", "train", "bus"):
        notes.append("Park and ride.")
    if t.get("description"):
        notes.append(t["description"])
    cname = near.get("cname") if near and acc == "customers" else None
    if ty == "municipal" and not t.get("name"):
        name = "Green P car park"
    else:
        name = t.get("name") or (f"{LABEL[ty]} near {cname}" if cname else LABEL[ty])
    ht = None
    if t.get("maxheight"):
        try:
            ht = float(t["maxheight"].replace("m", "").strip())
        except ValueError:
            notes.append(f"Height limit: {t['maxheight']}")
    known = sum(1 for k in ("access", "fee", "opening_hours", "maxstay", "charge", "operator") if t.get(k))
    cap = int(t["capacity"]) if str(t.get("capacity", "")).isdigit() else None
    dis = int(t["capacity:disabled"]) if str(t.get("capacity:disabled", "")).isdigit() else None
    return {
        "id": row.oid, "n": name, "op": t.get("operator") or t.get("brand"), "ty": ty, "form": form,
        "acc": acc, "fee": fee, "hrs": hrs, "h247": oh == "24/7", "mx": osm.parse_maxstay(t.get("maxstay")),
        "r": r, "card": None, "notes": notes, "cap": cap, "dis": dis, "ht": ht, "pay": None,
        "near": cname, "src": "osm", "upd": as_of, "cf": "medium" if known >= 2 else "low",
        "url": f"https://www.openstreetmap.org/{ {'w': 'way', 'n': 'node', 'r': 'relation'}[row.oid[4]] }/{row.oid[5:]}",
    }


def apply_overrides(recs: dict):
    """curated/offstreet_overrides.csv: hand-checked corrections and additions, with a source and date."""
    if not CURATED.exists():
        return 0
    n = 0
    for row in csv.DictReader(open(CURATED)):
        if not row.get("id") or row["id"].startswith("#"):
            continue
        f = recs.get(row["id"]) or {"id": row["id"], "notes": [], "card": None, "r": None, "hrs": None, "mx": None,
                                     "acc": "public", "fee": "unknown", "form": "surface", "ty": "other", "src": "curated"}
        if row.get("name"):
            f["n"] = row["name"]
        if row.get("type"):
            f["ty"] = row["type"]
        if row.get("lon") and row.get("lat"):
            f["ll"] = [float(row["lon"]), float(row["lat"])]
        for k, col in (("fee", "fee"), ("acc", "access")):
            if row.get(col):
                f[k] = row[col]
        if row.get("unit_minutes") and row.get("unit_price"):
            f["r"] = f.get("r") or {"u": 30, "c": None, "p": []}
            f["r"]["u"] = int(row["unit_minutes"])
            f["r"]["c"] = round(float(row["unit_price"]) * 100)
        if row.get("day_max"):
            f["r"] = f.get("r") or {"u": 60, "c": None, "p": []}
            f["r"]["p"].append({"d": 127, "hol": True, "e": [{"k": "roll", "h": 24, "c": round(float(row["day_max"]) * 100)}]})
        if row.get("hours"):
            oh = osm.parse_opening_hours(row["hours"])
            f["hrs"] = oh if isinstance(oh, dict) else None
        if row.get("max_stay"):
            f["mx"] = osm.parse_maxstay(row["max_stay"])
        if row.get("notes"):
            f["notes"] = [row["notes"]] + list(f.get("notes") or [])
        f["src"] = "curated" if f["src"] == "curated" else f["src"] + "+curated"
        f["upd"] = row.get("source_date") or f.get("upd")
        f["csrc"] = row.get("source")
        f["cf"] = "high"
        recs[f["id"]] = f
        n += 1
    return n


def round_ll(g, nd=5):
    return [round(g.x, 6), round(g.y, 6)]


def main():
    src = _sources()
    gp_asof = src.get("green-p-parking.json", {}).get("as_of", "2019-06-30")
    osm_asof = src.get("osm_parking.json", {}).get("as_of", "")
    gp = greenp.facilities(json.load(open(RAW / "green-p-parking.json")), gp_asof)
    lots, ents, dropped = load_osm(osm_asof)
    ctx = load_context()

    lots_m = lots.to_crs(CRS)
    lots_m["area"] = lots_m.geometry.area
    lots_m["poly"] = lots_m.geometry.geom_type.isin(["Polygon", "MultiPolygon"])

    # ---- Green P <-> OSM outlines
    gpdf = gpd.GeoDataFrame(gp, geometry=[Point(*f["ll"]) for f in gp], crs=4326).to_crs(CRS)
    j = gpd.sjoin_nearest(gpdf[["id", "geometry"]], lots_m[["oid", "geometry", "tags"]], max_distance=MATCH_M, distance_col="dm")
    j = j.sort_values("dm").drop_duplicates("id")
    tpa = lots_m.tags.map(lambda t: "toronto parking authority" in (t.get("operator", "") + t.get("brand", "")).lower() or "green p" in (t.get("operator", "") + t.get("name", "")).lower())
    gp_match = dict(zip(j["id"], j["oid"]))
    used = set(gp_match.values())
    recs = {}
    for f in gp:
        oid = gp_match.get(f["id"])
        f["osm"] = oid
        if oid is None:
            f["notes"].insert(0, "Not found in current OpenStreetMap: this car park may have closed or moved since 2019.")
            f["cf"] = "low"
        recs[f["id"]] = f

    # ---- OSM lots
    keep = lots_m[~lots_m.oid.isin(used)].copy()
    acc = keep.tags.map(lambda t: t.get("access"))
    named = keep.tags.map(lambda t: bool(t.get("name") or t.get("operator") or t.get("fee") or t.get("brand")))
    small_unknown = acc.isna() & ~named & (keep.area < MIN_UNKNOWN_M2) & keep.poly
    dropped["small lot, access unknown"] = int(small_unknown.sum())
    keep = keep[~small_unknown]
    near = gpd.sjoin_nearest(keep[["oid", "geometry"]], ctx, max_distance=CONTEXT_M, distance_col="dc")
    near = near.sort_values("dc").drop_duplicates("oid").set_index("oid")
    centroids = keep.geometry.representative_point().set_crs(CRS).to_crs(4326)
    for (i, row), c in zip(keep.iterrows(), centroids):
        nr = near.loc[row.oid] if row.oid in near.index else None
        nd = {"kind": _v(nr["kind"]), "cname": _v(nr["cname"])} if nr is not None else None
        rec = osm_record(row, nd, osm_asof)
        if tpa.loc[i]:
            rec["ty"] = "municipal"
            rec["notes"].insert(0, "Green P car park that isn't in the 2019 Green P open data: rates unknown.")
        rec["ll"] = round_ll(c)
        recs[rec["id"]] = rec

    # ---- entrances (underground / garages first)
    if len(ents):
        em = ents.to_crs(CRS)
        je = gpd.sjoin_nearest(em, lots_m[["oid", "geometry"]], max_distance=ENTRANCE_M)
        gp_by_oid = {v: k for k, v in gp_match.items()}
        for _, r in je.iterrows():
            fid = gp_by_oid.get(r.oid, r.oid)
            if fid in recs:
                p = gpd.GeoSeries([r.geometry], crs=CRS).to_crs(4326).iloc[0]
                recs[fid].setdefault("ent", []).append(round_ll(p))

    n_cur = apply_overrides(recs)

    # ---- outlines by tile
    shutil_rm(OUT)
    (OUT / "poly" / str(Z)).mkdir(parents=True, exist_ok=True)
    geom_by_oid = dict(zip(lots_m.oid, lots_m.geometry.simplify(1.0).to_crs(4326)))
    tiles = defaultdict(dict)
    export = []
    for fid, f in recs.items():
        oid = f.get("osm") if f["src"].startswith("greenp") else (fid if fid.startswith("osm-") else None)
        g = geom_by_oid.get(oid) if oid else None
        if g is not None and g.geom_type in ("Polygon", "MultiPolygon"):
            polys = [g] if g.geom_type == "Polygon" else list(g.geoms)
            rings = [[round(v, 6) for xy in p.exterior.coords for v in xy] for p in polys]
            x, y = tile_of(*f["ll"], Z)
            tiles[(x, y)][fid] = rings
            f["poly"] = 1
        export.append({"type": "Feature", "geometry": mapping(g) if g is not None else {"type": "Point", "coordinates": f["ll"]},
                       "properties": {k: v for k, v in f.items() if k not in ("ll", "poly")}})
    for (x, y), d in tiles.items():
        (OUT / "poly" / str(Z) / str(x)).mkdir(parents=True, exist_ok=True)
        (OUT / "poly" / str(Z) / str(x) / f"{y}.json").write_text(json.dumps(d, separators=(",", ":")))

    # ---- index
    lots_out = []
    for f in recs.values():
        f = {k: v for k, v in f.items() if (v not in (None, [], "", False) or k in ("fee", "acc")) and k not in ("osm", "rok", "near")}
        lots_out.append(f)
    built = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    index = {"built": built, "sources": {
        "greenp": {"name": "Green P Parking (City of Toronto open data)", "url": "https://open.toronto.ca/dataset/green-p-parking/", "as_of": gp_asof, "licence": "Open Government Licence – Toronto"},
        "osm": {"name": "OpenStreetMap", "url": "https://www.openstreetmap.org/copyright", "as_of": osm_asof, "licence": "ODbL 1.0"},
        "curated": {"name": "Curated corrections (curated/offstreet_overrides.csv)", "count": n_cur}},
        "ptiles": sorted(f"{x}/{y}" for x, y in tiles), "pzoom": Z,
        "lots": lots_out}
    (OUT / "index.json").write_text(json.dumps(index, separators=(",", ":"), allow_nan=False))
    EXPORT.parent.mkdir(parents=True, exist_ok=True)
    EXPORT.write_text(json.dumps({"type": "FeatureCollection", "licence": "Contains information licensed under the Open Government Licence – Toronto and data © OpenStreetMap contributors (ODbL 1.0). Derived database available under the ODbL.",
                                  "built": built, "features": export}, separators=(",", ":"), allow_nan=False))
    write_report(recs, gp, gp_match, dropped, n_cur, built, gp_asof, osm_asof)
    size = (OUT / "index.json").stat().st_size
    print(f"offstreet: {len(recs):,} facilities ({sum(1 for f in recs.values() if f['src'].startswith('greenp'))} Green P), "
          f"{sum(len(d) for d in tiles.values()):,} outlines in {len(tiles)} tiles, index {size/1e6:.2f} MB")


def shutil_rm(p: Path):
    import shutil
    if p.exists():
        shutil.rmtree(p)


def write_report(recs, gp, gp_match, dropped, n_cur, built, gp_asof, osm_asof):
    ty = Counter(f["ty"] for f in recs.values())
    acc = Counter(f["acc"] for f in recs.values())
    fee = Counter(f["fee"] for f in recs.values())
    priced = sum(1 for f in recs.values() if f.get("r") and (f["r"].get("c") is not None or f["r"].get("p")))
    free = sum(1 for f in recs.values() if f["fee"] == "free")
    hrs = sum(1 for f in recs.values() if f.get("hrs") or f.get("h247"))
    gp_ok = sum(1 for f in gp if f.get("rok"))
    lines = [
        "# Off-street parking: build report", "",
        f"Built {built}. Green P open data as of {gp_asof}; OpenStreetMap as of {osm_asof}.", "",
        f"- Facilities: **{len(recs):,}**",
        f"- Green P car parks: {len(gp)}; matched to a current OpenStreetMap lot within {MATCH_M} m: **{len(gp_match)}** "
        f"({len(gp_match) / max(len(gp), 1):.0%}). Unmatched ones are kept but flagged as possibly closed.",
        f"- Green P rate cards read completely: {gp_ok} of {len(gp)}",
        f"- Facilities with a machine-readable price: {priced:,}, plus {free:,} tagged free; with opening hours: {hrs:,}",
        f"- Curated overrides applied: {n_cur}", "",
        "| Type | Facilities |", "|---|---|", *[f"| {k} | {v:,} |" for k, v in ty.most_common()], "",
        "| Access | Facilities |", "|---|---|", *[f"| {k} | {v:,} |" for k, v in acc.most_common()], "",
        "| Fee | Facilities |", "|---|---|", *[f"| {k} | {v:,} |" for k, v in fee.most_common()], "",
        "## OpenStreetMap lots left out", "", "| Reason | Lots |", "|---|---|",
        *[f"| {k} | {v:,} |" for k, v in dropped.most_common()], "",
    ]
    REPORT.write_text("\n".join(lines))


if __name__ == "__main__":
    main()
