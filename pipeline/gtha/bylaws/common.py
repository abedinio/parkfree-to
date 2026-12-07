"""Shared helpers for GTHA by-law schedules: PDF column tables, time text, street networks on the ORN.

PDF tables: most municipal schedules are text PDFs laid out in columns without ruling lines (COLUMN 1 HIGHWAY,
COLUMN 2 SIDE, COLUMN 3 BETWEEN, COLUMN 4 TIMES ...). read_table() takes the column x positions from the header
line and starts a new row where the vertical gap to the previous line is larger than a wrapped line's.

Time text: canon_time() rewrites the many local spellings ("Monday - Friday 8:30 am - 3:30 pm September 1 to June 30",
"10a.m/5p.m Mon.-Sat.") to the form pipeline.timeparse.parse() reads ("8:30 a.m. to 3:30 p.m., Monday to Friday,
September 1 to June 30"). Words it does not recognise make the rule UNKNOWN, as for Toronto.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
import pdfplumber

from ...streets import Network, split_suffix
from ...timeparse import parse

# ------------------------------------------------------------------ PDF tables


def read_table(pdf: Path, header: dict[str, str] | list[str], row_gap: float = 16.0, cell_gap: float = 12.0,
               page_re: str | None = None) -> list[dict]:
    """header: the table's fields in column order (a dict's keys, e.g. {"highway": "HIGHWAY", "side": "SIDE", ...}).
    Columns are anchored on the page's "COLUMN 1 ... COLUMN n" line and snapped to where cell text starts (cells are
    left-aligned, headings centred). A new row starts where the vertical gap to the previous line is larger than a
    wrapped line's. Returns rows as {field: text, "page": n}."""
    fields = list(header)
    rows = []
    cur, bounds = None, None
    with pdfplumber.open(pdf) as doc:
        for pno, page in enumerate(doc.pages):
            if page_re and not re.search(page_re, page.crop((0, 0, page.width, min(page.height, 200))).extract_text()
                                         or "", re.I | re.M):
                continue                      # another part of a multi-part schedule (page_re picks the part)
            words = page.extract_words(x_tolerance=1.5, y_tolerance=2)
            lines: dict[float, list] = {}
            for w in words:
                key = next((k for k in lines if abs(k - w["top"]) <= 2.5), None)
                lines.setdefault(key if key is not None else w["top"], []).append(w)
            col_top, anchors = None, []
            for top in sorted(lines):
                ws = sorted(lines[top], key=lambda w: w["x0"])
                xs = [w["x0"] for w in ws if re.fullmatch(r"COLUMN\s*\d*", w["text"], re.I)]
                if len(xs) >= 2:
                    col_top, anchors = top, xs
                    break
            if col_top is not None and len(anchors) == len(fields):
                # where cell text starts: first word of a line or a word after a wide gap
                starts = []
                for top in lines:
                    if top <= col_top:
                        continue
                    ws = sorted(lines[top], key=lambda w: w["x0"])
                    prev = None
                    for w in ws:
                        if prev is None or w["x0"] - prev["x1"] > 6:
                            starts.append(w["x0"])
                        prev = w
                bins: dict[int, int] = {}
                for x in starts:
                    bins[round(x / 3)] = bins.get(round(x / 3), 0) + 1
                peaks = sorted((b * 3, n) for b, n in bins.items() if n >= 3)
                cols = []
                for ax in anchors:
                    near = [(abs(x - ax), x) for x, n in peaks if ax - 90 <= x <= ax + 10]
                    cols.append(min(near)[1] if near else ax)
                bounds = [(x - 3, f) for x, f in zip(cols, fields)]
            elif col_top is not None or bounds is None:
                continue                      # a different table, or no layout known yet
            else:
                col_top = -1.0                # continuation page: keep the previous page's columns
            last_top, in_data = None, False
            for top in sorted(t for t in lines if t > col_top + 2):
                ws = sorted(lines[top], key=lambda w: w["x0"])
                text = " ".join(w["text"] for w in ws)
                letters = re.sub(r"[^A-Za-z]", "", text)
                if re.search(r"Revision/Printing|Revision Date|^By-?law (?:No\.? )?93-93|^BY-LAW|^Page \d+|"
                             r"^THE TRAFFIC BY-LAW|^SCHEDULE\b|^S C H E D U L E", text, re.I):
                    continue
                if re.match(r"^\d+\s+Amending\b|^Footnotes?\b", text, re.I):
                    break                                      # footnotes: end of the table on this page
                if not in_data and letters.isupper():
                    continue                                   # header words under the COLUMN line
                in_data = True
                if re.fullmatch(r"-?\s*\d{1,3}\s*-?", text.strip()):
                    continue
                # cells = runs of words without a wide gap; a cell goes to the column its centre falls in
                runs, prev = [], None
                for w in ws:
                    if prev is None or w["x0"] - prev["x1"] > cell_gap:
                        runs.append([w])
                    else:
                        runs[-1].append(w)
                    prev = w
                def col(x):
                    k = 0
                    for i, (bx, _) in enumerate(bounds):
                        if x >= bx:
                            k = i
                    return k

                cells: dict[str, list] = {}
                for run in runs:
                    # words go to the column their left edge is in; a short cell whose centre is in a later column
                    # (a centred cell that starts left of its column) moves there as a whole
                    centre = (run[0]["x0"] + run[-1]["x1"]) / 2
                    shift = col(centre) if run[-1]["x1"] - run[0]["x0"] < 160 else 0
                    for w in run:
                        k = max(col(w["x0"]), shift if col(w["x0"]) == col(run[0]["x0"]) else 0)
                        cells.setdefault(bounds[k][1], []).append(w["text"])
                first_col = fields[0] in cells or fields[1] in cells
                new = cur is None or (last_top is not None and top - last_top > row_gap) or \
                    (last_top is None and first_col)
                if new:
                    if cur:
                        rows.append(cur)
                    cur = {f: "" for f in fields}
                    cur["page"] = pno + 1
                for f, t in cells.items():
                    cur[f] = (cur[f] + " " + " ".join(t)).strip()
                last_top = top
    if cur:
        rows.append(cur)
    for r in rows:
        r[fields[0]] = re.sub(r"^\d{1,4}\s*(?=[A-Z][a-z])", "", r[fields[0]])   # item / footnote numbers before the name
    return rows


