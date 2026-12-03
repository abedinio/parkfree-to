"""Off-street parking: Green P rate-card parser, OSM tag parsers, price engine, and JS/Python parity."""
import datetime as dt
import functools
import http.server
import json
import threading
from pathlib import Path

import pytest

from pipeline.offstreet import engine as E
from pipeline.offstreet.greenp import day_mask, facilities, parse_card
from pipeline.offstreet.osm import category, parse_charge, parse_maxstay, parse_opening_hours

T = dt.datetime
WEB = Path(__file__).resolve().parent.parent / "web"


def card(periods, addenda=(), hh="2.50"):
    """A Green P car park in the shape of green-p-parking-2019.json."""
    return {"id": "1", "address": "1 Test St", "lat": "43.65", "lng": "-79.38", "rate_half_hour": hh,
            "carpark_type": "garage", "capacity": "100", "max_height": "2.0", "payment_methods": ["Coins"],
            "is_under_construction": False, "slug": "",
            "rate_details": {"periods": [{"title": t, "rates": [{"when": w, "rate": r} for w, r in rates], "notes": list(notes)}
                                         for t, rates, notes in periods], "addenda": list(addenda)}}


def fac(raw):
    return facilities({"carparks": [raw]}, "2019-06-30")[0]


# Real card shapes from the 2019 data
CHARLES = fac(card([("Monday - Sunday & Holidays", [("Day Maximum (7am - 6pm)", "$14.00"), ("Night Maximum (6pm - 7am)", "$6.00")], [])]))
ALVIN = fac(card([("Day Maximum until 6 PM - $25.00 (Entering 6 AM - 10 AM).\r\nDay Maximum until 6 PM - $22.00 (Entering 10 AM - 6 PM).",
                   [("Night Maximum (6pm - 6am)", "$6.00")], [])], hh="3.50"))
DOWNSVIEW = fac(card([("Monday - Friday", [("entering between 5 AM to 3 PM", "$5.00"), ("If entering between 3 PM to 2 AM", "$2.00")], ["If"]),
                      ("Saturday - Sunday & Holidays", [("(5am - 3pm)", "FREE"), ("(3pm - 2am)", "FREE")], [])],
                     addenda=["NO PARKING FROM 2AM - 5AM EVERY NIGHT"], hh="0.00"))
PARKS = fac(card([("Monday - Friday", [("Night Maximum (5pm - 9pm)", "$5.00")], ["FREE PARKING BEFORE 5pm"]),
                  ("Saturday/Sunday/Holidays", [("Maximum (9am - 11:59pm)", "$9.00"), ("Please Note", "")], [])], hh="1.00"))
CLINTON = fac(card([("Monday - Thursday", [("Day Maximum (2am - 6pm)", "CLOSED"), ("Night Maximum (6pm - 2am)", "$8.00")], []),
                    ("Saturday", [("Day Maximum (7am - 6pm)", "$6.00")], [])], hh="1.50"))
HARRISON = fac(card([("Monday - Sunday & Holidays", [("Day Maximum (7am - 6pm)", "$8.00"), ("Night Maximum (6pm - 7am)", "")], ["$4.00"])], hh="1.50"))
SMITH = fac(card([("Monday - Friday ", [("Day Maximum (7am - 3pm)", "NO MAXIMUM")], []),
                  ("FREE PARKING", [("Monday - Friday", "AFTER 3pm"), ("Saturday & Sunday", "ALL DAY")], [])], hh="1.00"))
WED = dt.date(2026, 12, 9)      # a Wednesday
SAT = dt.date(2026, 12, 12)


def at(day, h, m=0):
    return T(day.year, day.month, day.day, h, m)


# ---------------------------------------------------------------- parser
@pytest.mark.parametrize("title,exp", [
    ("Monday - Friday", (31, False)), ("Saturday/Sunday/Holidays", (96, True)), ("nday - Sunday & Holidays", (127, True)),
    ("Sunday - Thursday", (79, False)), ("Weekends and Statutory Holidays", (96, True)), ("Holidays", (0, True)),
    ("Monday to Sunday & Holidays", (127, True)), ("Saturday & Sunday", (96, False)), ("Day Maximum (7am-6pm) for $8.00", None),
])
def test_day_mask(title, exp):
    assert day_mask(title) == exp


