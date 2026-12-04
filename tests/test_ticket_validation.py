"""Ticket validation on synthetic fixtures: geocoder forms, codebook, outcome ladder, weighting, bootstrap,
permutation control. Runs in seconds without the built data.

Grid (metres): Main St runs west->east, edges 10 (x 0-100), 11 (100-200), 12 (200-300), crossing A..D Ave at
x = 0, 100, 200, 300 (nodes 1-4). Avenues: north legs 100-103 (node -> north), south legs 200-203 (pointing north).
"""
import datetime as dt
import random
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString

from pipeline import engine
from pipeline.validation import codebook, controls
from pipeline.validation import evaluate as E
from pipeline.validation.geocode import Geocoder, canon, form_of, split_address

FIX = Path(__file__).parent / "fixtures" / "tickets_sample.csv"
TUE = dt.datetime(2025, 3, 4)          # a Tuesday, not a holiday


def grid():
    rows = []

    def add(cid, name, a, b, pa, pb):
        g = LineString([pa, pb])
        rows.append(dict(CENTRELINE_ID=cid, LINEAR_NAME_FULL=name, FROM_INTERSECTION_ID=a, TO_INTERSECTION_ID=b,
                         FEATURE_CODE_DESC="Local", muni="TORONTO", geometry=g))
    xs = [0, 100, 200, 300]
    for i in range(3):
        add(10 + i, "Main St", 1 + i, 2 + i, (xs[i], 0), (xs[i + 1], 0))
    for i, n in enumerate(["A Ave", "B Ave", "C Ave", "D Ave"]):
        add(100 + i, n, 1 + i, 50 + i, (xs[i], 0), (xs[i], 150))
        add(200 + i, n, 60 + i, 1 + i, (xs[i], -150), (xs[i], 0))
    return gpd.GeoDataFrame(rows, geometry="geometry").set_index("CENTRELINE_ID", drop=False)


@pytest.fixture(scope="module")
def geo():
    addr = pd.DataFrame([
        dict(number="50", street="Main St", cid=10, x=50.0, y=15.0, ward="W1", city_side="L"),
        dict(number="151", street="Main St", cid=11, x=150.0, y=-15.0, ward="W1", city_side="R"),
        dict(number="10", street="B Ave", cid=101, x=110.0, y=40.0, ward="W2", city_side="R"),
    ])
    return Geocoder(grid(), addr)


# ---------------------------------------------------------------- names and numbers
def test_street_name_normalisation():
    assert canon("ST CLAIR AVE W") == "saint clair avenue west"
    assert canon("St. Clair Avenue West") == "saint clair avenue west"
    assert canon("WELLINGTON ST E") == canon("Wellington Street East")
    assert canon("THE QUEENSWAY") == "the queensway"
    assert canon("Lake Shore Blvd W") == "lake shore boulevard west"


def test_address_numbers():
    assert split_address("219-221 OSSINGTON AVE") == ("219", 219, "OSSINGTON AVE")      # range keeps the first
    assert split_address("12-345 MAIN ST") == ("345", 345, "MAIN ST")                   # unit-number keeps the number
    assert split_address("REAR 50 MAIN ST")[:2] == ("50", 50)
    assert split_address("219A OSSINGTON AVE")[:2] == ("219A", 219)
    assert split_address("MAIN ST") == (None, None, "MAIN ST")


# ---------------------------------------------------------------- geocoder, every form
def test_fixture_forms(geo):
    t = pd.read_csv(FIX, dtype=str).fillna("")
    for r in t.itertuples():
        args = (r.location1, r.location2, r.location3, r.location4)
        if r.expect_fail:
            with pytest.raises(Exception) as e:
                geo.one(*args)
            assert str(e.value) == r.expect_fail, r.tag_number_masked
            continue
        p, _ = geo.one(*args)
        assert p.form == r.expect_form, r.tag_number_masked
        if r.expect_cid:
            assert p.cid == int(r.expect_cid), r.tag_number_masked
        assert (p.side or "") == r.expect_side, r.tag_number_masked