# ------------------------------------------------------------------ time text
DAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|thurs|thur|thu|fri|sat|sun)s?\.?(?![a-z])"
DAYS_RE = re.compile(rf"\b({DAY})(?:\s*(?:-|–|to|through|/|thru)\s*({DAY}))?(?:\s*(?:,|&|and)\s*({DAY}))?(?:,?\s*inclusive)?",
                     re.I)
T = r"(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)?"
TIMES_RE = re.compile(rf"(?<![\d/]){T}\s*(?:-|–|to|/)\s*{T}|\b(noon|midnight)\s*(?:-|–|to)\s*{T}|{T}\s*(?:-|–|to)\s*(noon|midnight)",
                      re.I)
MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
SEASON_RE = re.compile(rf"\b{MONTH}\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:-|–|to|through|and)\s*{MONTH}\s*(\d{{1,2}})(?:st|nd|rd|th)?",
                       re.I)
HOL_RE = re.compile(r"(?:,?\s*(?:excluding|except|excepting)\s*(?:statutory\s+|public\s+)?holidays?|"
                    r"(?:statutory\s+|public\s+)?holidays?\s+(?:excepted|exempted|exempt))", re.I)
ANY_RE = re.compile(r"\b(any\s*time|at\s+all\s+times|all\s+times|24\s*hours?|all\s+days)\b", re.I)
FILLER = re.compile(r"\b(and|inclusive|daily|from|between|only|incl|the|of|each|day|days|year|a|annually)\b|[&,.;:()\-–/]",
                    re.I)
