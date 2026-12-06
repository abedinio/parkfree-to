"""GTHA curb pieces: each city's general on-street rules plus the no-rule approach used for Toronto.

Usage: python -m pipeline.gtha.defaults      (needs data/work/gtha/roads.parquet from pipeline.gtha.roads)

Every curb side of an ORN road segment (segment x L/R, the side's own municipality) becomes curb pieces in the same
schema as Toronto's data/work/curbs.parquet (cid, side, compass, a, b, street, r, geometry, muni). How a side is
treated depends on the road (config gtha):

  not_parkable classes (freeways, ramps, transit)  -> no curb
  private / provincial / airport roads             -> NOT_CITY unless a by-law rule covers it
  regional roads (Regional Municipality of ...)    -> "Regional road: check signs" unless a regional rule covers it
  main roads (Arterial, lanes, service roads)       -> city general rules + UNKNOWN where no by-law rule covers it
  Local / Collector                                 -> city general rules (time limit, overnight / winter bans)

City general rules (config gtha.defaults): a FREE_LIMIT rule with the city's limit and NO_PARKING rules for the
overnight bans. A city whose rules are not confirmed gets one UNKNOWN rule whose text gives the reported rule; a
city with a confirmed ban but no confirmed daytime limit gets UNKNOWN outside the bans. By-law schedule rules
(pipeline.gtha.bylaws) are added to Builder.intervals before assemble() and take priority by the usual engine order.

Outputs: data/work/gtha/curbs.parquet, data/work/gtha/rules.json (rule ids local to the GTHA; the tile export
offsets them).
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import yaml
from shapely.ops import substring

from ..streets import compass_side

ROOT = Path(__file__).resolve().parent.parent.parent
WORK = ROOT / "data" / "work" / "gtha"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))["gtha"]
ALWAYS = {"w": [[127, 0, 1440]], "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0}
REGIONS = {"peel": "Peel", "halton": "Halton", "york": "York", "durham": "Durham"}


def hm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def window(start: str, end: str, season=None) -> dict:
    a, b = hm(start), hm(end)
    w = [[127, a, b]] if a < b else [[127, a, 1440], [127, 0, b]]
    return {**ALWAYS, "w": w, "md": list(season) if season else None}


def src_line(d: dict) -> str:
    return f"{d['name']} general parking rules"


def city_rules(key: str, d: dict) -> list[tuple[dict, dict]]:
    """[(rule, options)] for one city; options may hold north_of (street name prefix) for zone-limited rules."""
    srcs = " ; ".join(d.get("src", []))
    note = (" " + d["note"]) if d.get("note") else ""
    if not d.get("confirmed"):
        return [({"c": "UNKNOWN", "k": "city_default_unconfirmed", "src": f"{d['name']}: general rules not confirmed",
                  "t": f"{d.get('reported', '')} Not confirmed from an official source, so the app does not assume "
                       f"them here. Check the signs. Sources: {srcs}".strip(),
                  "w": ALWAYS, "cf": "low", "muni": key}, {})]
    out = []
    if d.get("limit"):
        h = d["limit"] / 60
        lim = f"{h:g} hours" if h != 1 else "1 hour"
        out.append(({"c": "FREE_LIMIT", "k": "city_default", "src": src_line(d), "mx": int(d["limit"]),
                     "t": f"{d['name']}: park up to {lim} on a street with no signs.{note} Sources: {srcs}",
                     "w": ALWAYS, "cf": "medium", "muni": key}, {}))
    else:
        out.append(({"c": "UNKNOWN", "k": "city_default_no_limit", "src": f"{d['name']}: daytime limit not confirmed",
                     "t": f"{d['name']}'s general time limit for streets with no signs is not confirmed.{note} "
                          f"Check the signs. Sources: {srcs}",
                     "w": ALWAYS, "cf": "low", "muni": key}, {}))
    for ban in d.get("bans") or []:
        out.append(({"c": "NO_PARKING", "k": "city_overnight", "src": f"{d['name']}: {ban['text']}",
                     "t": f"{d['name']}: {ban['text']} (general rule, applies without signs).{note} Sources: {srcs}",
                     "w": window(ban["from"], ban["to"], ban.get("season")), "cf": "medium", "muni": key},
                    {"north_of": ban.get("north_of")}))
    nu = d.get("night_unknown")
    if nu:
        out.append(({"c": "UNKNOWN", "k": "city_overnight_unconfirmed", "src": f"{d['name']}: overnight rules not confirmed",
                     "t": f"{d['name']}: {nu['text']} Check the signs. Sources: {srcs}",
                     "w": window(nu["from"], nu["to"]), "cf": "low", "muni": key}, {}))
    return out


def side_kind(cls: str, jur: str) -> str:
    """skip | not_city | regional | main | city for a road class + ORN jurisdiction."""
    if cls in CFG["not_parkable"]:
        return "skip"
    parts = [p.strip() for p in (jur or "").split(";")]
    if any(p.startswith("Regional Municipality of") for p in parts):
        return "regional"
    if cls in CFG["private_class"] or any(p in CFG["not_city_jurisdiction"] for p in parts):
        return "not_city"
    if cls in CFG["main_road"]:
        return "main"
    if cls in CFG["city_default"]:
        return "city"
    return "main"


def region_of(jur: str) -> str:
    for p in (jur or "").split(";"):
        p = p.strip()
        if p.startswith("Regional Municipality of"):
            return p.replace("Regional Municipality of", "").strip()
    return ""


def travel_vector(geom, flow: str) -> np.ndarray:
    (x0, y0), (x1, y1) = geom.coords[0], geom.coords[-1]
    v = np.array([x1 - x0, y1 - y0]) * (1 if flow == "Positive" else -1)
    n = np.linalg.norm(v)
    return v / n if n else v


def median_sides(roads: gpd.GeoDataFrame, twin_m: float = 60.0) -> set[tuple[int, str]]:
    """Inner (median) sides of divided roads. ORN draws a divided road as two one-way carriageways; on each, the
    side left of the travel direction faces the other carriageway and is not a curb. A one-way segment counts as a
    carriageway when a same-name one-way segment heading the opposite way lies within twin_m."""
    one = roads[roads.flow.isin(["Positive", "Negative"])]
    if one.empty:
        return set()
    vec = {i: travel_vector(g, f) for i, g, f in zip(one.index, one.geometry, one.flow)}
    tree = one.sindex
    names = one.name.values
    ids = one.index.values
    out = set()
    for k, (i, g, nm) in enumerate(zip(ids, one.geometry, names)):
        if not nm:
            continue
        mid = g.interpolate(0.5, normalized=True)
        for j in tree.query(mid.buffer(twin_m)):
            if names[j] == nm and ids[j] != i and vec[i] @ vec[ids[j]] < -0.5 and one.geometry.iloc[j].distance(mid) <= twin_m:
                # left of travel: L when travelling along the digitised direction (Positive), else R
                out.add((int(i), "L" if one.flow.iloc[k] == "Positive" else "R"))
                break
    return out


class NorthOf:
    """Is a point north of a named street (e.g. Oakville north of Dundas)? Interpolates the street's northing by
    easting along its vertices."""

    def __init__(self, roads: gpd.GeoDataFrame, muni: str, prefix: str):
        s = roads[(roads.muni_l == muni) | (roads.muni_r == muni)]
        s = s[s.name.str.upper().str.startswith(prefix.upper())]
        xy = np.array([c for g in s.geometry for c in g.coords])
        order = np.argsort(xy[:, 0]) if len(xy) else []
        self.x, self.y = (xy[order, 0], xy[order, 1]) if len(xy) else (np.array([]), np.array([]))

    def __call__(self, x: float, y: float) -> bool:
        if not len(self.x):
            return False
        return y > float(np.interp(x, self.x, self.y))


class Builder:
    def __init__(self, roads: gpd.GeoDataFrame | None = None):
        self.roads = roads if roads is not None else gpd.read_parquet(WORK / "roads.parquet")
        self.rules: list[dict] = []
        self.intervals = defaultdict(list)    # (rid, side) -> [(a, b, rule id)] from by-law schedules
        self.stats = defaultdict(Counter)
        self.unlocated: list[dict] = []

    def add_rule(self, rule: dict, pieces) -> int:
        rid = len(self.rules)
        rule["id"] = rid
        self.rules.append(rule)
        for seg, side, a, b in pieces:
            self.intervals[(int(seg), side)].append((float(a), float(b), rid))
        return rid

    def base_rules(self):
        """{city key: [(rule id, zone test or None)]} and the no-rule ids."""
        city = {}
        for key, d in CFG["defaults"].items():
            lst = []
            for rule, opt in city_rules(key, d):
                test = NorthOf(self.roads, key, opt["north_of"]) if opt.get("north_of") else None
                lst.append((self.add_rule(rule, []), test))
            city[key] = lst
        for reg, d in (CFG.get("regional_defaults") or {}).items():
            city["region:" + reg] = [(self.add_rule(rule, []), None) for rule, _ in city_rules("region_" + reg.lower(), d)]
        nr = CFG["no_rule"]
        unknown = self.add_rule({"c": "UNKNOWN", "k": "no_rule", "src": nr["UNKNOWN"]["src"],
                                 "t": nr["UNKNOWN"]["text"], "w": ALWAYS, "cf": "low"}, [])
        not_city = self.add_rule({"c": "NOT_CITY", "k": "no_rule", "src": nr["NOT_CITY"]["src"],
                                  "t": nr["NOT_CITY"]["text"], "w": ALWAYS, "cf": "low"}, [])
        regional = {}
        for reg in list(REGIONS.values()):
            regional[reg] = self.add_rule({"c": "UNKNOWN", "k": "no_rule_regional", "src": nr["REGIONAL"]["src"],
                                           "t": nr["REGIONAL"]["text"].format(region=reg), "w": ALWAYS,
                                           "cf": "low"}, [])
        return city, unknown, not_city, regional

    def assemble(self) -> gpd.GeoDataFrame:
        city, unknown, not_city, regional = self.base_rules()
        medians = median_sides(self.roads)
        self.stats["median_sides"]["count"] = len(medians)
        rows = []
        r = self.roads
        for seg, geom, L, name, cls, jur, ml, mr in zip(r.index.astype("int64"), r.geometry, r.length_m, r.name,
                                                         r["class"], r.jurisdiction, r.muni_l, r.muni_r):
            kind = side_kind(cls, jur)
            if kind == "skip":
                self.stats["skip"][cls] += 1
                continue
            mid = geom.interpolate(0.5, normalized=True)
            for side, muni in (("L", ml), ("R", mr)):
                if not muni or (seg, side) in medians:
                    continue
                ivs = self.intervals.get((seg, side), [])
                cuts = {0.0, float(L)}
                for a, b, _ in ivs:
                    cuts.add(min(max(a, 0.0), L))
                    cuts.add(min(max(b, 0.0), L))
                cuts = sorted(cuts)
                compass = compass_side(geom, side)
                base = []
                if kind in ("main", "city"):
                    base = [rid for rid, test in city.get(muni, []) if test is None or test(mid.x, mid.y)]
                elif kind == "regional":
                    # the Region's general rules; its FREE_LIMIT never shows while no schedule rule covers the curb
                    # (the "Regional road: check signs" UNKNOWN outranks it), but its overnight ban does
                    base = [rid for rid, _ in city.get("region:" + region_of(jur), [])]
                for a, b in zip(cuts[:-1], cuts[1:]):
                    if b - a < 0.3:
                        continue
                    midp = (a + b) / 2
                    rids = sorted({rid for x, y, rid in ivs if x <= midp <= y})
                    if not rids:
                        if kind == "main":
                            rids.append(unknown)
                        elif kind == "not_city":
                            rids.append(not_city)
                        elif kind == "regional":
                            rids.append(regional.get(region_of(jur), unknown))
                    self.stats["kind"][kind] += round(b - a)
                    rows.append((seg, side, compass, round(a, 1), round(b, 1), name.title() if name else "",
                                 ",".join(map(str, sorted(set(rids) | set(base)))), substring(geom, a, b), muni))
        g = gpd.GeoDataFrame(rows, columns=["cid", "side", "compass", "a", "b", "street", "r", "geometry", "muni"],
                             crs=self.roads.crs)
        return g.to_crs(4326)


def main():
    b = Builder()
    from .bylaws import apply_all
    apply_all(b)
    g = b.assemble()
    WORK.mkdir(parents=True, exist_ok=True)
    g.to_parquet(WORK / "curbs.parquet")
    json.dump(b.rules, open(WORK / "rules.json", "w"))
    import pandas as pd
    pd.DataFrame(b.unlocated).to_csv(WORK / "unlocated_rules.csv", index=False)
    km = {k: v / 1000 for k, v in b.stats["kind"].items()}
    print(f"{len(g)} GTHA curb pieces; {len(b.rules)} rules; curb km by kind:",
          {k: round(v) for k, v in km.items()})
    for k, v in b.stats.items():
        if k not in ("kind", "skip"):
            print(" ", k, dict(v))


if __name__ == "__main__":
    main()