def test_side_sources_and_windows(geo):
    p, _ = geo.one("OPP", "50 MAIN ST", "", "")
    assert p.side == "R" and p.side_source == "opposite" and p.addr_side == "L"
    p, _ = geo.one("S/S", "50 MAIN ST", "", "")
    assert p.side_source == "explicit" and p.addr_side == "L"            # stated side disagrees with the address side
    p, _ = geo.one("NR", "54 MAIN ST", "", "")
    assert p.geo_conf == "medium" and abs(p.m - 50) < 1                  # nearest same-parity number
    p, _ = geo.one("S/S", "MAIN ST", "E/O", "B AVE")
    assert (p.m, p.pos_precision_m, p.geo_conf) == (30.0, 20.0, "low")   # 10-50 m east of B Ave
    p, _ = geo.one("N/S", "MAIN ST", "W/O", "C AVE")
    assert p.m == 70.0                                                    # 10-50 m west of C Ave, measured from x=100
    p, _ = geo.one("AT", "MAIN ST", "AND", "B AVE")
    assert p.side is None and p.cid in (10, 11) and p.m in (0.0, 100.0)


def test_address_side_matches_city_side(geo):
    assert geo.side_check() == {"points": 3, "agree": 1.0}


def test_form_of():
    assert form_of("NR", "1 MAIN ST", "", "") == "address"
    assert form_of("S/S", "MAIN ST", "E/O", "B AVE") == "side_offset"
    assert form_of("R/O", "1 MAIN ST", "", "") == "rear_of_address"
    assert form_of("AT", "MAIN ST", "AND", "B AVE") == "intersection"


# ---------------------------------------------------------------- codebook
def test_codebook_mapping():
    e = codebook.lookup("PARK-SIGNED HWY-PROHIBIT DY/TM")
    assert (e["family"], e["expected"], e["sign"]) == ("signed_prohibition", "NO_PARKING", True)
    assert codebook.lookup("stop-signed  hwy-prohibit tm/dy")["expected"] == "NO_STOPPING"    # normalised
    assert codebook.lookup('"PARK-SIGNED HWY-""T"" INTERSECTN"')["family"] == "out_of_scope"   # quoted variant
    assert codebook.lookup("MOBILE ZONE - REQ FEE NOT PAID")["family"] == "paid"
    assert codebook.lookup("PARK MACHINE-FAIL TO ACTIVATE")["family"] == "paid"             # code 208, old wording
    assert codebook.lookup("PARK-FAIL TO ACTIVATE MACHINE")["family"] == "out_of_scope"     # code 313, lots
    assert codebook.lookup("PARK - LONGER THAN 3 HOURS")["family"] == "time_limit"
    assert codebook.lookup("SOMETHING NEW")["family"] == "out_of_scope"
    for x in codebook.entries():
        assert x["family"] == "out_of_scope" or x["expected"] in codebook.STATES
    assert codebook.families()["time_limit"] == ["FREE", "PAID"]