MONTHS_ONLY_RE = re.compile(rf"\b{MONTH}\s*(?:-|–|to|through|/)\s*{MONTH}(?!\s*\d)", re.I)
LAST_DAY = {"jan": 31, "feb": 28, "mar": 31, "apr": 30, "may": 31, "jun": 30, "jul": 31, "aug": 31, "sep": 30,
            "oct": 31, "nov": 30, "dec": 31}
FULL = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday", "sat": "Saturday",
        "sun": "Sunday"}


def _day(s: str) -> str:
    return FULL[s.lower()[:3]]


def _t(h, m, ap, other_ap=None) -> str:
    ap = (ap or other_ap or "").lower().replace(".", "").replace(" ", "")
    h = int(h)
    if not ap:
        ap = "am" if 6 <= h < 12 else "pm"
    return f"{h}:{m or '00'} {'a.m.' if ap.startswith('a') else 'p.m.'}"


def canon_time(raw: str) -> tuple[str, bool]:
    """Local time text -> (canonical text for timeparse.parse, fully understood?)."""
    s = re.sub(r"\s+", " ", (raw or "").replace("’", "'")).strip()
    s = re.sub(r"(\d):\s*([ap]\.?\s?m)", r"\1 \2", s, flags=re.I)          # "9:p.m." -> "9 p.m."
    s = re.sub(r"(\d)\.(\d{2})\b", r"\1:\2", s)                            # "8.00 am"
    s = re.sub(r"(\d{1,2}):\s+([ap]\.?m)", r"\1 \2", s, flags=re.I)
    if not s:
        return "Anytime", True
    rest = s
    times = []
    for m in TIMES_RE.finditer(s):
        g = m.groups()
        if g[0]:
            times.append(f"{_t(g[0], g[1], g[2], g[5])} to {_t(g[3], g[4], g[5], None)}")
        elif g[6]:
            times.append(f"{g[6].lower()} to {_t(g[7], g[8], g[9])}")
        else:
            times.append(f"{_t(g[10], g[11], g[12])} to {g[13].lower()}")
        rest = rest.replace(m.group(0), " ", 1)
    days = []
    for m in DAYS_RE.finditer(rest):
        a, b, c = m.groups()
        if b and "/" in m.group(0) and c is None:
            days.append(f"{_day(a)} to {_day(b)}")        # "Monday/Friday" is a range in these schedules
        elif b:
            days.append(f"{_day(a)} to {_day(b)}")
        else:
            days.append(_day(a))
        if c:
            days.append(_day(c))
    rest = DAYS_RE.sub(" ", rest)
    seasons = []
    for m in SEASON_RE.finditer(rest):
        seasons.append(f"{FULL_MONTH[m.group(1)[:3].lower()]} {int(m.group(2))} to "
                       f"{FULL_MONTH[m.group(3)[:3].lower()]} {int(m.group(4))}")
    rest = SEASON_RE.sub(" ", rest)
    for m in MONTHS_ONLY_RE.finditer(rest):
        a, b = m.group(1)[:3].lower(), m.group(2)[:3].lower()
        seasons.append(f"{FULL_MONTH[a]} 1 to {FULL_MONTH[b]} {LAST_DAY[b]}")
    rest = MONTHS_ONLY_RE.sub(" ", rest)
    hol = bool(HOL_RE.search(rest))
    rest = HOL_RE.sub(" ", rest)
    anyt = bool(ANY_RE.search(rest))
    rest = ANY_RE.sub(" ", rest)
    rest = re.sub(r"\b(?:weekdays?)\b", lambda m: days.append("Monday to Friday") or " ", rest, flags=re.I)
    rest = re.sub(r"\b(?:weekends?)\b", lambda m: days.append("Saturday and Sunday") or " ", rest, flags=re.I)
    left = FILLER.sub(" ", rest).strip()
    parts = []
    if times:
        parts.append(" and ".join(times))
    elif not anyt and not days and not seasons:
        return s, False
    if days:
        parts.append(", ".join(days) if len(days) > 1 else days[0])
    if seasons:
        parts.append(seasons[0])
    if hol:
        parts.append("except public holidays")
    text = ", ".join(parts) if parts else "Anytime"
    when, ok = parse(text)
    return text, ok and not left and len(seasons) <= 1


