"""Green P rates from a CSV collected from the parking.greenp.com car park pages -> the API's shape.

Used when the API can't be read (python -m pipeline.greenp --from-csv FILE). The CSV has one row per car park:
Car park #, Address, Type, Spaces, Half-hour rate, the four day/night maximums, Other rates and specials,
EV charging rates, Monthly permit, Status, Full rate text (as posted), Page. Its header says day maximums are
7am-6pm and night maximums 6pm-7am unless another window is shown; lines without a window get those.

The full rate text is the source for periods: day lines ("Monday – Friday", "Weekend Rates:") start a period,
"when: rate" lines are its rates, and other lines become notices. Everything then goes through the same validation,
parser and estimate as the API. The CSV has no coordinates: they come from the City's 2019 Green P file by car park
number, else from Address Points (number + street), else the car park is left out and reported.
Standard library only.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OLD = ROOT / "data" / "raw" / "offstreet" / "green-p-parking.json"
ADDR = ROOT / "data" / "raw" / "address_points.csv"

DAYWORD = re.compile(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b|\bweekends?\b|\bholidays?\b|\bdaily\b", re.I)
RATEWORD = re.compile(r"\$|\bfree\b|no (day )?max|closed|\bmax", re.I)
HALF_HOUR_LINE = re.compile(r"^\$?[\d.]+\s*/\s*half hour$|^(rate )?(1/2|half) ?h(ou)?r\b|^half hour\b|^rate per 1/2", re.I)
NOTICE = re.compile(r"^\*\*|no parking|not available|^note\b|^please|permit|entry between|enforced", re.I)
TIME = re.compile(r"\d\s*(am|pm)|noon|midnight", re.I)
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def collected_at(first_lines: list[str]) -> str:
    """'collected Dec 3, 2026' in the CSV's header lines -> ISO date (else today)."""
    m = re.search(r"collected (\w{3})\w* (\d{1,2}), (\d{4})", " ".join(first_lines))
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2))).isoformat()
    return dt.date.today().isoformat()


def split_rate(line: str) -> tuple[str, str]:
    """'Night Maximum (6pm – 7am): $8.00' -> (when, rate). Separators: ':' or a dash before $/FREE/NO MAX."""
    m = re.match(r"^(.*?)\s*[–—-]\s*(\$.*|free.*|no (?:day )?max.*)$", line, re.I)
    seps = [i for i, ch in enumerate(line) if ch == ":" and not line[i + 1:i + 2].isdigit()]
    if seps:
        i = seps[-1]
        if line[i + 1:].strip():
            return line[:i].strip(), line[i + 1:].strip()
        return line[:i].strip(), ""
    if m:
        return m.group(1).strip(), m.group(2).strip()
    return line, line


def default_window(when: str) -> str:
    """Day/night maximums without hours get the CSV's stated defaults (7am-6pm, 6pm-7am)."""
    if TIME.search(when):
        return when
    if re.search(r"\bnight max|evening max|overnight max", when, re.I):
        return f"{when} (6pm - 7am)"
    if re.search(r"\bday max|daytime max", when, re.I) or re.fullmatch(r"\s*max(imum)?\.?\s*", when, re.I):
        return f"{when} (7am - 6pm)"
    return when


def is_title(line: str) -> bool:
    """A heading: day names (or 'Weekend Rates') and no rate on the line."""
    s = line.rstrip(":").strip()
    if re.fullmatch(r"free parking", s, re.I):
        return True
    if "$" in s or len(s) > 70:
        return False
    if DAYWORD.search(s) and not re.search(r"\bmax|free|closed|after|all day|before|\d\s*(am|pm)", s, re.I):
        return True
    return False


def periods(text: str) -> list[dict]:
    out: list[dict] = []
    cur = None
    for raw in (text or "").splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line or HALF_HOUR_LINE.search(line):
            continue
        if is_title(line):
            cur = {"title": line.rstrip(":").strip(), "rates": []}
            out.append(cur)
            continue
        # 'Monday – Friday: Day Maximum (7am – 6pm): $19.00' -> its own period
        m = re.match(r"^([^:$]+?):\s*(.+:.+)$", line)
        if m and is_title(m.group(1)):
            w, r = split_rate(m.group(2))
            out.append({"title": m.group(1).strip(), "rates": [{"when": default_window(w), "rate": r}]})
            cur = None
            continue
        in_free = cur is not None and re.fullmatch(r"free parking", cur["title"], re.I)
        if (RATEWORD.search(line) or (in_free and ":" in line)) and not NOTICE.search(line):
            if cur is None:
                cur = {"title": "", "rates": []}
                out.append(cur)
            w, r = split_rate(line)
            cur["rates"].append({"when": default_window(w), "rate": r})
        else:
            out.append({"title": line.rstrip(":"), "rates": []})        # a notice
            cur = None if cur is None or cur["rates"] else cur
    for p in out:                                                       # rates under no day heading: every day
        if p["rates"] and not p["title"]:
            p["title"] = "Monday - Sunday"
    return out


def ev_period(text: str) -> list[dict]:
    rates = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if line and "$" in line:
            w, r = split_rate(line)
            rates.append({"when": f"EV charging {w}".strip(), "rate": r})
        elif line:
            rates.append({"when": f"EV charging: {line}", "rate": ""})
    return [{"title": "Electric Vehicle Charging", "rates": rates}] if rates else []


