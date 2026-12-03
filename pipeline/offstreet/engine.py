"""Off-street rate engine (Python). Mirrors web/offstreet.js; tests compare the two.

A facility's rate card ("r") is:
    {"u": 30, "c": 150,                  # base price: c cents per u minutes (c None = unknown)
     "p": [ {"d": 31, "hol": false,      # period: weekday mask (Mon = bit 0), applies on holidays?
             "c": 100,                   # optional per-period unit price override
             "all": false,               # true: applies every day incl. holidays (e.g. nightly closure)
             "e": [ {"k": "max",  "s": 420, "e": 1080, "c": 1400},   # cap for slots in 7am-6pm
                    {"k": "flat", "s": 300, "e": 900,  "c": 500},    # flat price if you ARRIVE 5am-3pm
                    {"k": "free", "s": 0,   "e": 1020},               # no charge in this window
                    {"k": "closed","s": 120, "e": 300},               # no parking in this window
                    {"k": "roll", "h": 24,  "c": 1000} ] } ]}         # cap per N hours from arrival
Windows are minutes after midnight of the period's day; e <= s means the window runs past midnight.

Facility-level fields used here: fee ('free' | 'paid' | 'unknown'), hrs (when-object of opening hours,
a curb-rule-shaped {"w": when}; None = open 24/7 or unknown), mx (max stay in minutes or None).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from pipeline.engine import is_holiday, rule_active

STEP = 15


def _periods(r: dict, day: date) -> list[dict]:
    ps = r.get("p") or []
    always = [p for p in ps if p.get("all")]
    rest = [p for p in ps if not p.get("all")]
    if is_holiday(day) and any(p.get("hol") for p in rest):
        return [p for p in rest if p.get("hol")] + always
    wd = day.weekday()
    return [p for p in rest if (p.get("d", 0) >> wd) & 1] + always


def _covers(en: dict, day: date, x: datetime) -> bool:
    if "s" not in en:
        return True
    m = (x - datetime.combine(day, datetime.min.time())).total_seconds() / 60
    s, e = en["s"], en["e"]
    end = e if e > s else e + 1440
    return s <= m < end


def _arrived_in(en: dict, day: date, t0: datetime | None) -> bool:
    """Entries with "en" (arrival window end) apply only if you arrived between s and en on that day."""
    if "en" not in en:
        return True
    if t0 is None:
        return False
    m0 = (t0 - datetime.combine(day, datetime.min.time())).total_seconds() / 60
    return en["s"] <= m0 < en["en"]


def entries_at(r: dict | None, x: datetime, t0: datetime | None = None):
    """[(period index, entry index, entry, period, service day)] in force at x (t0 = arrival time)."""
    out = []
    if not r:
        return out
    for back in (0, 1):
        day = x.date() - timedelta(days=back)
        for p in _periods(r, day):
            pi = r["p"].index(p)
            for ei, en in enumerate(p.get("e", [])):
                if en["k"] == "roll":
                    if back == 0:
                        out.append((pi, ei, en, p, day))
                    continue
                if _covers(en, day, x) and _arrived_in(en, day, t0):
                    if back == 1 and en["e"] > en["s"]:
                        continue  # same-day window from yesterday can't reach today
                    out.append((pi, ei, en, p, day))
    return out


def is_open(f: dict, x: datetime) -> bool:
    if f.get("hrs") and not rule_active(f["hrs"], x, is_holiday(x.date())):
        return False
    return not any(en["k"] == "closed" for _, _, en, _, _ in entries_at(f.get("r"), x))


def is_free_at(f: dict, x: datetime) -> bool:
    if f.get("fee") == "free":
        return True
    return any(en["k"] == "free" for _, _, en, _, _ in entries_at(f.get("r"), x))


def open_until(f: dict, t: datetime, horizon: int = 7 * 1440):
    """First moment after t when the facility closes (None if not within the horizon)."""
    x = t.replace(second=0, microsecond=0)
    x += timedelta(minutes=STEP - x.minute % STEP)
    while (x - t).total_seconds() / 60 < horizon:
        if not is_open(f, x):
            return x
        x += timedelta(minutes=STEP)
    return None


def max_stay(f: dict, t: datetime) -> float:
    """Minutes you may stay if you arrive at t (inf = no limit known). 0 if closed at t."""
    if not is_open(f, t):
        return 0
    u = open_until(f, t)
    m = (u - t).total_seconds() / 60 if u else math.inf
    return min(m, f["mx"]) if f.get("mx") else m


def can_stay(f: dict, t: datetime, stay: int) -> bool:
    """Open for the whole stay (checked every 15 minutes) and within the max stay."""
    if f.get("mx") and stay > f["mx"]:
        return False
    if not f.get("hrs") and not f.get("r"):
        return True
    m = 0
    while m < stay:
        if not is_open(f, t + timedelta(minutes=m)):
            return False
        m += STEP if m else (STEP - t.minute % STEP or STEP)
    return True


def cost(f: dict, t: datetime, stay: int) -> dict:
    """Price in cents to park `stay` minutes from arrival t.

    {"cents": int | None, "known": bool, "ok": bool}
    ok False   = you can't stay that long (closes, or longer than the max stay)
    known False = some part of the stay has no published price
    """
    if not can_stay(f, t, stay):
        return {"cents": None, "known": False, "ok": False}
    if f.get("fee") == "free":
        return {"cents": 0, "known": True, "ok": True}
    r = f.get("r")
    if not r:
        return {"cents": None, "known": False, "ok": True}
    # flat rate if you arrive inside its window (covers the stay; closures are checked above)
    for _, _, en, p, _ in entries_at(r, t):
        if en["k"] == "flat":
            return {"cents": en["c"], "known": True, "ok": True}
    unit = r.get("u") or 30
    groups: dict = {}
    total, known = 0, True
    for i in range(math.ceil(stay / unit)):
        x = t + timedelta(minutes=i * unit)
        ents = entries_at(r, x, t)
        if any(en["k"] == "free" for _, _, en, _, _ in ents):
            continue
        per = [p for _, _, _, p, _ in ents] or _periods(r, x.date())
        c = next((p["c"] for p in per if p.get("c") is not None), r.get("c"))
        if c is None:
            known = False
            continue
        key = None
        for pi, ei, en, _, day in ents:
            if en["k"] == "max":
                key = (pi, ei, day.isoformat())
                cap = en["c"]
                break
            if en["k"] == "roll":
                key = (pi, ei, (i * unit) // (en["h"] * 60))
                cap = en["c"]
                break
        if key is None:
            total += c
        else:
            g = groups.setdefault(key, [0, cap])
            g[0] += c
    total += sum(min(s, cap) for s, cap in groups.values())
    if not known and total == 0:
        return {"cents": None, "known": False, "ok": True}
    return {"cents": total, "known": known, "ok": True}
