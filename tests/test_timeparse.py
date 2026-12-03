import datetime as dt

import pytest

from pipeline.timeparse import active, parse

MON, TUE, WED, THU, FRI, SAT, SUN = range(7)


def at(s, y=2026, m=12, d=1, h=0, mi=0, hol=False):
    """active? for a string at a given date (2026-12-01 is a Tuesday)."""
    w, ok = parse(s)
    assert ok, s
    return active(w, dt.datetime(y, m, d, h, mi), hol)


# real strings from Chapter 950/910, each must parse cleanly
REAL = [
    "Anytime", "All times", "8:00 a.m. to 6:00 p.m., Mon. to Fri.", "8:00 a.m. to 4:00 p.m., Mon. to Fri.",
    "8:00 a.m. to 6:00 p.m.", "2:00 a.m. to 6:00 a.m.",
    "Anytime, from Dec. 1 of one year to Mar. 31 of the next following year, inclusive",
    "4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays",
    "7:00 a.m. to 9:00 a.m., Mon. to Fri., except public holidays",
    "8:00 a.m. to 6:00 p.m., Mon. to Sat.",
    "First day to the 15th day of each month, from Apr. 1 to Nov. 30, inclusive",
    "16th day to the last day of each month, from Apr. 1 to Nov. 30, inclusive",
    "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays",
    "May, Jul., Sep. and Nov.", "Jan., Feb., Mar., Apr., Jun., Aug., Oct. and Dec.",
    "2:00 a.m. to 6:00 a.m., Nov. 1 to Apr. 30",
    "7:00 a.m. to 9:00 a.m., 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays",
    "7:00 a.m. to 9:00 p.m. from and including Mon., June 6, 2022 to and including Sun., June 12, 2022",
    "8:00 p.m. of one day to 8:00 a.m. of the next following day",
    "10:00 p.m. of one day to 7:00 a.m. of the next following day",
    "9:00 a.m. to 9:00 p.m. Mon. to Fri.; 8:00 a.m. to 9:00 p.m. Sat.; 1:00 p.m. to 9:00 p.m. Sun.",
    "8:00 a.m. to 4:00 p.m., Mon. to Fri.; 8:00 a.m. to 6:00 p.m., Sat.",
    "8:00 a.m. to 12:00 a.m., Mon. to Fri.; 8:00 a.m. to 9:00 p.m. Sat.; 1:00 p.m. to 9:00 p.m. Sun.",
    "Mon. to Sat.", "Sat. and Sun.", "12:00 a.m. to 6:00 a.m.",
    "8:00 a.m. to 6:00 p.m.,  except Sun. and public  holidays",
    "9:30 a.m. of one day to 7:30 a.m. of the next following day, Mon. to Fri.; anytime Sat., Sun. and public holidays",
    "Anytime, from June 12, 2026 to July 2, 2026, inclusive",
    "8:00 a.m. to 4:00 p.m., Mon. to Fri., except public holidays, from Sept. 1 of one year to June 30 of the next following year, inclusive",
    "Anytime (buses excepted)", "9:00 a.m. to 9:00 p.m. Mon. to Sat.; 1:00 p.m. to 9:00 Sun.",
    "Each Thu., Apr. 1 to Nov. 30, inclusive", "12:00 a.m. to 4:00 a.m., 12:00 p.m. to 11:59 p.m., Sun.",
    "7:00 a.m. to 4:00 p.m., Monday to Friday", "The 15th day of each month, from April 1st to November 30th, inclusive",
    "8:00 a.m. to 6:00 p.m., Mon. to Sat., 1st day to the 15th day of each month, from Apr. 1 to Nov. 30, inclusive",
    "Anytime, Mon. to Sat.; 12:00 a.m. to 9:00 a.m. and 6:00 p.m. to 11:59 p.m., Sun.",
    "7:30 a.m. to 9:30 a.m. and 2:00 p.m to 4:00 p.m., Mon. to Fri.",
    "12:01 a.m. to 7:00 a.m.", "8:00 a.m. to 8:00 p.m., Mon. to Fri",
]


@pytest.mark.parametrize("s", REAL)
def test_real_strings_parse(s):
    w, ok = parse(s)
    assert ok and w["w"], s


def test_anytime():
    assert at("Anytime", h=3)
    assert at("Anytime", h=23, mi=59)


