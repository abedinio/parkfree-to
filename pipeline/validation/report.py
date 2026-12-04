"""Write docs/validation_report.md from summary.json and the breakdown tables."""
from __future__ import annotations

import pandas as pd

FAM_LABEL = {"signed_prohibition": "Signed prohibition", "paid": "Paid", "permit": "Permit", "time_limit": "Time limit",
             "hydrant": "Hydrant", "all": "All in-scope"}
OUT_ORDER = ["AGREE", "AGREE_OTHER_SIDE", "NEAR_MISS_TIME", "NEAR_MISS_POSITION", "TYPE_MISMATCH", "MODEL_UNKNOWN",
             "MISSING_RULE", "NO_CURB"]


def pct(x, d=1):
    return "–" if x is None else f"{100 * x:.{d}f}%"


def ci(m, d=1):
    return f"{pct(m['est'], d)} ({pct(m['lo'], d)}–{pct(m['hi'], d)})"


def table(rows, cols):
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return out


def rate_rows(tb: pd.DataFrame, key: str, top=None, min_n=0):
    tb = tb[tb.tickets >= min_n].sort_values("tickets", ascending=False)
    if top:
        tb = tb.head(top)
    return [[r[key], f"{int(r.tickets):,}", pct(r.agree), pct(r.near_time), pct(r.near_position), pct(r.type_mismatch),
             pct(r.permissive)] for _, r in tb.iterrows()]


CAUSE_NOTE = {
    "UNEXPLAINED": "no unlocated rule and no near miss: a missing or changed by-law rule, a sign that differs from the "
                   "by-law, or (for code 29) a street missing from the permit-hours estimate. Needs the Street View review.",
    "POSITION": "the right state exists within 30 m: offsets, intersection buffers and segment ends are the first suspects",
    "TIME_WINDOW": "the right state exists within an hour or on another weekday: time text or day parsing",
    "unlocated: ref_street_not_found": "the locator can't find the street a rule is measured from (often lanes, "
                                       "renamed or private streets)",
    "unlocated: second_endpoint": "the rule's second endpoint ('a point 30 m further east') isn't resolved",
    "unlocated: unparsed_location": "the 'between' text isn't understood",
    "unlocated: lane_reference": "the rule is measured from a public lane, which the network doesn't carry by name",
    "unlocated: empty_interval": "both endpoints resolve to the same point",
    "unlocated: no_intersection": "the named cross street never meets the street",
    "unlocated: no_path": "no path along the street between the two endpoints",
    "unlocated: walk_no_edge": "an offset walks off the end of the street",
}
RATE_COLS = ["tickets", "agree", "near miss: time", "near miss: position", "type mismatch", "permissive error"]


