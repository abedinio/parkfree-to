"""Step 1: street network for curb modelling.

Loads the Toronto Centreline (v2), keeps parkable road classes, projects to
EPSG:2952 (metres), tags each segment with its former municipality and builds
a name index (normalized legal name -> segment ids) and a node graph from
FROM/TO_INTERSECTION_ID.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
import numpy as np
from rapidfuzz import fuzz, process

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
CRS_M = "EPSG:2952"

ROAD_CLASSES = {"Local", "Collector", "Major Arterial", "Minor Arterial", "Access Road", "Other", "Pending"}
NON_PARKABLE = {"Expressway", "Expressway Ramp", "Major Arterial Ramp", "Collector Ramp", "Minor Arterial Ramp",
                "Other Ramp", "Busway"}
# By-law suffixes for former municipalities (verified against Ch. 950 data: (TO) (NY) (SC) (ET) (YK) (EY))
MUNI_SUFFIX = {"to": "TORONTO", "ny": "NORTH YORK", "sc": "SCARBOROUGH", "et": "ETOBICOKE",
               "yk": "YORK", "ey": "EAST YORK", "eto": "ETOBICOKE"}

_ABBR = {
    r"\bst\b(?=\s+\w)": "saint",  # "St. Clair" -> leading st means Saint (handled before type expansion)
}
TYPE_ABBR = {"ave": "avenue", "av": "avenue", "st": "street", "rd": "road", "blvd": "boulevard", "dr": "drive",
             "cres": "crescent", "crt": "court", "ct": "court", "pl": "place", "pkwy": "parkway", "terr": "terrace",
             "ter": "terrace", "gdns": "gardens", "sq": "square", "cir": "circle", "hts": "heights", "ln": "lane",
             "e": "east", "w": "west", "n": "north", "s": "south"}


def norm(name: str | None) -> str:
    if not name:
        return ""
    s = name.lower().replace("’", "'")
    s = s.replace(".", " ").replace("'", "").replace(",", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def split_suffix(name: str) -> tuple[str, str | None, str | None]:
    """'Victoria Street (TO)' -> ('victoria street', 'TORONTO', None);
    'Claxton Boulevard (north roadway)' -> ('claxton boulevard', None, 'north roadway')."""
    n = norm(name)
    muni = qual = None
    m = re.search(r"\(([^)]*)\)\s*$", n)
    if m:
        inner = m.group(1).strip()
        n = n[: m.start()].strip()
        if inner in MUNI_SUFFIX:
            muni = MUNI_SUFFIX[inner]
        else:
            qual = inner
    return n, muni, qual


@dataclass(eq=False)
class Network:
    edges: gpd.GeoDataFrame             # index = CENTRELINE_ID
    name_index: dict = field(default_factory=dict)   # norm name -> list[edge id]
    node_xy: dict = field(default_factory=dict)      # node id -> (x, y)
    node_edges: dict = field(default_factory=dict)   # node id -> list[edge id] (all road edges)
    node_degree_roads: dict = field(default_factory=dict)

    def match_name(self, name: str, muni: str | None = None) -> str | None:
        n, m2, _ = split_suffix(name)
        if n in self.name_index:
            return n
        return self._fuzzy(n)

    @lru_cache(maxsize=200_000)
    def _fuzzy(self, n: str) -> str | None:
        if not n:
            return None
        # require street type & direction words to agree; score on the rest
        res = process.extractOne(n, self._names, scorer=fuzz.ratio, score_cutoff=90)
        if not res:
            return None
        cand = res[0]
        typ = lambda s: set(s.split()) & set(TYPE_ABBR.values())  # noqa: E731
        if typ(cand) != typ(n):
            return None
        return cand


def load(cache: bool = True) -> Network:
    pq = ROOT / "data" / "work" / "edges.parquet"
    if cache and pq.exists():
        edges = gpd.read_parquet(pq)
    else:
        g = gpd.read_file(RAW / "centreline.geojson")
        g = g[g.FEATURE_CODE_DESC.isin(ROAD_CLASSES | NON_PARKABLE | {"Laneway"})].copy()
        g = g.to_crs(CRS_M)
        g = g.explode(index_parts=False)
        g = g[~g.index.duplicated(keep="first")] if False else g
        g = g.drop_duplicates(subset="CENTRELINE_ID")
        muni = gpd.read_file(RAW / "former_municipalities.geojson").to_crs(CRS_M)[["AREA_NAME", "geometry"]]
        cent = g.copy()
        cent["geometry"] = g.geometry.interpolate(0.5, normalized=True)
        j = gpd.sjoin(cent[["CENTRELINE_ID", "geometry"]], muni, how="left", predicate="within")
        j = j.drop_duplicates("CENTRELINE_ID").set_index("CENTRELINE_ID")
        g = g.set_index("CENTRELINE_ID", drop=False)
        g["muni"] = j["AREA_NAME"].reindex(g.index).fillna("")
        g["name"] = g.LINEAR_NAME_FULL_LEGAL.map(lambda s: split_suffix(s)[0] if s else "")
        g["parkable"] = g.FEATURE_CODE_DESC.isin(ROAD_CLASSES)
        g["length_m"] = g.geometry.length
        edges = g[["CENTRELINE_ID", "name", "LINEAR_NAME_FULL", "LINEAR_NAME_FULL_LEGAL", "FROM_INTERSECTION_ID",
                   "TO_INTERSECTION_ID", "FEATURE_CODE_DESC", "ONEWAY_DIR_CODE", "muni", "parkable", "length_m",
                   "geometry"]].copy()
        edges["FROM_INTERSECTION_ID"] = edges.FROM_INTERSECTION_ID.astype("int64")
        edges["TO_INTERSECTION_ID"] = edges.TO_INTERSECTION_ID.astype("int64")
        pq.parent.mkdir(parents=True, exist_ok=True)
        edges.to_parquet(pq)
    net = Network(edges=edges)
    idx: dict[str, list[int]] = {}
    road = edges[edges.FEATURE_CODE_DESC != "Laneway"]
    for eid, nm in zip(road.index, road.name):
        if nm:
            idx.setdefault(nm, []).append(int(eid))
    net.name_index = idx
    net._names = list(idx.keys())
    for eid, a, b, geom, cls in zip(edges.index, edges.FROM_INTERSECTION_ID, edges.TO_INTERSECTION_ID,
                                    edges.geometry, edges.FEATURE_CODE_DESC):
        coords = geom.coords
        net.node_xy.setdefault(int(a), coords[0])
        net.node_xy.setdefault(int(b), coords[-1])
        net.node_edges.setdefault(int(a), []).append(int(eid))
        net.node_edges.setdefault(int(b), []).append(int(eid))
        if cls != "Laneway":
            net.node_degree_roads[int(a)] = net.node_degree_roads.get(int(a), 0) + 1
            net.node_degree_roads[int(b)] = net.node_degree_roads.get(int(b), 0) + 1
    return net


def side_normal(geom, side: str) -> np.ndarray:
    """Unit normal pointing to side 'L' or 'R' of the line's overall direction."""
    (x0, y0), (x1, y1) = geom.coords[0], geom.coords[-1]
    d = np.array([x1 - x0, y1 - y0], dtype=float)
    n = np.linalg.norm(d) or 1.0
    d /= n
    left = np.array([-d[1], d[0]])
    return left if side == "L" else -left


