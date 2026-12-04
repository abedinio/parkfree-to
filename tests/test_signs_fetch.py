"""Mapillary client: the token goes in the Authorization header, never in the URL; bbox chunks stay small."""
import io
import json

from pipeline.signs import fetch, mly


def test_token_in_header_not_url(monkeypatch):
    monkeypatch.setenv("MAPILLARY_TOKEN", "MLY|1|secret-test-token")
    seen = {}

    def fake(req, timeout, context):
        seen["url"], seen["auth"] = req.full_url, req.get_header("Authorization")
        return io.BytesIO(json.dumps({"data": []}).encode())

    monkeypatch.setattr(mly.urllib.request, "urlopen", fake)
    mly.get("map_features", {"bbox": "1,2,3,4", "fields": "id"})
    assert "secret-test-token" not in seen["url"] and "access_token" not in seen["url"]
    assert seen["auth"] == "OAuth MLY|1|secret-test-token"


def test_boxes_under_api_limit():
    bs = list(fetch.boxes([43.6330, 43.6480, -79.4060, -79.3600], 0.005))
    assert bs and all((b[2] - b[0]) * (b[3] - b[1]) < 0.01 for b in bs)
    assert min(b[0] for b in bs) == -79.406 and max(b[2] for b in bs) == -79.36
