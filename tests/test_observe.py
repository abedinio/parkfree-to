"""Curb observation check (pipeline/observe): geometry, snapping, capture-time state, parked vs moving, flags."""
import base64
import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString

pytest.importorskip("mapbox_vector_tile")

from pipeline.observe import compare, geom, parked  # noqa: E402

CFG = dict(compare.CFG)


# ------------------------------------------------------------------ geometry
def test_vector_tile_decode_roundtrip():
    import mapbox_vector_tile
    poly = "POLYGON ((1024 1024, 2048 1024, 2048 3072, 1024 3072, 1024 1024))"
    b64 = base64.b64encode(mapbox_vector_tile.encode(
        [{"name": "mpy-or", "features": [{"geometry": poly, "properties": {}}]}],
        default_options={"y_coord_down": True})).decode()
    rings = geom.decode(b64)
    x0, y0, x1, y1 = geom.bbox(rings)
    assert (round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)) == (0.25, 0.25, 0.5, 0.75)


def test_bearing_panorama():
    img = {"is_pano": True, "computed_compass_angle": 90.0, "width": 5760, "height": 2880}
    assert geom.bearing(0.5, img) == 90.0
    assert geom.bearing(0.75, img) == 180.0          # a quarter turn to the right
    assert geom.bearing(0.0, img) == 270.0           # the left edge looks backwards
    assert geom.depression(0.75, img) == 45.0


def test_bearing_perspective():
    img = {"is_pano": False, "camera_type": "perspective", "computed_compass_angle": 10.0, "width": 4000,
           "height": 3000, "camera_parameters": [0.5, 0, 0]}   # focal = 2000 px: the image edge is 45 degrees off
    assert geom.bearing(0.5, img) == pytest.approx(10.0)
    assert geom.bearing(1.0, img) == pytest.approx(55.0)
    assert geom.bearing(0.0, img) == pytest.approx(325.0)


def test_distance_from_bottom_edge():
    img = {"is_pano": True, "width": 5760, "height": 2880}
    assert geom.distance(0.75, img, 2.5) == pytest.approx(2.5)     # 45 degrees down
    assert geom.distance(0.4, img, 2.5) is None                     # above the horizon


# ------------------------------------------------------------------ snapping
def make_curbs():
    """One east-west street (cid 1) from x=0 to 100 at y=0, pieces 0-50 and 50-100 on each side; a node at x=0."""
    e = gpd.GeoDataFrame({"geometry": [LineString([(0, 0), (100, 0)])]}, index=[1], crs=2952)
    pieces = pd.DataFrame({"cid": [1, 1, 1, 1], "side": ["L", "L", "R", "R"], "a": [0, 50, 0, 50], "b": [50, 100, 50, 100]})
    return parked.Curbs.build(e, pieces, [(0.0, 0.0)])


def test_side_snapping():
    c = make_curbs()
    assert c.snap(20, 4, 14)[:2] == (1, "L") and c.snap(20, 4, 14)[4] == 0      # north = left of an eastbound line
    assert c.snap(70, -4, 14)[:2] == (1, "R") and c.snap(70, -4, 14)[4] == 3
    assert c.snap(70, 30, 14) is None
    assert c.near_node(5, 3, 12) and not c.near_node(60, 3, 12)


# ------------------------------------------------------------------ parked vs moving
def frame(iid, cam_x, cars):
    img = {"id": iid, "is_pano": True, "computed_compass_angle": 90.0}
    pts = [{"kind": "vehicle", "cls": "object--vehicle--car", "x": x, "y": y, "dist": 4.0, "rel": rel,
            "beside_curb": bc} for x, y, rel, bc in cars]
    return (img, (cam_x, -1.0), pts)


def test_parked_vs_moving_sequence():
    """Camera drives east along y=-1. A car stays at (60, 4) on the north curb; another car keeps pace with the
    camera 5 m ahead in the travel lane."""
    c = make_curbs()
    frames = [frame(f"i{k}", 40 + 6 * k, [(60, 4, 90 if k == 3 else 60, 1.0), (45 + 6 * k, 1, 0, 0.0)]) for k in range(4)]
    recs = parked.score_sequence(frames, c, CFG)
    first = [r for r in recs if r["image_id"] == "i0"]
    curb_car = next(r for r in first if r["side"] == "L" and r["piece"] == 1)
    traffic = next(r for r in first if r is not curb_car)
    assert curb_car["r_static"] == 1.0 and curb_car["score"] >= CFG["parked_min_score"]
    assert traffic["r_static"] == 0.0 and traffic["score"] < CFG["parked_min_score"]


# ------------------------------------------------------------------ capture-time state
RUSH = {"c": "NO_STOPPING", "w": {"w": [[31, 420, 540]], "xh": 1}, "src": "s"}   # Mon-Fri 7-9 a.m., not holidays


def local(ms_utc):
    return dt.datetime.fromtimestamp(ms_utc / 1000, ZoneInfo("America/Toronto")).replace(tzinfo=None)


