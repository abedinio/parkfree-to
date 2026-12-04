"""Run the whole ticket validation: geocode, evaluate, controls, permit holdout, hotspots, report."""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
import time

import numpy as np
import pandas as pd
import yaml

from .. import tickets as tickets_mod
from . import codebook, controls, data, hotspots, report
from . import evaluate as E

ROOT = data.ROOT
CFG = yaml.safe_load(open(ROOT / "config.yaml"))
V = CFG["validation"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def log(msg, t0=[time.time()]):  # noqa: B006 - start time of the run
    print(f"[{time.time() - t0[0]:6.0f}s] {msg}", flush=True)


def attach(x: pd.DataFrame, T: dict, res: dict, m: E.Model) -> pd.DataFrame:
    ev = x.loc[T["idx"]].copy()
    ev["outcome"] = pd.Categorical(np.array(E.OUTCOMES)[res["outcome"]], categories=E.OUTCOMES)
    ev["exact"] = res["exact"]
    ev["stricter"] = res["stricter"]
    ev["piece"] = res["piece"]
    lab = np.array(m.labels + ["-"])
    ev["model_state"] = lab[res["state"]]
    ev["strict_state"] = lab[res["strict_state"]]
    ev["didx"] = T["didx"]
    ev["quarter"] = ev.ts.dt.year.astype(str) + "Q" + ev.ts.dt.quarter.astype(str)
    return ev


def rate_table(ev: pd.DataFrame, by: str, w: str = "w_ticket") -> pd.DataFrame:
    e = ev[ev.outcome != "NO_CURB"]
    rows = []
    for k, g in e.groupby(by, observed=True):
        n = g[w].sum()
        o = g.groupby("outcome", observed=True)[w].sum()
        f = lambda name: float(o.get(name, 0) / n) if n else 0.0  # noqa: E731
        rows.append({by: k, "tickets": int(len(g)), "agree": f("AGREE") + f("AGREE_OTHER_SIDE"), "agree_same_side": f("AGREE"),
                     "near_time": f("NEAR_MISS_TIME"), "near_position": f("NEAR_MISS_POSITION"),
                     "type_mismatch": f("TYPE_MISMATCH"), "unknown": f("MODEL_UNKNOWN"), "permissive": f("MISSING_RULE")})
    return pd.DataFrame(rows)


def headline(ev: pd.DataFrame, primary_q: list[str], B: int) -> dict:
    e = ev[ev.outcome != "NO_CURB"]
    agree = e.outcome.isin(["AGREE", "AGREE_OTHER_SIDE"]).values
    miss = (e.outcome == "MISSING_RULE").values
    fam = e.family.astype(str).values
    prim = e.quarter.isin(primary_q).values
    metrics = {}
    for f in E.FAMS + ["all"]:
        fsel = np.ones(len(e), bool) if f == "all" else fam == f
        for period, psel in (("all_years", np.ones(len(e), bool)), ("primary", prim)):
            sel = fsel & psel
            for wn in ("ticket", "curb_day"):
                w = e[f"w_{wn}"].values * sel
                metrics[f"{f}|{period}|{wn}|permissive"] = (w * miss, w)
                metrics[f"{f}|{period}|{wn}|disagreement"] = (w * ~agree, w)
                if f == "signed_prohibition":
                    wa = w * agree
                    metrics[f"{f}|{period}|{wn}|exact_type"] = (wa * e.exact.values, wa)
                    metrics[f"{f}|{period}|{wn}|exact_or_stricter"] = (wa * (e.exact.values | e.stricter.values), wa)
    est, _ = E.bootstrap(e.cid.values.astype(np.int64), metrics, B=B)
    out = {}
    for k, (v, lo, hi) in est.items():
        f, period, wn, met = k.split("|")
        n = int((metrics[k][1] > 0).sum())
        out.setdefault(f, {}).setdefault(period, {}).setdefault(wn, {})[met] = {"est": v, "lo": lo, "hi": hi, "n": n}
    return out


def old_method(g, m: E.Model, fa, en) -> dict:
    """The old qa.py check through the new evaluator: codes 5/9/403/8, NR/AT/OPP, exact address string,
    side from the address (flipped for OPP), +-10 m, any non-FREE state on either side counts."""
    cb = codebook.load()
    descr = [k for k, e in cb.items() if e["code"] in ("5", "9", "403", "8")]
    t = data.load_tickets(years=V["old_method"]["years"], descriptions=descr)
    t = t[t.l1.isin(["NR", "AT", "OPP"])].copy()
    idx = data.old_address_index(g).set_index("k")
    t = t[t.l2.isin(idx.index)].copy()
    a = idx.loc[t.l2.values]
    t["cid"] = a.cid.values
    t["side"] = np.where(t.l1.values == "OPP", np.where(a.side.values == "L", "R", "L"), a.side.values)
    t["m"] = a.m.values
    t["pos_precision_m"] = 0.0
    t["form"] = "address"
    T = E.ticket_arrays(t, m)
    s = E.Settings(tol=V["old_method"]["tolerance_m"], near_miss=False, agree_any_nonfree=True)
    out = E.evaluate(T, m, s, fa, en)["outcome"]
    ev = out != E.O["NO_CURB"]
    a1 = (out == E.O["AGREE"]) & ev
    a2 = (out == E.O["AGREE_OTHER_SIDE"]) & ev
    n = int(ev.sum())
    return {"tickets": int(len(t)), "evaluated": n, "block_level_free": float(1 - (a1.sum() + a2.sum()) / max(n, 1)),
            "strict_side_free": float(1 - a1.sum() / max(n, 1)), "expected": V["old_method"]["expected"],
            "tolerance_pts": V["old_method"]["tolerance_pts"]}


def holdout_rules(rules: list, years) -> tuple[list, dict]:
    """Shipped rules with ticket-derived permit hours rebuilt from `years` only (validation, never shipped)."""
    hours = tickets_mod.permit_hours(CFG["permit_from_tickets_min"], years=[str(y) for y in years])
    d0 = CFG["permit_polygon_default"]
    hh = lambda s: int(s.split(":")[0]) * 60 + int(s.split(":")[1])  # noqa: E731
    default = {"w": [[127, hh(d0["start"]), hh(d0["end"])]], "md": None, "m": None, "dom": None, "dr": None, "xh": 0, "hs": 0}
    out = copy.deepcopy(rules)
    st = {"kept": 0, "fallback": 0}
    for r in out:
        if r["c"] == "PERMIT" and r.get("k") == "tickets":
            street = re.search(r"issued on (.*) plus", r["t"]).group(1).upper()
            h = hours.get(street)
            if h:
                r["w"] = {k: v for k, v in h.items() if k != "n"}
                st["kept"] += 1
            else:
                r["c"], r["w"] = "PERMIT_POSSIBLE", default
                st["fallback"] += 1
    return out, st


def permit_holdout(x: pd.DataFrame, m: E.Model, fa, en) -> dict:
    ph = V["permit_holdout"]
    test = x[(x.family == "permit") & (x.ts.dt.year == ph["test_year"])]
    res = {"train_years": ph["train_years"], "test_year": ph["test_year"]}
    rules_h, st = holdout_rules(m.rules, ph["train_years"])
    res["streets"] = st
    for name, model in (("shipped_in_sample", m), ("holdout", E.Model.from_frame(m.frame, rules_h))):
        T = E.ticket_arrays(test, model)
        out = E.evaluate(T, model, E.Settings(tol=CFG["position_tolerance_m"]), fa, en)["outcome"]
        ev = out != E.O["NO_CURB"]
        n = int(ev.sum())
        res[name] = {"evaluated": n, **{o: float(((out == E.O[o]) & ev).sum() / max(n, 1)) for o in E.OUTCOMES[:-1]}}
        res[name]["agree"] = res[name]["AGREE"] + res[name]["AGREE_OTHER_SIDE"]
    return res


def geocode_summary(x: pd.DataFrame, g) -> dict:
    tot = len(x)
    by = x.groupby("form_written", observed=True).cid.agg(lambda s: (len(s), int(s.notna().sum())))
    fails = x[x.cid.isna()]
    fr = fails.groupby("fail", observed=True).size().sort_values(ascending=False)
    ex = {k: [" / ".join(v) for v in fails[fails.fail == k][["l1", "l2", "l3", "l4"]].astype(str).drop_duplicates().head(4).values.tolist()]
          for k in fr.index[:10]}
    sa = x[(x.form == "side_address") & x.addr_side.notna()]
    opp = x[x.form == "address"]
    return {"tickets": tot, "geocoded": int(x.cid.notna().sum()),
            "by_form": {k: {"tickets": int(v[0]), "geocoded": int(v[1])} for k, v in by.items()},
            "by_family": {k: float(v) for k, v in x.groupby("family", observed=True).cid.agg(lambda s: s.notna().mean()).items()},
            "geo_conf": {k: int(v) for k, v in x.geo_conf.value_counts().items()},
            "fail_reasons": {k: int(v) for k, v in fr.items()}, "fail_examples": ex,
            "address_side_vs_city": g.side_check(),
            "explicit_vs_address_side": {"tickets": int(len(sa)), "agree": float((sa.side.astype(str) == sa.addr_side.astype(str)).mean()) if len(sa) else None},
            "l1_counts": {k: int(v) for k, v in opp.l1.value_counts().head(6).items()},
            "fuzzy_matches": [[a, b, int(n)] for (a, b), n in g.fuzzy_used.most_common(15)]}


def main(sample: int | None = None, years=None, skip_controls=False):
    years = years or V["years"]
    out_dir = data.OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    fa, en = E.fam_agree_and_entries()
    log(f"loading tickets {years}" + (f" (sample {sample:,})" if sample else ""))
    t = data.load_tickets(years=years, sample=sample)
    g = data.geocoder()
    x = data.geocode_tickets(t, g)
    geo = geocode_summary(x, g)
    log(f"geocoded {geo['geocoded']:,} / {geo['tickets']:,}")
    m = E.load_model()
    log("model ready")
    T = E.ticket_arrays(x, m)
    s = E.Settings(tol=CFG["position_tolerance_m"], near_time_min=V["near_miss_time_min"], near_pos_m=V["near_miss_position_m"],
                   window_min_overlap_m=V["window_min_overlap_m"])
    res = E.evaluate(T, m, s, fa, en)
    ev = attach(x, T, res, m)
    ev["w_ticket"] = 1.0
    ev["w_curb_day"] = E.curb_day_weights(ev.piece.values, ev.didx.values, ev.family.astype(str).values)
    log(f"evaluated {len(ev):,} tickets ({m.n_prof:,} rule profiles)")

    quarters = sorted(ev.quarter.unique())
    primary_q = quarters[-V["primary_quarters"]:]
    B = V["bootstrap_resamples"]
    head = headline(ev, primary_q, B)
    log("bootstrap done")

    curve = []
    for tol in V["tolerance_curve_m"]:
        r = E.evaluate(T, m, E.Settings(tol=tol, near_time_min=V["near_miss_time_min"], near_pos_m=V["near_miss_position_m"],
                                        window_min_overlap_m=V["window_min_overlap_m"]), fa, en)["outcome"]
        for f in E.FAMS:
            sel = (T["fam"] == E.FAM[f]) & (r != E.O["NO_CURB"])
            n = max(sel.sum(), 1)
            curve.append({"tol_m": tol, "family": f, "agree": float(np.isin(r[sel], [0, 1]).sum() / n),
                          "agree_same_side": float((r[sel] == 0).sum() / n),
                          "permissive": float((r[sel] == E.O["MISSING_RULE"]).sum() / n)})
    log("tolerance curve done")

    tables = {by: rate_table(ev, by) for by in ("family", "code", "ward", "muni", "form", "geo_conf", "side_source", "l1")}
    ev["hour"] = ev.ts.dt.hour
    ev["weekday"] = pd.Categorical(np.array(WEEKDAYS)[ev.ts.dt.weekday], categories=WEEKDAYS, ordered=True)
    tables["hour"] = rate_table(ev, "hour")
    tables["weekday"] = rate_table(ev, "weekday")
    drift = {}
    for f in E.FAMS:
        e = ev[(ev.family == f) & (ev.outcome != "NO_CURB")]
        for wn in ("w_ticket", "w_curb_day"):
            q = e.groupby("quarter").apply(lambda d, wn=wn: (d[wn] * (d.outcome == "MISSING_RULE")).sum() / d[wn].sum())
            drift.setdefault(f, {})[wn[2:]] = {k: float(v) for k, v in q.items()}
        drift[f]["tickets"] = {k: int(v) for k, v in e.groupby("quarter").size().items()}
    mism = {}
    for f in E.FAMS:
        e = ev[(ev.family == f) & (ev.outcome == "TYPE_MISMATCH")]
        mism[f] = {k: int(v) for k, v in e.strict_state.value_counts().items()}
    outcome_counts = {f: {k: int(v) for k, v in ev[ev.family == f].outcome.value_counts().items()} for f in E.FAMS}

    old = old_method(g, m, fa, en) if not years or set(V["old_method"]["years"]) <= set(map(int, years)) else None
    log(f"old method: {old and round(old['block_level_free'] * 100, 1)}%")

    ctrl = None
    if not skip_controls:
        evm = res["outcome"] != E.O["NO_CURB"]
        Tm = controls.subset(T, np.where(evm)[0])
        grp = pd.factorize(ev.code.astype(str).values[evm] + "|" + ev.ward.astype(str).values[evm])[0]
        cc = V["controls"]
        wc = data.ward_of_cid(g)
        wid = {w: i for i, w in enumerate(sorted({str(v) for v in wc.values()}))}
        piece_ward = np.array([wid.get(str(wc.get(int(c))), -1) for c in m.cid])
        tward = np.array([wid.get(str(w), -2) for w in ev.ward.astype(str).values[evm]])
        ctrl = controls.run(Tm, grp, m, s, fa, en, Tm["cid"], cc["permutations"], cc["sample"] if not sample else min(sample, cc["sample"]),
                            cc["seed"], B=B, ward=tward, piece_ward=piece_ward)
        log("controls done")

    hold = permit_holdout(x, m, fa, en) if {2023, 2024, 2025} <= set(map(int, years)) else None
    log("permit holdout done")

    unl_path = data.WORK / "unlocated_rules.parquet"
    if not unl_path.exists():
        from ..compile import unlocated_only
        unlocated_only()
    unl = pd.read_parquet(unl_path)
    hc = V["hotspot"]
    h, hot_tickets = hotspots.find(ev, hc)
    h = hotspots.label(h, hot_tickets, g.edges, unl)
    log(f"{len(h):,} hotspots")

    # what fixing each cause would clear (hotspot tickets and curb-days)
    bad = ev[ev.outcome.isin(hotspots.BAD)].copy()
    bad["sidek"] = bad.side.astype(str).replace({"nan": "B", "None": "B"})
    hk = h.set_index(["cid", "sidek"])[["label", "unlocated_reason"]]
    bad = bad.join(hk, on=["cid", "sidek"], how="inner")
    causes = (bad.assign(cause=np.where(bad.label == "EXPLAINED_UNLOCATED", "unlocated: " + bad.unlocated_reason, bad.label))
              .groupby("cause").agg(tickets=("ts", "size"), curb_days=("w_curb_day", "sum")).sort_values("curb_days", ascending=False))

    docs = ROOT / "docs"
    keep = ["cid", "sidek", "street", "lat", "lon", "n_tickets", "n_days", "first", "last", "span_days", "missing_rule",
            "near_miss_time", "near_miss_position", "top_code", "family", "label", "unlocated_rule", "example_location", "streetview"]
    hh = h[keep].copy()
    hh.insert(0, "rank", range(1, len(hh) + 1))
    hh = hh.rename(columns={"sidek": "side"})
    if not sample:
        hh.head(hc["top"]).to_csv(docs / "validation_hotspots.csv", index=False)
        rv = hotspots.review_sample(hh, hc["review_sample"])
        rv.to_csv(docs / "validation_review_sample.csv", index=False)
        json.dump(hotspots.debug_layer(h, hc["debug_max"]), open(ROOT / "web" / "data" / "qa_conflicts.json", "w"),
                  separators=(",", ":"))

    summary = {
        "built": dt.datetime.now().isoformat(timespec="minutes"), "sample": sample, "years": list(map(int, years)),
        "primary": {"family": V["primary_family"], "weighting": V["primary_weighting"], "quarters": primary_q,
                    "metric": head[V["primary_family"]]["primary"][V["primary_weighting"]]["permissive"]},
        "in_scope_share": codebook_share(), "geocode": geo, "headline": head, "tolerance_curve": curve,
        "drift": drift, "type_mismatch_states": mism, "outcomes": outcome_counts, "old_method": old,
        "controls": ctrl, "permit_holdout": hold,
        "hotspots": {"count": int(len(h)), "by_label": {k: int(v) for k, v in h.label.value_counts().items()},
                     "tickets": int(h.n_tickets.sum()), "causes": causes.reset_index().to_dict("records"),
                     "top": hh.head(10).to_dict("records")},
        "unlocated_rules": int(len(unl)), "unlocated_by_reason": {k: int(v) for k, v in unl.reason.value_counts().items()},
        "codebook": [{k: e[k] for k in ("code", "description", "family", "expected", "kind", "sign", "why")} for e in codebook.entries()],
        "settings": {"position_tolerance_m": CFG["position_tolerance_m"], **{k: v for k, v in V.items()}},
    }
    if ctrl:
        summary["primary"]["time_lift"] = ctrl["families"][V["primary_family"]]["time"]["lift"]
        summary["primary"]["time_lift_ci"] = ctrl["families"][V["primary_family"]]["time"]["lift_ci"]
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1, default=str))
    for k, tb in tables.items():
        tb.to_csv(out_dir / f"by_{k}.csv", index=False)
    ev.drop(columns=["l3", "l4"]).to_parquet(out_dir / "tickets_evaluated.parquet")
    if not sample:
        report.write(summary, tables, ROOT / "docs" / "validation_report.md")
    log("written " + str(out_dir / "summary.json"))
    return summary


def codebook_share() -> dict | None:
    p = data.OUT / "profile.json"
    if not p.exists():
        return None
    prof = json.load(open(p))
    fam = {}
    for c in prof["codes"]:
        f = codebook.lookup(c["description"])["family"]
        fam[f] = fam.get(f, 0) + c["n"]
    tot = prof["total"]
    return {"total": tot, **{f: n / tot for f, n in fam.items()}, "in_scope": 1 - fam.get("out_of_scope", 0) / tot}
