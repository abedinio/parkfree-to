"""Locator on a synthetic grid (EPSG:2952-like metres).

    Main St runs west->east from node 1 (x=0) to node 4 (x=300), crossing
    A Ave (x=0), B Ave (x=100), C Ave (x=200), D Ave (x=300). Diagonal St goes NE.
"""
import geopandas as gpd
import pytest
from shapely.geometry import LineString

from pipeline.locate import Locator
from pipeline.streets import Network, compass_side, sides_for


def make_net():
    rows = []
    def add(cid, name, a, b, pa, pb, cls="Local"):
        g = LineString([pa, pb])
        rows.append(dict(CENTRELINE_ID=cid, name=name, LINEAR_NAME_FULL=name.title(), LINEAR_NAME_FULL_LEGAL=name.title(),
                         FROM_INTERSECTION_ID=a, TO_INTERSECTION_ID=b, FEATURE_CODE_DESC=cls, ONEWAY_DIR_CODE=None,
                         muni="TORONTO", parkable=True, length_m=g.length, geometry=g))
    xs = [0, 100, 200, 300]
    for i in range(3):
        add(10 + i, "main street", 1 + i, 2 + i, (xs[i], 0), (xs[i + 1], 0))
    for i, n in enumerate(["a avenue", "b avenue", "c avenue", "d avenue"]):
        add(100 + i, n, 1 + i, 50 + i, (xs[i], 0), (xs[i], 150))           # north leg
        add(200 + i, n, 60 + i, 1 + i, (xs[i], -150), (xs[i], 0))          # south leg (pointing north)
    add(300, "diagonal street", 70, 71, (0, 0), (100, 100))
    edges = gpd.GeoDataFrame(rows, geometry="geometry").set_index("CENTRELINE_ID", drop=False)
    net = Network(edges=edges)
    for eid, nm in zip(edges.index, edges.name):
        net.name_index.setdefault(nm, []).append(int(eid))
    net._names = list(net.name_index)
    for eid, a, b, g in zip(edges.index, edges.FROM_INTERSECTION_ID, edges.TO_INTERSECTION_ID, edges.geometry):
        net.node_xy.setdefault(a, g.coords[0]); net.node_xy.setdefault(b, g.coords[-1])
        net.node_edges.setdefault(a, []).append(eid); net.node_edges.setdefault(b, []).append(eid)
    return net


@pytest.fixture(scope="module")
def loc():
    return Locator(make_net())


def total(r):
    return round(sum(p[3] - p[2] for p in r.pieces), 1)


def test_between_two_streets(loc):
    r = loc.locate("Main Street", "B Avenue and D Avenue", "North")
    assert r.confidence == "high"
    assert total(r) == 200
    assert {p[0] for p in r.pieces} == {11, 12}


def test_offset_further(loc):
    r = loc.locate("Main Street", "A point 30 metres east of B Avenue and a point 20 metres further east", "South")
    assert r.pieces == [(11, "R", 30.0, 50.0)]


def test_offset_from_street_endpoint(loc):
    r = loc.locate("Main Street", "C Avenue and a point 45 metres west", "North")
    assert r.pieces == [(11, "L", 55.0, 100.0)]


def test_offsets_with_two_references(loc):
    r = loc.locate("Main Street", "A point 10 metres east of A Avenue and a point 10 metres west of D Avenue", "both")
    assert total(r) == 2 * 280


def test_borrowed_reference(loc):
    r = loc.locate("Main Street", "A point 20 metres west and a point 20 metres east of C Avenue", "North")
    assert total(r) == 40


def test_walk_across_segments(loc):
    r = loc.locate("Main Street", "A Avenue and a point 150 metres east", "North")
    assert total(r) == 150 and {p[0] for p in r.pieces} == {10, 11}


def test_entire_length(loc):
    assert total(loc.locate("Main Street", None, "North")) == 300


def test_side_mapping_straight_and_diagonal():
    g = LineString([(0, 0), (100, 0)])          # eastbound: left is north
    assert sides_for(g, "North") == ["L"] and sides_for(g, "South") == ["R"]
    assert compass_side(g, "L") == "north"
    g2 = LineString([(0, 100), (0, 0)])         # southbound: left is east
    assert sides_for(g2, "East") == ["L"] and sides_for(g2, "West") == ["R"]
    d = LineString([(0, 0), (100, 100)])        # NE diagonal: left is NW
    assert sides_for(d, "North") == ["L"] and sides_for(d, "West") == ["L"] and sides_for(d, "East") == ["R"]


def test_unknown_street(loc):
    assert loc.locate("Nowhere Road", "A Avenue and B Avenue", "North").reason == "street_not_found"
