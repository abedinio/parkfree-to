"""Compare what the photos show with what the app said at each capture time; aggregate and flag per curb piece.

Usage: python -m pipeline.observe.compare   (after pipeline.observe.fetch)

For every image: the curb pieces it saw (within observe_radius_m; inside the field of view for perspective
images), the app state of each at the capture time in America/Toronto local time (pipeline/engine.py, holidays
included), and the scored vehicles, bike-lane and works points snapped to pieces. Then per piece (images capped at
cap_per_side_month per side per month): photos, distinct days, hours, share of photos with a parked car,
deliveries, lane use, states at capture, tickets (validation), and flags. Every threshold is in config observe:.

Writes data/work/observe/pieces.parquet and data/work/observe/observations.parquet.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import Counter, defaultdict
from zoneinfo import ZoneInfo

import geopandas as gpd
import numpy as np
import pandas as pd
from pyproj import Transformer

from ..engine import state
from ..signs.fetch import boxes as sign_boxes, fetch_box as sign_fetch_box
from . import geom
from .fetch import CFG, ROOT, load_dets
from .parked import Curbs, image_points, score_sequence

WORK = ROOT / "data" / "work"
OUT = WORK / "observe"
TO_M = Transformer.from_crs(4326, 2952, always_xy=True)
NO_RULE_KINDS = {"no_rule"}
POINT_KINDS = {"hydrant", "intersection", "railway", "cafeto"}


def load_curbs():
    """All curb pieces in validation order (cid, side, a) with rules, plus parkable edges and intersection nodes."""
    cur = gpd.read_parquet(WORK / "curbs.parquet").sort_values(["cid", "side", "a"]).reset_index(drop=True)
    rules = json.load(open(WORK / "rules.json"))
    edges = gpd.read_parquet(WORK / "edges.parquet")
    return cur, rules, edges


def elevated(edges, box, margin=0.002):
    """STRtree of centreline edges (EPSG:2952) of the skip_camera_on classes (expressways) near the area."""
    import shapely
    from pyproj import Transformer as T
    lat0, lat1, lon0, lon1 = box
    (x0, x1), (y0, y1) = T.from_crs(4326, 2952, always_xy=True).transform([lon0 - margin, lon1 + margin],
                                                                         [lat0 - margin, lat1 + margin])
    g = edges[edges.FEATURE_CODE_DESC.isin(CFG["skip_camera_on"])].cx[x0:x1, y0:y1].geometry.values
    return shapely.STRtree(g) if len(g) else None


def on_elevated(tree, ground, x, y) -> bool:
    """The camera's nearest centreline edge is an expressway within skip_camera_m (nearer than any parkable one)."""
    from shapely.geometry import Point
    if tree is None:
        return False
    p = Point(x, y)
    i = tree.query_nearest(p, max_distance=CFG["skip_camera_m"], all_matches=False)
    if not len(i):
        return False
    j = ground.query_nearest(p, all_matches=False)
    return not len(j) or tree.geometries[i[0]].distance(p) < ground.geometries[j[0]].distance(p)


def area_subset(cur, edges, box, margin=0.002):
    lat0, lat1, lon0, lon1 = box
    mid = cur.geometry.representative_point()
    sel = cur[(mid.y >= lat0 - margin) & (mid.y <= lat1 + margin) & (mid.x >= lon0 - margin) & (mid.x <= lon1 + margin)]
    e = edges[edges.index.isin(sel.cid.unique()) & edges.parkable]
    deg = Counter(list(edges.FROM_INTERSECTION_ID) + list(edges.TO_INTERSECTION_ID))
    xy = {}
    for a, b, g in zip(e.FROM_INTERSECTION_ID, e.TO_INTERSECTION_ID, e.geometry):
        xy[int(a)] = g.coords[0]
        xy[int(b)] = g.coords[-1]
    nodes = [p for n, p in xy.items() if deg[n] >= 3]
    return sel, e, nodes


def half_fov(img) -> float | None:
    if geom.is_pano(img):
        return None
    w = img.get("width") or 1
    return math.degrees(math.atan(0.5 * w / geom._focal_px(img)))


def piece_rules(cur, rules, k):
    r = cur.r.iat[k]
    return [rules[int(i)] for i in r.split(",")] if r else []


