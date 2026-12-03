"""Step 8: live overlays, run every 15 min by .github/workflows/live.yml.

Writes web/live/closures.json, events.json, utilitycuts.json:
  {"updated": iso, "items": [{"title", "desc", "pt": [lon, lat], "line": [[lon, lat], ...], "full": bool, "start", "end"}]}

Only full road closures (type ROAD_CLOSED) mark curbs as "No parking (temporary)" in the
app; lane closures, events and utility cuts are shown as warnings. Utility cut locations
are approximate (dataset note), placed at the centreline segment midpoint (GEO_ID).
Standard library only, so the GitHub Action needs no dependencies.
"""
from __future__ import annotations

import ast
import csv
import re
import ssl
import io
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "web" / "live"
SEARCH = ROOT / "web" / "data" / "search"   # address index published with the site
try:
    import certifi
    CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    CTX = ssl.create_default_context()
RR = "https://secure.toronto.ca/opendata/cart/road_restrictions/v3?format=json"
EV = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/9201059e-43ed-4369-885e-0b867652feac/"
      "resource/8900fdb2-7f6c-4f50-8581-b463311ff05d/download/file.json")
UC = ("https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/43cbc364-b673-49ca-b98b-8b99c5d5f6eb/"
      "resource/0178185e-6549-44da-9e1e-db67a2ae0709/download/utility-cut-permits-data.csv")
TOR = timezone(timedelta(hours=-5))  # display only; comparisons use UTC epoch


def get(url: str, tries: int = 4) -> bytes:
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "parkfree-to-live/0.1"})
            with urllib.request.urlopen(req, timeout=90, context=CTX) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            print("retry", url[:60], e, file=sys.stderr)
            time.sleep(3 * 2 ** i)
    raise RuntimeError(url)


_shards: dict = {}
ABBR = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "crescent": "cres",
        "court": "crt", "place": "pl", "west": "w", "east": "e", "north": "n", "south": "s"}


def geocode(text: str):
    """'1007 Brimley Rd, Scarborough, ON' or '154 ROBINA AVE (Between ...)' -> [lon, lat] via web/data/search."""
    t = re.sub(r"\(.*", "", text or "").split(",")[0].lower()
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    m = re.match(r"\s*(\d+)[a-z]?(?:-\d+)?\s+(.+)", t)
    if not m:
        return None
    num, street = m.group(1), " ".join(ABBR.get(w, w) for w in m.group(2).split())
    ch = street[:1]
    if ch not in _shards:
        f = SEARCH / f"{ch}.json"
        _shards[ch] = json.loads(f.read_text()) if f.exists() else {}
    nums = _shards[ch].get(street)
    if not nums:
        return None
    if num in nums:
        return nums[num]
    # nearest house number on the same street
    try:
        k = min(nums, key=lambda x: abs(int(re.sub(r"\D", "", x) or 0) - int(num)))
        return nums[k]
    except ValueError:
        return None


def parse_closures(data: dict, now: datetime) -> list[dict]:
    out = []
    horizon = now + timedelta(hours=24)
    for c in data.get("Closure", []):
        try:
            st = datetime.fromtimestamp(int(c["startTime"]) / 1000, timezone.utc)
            en = datetime.fromtimestamp(int(c["endTime"]) / 1000, timezone.utc) if c.get("endTime") else horizon
        except (TypeError, ValueError):
            continue
        if c.get("expired") == 1 or st > horizon or en < now:
            continue
        line = None
        if c.get("geoPolyline"):
            try:
                line = json.loads("[" + c["geoPolyline"] + "]")
            except json.JSONDecodeError:
                line = None
        pt = None
        try:
            pt = [round(float(c["longitude"]), 6), round(float(c["latitude"]), 6)]
        except (TypeError, ValueError, KeyError):
            pass
        out.append({
            "title": c.get("name") or c.get("road"), "desc": (c.get("description") or "")[:300],
            "type": c.get("type"), "full": c.get("type") == "ROAD_CLOSED",
            "line": line if line and len(line) > 1 else None, "pt": pt,
            "start": st.isoformat(), "end": en.isoformat(),
        })
    return out


def parse_events(items: list, now: datetime) -> list[dict]:
    out = []
    seen = set()
    today = now.astimezone(TOR).date()
    for e in items:
        try:
            sd = datetime.fromisoformat(e["event_startdate"]).date()
            ed = datetime.fromisoformat(e.get("event_enddate") or e["event_startdate"]).date()
        except (KeyError, TypeError, ValueError):
            continue
        if not (sd <= today + timedelta(days=1) and ed >= today):
            continue
        if (ed - sd).days > 2:  # long-running exhibitions etc. don't affect street parking
            continue
        if e.get("event_name") in seen:
            continue
        seen.add(e.get("event_name"))
        locs = e.get("event_locations") or []
        if isinstance(locs, str):
            try:
                locs = ast.literal_eval(locs)
            except (ValueError, SyntaxError):
                locs = []
        for loc in locs:
            try:
                pt = [round(float(loc["geo_long"]), 6), round(float(loc["geo_lat"]), 6)]
            except (KeyError, TypeError, ValueError):
                pt = geocode(loc.get("location_address", ""))
            if not pt:
                continue
            out.append({"title": e.get("event_name"), "desc": loc.get("location_address", ""), "pt": pt,
                        "start": e.get("event_startdate"), "end": e.get("event_enddate")})
            break
    return out


def parse_cuts(text: str, now: datetime) -> list[dict]:
    out = []
    today = now.astimezone(TOR).date().isoformat()
    for r in csv.DictReader(io.StringIO(text)):
        a = (r.get("PROPOSED_FROM_DATE") or "")[:10]
        b = (r.get("PROPOSED_TO_DATE") or "")[:10]
        if not a or not (a <= today <= (b or a)):
            continue
        pt = geocode(r.get("DISPLAY_DESC", ""))
        if not pt:
            continue
        out.append({"title": r.get("DISPLAY_DESC") or "Utility work", "desc": f"{r.get('INSTALLATION_TYPE_DESC', '')} · permit {r.get('PERMIT_NUMBER', '')} · {a} to {b} (approximate location)",
                    "pt": pt, "start": a, "end": b})
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    stamp = now.astimezone(TOR).strftime("%Y-%m-%d %H:%M")
    jobs = [
        ("closures.json", lambda: parse_closures(json.loads(get(RR)), now)),
        ("events.json", lambda: parse_events(json.loads(get(EV)).get("value", []), now)),
        ("utilitycuts.json", lambda: parse_cuts(get(UC).decode("utf-8", "replace"), now)),
    ]
    for name, fn in jobs:
        try:
            items = fn()
            (OUT / name).write_text(json.dumps({"updated": stamp, "items": items}, separators=(",", ":")))
            print(name, len(items))
        except Exception as e:  # noqa: BLE001  keep the previous file if a feed is down
            print("FAILED", name, e, file=sys.stderr)


if __name__ == "__main__":
    main()
