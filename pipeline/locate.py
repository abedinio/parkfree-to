"""Step 2.4: locate a by-law rule on curb intervals.

Given (highway, location text, side), returns a list of
(centreline_id, 'L'|'R', from_m, to_m) plus a confidence and a failure reason.

Location grammar handled (Chapter 950/910 style):
  "X and Y"                                    intersections of the highway with X and Y
  "X and a point 61 metres west"               offset from X
  "A point 40 metres north of X and a point 26 metres further north"
  "A point 15 m west of X and a point 15 m east of Y"
  "A point 61 metres south and a point 61 metres north of X"
  "the west end of X" / "the north limit"      street end in that direction
  "a point opposite X"                         treated as the X intersection
  "Entire length" / missing                    the whole street

Offsets are walked along the highway's own graph (segments sharing the legal
name, connected by centreline intersection ids), so curves and crescents work.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

from collections import Counter

import networkx as nx
import numpy as np

from .streets import TYPE_ABBR, Network, sides_for, split_suffix

DIRV = {"north": np.array([0.0, 1.0]), "south": np.array([0.0, -1.0]),
        "east": np.array([1.0, 0.0]), "west": np.array([-1.0, 0.0])}
DIRWORD = r"(?:north|south)?(?:east|west)(?:erly)?|(?:north|south)(?:erly)?|wes\b"
OFFSET_RE = re.compile(
    r"^(?:(?:a\s+)?point\s+)?(?:approximately\s+|approx\.?\s+)?([\d.]+)\s*(?:metres|meters|metre|meter|m)\b\s*(?:and\s+)?"
    r"(further\s+|futher\s+)?((?:" + DIRWORD + r")(?:\s*(?:and|-|&)\s*" + DIRWORD + r")?)"
    r"(?:\s+of\s+(?:it|the\s+(?:same|said)\s+\w+)\b)?"
    r"(?:\s+(?:of|from)\s+(.+?)|\s+((?!thereof)[A-Z].+?))?(?:\s+thereof)?\s*$", re.I)
OPP_RE = re.compile(r"^(?:a\s+)?point\s+opposite\s+(?:the\s+(?:\w+\s+)?(?:limit|street\s+line|side)\s+of\s+)?(.+)$", re.I)
END_RE = re.compile(r"^(?:the\s+)?(" + DIRWORD + r")\s+(?:end|limit|terminus)(?:\s+of\s+(.+))?$", re.I)
QUAL_RE = re.compile(r"\((north|south|east|west)(?:erly)?\s+(?:intersection|leg|limit)\)", re.I)
# roadway qualifiers on the highway name: the rule is placed on the whole street (all roadways)
ROADWAY_RE = re.compile(r"\s*\((?:(?:east|west|north|south)[^)]*(?:leg|branch|roadway|portion)|(?:east|west|north|south)bound)\)", re.I)
DIRSUFFIX = (" west", " east", " north", " south")
STREET_TYPES = ("street", "avenue", "road", "boulevard", "drive", "crescent", "court", "place", "lane", "terrace",
                "way", "gardens", "square", "circle", "parkway", "trail", "mews")
# typos and slips seen in Ch. 950 / 910 location text (docs/free_fallback_diagnosis.md)
TEXT_FIXES = [
    (r"\bbetwwen\b", "between"), (r"\bfurhter\b", "further"), (r"\bmtres\b", "metres"), (r"\bsteet\b", "street"),
    (r"\band\s+and\b", "and"), (r"\ba point\s+and\s+a point\b", "a point"), (r"\band a (\d)", r"and a point \1"),
    (r"\s*\(private road\)?", ""), (r"\beas$", "east"), (r"(\d)\s+(north|south|east|west)\b", r"\1 metres \2"),
]
# a reference that is a river or creek, not a street: the rule ends where the highway crosses it
FEATURE_CLASSES = ("River", "Creek/Tributary")
MAX_PATH_M = 25_000      # longest "between" stretch searched (Lake Shore Blvd, Humber River to Ookwemin St, is ~9 km)
DUAL_M = 70              # the other carriageway of a divided street lies within this distance (Lake Shore under the Gardiner: up to 64 m)
FEATURE_SNAP_M = 60        # a cross street that ends this close to the highway (a T with a short gap) still counts


@dataclass
class Located:
    pieces: list           # [(edge_id, side, a, b)]
    confidence: str        # high | medium | low
    reason: str = ""       # failure / note


class Fail(Exception):
    pass


def merge_pieces(pieces):
    by = {}
    for e, a, b in pieces:
        by.setdefault(e, []).append((min(a, b), max(a, b)))
    out = []
    for e, ivs in by.items():
        ivs.sort()
        cur = list(ivs[0])
        for a, b in ivs[1:]:
            if a <= cur[1] + 0.01:
                cur[1] = max(cur[1], b)
            else:
                out.append((e, cur[0], cur[1]))
                cur = [a, b]
        out.append((e, cur[0], cur[1]))
    return out


def split_location(loc: str) -> list[str]:
    """'X and Y' -> [X, Y]. Also 'X to Y' and 'X a point ...' (a missing 'and'). A second part ending in 'further'
    with no direction gets the first part's direction ('a point 31 metres north of X and a point 27.5 metres further')."""
    nxt = r"(?=(?:a\s+point|point\s|the\s|[A-Z0-9]))"
    parts = re.split(r"\s+and\s+" + nxt, loc, maxsplit=1, flags=0)
    if len(parts) != 2:
        parts = re.split(r"\s+and\s+(?=(?:a\s+point|point\s))", loc, maxsplit=1, flags=re.I)
    if len(parts) != 2:
        parts = re.split(r"\s+to\s+(?:a\s+)?" + r"(?=(?:point\s|the\s|[A-Z0-9]))", loc, maxsplit=1)
        if len(parts) == 2 and re.match(r"^\d", parts[1]):
            parts[1] = "a point " + parts[1]
    if len(parts) != 2:
        parts = re.split(r"\s+(?=a\s+point\b)", loc, maxsplit=1, flags=re.I)
    if len(parts) == 2 and re.search(r"\bfurther$", parts[1].strip(), re.I):
        d = re.search(r"metres\s+(" + DIRWORD + r")\b", parts[0], re.I)
        if d:
            parts[1] = parts[1].strip() + " " + d.group(1)
    return [p.strip() for p in parts]