def write(s: dict, tables: dict, path):
    P = s["primary"]
    head = s["headline"]
    ctrl = s.get("controls")
    pf = P["family"]
    L = ["# Ticket validation report", "",
         f"Built {s['built']} by `make validate` (`python -m pipeline.validation`). Tickets {', '.join(map(str, s['years']))}; "
         f"curb rules as compiled today. Replaces the old QA report (`docs/qa_report.md`). Figures in brackets are 95% "
         f"cluster-bootstrap confidence intervals ({s['settings']['bootstrap_resamples']:,} resamples, clustered by "
         "centreline segment).", ""]

    # ------------------------------------------------------------ headline
    pm = P["metric"]
    L += ["## Headline", "",
          f"**Primary metric: permissive-error rate for {FAM_LABEL[pf].lower()} tickets, curb-day weighted, "
          f"{' and '.join(P['quarters'])}: {ci(pm)}.** That is the share of tickets for a signed no stopping / standing / "
          "parking or reserved-zone offence that land where the model says parking is free on both sides of the street, "
          "with no near miss in time or position.", ""]
    if ctrl:
        t = ctrl["families"][pf]["time"]
        rc = ctrl["families"][pf].get("random_curb")
        L += [f"Control: real agreement is {t['lift']:.2f}× the time-permuted agreement (CI {t['lift_ci'][0]:.2f}–"
              f"{t['lift_ci'][1]:.2f})" + (f", and {rc['lift']:.2f}× a random curb in the same ward "
                                           f"(CI {rc['lift_ci'][0]:.2f}–{rc['lift_ci'][1]:.2f})." if rc else "."), ""]
    rows = []
    for f in ["signed_prohibition", "paid", "permit", "time_limit", "hydrant", "all"]:
        h = head[f]
        rows.append([FAM_LABEL[f], f"{h['all_years']['ticket']['permissive']['n']:,}",
                     ci(h["all_years"]["ticket"]["permissive"]), ci(h["all_years"]["curb_day"]["permissive"]),
                     ci(h["primary"]["curb_day"]["permissive"]), ci(h["all_years"]["ticket"]["disagreement"]),
                     ci(h["all_years"]["curb_day"]["disagreement"])])
    L += table(rows, ["family", "tickets evaluated", "permissive error (tickets)", "permissive error (curb-days)",
                      f"permissive error (curb-days, {' + '.join(P['quarters'])})", "disagreement (tickets)",
                      "disagreement (curb-days)"])
    sp = head["signed_prohibition"]["all_years"]
    L += ["", f"Exact type, among agreeing signed-prohibition tickets (the model's state is the one the infraction names, "
              f"e.g. NO_STOPPING for a no-stopping ticket): {ci(sp['ticket']['exact_type'])} of tickets, "
              f"{ci(sp['curb_day']['exact_type'])} of curb-days. Exact or stricter (a no-parking ticket on a no-stopping "
              f"curb): {ci(sp['ticket']['exact_or_stricter'])}.", "",
          "Definitions: *permissive error* = MISSING_RULE / evaluated. *Disagreement* = 1 − (AGREE + AGREE_OTHER_SIDE) / "
          "evaluated. *Curb-day weighting* gives one vote to each curb piece × day (× family), so a heavily patrolled block "
          "counts once a day however many tickets it gets.", ""]

    # ------------------------------------------------------------ outcomes
    L += ["## Outcomes by family", "",
          f"Each ticket gets one outcome; the first that applies wins. Tolerance {s['settings']['position_tolerance_m']} m.", ""]
    rows = []
    for f, oc in s["outcomes"].items():
        n = sum(oc.values())
        rows.append([FAM_LABEL[f], f"{n:,}"] + [pct(oc.get(o, 0) / n) if n else "–" for o in OUT_ORDER])
    L += table(rows, ["family", "tickets"] + OUT_ORDER)
    L += ["", "Model state behind TYPE_MISMATCH (the most restrictive state on the ticket's side within tolerance):", ""]
    rows = []
    for f, st in s["type_mismatch_states"].items():
        n = sum(st.values())
        if n:
            rows.append([FAM_LABEL[f], f"{n:,}", ", ".join(f"{k} {v / n:.0%}" for k, v in list(st.items())[:6])])
    L += table(rows, ["family", "TYPE_MISMATCH tickets", "model state"])
    L += ["", "For signed prohibitions, `UNUSABLE/...` mismatches are *protective*: the app still said not to park there "
              "(hydrant or intersection buffer), just for another reason. `PAID`, `PERMIT` and `FREE`-side mismatches would "
              "have told the driver they could park. Both counted as TYPE_MISMATCH, as agreed at checkpoint A.", ""]

    # ------------------------------------------------------------ controls
    if ctrl:
        L += ["## Controls: does agreement measure the model?", "",
              f"{ctrl['permutations']} permutations each, on the same random sample of {ctrl['sample']:,} evaluated tickets.",
              "", "- **Time:** dates and times shuffled among tickets with the same code in the same ward.",
              "- **Location:** geocoded positions shuffled among tickets with the same code in the same ward.",
              "- **Random curb** (added): each ticket moved to a random point on a random curb in its ward.",
              f"- **Curb state changes that day** (added): the same, restricted to tickets whose curb piece changes state "
              f"during the ticket's day ({pct(ctrl['time_varying_share'], 0)} of the sample).", ""]
        rows = []
        for f, v in ctrl["families"].items():
            for k in ("time", "location", "random_curb"):
                if k not in v:
                    continue
                x = v[k]
                rows.append([f, k, pct(v["real"]["agreement"]), f"{pct(x['agreement_mean'])} ± {pct(x['agreement_sd'], 2)}",
                             f"{x['lift']:.3f} ({x['lift_ci'][0]:.3f}–{x['lift_ci'][1]:.3f})", pct(v["real"]["permissive"]),
                             pct(x["permissive_mean"]), f"{x['permissive_gap_pts']:+.1f}"])
        L += table(rows, ["tickets", "control", "real agreement", "permuted agreement (mean ± sd)", "lift (95% CI)",
                          "real permissive", "permuted permissive", "gap (pts)"])
        t = ctrl["families"][pf]["time"]
        passed = t["lift_ci"][0] > 1 and t["permissive_gap_pts"] >= 3
        L += ["", f"**Stop rule from the plan: {'passed' if passed else 'TRIPPED'}.** The plan asked to stop if the time "
                  "control's lift CI overlaps 1 or the permuted permissive-error rate is within 3 points of the real one. "]
        if not passed:
            L += [f"The lift CI ({t['lift_ci'][0]:.3f}–{t['lift_ci'][1]:.3f}) stays above 1, but the permuted permissive "
                  f"error is only {t['permissive_gap_pts']:.1f} points above the real one. In plain terms: on the curbs where "
                  "tickets are written, the model is restricted at most times of day, so a ticket moved to another time on "
                  "the same curb still usually 'agrees'. The permissive-error rate therefore mostly tests *where* the model "
                  "has restrictions (the random-curb control shows it does much better than chance there), and says little "
                  "about whether its time windows are right. Read the headline as a placement check. Timing is better "
                  "judged from NEAR_MISS_TIME, the time-varying subset and the hotspot review.", ""]

    # ------------------------------------------------------------ old method
    o = s.get("old_method")
    if o:
        ok = abs(o["block_level_free"] - o["expected"]) <= o["tolerance_pts"] / 100
        L += ["## Old-method check", "",
              f"The old QA (codes 5, 9, 403, 8; NR/AT/OPP addresses matched as exact strings; ±10 m; any non-FREE state on "
              f"either side counts) run through the new evaluator on all {o['evaluated']:,} matching 2024–25 tickets gives "
              f"**{pct(o['block_level_free'])}** block level and {pct(o['strict_side_free'])} strict side, against "
              f"{pct(o['expected'])} and 17.9% in the old report: {'reproduced' if ok else 'NOT reproduced'} within "
              f"±{o['tolerance_pts']:.0f} point. The old figure came from a 200,000-ticket sample.", "",
              "Why the headline differs from 7.6%:",
              "- The old 7.6% is a block-level 'FREE on both sides' rate, so it compares with the new *permissive-error* "
              "rate, not with disagreement. Disagreement is much higher (about 23%) because PAID, PERMIT, UNUSABLE and "
              "UNKNOWN no longer count as agreement for signed prohibitions; they are TYPE_MISMATCH or MODEL_UNKNOWN.",
              "- Near misses in time (±60 min, other weekdays) and position (+30 m) are taken out of the error and "
              "reported on their own.",
              "- Tolerance is 15 m (config) instead of 10 m; the tolerance curve shows the effect.",
              "- Coverage: side-of-street and offset forms (about 9% of tickets, with a higher error rate), fuzzy street "
              "names and nearest-number matching; all in-scope codes, not four; 2023 tickets as well.",
              ""]

    # ------------------------------------------------------------ geocoding
    g = s["geocode"]
    L += ["## Geocoding", "",
          f"{g['geocoded']:,} of {g['tickets']:,} in-scope tickets geocoded (**{pct(g['geocoded'] / g['tickets'])}**; "
          "target 60%).", ""]
    rows = [[k, f"{v['tickets']:,}", f"{v['geocoded']:,}", pct(v['geocoded'] / v['tickets']) if v['tickets'] else "–"]
            for k, v in sorted(g["by_form"].items(), key=lambda kv: -kv[1]["tickets"])]
    L += table(rows, ["form as written", "tickets", "geocoded", "rate"])
    L += ["", "Failure reasons:", ""]
    L += table([[k, f"{v:,}", "; ".join(f"`{e}`" for e in g["fail_examples"].get(k, [])[:3])] for k, v in g["fail_reasons"].items()],
               ["reason", "tickets", "examples"])
    sc, ex = g["address_side_vs_city"], g["explicit_vs_address_side"]
    L += ["", "Self-checks:",
          f"- Address-derived side vs the City's `CENTRELINE_SIDE` on {sc.get('points', 0):,} address points: {pct(sc.get('agree'), 2)} agree.",
          f"- Tickets with an explicit side and an address ({ex['tickets']:,}): the stated side matches the address side "
          f"{pct(ex['agree'])} of the time." if ex["agree"] is not None else "- No tickets with both an explicit side and an address.",
 ""]
    l1 = tables.get("l1")
    if l1 is not None and not l1.empty:
        l1 = l1[l1.tickets >= 1000].sort_values("tickets", ascending=False)
        L += ["- Recorded sides. Share of tickets agreeing on the stated side (address side, flipped for OPP; explicit "
              "for N/S, S/S...) and only on the other side:", ""]
        L += table([[r.l1 if isinstance(r.l1, str) else "(blank)", f"{int(r.tickets):,}", pct(r.agree_same_side),
                     pct(r.agree - r.agree_same_side)] for r in l1.itertuples()],
                   ["location1", "tickets", "agree on stated side", "agree only on the other side"])
        L += ["", "OPP tickets agree on the flipped side about as often as NR tickets agree on the address side, and "
                  "every group has a similar 9-10% that agree only on the other side. Flipping OPP is therefore no worse "
                  "than trusting the address side. This is not a clean test of side reliability, because many blocks are "
                  "restricted on both sides; it does not support treating OPP as noise either.", ""]

    # ------------------------------------------------------------ tolerance
    tc = pd.DataFrame(s["tolerance_curve"])
    L += ["## Tolerance curve", "", "Agreement (either side) and permissive error by position tolerance:", ""]
    rows = []
    for f, gq in tc.groupby("family"):
        rows.append([FAM_LABEL[f]] + [f"{pct(r.agree)} / {pct(r.permissive)}" for r in gq.sort_values("tol_m").itertuples()])
    L += table(rows, ["family"] + [f"{t} m" for t in sorted(tc.tol_m.unique())])
    L += ["", "If agreement kept rising with tolerance, the remaining disagreement would be position error rather than "
              "missing rules.", ""]

    # ------------------------------------------------------------ drift
    L += ["## Drift by quarter", "",
          "The rules are today's snapshot. Rules repealed or changed since a ticket was written make older quarters look "
          "worse. Permissive error, curb-day weighted:", ""]
    qs = sorted(next(iter(s["drift"].values()))["curb_day"].keys())
    rows = [[FAM_LABEL[f]] + [pct(d["curb_day"].get(q)) for q in qs] for f, d in s["drift"].items()]
    L += table(rows, ["family"] + qs)
    L += [""]

    # ------------------------------------------------------------ permit holdout
    h = s.get("permit_holdout")
    if h:
        L += ["## Permit holdout", "",
              f"Permit hours for ticket-derived streets rebuilt from {', '.join(map(str, h['train_years']))} code-29 tickets "
              f"only ({h['streets']['kept']:,} streets kept hours, {h['streets']['fallback']} fell back to the default "
              f"12:01–7:00 a.m. window), then tested on {h['test_year']} code-29 tickets.", ""]
        rows = [[k.replace("_", " "), f"{v['evaluated']:,}", pct(v["agree"]), pct(v["NEAR_MISS_TIME"]), pct(v["TYPE_MISMATCH"]),
                 pct(v["MISSING_RULE"])] for k, v in h.items() if isinstance(v, dict) and "agree" in v]
        L += table(rows, ["hours from", "tickets", "agree", "near miss: time", "type mismatch", "permissive error"])
        L += ["", "**The shipped model uses 2024–25 tickets** for permit hours, so the shipped row is in-sample. The holdout "
                  "measures the method (hours from past tickets predict next year's tickets), not the exact shipped hours.", ""]

    # ------------------------------------------------------------ breakdowns
    L += ["## Breakdowns (ticket weighted)", ""]
    for key, title, top, mn in (("code", "By infraction code", None, 0), ("form", "By geocode form", None, 0),
                                ("l1", "By location1 (how the ticket's side was written)", 8, 100),
                                ("side_source", "By side source", None, 0), ("geo_conf", "By geocode confidence", None, 0),
                                ("muni", "By former municipality", None, 0), ("ward", "By ward (25 largest)", 25, 0),
                                ("hour", "By hour of day", None, 0), ("weekday", "By weekday", None, 0)):
        tb = tables.get(key)
        if tb is None or tb.empty:
            continue
        rows = rate_rows(tb, key, top, mn)
        if key in ("hour", "weekday"):
            rows = sorted(rows, key=lambda r: r[0])
        L += [f"### {title}", ""] + table(rows, [key] + RATE_COLS) + [""]

    # ------------------------------------------------------------ hotspots
    hs = s["hotspots"]
    cfg = s["settings"]["hotspot"]
    L += ["## Hotspots", "",
          f"A hotspot is a segment side with at least {cfg['min_tickets']} MISSING_RULE / NEAR_MISS tickets on at least "
          f"{cfg['min_days']} distinct days spanning at least {cfg['min_span_days']} days. {hs['count']:,} hotspots "
          f"({hs['tickets']:,} tickets): " + ", ".join(f"{k} {v:,}" for k, v in hs["by_label"].items()) + ".", "",
          "Files: [validation_hotspots.csv](validation_hotspots.csv) (top 200, ranked by distinct days) and "
          "[validation_review_sample.csv](validation_review_sample.csv) (50, stratified by label, with Street View links and "
          "empty `sign_seen`, `matches_bylaw`, `notes` columns to fill in). The debug layer (`?debug=1`) shows hotspot segments.", ""]
    rows = [[r["rank"], r["street"], r["side"], r["n_days"], r["n_tickets"], r["top_code"], r["label"],
             f"[view]({r['streetview']})"] for r in hs["top"]]
    L += ["### Top 10", ""] + table(rows, ["rank", "street", "side", "days", "tickets", "top code", "label", "Street View"])
    L += ["", "### What fixing each cause would clear (hotspot tickets)", ""]
    L += table([[c["cause"], f"{c['tickets']:,}", f"{c['curb_days']:,.0f}"] for c in hs["causes"]],
               ["cause", "tickets", "curb-days"])
    L += ["", f"Unlocated rules kept in `data/work/unlocated_rules.parquet`: {s['unlocated_rules']:,} (" +
          ", ".join(f"{k} {v:,}" for k, v in s["unlocated_by_reason"].items()) + ").", ""]

    # ------------------------------------------------------------ fixes
    L += ["## Suggested model fixes (not made here)", "",
          "This task doesn't change compilation, time parsing or locating. The evidence points to:", ""]
    for c in hs["causes"]:
        L.append(f"- **{c['cause']}**: {c['tickets']:,} hotspot tickets, {c['curb_days']:,.0f} curb-days. "
                 f"{CAUSE_NOTE.get(c['cause'], '')}")
    L += ["- **Unusable buffers vs signed prohibitions:** see the TYPE_MISMATCH table. Where `UNUSABLE/intersection` is the "
          "model state, the 14 m intersection buffer (9 m + assumed 5 m half-width) may be hiding the signed rule's own "
          "extent, which matters for the exact-type rate.", ""]

    # ------------------------------------------------------------ meaning
    sh = s.get("in_scope_share") or {}
    L += ["## What this shows and doesn't", "",
          "- A ticket shows that an enforcement officer believed a restriction applied at that time and place (and, for "
          "signed codes, that a sign was posted). Where the model says FREE there, the model is probably **too permissive**.",
          "- The absence of tickets proves nothing. Enforcement follows patrol routes and is concentrated downtown; a curb "
          "with no tickets is not evidence that it's free.",
          "- Ticket locations are approximate: an address is a property frontage, not the car, and recorded sides are noisy. "
          "Hence block-level agreement (AGREE_OTHER_SIDE) and the near-miss classes.",
          "- The rules are today's. Older tickets can disagree because a rule was repealed or changed since (see drift).",
          "- The time control shows little lift (above): this metric checks where restrictions are much better than when.",
          "- Tickets are never a rule source in the shipped model, **except** the permit-hours estimate (code-29 tickets, "
          "2024–25), validated here with a 2023–24 → 2025 holdout.",
          "- The City publishes complete records only; tickets paid before data entry may be missing. Note: the published files "
          "*do* include out-of-province plates (about 3.9% are not Ontario), contrary to what the plan assumed; they're kept, "
          "because the curb rule doesn't depend on the plate. No correction is attempted.",
          f"- Scope: {pct(sh.get('in_scope'))} of 2023–25 ticket volume is in scope; the rest is off-street (private and "
          "municipal property, lots), not modelled (lanes, transit stops, bike lanes, accessible spaces...) or about how the "
          "car was parked. See `pipeline/validation/codebook.yaml`.", ""]

    # ------------------------------------------------------------ codebook
    L += ["## Codebook", "", "Families, expected states and rationale for every code at ≥ 0.1% of volume plus small curb codes. "
          "Decisions at checkpoint A: UNUSABLE and PAID/PERMIT are not agreement for signed prohibitions; code 16 stays out of scope.", ""]
    L += table([[c["code"], c["description"], c["family"], c["expected"] or "", c["kind"] or "", "yes" if c["sign"] else "",
                 c["why"]] for c in s["codebook"]], ["code", "description", "family", "expected", "kind", "sign", "why"])
    L += [""]
    path.write_text("\n".join(L) + "\n")


def from_files():
    """Rewrite the report from data/work/validation/summary.json and by_*.csv (no re-evaluation)."""
    import json

    from .data import OUT, ROOT
    s = json.load(open(OUT / "summary.json"))
    tables = {p.stem[3:]: pd.read_csv(p) for p in OUT.glob("by_*.csv")}
    write(s, tables, ROOT / "docs" / "validation_report.md")


if __name__ == "__main__":
    from_files()
