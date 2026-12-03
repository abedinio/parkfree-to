"""Regression gate for the ticket validation (runs in the weekly rebuild after `make qa`).

Skipped unless data/work/validation/summary.json exists. Compares with the committed baseline,
docs/validation_baseline.json, using thresholds from config.yaml (validation.tolerance_pts, validation.min_lift).
"""
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "data" / "work" / "validation" / "summary.json"
BASELINE = ROOT / "docs" / "validation_baseline.json"
pytestmark = pytest.mark.skipif(not SUMMARY.exists(), reason="run `make validate` first")
V = yaml.safe_load(open(ROOT / "config.yaml"))["validation"]


@pytest.fixture(scope="module")
def runs():
    s = json.load(open(SUMMARY))
    if s.get("sample"):
        pytest.skip("summary.json comes from a --sample run")
    return s, json.load(open(BASELINE))


def test_primary_permissive_error_not_worse(runs):
    s, b = runs
    now, base = s["primary"]["metric"]["est"], b["primary_permissive"]
    assert 100 * (now - base) <= V["tolerance_pts"], (
        f"primary permissive-error rate rose from {base:.1%} to {now:.1%} (limit +{V['tolerance_pts']} pts)")


def test_time_control_lift(runs):
    s, _ = runs
    if "time_lift" not in s["primary"]:
        pytest.skip("controls were skipped")
    assert s["primary"]["time_lift"] >= V["min_lift"], f"time-control lift {s['primary']['time_lift']:.3f} < {V['min_lift']}"
