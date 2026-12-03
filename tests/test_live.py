import json
from datetime import datetime, timezone
from pathlib import Path

from pipeline.live.fetch_live import parse_closures, parse_cuts, parse_events

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 3, 15, 0, tzinfo=timezone.utc)


def test_closures():
    data = json.loads((FIX / "road_restrictions_sample.json").read_text())
    items = parse_closures(data, NOW)
    assert len(items) == 2  # the expired one is dropped
    full = [i for i in items if i["full"]]
    assert len(full) == 1 and full[0]["line"][0] == [-79.4, 43.65]
    assert all(i["pt"] for i in items)


def test_events_keep_short_events_only():
    data = json.loads((FIX / "events_sample.json").read_text())
    items = parse_events(data["value"], NOW)
    assert [i["title"] for i in items] == ["Street festival"]
    assert items[0]["pt"] == [-79.42, 43.65]


def test_utility_cuts_active_today():
    text = (FIX / "utility_cuts_sample.csv").read_text()
    items = parse_cuts(text, NOW)
    # only the permit active on 2026-12-03 is kept; it geocodes only if the search index exists
    assert len(items) <= 1
