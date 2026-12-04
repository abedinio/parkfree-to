"""Green P current rates (pipeline/greenp.py, web/greenp.js): fetch handling with a mocked network, validation,
title and rate parsing, the cost estimate, JS/Python parity, and one browser check of the app card."""
import csv
import datetime as dt
import functools
import http.server
import json
import shutil
import threading
from pathlib import Path

import pytest

from pipeline import greenp as G

FIX = Path(__file__).resolve().parent / "fixtures"
WEB = Path(__file__).resolve().parent.parent / "web"
T = dt.datetime
TUE = dt.date(2026, 12, 8)
SUN = dt.date(2026, 12, 6)
XMAS = dt.date(2026, 12, 25)          # Friday, holiday


def sample():
    return json.loads((FIX / "greenp_sample.json").read_text())


@pytest.fixture(scope="module")
def built():
    """The sample car parks through the pipeline (count check relaxed: the sample is small)."""
    old = G.COUNT
    G.COUNT = (1, 400)
    try:
        doc, stats, warn = G.build(sample(), "2026-12-03T12:00:00+00:00")
    finally:
        G.COUNT = old
    return {c["id"]: c for c in doc["carparks"]}, doc, warn


# ---------------------------------------------------------------- fetch (network mocked)
JS_OK = b'var x=1;\nvar urlGetListValue = "/api/carparks/?api_key=' + b"ab" * 32 + b'&filter=1,2";\n'


def run_main(monkeypatch, tmp_path, responses, argv=()):
    calls = []

    def fake(url, tries=3, timeout=30):
        calls.append(url)
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(G, "http_get", fake)
    monkeypatch.setattr(G, "RAW", tmp_path / "raw")
    monkeypatch.setattr(G, "PARSE_REPORT", tmp_path / "parse.json")
    out = tmp_path / "greenp.json"
    return G.main(["--out", str(out), *argv]), out, calls


def big_payload():
    d = sample()
    base = [c for c in d["carparks"] if c["id"] != "9001"]
    d["carparks"] = [dict(c, id=str(1000 + i)) for i in range(200) for c in [base[i % len(base)]]]
    return d


def test_api_key_regex():
    assert G.api_key(JS_OK.decode()) == "ab" * 32
    with pytest.raises(G.FetchError, match="no API key"):
        G.api_key("var urlGetListValue = '/api/carparks/';")


def test_challenge_page_keeps_previous_output(monkeypatch, tmp_path):
    (tmp_path / "greenp.json").write_text('{"old": true}')
    challenge = (200, "text/html", b'<html><head><script src="/_Incapsula_Resource?SWJIYLWA=1"></script></head></html>')
    rc, out, calls = run_main(monkeypatch, tmp_path, [(200, "text/javascript", JS_OK), challenge])
    assert rc == 2 and json.loads(out.read_text()) == {"old": True}
    assert len(calls) == 2 and "api_key=" + "ab" * 32 in calls[1]
    assert not list((tmp_path / "raw").glob("*.json"))          # the challenge is not kept as a snapshot


def test_403_keeps_previous_output(monkeypatch, tmp_path):
    (tmp_path / "greenp.json").write_text('{"old": true}')
    rc, out, _ = run_main(monkeypatch, tmp_path, [(200, "text/javascript", JS_OK), G.FetchError("HTTP 403")])
    assert rc == 2 and json.loads(out.read_text()) == {"old": True}


def test_missing_key_stops(monkeypatch, tmp_path):
    rc, out, calls = run_main(monkeypatch, tmp_path, [(200, "text/javascript", b"var nothing;")])
    assert rc == 2 and not out.exists() and len(calls) == 1


def test_good_fetch_writes_and_reuses_snapshot(monkeypatch, tmp_path):
    body = json.dumps(big_payload()).encode()
    rc, out, calls = run_main(monkeypatch, tmp_path, [(200, "text/javascript", JS_OK), (200, "application/json", body)])
    assert rc == 0 and json.loads(out.read_text())["count"] == 200
    rc, out, calls = run_main(monkeypatch, tmp_path, [])        # same day: no request at all
    assert rc == 0 and calls == []


