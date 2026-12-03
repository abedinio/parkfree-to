"""Priority engine (pipeline/engine.py mirrors web/engine.js)."""
import datetime as dt

from pipeline.engine import free_until, is_holiday, state
from pipeline.timeparse import parse

T = dt.datetime


def rule(code, text, **kw):
    w, ok = parse(text)
    assert ok
    return {"c": code, "w": w, **kw}


RUSH = rule("NO_STOPPING", "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays")
PAID = rule("PAID", "8:00 a.m. to 9:00 p.m. Mon. to Sat.; 1:00 p.m. to 9:00 p.m. Sun.", fee=450, mx=180)
LIMIT1H = rule("FREE_LIMIT", "8:00 a.m. to 6:00 p.m., Mon. to Sat.", mx=60)
PERMIT = rule("PERMIT", "12:01 a.m. to 7:00 a.m.", area="12B")
NOPARK = rule("NO_PARKING", "Anytime")


def test_default_three_hours():
    s = state([], T(2026, 12, 1, 12))
    assert s["code"] == "FREE" and s["max"] == 180


def test_no_stopping_beats_paid():
    assert state([RUSH, PAID], T(2026, 12, 1, 8))["code"] == "NO_STOPPING"
    s = state([RUSH, PAID], T(2026, 12, 1, 11))
    assert s["code"] == "PAID" and s["fee"] == 450


def test_paid_with_time_limit_takes_min():
    s = state([PAID, LIMIT1H], T(2026, 12, 1, 11))
    assert s["code"] == "PAID" and s["max"] == 60


def test_signed_limit_free():
    s = state([LIMIT1H], T(2026, 12, 1, 11))
    assert s["code"] == "FREE" and s["max"] == 60
    assert state([LIMIT1H], T(2026, 12, 6, 11))["max"] == 180  # Sunday: default


def test_permit_beats_default_and_holder_exempt():
    assert state([PERMIT], T(2026, 12, 1, 3))["code"] == "PERMIT"
    assert state([PERMIT], T(2026, 12, 1, 3), permit_area="12B")["code"] == "FREE"
    assert state([PERMIT], T(2026, 12, 1, 3), permit_area="5A")["code"] == "PERMIT"
    assert state([PERMIT], T(2026, 12, 1, 12))["code"] == "FREE"


def test_permit_holder_still_obeys_no_parking():
    assert state([PERMIT, NOPARK], T(2026, 12, 1, 3), permit_area="12B")["code"] == "NO_PARKING"


def test_accessible_free_at_machines_but_not_no_stopping():
    assert state([PAID], T(2026, 12, 1, 11), accessible=True)["code"] == "FREE"
    assert state([RUSH, PAID], T(2026, 12, 1, 8), accessible=True)["code"] == "NO_STOPPING"


def test_rush_hour_off_on_holidays():
    assert is_holiday(dt.date(2026, 12, 25))
    assert state([RUSH], T(2026, 12, 25, 8))["code"] == "FREE"


def test_free_until_crosses_midnight():
    until, stay, s0 = free_until([PERMIT], T(2026, 12, 1, 22, 0))
    assert s0["code"] == "FREE"
    assert until == T(2026, 12, 2, 0, 15)  # first 15-min step inside 00:01-07:00
    assert stay == 135


def test_free_until_week_wrap():
    sun_only = rule("NO_PARKING", "Anytime, Sun.")
    until, _, _ = free_until([sun_only], T(2026, 12, 5, 20, 0))  # Saturday evening
    assert until == T(2026, 12, 6, 0, 0)


def test_free_until_respects_limit():
    until, stay, _ = free_until([RUSH], T(2026, 12, 1, 12, 0))
    assert until == T(2026, 12, 1, 16, 0) and stay == 180
