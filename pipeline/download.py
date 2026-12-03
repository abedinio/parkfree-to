"""Step 0: download every source sequentially, with retries and backoff.

Writes data/raw/<name> and data/raw/MANIFEST.csv (url, bytes, sha256, fetched_at,
last_refreshed). If a hard-coded resource URL fails, the current resource is
looked up via CKAN package_show.

Usage: python -m pipeline.download [name ...]
"""
from __future__ import annotations

import csv
import hashlib
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
CKAN = "https://ckan0.cf.opendata.inter.prod-toronto.ca/api/3/action/"
BASE = "https://ckan0.cf.opendata.inter.prod-toronto.ca/dataset/"

# name -> (url, ckan slug, resource-name hint for fallback lookup)
SOURCES = {
    "permit_areas.geojson": (
        BASE + "74382239-6e6b-4683-b2e7-b0ce86263b2b/resource/348edd8f-40e2-45f0-a4d0-f0c2762cbf50/download/on-street-permit-parking-area-map-data-4326.geojson",
        "on-street-permit-parking-area-maps", "4326.geojson"),
    "former_municipalities.geojson": (
        BASE + "833937f6-e190-49a2-9835-80137cf88c41/resource/4eadc3a3-bafa-44cf-a43f-f99a7fa98eb4/download/former-municipality-boundaries-data-4326.geojson",
        "former-municipality-boundaries", "4326.geojson"),
    "intersections.geojson": (
        BASE + "2c83f641-7808-49ba-b80f-7011851d4e27/resource/8e825e33-d7e1-4e59-b247-5868bf7d66a9/download/centreline-intersection-4326.geojson",
        "intersection-file-city-of-toronto", "4326.geojson"),
    "centreline.geojson": (
        BASE + "1d079757-377b-4564-82df-eb5638583bfb/resource/7bc94ccf-7bcf-4a7d-88b1-bdfc8ec5aaf1/download/centreline-version-2-4326.geojson",
        "toronto-centreline-tcl", "version-2-4326.geojson"),
    "hydrants.geojson": (
        BASE + "27541197-21d8-4577-94ea-a391c44f68a6/resource/e5a2b699-7e77-4531-8dcc-3f6fed6767b0/download/water-hydrant-4326.geojson",
        "water-hydrants", "4326.geojson"),
    "cafeto.geojson": (
        BASE + "3b605a2e-f3bf-4b2b-b972-c0829b2788f5/resource/aa839e97-df7f-4c65-8aba-d336bb3c8f06/download/cafe-to-locations-4326.geojson",
        "cafeto-curb-lane-parklet-cafe-locations", "4326.geojson"),
    "address_points.csv": (
        BASE + "abedd8bc-e3dd-4d45-8e69-79165a76e4fa/resource/64d4e54b-738f-4cd9-a9e7-8050fac8a52f/download/address-points-4326.csv",
        "address-points-municipal-toronto-one-address-repository", "4326.csv"),
    "bylaw950.json": (
        BASE + "72040958-e532-46f7-9228-8d07b4677a2b/resource/fb743d85-6915-4f4d-8885-9b342d1b2aee/download/files.json",
        "traffic-and-parking-by-law-schedules", ".json"),
    "parking_tickets_2025.zip": (
        BASE + "8c233bc2-1879-44ff-a0e4-9b69a9032c54/resource/0c4aa89c-ec26-45f7-86a1-eee89e9e3fb1/download/parking-tickets-2025.zip",
        "parking-tickets", "2025"),
    "parking_tickets_2024.zip": (
        BASE + "8c233bc2-1879-44ff-a0e4-9b69a9032c54/resource/3263cbd6-39f8-46c9-8ca6-bd8ffc730157/download/parking-tickets-2024.zip",
        "parking-tickets", "2024"),
    "parking_tickets_2023.zip": (
        BASE + "8c233bc2-1879-44ff-a0e4-9b69a9032c54/resource/95b34a0c-3403-4075-aa37-e9a91c4d4f29/download/parking-tickets-2023.zip",
        "parking-tickets", "2023"),
    "ch910.pdf": ("https://www.toronto.ca/legdocs/municode/1184_910.pdf", None, None),
    "ch925.pdf": ("https://www.toronto.ca/legdocs/municode/1184_925.pdf", None, None),
    "ch950.pdf": ("https://www.toronto.ca/legdocs/municode/1184_950.pdf", None, None),
}

HEADERS = {"User-Agent": "parkfree-to-pipeline/0.1 (open data research)"}


def get(url: str, dest: Path, tries: int = 6) -> None:
    for i in range(tries):
        try:
            with requests.get(url, stream=True, timeout=120, headers=HEADERS) as r:
                r.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".part")
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                tmp.rename(dest)
                return
        except Exception as e:  # noqa: BLE001
            wait = 2 ** i * 3
            print(f"  ! {url[:90]}… {e}; retry in {wait}s", flush=True)
            time.sleep(wait)
    raise RuntimeError(f"failed: {url}")


def ckan_lookup(slug: str, hint: str) -> tuple[str | None, str | None]:
    r = requests.get(CKAN + "package_show", params={"id": slug}, timeout=60, headers=HEADERS)
    r.raise_for_status()
    pkg = r.json()["result"]
    for res in pkg["resources"]:
        if hint in (res.get("url") or "") or hint in (res.get("name") or ""):
            return res["url"], pkg.get("last_refreshed") or res.get("last_modified")
    return None, pkg.get("last_refreshed")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(names: list[str]) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    manifest = RAW / "MANIFEST.csv"
    rows = {}
    if manifest.exists():
        rows = {r["name"]: r for r in csv.DictReader(open(manifest))}
    for name in names or SOURCES:
        url, slug, hint = SOURCES[name]
        dest = RAW / name
        refreshed = ""
        if slug:
            try:
                u2, refreshed = ckan_lookup(slug, hint)
                refreshed = refreshed or ""
            except Exception as e:  # noqa: BLE001
                print(f"  ckan lookup failed for {slug}: {e}")
                u2 = None
        if dest.exists() and dest.stat().st_size > 0:
            print(f"= {name} cached ({dest.stat().st_size/1e6:.1f} MB)", flush=True)
        else:
            print(f"↓ {name}", flush=True)
            try:
                get(url, dest)
            except RuntimeError:
                if slug and u2 and u2 != url:
                    print(f"  falling back to current CKAN resource {u2}")
                    url = u2
                    get(url, dest)
                else:
                    raise
            time.sleep(2)  # be polite: the portal throttles bursts
        rows[name] = dict(name=name, url=url, bytes=dest.stat().st_size, sha256=sha256(dest),
                          fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                          last_refreshed=refreshed)
        with open(manifest, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["name", "url", "bytes", "sha256", "fetched_at", "last_refreshed"])
            w.writeheader()
            w.writerows(rows.values())


if __name__ == "__main__":
    main(sys.argv[1:])