FULL_MONTH = {"jan": "January", "feb": "February", "mar": "March", "apr": "April", "may": "May", "jun": "June",
              "jul": "July", "aug": "August", "sep": "September", "oct": "October", "nov": "November",
              "dec": "December"}


# ------------------------------------------------------------------ ORN street network for the Toronto locator
CLASS_MAP = {"Arterial": "Minor Arterial", "Collector": "Collector", "Local / Street": "Local",
             "Local / Unknown": "Local", "Local / Strata": "Other", "Alleyway / Laneway": "Laneway",
             "Service": "Access Road", "Freeway": "Expressway", "Expressway / Highway": "Expressway",
             "Ramp": "Expressway Ramp", "Rapid Transit": "Busway"}


ORDINALS = ["first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth", "eleventh",
            "twelfth", "thirteenth", "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth", "nineteenth",
            "twentieth"]


def words_ordinals(name: str) -> str:
    """'10TH LINE WEST' -> 'tenth line west' (by-laws spell ordinals out; ORN uses digits)."""
    return re.sub(r"\b(\d{1,2})(?:st|nd|rd|th)\b",
                  lambda m: ORDINALS[int(m.group(1)) - 1] if 1 <= int(m.group(1)) <= 20 else m.group(0), name, flags=re.I)


def network(roads: gpd.GeoDataFrame, key: str | list[str], snap_m: float = 1.0) -> Network:
    """A pipeline.streets.Network over one municipality's ORN segments (both sides counted), so the Toronto
    Locator (pipeline.locate) can place 'X and Y' / 'a point N metres ...' descriptions on it. Node ids come from
    segment end points snapped to snap_m."""
    keys = [key] if isinstance(key, str) else list(key)
    r = roads[roads.muni_l.isin(keys) | roads.muni_r.isin(keys)]
    nodes: dict[tuple, int] = {}

    def node(xy):
        k = (round(xy[0] / snap_m), round(xy[1] / snap_m))
        return nodes.setdefault(k, len(nodes) + 1)

    frm = [node(g.coords[0]) for g in r.geometry]
    to = [node(g.coords[-1]) for g in r.geometry]
    e = gpd.GeoDataFrame({
        "CENTRELINE_ID": r.index.astype("int64"),
        "name": [split_suffix(words_ordinals(n))[0] if n else "" for n in r.name],
        "LINEAR_NAME_FULL": [n.title() for n in r.name], "LINEAR_NAME_FULL_LEGAL": [n.title() for n in r.name],
        "FROM_INTERSECTION_ID": np.array(frm, dtype="int64"), "TO_INTERSECTION_ID": np.array(to, dtype="int64"),
        "FEATURE_CODE_DESC": [CLASS_MAP.get(c, "Local") for c in r["class"]],
        "ONEWAY_DIR_CODE": [0 if f in ("Both", "") else 1 for f in r.flow], "flow": r.flow.values,
        "muni": keys[0], "parkable": True, "length_m": r.length_m.values,
    }, geometry=r.geometry.values, crs=r.crs, index=r.index)
    net = Network(edges=e)
    idx: dict[str, list[int]] = {}
    road = e[e.FEATURE_CODE_DESC != "Laneway"]
    for eid, nm in zip(road.index, road.name):
        if nm:
            idx.setdefault(nm, []).append(int(eid))
    # regional road numbers as names: "Regional Road 4" (ORN ROUTE_NUMBER, e.g. '4' or '19; 25')
    if "route" in r:
        for eid, rt in zip(r.index, r.route):
            for n in str(rt or "").split(";"):
                if n.strip():
                    idx.setdefault(f"regional road {n.strip()}", []).append(int(eid))
    net.name_index = idx
    net._names = list(idx.keys())
    for eid, a, b, geom, cls in zip(e.index, e.FROM_INTERSECTION_ID, e.TO_INTERSECTION_ID, e.geometry,
                                    e.FEATURE_CODE_DESC):
        net.node_xy.setdefault(int(a), geom.coords[0])
        net.node_xy.setdefault(int(b), geom.coords[-1])
        net.node_edges.setdefault(int(a), []).append(int(eid))
        net.node_edges.setdefault(int(b), []).append(int(eid))
        if cls != "Laneway":
            net.node_degree_roads[int(a)] = net.node_degree_roads.get(int(a), 0) + 1
            net.node_degree_roads[int(b)] = net.node_degree_roads.get(int(b), 0) + 1
    return net


