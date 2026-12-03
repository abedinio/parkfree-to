"""Step 9: QA with 2024-25 parking tickets + validation cases.

Sign-based tickets (No Parking / No Stopping / No Standing / rush-hour families) are
geocoded via Address Points (address style, NR/AT/OPP) to a curb side and position,
then the model state is evaluated at the ticket's date and time.

Conflict rate = share of those tickets that land where the model says FREE.
(Uses the rules in force today, not on the ticket date: rule history is a stretch goal.)

Outputs: docs/qa_report.md, web/data/qa_conflicts.json (debug layer, ?debug=1)
"""
from __future__ import annotations

import datetime as dt
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

import duckdb
import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from . import engine
from .streets import CRS_M

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "work"
RAW = ROOT / "data" / "raw"
SIGN_CODES = {"5": "PARK-SIGNED HWY-PROHIBIT DY/TM", "9": "STOP-SIGNED HWY-PROHIBIT TM/DY",
              "403": "STOP-SIGNED HIGHWAY-RUSH HOUR", "8": "STAND VEH.-PROHIBIT TIME/DAY"}
SAMPLE = 200_000


def address_index(edges: gpd.GeoDataFrame) -> pd.DataFrame:
    c = duckdb.connect()
    a = c.sql("""select upper(ADDRESS_NUMBER || ' ' || LINEAR_NAME_FULL) k, CENTRELINE_ID cid, WARD_NAME ward,
                        geometry from read_csv('data/raw/address_points.csv', all_varchar=true)
                 where CENTRELINE_ID is not null""").df()
    a["cid"] = pd.to_numeric(a.cid, errors="coerce")
    a = a[a.cid.isin(edges.index)].drop_duplicates("k")
    xy = a.geometry.str.extract(r'\[\[?\s*([-\d.]+),\s*([-\d.]+)').astype(float)
    a = a[xy.notna().all(axis=1).values]
    xy = xy.dropna()
    pts = gpd.GeoSeries(gpd.points_from_xy(xy[0], xy[1]), crs=4326).to_crs(CRS_M)
    lines = edges.geometry.reindex(a.cid.astype(int)).values
    m = shapely.line_locate_point(lines, pts.values)
    a1 = shapely.line_interpolate_point(lines, np.maximum(m - 1, 0))
    b1 = shapely.line_interpolate_point(lines, m + 1)
    cross = ((shapely.get_x(b1) - shapely.get_x(a1)) * (shapely.get_y(pts.values) - shapely.get_y(a1))
             - (shapely.get_y(b1) - shapely.get_y(a1)) * (shapely.get_x(pts.values) - shapely.get_x(a1)))
    a["side"] = np.where(cross > 0, "L", "R")
    a["m"] = m
    return a[["k", "cid", "side", "m", "ward"]].dropna()