def _num(s: str) -> str:
    m = re.search(r"\d+(?:\.\d+)?", (s or "").replace(",", ""))
    return m.group(0) if m else ""


TYPES = {"st", "ave", "rd", "blvd", "dr", "cres", "crt", "pl", "lane", "ln", "crcl", "sq", "way", "terr", "gdns", "pkwy"}
SUFFIX = {"street": "st", "avenue": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "crescent": "cres",
          "court": "crt", "place": "pl", "lane": "lane", "circle": "crcl", "terrace": "terr", "gardens": "gdns", "square": "sq", "west": "w", "east": "e",
          "north": "n", "south": "s", "cres": "cres", "blvd": "blvd", "st": "st", "ave": "ave", "rd": "rd", "dr": "dr"}


def _street_key(s: str) -> str:
    """Street name without its type word: 'Eglinton Ave W' and 'Eglinton West' -> 'eglinton w'."""
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(toronto|ontario|on)\b.*$", "", s)
    return " ".join(w for w in (SUFFIX.get(w, w) for w in s.split()) if w not in TYPES)


def _parts(address: str):
    for part in re.split(r"\s[–—-]\s", address)[::-1]:
        m = re.match(r"^\s*(\d+)\s+([^,]+)", part)
        if m:
            yield int(m.group(1)), _street_key(m.group(2))


def address_index(streets: set[str]) -> dict[str, dict[int, tuple[float, float]]]:
    """street key -> {number: (lat, lon)} for the streets asked for."""
    idx: dict[str, dict[int, tuple[float, float]]] = {}
    if not ADDR.exists():
        return idx
    with open(ADDR, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            k = _street_key(r.get("LINEAR_NAME_FULL") or "")
            n = (r.get("ADDRESS_NUMBER") or "").strip()
            if k not in streets or not n.isdigit():
                continue
            m = re.search(r"\[\[?\s*([-0-9.]+),\s*([-0-9.]+)", r.get("geometry") or "")
            if m:
                idx.setdefault(k, {}).setdefault(int(n), (float(m.group(2)), float(m.group(1))))
    return idx


def geocode(address: str, idx) -> tuple[tuple[float, float], bool] | None:
    """-> ((lat, lon), exact). Falls back to the nearest number on the same side (same parity) within 10."""
    for n, street in _parts(address):
        nums = idx.get(street, {})
        if n in nums:
            return nums[n], True
        near = sorted((abs(k - n), k) for k in nums if k % 2 == n % 2 and abs(k - n) <= 10)
        if near:
            return nums[near[0][1]], False
    return None


def load(path: Path) -> tuple[dict, str, list[str]]:
    """CSV -> ({'carparks': [...]} in the API's shape, collected date, warnings)."""
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    rows = list(csv.reader(path.open(encoding="utf-8-sig", newline="")))
    h = next(i for i, r in enumerate(rows) if r and r[0].strip().lower().startswith("car park #"))
    hdr = rows[h]
    data = [dict(zip(hdr, r)) for r in rows[h + 1:] if r and r[0].strip()]
    old = {}
    if OLD.exists():
        d = json.loads(OLD.read_text())
        old = {str(c["id"]): c for c in (d["carparks"] if isinstance(d, dict) else d)}
    need = [r for r in data if r["Car park #"].strip() not in old]
    idx = address_index({k for r in need for _, k in _parts(r["Address"])})
    warn, out = [], []
    for r in data:
        cid = r["Car park #"].strip()
        status = (r.get("Status") or "").strip()
        if status.lower() == "closed":
            warn.append(f"left out car park {cid} {r['Address']}: closed")
            continue
        if cid in old:
            lat, lon = float(old[cid]["lat"]), float(old[cid]["lng"])
        else:
            g = geocode(r["Address"], idx)
            if not g:
                warn.append(f"left out car park {cid} {r['Address']}: no coordinates (not in the 2019 file or Address Points)")
                continue
            (lat, lon), exact = g
            warn.append(f"car park {cid} {r['Address']}: placed from Address Points" + ("" if exact else " (nearest house number)"))
        text = r.get("Full rate text (as posted)") or ""
        permit = (r.get("Monthly permit") or "").strip()
        out.append({
            "id": cid, "address": r["Address"].strip().rstrip(","), "lat": lat, "lng": lon,
            "rate_half_hour": _num(r.get("Half-hour rate")),
            "carpark_type": (r.get("Type") or "").strip().lower(), "carpark_type_str": r.get("Type"),
            "is_ttc": bool(old.get(cid, {}).get("is_ttc")) and str(old.get(cid, {}).get("is_ttc")).lower() == "true",
            "capacity": _num(r.get("Spaces")), "max_height": old.get(cid, {}).get("max_height"),
            "rate_details": {"periods": periods(text) + ev_period(r.get("EV charging rates"))},
            "monthly_permit_price": _num(permit) if permit.startswith("$") else "",
            "monthly_permit_status": "available" if permit.startswith("$") else "",
            "payment_methods": [], "changing_rates": bool(re.search(r"rates are changing", text, re.I)),
            "alert_box": status if status else None,
            "slug": (r.get("Page") or "").strip(),
        })
    return {"carparks": out}, collected_at(lines[:3]), warn
