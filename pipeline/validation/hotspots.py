"""Phase 6: hotspots (curb segments where tickets keep disagreeing with the model), labelled with a likely cause.

A hotspot is a centreline segment x side with at least `min_tickets` MISSING_RULE / NEAR_MISS_TIME /
NEAR_MISS_POSITION tickets on at least `min_days` distinct days spanning at least `min_span_days`.
Labels, first match wins:
  EXPLAINED_UNLOCATED  an unlocated by-law rule names this street, its location text mentions a street that
                       meets this block (or covers the whole street), its time text is in force for most of the
                       hotspot's tickets, and its state would agree with their family
  TIME_WINDOW          most tickets are NEAR_MISS_TIME
  POSITION             most tickets are NEAR_MISS_POSITION
  UNEXPLAINED          everything else
"""
from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd

from ..streets import CRS_M
from ..timeparse import active
from .geocode import canon

BAD = ["MISSING_RULE", "NEAR_MISS_TIME", "NEAR_MISS_POSITION"]
FAMILY_STATES = {"signed_prohibition": {"NO_PARKING", "NO_STANDING", "NO_STOPPING", "RESERVED"},
                 "paid": {"PAID"}, "permit": {"PERMIT", "PERMIT_POSSIBLE"}, "time_limit": {"FREE_LIMIT", "PAID"},
                 "hydrant": set()}


