"""Curbs shown as FREE only because no rule applies (the unsigned 3-hour default), in the two review areas.

Usage: .venv/bin/python scripts/free_fallback_report.py [--at 2026-12-03T10:30] [--out docs/free_fallback]

Reads the built tiles (web/data/tiles/14) and evaluates every curb piece with pipeline.engine.state, the same way
the app does. A piece is a "fallback" piece when it is FREE and no active rule backs that (no Ch. 950 Schedule XV
limit): it is green only because of the default. Writes <out>.csv (every fallback piece) and <out>.md (counts per
area and street, and which of the hand-listed centreline ids are still green). Rerun after every fix.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.engine import state  # noqa: E402

TILES = ROOT / "web" / "data" / "tiles" / "14"
EDGES = ROOT / "data" / "work" / "edges.parquet"

# (lat0, lat1, lon0, lon1)
AREAS = {
    "uoft_queens_park": (43.6585, 43.6670, -79.3990, -79.3885),
    "gardiner_waterfront": (43.6330, 43.6480, -79.4060, -79.3600),
    "uoft_west_nearby": (43.6585, 43.6670, -79.4040, -79.3990),   # Willcocks St to Spadina Ave, west of map 1
}

# Centreline ids reported as wrongly green (both sides unless the street name says otherwise).
WATCH = {
    "uoft_queens_park": {
        "Queen's Park Cres W": [30058423, 30058424, 14037010, 1143436, 1143324, 8128862, 30021550, 30153606],
        "Queen's Park (north end)": [6341291, 6341041, 6341247],
        "Queen's Park (south end)": [6345323, 6345324],
        "King's College Circle": [7793196, 7793199],
        "King's College Rd": [30109178, 30109179, 30109148],
        "Hart House Circle": [8128860, 1143422],
        "Tower Rd": [1143231],
        "Galbraith Rd": [30109169],
        "Discovery Lane": [30109183],
    },
    "uoft_west_nearby": {
        "Willcocks St (south side)": [8106356],
        "Spadina Cres": [1143986],
        "Bancroft Ave": [8106335],
    },
    "gardiner_waterfront": {
        "Lake Shore Blvd W": [60060816, 60060795, 60008778, 30139132, 8491741, 13973647, 30082914, 20233582,
                              60031445, 60031504, 1147037, 1147016, 60031444, 30154162, 1147026, 7929918,
                              12763897, 20161453, 20161452, 1146947, 14134990, 14134884, 14134883, 1146831,
                              1146741, 1146615, 14073964, 30136767],
        "Lake Shore Blvd E": [1146535, 60051538, 1146385, 30137694, 30137695, 60051576, 8351267, 1146181,
                              60022041, 20102845, 1146030, 20102846, 2879754, 1145945, 30155159],
        "Bremner Blvd": [30075794, 12763895, 30158129, 6292612, 30106816],
        "CityPlace": [30075930, 60086969, 30036748, 30074646, 20120127, 20364648, 30076866, 30076883, 30076850,
                      30032925, 30076858, 14606849, 14607278, 14607282, 14607286, 30128390],
        "Fort York / Bathurst Quay": [30013784, 60060850, 20054663, 60013560, 30110755, 30102204, 30102194,
                                      30102205, 7553722, 7553726, 1147243, 30145620, 30110608],
        "Waterfront Spadina-Yonge": [7929920, 20054134, 20054128, 7929917, 30096573, 30096572, 30127942,
                                     30128024, 1146604, 30072373],
        "East Bayfront": [30134533, 30132047, 30137699, 30137698, 60034473, 8393296, 60071888, 30087208,
                          30128083, 30087215, 30068335, 30017866, 30105971, 30067802],
        "King St W": [14674278, 60044396, 10223667, 10222712, 10222696, 10222742, 10458506, 10180374, 7929656,
                      1145912],
        "Front St W": [8676871, 10864309],
        "University Ave at Front": [3065754, 10224286],
        "Station St": [14675043, 14063224],
        "Church St": [14254940, 14671649],
        "Scott St": [1146002, 1146104],
        "The Esplanade": [8351165],
    },
}


def tile_xy(lon, lat, z=14):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def pieces(box):
    """Curb pieces whose midpoint lies in box: dicts with cid, side, street, a, b, rules, lon, lat."""
    lat0, lat1, lon0, lon1 = box
    x0, y1 = tile_xy(lon0, lat0)
    x1, y0 = tile_xy(lon1, lat1)
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            p = TILES / str(x) / f"{y}.json"
            if not p.exists():
                continue
            t = json.loads(p.read_text())
            for f in t["f"]:
                _, cid, side, compass, street, r, coords, a, b, fa, fb = f[:11]
                xs, ys = coords[0::2], coords[1::2]
                k = len(xs) // 2
                lon, lat = (xs[k - 1] + xs[k]) / 2 if len(xs) % 2 == 0 else xs[k], (ys[k - 1] + ys[k]) / 2 if len(ys) % 2 == 0 else ys[k]
                if not (lat0 <= lat <= lat1 and lon0 <= lon <= lon1):
                    continue
                rules = [t["r"][i] for i in r.split(",")] if r else []
                yield {"cid": int(cid), "side": side, "compass": compass, "street": street, "a": a, "b": b,
                       "from": fa, "to": fb, "rules": rules, "lon": round(lon, 6), "lat": round(lat, 6),
                       "len": b - a}


def is_fallback(rules, at) -> bool:
    s = state(rules, at)
    if s["code"] != "FREE":
        return False
    return not any(r["c"] == "FREE_LIMIT" for r in s["rules"])


def road_classes():
    try:
        import pandas as pd
        e = pd.read_parquet(EDGES, columns=["FEATURE_CODE_DESC"])
        return dict(zip(e.index.astype(int), e.FEATURE_CODE_DESC))
    except Exception:  # noqa: BLE001 - optional column
        return {}


def run(at: dt.datetime):
    cls = road_classes()
    rows, per_cid = [], {}
    for area, box in AREAS.items():
        for p in pieces(box):
            fb = is_fallback(p["rules"], at)
            k = (area, p["cid"])
            per_cid.setdefault(k, {"pieces": 0, "fallback": 0, "m": 0.0, "fb_m": 0.0})
            d = per_cid[k]
            d["pieces"] += 1
            d["m"] += p["len"]
            if fb:
                d["fallback"] += 1
                d["fb_m"] += p["len"]
                rows.append({"area": area, "cid": p["cid"], "side": p["side"], "compass": p["compass"],
                             "street": p["street"], "class": cls.get(p["cid"], ""), "a": p["a"], "b": p["b"],
                             "from": p["from"], "to": p["to"], "has_any_rule": int(bool(p["rules"])),
                             "lon": p["lon"], "lat": p["lat"]})
    return rows, per_cid


def write(rows, per_cid, at, out: Path):
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out.with_suffix(".csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["area"])
        w.writeheader()
        w.writerows(rows)
    L = [f"# Curbs green only because of the 3-hour default", "",
         f"Evaluated at {at:%a %Y-%m-%d %H:%M} on web/data/tiles/14. Generated by scripts/free_fallback_report.py.", ""]
    for area in AREAS:
        ar = [r for r in rows if r["area"] == area]
        m = sum(r["b"] - r["a"] for r in ar)
        L += [f"## {area}", "", f"- fallback pieces: {len(ar)}, curb length {m / 1000:.2f} km, "
                                f"{len({r['cid'] for r in ar})} centreline segments", ""]
        by_cls = Counter()
        for r in ar:
            by_cls[r["class"]] += r["b"] - r["a"]
        L += ["| road class | km |", "|---|---|"] + [f"| {k} | {v / 1000:.2f} |" for k, v in by_cls.most_common()] + [""]
        L += ["| listed street | ids | still green | ids still green |", "|---|---|---|---|"]
        for name, ids in WATCH[area].items():
            green = [i for i in ids if per_cid.get((area, i), {}).get("fallback")]
            missing = [i for i in ids if (area, i) not in per_cid]
            note = f" (not in area/tiles: {missing})" if missing else ""
            L.append(f"| {name} | {len(ids)} | {len(green)} | {' '.join(map(str, green)) or '-'}{note} |")
        L.append("")
    out.with_suffix(".md").write_text("\n".join(L))
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--at", default="2026-12-03T10:30")
    ap.add_argument("--out", default=str(ROOT / "docs" / "free_fallback"))
    a = ap.parse_args(argv)
    at = dt.datetime.fromisoformat(a.at)
    rows, per_cid = run(at)
    print(write(rows, per_cid, at, Path(a.out)))


if __name__ == "__main__":
    main()