def app_state(rs, t):
    s = state(rs, t)
    code = s["code"]
    if code == "FREE" and not any(r["c"] == "FREE_LIMIT" for r in s["rules"]) and \
            all(r.get("k") in POINT_KINDS for r in rs):
        code = "FREE_DEFAULT"
    if code in ("UNKNOWN", "NOT_CITY") and any(r.get("k") in NO_RULE_KINDS for r in s["rules"]):
        code = f"{code}_NO_RULE"
    return code


def map_features(area_box):
    """Mapillary map features (meters, signs, hydrants) for an observe area, via the signs cache."""
    feats = []
    for b in sign_boxes(area_box, CFG["chunk_deg"]):
        feats += sign_fetch_box(b)
    return feats


def observe_area(name, box, imgs, cur, rules, edges, tz):
    sel, e, nodes = area_subset(cur, edges, box)
    sel_m = sel.to_crs(2952)
    curbs = Curbs.build(e, sel_m.assign(cid=sel.cid.values), nodes)
    high = elevated(edges, box)
    skipped = 0
    # Curbs.build indexes pieces by position in sel; map back to the global piece id
    gid = sel.index.values
    by_seq = defaultdict(list)
    for im in imgs:
        by_seq[im.get("sequence") or im["id"]].append(im)
    seen_rows, veh_rows, extra_rows, meter_xy = [], [], [], []
    for seq, L in by_seq.items():
        L.sort(key=lambda im: im["captured_at"])
        frames = []
        for im in L:
            dets = load_dets(im["id"])
            if dets is None:
                continue
            lon, lat = im["computed_geometry"]["coordinates"]
            x, y = TO_M.transform(lon, lat)
            if on_elevated(high, curbs.tree, x, y):
                skipped += 1
                continue
            pts = image_points(im, dets, CFG, (x, y))
            if any(d["v"] == "object--parking-meter" for d in dets):
                meter_xy.append((x, y))
            frames.append((im, (x, y), pts))
            local = dt.datetime.fromtimestamp(im["captured_at"] / 1000, tz).replace(tzinfo=None)
            hf = half_fov(im)
            for k in curbs.seen(x, y, CFG["observe_radius_m"], None if hf is None else geom.compass(im), hf):
                seen_rows.append({"image_id": im["id"], "piece": int(gid[k]), "seq": seq, "local": local,
                                  "creator": (im.get("creator") or {}).get("username", ""), "area": name})
            for p in pts:
                if p["kind"] != "vehicle":
                    s = curbs.snap(p["x"], p["y"], CFG["max_lateral_m"])
                    if s:
                        extra_rows.append({"image_id": im["id"], "piece": int(gid[s[4]]), "kind": p["kind"]})
        for r in score_sequence(frames, curbs, CFG):
            r["piece"] = int(gid[r["piece"]])
            veh_rows.append(r)
    if skipped:
        print(f"  {name}: skipped {skipped} photos taken on an expressway", flush=True)
    return pd.DataFrame(seen_rows), pd.DataFrame(veh_rows), pd.DataFrame(extra_rows), map_features(box), meter_xy


def cap_images(seen: pd.DataFrame, cur) -> pd.DataFrame:
    """At most cap_per_side_month images per curb side per month, taken round-robin across sequences."""
    seen = seen.copy()
    seen["cid"] = cur.cid.values[seen.piece.values]
    seen["side"] = cur.side.values[seen.piece.values]
    seen["month"] = seen.local.dt.strftime("%Y-%m")
    side_imgs = seen.drop_duplicates(["cid", "side", "month", "image_id"])
    keep = set()
    for _, g in side_imgs.groupby(["cid", "side", "month"]):
        g = g.assign(rk=g.groupby("seq").cumcount()).sort_values(["rk", "local"])
        keep.update((c, s, i) for c, s, i in zip(g.cid, g.side, g.image_id.head(CFG["cap_per_side_month"])))
    m = [(c, s, i) in keep for c, s, i in zip(seen.cid, seen.side, seen.image_id)]
    return seen[m]


