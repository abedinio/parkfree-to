"""OpenStreetMap parking (amenity=parking) -> facility records.

Kept: lots the public can use or that serve customers/visitors. Dropped: access=private/no/permit/
residents/employees..., on-street parking (parking=street_side/lane/on_kerb: the curb layer covers it),
and very small unnamed lots whose access is unknown.

Tags read: name, operator, brand, parking (surface|underground|multi-storey|rooftop), access, fee,
charge, maxstay, opening_hours, capacity, capacity:disabled, maxheight, park_ride, building.
Data © OpenStreetMap contributors, ODbL 1.0.
"""
from __future__ import annotations

import re

from shapely.geometry import LineString, Point, Polygon, MultiPolygon
from shapely.ops import polygonize, unary_union

DROP_ACCESS = {"private", "no", "permit", "residents", "employees", "staff", "delivery", "emergency",
               "agricultural", "forestry", "military", "official", "students", "members"}
DROP_PARKING = {"street_side", "lane", "on_kerb", "half_on_kerb", "layby", "carports", "garage_boxes", "sheds"}
PUBLIC_ACCESS = {"yes", "permissive", "destination", "visitors", "public"}
DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]


# ------------------------------------------------------------------ geometry
def geometry(el: dict):
    if el["type"] == "node":
        return Point(el["lon"], el["lat"])
    if el["type"] == "way":
        pts = [(g["lon"], g["lat"]) for g in el.get("geometry") or [] if g]
        if len(pts) >= 4 and pts[0] == pts[-1]:
            return Polygon(pts)
        return LineString(pts) if len(pts) >= 2 else None
    lines = []
    for m in el.get("members", []):
        if m.get("role") in ("outer", "") and m.get("geometry"):
            pts = [(g["lon"], g["lat"]) for g in m["geometry"] if g]
            if len(pts) >= 2:
                lines.append(LineString(pts))
    polys = list(polygonize(unary_union(lines))) if lines else []
    if not polys:
        return None
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


# ------------------------------------------------------------------ tag parsing
def parse_maxstay(v: str | None):
    """'2 hours' -> 120, '20 minutes' -> 20, '1 day' -> 1440, '2' -> 120 (hours assumed). None if unreadable."""
    if not v:
        return None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(min|minutes?|h|hrs?|hours?|d|days?)?\s*", v.lower())
    if not m:
        return None
    n = float(m.group(1))
    u = (m.group(2) or "h")[0]
    return round(n * {"m": 1, "h": 60, "d": 1440}[u])


def parse_charge(v: str | None):
    """OSM 'charge' -> (unit minutes, cents) for simple forms: '1.75 CAD/30 minutes', '6 CAD/hour', '15 CAD/day'."""
    if not v:
        return None
    m = re.fullmatch(r"\s*\$?\s*(\d+(?:\.\d+)?)\s*(?:CAD|\$)?\s*(?:/|per|a)\s*(\d+)?\s*(min|minutes?|h|hr|hour|d|day)s?\s*", v, re.I)
    if not m:
        return None
    n = int(m.group(2) or 1)
    unit = {"m": 1, "h": 60, "d": 1440}[m.group(3)[0].lower()] * n
    return unit, round(float(m.group(1)) * 100)


def _days(spec: str):
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-")
            if a not in DAYS or b not in DAYS:
                return None
            i = DAYS.index(a)
            while True:
                out.add(i)
                if DAYS[i] == b:
                    break
                i = (i + 1) % 7
        elif part in DAYS:
            out.add(DAYS.index(part))
        elif part == "PH":
            out.add("PH")
        else:
            return None
    return out


def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def parse_opening_hours(v: str | None):
    """Subset of the OSM opening_hours syntax -> curb-rule-shaped {"w": when} or "24/7" or None (unreadable).

    Supports '24/7', 'Mo-Fr 07:00-19:00; Sa 08:00-12:00,13:00-17:00; Su off', 'PH off', times past
    midnight ('18:00-02:00'). Month/week/date selectors aren't supported (-> None, shown as text).
    """
    if not v or not v.strip():
        return None
    v = v.strip()
    if v in ("24/7", "Mo-Su 00:00-24:00", "Mo-Su,PH 00:00-24:00"):
        return "24/7"
    week = {d: None for d in range(7)}       # None = not mentioned yet
    ph = None
    for rule in [r.strip() for r in v.split(";") if r.strip()]:
        m = re.fullmatch(r"((?:(?:Mo|Tu|We|Th|Fr|Sa|Su|PH)(?:-(?:Mo|Tu|We|Th|Fr|Sa|Su))?,?\s*)+)\s*(off|closed|(?:\d{1,2}:\d{2}-\d{1,2}:\d{2},?\s*)+)?", rule)
        if not m:
            return None
        days = _days(m.group(1).replace(" ", "").rstrip(","))
        if days is None:
            return None
        spec = (m.group(2) or "00:00-24:00").strip()
        if spec in ("off", "closed"):
            iv = []
        else:
            iv = [(_hm(a), _hm(b)) for a, b in re.findall(r"(\d{1,2}:\d{2})-(\d{1,2}:\d{2})", spec)]
        for d in days:
            if d == "PH":
                ph = iv
            else:
                week[d] = iv
    if all(x is None for x in week.values()):
        return None
    win = []
    for d, iv in week.items():
        for a, b in iv or []:
            if b > a:
                win.append([1 << d, a, b])
            elif b < a:                                  # past midnight
                win.append([1 << d, a, 1440])
                win.append([1 << ((d + 1) % 7), 0, b])
    # merge identical windows across days
    merged: dict = {}
    for mask, a, b in win:
        merged[(a, b)] = merged.get((a, b), 0) | mask
    w = {"w": [[mask, a, b] for (a, b), mask in sorted(merged.items())] or [[0, 0, 0]]}
    if ph == []:
        w["xh"] = True
    elif ph is not None and week.get(6) == ph:
        w["hs"] = True
    return {"w": w}


# ------------------------------------------------------------------ classification
def form_of(t: dict) -> str:
    p = t.get("parking", "")
    if p == "underground" or t.get("layer", "").startswith("-"):
        return "underground"
    if p in ("multi-storey", "rooftop", "garage") or t.get("building") in ("parking", "garage"):
        return "multistorey"
    return "surface"


RETAIL = {"supermarket", "department_store", "wholesale", "doityourself", "hardware", "furniture", "electronics",
          "general", "garden_centre", "sports", "pet", "variety_store"}


def category(t: dict, near: dict | None, form: str) -> str:
    op = (t.get("operator", "") + " " + t.get("brand", "")).lower()
    if "toronto parking authority" in op or "green p" in op:
        return "municipal"
    if form == "underground":
        return "underground"
    if form == "multistorey":
        return "multistorey"
    kind = near.get("kind") if near else None
    if t.get("access") == "customers" or kind in RETAIL or kind == "mall":
        if kind == "mall":
            return "plaza"
        if kind in RETAIL:
            return "retail"
    if t.get("fee") == "yes" and any(k in op for k in ("impark", "indigo", "canada auto", "canada wide", "sp+", "precise", "municipal parking", "easypark", "honk")):
        return "private"
    if t.get("fee") == "yes":
        return "private"
    if t.get("access") == "customers":
        return "plaza" if kind is None else "other"
    return "surface"
