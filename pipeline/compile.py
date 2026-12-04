"""Step 6: compile every source into curb pieces with rule references.

For each curb side (centreline segment x L/R) we collect intervals from:
  Ch. 950 schedules (No Stopping/Standing/Parking, reserved zones, restricted periods,
  North York winter Schedule IV), Ch. 910 Schedule I/V paid parking (By-law 253-2026),
  permit areas (polygons + ticket-derived hours), hydrants (3 m), intersections (9 m),
  level railway crossings (15 m), CaféTO curb-lane cafés (seasonal);
  and, on curbs with no by-law rule only, parking signs read from street photos and confirmed by a person
  (curated/curb_overrides.csv, pipeline/signread).
then cut the side at every interval boundary. Each piece carries the ids of the
rules that cover it; the state at a given date/time is evaluated by the client
(web/app.js) and by pipeline/engine.py with the same priority logic.

Outputs: data/work/curbs.parquet, data/work/rules.json, docs/data_notes.md
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
import yaml
from shapely.ops import substring

from . import streets, tickets
from .locate import Locator
from .timeparse import parse

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
WORK = ROOT / "data" / "work"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))
TODAY = dt.date.today()


def hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def max_minutes(s: str | None) -> int | None:
    if not s:
        return None
    m = re.search(r"([\d.]+)\s*(hours?|hrs?|h\b|minutes?|mins?)", s, re.I)
    if not m:
        return None
    n = float(m.group(1))
    return int(n * 60) if m.group(2).lower().startswith("h") else int(n)


class Builder:
    def __init__(self):
        self.net = streets.load()
        self.loc = Locator(self.net, features=streets.load_features())
        self.rules: list[dict] = []
        self.intervals = defaultdict(list)   # (eid, side) -> [(a, b, rule_id)]
        self.stats = defaultdict(Counter)
        self.unlocated: list[dict] = []   # every rule the locator couldn't place (validation reads these)

    def add_rule(self, rule: dict, pieces) -> int:
        rid = len(self.rules)
        rule["id"] = rid
        self.rules.append(rule)
        for eid, side, a, b in pieces:
            self.intervals[(int(eid), side)].append((float(a), float(b), rid))
        return rid

    # ------------------------------------------------------------ Ch. 950
    def ch950(self):
        df = pd.read_parquet(WORK / "rules_950.parquet")
        sched = CFG["schedules"]
        df = df[df.template.isin(list(sched)) & (df.status != "Repealed")]
        df = df.drop_duplicates(subset=["template", "fields"])
        for r in df.itertuples():
            f = json.loads(r.fields)
            exp = None if pd.isna(r.expiry) or str(r.expiry) in ("", "None", "nan") else str(r.expiry)
            if exp and str(exp)[:10] < TODAY.isoformat():
                self.stats["950_skipped"]["expired"] += 1
                continue
            cfg = sched[r.template]
            highway = f.get("Highway")
            location = f.get("Between") or f.get("Location")
            side = f.get("Side") or f.get("Side_Parking")
            ttext = (f.get("Prohibited_Times_and_or_Days") or f.get("Times_and_or_Days")
                     or f.get("Hours__daily_as_indicated_below_") or f.get("Time_and_or_Days"))
            maxp = f.get("Maximum_Period_Permitted") or f.get("Maximum_Period_Parking")
            if r.template == "04":
                when = {"w": [[127, 120, 360]], "md": [1201, 331], "m": None, "dom": None, "dr": None,
                        "xh": 0, "hs": 0}
                ok = True
                ttext = "2:00 a.m. to 6:00 a.m., Dec. 1 to Mar. 31"
            else:
                when, ok = parse(ttext)
            self.stats["time_parse"]["ok" if ok else "fail"] += 1
            located = self.loc.locate(highway, location, side)
            key = f"950-{r.template}"
            self.stats[key]["located" if located.pieces else "failed"] += 1
            if not located.pieces:
                self.stats["locate_fail_reason"][located.reason] += 1
                self.stats["locate_fail_examples"][f"{key} | {highway} | {location}"] += 1
                self.unlocated.append({"schedule": key, "highway": highway, "location": location, "side": side,
                                       "time_text": ttext, "code": cfg["code"] if ok else "UNKNOWN",
                                       "kind": cfg.get("kind"), "reason": located.reason, "bylaw": r.bylaw,
                                       "w": json.dumps(when) if ok else None})
                continue
            code = cfg["code"] if ok else "UNKNOWN"
            conf = located.confidence if ok else "low"
            eff = r.effective if (r.status == "Added" and not pd.isna(r.effective) and r.effective) else None
            text = f"{highway}, {side or 'both sides'}: {location or 'entire length'}. {ttext or ''}".strip()
            if maxp:
                text += f" Max {maxp}."
            self.add_rule({
                "c": code, "k": cfg.get("kind"), "src": cfg["label"], "t": text,
                "w": when, "mx": max_minutes(maxp), "cf": conf,
                "bl": r.bylaw, "eff": str(eff)[:10] if eff else None,
                "exp": str(exp)[:10] if exp else None,
            }, located.pieces)

    # ------------------------------------------------------------ Ch. 910
    def ch910(self):
        df = pd.read_parquet(WORK / "paid_910.parquet")
        for r in df.itertuples():
            when, ok = parse(r.hours)
            located = self.loc.locate(r.highway, r.between, r.side)
            key = f"910-{r.schedule}"
            self.stats[key]["located" if located.pieces else "failed"] += 1
            self.stats["time_parse_910"]["ok" if ok else "fail"] += 1
            if not located.pieces:
                self.stats["locate_fail_reason"][located.reason] += 1
                self.stats["locate_fail_examples"][f"{key} | {r.highway} | {r.between}"] += 1
                self.unlocated.append({"schedule": key, "highway": r.highway, "location": r.between, "side": r.side,
                                       "time_text": r.hours, "code": "PAID" if ok else "UNKNOWN",
                                       "kind": "machine" if r.schedule == "I" else "mobile_only",
                                       "reason": located.reason, "bylaw": "253-2026",
                                       "w": json.dumps(when) if ok else None})
                continue
            label = "Paid parking, machine (Ch. 910 Sched. I)" if r.schedule == "I" else "Paid parking, mobile only (Ch. 910 Sched. V)"
            self.add_rule({
                "c": "PAID" if ok else "UNKNOWN", "k": "machine" if r.schedule == "I" else "mobile_only",
                "src": label, "t": f"{r.highway}, {r.side}: {r.between}. {r.hours}. {r.fee}, max {r.max_period}.",
                "w": when, "mx": None if pd.isna(r.max_min) else int(r.max_min),
                "fee": None if pd.isna(r.fee_cents_h) else int(r.fee_cents_h),
                "cf": located.confidence if ok else "low", "bl": "253-2026", "eff": None, "exp": None,
                "asof": r.as_of,
            }, located.pieces)

    # ------------------------------------------------------------ point and edge rules
    def point_rules(self):
        e = self.net.edges
        park = e[e.parkable]
        geoms = park.geometry.values
        ids = park.index.values.astype(int)
        tree = shapely.STRtree(geoms)

        def snap_points(pts, maxd):
            pts = np.array([shapely.get_geometry(p, 0) if p.geom_type.startswith("Multi") else p for p in pts])
            idx, dist = tree.query_nearest(pts, max_distance=maxd, return_distance=True, all_matches=False)
            out = []
            for pi, gi in zip(idx[0], idx[1]):
                g = geoms[gi]
                p = pts[pi]
                m = g.project(p)
                a = g.interpolate(max(0, m - 1))
                b = g.interpolate(min(g.length, m + 1))
                cross = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
                out.append((int(ids[gi]), "L" if cross > 0 else "R", m, g.length))
            return out

        # hydrants
        hy = gpd.read_file(RAW / "hydrants.geojson").to_crs(streets.CRS_M)
        hb = CFG["hydrant_buffer_m"]
        rid = self.add_rule({"c": "UNUSABLE", "k": "hydrant", "src": "Fire hydrant, 3 m each side (Ch. 950-400D(2))",
                             "t": "No parking within 3 m of a fire hydrant, at all times.", "w": ALWAYS,
                             "cf": "high"}, [])
        n = 0
        for eid, side, m, L in snap_points(hy.geometry.values, CFG["hydrant_snap_m"]):
            self.intervals[(eid, side)].append((max(0, m - hb), min(L, m + hb), rid))
            n += 1
        self.stats["points"]["hydrants_snapped"] = n
        self.stats["points"]["hydrants_total"] = len(hy)

        # intersections: 9 m (+ assumed half-width of the cross street) from each end at real intersections
        buf = CFG["intersection_buffer_m"] + CFG["cross_street_halfwidth_m"]
        rid = self.add_rule({"c": "UNUSABLE", "k": "intersection",
                             "src": "Within 9 m of an intersecting roadway (Ch. 950-400D(3))",
                             "t": "No parking within 9 m of an intersecting roadway unless signs say otherwise. "
                                  "Modelled as 9 m from the cross street's curb (assumed 5 m from its centreline).",
                             "w": ALWAYS, "cf": "medium"}, [])
        deg = self.net.node_degree_roads
        for eid, a, b, L in zip(park.index.astype(int), park.FROM_INTERSECTION_ID, park.TO_INTERSECTION_ID, park.length_m):
            for node, at_start in ((int(a), True), (int(b), False)):
                if deg.get(node, 0) >= 3:
                    iv = (0.0, min(L, buf)) if at_start else (max(0.0, L - buf), L)
                    for s in ("L", "R"):
                        self.intervals[(eid, s)].append((*iv, rid))

        # level railway crossings: 15 m
        it = gpd.read_file(RAW / "intersections.geojson").to_crs(streets.CRS_M)
        rail = it[(it.ELEVATION_FEATURE_CODE_DESC == "Railway") & it.CLASSIFICATION_DESC.str.contains("Single Level", na=False)]
        rid = self.add_rule({"c": "UNUSABLE", "k": "railway", "src": "Level railway crossing, 15 m (Ch. 950-400D(4))",
                             "t": "No parking within 15 m of a level railway crossing.", "w": ALWAYS, "cf": "medium"}, [])
        rb = CFG["railway_buffer_m"]
        for eid, side, m, L in snap_points(rail.geometry.values, 10):
            for s in ("L", "R"):
                self.intervals[(eid, s)].append((max(0, m - rb), min(L, m + rb), rid))
        self.stats["points"]["railway_crossings"] = len(rail)

        # CaféTO curb-lane cafés (seasonal)
        cafe = gpd.read_file(RAW / "cafeto.geojson")
        cafe = cafe[cafe.INTERVENTION_TYPE.str.contains("Curb Lane", na=False)].to_crs(streets.CRS_M)
        a, b = CFG["cafeto_season"]
        md = [int(a.replace("-", "")), int(b.replace("-", ""))]
        cm = CFG["cafeto_curb_m"] / 2
        for (eid, side, m, L), (_, row) in zip(snap_points(cafe.geometry.values, 30), cafe.iterrows()):
            rid = self.add_rule({"c": "UNUSABLE", "k": "cafeto", "src": "CaféTO curb-lane café (seasonal)",
                                 "t": f"Curb-lane café: {row.OPERATOR_NAME} at {row.MUNICIPAL_ADDRESS}. Season dates assumed {a} to {b}.",
                                 "w": {**ALWAYS, "md": md}, "cf": "low"}, [])
            self.intervals[(eid, side)].append((max(0, m - cm), min(L, m + cm), rid))
        self.stats["points"]["cafeto"] = len(cafe)

    # ------------------------------------------------------------ permit
    def permits(self):
        areas = gpd.read_file(RAW / "permit_areas.geojson").to_crs(streets.CRS_M)[["AREA_LONG_CODE", "geometry"]]
        e = self.net.edges
        park = e[e.parkable & ~e.FEATURE_CODE_DESC.isin(["Major Arterial"])]
        mid = park.copy()
        mid["geometry"] = park.geometry.interpolate(0.5, normalized=True)
        j = gpd.sjoin(mid[["LINEAR_NAME_FULL", "length_m", "geometry"]], areas, predicate="within", how="inner")
        j = j[~j.index.duplicated()]
        hours = tickets.permit_hours(CFG["permit_from_tickets_min"])
        d0 = CFG["permit_polygon_default"]
        default_when = {**ALWAYS, "w": [[127, hhmm(d0["start"]), hhmm(d0["end"])]]}
        cache = {}
        for eid, short, L, area in zip(j.index.astype(int), j.LINEAR_NAME_FULL, j.length_m, j.AREA_LONG_CODE):
            key = (short or "").upper()
            h = hours.get(key)
            ck = (area, key if h else None)
            if ck not in cache:
                if h:
                    w = {k: v for k, v in h.items() if k != "n"}
                    rule = {"c": "PERMIT", "k": "tickets", "area": area,
                            "src": f"Permit parking area {area} (approximate hours from {h['n']:,} no-permit tickets, 2024-25)",
                            "t": f"Street inside permit area {area}. Hours estimated from when 'no permit' tickets were "
                                 f"issued on {short} plus the common 12:01-7:00 a.m. period. Check the signs.",
                            "w": w, "cf": "low"}
                else:
                    rule = {"c": "PERMIT_POSSIBLE", "k": "polygon", "area": area,
                            "src": f"Inside permit parking area {area} (street may not be licensed)",
                            "t": f"Inside permit parking area {area}. Not every street in an area is licensed; most permit "
                                 "streets are permit-only 12:01-7:00 a.m. Check the signs.",
                            "w": default_when, "cf": "low"}
                cache[ck] = self.add_rule(rule, [])
            rid = cache[ck]
            for s in ("L", "R"):
                self.intervals[(eid, s)].append((0.0, float(L), rid))
            self.stats["permit"]["tickets" if h else "polygon_only"] += 1

    # ------------------------------------------------------------ no-rule default
    def no_rule_defaults(self) -> dict[str, int]:
        """Rules for curbs with no by-law rule (config no_rule_default), by road class. Unsigned Local and Collector
        curbs keep the 3-hour default (no rule = FREE); arterials with no rule are UNKNOWN; campus, private and new
        roads (class Other, Pending, Access Road) are NOT_CITY. Returns {road class: rule id}."""
        out = {}
        for code, d in CFG["no_rule_default"].items():
            rid = self.add_rule({"c": code, "k": "no_rule", "src": d["src"], "t": d["text"], "w": ALWAYS,
                                 "cf": "low"}, [])
            for cls in d["classes"]:
                out[cls] = rid
        return out

    # ------------------------------------------------------------ confirmed street signs
    def sign_overrides(self, path: Path | None = None) -> dict:
        """Confirmed sign rows (curated/curb_overrides.csv) -> {(eid, side): [(a, b, rule id)]}. Used by assemble only
        where a curb piece has no by-law rule, so they never override the City's data."""
        path = path or ROOT / "curated" / "curb_overrides.csv"
        out = defaultdict(list)
        if not path.exists():
            return out
        df = pd.read_csv(path, dtype=str).fillna("")
        lengths = self.net.edges.length_m
        for r in df.itertuples():
            if r.code not in CFG["priority"] or not r.cid or r.side not in ("L", "R") or int(r.cid) not in lengths.index:
                self.stats["sign_override"]["skipped: bad code, cid or side"] += 1
                continue
            when, ok = parse(r.times or "Anytime")
            if not ok:
                self.stats["sign_override"]["skipped: times not understood"] += 1
                continue
            L = float(lengths.loc[int(r.cid)])
            a = float(r.a) if r.a else 0.0
            b = float(r.b) if r.b else L
            mx = int(float(r.max_hours) * 60) if r.max_hours else None
            src = f"Street sign, photo {r.source_date}" + (f" by {r.credit}" if r.credit else "") + \
                " (Mapillary, CC BY-SA 4.0), confirmed by hand"
            rid = self.add_rule({"c": r.code, "k": "sign_photo", "src": src, "url": r.source,
                                 "t": (r.text or r.code.replace("_", " ").title()) + (f" {r.times}" if r.times else ""),
                                 "w": when, "mx": mx, "cf": "medium"}, [])
            out[(int(r.cid), r.side)].append((a, b, rid))
            self.stats["sign_override"]["rows"] += 1
        return out

    # ------------------------------------------------------------ assemble
    def assemble(self) -> gpd.GeoDataFrame:
        e = self.net.edges
        park = e[e.parkable]
        defaults = self.no_rule_defaults()
        signs = self.sign_overrides()
        point_kinds = set(CFG["no_rule_ignores"])
        is_point = {r["id"] for r in self.rules if r.get("k") in point_kinds}
        rows = []
        for eid, geom, L, nm, short, muni, cls in zip(park.index.astype(int), park.geometry, park.length_m,
                                                      park.LINEAR_NAME_FULL_LEGAL, park.LINEAR_NAME_FULL, park.muni,
                                                      park.FEATURE_CODE_DESC):
            for side in ("L", "R"):
                ivs = self.intervals.get((eid, side), [])
                sivs = signs.get((eid, side), [])
                cuts = {0.0, float(L)}
                for a, b, _ in ivs + sivs:
                    cuts.add(min(max(a, 0.0), L))
                    cuts.add(min(max(b, 0.0), L))
                cuts = sorted(cuts)
                compass = streets.compass_side(geom, side)
                for a, b in zip(cuts[:-1], cuts[1:]):
                    if b - a < 0.3:
                        continue
                    midp = (a + b) / 2
                    rids = sorted({rid for x, y, rid in ivs if x <= midp <= y})
                    srids = sorted({rid for x, y, rid in sivs if x <= midp <= y})
                    if srids and all(r in is_point for r in rids):        # no by-law rule: a confirmed sign fills it
                        rids += srids
                        self.stats["sign_override"]["metres"] += round(b - a)
                    elif srids:
                        self.stats["sign_override"]["metres not used (by-law rule present)"] += round(b - a)
                    if cls in defaults and all(r in is_point for r in rids):
                        rids.append(defaults[cls])
                        self.stats["no_rule_default"][cls] += round(b - a)
                    rows.append((eid, side, compass, round(a, 1), round(b, 1), nm or short, ",".join(map(str, rids)),
                                 substring(geom, a, b), muni))
        g = gpd.GeoDataFrame(rows, columns=["cid", "side", "compass", "a", "b", "street", "r", "geometry", "muni"],
                             crs=streets.CRS_M)
        # merge adjacent pieces with identical rule sets
        g = g.to_crs(4326)
        return g


