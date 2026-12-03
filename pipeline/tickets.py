"""Parking tickets: evidence and QA only, never a rule source (except the permit-hours estimate below).

The shipped model reads 2024 + 2025 (DEFAULT_YEARS). 2023 is downloaded for the validation permit holdout.

* permit_hours(): per street, the hours of day when code-29 tickets
  ("PARK PROHIBITED TIME NO PERMIT") are issued -> approximate permit hours.
* geocoded sign-based tickets for the QA conflict rate (see qa.py).
"""
from __future__ import annotations

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_YEARS = ("2024", "2025")


def con(years=DEFAULT_YEARS):
    files = ", ".join(f"'{ROOT / 'data' / 'raw' / 'tickets' / str(y) / '*.csv'}'" for y in years)
    c = duckdb.connect()
    c.sql(f"""create or replace view t as
        select date_of_infraction::varchar d, infraction_code::varchar code, infraction_description descr,
               lpad(time_of_infraction::varchar, 4, '0') hhmm, upper(trim(location1)) l1, upper(trim(location2)) l2,
               upper(trim(location3)) l3, upper(trim(location4)) l4
        from read_csv([{files}], all_varchar=true, ignore_errors=true, union_by_name=true, normalize_names=true)""")
    return c


def street_of(loc2: str) -> str:
    """'219 OSSINGTON AVE' -> 'OSSINGTON AVE'"""
    parts = (loc2 or "").split()
    while parts and (parts[0][0].isdigit() or parts[0] in ("REAR", "R")):
        parts = parts[1:]
    return " ".join(parts)


def permit_hours(min_tickets: int = 15, years=DEFAULT_YEARS) -> dict[str, dict]:
    """street (upper short name) -> when-object with ticket-derived hours (all days), from the code-29
    tickets of `years`. The default (2024-25) is what the shipped model uses; validation passes 2023-24."""
    c = con(years)
    df = c.sql("""
        select regexp_replace(l2, '^[0-9][0-9A-Z-]* ', '') street,
               cast(substr(hhmm,1,2) as int) h, count(*) n
        from t where code = '29' and l2 is not null and length(hhmm)=4
        group by 1, 2""").df()
    out = {}
    for street, g in df.groupby("street"):
        tot = g.n.sum()
        if tot < min_tickets:
            continue
        hist = [0] * 24
        for h, n in zip(g.h, g.n):
            if 0 <= h < 24:
                hist[h] += n
        peak = max(hist)
        active = [hist[h] >= max(2, 0.08 * peak) for h in range(24)]
        # most common permit period in Toronto: 12:01-7:00 a.m. (ref R16)
        for h in range(7):
            active[h] = True
        # fill enforcement gaps (shift changes) of <= 2 h
        for h in range(24):
            if not active[h] and any(active[(h - k) % 24] for k in (1, 2)) and any(active[(h + k) % 24] for k in (1, 2)):
                active[h] = True
        windows = []
        h = 0
        while h < 24:
            if active[h]:
                s = h
                while h < 24 and active[h]:
                    h += 1
                windows.append([127, s * 60 if s else 1, h * 60])
            else:
                h += 1
        out[street] = {"w": windows, "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0,
                       "n": int(tot)}
    return out