def test_invalid_payload_keeps_previous_output(monkeypatch, tmp_path):
    (tmp_path / "greenp.json").write_text('{"old": true}')
    body = json.dumps(sample()).encode()                         # 13 car parks: fewer than 150
    rc, out, _ = run_main(monkeypatch, tmp_path, [(200, "text/javascript", JS_OK), (200, "application/json", body)])
    assert rc == 1 and json.loads(out.read_text()) == {"old": True}


def test_from_file(monkeypatch, tmp_path):
    f = tmp_path / "saved.json"
    f.write_text(json.dumps(big_payload()))
    rc, out, calls = run_main(monkeypatch, tmp_path, [], ["--from-file", str(f)])
    assert rc == 0 and calls == [] and json.loads(out.read_text())["count"] == 200


# ---------------------------------------------------------------- validation
def test_validate_rejects():
    with pytest.raises(G.ValidationError, match="carparks"):
        G.validate({"results": []})
    d = big_payload()
    del d["carparks"][3]["rate_details"]
    with pytest.raises(G.ValidationError, match="rate_details"):
        G.validate(d)


def test_validate_drops_bad_rows():
    d = big_payload()
    d["carparks"][0]["lat"] = "45.1"
    d["carparks"][1]["rate_half_hour"] = "35.00"
    ok, warn = G.validate(d)
    assert len(ok) == 198 and any("outside Toronto" in w for w in warn) and any("outside 0-20" in w for w in warn)


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize("title, days, hol", [
    ("Monday - Friday", 0b0011111, False),
    ("Monday - & Friday", 0b0011111, False),
    ("Saturday - Sunday & Holiday", 0b1100000, True),
    ("Saturday/Sundat/Holidays", 0b1100000, True),
    ("nday - Sunday & Holidays", 127, True),
    ("onday - Sunday", 127, False),
    ("Sunday - Thursday", 0b1001111, False),
    ("Friday", 0b0010000, False),
    ("Weekends and Statutory Holidays", 0b1100000, True),
    ("Monday to Sunday & Holidays", 127, True),
    ("Holidays", 0, True),
])
def test_day_mask(title, days, hol):
    assert G.day_mask(title) == (days, hol)


def test_when_strings_fixture():
    rows = list(csv.DictReader(open(FIX / "greenp_when_strings.tsv"), delimiter="\t"))
    # parse rate per rate line in the data (n = how often each distinct row occurs in the 2019 snapshot)
    rate_rows = [r for r in rows if r["expected"] != "note"]
    parsed = sum(int(r["n"]) for r in rate_rows if r["expected"] != "unparsed")
    assert parsed / sum(int(r["n"]) for r in rate_rows) >= 0.95
    for r in rows:
        o, _ = G.parse_carpark({"id": "1", "address": "x", "lat": 43.7, "lng": -79.4,
                                "rate_details": {"periods": [{"title": r["title"], "rates": [{"when": r["when"], "rate": r["rate"]}]}]}})
        its = [i for p in o["periods"] for i in p["items"]]
        if o["unparsed"] and not its:
            got = "unparsed"
        elif not its:
            got = "note"
        else:
            i = its[-1]
            got = i["kind"] + (f"|{i['start_min']}-{i['end_min']}" if i["start_min"] is not None or i["end_min"] is not None else "") \
                + (f"|{i['amount']}" if i["amount"] is not None else "")
        assert got == r["expected"], r


def test_window_forms():
    assert G.window("Night Maximum (6pm - 7am)") == (1080, 420)
    assert G.window("Day Maximum until 6 PM") == (None, 1080)
    assert G.window("If entering between 3 PM to 2 AM") == (900, 120)
    assert G.window("Maximum (6 am - 11:59 pm)") == (360, 1440)
    assert G.window("7 am") == (None, None)