# ---------------------------------------------------------------- the outcome ladder
ALWAYS = {"w": [[127, 0, 1440]], "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0}
RULES = [
    {"c": "NO_STOPPING", "w": {**ALWAYS, "w": [[31, 420, 540]]}},                    # 0: Mon-Fri 7-9 am
    {"c": "PAID", "k": "machine", "w": {**ALWAYS, "w": [[127, 480, 1260]]}},          # 1: 8 am - 9 pm
    {"c": "UNUSABLE", "k": "hydrant", "w": ALWAYS},                                  # 2
    {"c": "UNKNOWN", "w": ALWAYS},                                                   # 3
    {"c": "NO_PARKING", "w": ALWAYS},                                                # 4
    {"c": "NO_STOPPING", "w": ALWAYS},                                               # 5
]
for i, r in enumerate(RULES):
    r["id"] = i
CURBS = pd.DataFrame([
    (10, "L", 0, 100, "0"), (10, "R", 0, 100, ""),
    (11, "L", 0, 100, "1"), (11, "R", 0, 100, ""),
    (12, "L", 0, 40, ""), (12, "L", 40, 46, "2"), (12, "L", 46, 100, ""), (12, "R", 0, 100, "3"),
    (13, "L", 0, 60, ""), (13, "L", 60, 100, "4"), (13, "R", 0, 100, ""),
    (14, "L", 0, 100, ""), (14, "R", 0, 100, ""),
    (15, "L", 0, 100, "5"), (15, "R", 0, 100, "5"),
], columns=["cid", "side", "a", "b", "r"])


@pytest.fixture(scope="module")
def model():
    return E.Model.from_frame(CURBS, RULES)


def tickets(rows):
    """rows: (descr, cid, side, m, datetime)"""
    df = pd.DataFrame(rows, columns=["descr", "cid", "side", "m", "ts"])
    e = df.descr.map(codebook.lookup)
    df["entry"] = e.map(lambda x: x["id"])
    df["family"] = e.map(lambda x: x["family"])
    df["pos_precision_m"] = 0.0
    df["form"] = "address"
    return df


SIGN, NOSTOP, PAID, HYD, OVER = ("PARK-SIGNED HWY-PROHIBIT DY/TM", "STOP-SIGNED HWY-PROHIBIT TM/DY",
                                 "PARK MACHINE-REQD FEE NOT PAID", "PARK-WITHIN 3M OF FIRE HYDRANT",
                                 "PARK - LONGER THAN 3 HOURS")
CASES = [
    (NOSTOP, 10, "L", 50, TUE.replace(hour=8), "AGREE"),
    (NOSTOP, 10, "R", 50, TUE.replace(hour=8), "AGREE_OTHER_SIDE"),
    (NOSTOP, 10, "L", 50, TUE.replace(hour=9, minute=30), "NEAR_MISS_TIME"),       # window ended 30 min earlier
    (NOSTOP, 10, "L", 50, TUE.replace(day=8, hour=8), "NEAR_MISS_TIME"),           # Saturday: same time on weekdays
    (SIGN, 13, "L", 20, TUE.replace(hour=12), "NEAR_MISS_POSITION"),               # NO_PARKING starts 40 m away
    (SIGN, 11, "L", 50, TUE.replace(hour=10), "TYPE_MISMATCH"),                    # paid curb
    (SIGN, 12, "L", 90, TUE.replace(hour=10), "MODEL_UNKNOWN"),
    (SIGN, 14, "L", 50, TUE.replace(hour=10), "MISSING_RULE"),
    (SIGN, 99, "L", 50, TUE.replace(hour=10), "NO_CURB"),
    (HYD, 12, "L", 43, TUE.replace(hour=10), "AGREE"),
    (HYD, 14, "L", 43, TUE.replace(hour=10), "MISSING_RULE"),
    (PAID, 11, "L", 50, TUE.replace(hour=10), "AGREE"),
    (PAID, 11, "L", 50, TUE.replace(hour=21, minute=30), "NEAR_MISS_TIME"),       # paid until 9 pm
    (OVER, 14, "R", 50, TUE.replace(hour=10), "AGREE"),                             # free curb, 3-hour limit
    (OVER, 15, "L", 50, TUE.replace(hour=10), "TYPE_MISMATCH"),                     # no stopping: can't park at all
]


def test_every_outcome(model):
    t = tickets([c[:5] for c in CASES])
    T = E.ticket_arrays(t, model)
    fa, en = E.fam_agree_and_entries()
    out = E.evaluate(T, model, E.Settings(tol=15), fa, en)
    got = [E.OUTCOMES[o] for o in out["outcome"]]
    assert got == [c[5] for c in CASES]
    assert out["exact"][0]                                       # NO_STOPPING ticket on a NO_STOPPING curb: exact
    assert model.labels[out["strict_state"][5]] == "PAID"


def test_tolerance_turns_near_miss_into_agreement(model):
    t = tickets([(SIGN, 13, "L", 20, TUE.replace(hour=12))])
    fa, en = E.fam_agree_and_entries()
    T = E.ticket_arrays(t, model)
    assert E.OUTCOMES[E.evaluate(T, model, E.Settings(tol=40), fa, en)["outcome"][0]] == "AGREE"


def test_profiles_match_engine():
    """The cached 15-minute profiles give exactly what engine.state gives at the slot's minute."""
    rules = [{"c": "NO_PARKING", "w": {**ALWAYS, "w": [[31, 1, 420]], "md": [1201, 331]}},
             {"c": "PAID", "w": {**ALWAYS, "w": [[127, 480, 1110]], "xh": 1}},
             {"c": "NO_STOPPING", "w": {**ALWAYS, "w": [[64, 600, 960]], "hs": 1}},
             {"c": "FREE_LIMIT", "mx": 60, "w": {**ALWAYS, "w": [[31, 540, 1080]]}, "eff": "2024-06-01"}]
    for i, r in enumerate(rules):
        r["id"] = i
    cur = pd.DataFrame([(1, "L", 0, 10, "0,1,2,3"), (1, "R", 0, 10, "1,3"), (2, "L", 0, 10, "2")],
                       columns=["cid", "side", "a", "b", "r"])
    m = E.Model.from_frame(cur, rules)
    rng = random.Random(4)
    for _ in range(400):
        p = rng.randrange(3)
        day = m.d0 + dt.timedelta(rng.randrange(m.nd))
        slot = rng.randrange(96)
        t = dt.datetime(day.year, day.month, day.day) + dt.timedelta(minutes=15 * slot + 1)
        got = m.labels[m.lookup(np.array([m.rs[p]]), np.array([(day - m.d0).days]), np.array([slot]))[0]]
        want = engine.state(m.rs_rules[m.rs[p]], t)["code"]
        assert got.split("/")[0] == want, (p, t)


# ---------------------------------------------------------------- weighting and uncertainty
def test_curb_day_weights():
    w = E.curb_day_weights(np.array([1, 1, 1, 2]), np.array([0, 0, 1, 0]), np.array([0, 0, 0, 0]))
    assert list(w) == [0.5, 0.5, 1.0, 1.0]
    # three tickets on one curb-day count as much as one ticket on another
    miss = np.array([1, 1, 0, 0])
    assert (w * miss).sum() / w.sum() == pytest.approx(1 / 3)


def test_bootstrap_known_answer():
    # every cluster has the same rate 0.3, so every resample does too
    cl = np.repeat(np.arange(50), 10)
    num = np.tile([1, 1, 1, 0, 0, 0, 0, 0, 0, 0], 50).astype(float)
    est, _ = E.bootstrap(cl, {"r": (num, np.ones(500))}, B=200)
    assert est["r"] == pytest.approx((0.3, 0.3, 0.3))
    # half the clusters at 0, half at 1: estimate 0.5, CI about 0.5 +- 1.96 * sqrt(.25 / 50)
    num = (cl % 2).astype(float)
    e, lo, hi = E.bootstrap(cl, {"r": (num, np.ones(500))}, B=2000, seed=1)[0]["r"]
    assert e == 0.5 and 0.33 < lo < 0.42 and 0.58 < hi < 0.67


def test_permutation_control_without_lift(model):
    """On a curb that is no-stopping at all times, shuffling times can't change agreement: lift is exactly 1."""
    rng = np.random.default_rng(0)
    rows = [(NOSTOP, 15, "L", float(rng.uniform(5, 95)), TUE + dt.timedelta(hours=int(h))) for h in rng.integers(0, 24 * 30, 300)]
    rows += [(NOSTOP, 14, "L", 50.0, TUE + dt.timedelta(hours=int(h))) for h in rng.integers(0, 24 * 30, 100)]
    t = tickets(rows)
    T = E.ticket_arrays(t, model)
    fa, en = E.fam_agree_and_entries()
    groups = (T["cid"] == 15).astype(int)              # keep each curb's tickets in their own group
    res = controls.run(T, groups, model, E.Settings(tol=15), fa, en, T["cid"], permutations=3, sample=400, B=100,
                       families=("signed_prohibition",))
    tl = res["families"]["signed_prohibition"]["time"]
    assert tl["lift"] == pytest.approx(1.0) and tl["lift_ci"][0] <= 1 <= tl["lift_ci"][1] + 1e-9
    assert not tl["passes"]


def test_permute_within_keeps_groups():
    g = np.array([0, 0, 1, 1, 1, 2])
    p = controls.permute_within(g, np.random.default_rng(1))
    assert (g[p] == g).all() and sorted(p) == list(range(6))


def test_offset_window_ignores_sliver_of_intersection_buffer():
    """A 10-50 m offset window overlaps the 14 m intersection buffer by 4 m: less than a car, so it doesn't count."""
    rules = [{"c": "UNUSABLE", "k": "intersection", "w": ALWAYS, "id": 0}]
    cur = pd.DataFrame([(20, "L", 0, 14, "0"), (20, "L", 14, 100, ""), (20, "R", 0, 14, "0"), (20, "R", 14, 100, "")],
                       columns=["cid", "side", "a", "b", "r"])
    m = E.Model.from_frame(cur, rules)
    t = tickets([(SIGN, 20, "R", 30.0, TUE.replace(hour=10)), (SIGN, 20, "R", 12.0, TUE.replace(hour=10))])
    t["form"] = ["side_offset", "address"]
    t["pos_precision_m"] = [20.0, 0.0]
    fa, en = E.fam_agree_and_entries()
    out = E.evaluate(E.ticket_arrays(t, m), m, E.Settings(tol=15), fa, en)["outcome"]
    assert [E.OUTCOMES[o] for o in out] == ["MISSING_RULE", "TYPE_MISMATCH"]
