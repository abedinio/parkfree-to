"""Green P (Toronto Parking Authority) car parks -> facility records with machine-readable rate cards.

Source: City of Toronto open data "Green P Parking" (green-p-parking-2019.json, not refreshed since 2019).
Each car park has a half-hour rate and a list of periods ("Monday - Friday") holding rate lines such as
"Day Maximum (7am - 6pm): $14.00", "Flat Rate (5am - 3pm): $6.00", "FREE PARKING BEFORE 5pm" or
"NO PARKING FROM 2AM - 5AM EVERY NIGHT". parse_card() turns those into the engine format
(see pipeline/offstreet/engine.py); anything it can't read is kept as text and lowers confidence.
"""
from __future__ import annotations

import html
import re

DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAY_RE = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*", re.I)
_TIME = r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?"
_RANGE = re.compile(_TIME + r"\s*(?:-|to|and|–)?\s*" + _TIME, re.I)
_MONEY = re.compile(r"\$\s*(\d+(?:\.\d{1,2})?)")


def clean(s: str | None) -> str:
    s = html.unescape(s or "").replace("Â", "").replace("\xa0", " ").replace("\r", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


def minutes(h: str, m: str | None, ap: str) -> int:
    h = int(h) % 12 + (12 if ap.lower() == "p" else 0)
    v = h * 60 + int(m or 0)
    return 1440 if v == 1439 else v          # "11:59 pm" means end of day


def time_range(s: str):
    m = _RANGE.search(s)
    if not m:
        return None
    a = minutes(m.group(1), m.group(2), m.group(3))
    b = minutes(m.group(4), m.group(5), m.group(6))
    return a, b


def cents(s: str):
    m = _MONEY.search(s or "")
    return round(float(m.group(1)) * 100) if m else None


def day_mask(title: str):
    """'Monday - Friday' -> (31, False); 'Saturday/Sunday/Holidays' -> (96, True). None if no day words."""
    t = clean(title).lower()
    t = re.sub(r"^(nday|onday)\b", "monday", t)           # truncated titles in the source
    hol = "holiday" in t
    if "weekend" in t:
        return 0b1100000, hol
    toks = [(m.start(), DAYS.index(next(d for d in DAYS if d.startswith(m.group(1).lower())))) for m in _DAY_RE.finditer(t)]
    if not toks:
        return (0, True) if hol else None
    mask = 0
    i = 0
    while i < len(toks):
        a = toks[i][1]
        if i + 1 < len(toks) and re.fullmatch(r"\s*(-|to|–)\s*", _between(t, toks[i], toks[i + 1])):
            b = toks[i + 1][1]
            d = a
            while True:
                mask |= 1 << d
                if d == b:
                    break
                d = (d + 1) % 7
            i += 2
        else:
            mask |= 1 << a
            i += 1
    return mask, hol


def _between(t, x, y):
    seg = t[x[0]:y[0]]
    seg = re.sub(r"^[a-z]+", "", seg)          # drop the rest of the first day word
    return seg


def parse_line(when: str, rate: str):
    """One rate line -> (entry | None, note | None, ok)."""
    w, r = clean(when), clean(rate)
    wl, rl = w.lower(), r.lower()
    if wl in ("please note", "please be advised") or "main level" in wl or "monthly permit" in wl:
        return None, r or None, True
    if wl == "event rate":
        return None, f"Event rate {r} when attended by a cashier", True
    rng = time_range(w)
    if "no max" in rl or "no day max" in rl:
        return None, None, True
    if rl in ("closed", "parking permit only"):
        if rng:
            return {"k": "closed", "s": rng[0], "e": rng[1]}, ("Permit parking only " if "permit" in rl else "Closed ") + w, True
        return None, r, False
    if rl == "free":
        if rng:
            return {"k": "free", "s": rng[0], "e": rng[1]}, None, True
        return {"k": "free", "s": 0, "e": 1440}, None, True
    c = cents(r)
    roll = re.search(r"(?:any|rolling|per)\s*(\d+)\s*(?:hr|hour)|(\d+)\s*hour rolling", wl)
    if c is not None and roll:
        return {"k": "roll", "h": int(roll.group(1) or roll.group(2)), "c": c}, None, True
    if c is not None and ("entering" in wl or "flat" in wl or (rng and not re.search(r"max", wl))):
        if rng:
            return {"k": "flat", "s": rng[0], "e": rng[1], "c": c}, None, True
    if c is not None and "max" in wl:
        if rng:
            return {"k": "max", "s": rng[0], "e": rng[1], "c": c}, None, True
        return {"k": "roll", "h": 24, "c": c}, None, True
    return None, f"{w}: {r}".strip(": "), not (w or r)


def parse_text_entry(text: str):
    """Rate lines that were typed into a title or note, e.g. 'Day maximum (7 am - 6 pm) - $7'."""
    t = clean(text)
    tl = t.lower()
    m = re.match(r"free parking before (\d{1,2})\s*([ap])m", tl)
    if m:
        return {"k": "free", "s": 0, "e": minutes(m.group(1), None, m.group(2))}
    m = re.match(r"rate 1/2 hr - \$(\d+(?:\.\d+)?)", tl)
    if m:
        return {"unit": round(float(m.group(1)) * 100)}
    if "maximum" in tl or "flat" in tl:
        if "no maximum" in tl or "no day max" in tl:
            return {"skip": True}
        rng = time_range(t)
        c = cents(t)
        if c is not None and rng:
            ent = re.search(r"entering " + _TIME + r"\s*-\s*" + _TIME, tl)
            until = re.search(r"until " + _TIME, tl)
            if ent and until:
                # "Day Maximum until 6 PM - $25.00 (Entering 6 AM - 10 AM)": a cap until 6 PM that
                # applies only if you arrive between 6 and 10 AM
                a = minutes(ent.group(1), ent.group(2), ent.group(3))
                b = minutes(ent.group(4), ent.group(5), ent.group(6))
                return {"k": "max", "s": a, "e": minutes(until.group(1), until.group(2), until.group(3)), "en": b, "c": c}
            return {"k": "max", "s": rng[0], "e": rng[1], "c": c}
    return None


def parse_addendum(text: str):
    t = clean(text)
    tl = t.lower()
    rng = time_range(t)
    if "no parking from" in tl and rng:
        return "closed", {"k": "closed", "s": rng[0], "e": rng[1] if rng[1] else 0}
    if "hours of operation" in tl and rng:
        return "hours", rng
    return "note", t


def parse_card(cp: dict):
    """-> (rate card r, notes, display card [[title, [[when, rate]...]]...], fully understood?, (open, close) | None)"""
    hh = cents(cp.get("rate_half_hour", "") and "$" + cp["rate_half_hour"])
    r = {"u": 30, "c": hh if hh else None, "p": []}
    notes, display, ok = [], [], True
    daily_closed = []
    pending = None
    for p in cp["rate_details"].get("periods", []):
        title = clean(p.get("title"))
        lines = [(clean(x.get("when")), clean(x.get("rate"))) for x in p.get("rates", [])]
        pending = None
        display.append([title, [[w, v] for w, v in lines if w or v]])
        dm = day_mask(title)
        cur = {"d": dm[0] if dm else None, "hol": dm[1] if dm else None, "e": []}
        r["p"].append(cur)
        if not dm:  # the title itself is a rate line
            for part in re.split(r"(?<=\.)\s+", title):
                if re.fullmatch(r"free parking", part.strip(), re.I):
                    continue
                e = parse_text_entry(part)
                if e and "k" in e:
                    cur["e"].append(e)
                elif e is None and part.strip() and "special" not in part.lower():
                    ok = False
                    notes.append(part)
        for w, v in lines:
            sub = day_mask(w) if w and not time_range(w) else None
            if sub and (not v or v.lower() in ("all day",) or v.lower().startswith("after")):
                if v:
                    # "FREE PARKING" block: ('Monday - Friday', 'AFTER 3pm') / ('Saturday & Sunday', 'ALL DAY')
                    m = re.match(r"after (\d{1,2})\s*([ap])m", v.lower())
                    s = minutes(m.group(1), None, m.group(2)) if m else 0
                    r["p"].append({"d": sub[0], "hol": sub[1], "e": [{"k": "free", "s": s, "e": 1440}]})
                else:  # sub-header inside a period, e.g. 'Friday' then its own maxima
                    cur = {"d": sub[0], "hol": sub[1], "e": []}
                    r["p"].append(cur)
                continue
            if not v and time_range(w) and "max" in w.lower():
                pending = (w, cur)
                continue
            e, note, good = parse_line(w, v)
            if e:
                cur["e"].append(e)
            if note:
                notes.append(note)
            ok &= good
        for n in p.get("notes", []) or []:
            n = clean(n)
            if not n:
                continue
            if pending and re.fullmatch(r"\$\s*\d+(\.\d+)?", n):
                e, _, _ = parse_line(pending[0], n)
                pending[1]["e"].append(e)
                pending = None
                continue
            e = parse_text_entry(n)
            if e and "k" in e:
                cur["e"].append(e)
            elif e and "unit" in e:
                cur["c"] = e["unit"]
            elif not (e and e.get("skip")):
                notes.append(n)
    hours = None
    for a in cp["rate_details"].get("addenda", []) or []:
        kind, val = parse_addendum(a)
        if kind == "closed":
            daily_closed.append(val)
        elif kind == "hours":
            hours = val
        elif val:
            notes.append(val)
    if pending:
        ok = False
    named = [p for p in r["p"] if p["d"] is not None]
    for p in r["p"]:
        if p["d"] is None:      # title was a rate line: it covers the days no other period names
            used = 0
            for q in named:
                used |= q["d"]
            p["d"] = (127 & ~used) or 127
            p["hol"] = not any(q["hol"] for q in named)
    if daily_closed:
        r["p"].append({"d": 127, "hol": True, "all": True, "e": daily_closed})
    # drop empty periods that only existed as headers
    r["p"] = [p for p in r["p"] if p["e"] or p.get("c")]
    notes = list(dict.fromkeys(n for n in notes if n and n.lower() not in ("if", "0", "carparks")))
    return r, notes, display, ok, hours


def facilities(raw: dict, as_of: str) -> list[dict]:
    out = []
    for cp in raw["carparks"]:
        r, notes, display, ok, hours = parse_card(cp)
        form = "multistorey" if cp.get("carpark_type") == "garage" else "surface"
        name = clean(cp["address"])
        hrs = None
        if hours:
            a, b = hours
            hrs = {"w": {"w": [[127, a, b]] if b > a else [[127, a, 1440], [127, 0, b]]}}
        if cp.get("is_under_construction"):
            notes.insert(0, "Listed as under construction in the source data.")
        cap = int(cp["capacity"]) if str(cp.get("capacity", "")).strip().isdigit() else None
        try:
            ht = float(cp.get("max_height") or 0) or None
        except ValueError:
            ht = None
        out.append({
            "id": f"gp{cp['id']}",
            "n": f"Green P: {name}",
            "op": "Toronto Parking Authority (Green P)",
            "ty": "municipal",
            "form": form,
            "ll": [round(float(cp["lng"]), 6), round(float(cp["lat"]), 6)],
            "acc": "public",
            "fee": "paid",
            "hrs": hrs,
            "mx": None,
            "r": r,
            "card": display,
            "notes": notes,
            "cap": cap,
            "ht": ht,
            "pay": [clean(x) for x in (cp.get("payment_methods") or [])],
            "ttc": bool(cp.get("is_ttc")),
            "src": "greenp",
            "upd": as_of,
            "cf": "medium" if ok else "low",
            "rok": ok,
            "url": cp.get("slug") or None,
        })
    return out
