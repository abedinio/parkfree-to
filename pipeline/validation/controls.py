"""Phase 4: permutation controls. Does agreement depend on the model's timing and placement, or would any
time / any place in the same ward score as well?

  time permutation:     shuffle (date, time) among tickets with the same code in the same ward
  location permutation: shuffle geocoded positions among tickets with the same code in the same ward

Two extra diagnostics (not in the original plan, added because the time control shows little lift):
  random curb:          each ticket moved to a random point on a random curb piece of its ward (length-weighted)
  time-varying subset:  the time lift among tickets whose curb's state changes during that day

Real and permuted runs use the same ticket sample. Lift = real agreement / mean permuted agreement, with a
95% cluster-bootstrap CI (clusters = the real ticket's centreline segment).
"""
from __future__ import annotations

import numpy as np

from . import evaluate as E

AGREE = (E.O["AGREE"], E.O["AGREE_OTHER_SIDE"])


def permute_within(groups: np.ndarray, rng) -> np.ndarray:
    """Index array p so that x[p] shuffles x within each group."""
    n = len(groups)
    a = np.lexsort((np.arange(n), groups))
    b = np.lexsort((rng.random(n), groups))
    p = np.empty(n, np.int64)
    p[a] = b
    return p


def subset(T: dict, sel: np.ndarray) -> dict:
    return {k: v[sel] for k, v in T.items()}


def rates(out: np.ndarray, fam: np.ndarray, family: int | None):
    ev = out != E.O["NO_CURB"]
    if family is not None:
        ev &= fam == family
    agree = np.isin(out, AGREE) & ev
    miss = (out == E.O["MISSING_RULE"]) & ev
    return agree, miss, ev


def random_curb(Ts: dict, ward: np.ndarray, piece_ward: np.ndarray, m: E.Model, rng) -> dict:
    """Move each ticket to a random point on a random curb piece in its ward (length-weighted)."""
    Tl = dict(Ts)
    cid, side, pos = Ts["cid"].copy(), Ts["side"].copy(), Ts["lo"].copy()
    L = m.b - m.a
    for w in np.unique(ward):
        idx = np.where(ward == w)[0]
        cand = np.where(piece_ward == w)[0]
        if not len(cand):
            continue
        pr = L[cand] / L[cand].sum()
        pk = rng.choice(cand, size=len(idx), p=pr)
        cid[idx], side[idx] = m.cid[pk], m.side[pk]
        pos[idx] = m.a[pk] + rng.random(len(idx)) * L[pk]
    Tl["cid"], Tl["side"], Tl["lo"], Tl["hi"] = cid, side, pos, pos.copy()
    Tl["tolx"] = np.ones(len(cid))
    return Tl


def varies_today(Ts: dict, piece: np.ndarray, m: E.Model) -> np.ndarray:
    """Does the state of the ticket's curb piece change at some point during the ticket's day?"""
    ok = piece >= 0
    out = np.zeros(len(piece), bool)
    p, d = piece[ok], Ts["didx"][ok]
    first = m.lookup(m.rs[p], d, np.zeros(len(p), np.int64))
    v = np.zeros(len(p), bool)
    for sl in range(1, E.SLOTS):
        v |= m.lookup(m.rs[p], d, np.full(len(p), sl)) != first
    out[ok] = v
    return out


def run(T: dict, groups: np.ndarray, m: E.Model, s: E.Settings, fam_agree, entries, cluster: np.ndarray,
        permutations=20, sample=300_000, seed=7, B=1000, families=("signed_prohibition", None),
        ward=None, piece_ward=None):
    """T: ticket arrays of evaluated tickets; groups: code x ward id per ticket; cluster: cid per ticket;
    ward: ward id per ticket and piece_ward: ward id per curb piece (for the random-curb control)."""
    rng = np.random.default_rng(seed)
    n = len(T["cid"])
    sel = np.sort(rng.choice(n, size=min(sample, n), replace=False))
    Ts, gs, cl = subset(T, sel), groups[sel], cluster[sel]
    rr = E.evaluate(Ts, m, s, fam_agree, entries)
    real = rr["outcome"]
    vary = varies_today(Ts, rr["piece"], m)
    runs = {"time": [], "location": []}
    if ward is not None:
        runs["random_curb"] = []
    for i in range(permutations):
        p = permute_within(gs, rng)
        runs["time"].append(E.evaluate(Ts, m, s, fam_agree, entries, didx=Ts["didx"][p], slot=Ts["slot"][p])["outcome"])
        q = permute_within(gs, rng)
        Tl = dict(Ts)
        for k in ("cid", "side", "lo", "hi", "tolx"):
            Tl[k] = Ts[k][q]
        runs["location"].append(E.evaluate(Tl, m, s, fam_agree, entries)["outcome"])
        if ward is not None:
            runs["random_curb"].append(E.evaluate(random_curb(Ts, ward[sel], piece_ward, m, rng), m, s, fam_agree, entries)["outcome"])
        print(f"  control permutation {i + 1}/{permutations}", flush=True)

    out = {"sample": int(len(sel)), "permutations": permutations, "families": {},
           "time_varying_share": float(vary[real != E.O["NO_CURB"]].mean())}
    for fam_name in list(families) + [f"{families[0]}|varies"]:
        sub = None
        if fam_name and fam_name.endswith("|varies"):
            fam_name, sub = fam_name.split("|")[0], vary
        fid = None if fam_name is None else E.FAM[fam_name]
        key = (fam_name or "all_in_scope") + (" (curb state changes that day)" if sub is not None else "")
        ra, rm, rev = rates(real, Ts["fam"], fid)
        if sub is not None:
            ra, rm, rev = ra & sub, rm & sub, rev & sub
        res = {"real": {"agreement": float(ra.sum() / max(rev.sum(), 1)), "permissive": float(rm.sum() / max(rev.sum(), 1)),
                        "n": int(rev.sum())}}
        for kind, outs in runs.items():
            ag, pm = [], []
            metrics = {"real": (ra.astype(float), rev.astype(float))}
            for j, o in enumerate(outs):
                pa, pmiss, pev = rates(o, Ts["fam"], fid)
                if sub is not None:
                    pa, pmiss, pev = pa & sub, pmiss & sub, pev & sub
                ag.append(pa.sum() / max(pev.sum(), 1))
                pm.append(pmiss.sum() / max(pev.sum(), 1))
                metrics[f"p{j}"] = (pa.astype(float), pev.astype(float))
            _, X = E.bootstrap(cl, metrics, B=B, seed=seed)
            lift_draws = X[:, 0] / np.maximum(X[:, 1:].mean(axis=1), 1e-12)
            lo, hi = np.percentile(lift_draws, [2.5, 97.5])
            res[kind] = {"agreement_mean": float(np.mean(ag)), "agreement_sd": float(np.std(ag, ddof=1)),
                         "permissive_mean": float(np.mean(pm)), "permissive_sd": float(np.std(pm, ddof=1)),
                         "lift": float(res["real"]["agreement"] / max(np.mean(ag), 1e-12)),
                         "lift_ci": [float(lo), float(hi)],
                         "permissive_gap_pts": float(100 * (np.mean(pm) - res["real"]["permissive"]))}
            res[kind]["passes"] = bool(lo > 1 and res[kind]["permissive_gap_pts"] >= 3)
        out["families"][key] = res
    return out
