"""Vehicle detections -> curb piece + parked_score (0..1, with reasons), and which curb pieces each photo saw.

Per image (Mapillary detections already fetched):
- each vehicle outline -> box; the bottom-centre gives a bearing and a ground distance -> ground point (EPSG:2952)
- the ground point snaps to the nearest parkable centreline edge within observe.max_lateral_m; the side is the
  side of the edge the point lies on; the piece is the curb piece (cid, side, a, b) at that position
- reasons, each 0..1, weighted by observe.parked_weights:
    beside_curb             the visible curb / sidewalk edge, projected to the ground like the vehicles, is within
                            curb_gap_full_m of the vehicle's ground point (falling to 0 at curb_gap_zero_m). The
                            curb behind a parked car is hidden by it, so the nearest visible edge beside it counts
    side_on                 seen roughly side-on (relative bearing within side_on_deg): cars along the curb
    static                  the same ground position (within static_tol_m) in a later frame of the same sequence
                            while the camera moved >= static_min_camera_move_m (0.5 when it can't be tested)
    away_from_intersection  more than intersection_clear_m from an intersection node
Vehicles are matched only between frames of one sequence, in memory; nothing about a vehicle is stored except
its curb piece, class group, score and its box in that one image (for the local review page).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point

from . import geom

SURFACE_CURB = ("construction--barrier--curb", "construction--flat--sidewalk", "construction--flat--parking",
                "construction--flat--curb-cut")
BIKE = ("construction--flat--bike-lane", "marking--discrete--symbol--bicycle")
WORKS = ("construction--barrier--temporary", "object--traffic-cone")


@dataclass
class Curbs:
    """Parkable centreline edges and curb pieces near the areas, in EPSG:2952."""
    edge_ids: np.ndarray
    edge_geoms: np.ndarray
    tree: shapely.STRtree
    pieces: dict                      # (cid, side) -> [(a, b, piece_index)]
    nodes: np.ndarray                 # intersection node xy (degree >= 3)
    node_tree: shapely.STRtree = field(default=None)

    @classmethod
    def build(cls, edges_gdf, pieces_df, node_xy: list[tuple[float, float]]):
        ids = edges_gdf.index.values.astype(int)
        geoms = edges_gdf.geometry.values
        pcs: dict = {}
        for i, (cid, side, a, b) in enumerate(zip(pieces_df.cid, pieces_df.side, pieces_df.a, pieces_df.b)):
            pcs.setdefault((int(cid), side), []).append((float(a), float(b), i))
        nodes = np.array([Point(p) for p in node_xy]) if node_xy else np.array([])
        return cls(ids, geoms, shapely.STRtree(geoms), pcs, nodes, shapely.STRtree(nodes) if len(nodes) else None)

    def snap(self, x: float, y: float, max_lateral: float):
        """-> (cid, side, m, lateral distance, piece index) or None."""
        p = Point(x, y)
        i = self.tree.query_nearest(p, max_distance=max_lateral, all_matches=False)
        if len(i) == 0:
            return None
        g = self.edge_geoms[i[0]]
        cid = int(self.edge_ids[i[0]])
        m = g.project(p)
        a = g.interpolate(max(0, m - 1))
        b = g.interpolate(min(g.length, m + 1))
        cross = (b.x - a.x) * (y - a.y) - (b.y - a.y) * (x - a.x)
        side = "L" if cross > 0 else "R"
        piece = next((k for lo, hi, k in self.pieces.get((cid, side), []) if lo - 0.5 <= m <= hi + 0.5), None)
        if piece is None:
            return None
        return cid, side, m, g.distance(p), piece

    def near_node(self, x: float, y: float, r: float) -> bool:
        if self.node_tree is None:
            return False
        return len(self.node_tree.query(Point(x, y).buffer(r))) > 0

    def seen(self, x: float, y: float, radius: float, heading: float | None, half_fov: float | None) -> set[int]:
        """Curb pieces with a point within radius of the camera (and inside the field of view if given)."""
        out = set()
        p = Point(x, y)
        for gi in self.tree.query(p.buffer(radius)):
            g = self.edge_geoms[gi]
            cid = int(self.edge_ids[gi])
            m = g.project(p)
            q = g.interpolate(m)
            if q.distance(p) > radius:
                continue
            half = math.sqrt(max(radius ** 2 - q.distance(p) ** 2, 0))
            for side in ("L", "R"):
                for lo, hi, k in self.pieces.get((cid, side), []):
                    if hi < m - half or lo > m + half:
                        continue
                    if heading is not None:
                        mid = g.interpolate(min(max((lo + hi) / 2, m - half), m + half))
                        b = math.degrees(math.atan2(mid.x - x, mid.y - y)) % 360
                        if abs(geom.rel_bearing(b, heading)) > half_fov:
                            continue
                    out.add(k)
        return out


def curb_points(img, surfaces, cfg, xy) -> np.ndarray:
    """Ground points (EPSG:2952) of the curb / sidewalk outline vertices below the horizon, within range."""
    x0, y0 = xy
    out = []
    for poly in surfaces:
        for x, y in poly:
            d = ground_distance(y, img, cfg)
            if d is None or d > cfg["max_vehicle_distance_m"] + cfg["curb_gap_zero_m"]:
                continue
            out.append(geom.offset(x0, y0, geom.bearing(x, img, cfg["pano_center_bearing_offset_deg"]), d))
    return np.array(out) if out else np.empty((0, 2))


def beside_curb(gx, gy, curb_xy: np.ndarray, cfg) -> float:
    """1 when the nearest visible curb / sidewalk ground point is within curb_gap_full_m, 0 beyond curb_gap_zero_m."""
    if not len(curb_xy):
        return 0.0
    gap = float(np.min(np.hypot(curb_xy[:, 0] - gx, curb_xy[:, 1] - gy)))
    lo, hi = cfg["curb_gap_full_m"], cfg["curb_gap_zero_m"]
    return float(min(1.0, max(0.0, (hi - gap) / (hi - lo))))


def to_local(ts_ms: int, tz) -> dt.datetime:
    return dt.datetime.fromtimestamp(ts_ms / 1000, tz).replace(tzinfo=None)


def ground_distance(y_bottom, img, cfg):
    d = geom.distance(y_bottom, img, cfg["camera_height_m"])
    if d is not None and not geom.is_pano(img):
        d *= cfg["perspective_distance_scale"]
    return d


def image_points(img, dets, cfg, xy):
    """Vehicles, bike-lane and works points of one image: dicts with ground point and image-space evidence."""
    x0, y0 = xy
    pano = geom.is_pano(img)
    w = img.get("width") or 1024
    min_box = cfg["min_box_px"] / 1024.0
    surfaces, vehicles, extra = [], [], []
    for d in dets:
        v = d["v"]
        try:
            rings = geom.decode(d["g"])
        except Exception:  # noqa: BLE001 - malformed tile
            continue
        if not rings:
            continue
        if v.startswith(SURFACE_CURB):
            surfaces += [r[:: max(1, len(r) // 40)] for r in rings if len(r) >= 3]
        elif v in cfg["vehicle_classes"]:
            vehicles.append((v, geom.bbox(rings)))
        elif v.startswith(BIKE + WORKS):
            extra.append((v, rings))
    out = []
    curb_xy = curb_points(img, surfaces, cfg, xy) if vehicles else np.empty((0, 2))
    ego = cfg["ego_bottom_y"]["pano" if pano else "perspective"]
    for v, (bx0, by0, bx1, by1) in vehicles:
        if (bx1 - bx0) < min_box or (pano and (bx1 - bx0) > 0.5) or by1 >= ego:
            continue
        b = geom.bearing((bx0 + bx1) / 2, img, cfg["pano_center_bearing_offset_deg"])
        dist = ground_distance(by1, img, cfg)
        if dist is None or dist > cfg["max_vehicle_distance_m"]:
            continue
        gx, gy = geom.offset(x0, y0, b, dist)
        out.append({"kind": "vehicle", "cls": v, "x": gx, "y": gy, "dist": dist,
                    "rel": geom.rel_bearing(b, geom.compass(img)),
                    "beside_curb": beside_curb(gx, gy, curb_xy, cfg),
                    "box": [round(bx0, 4), round(by0, 4), round(bx1, 4), round(by1, 4)]})
    for v, rings in extra:
        pts = [(x, y) for r in rings for x, y in r[:: max(1, len(r) // 12)]]
        for x, y in pts:
            dist = ground_distance(y, img, cfg)
            if dist is None or dist > cfg["max_vehicle_distance_m"]:
                continue
            gx, gy = geom.offset(x0, y0, geom.bearing(x, img, cfg["pano_center_bearing_offset_deg"]), dist)
            out.append({"kind": "bike" if v.startswith(BIKE) else "works", "cls": v, "x": gx, "y": gy, "dist": dist})
    return out


def score_sequence(frames, curbs: Curbs, cfg) -> list[dict]:
    """frames: [(img, camera xy, points)] sorted by time, one sequence. -> scored vehicle records."""
    W = cfg["parked_weights"]
    lo, hi = cfg["side_on_deg"]
    recs = []
    for i, (img, (cx, cy), pts) in enumerate(frames):
        for p in pts:
            if p["kind"] != "vehicle":
                continue
            snap = curbs.snap(p["x"], p["y"], cfg["max_lateral_m"])
            if snap is None:
                continue
            cid, side, m, lat, piece = snap
            # static: same ground position in a later frame while the camera moved
            tested, static = False, False
            for img2, (cx2, cy2), pts2 in frames[i + 1:i + 1 + cfg["static_frames"]]:
                move = math.hypot(cx2 - cx, cy2 - cy)
                if move < cfg["static_min_camera_move_m"]:
                    continue
                tested = True
                tol = min(max(cfg["static_tol_m"], cfg["static_tol_move_frac"] * move), cfg["static_tol_max_m"])
                if any(q["kind"] == "vehicle" and math.hypot(q["x"] - p["x"], q["y"] - p["y"]) <= tol for q in pts2):
                    static = True
                    break
            reasons = {
                "beside_curb": p["beside_curb"],
                "side_on": 1.0 if lo <= abs(p["rel"]) <= hi else 0.0,
                "static": 1.0 if static else (0.0 if tested else 0.5),
                "away_from_intersection": 0.0 if curbs.near_node(p["x"], p["y"], cfg["intersection_clear_m"]) else 1.0,
            }
            score = sum(W[k] * v for k, v in reasons.items())
            recs.append({"image_id": img["id"], "piece": piece, "cid": cid, "side": side,
                         "group": "delivery" if p["cls"] in cfg["delivery_classes"] else "car",
                         "score": round(score, 3), **{f"r_{k}": round(v, 2) for k, v in reasons.items()},
                         "static_tested": tested, "dist": round(p["dist"], 1), "box": p.get("box")})
    return recs
