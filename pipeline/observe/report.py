"""Curb observation report, review CSV, local review-page data and the hidden debug layer.

Usage: python -m pipeline.observe.report [--images]   (after pipeline.observe.compare)

Writes
  docs/observe_report.md          method, counts per flag and area, control false-alarm rate, top 50
  docs/observe_review.csv         one row per flagged curb piece, with an empty `decision` column
  data/work/observe/review.json   data for the local review page (tools/observe_review/, never deployed)
  web/data/observe.json           flagged pieces for the hidden ?debug=observe layer (links only, no images)
With --images: 1024 px thumbnails of the images the review page shows (flagged pieces and the labelling sample)
into data/work/mapillary_img/ (gitignored, local only). Images are linked, never copied into the repo or site.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import json
import random
from collections import Counter, defaultdict

import geopandas as gpd
import pandas as pd

from ..signs.mly import MapillaryError, download, get
from .compare import OUT, WORK
from .fetch import CFG, ROOT

IMG_DIR = ROOT / "data" / "work" / "mapillary_img"
FLAGS = ["FREE_BUT_NEVER_PARKED", "PROHIBITED_BUT_OFTEN_PARKED", "PAID_NO_METER", "BIKE_OR_BUS_LANE", "NO_RULE_FALLBACK"]
ACTION = {
    "FREE_BUT_NEVER_PARKED": "Check the signs in the photos: if stopping or parking is not allowed, add a NO_STOPPING / "
                             "NO_PARKING override (or fix the by-law placement).",
    "PROHIBITED_BUT_OFTEN_PARKED": "Check the by-law rule's side, extent and hours against the signs; fix the "
                                   "placement or the time window if wrong.",
    "PAID_NO_METER": "Check for a pay machine or Green P sign; if none, the paid rule may be retired or misplaced.",
    "BIKE_OR_BUS_LANE": "Check whether a bike or bus lane takes the curb; if so, override to NO_STOPPING.",
    "NO_RULE_FALLBACK": "No by-law rule here: read the signs in the photos and add an override with the real rule.",
}
LINK = "https://www.mapillary.com/app/?pKey={}"


def agreement(r, flag) -> float:
    """How strongly the photos agree with the flag, 0..1."""
    if flag == "FREE_BUT_NEVER_PARKED":
        return 1 - r.parked_share
    if flag == "PROHIBITED_BUT_OFTEN_PARKED":
        return r.parked_share
    if flag == "BIKE_OR_BUS_LANE":
        return min(1.0, r.bike_photos / max(r.photos, 1) * 2)
    return 1.0


def cross_streets(cur, edges):
    """(cid) -> (from street, to street): the other street names at each end of the centreline edge."""
    names = defaultdict(set)
    for n1, n2, nm in zip(edges.FROM_INTERSECTION_ID, edges.TO_INTERSECTION_ID, edges.LINEAR_NAME_FULL):
        names[int(n1)].add(nm)
        names[int(n2)].add(nm)
    out = {}
    for cid in set(cur.cid):
        if cid not in edges.index:
            continue
        e = edges.loc[cid]
        own = e.LINEAR_NAME_FULL
        f = sorted(n for n in names[int(e.FROM_INTERSECTION_ID)] if n != own)
        t = sorted(n for n in names[int(e.TO_INTERSECTION_ID)] if n != own)
        out[cid] = (" / ".join(f[:2]), " / ".join(t[:2]))
    return out


def evidence(r) -> str:
    hrs = r.hours.split(",") if r.hours else []
    bits = [f"{r.photos} photos on {r.days} days ({r.sequences} drives), hours {hrs[0]}-{hrs[-1]}" if hrs else
            f"{r.photos} photos", f"parked car in {r.parked_share:.0%} of photos on {r.parked_days} days",
            f"lane use {r.lane_use}"]
    if r.delivery_share:
        bits.append(f"truck/van in {r.delivery_share:.0%}")
    if r.bike_photos:
        bits.append(f"bike-lane markings in {r.bike_photos} photos")
    if r.works_photos:
        bits.append(f"construction in {r.works_photos} photos")
    if r.tickets_all:
        bits.append(f"{int(r.tickets_all)} tickets 2023-25 ({int(r.tickets_prohibition)} signed prohibition)")
    if r.hotspot:
        bits.append("ticket hotspot")
    bits.append("meter/parking sign within 50 m" if r.paid_evidence_50m else "no meter/parking sign within 50 m")
    return "; ".join(bits)


def build(P, cur, edges):
    X = cross_streets(cur, edges)
    mids = cur.geometry.values[P.piece.values]
    P = P.assign(lat=[round(g.interpolate(0.5, normalized=True).y, 6) for g in mids],
                 lon=[round(g.interpolate(0.5, normalized=True).x, 6) for g in mids])
    rows = []
    for r in P.itertuples():
        fl = [f for f in r.flags.split(",") if f]
        if not fl:
            continue
        top = min(fl, key=FLAGS.index)
        ag = max(agreement(r, f) for f in fl)
        imgs = json.loads(r.images)
        rows.append({
            "flag": top, "all_flags": ",".join(fl), "area": r.area, "control": bool(r.control),
            "cid": r.cid, "side": r.side, "street": r.street, "cross_from": X.get(r.cid, ("", ""))[0],
            "cross_to": X.get(r.cid, ("", ""))[1], "lat": r.lat, "lon": r.lon, "piece": r.piece,
            "app_state_at_capture": ", ".join(f"{k} x{v}" for k, v in json.loads(r.states).items()),
            "evidence": evidence(r),
            **{f"image_{i + 1}": (LINK.format(imgs[i][0]) if i < len(imgs) else "") for i in range(3)},
            "capture_dates": "; ".join(t for _, t in imgs),
            "suggested_action": ACTION[top], "creators": r.creators,
            "score": round(r.photos * r.days * ag, 2), "hotspot": bool(r.hotspot), "decision": "",
        })
    R = pd.DataFrame(rows)
    if R.empty:
        return P, R
    R = R.sort_values(["score", "hotspot"], ascending=False).reset_index(drop=True)
    R.insert(0, "rank", range(1, len(R) + 1))
    return P, R


def control_rates(P):
    """Per flag: share of eligible curb pieces flagged, in the pilot areas and in the control area."""
    out = []
    elig = P[P.photos >= CFG["min_photos"]]
    for f in FLAGS:
        for ctl in (False, True):
            g = elig[elig.control == ctl]
            n = int(g["flags"].str.contains(f).sum())
            out.append({"flag": f, "control": ctl, "flagged": n, "eligible": len(g),
                        "rate": n / len(g) if len(g) else 0.0})
    return pd.DataFrame(out)


def md_table(df) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in df.itertuples(index=False):
        lines.append("| " + " | ".join(str(v) for v in r) + " |")
    return "\n".join(lines)


def write_md(P, V, R, rates, img_count):
    areas = list(CFG["areas"])
    counts = pd.DataFrame([{"area": a, "control": a in CFG["control_areas"], "images": img_count.get(a, 0),
                            "curb pieces seen": int((P.area == a).sum()),
                            f"with >= {CFG['min_photos']} photos": int(((P.area == a) & (P.photos >= CFG['min_photos'])).sum()),
                            "vehicles snapped": int((V.area == a).sum()) if len(V) else 0,
                            "parked (score >= %.1f)" % CFG["parked_min_score"]:
                                int(((V.area == a) & (V.score >= CFG["parked_min_score"])).sum()) if len(V) else 0,
                            **{f: int(((P.area == a) & P["flags"].str.contains(f)).sum()) for f in FLAGS}}
                           for a in areas])
    rt = rates.pivot(index="flag", columns="control", values="rate").reindex(FLAGS)
    rn = rates.pivot(index="flag", columns="control", values="flagged").reindex(FLAGS)
    re_ = rates.pivot(index="flag", columns="control", values="eligible").reindex(FLAGS)
    rate_tbl = pd.DataFrame({"flag": FLAGS,
                             "pilot areas": [f"{rn.loc[f, False]}/{re_.loc[f, False]} ({rt.loc[f, False]:.1%})" for f in FLAGS],
                             "control (Little Italy)": [f"{rn.loc[f, True]}/{re_.loc[f, True]} ({rt.loc[f, True]:.1%})" for f in FLAGS]})
    top = R.head(50)[["rank", "flag", "area", "street", "side", "cross_from", "cross_to", "score", "image_1"]] if len(R) else R
    C = CFG
    txt = f"""# Curb observation check (pilot)

