"""Primary validation figure overall and for the review areas, from the last `make validate` run.

Usage: .venv/bin/python scripts/validation_by_area.py [--label before] [--out docs/validation_by_area.md]

Reads data/work/validation/tickets_evaluated.parquet. Primary = permissive-error rate (MISSING_RULE / evaluated,
NO_CURB excluded) for signed-prohibition tickets, curb-day weighted, in the most recent `primary_quarters` quarters,
as in docs/validation_report.md. A ticket is in an area when its centreline segment's midpoint is in the area's box
(scripts/free_fallback_report.AREAS). No confidence intervals here: the area samples are small, so read them as counts.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import geopandas as gpd
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from free_fallback_report import AREAS  # noqa: E402

EV = ROOT / "data" / "work" / "validation" / "tickets_evaluated.parquet"
V = yaml.safe_load(open(ROOT / "config.yaml"))["validation"]


def area_cids() -> dict[str, set[int]]:
    e = gpd.read_parquet(ROOT / "data" / "work" / "edges.parquet", columns=["geometry"])
    mid = e.geometry.interpolate(0.5, normalized=True).to_crs(4326)
    out = {}
    for name, (lat0, lat1, lon0, lon1) in AREAS.items():
        ok = (mid.y >= lat0) & (mid.y <= lat1) & (mid.x >= lon0) & (mid.x <= lon1)
        out[name] = set(e.index[ok].astype(int))
    return out


def rates(d: pd.DataFrame, fam: str, quarters) -> dict:
    x = d[(d.family == fam) & (d.outcome != "NO_CURB")]
    xq = x[x.quarter.isin(quarters)]
    miss = lambda t, w: float((t.outcome == "MISSING_RULE").astype(float).mul(t[w]).sum() / max(t[w].sum(), 1e-9))  # noqa: E731
    return {"tickets": len(x), "tickets_primary_q": len(xq),
            "permissive_curb_day_primary_q": miss(xq, "w_curb_day"), "permissive_curb_day_all": miss(x, "w_curb_day"),
            "permissive_tickets_all": miss(x, "w_ticket")}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    cols = ["family", "outcome", "quarter", "w_curb_day", "w_ticket", "cid"]
    d = pd.read_parquet(EV, columns=cols)
    quarters = sorted(d.quarter.unique())[-V["primary_quarters"]:]
    groups = {"all Toronto": d}
    for name, ids in area_cids().items():
        groups[name] = d[d.cid.fillna(-1).astype("int64").isin(ids)]
    L = [f"### Validation by area {a.label}".rstrip(), "",
         f"Signed prohibition, permissive error, curb-day weighted. Primary quarters: {' + '.join(quarters)}.", "",
         "| area | tickets (all years) | tickets (primary q) | primary rate | all years (curb-days) | all years (tickets) |",
         "|---|---|---|---|---|---|"]
    for name, g in groups.items():
        r = rates(g, V["primary_family"], quarters)
        L.append(f"| {name} | {r['tickets']:,} | {r['tickets_primary_q']:,} | {r['permissive_curb_day_primary_q']:.1%} | "
                 f"{r['permissive_curb_day_all']:.1%} | {r['permissive_tickets_all']:.1%} |")
    text = "\n".join(L) + "\n"
    print(text)
    if a.out:
        Path(a.out).write_text(text)


if __name__ == "__main__":
    main()
