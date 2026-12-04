"""Curbs with no by-law rule: Local/Collector keep the 3-hour default, arterials are UNKNOWN, campus/private/new
roads are NOT_CITY (config no_rule_default). Python and JS engines must agree."""
import datetime as dt
import functools
import http.server
import json
import threading
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import pytest
from shapely.geometry import LineString

from pipeline import compile as C
from pipeline.engine import state
from pipeline.streets import CRS_M

WEB = Path(__file__).resolve().parent.parent / "web"
T = dt.datetime(2026, 12, 3, 10, 30)


def builder(classes):
    rows = []
    for i, cls in enumerate(classes):
        g = LineString([(310000 + i * 500, 4835000), (310100 + i * 500, 4835000)])
        rows.append(dict(CENTRELINE_ID=i + 1, LINEAR_NAME_FULL=f"S{i}", LINEAR_NAME_FULL_LEGAL=f"S{i} Street",
                         FEATURE_CODE_DESC=cls, muni="TORONTO", parkable=True, length_m=100.0, geometry=g))
    e = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS_M).set_index("CENTRELINE_ID", drop=False)
    b = C.Builder.__new__(C.Builder)
    b.net = type("N", (), {"edges": e})()
    b.rules, b.intervals, b.stats, b.unlocated = [], defaultdict(list), defaultdict(Counter), []
    return b


def codes(b, g):
    out = {}
    for r in g.itertuples():
        rules = [b.rules[int(i)] for i in r.r.split(",")] if r.r else []
        out.setdefault(int(r.cid), set()).add(state(rules, T)["code"])
    return out


def test_default_by_road_class():
    b = builder(["Local", "Collector", "Major Arterial", "Minor Arterial", "Other", "Pending", "Access Road"])
    g = b.assemble()
    c = codes(b, g)
    assert c[1] == {"FREE"} and c[2] == {"FREE"}
    assert c[3] == {"UNKNOWN"} and c[4] == {"UNKNOWN"}
    assert c[5] == c[6] == c[7] == {"NOT_CITY"}


def test_buffers_do_not_count_but_bylaw_rules_do():
    b = builder(["Major Arterial", "Major Arterial", "Other"])
    hyd = b.add_rule({"c": "UNUSABLE", "k": "hydrant", "src": "h", "w": C.ALWAYS, "cf": "high"}, [])
    b.intervals[(1, "L")].append((40.0, 46.0, hyd))
    b.add_rule({"c": "NO_STOPPING", "src": "Sched. XIV", "w": {**C.ALWAYS, "w": [[31, 420, 540]]}, "cf": "high"},
               [(2, "L", 0, 100), (2, "R", 0, 100)])
    g = b.assemble()
    c = codes(b, g)
    assert c[1] == {"UNKNOWN", "UNUSABLE"}           # hydrant buffer only: still no by-law rule
    assert c[2] == {"FREE"}                          # a rush-hour rule (inactive at 10:30): the City regulates it
    assert c[3] == {"NOT_CITY"}


@pytest.fixture(scope="module")
def page():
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
        pg = b.new_page()
        pg.goto(f"http://127.0.0.1:{srv.server_port}/index.html")
        yield pg
        b.close()
    srv.shutdown()


def test_js_engine_agrees(page):
    b = builder(["Major Arterial", "Other", "Local"])
    hyd = b.add_rule({"c": "UNUSABLE", "k": "hydrant", "src": "h", "w": C.ALWAYS, "cf": "high"}, [])
    b.intervals[(2, "R")].append((40.0, 46.0, hyd))
    g = b.assemble()
    cases = []
    for r in g.itertuples():
        rules = [{k: v for k, v in b.rules[int(i)].items() if v is not None} for i in r.r.split(",")] if r.r else []
        cases.append((rules, state(rules, T)["code"]))
    js = page.evaluate("""async (cases) => {
        const E = await import('./engine.js');
        const t = new Date(2026, 11, 3, 10, 30);
        return cases.map(([rules]) => { const s = E.state(rules, t); return [s.code, E.styleClass(s, 0, 999)]; });
    }""", cases)
    assert [c for c, _ in js] == [c for _, c in cases]
    assert {"notcity", "unknown", "free"} <= {k for _, k in js}