def test_carpark_52(built):
    c = built[0]["52"]
    assert c["half_hour"] == 4.5 and c["monthly_permit"] == 520.0 and c["name"] == "40 York Street"
    assert G.estimate(c, T(2026, 12, 8, 9, 0), 480) == 26.00          # Tue 9:00-17:00: day maximum
    assert G.estimate(c, T(2026, 12, 8, 14, 0), 60) == 9.00           # 1 h at 14:00
    assert G.estimate(c, T(2026, 12, 8, 18, 0), 600) == 9.00          # inside the night maximum (5pm-7am)
    assert G.estimate(c, T(2026, 12, 8, 15, 0), 240) == 26.00         # 15:00-19:00 is inside the 7am-7pm day maximum
    assert G.estimate(c, T(2026, 12, 8, 6, 0), 240) is None           # 6:00-10:00 spans the night and day maximums
    assert G.estimate(c, T(2026, 12, 6, 10, 0), 60) is None           # weekend line is unparsed: see rates


def test_zero_half_hour_is_not_free(built):
    c = built[0]["801"]                                                # Kipling TTC lot, rate_half_hour 0.00
    assert c["ttc"] and c["half_hour"] is None
    assert not G.free_at(c, T(2026, 12, 8, 10, 0))
    assert G.estimate(c, T(2026, 12, 8, 10, 0), 120) == 6.0           # weekday flat rate
    assert G.estimate(c, T(2026, 12, 8, 23, 0), 120) == 2.0           # evening flat rate (3pm-2am)
    assert G.free_at(c, T(2026, 12, 6, 10, 0)) and G.estimate(c, T(2026, 12, 6, 10, 0), 120) == 0.0
    assert G.free_at(c, T(2026, 12, 25, 10, 0))                       # holiday (a Friday)


def test_free_parking_period(built):
    c = built[0]["528"]
    assert any(p["free"] for p in c["periods"])
    assert G.estimate(c, T(2026, 12, 8, 10, 0), 120) == 4.0           # no maximum: 4 x $1.00
    assert G.estimate(c, T(2026, 12, 8, 16, 0), 60) == 0.0            # free after 3pm on weekdays
    assert G.estimate(c, T(2026, 12, 6, 10, 0), 300) == 0.0           # free all day on weekends


def test_rolling_cap_gives_no_estimate(built):
    c = built[0]["230"]
    assert c["unparsed"] and G.estimate(c, T(2026, 12, 8, 10, 0), 600) is None


def test_24h_maximum(built):
    c = built[0]["133"]
    hh = c["half_hour"]
    assert G.estimate(c, T(2026, 12, 8, 10, 0), 30) == min(hh, 5.0)
    assert G.estimate(c, T(2026, 12, 8, 10, 0), 1440 * 2) == 10.0     # two started 24 h periods


def test_changing_rates_no_estimate(built):
    c = built[0]["79"]
    assert c["changing_rates"] and G.estimate(c, T(2026, 12, 8, 10, 0), 60) is None


def test_event_and_ev_and_alert(built):
    cps = built[0]
    assert any(i["kind"] == "event" for p in cps["181"]["periods"] for i in p["items"])
    c = cps["1"]
    assert c["ev"] and c["ev"][0]["title"] == "Electric Vehicle Charging"
    assert c["alert"] == "Elevator out of service until Dec 15."
    assert "9001" not in cps and any("on-street EV" in w for w in built[2])


def test_output_shape(built):
    _, doc, _ = built
    assert set(doc) == {"fetched_at", "source_url", "count", "carparks"}
    keys = {"id", "name", "address", "lon", "lat", "type", "ttc", "capacity", "max_height", "half_hour", "periods", "ev",
            "notes", "unparsed", "monthly_permit", "payment_methods", "changing_rates", "alert", "url"}
    for c in doc["carparks"]:
        assert keys <= set(c)
        assert round(c["lat"], 6) == c["lat"]


def test_diff():
    a = {"carparks": [{"id": "1", "address": "A", "half_hour": 2.0, "periods": []}]}
    b = {"count": 1, "carparks": [{"id": "1", "address": "A", "half_hour": 2.5, "periods": []},
                                  {"id": "2", "address": "B", "half_hour": 1.0, "periods": []}]}
    d = G.diff(a, b)
    assert "added: 2 B" in d and any("half-hour rate 1 A: 2.0 -> 2.5" in x for x in d)


