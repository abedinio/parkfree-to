"""By-law time text -> a compact, date-aware "when" object.

Toronto's rules are not only weekly: alternate-side parking switches on the 16th
of each month (Apr-Nov), some rules apply in odd/even months, winter-only bans
run Dec 1 - Mar 31, and event bans have fixed dates. A 7x96 week grid cannot
express these, so each rule compiles to:

    {
      "w":  [[daymask, start_min, end_min], ...]   # Mon=bit0 ... Sun=bit6; end<=1440
      "md": [from_mmdd, to_mmdd] | None            # yearly range, may wrap (1201-0331)
      "m":  monthmask | None                        # Jan=bit0 ... Dec=bit11
      "dom": [lo, hi] | None                        # day of month, hi=31 means "last"
      "dr": ["YYYY-MM-DD", "YYYY-MM-DD"] | None     # absolute date range
      "xh": 0|1                                     # not on public holidays
      "hs": 0|1                                     # public holidays behave like Sunday
    }

The same object is evaluated in Python (QA, tests) and in the browser (app.js).
parse() returns (when, ok) where ok=False means some text was not understood.
"""
from __future__ import annotations

import datetime as dt
import re

ALL_DAYS = 0b1111111
DAY_WORDS = {
    "mon": 0, "monday": 0, "mondays": 0,
    "tue": 1, "tues": 1, "tuesday": 1, "tuesdays": 1,
    "wed": 2, "wednesday": 2, "wednesdays": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "thursdays": 3,
    "fri": 4, "friday": 4, "fridays": 4,
    "sat": 5, "saturday": 5, "saturdays": 5,
    "sun": 6, "sunday": 6, "sundays": 6,
}
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}
MON_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
DAY_RE = r"(mon(?:day)?s?|tues?(?:day)?s?|wed(?:nesday)?s?|thu(?:rs?)?(?:day)?s?|fri(?:day)?s?|sat(?:urday)?s?|sun(?:day)?s?)\.?"
CLOCK = r"(\d{1,2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?|noon|midnight)?"
ORD = r"(\d{1,2})(?:st|nd|rd|th)?"

RANGE_RE = re.compile(
    CLOCK + r"(?:\s*of one day)?\s*(?:to|-|–|until)\s*" + CLOCK +
    r"(?:\s*(?:of\s+)?the next(?: following)? day)?", re.I)
DAYRANGE_RE = re.compile(DAY_RE + r"\s*(?:to|-|–|through)\s*" + DAY_RE, re.I)
DAYSINGLE_RE = re.compile(r"\b" + DAY_RE, re.I)


def _mins(h: str, m: str | None, ap: str | None, is_end: bool) -> tuple[int, bool]:
    hh = int(h)
    mm = int(m or 0)
    ap_l = (ap or "").lower().replace(".", "").replace(" ", "")
    if ap_l == "noon":
        return 720, True
    if ap_l == "midnight":
        return (1440 if is_end else 0), True
    if ap_l == "pm" and hh != 12:
        hh += 12
    if ap_l == "am" and hh == 12:
        hh = 0
    v = hh * 60 + mm
    if is_end and v == 0:
        v = 1440
    if is_end and v == 1439:
        v = 1440
    return v, bool(ap_l)


def _md(month: str, day: str) -> int:
    return MONTHS[month.lower().rstrip(".")] * 100 + int(day)


def _day_bits(text: str) -> int:
    """Day spec like 'Mon. to Fri.', 'Sat. and Sun.', 'Mon., Wed. and Fri.'"""
    bits = 0
    for m in DAYRANGE_RE.finditer(text):
        a = DAY_WORDS[_dkey(m.group(1))]
        b = DAY_WORDS[_dkey(m.group(2))]
        i = a
        while True:
            bits |= 1 << i
            if i == b:
                break
            i = (i + 1) % 7
    rest = DAYRANGE_RE.sub(" ", text)
    for m in DAYSINGLE_RE.finditer(rest):
        bits |= 1 << DAY_WORDS[_dkey(m.group(1))]
    return bits


def _dkey(s: str) -> str:
    s = s.lower().rstrip(".")
    if s in DAY_WORDS:
        return s
    return s.rstrip("s") if s.rstrip("s") in DAY_WORDS else s[:3]