def test_capture_time_state_dst_and_holiday():
    # Mon 2026-11-02 12:30 UTC = 07:30 EST (DST ended Nov 1) -> rush hour; Mon 2026-10-26 12:30 UTC = 08:30 EDT
    t_est = local(int(dt.datetime(2026, 11, 2, 12, 30, tzinfo=dt.timezone.utc).timestamp() * 1000))
    t_edt = local(int(dt.datetime(2026, 10, 26, 12, 30, tzinfo=dt.timezone.utc).timestamp() * 1000))
    assert (t_est.hour, t_edt.hour) == (7, 8)
    assert compare.app_state([RUSH], t_est) == "NO_STOPPING"
    # 11:30 UTC on Mon 2026-11-02 is 06:30 EST: before the rush window (would be 07:30 if read as EDT)
    t = local(int(dt.datetime(2026, 11, 2, 11, 30, tzinfo=dt.timezone.utc).timestamp() * 1000))
    assert compare.app_state([RUSH], t) == "FREE"
    # Labour Day, Mon 2026-09-07 08:00: rule off on holidays
    assert compare.app_state([RUSH], dt.datetime(2026, 9, 7, 8, 0)) == "FREE"


def test_no_rule_states():
    hyd = {"c": "UNUSABLE", "k": "hydrant", "w": {"w": [[127, 0, 1440]]}, "src": "h"}
    nr = {"c": "UNKNOWN", "k": "no_rule", "w": {"w": [[127, 0, 1440]]}, "src": "n"}
    assert compare.app_state([], dt.datetime(2026, 12, 3, 10)) == "FREE_DEFAULT"
    assert compare.app_state([nr], dt.datetime(2026, 12, 3, 10)) == "UNKNOWN_NO_RULE"
    assert compare.app_state([hyd], dt.datetime(2026, 12, 3, 10)) == "UNUSABLE"


# ------------------------------------------------------------------ flags
def row(**kw):
    base = dict(photos=6, days=3, free_share=1.0, paid_share=0.0, prohibited_share=0.0, parked_share=0.0,
                parked_days=0, lane_use="travel", paid_evidence_50m=True, no_rule=False, moving_share=0.8,
                bike_photos=0, works_photos=0, length=60.0)
    base.update(kw)
    return SimpleNamespace(**base)


def test_flags():
    assert compare.flags(row()) == ["FREE_BUT_NEVER_PARKED"]
    assert compare.flags(row(days=1)) == []                                     # too few days
    assert compare.flags(row(length=8.0)) == []                                 # a corner / driveway gap
    assert compare.flags(row(lane_use="construction")) == []                    # works are temporary
    assert compare.flags(row(free_share=0, prohibited_share=1, parked_share=0.7, parked_days=2,
                             lane_use="parking")) == ["PROHIBITED_BUT_OFTEN_PARKED"]
    assert compare.flags(row(free_share=0, paid_share=1, paid_evidence_50m=False, lane_use="parking",
                             parked_share=0.5)) == ["PAID_NO_METER"]
    assert "BIKE_OR_BUS_LANE" in compare.flags(row(lane_use="bike"))
    assert "NO_RULE_FALLBACK" in compare.flags(row(no_rule=True, lane_use="parking", parked_share=0.5))


def test_lane_use():
    assert compare.lane_use(row(parked_share=0.5, moving_share=0)) == "parking"
    assert compare.lane_use(row(bike_photos=3)) == "bike"
    assert compare.lane_use(row(bike_photos=3, parked_share=0.5)) == "parking"   # bike lane beside parked cars
    assert compare.lane_use(row(moving_share=0.7)) == "travel"
    assert compare.lane_use(row(moving_share=0, parked_share=0)) == "unknown"


# ------------------------------------------------------------------ filters
def test_ego_hood_and_curb_gap():
    """A box reaching into the bottom of a panorama is the capture car's hood; a car next to a visible curb
    scores beside_curb 1, one a lane away less."""
    import mapbox_vector_tile

    def det(v, x0, y0, x1, y1):
        e = 4096
        poly = f"POLYGON (({x0*e} {y0*e}, {x1*e} {y0*e}, {x1*e} {y1*e}, {x0*e} {y1*e}, {x0*e} {y0*e}))"
        return {"v": v, "g": base64.b64encode(mapbox_vector_tile.encode(
            [{"name": "l", "features": [{"geometry": poly, "properties": {}}]}],
            default_options={"y_coord_down": True})).decode()}
    img = {"is_pano": True, "computed_compass_angle": 0.0, "width": 2048, "height": 1024}
    curb = det("construction--barrier--curb", 0.70, 0.55, 0.80, 0.62)            # curb to the east, ~5-10 m out
    hood = det("object--vehicle--car", 0.30, 0.70, 0.70, 0.95)
    near = det("object--vehicle--car", 0.72, 0.52, 0.78, 0.60)                    # at the curb
    pts = parked.image_points(img, [curb, hood, near], CFG, (0.0, 0.0))
    veh = [p for p in pts if p["kind"] == "vehicle"]
    assert len(veh) == 1 and veh[0]["beside_curb"] == 1.0
    assert parked.beside_curb(0.0, 0.0, parked.np.array([[10.0, 0.0]]), CFG) == 0.0


def test_camera_on_expressway():
    import shapely
    from shapely.geometry import LineString as L
    high = shapely.STRtree([L([(0, 0), (100, 0)])])               # expressway along y=0
    ground = shapely.STRtree([L([(0, 8), (100, 8)])])             # street 8 m north
    assert compare.on_elevated(high, ground, 50, 1)               # camera on the expressway
    assert not compare.on_elevated(high, ground, 50, 7)           # camera on the street
    assert not compare.on_elevated(None, ground, 50, 1)
