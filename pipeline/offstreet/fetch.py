"""Off-street step 0: download Green P (City open data) and OpenStreetMap parking.

data/raw/offstreet/green-p-parking.json   Toronto Parking Authority car parks (CKAN "green-p-parking")
data/raw/offstreet/osm_parking.json       amenity=parking + parking entrances inside the City of Toronto
data/raw/offstreet/osm_context.json       shops, malls, hospitals... used to classify customer lots
data/raw/offstreet/SOURCES.json           url, bytes, fetched_at, source as-of date

Overpass is a shared public service: one query at a time, exponential backoff, and
a list of mirrors. Usage: python -m pipeline.offstreet.fetch [greenp|osm]
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "offstreet"
CKAN = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action/package_show?id=green-p-parking"
UA = {"User-Agent": "ParkFreeTO-build/1.0 (open-data civic app; github.com/abedinio/parkfree-to)"}
OVERPASS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
AREA = 'area["name"="Toronto"]["boundary"="administrative"]["admin_level"="6"]->.t;'
Q_PARKING = f"""[out:json][timeout:300];{AREA}
(
  nwr["amenity"="parking"](area.t);
  node["amenity"="parking_entrance"](area.t);
);
out tags geom;"""
Q_CONTEXT = f"""[out:json][timeout:300];{AREA}
(
  nwr["shop"~"^(supermarket|mall|department_store|wholesale|doityourself|hardware|furniture|electronics|general|garden_centre|sports|pet|variety_store)$"](area.t);
  nwr["amenity"~"^(hospital|university|college|community_centre|place_of_worship|cinema|theatre)$"](area.t);
  nwr["leisure"~"^(sports_centre|stadium|park|ice_rink|swimming_pool)$"]["name"](area.t);
  nwr["railway"="station"](area.t);
);
out tags center;"""


def _manifest(name, url, nbytes, as_of):
    p = RAW / "SOURCES.json"
    m = json.loads(p.read_text()) if p.exists() else {}
    m[name] = {"url": url, "bytes": nbytes, "fetched": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "as_of": as_of}
    p.write_text(json.dumps(m, indent=1))


def greenp():
    meta = requests.get(CKAN, headers=UA, timeout=60).json()["result"]
    res = [r for r in meta["resources"] if r["format"].upper() == "JSON"]
    res.sort(key=lambda r: r["name"], reverse=True)          # newest year first: green-p-parking-2019 > -2015
    r = res[0]
    b = requests.get(r["url"], headers=UA, timeout=120).content
    json.loads(b)                                              # validate
    (RAW / "green-p-parking.json").write_bytes(b)
    as_of = (meta.get("last_refreshed") or "")[:10]
    _manifest("green-p-parking.json", r["url"], len(b), as_of)
    print(f"green-p-parking.json  {r['name']}  {len(b):,} bytes  (City as-of {as_of}, refresh: {meta.get('refresh_rate')})")


def overpass(query: str, out: str, tries: int = 6):
    wait = 20
    for attempt in range(tries):
        for url in OVERPASS:
            try:
                r = requests.post(url, data={"data": query}, headers=UA, timeout=360)
                if r.status_code == 200 and r.content[:1] == b"{":
                    d = r.json()
                    if d.get("elements"):
                        (RAW / out).write_bytes(r.content)
                        ts = d.get("osm3s", {}).get("timestamp_osm_base", "")
                        _manifest(out, url, len(r.content), ts[:10])
                        print(f"{out}  {len(d['elements']):,} elements from {url} (OSM as of {ts})")
                        return
                print(f"  {url}: HTTP {r.status_code}, retrying elsewhere")
            except (requests.RequestException, ValueError) as e:
                print(f"  {url}: {type(e).__name__}")
        print(f"  all mirrors busy; waiting {wait}s")
        time.sleep(wait)
        wait = min(wait * 2, 300)
    raise SystemExit(f"Overpass unavailable; {out} not refreshed")


def main(what):
    RAW.mkdir(parents=True, exist_ok=True)
    if "greenp" in what:
        greenp()
    if "osm" in what:
        overpass(Q_PARKING, "osm_parking.json")
        overpass(Q_CONTEXT, "osm_context.json")


if __name__ == "__main__":
    main(sys.argv[1:] or ["greenp", "osm"])