def parse(text: str | None) -> tuple[dict, bool]:
    w: dict = {"w": [], "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0}
    if text is None or not str(text).strip():
        w["w"] = [[ALL_DAYS, 0, 1440]]
        return w, False
    s = " " + re.sub(r"\s+", " ", str(text)).strip() + " "
    s = s.replace("’", "'").replace("–", "-")
    s = re.sub(r"\((?:[^)]*excepted|[^)]*vehicles?[^)]*)\)", " ", s, flags=re.I)  # "(buses excepted)"
    low = s.lower()

    # --- public holidays
    if re.search(r"except(?:[^,;]*?)public\s+holidays?", low):
        w["xh"] = 1
    elif re.search(r"public\s+holidays?", low):
        w["hs"] = 1
    s = re.sub(r"(?:,?\s*and\s+|,\s*)?(?:except\s+)?public\s+holidays?", " ", s, flags=re.I)

    # --- absolute date ranges (with years)
    ad = re.compile(r"(?:(?:from|and including)\s+)?(?:" + DAY_RE + r",?\s*)?" + MON_RE + r"\s*(\d{1,2}),?\s*(\d{4}),?\s*(?:to|-)\s*(?:and including\s+)?(?:" + DAY_RE + r",?\s*)?" + MON_RE + r"\s*(\d{1,2}),?\s*(\d{4})", re.I)
    m = ad.search(s)
    if m:
        g = m.groups()
        a = dt.date(int(g[3]), MONTHS[g[1].lower().rstrip(".")], int(g[2]))
        b = dt.date(int(g[7]), MONTHS[g[5].lower().rstrip(".")], int(g[6]))
        w["dr"] = [a.isoformat(), b.isoformat()]
        s = s[:m.start()] + " " + s[m.end():]

    # --- yearly ranges: "Dec. 1 of one year to Mar. 31 of the next following year", "Apr. 1 to Nov. 30",
    #     "1st day of Sept. to the last day of June the following year"
    yr = re.compile(r"(?:from\s+)?" + MON_RE + r"\s*" + ORD + r"(?:\s*of one year)?\s*(?:to|-)\s*" + MON_RE + r"\s*" + ORD + r"(?:\s*of the next following year)?", re.I)
    m = yr.search(s)
    if m:
        g = m.groups()
        w["md"] = [_md(g[0], g[1]), _md(g[2], g[3])]
        s = s[:m.start()] + " " + s[m.end():]
    else:
        yr2 = re.compile(r"(?:the\s+)?(1st|first) day of " + MON_RE + r"\s*(?:to|-)\s*the last day of " + MON_RE + r"(?:\s*(?:of\s+)?the (?:next )?following year)?", re.I)
        m = yr2.search(s)
        if m:
            g = m.groups()
            mo_a = MONTHS[g[1].lower().rstrip(".")]
            mo_b = MONTHS[g[2].lower().rstrip(".")]
            last = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mo_b - 1]
            w["md"] = [mo_a * 100 + 1, mo_b * 100 + last]
            s = s[:m.start()] + " " + s[m.end():]

    # --- day of month: "1st day to the 15th day of each month", "16th day to the last day", "The 15th day of each month"
    dom = re.compile(r"(?:from\s+)?(?:the\s+)?(first|1st|\d{1,2}(?:st|nd|rd|th)) day(?: of each month)?\s+to\s+(?:the\s+)?(last|\d{1,2}(?:st|nd|rd|th)) day(?: of each month)?", re.I)
    m = dom.search(s)
    if m:
        lo = 1 if m.group(1).lower() in ("first", "1st") else int(re.sub(r"\D", "", m.group(1)))
        hi = 31 if m.group(2).lower() == "last" else int(re.sub(r"\D", "", m.group(2)))
        w["dom"] = [lo, hi]
        s = s[:m.start()] + " " + s[m.end():]
    else:
        m = re.search(r"(?:the\s+)?(\d{1,2})(?:st|nd|rd|th) day of each month", s, re.I)
        if m:
            d = int(m.group(1))
            w["dom"] = [d, d]
            s = s[:m.start()] + " " + s[m.end():]

    # --- month lists: "May, Jul., Sep. and Nov."
    ml = re.compile(r"^\W*(" + MON_RE + r"(?:\s*(?:,|and)\s*" + MON_RE + r")*)\W*$", re.I)
    m = ml.match(s.strip())
    if m and not re.search(r"\d", s):
        mask = 0
        for mm_ in re.finditer(MON_RE, s, re.I):
            mask |= 1 << (MONTHS[mm_.group(1).lower().rstrip(".")] - 1)
        w["m"] = mask
        s = " "

    # --- sequential scan of time ranges and day specs
    tokens = []  # (pos, kind, value)
    for m in RANGE_RE.finditer(s):
        h1, m1, a1, h2, m2, a2 = m.groups()
        st, has1 = _mins(h1, m1, a1, False)
        en, has2 = _mins(h2, m2, a2, True)
        if not has2 and has1:  # "1:00 p.m. to 9:00" -> same meridiem
            en, _ = _mins(h2, m2, a1, True)
            if en <= st:
                en += 720
        if not has1 and has2:
            st2, _ = _mins(h1, m1, a2, False)
            st = st2 if st2 < en else st2 - 720
        tokens.append((m.start(), m.end(), "t", (st, en)))
    for m in re.finditer(r"\b(any ?time|all times|at all times)\b", s, re.I):
        tokens.append((m.start(), m.end(), "t", (0, 1440)))
    taken = [(a, b) for a, b, _, _ in tokens]
    rest_for_days = list(s)
    for a, b in taken:
        rest_for_days[a:b] = [" "] * (b - a)
    rest_s = "".join(rest_for_days)
    # day specs: contiguous runs of day words / connectors
    dayspec_re = re.compile(r"(?:except\s+(?:each\s+)?)?(?:each\s+)?" + DAY_RE + r"(?:\s*(?:,|and|to|-|through)?\s*" + DAY_RE + r")*", re.I)
    for m in dayspec_re.finditer(rest_s):
        txt = m.group(0)
        bits = _day_bits(txt)
        if txt.lower().startswith("except"):
            bits = ALL_DAYS & ~bits
        tokens.append((m.start(), m.end(), "d", bits))
    if re.search(r"\bdaily\b", rest_s, re.I):
        pass
    tokens.sort()

    windows: list[list[int]] = []
    pending: list[tuple[int, int]] = []
    last_days = None
    for _, _, kind, val in tokens:
        if kind == "t":
            pending.append(val)
        else:
            times = pending or [(0, 1440)]
            for st, en in times:
                windows.append([val, st, en])
            pending = []
            last_days = val
    for st, en in pending:
        windows.append([ALL_DAYS, st, en])
    if not tokens:
        if w["md"] or w["m"] or w["dom"] or w["dr"]:
            windows = [[ALL_DAYS, 0, 1440]]

    # split windows that cross midnight
    out = []
    for days, st, en in windows:
        if en > st:
            out.append([days, st, en])
        else:  # crosses midnight
            out.append([days, st, 1440])
            nxt = ((days << 1) | (days >> 6)) & ALL_DAYS
            if en > 0:
                out.append([nxt, 0, en])
    w["w"] = _merge(out)

    # leftover check
    covered = list(s)
    for a, b, _, _ in tokens:
        covered[a:b] = [" "] * (b - a)
    left = "".join(covered).lower()
    left = re.sub(r"\b(and|to|from|inclusive|of|each|month|the|daily|only|between|except|day|days|week|following|next|year|one|including|a)\b", " ", left)
    left = re.sub(r"[\s,.;:()\-–/]+", "", left)
    ok = bool(w["w"]) and left == ""
    if not w["w"]:
        w["w"] = [[ALL_DAYS, 0, 1440]]
    return w, ok