def find(ev: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """ev: evaluated tickets with cid, side, ts, outcome, family, code, descr, l2. Returns (hotspots, their tickets)."""
    b = ev[ev.outcome.isin(BAD)].copy()
    b["sidek"] = b.side.astype(str).replace({"nan": "B", "None": "B"})
    b["day"] = b.ts.dt.normalize()
    g = b.groupby(["cid", "sidek"], observed=True)
    h = g.agg(n_tickets=("ts", "size"), n_days=("day", "nunique"), first=("day", "min"), last=("ts", "max"))
    h["span_days"] = (h["last"].dt.normalize() - h["first"]).dt.days
    for o in BAD:
        h[o.lower()] = g.outcome.apply(lambda s, o=o: int((s == o).sum()))
    top = b.groupby(["cid", "sidek", "code"], observed=True).size().reset_index(name="n").sort_values("n", ascending=False)
    top = top.drop_duplicates(["cid", "sidek"]).set_index(["cid", "sidek"])
    h["top_code"] = top.code
    fam = b.groupby(["cid", "sidek", "family"], observed=True).size().reset_index(name="n").sort_values("n", ascending=False)
    h["family"] = fam.drop_duplicates(["cid", "sidek"]).set_index(["cid", "sidek"]).family
    ex = b.groupby(["cid", "sidek"], observed=True).l2.agg(lambda s: s.mode().iat[0])
    h["example_location"] = ex
    h = h[(h.n_tickets >= cfg["min_tickets"]) & (h.n_days >= cfg["min_days"]) & (h.span_days >= cfg["min_span_days"])]
    h = h.sort_values(["n_days", "n_tickets"], ascending=False).reset_index()
    return h, b


def _cross_names(edges, cid: int) -> set[str]:
    """Canonical names of streets meeting this segment or its same-street neighbours."""
    e = edges.loc[cid]
    me = canon(e.LINEAR_NAME_FULL)
    nodes = {int(e.FROM_INTERSECTION_ID), int(e.TO_INTERSECTION_ID)}
    near = edges[edges.FROM_INTERSECTION_ID.isin(nodes) | edges.TO_INTERSECTION_ID.isin(nodes)]
    nodes |= set(near[near.LINEAR_NAME_FULL.map(canon) == me].FROM_INTERSECTION_ID.astype(int))
    nodes |= set(near[near.LINEAR_NAME_FULL.map(canon) == me].TO_INTERSECTION_ID.astype(int))
    meet = edges[edges.FROM_INTERSECTION_ID.isin(nodes) | edges.TO_INTERSECTION_ID.isin(nodes)]
    return {canon(n) for n in meet.LINEAR_NAME_FULL.dropna()} - {me, ""}


def _street_key(s: str) -> str:
    """'Bathurst Street (NY)' -> 'bathurst street'."""
    return canon(str(s).split("(")[0])


def label(h: pd.DataFrame, b: pd.DataFrame, edges, unlocated: pd.DataFrame) -> pd.DataFrame:
    un = unlocated.copy()
    un["street"] = un.highway.map(_street_key)
    by_street = {k: g for k, g in un.groupby("street")}
    labels, why, rule_ref = [], [], []
    for r in h.itertuples():
        street = canon(edges.loc[r.cid].LINEAR_NAME_FULL) if r.cid in edges.index else ""
        lab, ref = None, ""
        cands = by_street.get(street)
        if cands is not None:
            crosses = _cross_names(edges, r.cid)
            tk = b[(b.cid == r.cid) & (b.sidek == r.sidek)]
            for u in cands.itertuples():
                loc = canon(u.location) if u.location not in ("None", "nan", "") else ""
                where_ok = (not loc) or any(c and c in loc for c in crosses)
                if not where_ok or u.code not in FAMILY_STATES.get(str(r.family), set()):
                    continue
                if u.w not in ("None", "nan", ""):
                    w = json.loads(u.w)
                    share = np.mean([active({"w": [[127, 0, 1440]], **w}, t.to_pydatetime()) for t in tk.ts])
                    if share < 0.5:
                        continue
                lab, ref = "EXPLAINED_UNLOCATED", f"{u.schedule} | {u.highway} | {u.location} | {u.time_text} | {u.reason}"
                break
        if lab is None:
            if r.near_miss_time > 0.5 * r.n_tickets:
                lab = "TIME_WINDOW"
            elif r.near_miss_position > 0.5 * r.n_tickets:
                lab = "POSITION"
            else:
                lab = "UNEXPLAINED"
        labels.append(lab)
        rule_ref.append(ref)
    h = h.copy()
    h["label"] = labels
    h["unlocated_rule"] = rule_ref
    h["unlocated_reason"] = [x.split(" | ")[-1] if x else "" for x in rule_ref]
    # where to look: segment midpoint
    g = gpd.GeoSeries([edges.loc[c].geometry.interpolate(0.5, normalized=True) for c in h.cid], crs=CRS_M).to_crs(4326)
    h["lon"], h["lat"] = g.x.round(6).values, g.y.round(6).values
    h["street"] = [edges.loc[c].LINEAR_NAME_FULL for c in h.cid]
    h["streetview"] = [f"https://www.google.com/maps/@?api=1&map_action=pano&viewpoint={la},{lo}"
                       for la, lo in zip(h.lat, h.lon)]
    return h


def review_sample(h: pd.DataFrame, n=50, seed=3) -> pd.DataFrame:
    """Stratified by label: an equal share per label (more from the larger labels when one runs short)."""
    labs = sorted(h.label.unique())
    per = max(1, n // max(len(labs), 1))
    parts = [g.sample(min(per, len(g)), random_state=seed) for _, g in h.groupby("label")]
    s = pd.concat(parts) if parts else h.head(0)
    if len(s) < n:
        rest = h.drop(s.index)
        s = pd.concat([s, rest.head(n - len(s))])
    s = s.sort_values(["label", "n_days"], ascending=[True, False]).copy()
    for c in ("sign_seen", "matches_bylaw", "notes"):
        s[c] = ""
    return s


def debug_layer(h: pd.DataFrame, cap=3000) -> list[dict]:
    out = []
    for r in h.head(cap).itertuples():
        counts = {o: getattr(r, o.lower()) for o in BAD}
        out.append({"pt": [float(r.lon), float(r.lat)], "code": str(r.top_code),
                    "when": pd.Timestamp(r.last).isoformat(timespec="minutes"), "addr": str(r.example_location),
                    "outcome": max(counts, key=counts.get), "label": r.label, "n_tickets": int(r.n_tickets),
                    "n_days": int(r.n_days)})
    return out