# ---------------------------------------------------------------- JS parity and the app
@pytest.fixture(scope="module")
def site(tmp_path_factory, built):
    """web/ copied with the sample as data/greenp.json, served locally."""
    pw = pytest.importorskip("playwright.sync_api")
    root = tmp_path_factory.mktemp("web")
    shutil.copytree(WEB, root, dirs_exist_ok=True, ignore=shutil.ignore_patterns("tiles", "search", "export"))
    _, doc, _ = built
    (root / "data" / "greenp.json").write_text(json.dumps(doc))
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with pw.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - no browser installed
            pytest.skip(f"chromium not available: {e}")
        yield b, f"http://127.0.0.1:{srv.server_port}"
        b.close()
    srv.shutdown()


def test_js_matches_python(site, built):
    b, url = site
    page = b.new_page()
    page.goto(f"{url}/style.css")
    cps = [c for c in built[0].values()]
    times = [T(d.year, d.month, d.day, h, m) for d in (TUE, SUN, XMAS, dt.date(2026, 12, 12))
             for h, m in ((0, 30), (5, 45), (9, 0), (14, 0), (16, 30), (18, 0), (23, 15))]
    stays = [30, 60, 120, 240, 480, 600, 1440, 2880]
    py = [[[G.estimate(c, t, s) for s in stays] + [G.free_at(c, t)] for t in times] for c in cps]
    js = page.evaluate("""async ([cps, times, stays]) => {
        const m = await import('./greenp.js');
        return cps.map((c) => times.map(([y, mo, d, h, mi]) => {
          const t = new Date(y, mo - 1, d, h, mi);
          return stays.map((s) => m.estimate(c, t, s)).concat([m.freeAt(c, t)]);
        }));
      }""", [cps, [[t.year, t.month, t.day, t.hour, t.minute] for t in times], stays])
    for ci, c in enumerate(cps):
        for ti, t in enumerate(times):
            assert js[ci][ti] == py[ci][ti], (c["id"], t)
    page.close()


def test_app_card(site):
    b, url = site
    page = b.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{url}/index.html#lat=43.64900&lon=-79.38200&z=16.0&t=2026-12-08T0900")
    page.wait_for_function("window.__pf && window.__pf.GP.list.length > 0", timeout=20000)
    page.evaluate("() => { window.__pf.S.stay = 480; window.__pf.openGreenp('52'); }")
    body = page.inner_text("#sheetBody")
    assert "40 York Street" in body and "$26.00" in body and "(estimate)" in body
    assert "Rates from Green P (Toronto Parking Authority), fetched" in body and "Rates posted at the car park apply." in body
    page.evaluate("() => window.__pf.openGreenp('801')")
    assert "No half-hour rate listed" in page.inner_text("#sheetBody")
    assert not errors, errors
    page.close()


# ---------------------------------------------------------------- rates CSV collected from the car park pages
@pytest.fixture(scope="module")
def from_csv(tmp_path_factory):
    """tests/fixtures/greenp_rates_sample.csv (10 rows of the Dec 3, 2026 collection) with stand-in coordinate sources."""
    from pipeline import greenp_csv as C
    d = tmp_path_factory.mktemp("csv")
    old = {"carparks": [{"id": i, "lat": "43.65", "lng": "-79.38", "is_ttc": str(i == "801").lower(), "max_height": "2.0"}
                        for i in ("12", "52", "193", "404", "528", "801")]}
    (d / "old.json").write_text(json.dumps(old))
    (d / "addr.csv").write_text(
        "ADDRESS_NUMBER,LINEAR_NAME_FULL,geometry\n"
        '35,Hart House Crcl,"{\'coordinates\': [[-79.3953, 43.6638]]}"\n'
        '353,Beech Ave,"{\'coordinates\': [[-79.2951, 43.6745]]}"\n'
        '1250,Eglinton Ave W,"{\'coordinates\': [[-79.4271, 43.6990]]}"\n')
    mp = pytest.MonkeyPatch()
    mp.setattr(C, "OLD", d / "old.json")
    mp.setattr(C, "ADDR", d / "addr.csv")
    payload, when, warn = C.load(FIX / "greenp_rates_sample.csv")
    mp.undo()
    old_count = G.COUNT
    G.COUNT = (1, 400)
    try:
        doc, _, _ = G.build(payload, when)
    finally:
        G.COUNT = old_count
    return {c["id"]: c for c in doc["carparks"]}, when, warn