def test_rush_hour_pair():
    s = "7:00 a.m. to 9:00 a.m. and 4:00 p.m. to 6:00 p.m., Mon. to Fri., except public holidays"
    assert at(s, d=1, h=8)            # Tue 08:00
    assert not at(s, d=1, h=11)       # Tue 11:00
    assert at(s, d=1, h=17, mi=59)
    assert not at(s, d=6, h=8)        # Sun
    assert not at(s, d=25, h=8, hol=True)  # Christmas (Friday) is a holiday


def test_weekday_ranges_and_sat():
    s = "8:00 a.m. to 4:00 p.m., Mon. to Fri.; 8:00 a.m. to 6:00 p.m., Sat."
    assert at(s, d=5, h=17)           # Sat 17:00
    assert not at(s, d=4, h=17)       # Fri 17:00
    assert not at(s, d=6, h=12)       # Sun


def test_midnight_crossing():
    s = "10:00 p.m. of one day to 7:00 a.m. of the next following day"
    assert at(s, h=23)
    assert at(s, h=6, mi=59)
    assert not at(s, h=7)
    s2 = "9:30 a.m. of one day to 7:30 a.m. of the next following day, Mon. to Fri.; anytime Sat., Sun. and public holidays"
    assert at(s2, d=5, h=12)          # Sat anytime
    assert at(s2, d=5, h=3)           # Sat 03:00 carried over from Friday
    assert not at(s2, d=1, h=8)       # Tue 08:00 is the free gap


def test_sunday_and_holidays():
    s = "9:30 a.m. of one day to 7:30 a.m. of the next following day, Mon. to Fri.; anytime Sat., Sun. and public holidays"
    w, _ = parse(s)
    assert w["hs"] == 1 and w["xh"] == 0
    # Friday Dec 25 2026 holiday at 08:00 -> treated as Sunday -> active
    assert active(w, dt.datetime(2026, 12, 25, 8, 0), True)


def test_except_sunday():
    s = "8:00 a.m. to 6:00 p.m.,  except Sun. and public  holidays"
    assert at(s, d=5, h=9)
    assert not at(s, d=6, h=9)
    assert not at(s, d=25, h=9, hol=True)


def test_winter_season():
    s = "Anytime, from Dec. 1 of one year to Mar. 31 of the next following year, inclusive"
    assert at(s, y=2027, m=1, d=15, h=3)
    assert at(s, y=2026, m=12, d=1, h=3)
    assert not at(s, y=2026, m=7, d=15, h=3)
    assert not at(s, y=2026, m=4, d=1, h=3)


def test_alternate_side_day_of_month():
    a = "First day to the 15th day of each month, from Apr. 1 to Nov. 30, inclusive"
    b = "16th day to the last day of each month, from Apr. 1 to Nov. 30, inclusive"
    assert at(a, m=6, d=10, h=12) and not at(b, m=6, d=10, h=12)
    assert at(b, m=6, d=20, h=12) and not at(a, m=6, d=20, h=12)
    assert not at(a, m=12, d=10, h=12) and not at(b, m=12, d=20, h=12)


def test_odd_months():
    s = "May, Jul., Sep. and Nov."
    assert at(s, m=7, d=10, h=12)
    assert not at(s, m=8, d=10, h=12)


def test_absolute_date_range():
    s = "Anytime, from June 12, 2026 to July 2, 2026, inclusive"
    assert at(s, y=2026, m=6, d=20, h=12)
    assert not at(s, y=2026, m=7, d=3, h=12)
    assert not at(s, y=2027, m=6, d=20, h=12)


def test_1201():
    s = "12:01 a.m. to 7:00 a.m."
    assert not at(s, h=0, mi=0)
    assert at(s, h=0, mi=1)
    assert not at(s, h=7)


def test_end_midnight():
    s = "8:00 a.m. to 12:00 a.m., Mon. to Fri.; 8:00 a.m. to 9:00 p.m. Sat.; 1:00 p.m. to 9:00 p.m. Sun."
    assert at(s, d=1, h=23, mi=45)
    assert not at(s, d=5, h=22)


def test_missing_meridiem():
    s = "9:00 a.m. to 9:00 p.m. Mon. to Sat.; 1:00 p.m. to 9:00 Sun."
    assert at(s, d=6, h=20)
    assert not at(s, d=6, h=12)


def test_unparsed_flagged():
    _, ok = parse("Anytime, except the 1st Wed and 3rd Wed. of each month, Apr. 1 to Nov. 30, inclusive")
    assert not ok
