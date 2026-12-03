"""Spec section 8 validation cases, run against the compiled curbs (skipped if not built)."""
import datetime as dt
import json
from pathlib import Path

import pytest

from pipeline.engine import state

ROOT = Path(__file__).resolve().parent.parent
CURBS = ROOT / "data" / "work" / "curbs.parquet"
pytestmark = pytest.mark.skipif(not CURBS.exists(), reason="run `make compile` first")
T = dt.datetime


@pytest.fixture(scope="module")
def data():
    import geopandas as gpd
    g = gpd.read_parquet(CURBS)
    rules = json.load(open(ROOT / "data" / "work" / "rules.json"))
    pieces = [(row, [rules[int(x)] for x in row.r.split(",")] if row.r else []) for row in g.itertuples()]
    return pieces, rules


def find(pieces, pred, only=False):
    for row, rs in pieces:
        if rs and (all(pred(r) for r in rs) if only else any(pred(r) for r in rs)):
            return row, rs
    pytest.fail("no matching curb piece")


def test_bus_loading_zone_never_free(data):
    row, rs = find(data[0], lambda r: r.get("k") == "bus_loading" and r["w"]["w"] == [[127, 0, 1440]] and not r.get("eff", "") > "2026-12-03")
    for h in range(0, 24, 3):
        assert state(rs, T(2026, 12, 1, h))["code"] != "FREE", (row.street, h)


def test_rush_hour_no_stopping(data):
    text = "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri."
    row, rs = find(data[0], lambda r: r["c"] == "NO_STOPPING" and text in r["t"], only=True)
    assert state(rs, T(2026, 12, 1, 8))["code"] == "NO_STOPPING"      # Tue 08:00
    assert state(rs, T(2026, 12, 1, 11))["code"] == "FREE"            # Tue 11:00
    assert all(state(rs, T(2026, 12, 6, h))["code"] == "FREE" for h in range(24))  # Sunday


def test_north_york_winter(data):
    row, rs = find(data[0], lambda r: r.get("k") == "seasonal", only=True)
    assert row.muni == "NORTH YORK"
    assert state(rs, T(2027, 1, 15, 3))["code"] == "NO_PARKING"
    s = state(rs, T(2026, 7, 15, 3))
    assert s["code"] == "FREE" and s["max"] == 180


def test_hydrant_gap(data):
    row, rs = find(data[0], lambda r: r.get("k") == "hydrant", only=True)
    assert 4 <= row.b - row.a <= 6.1
    assert state(rs, T(2026, 12, 1, 12))["code"] == "UNUSABLE"


def test_permit_street(data):
    row, rs = find(data[0], lambda r: r["c"] == "PERMIT", only=True)
    area = next(r["area"] for r in rs if r["c"] == "PERMIT")
    assert state(rs, T(2026, 12, 1, 3))["code"] == "PERMIT"
    assert state(rs, T(2026, 12, 1, 3), permit_area=area)["code"] == "FREE"


def test_paid_block(data):
    row, rs = find(data[0], lambda r: r["c"] == "PAID" and "9:00 p.m." in r["t"] and r.get("fee"), only=True)
    paid = next(r for r in rs if r["c"] == "PAID")
    s = state(rs, T(2026, 12, 1, 14))
    assert s["code"] == "PAID" and s["fee"] == paid["fee"]
    assert state(rs, T(2026, 12, 1, 22))["code"] == "FREE"