def test_csv_load_and_place(from_csv):
    cps, when, warn = from_csv
    assert when == "2026-12-03"
    assert "15" not in cps and any("15 37 Yorkville Avenue: closed" in w for w in warn)
    assert cps["310"]["lat"] == 43.6638                                   # 'Hart House Circle' = 'Hart House Crcl'
    assert cps["807"]["lon"] == -79.4271                                  # 'Eglinton West' = 'Eglinton Ave W'
    assert any("189" in w and "nearest house number" in w for w in warn)  # 355 Beech Ave is not an address point
    assert cps["801"]["ttc"] and cps["52"]["monthly_permit"] == 520.0


def test_csv_rates(from_csv):
    cps = from_csv[0]
    c = cps["52"]
    assert c["half_hour"] == 4.5
    assert G.estimate(c, T(2026, 12, 8, 9, 0), 480) == 26.00
    assert G.estimate(c, T(2026, 12, 8, 14, 0), 60) == 9.00
    assert G.estimate(c, T(2026, 12, 12, 10, 0), 300) == 15.00              # weekend day maximum
    assert G.estimate(cps["12"], T(2026, 12, 8, 9, 0), 480) is None        # 'Day Maximum until 6 PM ... (Entering ...)'
    assert G.estimate(cps["404"], T(2026, 12, 8, 9, 0), 480) is None       # attended and unattended rates for the same days
    assert G.estimate(cps["310"], T(2026, 12, 8, 9, 0), 480) == 22.00      # 'Daily Max (6am - 10pm)'


def test_csv_free_claims(from_csv):
    cps = from_csv[0]
    assert G.free_at(cps["193"], T(2026, 12, 8, 10, 0))                    # 'FREE PARKING BEFORE 5PM'
    assert not G.free_at(cps["193"], T(2026, 12, 8, 18, 0))
    c = cps["528"]                                                          # FREE PARKING heading: after 3pm, weekends
    assert not G.free_at(c, T(2026, 12, 8, 10, 0)) and G.estimate(c, T(2026, 12, 8, 10, 0), 120) == 4.0
    assert G.free_at(c, T(2026, 12, 8, 16, 0)) and G.free_at(c, T(2026, 12, 12, 10, 0))
    assert G.free_at(cps["801"], T(2026, 12, 12, 10, 0)) and not G.free_at(cps["801"], T(2026, 12, 8, 10, 0))


@pytest.mark.parametrize("line, when, rate", [
    ("Night Maximum (6pm – 7am): $8.00", "Night Maximum (6pm – 7am)", "$8.00"),
    ("Day rate (8:30am – 4am): $4.00 /30mins", "Day rate (8:30am – 4am)", "$4.00 /30mins"),
    ("24 HOUR ROLLING MAX – $9.00", "24 HOUR ROLLING MAX", "$9.00"),
    ("Day Maximum (9am – 6pm) – NO MAXIMUM", "Day Maximum (9am – 6pm)", "NO MAXIMUM"),
])
def test_csv_split_rate(line, when, rate):
    from pipeline.greenp_csv import split_rate
    assert split_rate(line) == (when, rate)


def test_csv_default_windows():
    from pipeline.greenp_csv import default_window
    assert default_window("Day Maximum ") == "Day Maximum  (7am - 6pm)"
    assert default_window("Night Maximum") == "Night Maximum (6pm - 7am)"
    assert default_window("Night Maximum (5pm - 9pm)") == "Night Maximum (5pm - 9pm)"