def _dir(words: str) -> np.ndarray:
    v = np.zeros(2)
    for w in re.findall(r"north|south|east|west|wes\b", words.lower()):
        v += DIRV["west" if w == "wes" else w]
    n = np.linalg.norm(v)
    return v / n if n else v


class Locator:
    def __init__(self, net: Network, features: dict | None = None):
        self.net = net
        self.features = features if features is not None else {}   # norm name -> shapely geometry (metres)
        self._cur = None
        self.e = net.edges
        self._geom = dict(zip(self.e.index.astype(int), self.e.geometry))
        self._len = dict(zip(self.e.index.astype(int), self.e.length_m))
        self._from = dict(zip(self.e.index.astype(int), self.e.FROM_INTERSECTION_ID.astype(int)))
        self._to = dict(zip(self.e.index.astype(int), self.e.TO_INTERSECTION_ID.astype(int)))
        self._muni = dict(zip(self.e.index.astype(int), self.e.muni))
        self._name = dict(zip(self.e.index.astype(int), self.e.name))
        ow = self.e.ONEWAY_DIR_CODE if "ONEWAY_DIR_CODE" in self.e else None
        self._oneway = {int(i) for i, v in zip(self.e.index, ow if ow is not None else []) if v == v and v not in (0, None)}

    # ----------------------------------------------------------- street graph
    @lru_cache(maxsize=50_000)
    def street(self, name: str, muni: str | None):
        ids = self.ids_for(name)
        if muni:
            ids2 = [i for i in ids if self._muni[i] == muni]
            ids = ids2 or ids
        g = nx.MultiGraph()
        for i in ids:
            g.add_edge(self._from[i], self._to[i], key=i, w=self._len[i])
        # bridge jogs (street offset across an intersection) with virtual links: no curb, routing only
        comps = list(nx.connected_components(g))
        vk = -1
        while len(comps) > 1:
            best = None
            a = comps[0]
            pa = np.array([self.net.node_xy[n] for n in a])
            for ci, b in enumerate(comps[1:], 1):
                for n in b:
                    d = np.hypot(*(pa - np.array(self.net.node_xy[n])).T)
                    j = int(d.argmin())
                    if best is None or d[j] < best[0]:
                        best = (d[j], list(a)[j], n, ci)
            if best is None or best[0] > 45:
                break
            g.add_edge(best[1], best[2], key=vk, w=float(best[0]))
            vk -= 1
            comps = list(nx.connected_components(g))
        return tuple(ids), g

    def ids_for(self, key: str) -> list[int]:
        """Segment ids for a name key. A name without a direction ('lake shore boulevard', 'king street') that is not
        a street itself means all its directional parts (West + East), as the by-law uses it."""
        ids = self.net.name_index.get(key)
        if ids:
            return ids
        out = []
        for d in DIRSUFFIX:
            out += self.net.name_index.get(key + d, [])
        return out

    def name_forms(self, raw: str) -> list[str]:
        """Exact-name candidates for a by-law name, most literal first."""
        n = split_suffix(raw)[0]
        n = re.sub(r"\s*\([^)]*$", "", n).strip()                      # an unclosed '(private road'
        n = re.sub(r"\s*\((?:east|west|north|south)bound\)", "", n).strip()
        words = n.split()
        k = len(words)                                                  # expand trailing abbreviations: 'mitchell ave'
        while k > 1 and words[k - 1] in TYPE_ABBR:
            k -= 1
        expanded = " ".join(words[:k] + [TYPE_ABBR[w] for w in words[k:]])
        forms = [n, expanded]
        forms += [f[4:] for f in list(forms) if f.startswith("the ")]
        out = []
        for f in forms:
            if f and f not in out:
                out.append(f)
        if not set(expanded.split()) & set(STREET_TYPES):                # 'Spadina', 'Bathurst': no street type
            out += [f"{expanded} {t}" for t in STREET_TYPES]
        return out

    def resolve_all(self, raw: str) -> list[tuple[str, bool]]:
        """All name keys this text can mean: [(key, fuzzy)]. Exact forms first, then one fuzzy match."""
        out = [(f, False) for f in self.name_forms(raw) if self.ids_for(f)]
        if not out:
            m = self.net.match_name(raw)
            if m:
                out.append((m, True))
        return out

    def resolve_name(self, raw: str):
        n, muni, qual = split_suffix(raw)
        c = self.resolve_all(raw)
        if not c:
            return None, muni, qual, False
        return c[0][0], muni, qual, c[0][1]

    @staticmethod
    def _heads_to(last, p) -> bool:
        """Does a street's last segment (end point, point before it) point at p (within ~45 degrees)?"""
        (ex, ey), (bx, by) = last
        u = np.array([ex - bx, ey - by])
        v = np.array([p[0] - ex, p[1] - ey])
        nu, nv = np.linalg.norm(u), np.linalg.norm(v)
        return bool(nu and nv and (u @ v) / (nu * nv) >= 0.7)

    def feature_positions(self, S_graph, raw: str):
        """Where the highway crosses a river or creek named raw: [('edge', eid, m)]."""
        geom = self.features.get(split_suffix(raw)[0])
        if geom is None:
            return []
        out = []
        for _, _, key in S_graph.edges(keys=True):
            if key < 0:
                continue
            g = self._geom[key]
            x = g.intersection(geom)
            if x.is_empty:
                continue
            pts = [x] if x.geom_type == "Point" else [p for p in getattr(x, "geoms", []) if p.geom_type == "Point"]
            for p in pts:
                out.append(("edge", key, float(g.project(p))))
        return out

    # ------------------------------------------------------------- endpoints
    def cross_nodes(self, S_ids, S_graph, xname: str) -> tuple[list[int], bool]:
        """Nodes where the highway meets street xname. Returns (nodes, approximate?)."""
        cands = self.resolve_all(xname)
        if not cands:
            feat = self.feature_positions(S_graph, xname)
            if feat:
                return feat, False
            # maybe a laneway or descriptive ref; fail
            raise Fail("ref_street_not_found")
        best = None
        for xn, fuzzy in cands:
            x_ids = self.ids_for(xn)
            xnodes, xlast = Counter(), {}
            for i in x_ids:
                xnodes[self._from[i]] += 1
                xnodes[self._to[i]] += 1
                c = self._geom[i].coords
                xlast[self._from[i]] = (c[0], c[1])        # (end point, the point before it)
                xlast[self._to[i]] = (c[-1], c[-2])
            nodes = [n for n in S_graph.nodes if n in xnodes]
            if nodes:
                return [("node", n) for n in nodes], fuzzy
            # closest approach within 40 m (name changes at intersections, offset T-junctions), or within 60 m
            # when the cross street ends there (it stops short of the highway, e.g. Ookwemin St at Lake Shore)
            for n in S_graph.nodes:
                p = self.net.node_xy[n]
                for xn_, deg in xnodes.items():
                    q = self.net.node_xy[xn_]
                    d = math.hypot(p[0] - q[0], p[1] - q[1])
                    lim = FEATURE_SNAP_M if deg == 1 and self._heads_to(xlast[xn_], p) else 40
                    if d <= lim and (best is None or d < best[0]):
                        best = (d, n)
        if best:
            return [("node", best[1])], True
        feat = self.feature_positions(S_graph, xname)
        if feat:
            return feat, False
        raise Fail("no_intersection")

    def end_node(self, S_graph, dirw: str) -> int:
        v = _dir(dirw)
        cands = [n for n in S_graph.nodes if S_graph.degree(n) == 1] or list(S_graph.nodes)
        return max(cands, key=lambda n: np.array(self.net.node_xy[n]) @ v)

    # ----------------------------------------------------------------- walk
    def _edge_dir_from(self, eid: int, node: int, at_m: float | None = None) -> np.ndarray:
        g = self._geom[eid]
        L = self._len[eid]
        if at_m is None:
            at_m = 0.0 if node == self._from[eid] else L
        forward = node == self._from[eid] if node is not None else True
        step = min(20.0, L)
        a = g.interpolate(at_m)
        b = g.interpolate(min(L, at_m + step) if forward else max(0.0, at_m - step))
        v = np.array([b.x - a.x, b.y - a.y])
        n = np.linalg.norm(v)
        return v / n if n else v

    def walk(self, S_graph, pos, dist: float, v: np.ndarray):
        """pos = ('node', n) or ('edge', eid, m). Walk dist metres in direction v. Returns ('edge', eid, m), clipped."""
        remaining = dist
        if pos[0] == "edge":
            _, eid, m = pos
            L = self._len[eid]
            g = self._geom[eid]
            a = g.interpolate(m)
            f = g.interpolate(min(L, m + 5))
            b = g.interpolate(max(0, m - 5))
            fw = np.array([f.x - a.x, f.y - a.y])
            bw = np.array([b.x - a.x, b.y - a.y])
            if fw @ v >= bw @ v:
                if m + remaining <= L:
                    return ("edge", eid, m + remaining), False
                remaining -= L - m
                node, prev = self._to[eid], eid
            else:
                if m - remaining >= 0:
                    return ("edge", eid, m - remaining), False
                remaining -= m
                node, prev = self._from[eid], eid
        else:
            node, prev = pos[1], None
        clipped = False
        for _ in range(200):
            best = None
            for _, other, key in S_graph.edges(node, keys=True):
                if key == prev:
                    continue
                if key < 0:
                    dv = np.array(self.net.node_xy[other]) - np.array(self.net.node_xy[node])
                    nn = np.linalg.norm(dv)
                    d = dv / nn if nn else dv
                    score = 0.0 if nn < 1 else d @ v
                    if best is None or score > best[0]:
                        best = (score, key, other)
                    continue
                d = self._edge_dir_from(key, node)
                score = d @ v
                if best is None or score > best[0]:
                    best = (score, key, other)
            if best is None or best[0] < -0.3:
                clipped = True
                if prev is None or prev < 0:
                    raise Fail("walk_no_edge")
                m = self._len[prev] if node == self._to[prev] else 0.0
                return ("edge", prev, m), clipped
            _, eid, other = best
            if eid < 0:  # hop across a jog without using up distance
                node, prev = other, eid
                continue
            L = self._len[eid]
            forward = node == self._from[eid]
            if remaining <= L:
                m = remaining if forward else L - remaining
                return ("edge", eid, m), clipped
            remaining -= L
            node, prev = (self._to[eid] if forward else self._from[eid]), eid
            # keep heading roughly the same way along the street
            v = 0.5 * v + 0.5 * self._edge_dir_from(eid, node if False else (self._from[eid] if forward else self._to[eid]))
            n = np.linalg.norm(v)
            v = v / n if n else v
        raise Fail("walk_too_long")

    def node_pos(self, S_graph, n):
        return ("node", n)

    def xy(self, pos):
        if pos[0] == "node":
            return np.array(self.net.node_xy[pos[1]])
        p = self._geom[pos[1]].interpolate(pos[2])
        return np.array([p.x, p.y])

    # --------------------------------------------------------------- interval
    def interval(self, S_graph, p1, p2):
        """Edge pieces covering the street between two positions."""
        def as_edge(p):
            if p[0] == "edge":
                return p[1], p[2]
            n = p[1]
            for _, _, key in S_graph.edges(n, keys=True):
                if key >= 0:
                    return key, (0.0 if self._from[key] == n else self._len[key])
            raise Fail("isolated_node")

        e1, m1 = as_edge(p1)
        e2, m2 = as_edge(p2)
        if e1 == e2:
            return [(e1, min(m1, m2), max(m1, m2))]
        best = None
        for n1, c1 in ((self._from[e1], m1), (self._to[e1], self._len[e1] - m1)):
            for n2, c2 in ((self._from[e2], m2), (self._to[e2], self._len[e2] - m2)):
                try:
                    d, path = nx.single_source_dijkstra(S_graph, n1, n2, weight="w", cutoff=MAX_PATH_M)
                except (nx.NetworkXNoPath, nx.NodeNotFound):
                    continue
                total = c1 + c2 + d
                if best is None or total < best[0]:
                    best = (total, n1, n2, path)
        if best is None:
            raise Fail("no_path")
        _, n1, n2, path = best
        pieces = []
        pieces.append((e1, 0.0, m1) if n1 == self._from[e1] else (e1, m1, self._len[e1]))
        for a, b in zip(path[:-1], path[1:]):
            data = S_graph.get_edge_data(a, b)
            key = min(data, key=lambda k: data[k]["w"])
            if key >= 0:
                pieces.append((key, 0.0, self._len[key]))
        pieces.append((e2, 0.0, m2) if n2 == self._from[e2] else (e2, m2, self._len[e2]))
        return merge_pieces(pieces)

    def dual_carriageway(self, S_ids, pieces):
        """A divided street is two one-way lines with the same name, and the path between two points follows only
        one. Add the stretch of the other carriageway that runs alongside the placed pieces: points within DUAL_M
        whose nearest placed point is not an end of the placed stretch (so it is clipped to the same extent)."""
        if not any(e in self._oneway for e, _, _ in pieces):
            return []
        from shapely.ops import substring
        done = {e for e, _, _ in pieces}
        lines = [substring(self._geom[e], a, b) for e, a, b in pieces if b - a > 1]
        if not lines:
            return []
        ends = [p for ln in lines for p in (ln.coords[0], ln.coords[-1])]
        # stretch ends: placed-line endpoints that are not shared with another placed line
        free = [p for p in ends if sum(math.hypot(p[0] - q[0], p[1] - q[1]) < 1 for q in ends) == 1]
        out = []
        for e in S_ids:
            if e in done or e not in self._oneway:
                continue
            g, L = self._geom[e], self._len[e]
            if min(g.distance(ln) for ln in lines) > DUAL_M:
                continue
            ok = []
            for m in np.arange(0, L + 0.01, 2.5):
                pt = g.interpolate(min(m, L))
                near = min(lines, key=lambda ln: ln.distance(pt))
                if near.distance(pt) > DUAL_M:
                    ok.append(False)
                    continue
                q = near.interpolate(near.project(pt))
                ok.append(all(math.hypot(q.x - f[0], q.y - f[1]) > 1.0 for f in free))
            ms = [min(m, L) for m, k in zip(np.arange(0, L + 0.01, 2.5), ok) if k]
            if ms and ms[-1] - ms[0] >= 5:
                out.append((e, float(ms[0]), float(ms[-1]) if ms[-1] < L - 2.5 else float(L)))
        return out

    # ----------------------------------------------------------------- main
    def locate(self, highway: str, location: str | None, side: str | None) -> Located:
        highway = ROADWAY_RE.sub("", highway or "")
        hn, hmuni, hqual, hfuzzy = self.resolve_name(highway)
        self._cur = hn
        if hn is None:
            return Located([], "none", "street_not_found")
        S_ids, S_graph = self.street(hn, hmuni)
        if not S_ids:
            return Located([], "none", "street_not_found")
        conf = "medium" if hfuzzy else "high"
        loc = (location or "").strip()
        loc = re.sub(r"\(except[^)]*\)", "", loc, flags=re.I).strip()
        for pat, repl in TEXT_FIXES:
            loc = re.sub(pat, repl, loc, flags=re.I)
        loc = re.sub(r"^(between|from)\s+", "", loc, flags=re.I).strip().rstrip(".")
        try:
            if not loc or re.match(r"^(entire|full|whole)\s+length", loc, re.I) or loc.lower() in ("all", "entire street"):
                pieces = [(i, 0.0, self._len[i]) for i in S_ids]
            else:
                parts = split_location(loc)
                if len(parts) != 2:
                    return Located([], "none", "unparsed_location")
                specs = [self._parse_end(p.strip()) for p in parts]
                # borrow reference: "A point 61 m south and a point 61 m north of X"
                if specs[0][0] == "off" and specs[0][4] is None and not specs[0][3]:
                    ref2 = specs[1][4] if specs[1][0] == "off" else (specs[1][1] if specs[1][0] == "street" else None)
                    if ref2 is None:
                        raise Fail("no_reference")
                    specs[0] = ("off", specs[0][1], specs[0][2], False, ref2)
                cand1, a1 = self._resolve(S_ids, S_graph, specs[0], None)
                approx = a1
                # pick the best combination by euclidean distance (crescents with two intersections)
                best = None
                for p1, ref1 in cand1:
                    try:
                        cand2, a2 = self._resolve(S_ids, S_graph, specs[1], (p1, ref1))
                    except Fail:
                        continue
                    for p2, _ in cand2:
                        d = float(np.linalg.norm(self.xy(p1) - self.xy(p2)))
                        if specs[1][0] == "off" and specs[1][4] is None:
                            d = 0  # relative offsets: distance is fixed
                        if best is None or d < best[0]:
                            best = (d, p1, p2, a2)
                if best is None:
                    raise Fail("second_endpoint")
                approx = approx or best[3]
                pieces = self.interval(S_graph, best[1], best[2])
                pieces = merge_pieces(pieces + self.dual_carriageway(S_ids, pieces))
                if approx:
                    conf = "medium"
        except Fail as f:
            return Located([], "none", str(f))
        out = []
        for eid, a, b in pieces:
            if b - a < 0.5:
                continue
            for s in sides_for(self._geom[eid], side or "both"):
                out.append((eid, s, round(a, 1), round(b, 1)))
        if not out:
            return Located([], "none", "empty_interval")
        return Located(out, conf)

    def _parse_end(self, t: str):
        t = t.strip().strip(",")
        m = OFFSET_RE.match(t)
        if m:
            dist = float(m.group(1).rstrip("."))
            further = bool(m.group(2))
            dirw = m.group(3)
            ref = m.group(4) or m.group(5)
            if ref and re.match(r"^(it|thereof|same)$", ref.strip(), re.I):
                ref = None
            return ("off", dist, dirw, further, ref.strip() if ref else None)
        m = OPP_RE.match(t)
        if m:
            return ("street", m.group(1))
        m = END_RE.match(t)
        if m:
            return ("end", m.group(1), m.group(2))
        if re.match(r"^(lane|laneway|public lane|the lane)\b", t, re.I) or "lane first" in t.lower():
            raise Fail("lane_reference")
        return ("street", t)

    def _street_nodes(self, S_ids, S_graph, ref: str):
        qual = QUAL_RE.search(ref)
        ref_clean = QUAL_RE.sub("", ref).strip()
        ref_clean = re.sub(r"\s*\((?:first|second|most|north|south|east|west)[^)]*\)", "", ref_clean, flags=re.I).strip()
        m = END_RE.match(ref_clean)
        if m:  # "the west end of X" / "the easterly limit of Yonge Street"
            other = m.group(2)
            if other and self.resolve_name(other)[0] and self.resolve_name(other)[0] != self._cur:
                ref_clean = other
            else:
                return [("node", self.end_node(S_graph, m.group(1)))], False
        last = None
        for alt in [ref_clean] + ([x.strip() for x in ref_clean.split("/")] if "/" in ref_clean else []):
            try:
                nodes, approx = self.cross_nodes(S_ids, S_graph, alt)
                break
            except Fail as f:
                last = f
        else:
            raise last
        if qual and len(nodes) > 1:
            v = _dir(qual.group(1))
            nodes = [max(nodes, key=lambda p: self.xy(p) @ v)]
        return nodes, approx

    def _resolve(self, S_ids, S_graph, spec, prev):
        """Returns ([(position, reference_position)], approx)."""
        kind = spec[0]
        if kind == "street":
            nodes, approx = self._street_nodes(S_ids, S_graph, spec[1])
            return [(p, p) for p in nodes], approx
        if kind == "end":
            ref = spec[2]
            if ref and self.resolve_name(ref)[0] not in (None, self._cur):
                nodes, approx = self._street_nodes(S_ids, S_graph, ref)
                return [(p, p) for p in nodes], approx
            n = self.end_node(S_graph, spec[1])
            return [(("node", n), ("node", n))], False
        _, dist, dirw, further, ref = spec
        v = _dir(dirw)
        approx = False
        if ref:
            nodes, approx = self._street_nodes(S_ids, S_graph, ref)
            starts = nodes
        elif prev is not None:
            # "and a point 61 metres west" / "a point 8 metres further south": from the previous point
            starts = [prev[0]]
        else:
            raise Fail("no_reference")
        out = []
        for s in starts:
            p, clipped = self.walk(S_graph, s, dist, v)
            approx = approx or clipped
            out.append((p, s))
        return out, approx
