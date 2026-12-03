"""Phase 2: place parking tickets on the curb model.

Forms, most to least precise:
  address       NR/AT/OPP/NEAR/blank + "<number> <street>"   (Address Points, nearest same-parity number)
  side_address  N/S, S/S, E/S, W/S + "<number> <street>"     (explicit side)
  side_offset   N/S ... + street, E/O ... + cross street       (10-50 m from the intersection, explicit side)
  offset        street + E/O ... + cross street, no side       (10-50 m, both sides)
  intersection  street + AT/AND + cross street                (at the node, both sides)

Each geocoded ticket gets cid, side (L/R/None), side_source (explicit/address/opposite/none), m (metres
along the centreline edge, in its digitised direction), pos_precision_m, form and geo_conf. Street names
are normalised and fuzzy-matched (rapidfuzz) against centreline names only.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pandas as pd
import shapely
from rapidfuzz import fuzz, process

from ..streets import sides_for

TYPES = {"av": "avenue", "ave": "avenue", "avenue": "avenue", "st": "street", "str": "street", "street": "street",
         "rd": "road", "road": "road", "blvd": "boulevard", "boul": "boulevard", "dr": "drive", "drive": "drive",
         "cres": "crescent", "cr": "crescent", "crcl": "circle", "cir": "circle", "crt": "court", "ct": "court",
         "pl": "place", "pkwy": "parkway", "pky": "parkway", "terr": "terrace", "ter": "terrace", "gdns": "gardens",
         "gdn": "gardens", "sq": "square", "hts": "heights", "ln": "lane", "lane": "lane", "gt": "gate",
         "grv": "grove", "trl": "trail", "wy": "way", "hwy": "highway", "pk": "park", "cl": "close", "lawn": "lawn",
         "mews": "mews", "path": "path", "row": "row", "way": "way", "gate": "gate", "grove": "grove",
         "circt": "circuit", "quay": "quay", "walk": "walk", "hill": "hill", "pt": "point", "line": "line"}
DIRS = {"e": "east", "w": "west", "n": "north", "s": "south", "east": "east", "west": "west", "north": "north",
        "south": "south"}
TYPE_WORDS = set(TYPES.values())
DIR_WORDS = set(DIRS.values())
SIDES = {"N/S": "north", "S/S": "south", "E/S": "east", "W/S": "west"}
OFFSETS = {"N/O": "north", "S/O": "south", "E/O": "east", "W/O": "west", "N/OF": "north", "S/OF": "south",
           "E/OF": "east", "W/OF": "west", "NORTH/OF": "north", "SOUTH/OF": "south", "EAST/OF": "east",
           "WEST/OF": "west"}
COMPASS = {"north": (0.0, 1.0), "south": (0.0, -1.0), "east": (1.0, 0.0), "west": (-1.0, 0.0)}
ADDRESS_L1 = {"NR", "AT", "OPP", "NEAR", ""}
JOIN_L3 = {"AT", "AND", "&", "", "@"}
COLS = ["cid", "side", "side_source", "m", "pos_precision_m", "form", "geo_conf", "addr_side", "fail"]


def canon(name: str | None) -> str:
    """'ST CLAIR AVE W' -> 'saint clair avenue west'; 'Wellington St. West' -> 'wellington street west'."""
    s = re.sub(r"[.,'’]", " ", (name or "").lower())
    toks = s.split()
    out = []
    for i, t in enumerate(toks):
        if i == 0 and t in ("st", "ste") and len(toks) > 1:
            out.append("saint")
        elif i == len(toks) - 1 and i > 0 and t in DIRS:
            out.append(DIRS[t])
        elif i > 0 and t in TYPES:
            out.append(TYPES[t])
        else:
            out.append(t)
    return " ".join(out)


def split_address(s: str | None):
    """'219-221 OSSINGTON AVE' -> ('219', 219, 'OSSINGTON AVE'); '12-345 MAIN ST' (unit-number) -> ('345', ...).
    Returns (None, None, s) for a bare street."""
    s = re.sub(r"^\s*(REAR|R)\s+(?=\d)", "", (s or "").upper()).strip()
    m = re.match(r"^(\d+)([A-Z]?)(?:\s*[-/,]\s*(\d+)([A-Z]?))?\s+(.*\S)$", s)
    if not m:
        return None, None, s
    a, asuf, b, bsuf, street = m.groups()
    num, suf = a, asuf
    if b is not None:
        ia, ib = int(a), int(b)
        if not (0 < ib - ia <= 20):        # a range 219-221 keeps the first; unit-number 12-345 keeps the second
            num, suf = b, bsuf
    return num + suf, int(num), street.strip()


@dataclass
class Placed:
    cid: int
    side: str | None
    side_source: str
    m: float
    pos_precision_m: float
    form: str
    geo_conf: str
    addr_side: str | None = None


class Fail(Exception):
    pass


class Geocoder:
    """edges: GeoDataFrame indexed by CENTRELINE_ID in metres (pipeline.streets edges, or a test grid) with
    LINEAR_NAME_FULL, FROM_INTERSECTION_ID, TO_INTERSECTION_ID, FEATURE_CODE_DESC.
    addresses: DataFrame with number (str), street, cid, x, y (metres), and optionally ward, city_side."""

    def __init__(self, edges, addresses: pd.DataFrame):
        self.edges = edges
        self.geom = dict(zip(edges.index.astype(int), edges.geometry.values))
        self.length = {k: g.length for k, g in self.geom.items()}
        road = edges[edges.FEATURE_CODE_DESC != "Laneway"]
        self.name_edges: dict[str, list[int]] = {}
        for eid, nm in zip(road.index.astype(int), road.LINEAR_NAME_FULL):
            if isinstance(nm, str) and nm:
                self.name_edges.setdefault(canon(nm), []).append(eid)
        self.names = list(self.name_edges)
        self.ends = {int(e): (int(a), int(b)) for e, a, b in
                     zip(edges.index, edges.FROM_INTERSECTION_ID, edges.TO_INTERSECTION_ID)}
        self._match: dict[str, str | None] = {}
        self.fuzzy_used = Counter()
        self.addr = self._address_index(addresses)

    # ------------------------------------------------------------ names
    def match(self, street: str) -> str | None:
        if street in self._match:
            return self._match[street]
        c = canon(street)
        out = c if c in self.name_edges else None
        if out is None and c:
            res = process.extractOne(c, self.names, scorer=fuzz.ratio, score_cutoff=90)
            if res:
                cand = res[0]
                key = lambda s: (set(s.split()) & TYPE_WORDS, set(s.split()) & DIR_WORDS)  # noqa: E731
                if key(cand) == key(c):
                    out = cand
                    self.fuzzy_used[(street, cand)] += 1
        self._match[street] = out
        return out

    # ------------------------------------------------------------ addresses
    def _address_index(self, a: pd.DataFrame) -> dict:
        a = a[a.cid.isin(self.geom.keys())].copy()
        a["street_c"] = a.street.map(canon)
        lines = np.array([self.geom[int(c)] for c in a.cid])
        pts = shapely.points(a.x.values, a.y.values)
        m = shapely.line_locate_point(lines, pts)
        a1 = shapely.line_interpolate_point(lines, np.maximum(m - 1, 0))
        b1 = shapely.line_interpolate_point(lines, m + 1)
        x, y = a.x.values, a.y.values
        cross = ((shapely.get_x(b1) - shapely.get_x(a1)) * (y - shapely.get_y(a1))
                 - (shapely.get_y(b1) - shapely.get_y(a1)) * (x - shapely.get_x(a1)))
        a["side"] = np.where(cross > 0, "L", "R")
        a["m"] = m
        self.address_table = a
        a = a.drop_duplicates(["street_c", "number"])
        idx = {(s, n): (int(c), sd, float(mm), w) for s, n, c, sd, mm, w in
               zip(a.street_c, a.number.astype(str), a.cid, a.side, a.m, a.get("ward", pd.Series([None] * len(a))))}
        # numeric numbers per street for the nearest same-parity fallback
        num = pd.to_numeric(a.number.astype(str).str.extract(r"^(\d+)")[0], errors="coerce")
        self.by_street: dict[str, tuple[np.ndarray, list]] = {}
        b = a.assign(n=num).dropna(subset=["n"]).sort_values(["street_c", "n"])
        for s, g in b.groupby("street_c", sort=False):
            self.by_street[s] = (g.n.values.astype(int), list(zip(g.cid.astype(int), g.side, g.m, g.get("ward", g.cid))))
        return idx

    def side_check(self) -> dict:
        """Address-derived side vs the City's CENTRELINE_SIDE, over all address points."""
        t = self.address_table
        if "city_side" not in t:
            return {}
        ok = t.city_side.isin(["L", "R"])
        agree = (t.side[ok] == t.city_side[ok]).mean()
        return {"points": int(ok.sum()), "agree": float(agree)}

    def address(self, num_s, num_i, street, l1):
        c = self.match(street)
        if c is None:
            raise Fail("street_not_found")
        hit = self.addr.get((c, num_s)) or self.addr.get((c, str(num_i)))
        conf, prec = "high", 10.0
        if hit is None:
            arr = self.by_street.get(c)
            if arr is None:
                raise Fail("no_addresses_on_street")
            ns, rows = arr
            same = (ns % 2) == (num_i % 2)
            d = np.where(same, np.abs(ns - num_i), 10 ** 9)
            j = int(d.argmin())
            if d[j] > 20:
                raise Fail("number_not_found")
            hit = rows[j]
            conf, prec = "medium", 20.0
        cid, side, m, ward = hit
        if l1 == "OPP":
            return Placed(cid, "R" if side == "L" else "L", "opposite", m, prec, "address", conf, side), ward
        return Placed(cid, side, "address", m, prec, "address", conf, side), ward

    # ------------------------------------------------------------ intersections
    def node(self, street: str, cross: str):
        s, x = self.match(street), self.match(cross)
        if s is None:
            raise Fail("street_not_found")
        if x is None:
            raise Fail("cross_street_not_found")
        se = self.name_edges[s]
        sn = {n for e in se for n in self.ends[e]}
        xn = {n for e in self.name_edges[x] for n in self.ends[e]}
        nodes = sn & xn
        if not nodes:
            raise Fail("no_intersection")
        if len(nodes) > 1:
            pts = [self._node_xy(n, se) for n in nodes]
            span = max(np.hypot(p[0] - q[0], p[1] - q[1]) for p in pts for q in pts)
            if span > 150:
                raise Fail("ambiguous_intersection")
        return sorted(nodes), se

    def _node_xy(self, n, edges):
        for e in edges:
            a, b = self.ends[e]
            if a == n:
                return self.geom[e].coords[0]
            if b == n:
                return self.geom[e].coords[-1]
        raise KeyError(n)

    def offset(self, street, cross, direction, compass_side):
        nodes, se = self.node(street, cross)
        v = np.array(COMPASS[direction])
        best = None
        for n in nodes:
            for e in se:
                a, b = self.ends[e]
                if n not in (a, b):
                    continue
                g, L = self.geom[e], self.length[e]
                at_start = n == a
                p0 = np.array(g.coords[0] if at_start else g.coords[-1])
                p1 = np.array(g.interpolate(min(20.0, L) if at_start else max(0.0, L - 20.0)).coords[0])
                d = p1 - p0
                nd = np.linalg.norm(d)
                if nd == 0:
                    continue
                score = float(d @ v / nd)
                if best is None or score > best[0]:
                    best = (score, e, at_start, L)
        if best is None or best[0] < 0.5:
            raise Fail("offset_direction")
        _, e, at_start, L = best
        lo, hi = min(10.0, L / 2), min(50.0, L)
        if not at_start:
            lo, hi = L - hi, L - lo
        side, src = None, "none"
        if compass_side:
            side, src = sides_for(self.geom[e], compass_side)[0], "explicit"
        form = "side_offset" if compass_side else "offset"
        return Placed(e, side, src, (lo + hi) / 2, (hi - lo) / 2, form, "low")

    def intersection(self, street, cross):
        nodes, se = self.node(street, cross)
        n = nodes[0]
        cand = [e for e in se if n in self.ends[e]]
        e = max(cand, key=lambda k: self.length[k])
        m = 0.0 if self.ends[e][0] == n else self.length[e]
        return Placed(e, None, "none", m, 15.0, "intersection", "low")

    # ------------------------------------------------------------ one location
    def one(self, l1, l2, l3, l4):
        """-> (Placed, ward) or raises Fail(reason)."""
        l1, l2, l3, l4 = ((x or "").strip().upper() for x in (l1, l2, l3, l4))
        if not l2:
            raise Fail("empty_location")
        if l1 in ("R/O", "REAR"):
            raise Fail("rear_of_address")
        num_s, num_i, street = split_address(l2)
        if l1 in SIDES:
            if num_s:
                p, ward = self.address(num_s, num_i, street, l1)
                p.side, p.side_source, p.form = sides_for(self.geom[p.cid], SIDES[l1])[0], "explicit", "side_address"
                return p, ward
            if l3 in OFFSETS and l4:
                return self.offset(street, l4, OFFSETS[l3], SIDES[l1]), None
            raise Fail("side_without_reference")
        if l1 in OFFSETS:
            raise Fail("offset_without_street")
        if num_s and l1 in ADDRESS_L1:
            return self.address(num_s, num_i, street, l1)
        if num_s:
            raise Fail("unknown_location1")
        if l4 and l3 in OFFSETS:
            return self.offset(street, l4, OFFSETS[l3], None), None
        if l4 and (l3 in JOIN_L3 or l1 == "AT"):
            return self.intersection(street, l4), None
        raise Fail("bare_street")

    def run(self, locs: pd.DataFrame) -> pd.DataFrame:
        """locs: unique rows of l1..l4. Returns them with COLS + ward."""
        out = []
        for l1, l2, l3, l4 in locs[["l1", "l2", "l3", "l4"]].itertuples(index=False):
            try:
                p, ward = self.one(l1, l2, l3, l4)
                out.append((p.cid, p.side, p.side_source, p.m, p.pos_precision_m, p.form, p.geo_conf, p.addr_side,
                            None, ward))
            except Fail as f:
                out.append((None, None, None, None, None, None, None, None, str(f), None))
        r = pd.DataFrame(out, columns=COLS + ["ward"], index=locs.index)
        return pd.concat([locs, r], axis=1)


def form_of(l1, l2, l3, l4) -> str:
    """The form a location is written in, whether or not it geocodes (for the rate-by-form table)."""
    l1, l3 = (l1 or "").upper(), (l3 or "").upper()
    num, _, _ = split_address(l2)
    if l1 in ("R/O", "REAR"):
        return "rear_of_address"
    if l1 in SIDES:
        return "side_address" if num else ("side_offset" if l3 in OFFSETS else "side_other")
    if l1 in OFFSETS:
        return "offset_first"
    if num:
        return "address" if l1 in ADDRESS_L1 else "other"
    if l4 and l3 in OFFSETS:
        return "offset"
    if l4:
        return "intersection"
    return "other"
