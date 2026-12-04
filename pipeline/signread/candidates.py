"""No-rule curb pieces -> nearby Mapillary photos -> sign outlines -> sign crops.

Usage: python -m pipeline.signread.candidates [--limit N]

1. Curb pieces in signread.areas whose only rules are point rules (hydrants, intersections) or the no-rule default.
2. Photos (observe image cache) taken within near_m of such a piece, nearest first, max_images_per_piece each.
3. Sign outlines per photo (/{image_id}/detections, sign classes only), cached in
   data/raw/mapillary/images/signdet/<id[:3]>/<id>.json.gz.
4. For photos with a sign outline at least min_sign_px tall: the 2048 px thumbnail is fetched, each sign is cropped
   (data/work/signread/crops/<image>_<k>.png, enlarged for text recognition) with a context crop (_ctx.jpg), and the
   full photo is deleted again. Crops stay local (data/ is gitignored).
Writes data/work/signread/candidates.json.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import gzip
import json
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import yaml
from PIL import Image
from shapely.geometry import Point

from ..observe import geom
from ..observe.compare import TO_M, WORK, area_subset, load_curbs
from ..observe.fetch import CFG as OCFG
from ..observe.fetch import DIR as IMG_DIR
from ..observe.fetch import images
from ..signs.mly import ROOT, MapillaryError, download, get

CFG = yaml.safe_load(open(ROOT / "config.yaml"))["signread"]
OUT = WORK / "signread"
CROPS = OUT / "crops"
POINT_KINDS = {"hydrant", "intersection", "railway", "cafeto"}


def gap_pieces(cur, rules) -> np.ndarray:
    """Boolean mask: curb pieces with no by-law rule (only point rules and/or the no-rule default)."""
    out = np.zeros(len(cur), dtype=bool)
    for i, r in enumerate(cur.r.values):
        ids = [int(x) for x in r.split(",")] if r else []
        out[i] = all(rules[k].get("k") in POINT_KINDS | {"no_rule"} for k in ids)
    return out


def sign_det_path(iid: str) -> Path:
    return IMG_DIR / "signdet" / iid[:3] / f"{iid}.json.gz"


def keep_sign(v: str) -> bool:
    return any(v.startswith(c) for c in CFG["sign_classes"])


def fetch_sign_dets(iid: str) -> list | None:
    p = sign_det_path(iid)
    if p.exists():
        with gzip.open(p, "rt") as f:
            return json.load(f)
    try:
        d = get(f"{iid}/detections", {"fields": "value,geometry"}).get("data", [])
    except MapillaryError:
        return None
    d = [{"v": x["value"], "g": x["geometry"]} for x in d if keep_sign(x.get("value", ""))]
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt") as f:
        json.dump(d, f)
    return d


def thumb_size(img) -> tuple[int, int]:
    w, h = img.get("width") or 2048, img.get("height") or 1024
    return 2048, round(2048 * h / w)


def sign_boxes(img, dets):
    """[(k, value, (x0, y0, x1, y1) normalised)] for sign outlines tall enough to read."""
    W, H = thumb_size(img)
    out = []
    for k, d in enumerate(dets):
        try:
            rings = geom.decode(d["g"])
        except Exception:  # noqa: BLE001 - malformed tile
            continue
        if not rings:
            continue
        b = geom.bbox(rings)
        if (b[3] - b[1]) * H >= CFG["min_sign_px"] and (b[2] - b[0]) * W >= CFG["min_sign_px"] * 0.4:
            out.append((k, d["v"], tuple(round(v, 5) for v in b)))
    return out


def crop_signs(img, boxes) -> list[dict]:
    """Fetch the 2048 px thumbnail, write the sign and context crops, delete the photo."""
    iid = img["id"]
    done = [CROPS / f"{iid}_{k}.png" for k, _, _ in boxes]
    if all(p.exists() for p in done):
        return [{"image_id": iid, "k": k, "value": v, "box": b} for k, v, b in boxes]
    tmp = OUT / "tmp" / f"{iid}.jpg"
    try:
        url = get(iid, {"fields": "thumb_2048_url"}).get("thumb_2048_url")
        if not url:
            return []
        download(url, tmp)
    except (MapillaryError, OSError):
        return []
    I = Image.open(tmp).convert("RGB")
    W, H = I.size
    pad, up = CFG["crop_pad"], CFG["ocr_upscale"]
    out = []
    for k, v, (x0, y0, x1, y1) in boxes:
        w, h = (x1 - x0) * W, (y1 - y0) * H
        c = I.crop((int(x0 * W - pad * w), int(y0 * H - pad * h), int(x1 * W + pad * w), int(y1 * H + pad * h)))
        c.resize((c.width * up, c.height * up), Image.LANCZOS).save(CROPS / f"{iid}_{k}.png")
        cx, cy, r = (x0 + x1) / 2 * W, (y0 + y1) / 2 * H, max(w, h) * 4 + 120
        I.crop((int(cx - r), int(cy - r * 0.7), int(cx + r), int(cy + r * 0.7))).save(CROPS / f"{iid}_{k}_ctx.jpg",
                                                                                     quality=85)
        out.append({"image_id": iid, "k": k, "value": v, "box": [x0, y0, x1, y1]})
    tmp.unlink(missing_ok=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, help="only the first N photos (testing)")
    a = ap.parse_args(argv)
    CROPS.mkdir(parents=True, exist_ok=True)
    cur, rules, edges = load_curbs()
    gap = gap_pieces(cur, rules)
    want: dict[str, dict] = {}
    pieces_near = defaultdict(list)
    for name in CFG["areas"]:
        box = OCFG["areas"][name]
        sel, _, _ = area_subset(cur, edges, box)
        sel = sel[gap[sel.index.values]]
        g = gpd.GeoSeries(sel.geometry.values, crs=4326).to_crs(2952)
        tree = g.sindex
        imgs = images(name)[name]
        for im in imgs:
            lon, lat = im["computed_geometry"]["coordinates"]
            p = Point(*TO_M.transform(lon, lat))
            for j in tree.query(p.buffer(CFG["near_m"])):
                pieces_near[int(sel.index.values[j])].append((g.iat[j].distance(p), im["id"]))
            want[im["id"]] = im
        print(f"{name}: {len(sel)} no-rule curb pieces, {len(imgs)} photos in the area", flush=True)
    chosen = set()
    for k, L in pieces_near.items():
        chosen.update(i for _, i in sorted(L)[:CFG["max_images_per_piece"]])
    todo = sorted(chosen)[: a.limit] if a.limit else sorted(chosen)
    print(f"{len(pieces_near)} no-rule pieces have photos; {len(todo)} photos to check", flush=True)

    def one(iid):
        im = want[iid]
        d = fetch_sign_dets(iid)
        if not d:
            return []
        b = sign_boxes(im, d)
        return crop_signs(im, b) if b else []
    found = []
    with cf.ThreadPoolExecutor(OCFG["workers"]) as ex:
        for n, r in enumerate(ex.map(one, todo), 1):
            found += r
            if n % 250 == 0:
                print(f"  {n}/{len(todo)} photos, {len(found)} readable sign crops", flush=True)
    meta = {i: {k: want[i].get(k) for k in ("id", "captured_at", "computed_geometry", "computed_compass_angle",
                                             "compass_angle", "is_pano", "camera_type", "camera_parameters", "width",
                                             "height", "sequence")} | {"creator": (want[i].get("creator") or {}).get("username", "")}
            for i in {f["image_id"] for f in found}}
    (OUT / "candidates.json").write_text(json.dumps({"crops": found, "images": meta,
                                                     "gap_pieces": sorted(pieces_near)}))
    print(f"{len(found)} sign crops from {len(meta)} photos -> {OUT / 'candidates.json'}")


if __name__ == "__main__":
    main()