Generated {dt.date.today()} by `make observe`. Nothing here changes the map: every row is a suggestion for a person
to review in `docs/observe_review.csv` or the local review page (`tools/observe_review/`, never deployed). Accepted
rows go to `curated/curb_overrides.csv`.

Street-level photos: [Mapillary](https://www.mapillary.com), CC BY-SA 4.0, by the contributors named in the review
CSV (`creators`). Images are linked, not copied.

## Method

1. **Photos.** Mapillary images captured since {C['min_year']} in each area, quality score >= {C['min_quality']}
   (Mapillary's own blur/darkness score), at most {C['cap_per_side_month']} images per curb side per month,
   spread across drives. All captures in the pilot are daytime.
2. **What is in each photo.** Mapillary's own detections (segmentation outlines) only: vehicles, curb, sidewalk,
   parking surface, bike-lane markings, construction. No local detector was run. No plates, faces or vehicle
   identities are read or stored; vehicles are matched between consecutive frames of one drive in memory only.
3. **Where.** Each vehicle's box gives a bearing and a ground distance (camera height {C['camera_height_m']} m, calibrated
   on City fire hydrants; perspective cameras x{C['perspective_distance_scale']}). The ground point snaps to the nearest
   curb piece within {C['max_lateral_m']} m and to its side of the street.
4. **Parked score (0-1).** Weighted reasons: curb/sidewalk pixels beside the wheels ({C['parked_weights']['beside_curb']}),
   seen side-on ({C['parked_weights']['side_on']}), still in the same place {C['static_min_camera_move_m']}+ m of camera
   travel later ({C['parked_weights']['static']}), away from an intersection ({C['parked_weights']['away_from_intersection']}).
   Parked if >= {C['parked_min_score']}. Buses, streetcars and emergency vehicles are ignored; trucks and vans count separately.
5. **App state at capture.** `pipeline/engine.py` at the capture time in America/Toronto local time (DST and
   holidays handled). Never the current time.
6. **Flags** (a curb piece needs >= {C['min_photos']} photos on >= {C['min_days']} days unless noted):
   - FREE_BUT_NEVER_PARKED: app says free in most photos, no parked car in any, lane used for traffic, bikes or works.
   - PROHIBITED_BUT_OFTEN_PARKED: app says no stopping/standing/parking in most photos, parked car in >= {C['often_parked_min_share']:.0%} of them on >= {C['often_parked_min_days']} days.
   - PAID_NO_METER: app says paid, no Mapillary-mapped meter or parking sign within {C['paid_meter_radius_m']} m.
   - BIKE_OR_BUS_LANE: bike-lane markings in >= {C['bike_min_photos']} photos where the app says free or paid.
   - NO_RULE_FALLBACK: no by-law rule (default 3 h, Unknown, or Not in City by-laws) and >= {C['min_photos']} photos.
7. **Rank.** photos x days x agreement (share of photos supporting the flag), ties broken by ticket hotspots.

## Counts

{md_table(counts)}

## False-alarm check (control area)

Little Italy (College St, Bathurst to Ossington) has dense, well-mapped by-law rules and lots of photos, so a flag
there is more likely a false alarm than a real error. Share of curb pieces with >= {C['min_photos']} photos that
got each flag:

{md_table(rate_tbl)}

## Top 50

{md_table(top) if len(top) else "_No flags._"}
"""
    (ROOT / "docs" / "observe_report.md").write_text(txt)


def review_data(P, V, R, cur, seed=7):
    """Flagged pieces with their photos and the vehicle boxes in them, plus a seeded 100-detection labelling sample."""
    vb = defaultdict(list)
    for r in V.itertuples():
        if r.box is not None:
            vb[r.image_id].append({"piece": int(r.piece), "box": [float(x) for x in r.box], "score": float(r.score),
                                   "group": r.group, "reasons": {k: float(getattr(r, f"r_{k}")) for k in
                                                                 CFG["parked_weights"]}})
    pieces = []
    Pi = P.set_index("piece")
    for r in R.itertuples():
        g = cur.geometry.iat[r.piece]
        imgs = json.loads(Pi.loc[r.piece, "images"])
        pieces.append({"rank": r.rank, "piece": int(r.piece), "flag": r.flag, "all_flags": r.all_flags, "area": r.area,
                       "cid": int(r.cid), "side": r.side, "street": r.street, "cross": [r.cross_from, r.cross_to],
                       "coords": [[round(x, 6), round(y, 6)] for x, y in g.coords], "state": r.app_state_at_capture,
                       "evidence": r.evidence, "action": r.suggested_action, "creators": r.creators,
                       "images": [{"id": i, "when": t, "vehicles": vb.get(i, [])} for i, t in imgs]})
    rng = random.Random(seed)
    pool = [(r.image_id, r) for r in V.itertuples() if r.box is not None]
    sample = rng.sample(pool, min(100, len(pool)))
    label = [{"image_id": i, "piece": int(r.piece), "box": [float(x) for x in r.box], "score": float(r.score),
              "predicted_parked": bool(r.score >= CFG["parked_min_score"]), "group": r.group} for i, r in sample]
    return {"generated": dt.datetime.now().isoformat(timespec="seconds"), "parked_min_score": CFG["parked_min_score"],
            "pieces": pieces, "label_sample": label}


def debug_layer(R):
    return [{"pt": [r.lon, r.lat], "flag": r.flag, "flags": r.all_flags, "street": r.street, "side": r.side,
             "evidence": r.evidence, "img": r.image_1, "rank": int(r.rank)} for r in R.itertuples()]


def fetch_images(ids):
    """1024 px thumbnails into data/work/mapillary_img/ (skips ones already there)."""
    IMG_DIR.mkdir(parents=True, exist_ok=True)

    def one(i):
        p = IMG_DIR / f"{i}.jpg"
        if p.exists():
            return "cached"
        try:
            url = get(i, {"fields": "thumb_1024_url"}).get("thumb_1024_url")
            if not url:
                return "no url"
            download(url, p)
            return "fetched"
        except (MapillaryError, OSError) as e:
            return f"error {str(e)[:60]}"
    with cf.ThreadPoolExecutor(CFG["workers"]) as ex:
        res = Counter(r.split(" ")[0] for r in ex.map(one, sorted(ids)))
    print("images:", dict(res))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", action="store_true", help="download review thumbnails (local only)")
    a = ap.parse_args(argv)
    P = pd.read_parquet(OUT / "pieces.parquet")
    V = pd.read_parquet(OUT / "observations.parquet")
    cur = gpd.read_parquet(WORK / "curbs.parquet").sort_values(["cid", "side", "a"]).reset_index(drop=True)
    edges = gpd.read_parquet(WORK / "edges.parquet")
    P, R = build(P, cur, edges)
    rates = control_rates(P)
    idx = json.loads((ROOT / "data" / "raw" / "mapillary" / "images" / "index.json").read_text())
    write_md(P, V, R, rates, {k: len(v) for k, v in idx["areas"].items()})
    cols = ["rank", "flag", "all_flags", "area", "control", "cid", "side", "street", "cross_from", "cross_to", "lat",
            "lon", "app_state_at_capture", "evidence", "image_1", "image_2", "image_3", "capture_dates",
            "suggested_action", "creators", "score", "decision"]
    (R[cols] if len(R) else pd.DataFrame(columns=cols)).to_csv(ROOT / "docs" / "observe_review.csv", index=False)
    data = review_data(P, V, R, cur)
    (OUT / "review.json").write_text(json.dumps(data))
    (ROOT / "web" / "data" / "observe.json").write_text(json.dumps(debug_layer(R) if len(R) else []))
    print(f"{len(R)} flagged curb pieces: {dict(Counter(R.flag)) if len(R) else {}}")
    if a.images:
        ids = {im["id"] for p in data["pieces"] for im in p["images"]} | {x["image_id"] for x in data["label_sample"]}
        fetch_images(ids)


if __name__ == "__main__":
    main()