def _merge(ws):
    seen = []
    for x in ws:
        if x not in seen:
            seen.append(x)
    return seen


# ---------------------------------------------------------------- evaluation
def active(when: dict, t: dt.datetime, is_holiday: bool = False) -> bool:
    """Is the rule in force at local datetime t?"""
    d = t.date()
    if when.get("dr"):
        a, b = (dt.date.fromisoformat(x) for x in when["dr"])
        if not (a <= d <= b):
            return False
    if when.get("md"):
        a, b = when["md"]
        x = d.month * 100 + d.day
        if a <= b:
            if not (a <= x <= b):
                return False
        elif not (x >= a or x <= b):
            return False
    if when.get("m") and not (when["m"] >> (d.month - 1)) & 1:
        return False
    if when.get("dom"):
        lo, hi = when["dom"]
        if not (lo <= d.day <= hi):
            return False
    wd = d.weekday()
    if is_holiday:
        if when.get("xh"):
            return False
        if when.get("hs"):
            wd = 6
    mins = t.hour * 60 + t.minute
    return any((days >> wd) & 1 and st <= mins < en for days, st, en in when["w"])


if __name__ == "__main__":
    import csv
    import sys
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "data" / "work" / "time_strings.csv"
    tot = good = 0
    bad = []
    for row in csv.DictReader(open(path)):
        n = int(row["n"])
        _, ok = parse(row["s"])
        tot += n
        good += n * ok
        if not ok:
            bad.append((n, row["s"]))
    print(f"parsed {good}/{tot} = {good/tot:.1%} (by count); {len(bad)} distinct unparsed")
    for n, s in sorted(bad, reverse=True)[: int(sys.argv[1]) if len(sys.argv) > 1 else 25]:
        print(n, repr(s))
