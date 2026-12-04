"""Green P car parks with current rates, from the Green P website (Toronto Parking Authority).

Usage:
  python -m pipeline.greenp                     fetch (at most once a day), validate, parse, write web/data/greenp.json
  python -m pipeline.greenp --from-file F.json  use an API response saved from a browser instead of fetching
  python -m pipeline.greenp --from-csv F.csv    use rates collected from the car park pages (no coordinates; see greenp_csv.py)
  python -m pipeline.greenp --out X.json        write somewhere else (e.g. a dry run on another snapshot)

Source: https://parking.greenp.com/find-parking/ loads every car park with one request to an undocumented
endpoint, /api/carparks/?api_key=<KEY>&filter=1,2. The key is a public value in the site's own parking.js and is
read from it at run time; it is never stored. The endpoint can change or disappear, and the site sits behind
bot protection: a challenge page (HTML instead of JSON) or a 403 is reported, never worked around. Then the
pipeline keeps the last good web/data/greenp.json and you can save the response from your own browser and run
with --from-file. Standard library only (like pipeline/live/fetch_live.py).

Exit codes: 0 written; 1 the payload failed validation (previous output kept); 2 the fetch failed (previous
output kept). Raw snapshots go to data/raw/greenp/ (not committed); only derived fields are published.

Rates (rate_details) are hand-typed text. Each period title becomes a day mask (Mon = bit 0 ... Sun = bit 6, as in
pipeline/timeparse.py) plus a holiday flag; each rate line becomes {kind, start_min, end_min, amount, text} with
kind one of day_max, night_max, flat, max_24h, event, per_hour, free, other. Windows may cross midnight (end <=
start). Anything not understood goes to `unparsed` and the app shows the original text.

Cost estimate (estimate(); web/greenp.js mirrors it and tests compare them). For arrival t and a stay of s minutes:
  - changing_rates, or no parsed period for the day: null.
  - a `free` item whose window covers the whole stay on a matching day: 0.
  - with a half-hour rate: each started 30 minutes costs the half-hour rate. If the whole stay falls inside one
    maximum's window (day_max / night_max with a window) on a matching day, the cost is capped at that maximum
    (the lowest, if several). A max_24h caps each started 24 hours. If the stay only partly overlaps a maximum's
    window (it spans several windows), the result is null.
  - without a half-hour rate: a flat rate whose window contains the arrival time on a matching day; else null.
  - event rates and unparsed text never feed the estimate; if the arrival day's period has a line that could not
    be parsed (e.g. a rolling "any 10 hours" cap, CLOSED, permit only), the result is null.
A `0.00` half-hour rate means "no half-hour rate", never free: a car park is free only when a parsed `free` item
says so for that day and time.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "greenp"
OUT = ROOT / "web" / "data" / "greenp.json"
PARSE_REPORT = ROOT / "data" / "work" / "greenp_parse.json"
SOURCE_URL = "https://parking.greenp.com/find-parking/"
PARKING_JS = "https://parking.greenp.com/app/themes/greenp2022/_/js/parking.js"
API = "https://parking.greenp.com/api/carparks/?api_key={key}&filter=1,2"
UA = "parkfree-to/0.1 (+https://github.com/abedinio/parkfree-to)"
BBOX = (43.55, 43.86, -79.65, -79.10)           # lat min, lat max, lon min, lon max
COUNT = (150, 400)
REQUIRED = ("id", "address", "lat", "lng", "rate_half_hour", "carpark_type", "rate_details")
try:
    import certifi
    CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:  # pragma: no cover
    CTX = ssl.create_default_context()


class FetchError(Exception):
    pass


class ValidationError(Exception):
    pass


# ---------------------------------------------------------------- fetch
def http_get(url: str, tries: int = 3, timeout: int = 30) -> tuple[int, str, bytes]:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, */*"})
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                return r.status, r.headers.get("Content-Type", ""), r.read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                raise FetchError(f"HTTP {e.code} from {url.split('?')[0]}") from None
            last = e
        except Exception as e:  # noqa: BLE001 - network errors: retry with backoff
            last = e
        time.sleep(2 * 2 ** i)
    raise FetchError(f"{url.split('?')[0]}: {last}")


def api_key(js: str) -> str:
    m = re.search(r'urlGetListValue\s*=\s*["\'][^"\']*api_key=([0-9a-fA-F]{64})', js)
    if not m:
        raise FetchError("no API key found in parking.js (the site changed?)")
    return m.group(1)


def is_challenge(ctype: str, body: bytes) -> bool:
    head = body[:2000].lower()
    return "html" in (ctype or "").lower() or b"_incapsula_resource" in head or head.lstrip().startswith(b"<")


def fetch() -> bytes:
    _, _, js = http_get(PARKING_JS)
    key = api_key(js.decode("utf-8", "replace"))
    status, ctype, body = http_get(API.format(key=key))
    if is_challenge(ctype, body):
        raise FetchError(f"blocked: the API answered with a bot-protection challenge page ({ctype}, {len(body)} bytes), "
                         f"not JSON. Save the response from a browser and run with --from-file.")
    return body


# ---------------------------------------------------------------- validate
def is_onstreet_ev(c: dict) -> bool:
    """On-street EV chargers are listed with the car parks; they are not car parks and are left out."""
    t = f"{c.get('carpark_type', '')} {c.get('carpark_type_str', '')}".lower()
    return bool(re.search(r"on[- ]?street|\bev\b|charg", t))


def validate(payload) -> tuple[list[dict], list[str]]:
    """-> (car parks that pass, warnings). Raises ValidationError when the payload as a whole is unusable."""
    if not isinstance(payload, dict) or not isinstance(payload.get("carparks"), list):
        raise ValidationError("not a JSON object with a 'carparks' list")
    cps = payload["carparks"]
    if not COUNT[0] <= len(cps) <= COUNT[1]:
        raise ValidationError(f"{len(cps)} car parks, expected {COUNT[0]}-{COUNT[1]}")
    missing = {k for c in cps for k in REQUIRED if not isinstance(c, dict) or k not in c}
    if missing:
        raise ValidationError(f"required keys missing: {', '.join(sorted(missing))}")
    ok, warn = [], []
    for c in cps:
        if is_onstreet_ev(c):
            continue
        try:
            lat, lon = float(c["lat"]), float(c["lng"])
        except (TypeError, ValueError):
            warn.append(f"dropped car park {c.get('id')}: bad coordinates {c.get('lat')!r}, {c.get('lng')!r}")
            continue
        if not (BBOX[0] <= lat <= BBOX[1] and BBOX[2] <= lon <= BBOX[3]):
            warn.append(f"dropped car park {c.get('id')}: outside Toronto ({lat}, {lon})")
            continue
        hh = str(c.get("rate_half_hour") or "").strip()
        if hh:
            try:
                v = float(hh)
            except ValueError:
                warn.append(f"dropped car park {c.get('id')}: half-hour rate {hh!r} is not a number")
                continue
            if not 0 <= v <= 20:
                warn.append(f"dropped car park {c.get('id')}: half-hour rate {v} outside 0-20")
                continue
        ok.append(c)
    n_ev = sum(map(is_onstreet_ev, cps))
    if n_ev:
        warn.append(f"left out {n_ev} on-street EV chargers")
    if len(ok) < 0.9 * (len(cps) - n_ev):
        raise ValidationError(f"only {len(ok)} of {len(cps) - n_ev} car parks passed: " + "; ".join(warn[:5]))
    return ok, warn


# ---------------------------------------------------------------- text helpers
def plain(s) -> str:
    """Untrusted HTML -> plain text (the app escapes it again before display)."""
    s = re.sub(r"<\s*br\s*/?>|</p>|</li>", "\n", str(s or ""), flags=re.I)
    s = re.sub(r"<[^>]*>", "", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_RE = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b")


def norm_title(t: str) -> str:
    s = plain(t).lower().replace("–", "-").replace("—", "-")
    s = re.sub(r"^(?:n|on)day\b", "monday", s)                    # 'nday - Sunday', 'onday - Sunday'
    s = re.sub(r"\bsundat\b", "sunday", s)
    s = re.sub(r"-\s*&", "-", s)                               # 'Monday - & Friday'
    s = re.sub(r"\bholiday\b", "holidays", s)
    s = s.replace("&", " and ").replace("/", " , ")
    s = re.sub(r"\b(to|through|thru)\b", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def day_mask(text: str) -> tuple[int | None, bool]:
    """Title -> (day mask or None if it names no days, holidays flag)."""
    s = norm_title(text)
    hol = "holiday" in s
    bits = 0
    if re.search(r"\bweekends?\b", s):
        bits |= 0b1100000
    if re.search(r"\bweekdays?\b", s):
        bits |= 0b0011111
    if re.search(r"\b(daily|every ?day|7 days|all days)\b", s):
        bits |= 127
    toks = [(m.start(), m.end(), ["mon", "tue", "wed", "thu", "fri", "sat", "sun"].index(m.group(1)))
            for m in DAY_RE.finditer(s)]
    i = 0
    while i < len(toks):
        a = toks[i][2]
        if i + 1 < len(toks) and "-" in s[toks[i][1]:toks[i + 1][0]]:
            b = toks[i + 1][2]
            d = a
            while True:
                bits |= 1 << d
                if d == b:
                    break
                d = (d + 1) % 7
            i += 2
        else:
            bits |= 1 << a
            i += 1
    if not bits and not hol:
        return None, False
    return bits, hol


TIME_RE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)|\b(noon|midnight)\b", re.I)


def _mins(m) -> int:
    if m.group(4):
        return 720 if m.group(4).lower() == "noon" else 0
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3).lower()[0]
    h = h % 12 + (12 if ap == "p" else 0)
    v = h * 60 + mi
    return 1440 if v == 1439 else v                            # 11:59 pm = end of day


def window(text: str) -> tuple[int | None, int | None]:
    t = text.lower()
    for g in re.findall(r"\(([^()]*)\)", t):                     # hours in brackets win: 'After 4 pm Maximum (4pm - 6am)'
        if len(list(TIME_RE.finditer(g))) == 2 and "entering" not in t:
            t = g
            break
    ts = list(TIME_RE.finditer(t))
    if re.search(r"\bbefore\b", t) and len(ts) == 1:
        return 0, _mins(ts[0])
    if re.search(r"\buntil\b", t) and ts:
        return None, _mins(ts[0])
    if re.search(r"\bafter\b", t) and len(ts) == 1:
        return _mins(ts[0]), 1440
    if re.search(r"\ball day\b", t):
        return 0, 1440
    if len(ts) >= 2:
        return _mins(ts[0]), _mins(ts[1])
    return None, None


def amount(rate: str):
    r = (rate or "").strip()
    m = re.search(r"\$\s*(\d+(?:\.\d+)?)", r)
    if m:
        return float(m.group(1))
    return None


EV_RE = re.compile(r"electric|\bev\b|charg", re.I)
NOMAX_RE = re.compile(r"no (day )?max", re.I)


def kind_of(when: str, rate: str) -> str:
    w = when.lower()
    r = (rate or "").lower()
    if "event" in w:
        return "event"
    if re.search(r"per hour|hourly|/\s*hr\b|/\s*hour", w):
        return "per_hour"
    if re.search(r"any 24|24 ?h(ou)?r|rolling 24", w):
        return "max_24h"
    if re.search(r"flat|entering|evening rate", w):
        return "flat"
    if re.search(r"night max|evening max|overnight", w):
        return "night_max"
    if "day max" in w:
        return "day_max"
    if re.search(r"\bfree\b", w) or r.strip() in ("free",) or r.startswith("free"):
        return "free"
    if re.search(r"any \d+ ?h|rolling|per \d+ hour", w):
        return "other"                                          # rolling N-hour caps: shown as text
    if "max" in w:
        s, e = window(w)
        if s is None:
            return "other"
        return "day_max" if 300 <= s < 900 else "night_max"
    if DAY_RE.search(w) and not TIME_RE.search(w):
        return "days"                                           # a day name used as `when`
    if TIME_RE.search(w):
        return "bare"
    return "other"


def is_note(when: str, rate: str) -> bool:
    """A line that carries information but no rate (e.g. 'Please Note', 'MAIN LEVEL - PAY AND DISPLAY SECTION')."""
    if amount(rate) is not None or (rate or "").strip().lower() in ("free", "closed") or NOMAX_RE.search(rate or ""):
        return False
    if TIME_RE.search(when or "") or re.search(r"max|flat|rate|event|free|entering", when or "", re.I):
        return False
    return not re.search(r"after \d|all day", rate or "", re.I)


# ---------------------------------------------------------------- parse one car park
def parse_item(when: str, rate: str, period_kind: str | None = None) -> dict:
    when, rate = plain(when), plain(rate)
    k = kind_of(when, rate)
    s, e = window(when)
    if s is None and e is None and k != "days":
        s, e = window(rate)                                     # 'FREE PARKING: 6am - 5pm'
    item = {"kind": k, "start_min": s, "end_min": e, "amount": amount(rate), "text": f"{when}: {rate}".strip(": ").strip()}
    r = rate.lower()
    if r.strip() in ("free",) or r.startswith("free"):
        item["kind"], item["amount"] = "free", 0.0
    if NOMAX_RE.search(rate):
        item["no_max"] = True
        if k in ("other", "bare") and s is not None:
            item["kind"] = "day_max"
    if k == "days":
        d, hol = day_mask(when)
        item["days"], item["hol"] = d, hol
        rs, re_ = window(rate)
        item["start_min"], item["end_min"] = rs, re_
        item["kind"] = "free" if (period_kind == "free" or "free" in r) else "other"
        if item["kind"] == "free":
            item["amount"] = 0.0
    if "closed" in r:
        item["closed"] = True
        item["kind"] = "other"
    if period_kind == "free" and item["kind"] in ("bare", "other") and item["amount"] is None and not item.get("closed"):
        item["kind"], item["amount"] = "free", 0.0
    if (item["kind"] == "free" and item["start_min"] is None and item["end_min"] is None
            and not TIME_RE.search(f"{when} {rate}")):
        item["start_min"], item["end_min"] = 0, 1440                # 'Free' with no hours: all day
    return item


def parse_carpark(c: dict) -> dict:
    rd = c.get("rate_details") or {}
    periods, ev, notes, unparsed = [], [], [], []
    stats = {"titles": [], "items": []}

    for p in rd.get("periods") or []:
        title = plain(p.get("title"))
        rates = p.get("rates") or []
        pnotes = [plain(n) for n in (p.get("notes") or []) if plain(n)]
        if EV_RE.search(title):
            ev.append({"title": title, "rates": [parse_item(r.get("when", ""), r.get("rate", "")) for r in rates], "notes": pnotes})
            stats["titles"].append((title, "ev"))
            continue
        real = [r for r in rates if not is_note(r.get("when", ""), r.get("rate", ""))]
        notes += pnotes + [plain(f"{r.get('when', '')} {r.get('rate', '')}") for r in rates if r not in real]
        if not real:
            if title:
                notes.insert(0, title) if pnotes or rates else notes.append(title)
            stats["titles"].append((title, "notice"))
            continue
        days, hol = day_mask(title)
        pk = "free" if re.search(r"\bfree\b", title, re.I) else None
        title_item, title_partial = None, False
        if days is None and pk is None:
            # a title that is itself a rate ('Day Maximum (7am-6pm) for $8.00', 'No Day Maximum')
            ti = parse_item(title, title)
            ti["text"] = title
            whole = ti.get("no_max") or (ti["start_min"] is not None and ti["end_min"] is not None
                                         and len(re.findall(r"\$\s*\d", title)) <= 1)
            if ti["kind"] not in ("other", "bare", "days") and whole:
                title_item, days, hol = ti, 127, False
            elif ti["kind"] not in ("other", "bare", "days") or amount(title) is not None:
                # several rates in one title ('Day Maximum until 6 PM - $25.00 (Entering 6 AM - 10 AM). ...'):
                # shown as posted, and no estimate for this period
                unparsed.append(title)
                stats["items"].append((title, "unparsed"))
                days, hol, title_partial = 127, False, True
        if days is None and pk == "free":
            days, hol = 127, False                              # FREE PARKING: days come from its lines
        stats["titles"].append((title, "parsed" if days is not None else "unparsed"))
        items = [parse_item(r.get("when", ""), r.get("rate", ""), pk) for r in real]
        if title_item:
            items.insert(0, title_item)
        # bare windows inherit their neighbours' kind when that's unambiguous
        known = {i["kind"] for i in items if i["kind"] in ("flat", "day_max", "night_max", "free")}
        for i in items:
            if i["kind"] == "bare":
                i["kind"] = known.pop() if len(known) == 1 else "other"
                known = {x["kind"] for x in items if x["kind"] in ("flat", "day_max", "night_max", "free")}
        for i in items:
            if EV_RE.search(i["text"]) and i["kind"] in ("per_hour", "other"):
                ev.append({"title": title, "rates": [i], "notes": []})
                continue
            ok = i["kind"] != "other" and (i["amount"] is not None or i["kind"] == "free" or i.get("no_max"))
            if i["kind"] in ("day_max", "night_max", "flat", "free") and not i.get("no_max") \
                    and (i["start_min"] is None or i["end_min"] is None):
                ok = False                                      # a maximum, flat rate or free time with no usable hours
            stats["items"].append((i["text"].split(":")[0], i["kind"] if ok else "unparsed"))
            if not ok:
                unparsed.append(f"{title}: {i['text']}" if title else i["text"])
                i["kind"] = "other"
        if days is None:
            unparsed.extend(f"{title}: {i['text']}" for i in items if i["kind"] != "other")
            continue
        periods.append({"title": title, "days": days, "hol": hol, "free": pk == "free",
                        "partial": title_partial or any(i["kind"] == "other" for i in items),
                        "items": [i for i in items if i["kind"] != "other"]})
    # two rate sets for the same day (e.g. ATTENDED and UNATTENDED sections): which applies is unknown, no estimate
    caps = ("day_max", "night_max", "flat", "max_24h")
    for x in range(len(periods)):
        for y in range(x + 1, len(periods)):
            a_, b_ = periods[x], periods[y]
            if (a_["days"] & b_["days"] or (a_["hol"] and b_["hol"])) and \
                    {i["kind"] for i in a_["items"]} & {i["kind"] for i in b_["items"]} & set(caps):
                a_["partial"] = b_["partial"] = True
    for a in rd.get("addenda") or []:
        if plain(a):
            notes.append(plain(a))

    hh = str(c.get("rate_half_hour") or "").strip()
    try:
        half = float(hh) if hh else None
    except ValueError:
        half = None
    if not half:                                                # 0.00 means "no half-hour rate", not free
        half = None
    mp = str(c.get("monthly_permit_price") or "").strip()
    st = str(c.get("monthly_permit_status") or "").strip().lower()
    try:
        permit = float(re.sub(r"[^\d.]", "", mp)) if mp and st not in ("", "0", "false", "unavailable", "not available", "no") else None
    except ValueError:
        permit = None
    out = {
        "id": str(c["id"]), "name": plain(c.get("address")), "address": plain(c.get("address")),
        "lon": round(float(c["lng"]), 6), "lat": round(float(c["lat"]), 6),
        "type": "garage" if str(c.get("carpark_type", "")).lower() == "garage" else "surface",
        "ttc": str(c.get("is_ttc", "")).lower() == "true",
        "capacity": _int(c.get("capacity")), "max_height": _float(c.get("max_height")),
        "half_hour": half, "periods": periods, "ev": ev, "notes": notes, "unparsed": unparsed,
        "monthly_permit": permit, "payment_methods": [plain(x) for x in (c.get("payment_methods") or [])],
        "changing_rates": bool(c.get("changing_rates")) and str(c.get("changing_rates")).lower() != "false",
        "alert": plain(c.get("alert_box")) or None,
        "url": c.get("slug") if str(c.get("slug", "")).startswith("http") else SOURCE_URL,
    }
    return out, stats


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- cost estimate
def _hol(d: dt.date) -> bool:
    from .engine import is_holiday
    return is_holiday(d)


def periods_for(cp: dict, day: dt.date) -> list[dict]:
    ps = cp.get("periods") or []
    if _hol(day) and any(p["hol"] for p in ps):
        return [p for p in ps if p["hol"]]
    wd = day.weekday()
    return [p for p in ps if (p["days"] >> wd) & 1]


def _items(cp, day):
    for p in periods_for(cp, day):
        wd = day.weekday()
        for i in p["items"]:
            if i.get("days") is not None and not ((i["days"] >> wd) & 1) and not (i.get("hol") and _hol(day)):
                continue
            yield i


def _span(i, day: dt.date):
    """Window of item i on `day` as datetimes, or None."""
    if i["start_min"] is None or i["end_min"] is None:
        return None
    s = dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=i["start_min"])
    e = dt.datetime.combine(day, dt.time()) + dt.timedelta(minutes=i["end_min"])
    if e <= s:
        e += dt.timedelta(days=1)
    return s, e


def _windows(cp, t: dt.datetime, kinds):
    """Items of `kinds` with their windows, for windows starting today or yesterday (overnight)."""
    for back in (0, 1):
        day = t.date() - dt.timedelta(days=back)
        for i in _items(cp, day):
            if i["kind"] in kinds:
                w = _span(i, day)
                if w and (back == 0 or w[1].date() > day):
                    yield i, w


def estimate(cp: dict, t: dt.datetime, stay_min: int):
    """Estimated cost in dollars for parking `stay_min` minutes from t, or None ("see rates")."""
    if cp.get("changing_rates") or stay_min <= 0:
        return None
    end = t + dt.timedelta(minutes=stay_min)
    today = periods_for(cp, t.date())
    if not today and not periods_for(cp, t.date() - dt.timedelta(days=1)):
        return None
    if any(p.get("partial") for p in today):
        return None
    for i, (s, e) in _windows(cp, t, ("free",)):
        if s <= t and end <= e:
            return 0.0
    half = cp.get("half_hour")
    if half:
        cost = math.ceil(stay_min / 30) * half
        caps, partial = [], False
        for i, (s, e) in _windows(cp, t, ("day_max", "night_max")):
            if i.get("no_max") or i["amount"] is None:
                continue
            if s <= t and end <= e:
                caps.append(i["amount"])
            elif s < end and t < e:
                partial = True
        if caps:
            return round(min(cost, min(caps)), 2)
        if partial:
            return None
        m24 = [i["amount"] for i in _items(cp, t.date()) if i["kind"] == "max_24h" and i["amount"] is not None]
        if m24:
            cost = min(cost, min(m24) * math.ceil(stay_min / 1440))
        return round(cost, 2)
    for i, (s, e) in _windows(cp, t, ("flat",)):
        if s <= t < e and i["amount"] is not None:
            return round(i["amount"], 2)
    return None


def free_at(cp: dict, t: dt.datetime) -> bool:
    """Explicitly free at t (a parsed `free` item covers t). A 0.00 half-hour rate is not free."""
    return any(s <= t < e for _, (s, e) in _windows(cp, t, ("free",)))


# ---------------------------------------------------------------- export
def diff(old: dict | None, new: dict) -> list[str]:
    if not old:
        return [f"first build: {new['count']} car parks"]
    o = {c["id"]: c for c in old.get("carparks", [])}
    n = {c["id"]: c for c in new["carparks"]}
    out = [f"added: {i} {n[i]['address']}" for i in sorted(set(n) - set(o))]
    out += [f"removed: {i} {o[i]['address']}" for i in sorted(set(o) - set(n))]
    for i in sorted(set(o) & set(n)):
        if o[i].get("half_hour") != n[i].get("half_hour"):
            out.append(f"half-hour rate {i} {n[i]['address']}: {o[i].get('half_hour')} -> {n[i].get('half_hour')}")
        mx = lambda c: sorted((it["kind"], it["amount"]) for p in c.get("periods", []) for it in p["items"]  # noqa: E731
                              if it["kind"] in ("day_max", "night_max", "max_24h", "flat") and it["amount"] is not None)
        if mx(o[i]) != mx(n[i]):
            out.append(f"maxima/flat rates {i} {n[i]['address']}: {mx(o[i])} -> {mx(n[i])}")
    return out or ["no changes"]


def build(payload: dict, fetched_at: str) -> tuple[dict, dict, list[str]]:
    cps, warn = validate(payload)
    out, stats = [], {"titles": [], "items": []}
    for c in cps:
        o, s = parse_carpark(c)
        out.append(o)
        stats["titles"] += s["titles"]
        stats["items"] += s["items"]
    out.sort(key=lambda c: int(c["id"]) if c["id"].isdigit() else 10 ** 9)
    doc = {"fetched_at": fetched_at, "source_url": SOURCE_URL, "count": len(out), "carparks": out}
    return doc, stats, warn


def parse_report(stats: dict) -> dict:
    from collections import Counter
    t = Counter(stats["titles"])
    w = Counter(stats["items"])
    n_items = sum(w.values())
    ok_items = sum(v for (_, k), v in w.items() if k != "unparsed")
    return {
        "titles": {"distinct": len({x for x, _ in t}), "by_outcome": dict(Counter(k for (_, k) in stats["titles"])),
                   "unparsed": sorted({x for (x, k) in t if k == "unparsed"})},
        "rate_entries": {"total": n_items, "parsed": ok_items, "rate": ok_items / n_items if n_items else None,
                         "distinct_when": len({x for x, _ in w}),
                         "by_kind": dict(Counter(k for (_, k) in stats["items"])),
                         "unparsed": sorted({x for (x, k) in w if k == "unparsed"})},
    }


def write_atomic(path: Path, doc: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False))
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from-file", type=Path, help="API response saved from a browser")
    ap.add_argument("--from-csv", type=Path, help="rates collected from the Green P car park pages (pipeline/greenp_csv.py)")
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--force", action="store_true", help="fetch even if today's snapshot exists")
    a = ap.parse_args(argv)
    RAW.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    snap = RAW / f"carparks-{now:%Y-%m-%d}.json"
    try:
        if a.from_csv:
            from .greenp_csv import load
            payload, fetched_at, cwarn = load(a.from_csv)
            body = json.dumps(payload).encode()
            for w_ in cwarn:
                print("greenp csv:", w_)
            print(f"greenp: using {a.from_csv} (collected {fetched_at})")
        elif a.from_file:
            body = a.from_file.read_bytes()
            fetched_at = dt.datetime.fromtimestamp(a.from_file.stat().st_mtime, dt.timezone.utc).isoformat(timespec="seconds")
            print(f"greenp: using {a.from_file}")
        elif snap.exists() and not a.force:
            body = snap.read_bytes()                                # at most one fetch a day
            fetched_at = dt.datetime.fromtimestamp(snap.stat().st_mtime, dt.timezone.utc).isoformat(timespec="seconds")
            print(f"greenp: reusing today's snapshot {snap.name}")
        else:
            body = fetch()
            snap.write_bytes(body)
            fetched_at = now.isoformat(timespec="seconds")
            print(f"greenp: fetched {len(body):,} bytes")
    except (FetchError, OSError) as e:
        print(f"WARNING greenp: fetch failed, kept the previous {a.out.name}: {e}", file=sys.stderr)
        return 2
    try:
        payload = json.loads(body)
        doc, stats, warn = build(payload, fetched_at)
    except (ValueError, ValidationError) as e:
        print(f"ERROR greenp: validation failed, kept the previous {a.out.name}: {e}", file=sys.stderr)
        return 1
    for w_ in warn:
        print("greenp:", w_)
    old = None
    if a.out.exists():
        try:
            old = json.loads(a.out.read_text())
        except ValueError:
            old = None
    for line in diff(old, doc):
        print("greenp diff:", line)
    rep = parse_report(stats)
    PARSE_REPORT.parent.mkdir(parents=True, exist_ok=True)
    PARSE_REPORT.write_text(json.dumps(rep, indent=1))
    write_atomic(a.out, doc)
    r = rep["rate_entries"]
    print(f"greenp: {doc['count']} car parks -> {a.out}; rate entries parsed {r['parsed']}/{r['total']} "
          f"({100 * (r['rate'] or 0):.1f}%), titles unparsed {len(rep['titles']['unparsed'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