def test_all_real_cards_parse():
    p = Path(__file__).resolve().parent.parent / "data" / "raw" / "offstreet" / "green-p-parking.json"
    if not p.exists():
        pytest.skip("Green P data not downloaded")
    fs = facilities(json.load(open(p)), "2019-06-30")
    assert len(fs) > 200 and all(f["rok"] for f in fs)


def test_rate_line_in_note_fills_empty_rate():
    nights = [e for p in HARRISON["r"]["p"] for e in p["e"] if e["s"] == 1080]
    assert nights == [{"k": "max", "s": 1080, "e": 420, "c": 400}]


def test_nightly_closure_applies_on_holidays_too():
    xmas = T(2026, 12, 25, 3)
    assert not E.is_open(DOWNSVIEW, xmas) and E.is_open(DOWNSVIEW, T(2026, 12, 25, 6))


# ---------------------------------------------------------------- prices
@pytest.mark.parametrize("f,t,stay,cents", [
    (CHARLES, at(WED, 10), 120, 1000),          # 4 half hours x $2.50
    (CHARLES, at(WED, 10), 480, 1400),          # day maximum
    (CHARLES, at(WED, 10), 720, 2000),          # day max + night max
    (CHARLES, at(WED, 23), 120, 600),           # overnight window that began before midnight... and after
    (ALVIN, at(WED, 8), 120, 1400),             # short stay: half-hourly
    (ALVIN, at(WED, 8), 600, 2500),             # arrived 6-10 am: $25 cap until 6 pm
    (ALVIN, at(WED, 11), 300, 2200),            # arrived after 10 am: $22 cap
    (DOWNSVIEW, at(WED, 8), 120, 500),          # flat on entry
    (DOWNSVIEW, at(WED, 16), 240, 200),
    (DOWNSVIEW, at(SAT, 10), 180, 0),           # free on weekends
    (PARKS, at(WED, 12), 180, 0),               # free before 5 pm on weekdays
    (PARKS, at(WED, 16), 120, 200),             # 4:00-5:00 free, 5:00-6:00 two half hours
    (PARKS, at(SAT, 10), 600, 900),             # weekend maximum
    (SMITH, at(WED, 10), 120, 400),             # no maximum: $1 per half hour
    (SMITH, at(WED, 14), 120, 200),             # free after 3 pm
    (CLINTON, at(SAT, 10), 480, 600),           # Saturday day maximum
])
def test_cost(f, t, stay, cents):
    c = E.cost(f, t, stay)
    assert c["ok"] and c["known"] and c["cents"] == cents


def test_cant_stay_past_closing():
    assert E.cost(DOWNSVIEW, at(WED, 1), 120)["ok"] is False
    assert E.max_stay(DOWNSVIEW, at(WED, 1)) == 60
    assert E.max_stay(CLINTON, at(WED, 10)) == 0          # closed 2 am - 6 pm Mon-Thu


def test_unknown_price_is_not_free():
    f = {"fee": "paid", "r": None}
    assert E.cost(f, at(WED, 10), 60) == {"cents": None, "known": False, "ok": True}
    f = {"fee": "free"}
    assert E.cost(f, at(WED, 10), 60)["cents"] == 0


def test_osm_charge_and_maxstay():
    f = {"fee": "paid", "r": {"u": 60, "c": 600, "p": []}, "mx": 120}
    assert E.cost(f, at(WED, 10), 90)["cents"] == 1200
    assert E.cost(f, at(WED, 10), 180)["ok"] is False


