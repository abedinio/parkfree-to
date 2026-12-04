"""Mapillary images and their detections for the observe areas.

Usage: python -m pipeline.observe.fetch [--area NAME] [--refresh]

1. Image search per area in chunk_deg boxes (split when a page is full), captured since observe.min_year:
   data/raw/mapillary/images/search/<box>.json
2. Detections per image (/{image_id}/detections, value + geometry), keeping only observe.keep_classes:
   data/raw/mapillary/images/det/<id[:3]>/<id>.json.gz
Both are cached and reused (resumable, incremental); requests run in observe.workers threads with the client's
back-off. No image files are downloaded here. The token is only ever sent in a header.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import gzip
import json
from pathlib import Path

import yaml

from ..signs.fetch import boxes, manifest
from ..signs.mly import ROOT, MapillaryError, get

DIR = ROOT / "data" / "raw" / "mapillary" / "images"
CFG = yaml.safe_load(open(ROOT / "config.yaml"))["observe"]
FIELDS = ("id,captured_at,computed_geometry,computed_compass_angle,compass_angle,is_pano,camera_type,"
          "camera_parameters,sequence,creator,width,height,quality_score")
LIMIT = 2000


def since_ms() -> int:
    return int(dt.datetime(CFG["min_year"], 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)


def search_box(b, refresh=False, depth=0) -> list[dict]:
    p = DIR / "search" / ("_".join(f"{v:.6f}" for v in b) + f"_{CFG['min_year']}.json")
    if p.exists() and not refresh:
        data = json.loads(p.read_text())
    else:
        start = dt.datetime(CFG["min_year"], 1, 1).strftime("%Y-%m-%dT00:00:00Z")
        data = get("images", {"fields": FIELDS, "bbox": ",".join(f"{v:.6f}" for v in b), "limit": LIMIT,
                              "start_captured_at": start})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
    imgs = data.get("data", [])
    if len(imgs) >= LIMIT and depth < 6:
        x0, y0, x1, y1 = b
        xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
        imgs = []
        for q in ((x0, y0, xm, ym), (xm, y0, x1, ym), (x0, ym, xm, y1), (xm, ym, x1, y1)):
            imgs += search_box(q, refresh, depth + 1)
    return imgs


def det_path(iid: str) -> Path:
    return DIR / "det" / iid[:3] / f"{iid}.json.gz"


def keep(value: str) -> bool:
    return any(value.startswith(k) for k in CFG["keep_classes"])


def fetch_dets(iid: str, refresh=False) -> str:
    p = det_path(iid)
    if p.exists() and not refresh:
        return "cached"
    try:
        d = get(f"{iid}/detections", {"fields": "id,value,geometry"}).get("data", [])
    except MapillaryError as e:
        return f"error: {str(e)[:80]}"
    d = [{"v": x["value"], "g": x["geometry"]} for x in d if keep(x.get("value", ""))]
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt") as f:
        json.dump(d, f)
    return "fetched"


def load_dets(iid: str) -> list[dict] | None:
    p = det_path(iid)
    if not p.exists():
        return None
    with gzip.open(p, "rt") as f:
        return json.load(f)


def images(area: str | None = None) -> dict[str, list[dict]]:
    """Cached image metadata per area (after the quality filter)."""
    out = {}
    for name, box in CFG["areas"].items():
        if area and name != area:
            continue
        seen = {}
        for b in boxes(box, CFG["chunk_deg"]):
            for im in search_box(b):
                q = im.get("quality_score")
                if q is not None and q < CFG["min_quality"]:
                    continue
                if im.get("captured_at", 0) < since_ms() or not im.get("computed_geometry"):
                    continue
                seen[im["id"]] = im
        out[name] = list(seen.values())
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--area")
    ap.add_argument("--refresh", action="store_true")
    a = ap.parse_args(argv)
    per_area = images(a.area)
    allimgs = {im["id"]: im for L in per_area.values() for im in L}
    for name, L in per_area.items():
        print(f"{name}: {len(L)} images since {CFG['min_year']} (quality >= {CFG['min_quality']})", flush=True)
    todo = list(allimgs)
    done = {"cached": 0, "fetched": 0, "error": 0}
    with cf.ThreadPoolExecutor(CFG["workers"]) as ex:
        for i, r in enumerate(ex.map(lambda x: fetch_dets(x, a.refresh), todo), 1):
            done["error" if r.startswith("error") else r] += 1
            if i % 500 == 0:
                print(f"  detections {i}/{len(todo)} {done}", flush=True)
    print("detections:", done)
    idx = DIR / "index.json"
    idx.write_text(json.dumps({"fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
                               "areas": {k: [im["id"] for im in v] for k, v in per_area.items()},
                               "images": list(allimgs.values())}))
    manifest(idx, "https://graph.mapillary.com/images + /{image_id}/detections (config observe.areas)")


if __name__ == "__main__":
    main()