ALWAYS = {"w": [[127, 0, 1440]], "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0}


def main():
    b = Builder()
    print("Ch. 950 …", flush=True)
    b.ch950()
    print("Ch. 910 …", flush=True)
    b.ch910()
    print("points …", flush=True)
    b.point_rules()
    print("permits …", flush=True)
    b.permits()
    print("assemble …", flush=True)
    g = b.assemble()
    g.to_parquet(WORK / "curbs.parquet")
    json.dump(b.rules, open(WORK / "rules.json", "w"))
    write_unlocated(b)
    write_notes(b, g)
    print(len(g), "curb pieces;", len(b.rules), "rules")


def write_unlocated(b: Builder):
    """All unlocated Ch. 950 / 910 rules -> data/work/unlocated_rules.parquet (additive; curbs are unchanged)."""
    pd.DataFrame(b.unlocated, columns=["schedule", "highway", "location", "side", "time_text", "code", "kind",
                                       "reason", "bylaw", "w"]).astype(str).to_parquet(WORK / "unlocated_rules.parquet")


def unlocated_only():
    """Rebuild only unlocated_rules.parquet (locates Ch. 950 and 910 again, writes nothing else)."""
    b = Builder()
    b.ch950()
    b.ch910()
    write_unlocated(b)
    return len(b.unlocated)


def write_notes(b: Builder, g):
    s = b.stats
    lines = ["# Data notes (generated by pipeline/compile.py)", "", f"Built {dt.datetime.now():%Y-%m-%d %H:%M}.", ""]
    lines += ["## Locate rate by schedule", "", "| schedule | located | failed | rate |", "|---|---|---|---|"]
    tot_l = tot_f = 0
    for k in sorted(x for x in s if x.startswith(("950-", "910-"))):
        l_, f_ = s[k]["located"], s[k]["failed"]
        tot_l += l_
        tot_f += f_
        lines.append(f"| {k} | {l_} | {f_} | {l_ / max(1, l_ + f_):.1%} |")
    lines.append(f"| **all** | {tot_l} | {tot_f} | {tot_l / max(1, tot_l + tot_f):.1%} |")
    tp = s["time_parse"]
    lines += ["", f"Time text parsed (Ch. 950 rules kept): {tp['ok']}/{tp['ok'] + tp['fail']} "
                  f"({tp['ok'] / max(1, tp['ok'] + tp['fail']):.1%}). Unparsed rules are shown as UNKNOWN.", ""]
    t9 = s["time_parse_910"]
    lines += [f"Time text parsed (Ch. 910): {t9['ok']}/{t9['ok'] + t9['fail']}.", ""]
    lines += ["## Locate failures by reason", ""] + [f"- {k}: {v}" for k, v in s["locate_fail_reason"].most_common()]
    lines += ["", "## Sample of unlocated rules", ""] + [f"- {k}" for k, _ in list(s["locate_fail_examples"].most_common())[:60]]
    lines += ["", "## Point rules", ""] + [f"- {k}: {v}" for k, v in s["points"].items()]
    lines += ["", "## Curbs with no by-law rule (config no_rule_default)", ""] + \
        [f"- {k}: {v / 1000:,.1f} km of curb" for k, v in sorted(s["no_rule_default"].items())]
    lines += ["", "## Street signs confirmed from photos (curated/curb_overrides.csv, no-rule curbs only)", ""] + \
        [f"- {k}: {v}" for k, v in sorted(s["sign_override"].items())]
    lines += ["", "## Permit parking", ""] + [f"- {k}: {v} segments" for k, v in s["permit"].items()]
    lines += ["", f"## Output", "", f"- {len(g):,} curb pieces, {len(b.rules):,} rules", ""]
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "data_notes.md").write_text("\n".join(lines))
    print("\n".join(lines[:40]))


if __name__ == "__main__":
    main()
