"""Locator fixes from the free-fallback diagnosis (docs/free_fallback_diagnosis.md), on a synthetic network.

    Lake Shore Blvd W runs east along y=0: two-way from x=0 to 300, then divided: westbound line y=0 and
    eastbound line y=-50 from x=300 to 600. Lake Shore Blvd E continues from x=600 to 900 (node at x=750).
    The Esplanade (x=150) and Bathurst St (x=450) go north; Mitchell Ave goes south from x=900.
    Ookwemin St ends 55 m south of Lake Shore Blvd E at x=750 (a T with a gap). Parallel Rd runs 55 m north of
    Lake Shore Blvd W and passes by without ending. The Humber River crosses at x=50.
    King St W (0..200) and King St E (200..400) at y=500; Spadina Ave and Parliament St cross at their ends.
"""
import geopandas as gpd
import pytest
from shapely.geometry import LineString

from pipeline.locate import Locator, split_location
from pipeline.streets import Network


def make_net():
    rows = []

    def add(cid, name, a, b, pa, pb, oneway=0):
        g = LineString([pa, pb])
        rows.append(dict(CENTRELINE_ID=cid, name=name, LINEAR_NAME_FULL=name.title(), LINEAR_NAME_FULL_LEGAL=name.title(),
                         FROM_INTERSECTION_ID=a, TO_INTERSECTION_ID=b, FEATURE_CODE_DESC="Major Arterial",
                         ONEWAY_DIR_CODE=oneway, muni="TORONTO", parkable=True, length_m=g.length, geometry=g))

    W = "lake shore boulevard west"
    add(1, W, 1, 2, (0, 0), (150, 0))
    add(2, W, 2, 3, (150, 0), (300, 0))
    add(3, W, 3, 4, (300, 0), (450, 0), oneway=-1)        # westbound carriageway
    add(4, W, 4, 5, (450, 0), (600, 0), oneway=-1)
    add(13, W, 13, 14, (300, -50), (450, -50), oneway=1)  # eastbound carriageway, 50 m south
    add(14, W, 14, 15, (450, -50), (600, -50), oneway=1)
    add(5, "lake shore boulevard east", 5, 7, (600, 0), (750, 0))
    add(6, "lake shore boulevard east", 7, 6, (750, 0), (900, 0))
    add(20, "the esplanade", 2, 30, (150, 0), (150, 200))
    add(21, "bathurst street", 4, 31, (450, 0), (450, 200))
    add(22, "mitchell avenue", 6, 32, (900, 0), (900, -200))
    add(23, "ookwemin street", 33, 34, (750, -55), (750, -200))
    add(24, "parallel road", 40, 41, (0, 55), (150, 55))
    add(25, "parallel road", 41, 42, (150, 55), (300, 55))
    add(30, "king street west", 50, 51, (0, 500), (200, 500))
    add(31, "king street east", 51, 52, (200, 500), (400, 500))
    add(32, "spadina avenue", 50, 53, (0, 500), (0, 700))
    add(33, "parliament street", 52, 54, (400, 500), (400, 700))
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
    return Locator(make_net(), features={"humber river": LineString([(50, -100), (50, 100)])})


def total(r):
    return round(sum(p[3] - p[2] for p in r.pieces), 1)


def ids(r):
    return {p[0] for p in r.pieces}


def test_the_is_part_of_the_name(loc):
    """'The Esplanade' was looked up as 'Esplanade' and never found."""
    r = loc.locate("Lake Shore Boulevard West", "The Esplanade and a point 100 metres east", "North")
    assert r.reason == "" and total(r) == 100


def test_reference_without_street_type(loc):
    """'Bathurst' (no 'Street') and abbreviations ('Mitchell Ave')."""
    r = loc.locate("Lake Shore Boulevard West", "A point 10 metres east of The Esplanade and Bathurst", "South")
    assert r.pieces and {1, 2, 3} & ids(r) == {2, 3}
    r = loc.locate("Lake Shore Boulevard East", "Mitchell Ave and a point 50 metres west", "North")
    assert total(r) == 50


def test_name_without_direction_means_both_parts(loc):
    """'King Street' (no West/East) covers King St W and King St E."""
    r = loc.locate("King Street", "Spadina Avenue and Parliament Street", "North")
    assert ids(r) == {30, 31} and total(r) == 400


def test_roadway_qualifier_and_river(loc):
    """'Lake Shore Boulevard (westbound)': the whole street (W + E); 'Humber River' is where it crosses the river."""
    r = loc.locate("Lake Shore Boulevard (westbound)", "Humber River and The Esplanade", "North")
    assert r.reason == "" and total(r) == 100 and ids(r) == {1}


def test_cross_street_that_stops_short(loc):
    """Ookwemin St ends 55 m short of Lake Shore Blvd E: snapped (medium confidence)."""
    r = loc.locate("Lake Shore Boulevard East", "Ookwemin Street and Mitchell Avenue", "South")
    assert total(r) == 150 and r.confidence == "medium"


def test_street_passing_by_is_not_snapped(loc):
    """Parallel Rd passes 55 m away without ending there: no snap beyond 40 m."""
    r = loc.locate("Lake Shore Boulevard West", "Parallel Road and Bathurst Street", "North")
    assert not r.pieces


def test_divided_street_covers_both_carriageways(loc):
    """The path follows the westbound line only; the eastbound line alongside is added, clipped to the stretch."""
    r = loc.locate("Lake Shore Boulevard West", "The Esplanade and Bathurst Street", "Both")
    assert {2, 3, 13} <= ids(r) and 14 not in ids(r)
    e13 = [p for p in r.pieces if p[0] == 13]
    assert e13 and min(p[2] for p in e13) == 0.0


def test_split_location():
    assert split_location("Harbord Street to Sussex Street") == ["Harbord Street", "Sussex Street"]
    assert split_location("Brant Street to 107 metres west of Spadina Avenue") == \
        ["Brant Street", "a point 107 metres west of Spadina Avenue"]
    assert split_location("A point 41.8 metres north of Queens Quay West and point 44 metres further north")[1] == \
        "point 44 metres further north"
    assert split_location("A point 31 metres north of Wellington Street West and a point 27.5 metres further")[1] == \
        "a point 27.5 metres further north"
    assert split_location("Brant Street a point 33 metres west") == ["Brant Street", "a point 33 metres west"]


def test_typos_in_location(loc):
    r = loc.locate("Lake Shore Boulevard West",
                   "Betwwen a point 10 metres east of The Esplanade and a point 20 mtres furhter east", "North")
    assert total(r) == 20
    r = loc.locate("Lake Shore Boulevard West", "A point 10 east of The Esplanade and a point 20 metres further", "North")
    assert total(r) == 20
    r = loc.locate("Lake Shore Boulevard West", "The Esplanade and and Bathurst Street", "North")
    assert r.pieces
