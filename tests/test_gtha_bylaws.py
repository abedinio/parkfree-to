"""GTHA by-law schedule helpers: time text, location text, limit exemptions."""
import datetime as dt

import pytest

from pipeline.engine import state
from pipeline.gtha.bylaws.common import canon_time, fix_location, fix_name, fix_side, words_ordinals
from pipeline.timeparse import parse


@pytest.mark.parametrize("raw,canon", [
    ("Anytime", "Anytime"),
    ("Monday - Friday 8:30 am - 3:30 pm September 1 to June 30",
     "8:30 a.m. to 3:30 p.m., Monday to Friday, September 1 to June 30"),
    ("9:00 am - 3:00 pm Monday/Friday", "9:00 a.m. to 3:00 p.m., Monday to Friday"),
    ("7:00 am – 9:00 am 4:00 pm – 6:00 pm Monday – Friday Holidays Exempted",
     "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Monday to Friday, except public holidays"),
    ("10a.m/5p.m Mon.-Sat. Holidays excepted", "10:00 a.m. to 5:00 p.m., Monday to Saturday, except public holidays"),
    ("9:00 am - 4:00 pm Monday - Friday September - June",
     "9:00 a.m. to 4:00 p.m., Monday to Friday, September 1 to June 30"),
    ("Thurs. to Sun. May 1 - Oct. 31", "Thursday to Sunday, May 1 to October 31"),
    ("9:p.m. - 6:a.m.", "9:00 p.m. to 6:00 a.m."),
])
def test_canon_time(raw, canon):
    text, ok = canon_time(raw)
    assert ok and text == canon and parse(text)[1]


@pytest.mark.parametrize("raw", ["Weird text here", "Anytime, Sundays excepted", "8.00 am - 6.00 pm Saturday, Sunday & Holidays"])
def test_canon_time_not_understood(raw):
    assert not canon_time(raw)[1]


def test_day_first_order_is_not_misread():
    w, _ = parse(canon_time("Monday - Friday 8:30 am - 3:30 pm")[0])
    assert w["w"] == [[31, 510, 930]]


def test_location_and_name_fixes():
    assert fix_name("Chase, The") == "The Chase"
    assert fix_name("Brentano Blvd") == "Brentano Boulevard"
    assert fix_location("Rena Road and the east limit of the roadway") == "Rena Road and the east limit"
    assert fix_location("Darcel Avenue & Goreway Drive") == "Darcel Avenue and Goreway Drive"
    assert fix_location("Entire Roadway") == "Entire length"
    assert fix_location("North limit of High Street to south limit of Queen Street") == "High Street to Queen Street"
    assert words_ordinals("10TH LINE WEST") == "tenth LINE WEST"
    assert fix_side("South, East") == "both" and fix_side("North (lay-bys excepted)") == "north"


def test_limit_exemption_replaces_general_limit():
    t = dt.datetime(2026, 12, 9, 20, 0)
    city = {"c": "FREE_LIMIT", "mx": 300, "w": {"w": [[127, 0, 1440]]}}
    ex = {"c": "FREE_LIMIT", "k": "limit_exemption", "mx": 900, "w": {"w": [[127, 1020, 1440], [127, 0, 480]]}}
    assert state([city, ex], t)["max"] == 900
    assert state([city, ex], dt.datetime(2026, 12, 9, 12, 0))["max"] == 300