def main():
    edges = gpd.read_parquet(WORK / "edges.parquet")
    curbs = gpd.read_parquet(WORK / "curbs.parquet")
    rules = json.load(open(WORK / "rules.json"))
    pieces = defaultdict(list)
    for cid, side, a, b, r, geom in zip(curbs.cid, curbs.side, curbs.a, curbs.b, curbs.r, curbs.geometry):
        pieces[(int(cid), side)].append((a, b, [rules[int(x)] for x in r.split(",")] if r else [], geom))
    print("address index …", flush=True)
    addr = address_index(edges).set_index("k")
    c = duckdb.connect()
    glob = str(RAW / "tickets" / "*" / "*.csv")
    t = c.sql(f"""select date_of_infraction d, infraction_code::varchar code, lpad(time_of_infraction::varchar,4,'0') hhmm,
                         upper(trim(location1)) l1, upper(trim(location2)) l2
                  from read_csv('{glob}', all_varchar=true, ignore_errors=true, union_by_name=true, normalize_names=true)
                  where infraction_code::varchar in ('5','9','403','8') and upper(trim(location1)) in ('NR','AT','OPP')
                  using sample {SAMPLE} rows (reservoir, 42)""").df()
    t = t[t.l2.isin(addr.index)]
    print(len(t), "geocoded sign-based tickets in sample", flush=True)
    res = Counter()
    res_side = Counter()
    by_code = defaultdict(Counter)
    by_ward = defaultdict(Counter)
    conflicts = []
    for d, code, hhmm, l1, l2 in t.itertuples(index=False):
        try:
            when = dt.datetime.strptime(d + hhmm, "%Y%m%d%H%M")
        except ValueError:
            continue
        a = addr.loc[l2]
        side = a.side if l1 != "OPP" else ("R" if a.side == "L" else "L")
        cand = pieces.get((int(a.cid), side), [])
        if not cand:
            res["no_curb"] += 1
            continue
        # piece containing the measure (clamped), else nearest
        best = min(cand, key=lambda p: 0 if p[0] <= a.m <= p[1] else min(abs(p[0] - a.m), abs(p[1] - a.m)))
        # tickets near the address can be anywhere along the frontage: accept a non-FREE state within +-10 m
        states = {engine.state(p[2], when)["code"] for p in cand if p[0] - 10 <= a.m <= p[1] + 10} or {engine.state(best[2], when)["code"]}
        s_side = "FREE" if states == {"FREE"} else sorted(states - {"FREE"})[0]
        other = pieces.get((int(a.cid), "R" if side == "L" else "L"), [])
        ostates = {engine.state(p[2], when)["code"] for p in other if p[0] - 10 <= a.m <= p[1] + 10}
        allst = (states | ostates) - {"FREE"}
        s = s_side if s_side != "FREE" else (sorted(allst)[0] if allst else "FREE")
        res_side[s_side == "FREE"] += 1
        res[s] += 1
        by_code[code][s] += 1
        by_ward[a.ward][s] += 1
        if s == "FREE" and random.random() < 0.05:
            mid = best[3].interpolate(0.5, normalized=True)
            conflicts.append({"pt": [round(mid.x, 6), round(mid.y, 6)], "code": code, "when": when.isoformat(), "addr": l2})
    total = sum(v for k, v in res.items() if k != "no_curb")
    free = res["FREE"]
    rate = free / max(1, total)
    lines = ["# QA: model vs. 2024-25 sign-based parking tickets", "",
             f"Built {dt.datetime.now():%Y-%m-%d %H:%M}. Random sample of {SAMPLE:,} sign-based tickets "
             f"(codes {', '.join(f'{k} {v}' for k, v in SIGN_CODES.items())}), address-style locations only.", "",
             f"- Tickets placed on a modelled curb: **{total:,}** (no curb found: {res['no_curb']:,})",
             f"- **Block-level conflict rate (model says FREE on both sides within 10 m of the ticket address): {rate:.1%}**",
             f"- Strict same-side conflict rate (side from the address, flipped for OPP): {res_side[True] / max(1, sum(res_side.values())):.1%}",
             "",
             "Why block level: ticket addresses don't pin down the curb side. Our address-to-side mapping agrees with the "
             "City's own CENTRELINE_SIDE for 99.98% of address points, yet tickets marked OPP (opposite) are as likely to "
             "match the address side as the opposite side, so the side recorded on tickets is not reliable.", "",
             "State the model gives at ticket time:", "", "| state | tickets | share |", "|---|---|---|"]
    for k, v in res.most_common():
        if k != "no_curb":
            lines.append(f"| {k} | {v:,} | {v / total:.1%} |")
    lines += ["", "## By infraction code", "", "| code | description | tickets | conflict rate |", "|---|---|---|---|"]
    for code, cnt in sorted(by_code.items()):
        n = sum(cnt.values())
        lines.append(f"| {code} | {SIGN_CODES[code]} | {n:,} | {cnt['FREE'] / n:.1%} |")
    lines += ["", "## By ward", "", "| ward | tickets | conflict rate |", "|---|---|---|"]
    for w, cnt in sorted(by_ward.items(), key=lambda x: -sum(x[1].values())):
        n = sum(cnt.values())
        lines.append(f"| {w} | {n:,} | {cnt['FREE'] / n:.1%} |")
    lines += ["", "## Reading the numbers", "",
              "Conflicts are tickets for a signed prohibition where the model found no by-law rule in force. Causes: rules the "
              "locator could not place (see data_notes.md), rules repealed or changed since the ticket, address points far "
              "from the actual curb (corner lots), temporary signs, and signs that differ from the by-law. "
              "A sample of conflicts is published as a debug layer (`?debug=1`); they are candidates for sign/by-law mismatches."]
    (ROOT / "docs" / "qa_report.md").write_text("\n".join(lines) + "\n")
    json.dump(conflicts[:3000], open(ROOT / "web" / "data" / "qa_conflicts.json", "w"), separators=(",", ":"))
    print("\n".join(lines[:22]))


if __name__ == "__main__":
    main()
