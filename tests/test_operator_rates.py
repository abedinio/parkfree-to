"""Operator rates for named-operator lots (pipeline/operator_rates.py) and their display in the app."""
import functools
import http.server
import json
import threading
from pathlib import Path

import pytest

from pipeline import operator_rates as O

WEB = Path(__file__).resolve().parent.parent / "web"


def test_app_id():
    assert O.app_id("node/775896052") == "osm-n775896052"
    assert O.app_id("way/19930010") == "osm-w19930010"
    assert O.app_id("relation/6485216") == "osm-r6485216"
    assert O.app_id("lot 5") is None


def test_build():
    src = {"built": "2026-12-03", "lots": {
        "node/1": {"status": "Rate found", "osm_operator": "Impark", "hourly": "$8.00/hr", "match": "high",
                   "notes": "<b>Height</b> 6'2\"", "url": "https://lots.impark.com/x", "source": "Impark"},
        "way/2": {"status": "Not public", "osm_operator": "TTC", "url": "javascript:alert(1)", "source": "OSM"},
        "way/3": {"status": "Free", "osm_operator": "GO Transit", "source": "GO Transit"},
        "bad": {"status": "Free"},
    }}
    doc, warn = O.build(src, {"osm-n1", "osm-w2"})
    assert doc["count"] == 2 and doc["built"] == "2026-12-03"
    assert doc["lots"]["osm-n1"]["notes"] == "Height 6'2\""
    assert "url" not in doc["lots"]["osm-w2"]                                # only https links
    assert any("way/3" in w for w in warn) and any("bad" in w for w in warn)


@pytest.fixture(scope="module")
def page():
    pw = pytest.importorskip("playwright.sync_api")
    if not (WEB / "data" / "operator_rates.json").exists():
        pytest.skip("run `make operator-rates RATES=...` first")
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
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(f"http://127.0.0.1:{srv.server_port}/index.html#lat=43.64655&lon=-79.38553&z=16.0&t=2026-12-08T0900")
        pg.wait_for_function("window.__pf && window.__pf.LOTS.list.length > 0", timeout=30000)
        pg.wait_for_timeout(500)
        yield pg, errors
        b.close()
    srv.shutdown()


def test_card_shows_operator_rates(page):
    pg, errors = page
    rates = json.loads((WEB / "data" / "operator_rates.json").read_text())["lots"]
    lid = next(k for k, v in rates.items() if v["status"] == "Rate found" and v.get("match") == "high" and v.get("hourly"))
    pg.evaluate(f"() => window.__pf.openLot('{lid}')")
    body = pg.inner_text("#sheetBody")
    assert "Operator rates" in body and rates[lid]["hourly"] in body and "Rates posted at the lot apply." in body
    assert not errors, errors


def test_not_public_lots_hidden(page):
    pg, _ = page
    rates = json.loads((WEB / "data" / "operator_rates.json").read_text())["lots"]
    hidden = [k for k, v in rates.items() if v["status"] in ("Not public", "Not parking")]
    shown = pg.evaluate("""(ids) => { const p = window.__pf; const in_ = ids.filter((id) => p.LOTS.byId.has(id));
        p.map.jumpTo({ center: p.LOTS.byId.get(in_[0]).ll, zoom: 15 }); return in_; }""", hidden)
    pg.evaluate("() => window.__pf.refresh()")
    pg.wait_for_timeout(300)
    on_map = pg.evaluate("(ids) => window.__pf.map.getSource('lots')._data.features.filter((f) => ids.includes(f.properties.id)).length", shown)
    near = pg.evaluate("() => window.__pf.map.getSource('lots')._data.features.length")
    assert shown and near > 0 and on_map == 0