# ------------------------------------------------------------------ location text
LOC_FIXES = [
    (r"\s*&\s*", " and "), (r"^between\s+", ""), (r"\bentire\s+(?:roadway|road|street|length)\b.*", "Entire length"),
    (r"\b(?:the\s+)?(north|south|east|west)(?:erly)?\s+(?:city\s+)?(?:limit|end|terminus)\s+of\s+(?:the\s+)?(?:road(?:way)?|street|court|crescent|cul-de-sac)\b(?:\s*\([^)]*\))?",
     r"the \1 limit"),
    (r"\b(north|south|east|west)\s+(?:city\s+)?(?:limit|end)\s+of\s+(?:the\s+)?(?:road(?:way)?|street)\b", r"the \1 limit"),
    (r"\b(?:the\s+)?(north|south|east|west)(?:erly)?\s+terminus\b", r"the \1 limit"),
    (r"\b(north|south|east|west)\s+city\s+limit\b", r"the \1 limit"),
    (r"^(north|south|east|west)(?:erly)?\s+(?:property\s+)?limit\s+of\s+(?=[A-Z])", ""),
    (r"\b(and|to)\s+(north|south|east|west)(?:erly)?\s+(?:property\s+)?limit\s+of\s+(?=[A-Z])", r"\1 "),
    (r"\b(and|to)\s+(north|south|east|west)(?:erly)?\s+limit\b", r"\1 the \2 limit"),
    (r"(\d)\s*-\s*metres", r"\1 metres"), (r"\bmeters?\b", "metres"), (r"\bDive\b", "Drive"),
    (r"\bnorth[\s-]+easterly\b", "northeast"), (r"\bnorth[\s-]+westerly\b", "northwest"),
    (r"\bsouth[\s-]+easterly\b", "southeast"), (r"\bsouth[\s-]+westerly\b", "southwest"),
    (r"\s*\((?:approx[^)]*|\d+\s*(?:feet|ft)[^)]*)\)", ""),
]
NAME_ABBR = [(r"\bCrt\b\.?", "Court"), (r"\bCt\b\.?", "Court"), (r"\bCres\b\.?", "Crescent"), (r"\bCir\b\.?", "Circle"),
             (r"(?<=\w )Rd\b\.?", "Road"), (r"(?<=\w )St\b\.?(?! [A-Z][a-z]+ (?:Street|Road|Avenue))", "Street"),
             (r"(?<=\w )Dr\b\.?", "Drive"), (r"(?<=\w )Blvd\b\.?", "Boulevard"), (r"(?<=\w )Ave?\b\.?", "Avenue"),
             (r"(?<=\w )Pl\b\.?", "Place"), (r"(?<=\w )Terr?\b\.?", "Terrace"),
             (r"\bGdns\b\.?", "Gardens"), (r"\bTr\b\.?", "Trail"), (r"\bPkwy\b\.?", "Parkway"), (r"\bLn\b\.?", "Lane")]