def aggregate(seen, veh, extra, cur, rules, feats, tickets, meter_xy=()):
    C = CFG
    veh = veh if len(veh) else pd.DataFrame(columns=["image_id", "piece", "score", "group", "r_beside_curb", "r_static", "static_tested"])
    parked = veh[veh.score >= C["parked_min_score"]]
    p_car = set(zip(parked[parked.group == "car"].piece, parked[parked.group == "car"].image_id))
    p_del = set(zip(parked[parked.group == "delivery"].piece, parked[parked.group == "delivery"].image_id))
    moving = veh[(veh.r_beside_curb >= 0.5) & (veh.static_tested) & (veh.r_static == 0)]
    p_mov = set(zip(moving.piece, moving.image_id))
    ex = extra if len(extra) else pd.DataFrame(columns=["image_id", "piece", "kind"])
    p_bike = set(zip(ex[ex.kind == "bike"].piece, ex[ex.kind == "bike"].image_id))
    p_works = set(zip(ex[ex.kind == "works"].piece, ex[ex.kind == "works"].image_id))
    rows = []
    for k, g in seen.groupby("piece"):
        rs = piece_rules(cur, rules, k)
        states = [app_state(rs, t) for t in g.local]
        imgs = list(g.image_id)
        has = lambda S: [((k, i) in S) for i in imgs]  # noqa: E731
        pk, dl, mv, bk, wk = has(p_car), has(p_del), has(p_mov), has(p_bike), has(p_works)
        days = g.local.dt.date
        rows.append({
            "piece": k, "area": g.area.iat[0], "cid": int(cur.cid.iat[k]), "side": cur.side.iat[k],
            "compass": cur.compass.iat[k], "street": cur.street.iat[k], "a": float(cur.a.iat[k]), "b": float(cur.b.iat[k]),
            "length": float(cur.b.iat[k] - cur.a.iat[k]),
            "photos": len(imgs), "days": int(days.nunique()), "sequences": int(g.seq.nunique()),
            "first": str(days.min()), "last": str(days.max()),
            "hours": ",".join(str(h) for h in sorted(set(g.local.dt.hour))),
            "parked_share": float(np.mean(pk)), "parked_days": int(days[np.array(pk)].nunique()),
            "delivery_share": float(np.mean(dl)), "moving_share": float(np.mean(mv)),
            "bike_photos": int(sum(bk)), "works_photos": int(sum(wk)),
            "states": json.dumps(Counter(states)), "state_main": Counter(states).most_common(1)[0][0],
            "free_share": float(np.mean([s.startswith("FREE") for s in states])),
            "prohibited_share": float(np.mean([s in ("NO_STOPPING", "NO_STANDING", "NO_PARKING") for s in states])),
            "paid_share": float(np.mean([s == "PAID" for s in states])),
            "no_rule": any(s.endswith("_NO_RULE") or s == "FREE_DEFAULT" for s in states),
            "images": json.dumps(best_images(g, pk)),
            "creators": ",".join(sorted(set(g.creator) - {""}))[:200],
        })
    P = pd.DataFrame(rows)
    if P.empty:
        return P
    P["lane_use"] = [lane_use(r) for r in P.itertuples()]
    P = P.merge(tickets, on="piece", how="left").fillna({"tickets_prohibition": 0, "tickets_all": 0, "hotspot": False})
    P["paid_evidence_50m"] = paid_evidence(P, cur, feats, meter_xy)
    P["flags"] = [",".join(flags(r)) for r in P.itertuples()]
    P["strength"] = P.photos.clip(upper=50) ** 0.5 * P.days + CFG["rank_hotspot_bonus"] * P.hotspot.astype(float)
    return P


def best_images(g, parked_flags, n=3):
    """Up to n images: prefer ones with a parked car when any, then newest, different days first."""
    d = g.assign(pk=parked_flags, day=g.local.dt.date).sort_values(["pk", "local"], ascending=[False, False])
    d = d.drop_duplicates("day").head(n) if d.day.nunique() >= n else d.head(n)
    return [[i, str(t)[:16]] for i, t in zip(d.image_id, d.local)]


def lane_use(r) -> str:
    C = CFG
    if r.works_photos >= 2 and r.works_photos / r.photos >= 0.3:
        return "construction"
    if r.parked_share >= 0.3:
        return "parking"
    if r.bike_photos >= C["bike_min_photos"] and r.parked_share <= C["bike_max_parked_share"]:
        return "bike"
    if r.moving_share >= C["travel_lane_min_share"] or (r.moving_share > 0 and r.parked_share == 0):
        return "travel"
    return "unknown"


