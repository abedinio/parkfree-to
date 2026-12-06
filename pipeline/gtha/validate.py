"""Ticket check for GTHA curbs (Mississauga 2025, Brampton Aug 2017 - Jul 2018: the latest each city publishes).

Usage: python -m pipeline.gtha.validate      -> docs/gtha_validation.md

Same idea as the Toronto ticket validation: a ticket for parking where a sign prohibits it means the curb was not
free to park at that time. Primary measure = permissive error: the share of signed-prohibition tickets whose curb
the map shows as FREE (or PAID) at the ticket's date and time. A second check uses overnight-ban tickets (2-6 a.m.):
the map should show No Parking there. Tickets are placed by address: house number + street matched to ORN segment
house ranges (odd / even side), interpolated along the segment.
Licence: City of Mississauga and City of Brampton open data (Open Government Licence). Only offence, address, date
and time are read; the services carry no plate numbers.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import geopandas as gpd
import numpy as np
import requests

from ..engine import state
from .bylaws.common import NAME_ABBR, words_ordinals

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "gtha" / "tickets"
WORK = ROOT / "data" / "work" / "gtha"
TZ = ZoneInfo("America/Toronto")

SOURCES = {
    "mississauga": {
        "url": "https://services6.arcgis.com/hM5ymMLbxIyWTjn2/arcgis/rest/services/Parking_Tickets_2025/FeatureServer/0/query",
        "period": "2025", "addr": "LOCATIONDESC1", "desc": "VIODESCRIPTION", "id": "ObjectId",
        "where": "1=1",
        "signed": [r"^Parking vehicle in prohibited area", r"^Stopping vehicle in prohibited area",
                   r"^Parking vehicle longer than permitted by authorized signs"],
        "overnight": [r"between 2:00am and 6:00am"],
    },
    "brampton": {
        "url": "https://services3.arcgis.com/rl7ACuZkiFsmDA2g/ArcGIS/rest/services/Parking_Tickets/FeatureServer/0/query",
        "period": "Aug 2017 - Jul 2018", "addr": "ADDRESS", "desc": "VIODESCRIPTION", "id": "OBJECTID",
        "where": "ISSUEDATE >= DATE '2017-08-01' AND VOIDSTATUS = 'NO'",
        "signed": [r"^PARK IN A PROHIBITED AREA", r"^STOP IN PROHIBITED AREA", r"^STOP PROHIBITED TIME AS POSTED",
                   r"^PARK PROHIBITED TIME AS POSTED"],
        "overnight": [r"^PARKING 2:00 AM TO 6:00 AM PROHIBITED"],
    },
}
OK_FREE = {"FREE", "PAID"}
ABBR = {"st": "street", "rd": "road", "dr": "drive", "ave": "avenue", "av": "avenue", "blvd": "boulevard",
        "cres": "crescent", "cr": "crescent", "crt": "court", "ct": "court", "pl": "place", "ln": "lane",
        "terr": "terrace", "ter": "terrace", "tr": "trail", "trl": "trail", "pkwy": "parkway", "cir": "circle",
        "gt": "gate", "hts": "heights", "sq": "square", "gdns": "gardens", "e": "east", "w": "west", "n": "north",
        "s": "south", "cv": "cove", "wy": "way", "hwy": "highway", "sdrd": "sideroad"}


def fetch(city: str) -> list[dict]:
    src = SOURCES[city]
    p = RAW / f"{city}.json"
    if p.exists():
        return json.loads(p.read_text())
    pats = src["signed"] + src["overnight"]
    out, off = [], 0
    while True:
        r = requests.post(src["url"], timeout=180, data={
            "where": src["where"], "outFields": f"{src['addr']},{src['desc']},ISSUEDATE,ISSUETIME",
            "returnGeometry": "false", "f": "json", "orderByFields": src["id"], "resultOffset": off,
            "resultRecordCount": 2000})
        r.raise_for_status()
        fs = r.json().get("features", [])
        out += [f["attributes"] for f in fs if any(re.search(x, (f["attributes"][src["desc"]] or "").strip(), re.I)
                                                    for x in pats)]
        off += len(fs)
        if not fs or (len(fs) < 2000 and not r.json().get("exceededTransferLimit")):
            break
        if off % 50000 < 2000:
            print(f"  {city}: {off} read, {len(out)} kept", flush=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out))
    return out


def when(city: str, a: dict) -> dt.datetime | None:
    d = a.get("ISSUEDATE")
    if d is None:
        return None
    day = dt.datetime.fromtimestamp(d / 1000, dt.timezone.utc)
    day = day.astimezone(TZ).date() if city == "mississauga" else day.date()
    t = a.get("ISSUETIME")
    if isinstance(t, str):
        m = re.match(r"(\d{1,2}):(\d{2})", t)
        if not m:
            return None
        hh, mm = int(m.group(1)), int(m.group(2))
    elif isinstance(t, (int, float)):
        s = int(t / 1000) % 86400                         # Brampton: time on 1899-12-30/31, UTC clock = local
        hh, mm = s // 3600, s % 3600 // 60
    else:
        return None
    return dt.datetime(day.year, day.month, day.day, hh, mm)


def norm_street(s: str) -> str:
    s = words_ordinals(re.sub(r"[.,]", " ", s.lower()))
    return " ".join(ABBR.get(w, w) for w in s.split())


class Geocoder:
    def __init__(self, roads: gpd.GeoDataFrame, city: str):
        r = roads[(roads.muni_l == city) | (roads.muni_r == city)]
        self.by = defaultdict(list)
        for rid, nm, lf, lt, rf, rt, L in zip(r.index, r.name, r.l_from, r.l_to, r.r_from, r.r_to, r.length_m):
            self.by[norm_street(nm)].append((int(rid), int(lf or 0), int(lt or 0), int(rf or 0), int(rt or 0), L))

    def __call__(self, addr: str):
        """'659 DODSWORTH CRES', or Brampton's 'SIMMONS BLVD NEAR 69' / 'SEA CLIFF CRES OPPOSITE 13' (other side)."""
        opposite = False
        m = re.match(r"^\s*(\d+)[A-Z]?\s+(.+?)\s*$", addr or "", re.I)
        if m:
            n, st = int(m.group(1)), norm_street(m.group(2))
        else:
            m = re.match(r"^\s*(.+?)\s+(NEAR|OPPOSITE|OPP|ACROSS FROM|ACROSS|IN FRONT OF|FRONT OF|AT|BESIDE|SIDE OF)\s+"
                         r"(\d+)\b", addr or "", re.I)
            if not m:
                return None
            n, st = int(m.group(3)), norm_street(m.group(1))
            opposite = m.group(2).upper().startswith(("OPP", "ACROSS"))
        for rid, lf, lt, rf, rt, L in self.by.get(st, []):
            for side, a, b in (("L", lf, lt), ("R", rf, rt)):
                if a == 0 and b == 0:
                    continue
                lo, hi = min(a, b), max(a, b)
                if lo <= n <= hi and (n - a) % 2 == 0:
                    f = 0.5 if a == b else (n - a) / (b - a)
                    return rid, ({"L": "R", "R": "L"}[side] if opposite else side), f * L
        return None


