"""Python mirror of web/engine.js: state of a curb piece at a datetime.

Used by tests, validation cases and the ticket QA. Keep in sync with engine.js.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

import holidays as hol_lib

from .timeparse import active as when_active

DEFAULT_MAX = 180
PRI = {"TEMP": 1, "NO_STOPPING": 2, "NO_STANDING": 3, "NO_PARKING": 4, "RESERVED": 4, "UNUSABLE": 4,
       "UNKNOWN": 5, "NOT_CITY": 5, "PAID": 6, "PERMIT": 7, "PERMIT_POSSIBLE": 7, "FREE_LIMIT": 8}


@lru_cache(maxsize=None)
def _hols(year: int):
    h = hol_lib.Canada(subdiv="ON", years=year)
    days = set(h.keys())
    # Toronto by-laws treat the Civic Holiday (1st Monday of August) as a public holiday
    d = dt.date(year, 8, 1)
    while d.weekday() != 0:
        d += dt.timedelta(days=1)
    days.add(d)
    return days


def is_holiday(d: dt.date) -> bool:
    return d in _hols(d.year)


def rule_active(rule: dict, t: dt.datetime, holiday: bool) -> bool:
    ds = t.date().isoformat()
    if rule.get("eff") and ds < rule["eff"]:
        return False
    if rule.get("exp") and ds > rule["exp"]:
        return False
    w = {"w": [[127, 0, 1440]], **(rule.get("w") or {})}
    return when_active(w, t, holiday)


def state(rules: list[dict], t: dt.datetime, permit_area: str | None = None, accessible: bool = False) -> dict:
    holiday = is_holiday(t.date())
    act = [r for r in rules if rule_active(r, t, holiday)]
    best = None
    for r in act:
        code = r["c"]
        if code in ("PERMIT", "PERMIT_POSSIBLE") and permit_area and r.get("area") == permit_area:
            continue
        if code == "PAID" and accessible:
            continue
        p = PRI.get(code, 9)
        if best is None or p < best[0]:
            best = (p, r, code)
    # a by-law exemption from the general time limit (GTHA, e.g. Mississauga Schedule 1) replaces that limit while active
    exempt = [r["mx"] for r in act if r["c"] == "FREE_LIMIT" and r.get("mx") and r.get("k") == "limit_exemption"]
    limits = exempt or [r["mx"] for r in act if r["c"] == "FREE_LIMIT" and r.get("mx")]
    limit = min(limits) if limits else None
    if best is None or best[2] == "FREE_LIMIT":
        return {"code": "FREE", "max": limit or DEFAULT_MAX, "rules": act}
    if best[2] == "PAID":
        mx = min(best[1].get("mx") or DEFAULT_MAX, limit or 10 ** 9)
        return {"code": "PAID", "max": mx, "fee": best[1].get("fee"), "rules": act}
    return {"code": best[2], "rule": best[1], "rules": act}


def free_until(rules, t: dt.datetime, horizon_min: int = 7 * 24 * 60, **opts):
    s0 = state(rules, t, **opts)
    if s0["code"] not in ("FREE", "PAID"):
        return None, 0, s0
    x = t.replace(second=0, microsecond=0)
    x = x + dt.timedelta(minutes=15 - x.minute % 15)
    while (x - t).total_seconds() / 60 < horizon_min:
        if state(rules, x, **opts)["code"] != s0["code"]:
            break
        x += dt.timedelta(minutes=15)
    change = round((x - t).total_seconds() / 60)
    return (None if change >= horizon_min else x), min(change, s0.get("max") or DEFAULT_MAX), s0
