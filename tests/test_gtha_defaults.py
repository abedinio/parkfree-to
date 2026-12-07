"""GTHA curbs: each city's general rules and the no-rule approach (pipeline.gtha.defaults)."""
import datetime as dt

import geopandas as gpd
from shapely.geometry import LineString

from pipeline.engine import state
from pipeline.gtha import defaults as D


def roads(specs):
    rows, geoms = [], []
    for i, (name, cls, jur, ml, mr, y) in enumerate(specs):
        rows.append(dict(rid=D_ID + i, name=name, **{"class": cls}, jurisdiction=jur, muni_l=ml, muni_r=mr, flow="Both",
                         length_m=100.0))
        geoms.append(LineString([(600000 + i * 500, y), (600100 + i * 500, y)]))
    return gpd.GeoDataFrame(rows, geometry=geoms, crs=2952).set_index("rid")


D_ID = 2_000_000_000


def piece_state(b, g, seg, side, t):
    r = g[(g.cid == seg) & (g.side == side)].iloc[0]
    return state([b.rules[int(i)] for i in r.r.split(",")], t)


def build(specs):
    b = D.Builder(roads(specs))
    return b, b.assemble()


WED_NOON = dt.datetime(2026, 12, 9, 12, 0)
WED_3AM = dt.datetime(2026, 12, 9, 3, 0)
JUL_3AM = dt.datetime(2026, 7, 8, 3, 0)


def test_mississauga_local_street_limit_and_overnight_ban():
    b, g = build([("ELM DRIVE", "Local / Street", "City of Mississauga", "mississauga", "mississauga", 4830000)])
    s = piece_state(b, g, D_ID, "L", WED_NOON)
    assert s["code"] == "FREE" and s["max"] == 300
    assert piece_state(b, g, D_ID, "R", WED_3AM)["code"] == "NO_PARKING"


def test_seasonal_ban_only_in_winter():
    b, g = build([("A STREET", "Local / Street", "City of Pickering", "pickering", "pickering", 4830000)])
    assert piece_state(b, g, D_ID, "L", WED_3AM)["code"] == "NO_PARKING"       # Dec 9
    assert piece_state(b, g, D_ID, "L", JUL_3AM)["code"] == "FREE"
    assert piece_state(b, g, D_ID, "L", dt.datetime(2026, 12, 9, 5, 30))["code"] == "FREE"   # ban ends 5 a.m.


def test_hamilton_twelve_hours():
    b, g = build([("KING STREET", "Collector", "City of Hamilton", "hamilton", "hamilton", 4790000)])
    assert piece_state(b, g, D_ID, "L", WED_NOON)["max"] == 720
    assert piece_state(b, g, D_ID, "L", WED_3AM)["code"] == "FREE"


def test_arterial_unknown_but_overnight_ban_still_shown():
    b, g = build([("HURONTARIO STREET", "Arterial", "City of Mississauga", "mississauga", "mississauga", 4830000)])
    assert piece_state(b, g, D_ID, "L", WED_NOON)["code"] == "UNKNOWN"
    assert piece_state(b, g, D_ID, "L", WED_3AM)["code"] == "NO_PARKING"


def test_regional_private_and_freeway():
    b, g = build([("DIXIE ROAD", "Arterial", "Regional Municipality of Peel", "mississauga", "brampton", 4830000),
                  ("CONDO LANE", "Local / Strata", "Private", "brampton", "brampton", 4830000),
                  ("HIGHWAY 401", "Freeway", "Ministry of Transportation", "mississauga", "mississauga", 4830000)])
    s = piece_state(b, g, D_ID, "L", WED_NOON)
    assert s["code"] == "UNKNOWN" and "Peel Region" in s["rule"]["t"]
    assert piece_state(b, g, D_ID + 1, "L", WED_NOON)["code"] == "NOT_CITY"
    assert not (g.cid == D_ID + 2).any()


def test_unconfirmed_city_is_unknown_with_reported_text():
    b, g = build([("MAIN STREET", "Local / Street", "Town of Ajax", "ajax", "ajax", 4860000)])
    s = piece_state(b, g, D_ID, "L", WED_NOON)
    assert s["code"] == "UNKNOWN" and "Reported" in s["rule"]["t"]


def test_side_outside_gtha_has_no_curb():
    b, g = build([("TOWNLINE", "Local / Street", "City of Mississauga", "mississauga", "", 4830000)])
    assert set(g.side) == {"L"}


def test_oakville_north_of_dundas_year_round():
    b, g = build([("DUNDAS STREET WEST", "Arterial", "Town of Oakville", "oakville", "oakville", 4815000),
                  ("NORTH ST", "Local / Street", "Town of Oakville", "oakville", "oakville", 4816000),
                  ("SOUTH ST", "Local / Street", "Town of Oakville", "oakville", "oakville", 4814000)])
    # synthetic Dundas only spans one segment's eastings: extend it so both streets are inside its range
    b2 = D.Builder(b.roads)
    b2.roads.loc[D_ID, "geometry"] = LineString([(599000, 4815000), (602000, 4815000)])
    g = b2.assemble()
    assert piece_state(b2, g, D_ID + 1, "L", JUL_3AM)["code"] == "NO_PARKING"
    assert piece_state(b2, g, D_ID + 2, "L", JUL_3AM)["code"] == "FREE"
    assert piece_state(b2, g, D_ID + 2, "L", WED_3AM)["code"] == "NO_PARKING"


def test_every_configured_city_has_rules():
    for key, d in D.CFG["defaults"].items():
        rules = D.city_rules(key, d)
        assert rules and all(r["src"] and r["t"] for r, _ in rules)
        assert all(s.startswith("http") or s.startswith("By-law") for s in d["src"])


def test_divided_road_median_sides_dropped():
    rows = [dict(name="BIG PARKWAY", **{"class": "Arterial"}, jurisdiction="City of Brampton", muni_l="brampton",
                 muni_r="brampton", length_m=100.0, flow="Positive"),
            dict(name="BIG PARKWAY", **{"class": "Arterial"}, jurisdiction="City of Brampton", muni_l="brampton",
                 muni_r="brampton", length_m=100.0, flow="Positive"),
            dict(name="ONE WAY ST", **{"class": "Local / Street"}, jurisdiction="City of Brampton", muni_l="brampton",
                 muni_r="brampton", length_m=100.0, flow="Positive")]
    geoms = [LineString([(600000, 4830000), (600100, 4830000)]),       # eastbound, south carriageway
             LineString([(600100, 4830030), (600000, 4830030)]),       # westbound, north carriageway
             LineString([(601000, 4830000), (601100, 4830000)])]       # an ordinary one-way street
    r = gpd.GeoDataFrame(rows, geometry=geoms, crs=2952, index=[D_ID, D_ID + 1, D_ID + 2])
    med = D.median_sides(r)
    assert med == {(D_ID, "L"), (D_ID + 1, "L")}
    g = D.Builder(r).assemble()
    assert set(map(tuple, g[["cid", "side"]].values)) == {(D_ID, "R"), (D_ID + 1, "R"), (D_ID + 2, "L"), (D_ID + 2, "R")}
