"""Minimal Mapillary Graph API v4 client (standard library + certifi).

The token goes in the "Authorization: OAuth <token>" header (documented for Entity API calls), never in a URL,
so it does not end up in cached URLs, MANIFEST or logs. Errors are reported without the request headers.
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
GRAPH = "https://graph.mapillary.com"

try:
    import certifi
    CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    CTX = ssl.create_default_context()


class MapillaryError(RuntimeError):
    pass


def token() -> str:
    """MAPILLARY_TOKEN from the environment, else from ROOT/.env. Never printed."""
    t = os.environ.get("MAPILLARY_TOKEN", "").strip()
    if not t:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text().splitlines():
                k, _, v = line.partition("=")
                if k.strip() == "MAPILLARY_TOKEN":
                    t = v.strip().strip('"').strip("'")
    if not t:
        raise MapillaryError("MAPILLARY_TOKEN is not set (environment or .env)")
    return t


def get(path: str, params: dict | None = None, tries: int = 5, timeout: int = 60) -> dict:
    """GET a Graph API path (e.g. 'map_features' or an id) with query params; JSON back.
    Backs off on HTTP 429/5xx and on Mapillary's 'request limit reached' error (code 4)."""
    url = f"{GRAPH}/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params, safe=",")
    hdr = {"Authorization": f"OAuth {token()}", "User-Agent": "parkfree-to sign check"}
    delay = 5.0
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=timeout, context=CTX) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            body = e.read()[:500].decode("utf-8", "replace")
            limited = e.code == 429 or '"code":4' in body.replace(" ", "")
            if (limited or e.code >= 500) and i < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise MapillaryError(f"HTTP {e.code} for {path}: {body}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if i < tries - 1:
                time.sleep(delay)
                delay *= 2
                continue
            raise MapillaryError(f"network error for {path}: {e}") from None
    raise MapillaryError(f"gave up on {path}")


def download(url: str, dest: Path, timeout: int = 60) -> Path:
    """Fetch an image thumbnail URL (a signed CDN URL from the API, no token) to dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "parkfree-to sign check"}),
                                timeout=timeout, context=CTX) as r:
        dest.write_bytes(r.read())
    return dest