def main():
    roads = gpd.read_parquet(WORK / "roads.parquet")
    curbs = gpd.read_parquet(WORK / "curbs.parquet")
    rules = json.load(open(WORK / "rules.json"))
    pieces = defaultdict(list)
    for cid, side, a, b, r in zip(curbs.cid, curbs.side, curbs.a, curbs.b, curbs.r):
        pieces[(int(cid), side)].append((a, b, [rules[int(i)] for i in r.split(",")] if r else []))
    lines = ["# GTHA ticket check", "",
             f"Built {dt.datetime.now():%Y-%m-%d %H:%M} by `python -m pipeline.gtha.validate`. Tickets are placed by "
             "address on ORN house-number ranges (side from odd/even numbers). A ticket for parking where a sign "
             "prohibits it means the curb was not free then; **permissive error** = share of those tickets on curbs "
             "the map shows as Free or Paid at the ticket's date and time (Toronto: 4.1%). Overnight tickets "
             "(2-6 a.m. ban) should fall on curbs the map shows as No Parking.", ""]
    for city, src in SOURCES.items():
        print(city, "…", flush=True)
        tk = fetch(city)
        geo = Geocoder(roads, city)
        res = {"signed": Counter(), "overnight": Counter()}
        placed = Counter()
        for a in tk:
            desc = (a[src["desc"]] or "").strip()
            kind = "signed" if any(re.search(x, desc, re.I) for x in src["signed"]) else "overnight"
            t = when(city, a)
            g = geo(a[src["addr"]]) if t else None
            placed[kind, g is not None] += 1
            if not g:
                continue
            rid, side, m = g
            cand = pieces.get((rid, side))
            if not cand:
                res[kind]["(no curb: median, private or outside)"] += 1
                continue
            rr = min(cand, key=lambda p: 0 if p[0] <= m <= p[1] else min(abs(m - p[0]), abs(m - p[1])))[2]
            res[kind][state(rr, t)["code"]] += 1
        lines += [f"## {city.title()} ({src['period']})", ""]
        for kind, title in (("signed", "Signed-prohibition tickets"), ("overnight", "Overnight-ban tickets")):
            c = res[kind]
            n = sum(c.values())
            tot = placed[kind, True] + placed[kind, False]
            lines.append(f"**{title}:** {tot:,} tickets, {placed[kind, True]:,} placed by address "
                         f"({placed[kind, True] / max(1, tot):.0%}).")
            if n:
                if kind == "signed":
                    perm = sum(v for k, v in c.items() if k in OK_FREE)
                    lines.append(f"Permissive error: **{perm / n:.1%}** ({perm:,} of {n:,} shown as Free or Paid).")
                else:
                    np_ = c.get("NO_PARKING", 0) + c.get("NO_STOPPING", 0) + c.get("NO_STANDING", 0)
                    lines.append(f"Shown as No Parking / Stopping: **{np_ / n:.1%}**.")
                lines += ["", "| map state | tickets | share |", "|---|---:|---:|"]
                lines += [f"| {k} | {v:,} | {v / n:.1%} |" for k, v in c.most_common()]
            lines.append("")
        print(" ", {k: dict(v) for k, v in res.items()})
    lines += ["## Why the permissive error is high (diagnosis 2026-12-06, Mississauga prohibited-area tickets on Free curbs)",
              "",
              "| cause | share |", "|---|---:|",
              "| street has no rule in Schedules 3/4 (other signs, private or condo roads, offences not from the schedules) | 34% |",
              "| rule on the same street 50-300 m away (placement or address interpolation) | 24% |",
              "| the other side is prohibited at that time (address side vs ticket side) | 15% |",
              "| rule on the same street within 50 m (house-number interpolation is coarse) | 13% |",
              "| street only in schedule rows the locator could not place | 9% |",
              "| rule on the same street more than 300 m away | 4% |", "",
              "Unlike Toronto (exact address points), GTHA tickets are placed by interpolating ORN house-number ranges, "
              "so part of the error is in the check itself, but a large part is real: unplaced or misplaced schedule rows "
              "and prohibitions that are signed but not in the schedules. Treat GTHA 'Free' curbs with more caution than "
              "Toronto's.", ""]
    lines += ["Brampton's open ticket data ends in July 2018, so its check compares 2017-18 tickets with today's "
              "by-law schedules; streets re-signed since then count as errors either way.", ""]
    (ROOT / "docs" / "gtha_validation.md").write_text("\n".join(lines))
    print("\n".join(lines))


if __name__ == "__main__":
    main()
