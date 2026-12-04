"""Signs read from street photos: text clean-up, classification, and the build's gap-only rule."""
from collections import Counter, defaultdict
from types import SimpleNamespace

import geopandas as gpd
import pytest
from shapely.geometry import LineString

pytest.importorskip("mapbox_vector_tile")

from pipeline import compile as C  # noqa: E402
from pipeline import streets  # noqa: E402
from pipeline.signread import read  # noqa: E402
from pipeline.timeparse import parse  # noqa: E402


def test_normalise_times():
    t = read.normalise("730AM - 630PM\nMON - FRI")
    assert read.times_text(t) == "7:30AM - 6:30PM MON - FRI"
    assert parse(read.times_text(t)) == ({"w": [[31, 450, 1110]], "md": None, "m": None, "dom": None, "dr": None,
                                          "xh": 0, "hs": 0}, True)
    assert read.times_text(read.normalise("7 a.m. - 9 a.m.")) == "7AM - 9AM"
    assert read.times_text(read.normalise("NO STOPPING ANYTIME")) == "Anytime"
    assert read.times_text(read.normalise("MAXIMUM 40")) is None
    assert read.max_minutes(read.normalise("2 HR PARKING")) == 120


def col(red=0.0, green=0.0, orange=0.0, yellow=0.0, aspect=1.0):
    return {"red": red, "green": green, "orange": orange, "yellow": yellow, "aspect": aspect}


@pytest.mark.parametrize("text,value,c,code", [
    ("PERMIT PARKING ONLY", "object--traffic-sign--front", col(), "PERMIT"),
    ("NO STOPPING 7AM-9AM", "object--traffic-sign--front", col(red=0.1), "NO_STOPPING"),
    ("NO STANDING LOADING ZONE", "object--traffic-sign--front", col(), "NO_STANDING"),
    ("1 HR 8AM - 6PM", "object--traffic-sign--front", col(green=0.1), "FREE_LIMIT"),
    ("PAY HERE $", "object--traffic-sign--front", col(), "PAID"),
    ("", "regulatory--no-stopping--g1", col(), "NO_STOPPING"),
    ("", "object--traffic-sign--front", col(red=0.12), "CHECK"),            # red ring, symbol not read
    ("MAXIMUM 40", "object--traffic-sign--front", col(), None),              # speed limit
    ("", "object--traffic-sign--front", col(red=0.6), None),                 # solid red: no entry / stop
    ("", "object--traffic-sign--front", col(orange=0.4), None),              # construction
    ("", "object--traffic-sign--front", col(yellow=0.4), None),              # warning
    ("College St", "object--traffic-sign--front", col(aspect=4), None),      # street-name blade
    ("7AM - 9AM MON - FRI", "object--traffic-sign--front", col(), "TAB"),
])
def test_classify(text, value, c, code):
    assert read.classify(text, value, c)["code"] == code


def test_times_plate_joins_sign_above():
    sign = {"image_id": "1", "code": "NO_PARKING", "times": None, "box": [0.5, 0.40, 0.52, 0.44], "why": "", "text": "P"}
    tab = {"image_id": "1", "code": "TAB", "times": "7AM - 9AM", "box": [0.5, 0.445, 0.52, 0.46], "why": "", "text": "7AM - 9AM"}
    far = {"image_id": "1", "code": "TAB", "times": "1PM - 2PM", "box": [0.8, 0.445, 0.82, 0.46], "why": "", "text": ""}
    out = read.join_tabs([sign, far, tab])
    assert out == [sign] and sign["times"] == "7AM - 9AM"


# ------------------------------------------------------------------ build: confirmed signs fill no-rule curbs only
def builder(tmp_path, rows):
    p = tmp_path / "curb_overrides.csv"
    p.write_text("cid,side,a,b,code,times,max_hours,text,source,source_date,credit,sign_id,note\n" + "".join(rows))
    e = gpd.GeoDataFrame({"parkable": [True, True], "length_m": [100.0, 100.0],
                          "LINEAR_NAME_FULL_LEGAL": ["A Street", "B Street"], "LINEAR_NAME_FULL": ["A St", "B St"],
                          "muni": ["TORONTO", "TORONTO"], "FEATURE_CODE_DESC": ["Major Arterial", "Local"],
                          "geometry": [LineString([(0, 0), (100, 0)]), LineString([(0, 50), (100, 50)])]},
                         index=[1, 2], crs=streets.CRS_M)
    b = C.Builder.__new__(C.Builder)
    b.net = SimpleNamespace(edges=e)
    b.rules, b.intervals, b.stats = [], defaultdict(list), defaultdict(Counter)
    # by-law No Parking on cid 2 L; hydrant point rule on cid 1 R
    b.add_rule({"c": "NO_PARKING", "k": None, "src": "by-law", "w": C.ALWAYS}, [(2, "L", 0, 100)])
    b.add_rule({"c": "UNUSABLE", "k": "hydrant", "src": "h", "w": C.ALWAYS}, [(1, "R", 40, 46)])
    orig = b.sign_overrides
    b.sign_overrides = lambda path=None: orig(p)
    return b


def test_signs_fill_gaps_only(tmp_path):
    b = builder(tmp_path, [
        "1,L,,,NO_STOPPING,7:30AM - 6:30PM MON - FRI,,No stopping,https://www.mapillary.com/app/?pKey=1,2024-06-01,alice,s1,\n",
        "1,R,,,NO_PARKING,,,,https://www.mapillary.com/app/?pKey=2,2024-06-01,bob,s2,\n",
        "2,L,,,FREE_LIMIT,8AM - 6PM,2,,https://www.mapillary.com/app/?pKey=3,2024-06-01,carol,s3,\n",
        "2,R,,,NO_STOPPING,25 o'clock,,,x,2024-06-01,,s4,\n",
    ])
    g = b.assemble()
    rules = {r["id"]: r for r in b.rules}
    codes = {(c, s, a): sorted(rules[int(i)]["c"] for i in r.split(",")) if r else []
             for c, s, a, r in zip(g.cid, g.side, g.a, g.r)}
    assert codes[(1, "L", 0.0)] == ["NO_STOPPING"]                       # arterial with no rule: sign replaces Unknown
    assert codes[(1, "R", 0.0)] == ["NO_PARKING"]                        # only a hydrant: still a gap
    assert codes[(1, "R", 40.0)] == ["NO_PARKING", "UNUSABLE"]
    assert codes[(2, "L", 0.0)] == ["NO_PARKING"]                        # by-law wins, sign ignored
    assert codes[(2, "R", 0.0)] == []                                    # bad times: row skipped
    s = next(r for r in b.rules if r.get("k") == "sign_photo" and r["c"] == "NO_STOPPING")
    assert s["w"]["w"] == [[31, 450, 1110]] and "alice" in s["src"] and "CC BY-SA" in s["src"]
    assert b.stats["sign_override"]["skipped: times not understood"] == 1
    assert b.stats["sign_override"]["metres not used (by-law rule present)"] == 100