def fix_name(s: str) -> str:
    s = words_ordinals(re.sub(r"\s+", " ", s or "").strip())
    m = re.match(r"^(.+?),\s*(The)$", s, re.I)            # "Chase, The" -> "The Chase"
    if m:
        s = f"The {m.group(1)}"
    for pat, rep in NAME_ABBR:
        s = re.sub(pat, rep, s)
    return s


def fix_location(s: str) -> str:
    s = words_ordinals(re.sub(r"\s+", " ", s or "").strip())
    for pat, rep in LOC_FIXES:
        s = re.sub(pat, rep, s, flags=re.I)
    s = re.sub(r"\b([A-Z][\w']+(?: [A-Z][\w']+)*), The\b", r"The \1", s)
    for pat, rep in NAME_ABBR:
        s = re.sub(pat, rep, s)
    return s.strip()


def fix_side(s: str) -> str:
    s = re.sub(r"\([^)]*\)", "", s or "").strip()
    words = re.findall(r"north|south|east|west|both", s, re.I)
    if not words or "both" in [w.lower() for w in words] or len(words) > 1:
        return "both"                         # multi-side entries ("East, South, West") cover the street's curbs
    return words[0].lower()


from ...locate import DIRSUFFIX, Locator  # noqa: E402


class GthaLocator(Locator):
    """The Toronto locator on an ORN network. A name without a direction also means its directional parts
    (ORN has a few 'BRITANNIA ROAD' segments beside many 'BRITANNIA ROAD EAST/WEST')."""

    def __init__(self, net, features=None):
        super().__init__(net, features)
        self._flow = dict(zip(self.e.index.astype(int), self.e["flow"])) if "flow" in self.e else {}

    @lru_cache(maxsize=50_000)
    def street(self, name: str, muni: str | None):
        """The Toronto street graph plus virtual links (routing only, no curb) across divided roads: ORN draws them
        as two one-way carriageways joined only at their ends, so a stretch from a point on one carriageway to a
        point on the other would otherwise be routed the long way round."""
        ids, g = super().street(name, muni)
        e = self.e
        vec: dict[int, np.ndarray] = {}
        for i in ids:
            fl = e.at[i, "ONEWAY_DIR_CODE"] if "ONEWAY_DIR_CODE" in e else 0
            if not fl:
                continue
            geom = self._geom[i]
            (x0, y0), (x1, y1) = geom.coords[0], geom.coords[-1]
            v = np.array([x1 - x0, y1 - y0]) * (1 if self._flow.get(i, "Positive") == "Positive" else -1)
            n = np.linalg.norm(v)
            if n:
                for node in (self._from[i], self._to[i]):
                    vec[node] = vec.get(node, np.zeros(2)) + v / n
        nodes = [n for n in vec if np.linalg.norm(vec[n]) > 0]
        if len(nodes) < 2:
            return ids, g
        xy = np.array([self.net.node_xy[n] for n in nodes])
        unit = {n: vec[n] / np.linalg.norm(vec[n]) for n in nodes}
        vk = min([k for _, _, k in g.edges(keys=True) if k < 0], default=0) - 1
        for a_i, a in enumerate(nodes):
            d = np.hypot(*(xy - xy[a_i]).T)
            for b_i in np.argsort(d)[1:4]:
                b = nodes[b_i]
                if d[b_i] <= 60 and unit[a] @ unit[b] < -0.5 and not g.has_edge(a, b):
                    g.add_edge(a, b, key=vk, w=float(d[b_i]))
                    vk -= 1
        return ids, g

    def ids_for(self, key: str) -> list[int]:
        out = list(self.net.name_index.get(key, []))
        if not any(key.endswith(d) for d in DIRSUFFIX):
            for d in DIRSUFFIX:
                out += self.net.name_index.get(key + d, [])
        return out