# ---------------------------------------------------------------- OSM tags
def test_opening_hours():
    assert parse_opening_hours("24/7") == "24/7"
    w = parse_opening_hours("Mo-Fr 06:00-21:00; Sa 07:00-18:00; Su off")["w"]
    assert sorted(w["w"]) == [[31, 360, 1260], [32, 420, 1080]]
    w = parse_opening_hours("Mo-Fr 18:00-02:00")["w"]
    assert [31, 1080, 1440] in w["w"] and [0b0111110, 0, 120] in w["w"]
    assert parse_opening_hours("PH off; Mo-Su 08:00-20:00")["w"]["xh"] is True
    assert parse_opening_hours("Jul 01-Sep 01 07:00-02:00") is None        # unsupported -> shown as text
    f = {"fee": "free", "hrs": parse_opening_hours("Mo-Fr 06:00-21:00; Sa 07:00-18:00; Su off")}
    assert E.is_open(f, at(WED, 7)) and not E.is_open(f, at(WED, 22)) and not E.is_open(f, T(2026, 12, 13, 12))


def test_maxstay_and_charge():
    assert parse_maxstay("2 hours") == 120 and parse_maxstay("20 minutes") == 20 and parse_maxstay("1 day") == 1440
    assert parse_maxstay("2") == 120 and parse_maxstay("until close") is None
    assert parse_charge("1.75 CAD/30 minutes") == (30, 175)
    assert parse_charge("6 CAD/hour") == (60, 600)
    assert parse_charge("25.50 CAD/Day") == (1440, 2550)
    assert parse_charge("$22 a day weekdays as of 2019") is None


def test_category():
    assert category({"operator": "Toronto Parking Authority"}, None, "surface") == "municipal"
    assert category({"access": "customers"}, {"kind": "supermarket"}, "surface") == "retail"
    assert category({"access": "customers"}, {"kind": "mall"}, "surface") == "plaza"
    assert category({"parking": "underground"}, None, "underground") == "underground"
    assert category({"fee": "yes", "operator": "Impark"}, None, "surface") == "private"


# ---------------------------------------------------------------- JS parity
@pytest.fixture(scope="module")
def browser_page():
    pw = pytest.importorskip("playwright.sync_api")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(WEB))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - no browser installed
            pytest.skip(f"chromium not available: {e}")
        page = b.new_page()
        page.goto(f"http://127.0.0.1:{srv.server_port}/style.css")
        yield page
        b.close()
    srv.shutdown()


def test_js_matches_python(browser_page):
    facs = [CHARLES, ALVIN, DOWNSVIEW, PARKS, CLINTON, HARRISON, SMITH,
            {"fee": "paid", "r": {"u": 60, "c": 600, "p": []}, "mx": 120, "hrs": parse_opening_hours("Mo-Fr 06:00-21:00; Sa 07:00-18:00; Su off")}]
    times = [at(d, h, m) for d in (WED, SAT, dt.date(2026, 12, 25), dt.date(2026, 12, 11)) for h, m in ((0, 30), (5, 45), (9, 0), (14, 15), (17, 30), (22, 0))]
    stays = [30, 60, 120, 240, 600, 1440]
    py = [[[E.cost(f, t, s) for s in stays] + [E.is_open(f, t), E.max_stay(f, t)] for t in times] for f in facs]
    js = browser_page.evaluate("""async ([facs, times, stays]) => {
        const m = await import('./offstreet.js');
        return facs.map((f) => times.map(([y, mo, d, h, mi]) => {
          const t = new Date(y, mo - 1, d, h, mi);
          const ms = m.maxStay(f, t);
          return stays.map((s) => m.cost(f, t, s)).concat([m.isOpen(f, t), Number.isFinite(ms) ? ms : 'inf']);
        }));
      }""", [facs, [[t.year, t.month, t.day, t.hour, t.minute] for t in times], stays])
    for fi, f in enumerate(facs):
        for ti, t in enumerate(times):
            exp = [dict(c) for c in py[fi][ti][:-2]] + [py[fi][ti][-2], "inf" if py[fi][ti][-1] == float("inf") else py[fi][ti][-1]]
            assert js[fi][ti] == exp, (f.get("id"), t)