COMPASS = {"north": (0, 1), "south": (0, -1), "east": (1, 0), "west": (-1, 0)}


def compass_side(geom, side: str) -> str:
    v = side_normal(geom, side)
    best = max(COMPASS, key=lambda k: v @ np.array(COMPASS[k]))
    return best


def sides_for(geom, compass: str) -> list[str]:
    """Map a by-law compass side to the segment side(s) L/R."""
    c = (compass or "").strip().lower()
    if c in ("both", "both sides", "all", ""):
        return ["L", "R"]
    c = c.split()[0].rstrip(",")
    if c not in COMPASS:
        return ["L", "R"]
    v = np.array(COMPASS[c])
    l_ = side_normal(geom, "L") @ v
    return ["L"] if l_ >= 0 else ["R"]


def load_features(classes=("River", "Creek/Tributary")) -> dict:
    """Named rivers and creeks from the Centreline file (metres), for by-law references like 'Humber River'.
    norm name -> one (multi)line geometry. Cached in data/work/features.parquet."""
    pq = ROOT / "data" / "work" / "features.parquet"
    if pq.exists():
        g = gpd.read_parquet(pq)
    else:
        g = gpd.read_file(RAW / "centreline.geojson")
        g = g[g.FEATURE_CODE_DESC.isin(classes) & g.LINEAR_NAME_FULL_LEGAL.notna()].to_crs(CRS_M)
        g = g[["LINEAR_NAME_FULL_LEGAL", "FEATURE_CODE_DESC", "geometry"]]
        pq.parent.mkdir(parents=True, exist_ok=True)
        g.to_parquet(pq)
    out = {}
    for name, grp in g.groupby(g.LINEAR_NAME_FULL_LEGAL.map(lambda s: split_suffix(s)[0])):
        out[name] = grp.geometry.union_all()
    return out