# ------------------------------------------------------------------ schedules -> builder rules
RAWB = Path(__file__).resolve().parents[3] / "data" / "raw" / "gtha" / "bylaws"


def fetch(key: str, url: str, name: str | None = None) -> Path:
    """Download a schedule PDF once into data/raw/gtha/bylaws/<key>/ (gitignored) and note it in MANIFEST.csv."""
    import csv
    import datetime as dt
    import hashlib

    import requests
    p = RAWB / key / (name or url.rsplit("/", 1)[-1])
    if p.exists() and p.stat().st_size > 1000:
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
    r.raise_for_status()
    if not r.content.startswith(b"%PDF"):
        raise RuntimeError(f"not a PDF: {url}")
    p.write_bytes(r.content)
    with open(RAWB.parents[1] / "MANIFEST.csv", "a", newline="") as f:
        csv.writer(f).writerow([f"gtha/bylaws/{key}/{p.name}", url, len(r.content),
                                hashlib.sha256(r.content).hexdigest(),
                                dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), ""])
    return p


def minutes(text: str) -> int | None:
    m = re.search(r"([\d.]+)\s*(hours?|hrs?|h\b|minutes?|mins?)", text or "", re.I)
    if not m:
        return None
    n = float(m.group(1))
    return int(n * 60) if m.group(2).lower().startswith("h") else int(n)


def apply_schedules(builder, key: str, city: str, schedules: list[dict], area: list[str] | None = None) -> None:
    """Parse, time-read and locate every row of each schedule and add it to the builder.
    Schedule spec: file, url, code, kind (optional), label, header {field: header word}; optional fields: "max" (a
    column with the time limit, FREE_LIMIT / PAID), "fee" (a column with the rate)."""
    net = network(builder.roads, area or key)
    loc = GthaLocator(net)
    for sch in schedules:
        pdf = fetch(key, sch["url"], sch.get("file"))
        rows = [r for r in read_table(pdf, sch["header"], **sch.get("read", {}))
                if r.get("highway") and r.get("between") and re.search(sch.get("highway_re", "."), r["highway"])]
        st = builder.stats[f"{key}:{sch['label']}"]
        for r in rows:
            hwraw = sch["highway_prefix"] + r["highway"] if sch.get("highway_prefix") else r["highway"]
            hw, between, side = fix_name(hwraw), fix_location(r["between"]), fix_side(r["side"])
            ttext, ok = canon_time(r.get("times", "") or "Anytime")
            when, ok2 = parse(ttext)
            ok = ok and ok2
            rule = {"c": sch["code"] if ok else "UNKNOWN", "k": sch.get("kind"), "src": sch["label"],
                    "t": f"{hwraw}, {r['side'] or 'both'} side{'s' if fix_side(r['side']) == 'both' else ''}: "
                         f"{r['between']}. {r.get('times') or 'Anytime'}"
                         + (f". Maximum {r['max']}" if r.get("max") else "")
                         + (f". {r['fee']}" if r.get("fee") else "") + ".",
                    "w": when, "cf": "medium", "muni": key, "city": city}
            if not ok:
                rule["kind_if_parsed"] = sch["code"]
            if r.get("max"):
                rule["mx"] = minutes(r["max"])
                if rule["mx"] is None and sch["code"] in ("FREE_LIMIT",):
                    rule["c"] = "UNKNOWN"
            if r.get("fee"):
                rule["fee"] = r["fee"]
            L = loc.locate(hw, between, side)
            st["rows"] += 1
            st["time_ok"] += ok
            if L.confidence == "none":
                st["unlocated"] += 1
                builder.unlocated.append({"muni": key, "schedule": sch["label"], "highway": hwraw,
                                          "location": r["between"], "side": r["side"], "time_text": r.get("times"),
                                          "code": rule["c"], "reason": L.reason, "page": r["page"]})
                continue
            st["located"] += 1
            if L.confidence != "high":
                rule["cf"] = "low"
            builder.add_rule(rule, L.pieces)