def flags(r) -> list[str]:
    C = CFG
    out = []
    enough = r.photos >= C["min_photos"] and r.days >= C["min_days"] and r.length >= C["min_piece_m"]
    if enough and r.free_share >= 0.5 and r.parked_share <= C["never_parked_max_share"] and \
            r.lane_use in ("travel", "bike"):        # not construction: works are temporary
        out.append("FREE_BUT_NEVER_PARKED")
    if enough and r.prohibited_share >= 0.5 and r.parked_share >= C["often_parked_min_share"] and \
            r.parked_days >= C["often_parked_min_days"]:
        out.append("PROHIBITED_BUT_OFTEN_PARKED")
    if r.paid_share >= 0.5 and not r.paid_evidence_50m and r.length >= C["min_piece_m"]:
        out.append("PAID_NO_METER")
    if r.lane_use == "bike" and r.length >= C["min_piece_m"] and (r.free_share + r.paid_share) >= 0.5:
        out.append("BIKE_OR_BUS_LANE")
    if r.no_rule and r.photos >= C["min_photos"]:
        out.append("NO_RULE_FALLBACK")
    return out


def paid_evidence(P, cur, feats, meter_xy=()) -> list[bool]:
    """A Mapillary-mapped meter / parking sign within paid_meter_radius_m of the piece, or a photo taken within
    paid_image_detection_m of it in which Mapillary detected a parking meter."""
    from shapely.geometry import Point
    g = gpd.GeoSeries(cur.geometry.values[P.piece.values], crs=4326).to_crs(2952)
    out = np.zeros(len(P), dtype=bool)
    pts = [geom_pt(f) for f in feats if f.get("object_value") in CFG["paid_evidence"]]
    for p, r in ((gpd.GeoSeries(pts, crs=4326).to_crs(2952) if pts else None, CFG["paid_meter_radius_m"]),
                 (gpd.GeoSeries([Point(xy) for xy in meter_xy], crs=2952) if len(meter_xy) else None,
                  CFG["paid_image_detection_m"])):
        if p is not None:
            out |= np.array([len(p.sindex.query(x.buffer(r))) > 0 for x in g])
    return list(out)


def geom_pt(f):
    from shapely.geometry import Point
    return Point(*f["geometry"]["coordinates"])


def tickets_by_piece(cur) -> pd.DataFrame:
    """Tickets per curb piece (validation run, 2023-2025) and whether the piece's segment is a ticket hotspot."""
    p = WORK / "validation" / "tickets_evaluated.parquet"
    cols = ["piece", "tickets_prohibition", "tickets_all", "hotspot"]
    if not p.exists():
        return pd.DataFrame(columns=cols)
    t = pd.read_parquet(p, columns=["piece", "family"])
    t = t[t.piece >= 0]
    out = pd.DataFrame({"tickets_all": t.groupby("piece").size(),
                        "tickets_prohibition": t[t.family == "signed_prohibition"].groupby("piece").size()})
    out = out.fillna(0).astype(int).rename_axis("piece").reset_index()
    hs = set()
    hp = ROOT / "docs" / "validation_hotspots.csv"
    if hp.exists():
        h = pd.read_csv(hp)
        if "cid" in h:
            hs = set(h.cid.dropna().astype(int))
    out["hotspot"] = pd.Series(cur.cid.values[out.piece.values]).isin(hs).values
    return out[cols]


def main():
    from .fetch import images
    tz = ZoneInfo(CFG["timezone"])
    cur, rules, edges = load_curbs()
    T = tickets_by_piece(cur)
    OUT.mkdir(parents=True, exist_ok=True)
    allP, allV = [], []
    for name, imgs in images().items():
        box = CFG["areas"][name]
        seen, veh, extra, feats, meter_xy = observe_area(name, box, imgs, cur, rules, edges, tz)
        if seen.empty:
            print(name, "no photos")
            continue
        seen = cap_images(seen, cur)
        veh = veh[veh.image_id.isin(set(seen.image_id))] if len(veh) else veh
        P = aggregate(seen, veh, extra, cur, rules, feats, T, meter_xy)
        P["control"] = name in CFG["control_areas"]
        allP.append(P)
        allV.append(veh.assign(area=name))
        print(f"{name}: {len(imgs)} images, {seen.image_id.nunique()} after cap, {len(P)} curb pieces seen, "
              f"{len(veh)} vehicles snapped, {(veh.score >= CFG['parked_min_score']).sum() if len(veh) else 0} parked; "
              f"flags {Counter(f for x in P['flags'] for f in x.split(',') if f)}", flush=True)
    pd.concat(allP).to_parquet(OUT / "pieces.parquet")
    pd.concat(allV).to_parquet(OUT / "observations.parquet")


if __name__ == "__main__":
    main()
