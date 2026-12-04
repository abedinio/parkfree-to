"""Export the compiled curb rules as CurbLR (https://github.com/curblr/curblr-spec).

One feature per curb piece that carries at least one by-law rule. Linear referencing uses
the Toronto Centreline id (location.derivedFrom = "toronto-centreline-v2") rather than
SharedStreets references. Output: web/data/export/toronto-curblr.json.gz
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
from pathlib import Path

import geopandas as gpd

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "data" / "work"
OUT = ROOT / "web" / "data" / "export"
DAYS = ["mo", "tu", "we", "th", "fr", "sa", "su"]
PRIORITY = {"NO_STOPPING": "no stopping", "NO_STANDING": "no standing", "NO_PARKING": "no parking",
            "UNUSABLE": "no parking", "RESERVED": "restricted parking", "PAID": "paid parking",
            "PERMIT": "permit parking", "PERMIT_POSSIBLE": "permit parking", "FREE_LIMIT": "time-limited parking"}


def hhmm(m: int) -> str:
    return "24:00" if m >= 1440 else f"{m // 60:02d}:{m % 60:02d}"


def time_spans(w: dict) -> list[dict]:
    spans = []
    eff = []
    if w.get("md"):
        a, b = w["md"]
        eff.append({"from": f"{a // 100:02d}-{a % 100:02d}", "to": f"{b // 100:02d}-{b % 100:02d}"})
    if w.get("dr"):
        eff.append({"from": w["dr"][0], "to": w["dr"][1]})
    for days, st, en in w.get("w", [[127, 0, 1440]]):
        span = {}
        if days != 127:
            span["daysOfWeek"] = {"days": [DAYS[i] for i in range(7) if days >> i & 1]}
        if not (st == 0 and en == 1440):
            span["timesOfDay"] = [{"from": hhmm(st), "to": hhmm(en)}]
        if eff:
            span["effectiveDates"] = eff
        if w.get("dom"):
            span["daysOfMonth"] = {"days": list(range(w["dom"][0], min(w["dom"][1], 31) + 1))}
        if w.get("m"):
            span["designatedPeriod"] = {"name": "months:" + ",".join(str(i + 1) for i in range(12) if w["m"] >> i & 1),
                                        "apply": "only during"}
        if w.get("xh"):
            span["designatedPeriod"] = {"name": "public holidays", "apply": "except during"}
        if span:
            spans.append(span)
    return spans


def regulation(r: dict) -> dict | None:
    c = r["c"]
    if c in ("UNKNOWN", "NOT_CITY") or r.get("k") == "no_rule":   # no regulation known: not exported
        return None
    act = {"NO_STOPPING": "no stopping", "NO_STANDING": "no standing", "NO_PARKING": "no parking",
           "UNUSABLE": "no parking"}.get(c, "parking")
    if c == "RESERVED" and r.get("k") in ("commercial_loading", "passenger_loading", "bus_loading", "school_bus"):
        act = "loading"
    rule = {"activity": act, "priorityCategory": PRIORITY.get(c, c.lower())}
    if r.get("mx"):
        rule["maxStay"] = int(r["mx"])
    if c == "PAID":
        rule["payment"] = True
    reg = {"rule": rule}
    ts = time_spans(r.get("w") or {})
    if ts:
        reg["timeSpans"] = ts
    if c in ("PERMIT", "PERMIT_POSSIBLE"):
        reg["userClasses"] = [{"classes": ["permit"], "subclasses": [r.get("area", "")]}]
    elif c == "RESERVED":
        reg["userClasses"] = [{"classes": [r.get("k", "reserved")]}]
    if c == "PAID" and r.get("fee"):
        reg["payment"] = {"rates": [{"fees": [r["fee"] / 100], "durations": [60]}], "methods": ["meter", "mobile"]}
    reg["source"] = {"label": r.get("src"), "text": r.get("t"), "bylaw": r.get("bl"), "confidence": r.get("cf")}
    return reg


def main() -> None:
    g = gpd.read_parquet(WORK / "curbs.parquet")
    rules = json.load(open(WORK / "rules.json"))
    feats = []
    for row in g.itertuples():
        if not row.r:
            continue
        regs = [x for x in (regulation(rules[int(i)]) for i in row.r.split(",")) if x]
        if not regs:
            continue
        feats.append({
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": [[round(x, 6), round(y, 6)] for x, y in row.geometry.coords]},
            "properties": {
                "location": {"derivedFrom": "toronto-centreline-v2", "objectId": f"{row.cid}-{row.side}-{row.a}",
                             "centrelineId": int(row.cid), "sideOfStreet": "left" if row.side == "L" else "right",
                             "compassSide": row.compass, "shstLocationStart": row.a, "shstLocationEnd": row.b,
                             "streetName": row.street},
                "regulations": regs,
            },
        })
    doc = {"type": "FeatureCollection",
           "manifest": {"createdDate": dt.datetime.now().isoformat(timespec="seconds"), "curblrVersion": "1.1.0",
                        "priorityHierarchy": ["no stopping", "no standing", "no parking", "restricted parking",
                                              "paid parking", "permit parking", "time-limited parking"],
                        "timeZone": "America/Toronto", "currency": "CAD", "authority": {
                            "name": "Compiled by ParkFreeTO from City of Toronto open data (not an official City product)",
                            "url": "https://open.toronto.ca/"}},
           "features": feats}
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / "toronto-curblr.json.gz", "wt") as f:
        json.dump(doc, f, separators=(",", ":"))
    print(len(feats), "CurbLR features")


if __name__ == "__main__":
    main()
