"""Phase 3: evaluate every geocoded in-scope ticket against the curb model.

Speed: the state of a rule set depends on the date only through, per rule, "in force today?" and "which
weekday does it read today?" (holidays can mean Sunday or off). Dates with the same pattern form a class;
each (rule set, class) gets one 96-slot profile filled by pipeline.engine.state itself (at slot start + 1
minute, so 12:01 a.m. starts count). Lookups are then numpy indexing.

Outcome ladder (first match wins): AGREE, AGREE_OTHER_SIDE, NEAR_MISS_TIME, NEAR_MISS_POSITION,
TYPE_MISMATCH, MODEL_UNKNOWN, MISSING_RULE. Tickets on a centreline edge with no curb pieces are NO_CURB.
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .. import engine
from . import codebook

OUTCOMES = ["AGREE", "AGREE_OTHER_SIDE", "NEAR_MISS_TIME", "NEAR_MISS_POSITION", "TYPE_MISMATCH",
            "MODEL_UNKNOWN", "MISSING_RULE", "NO_CURB"]
O = {k: i for i, k in enumerate(OUTCOMES)}
SLOTS = 96
FAMS = ["signed_prohibition", "paid", "permit", "time_limit", "hydrant"]
FAM = {f: i for i, f in enumerate(FAMS)}


# ---------------------------------------------------------------- the model: curb pieces + rule profiles
@dataclass
class Model:
    rules: list
    cid: np.ndarray          # per piece
    side: np.ndarray         # 0 = L, 1 = R
    a: np.ndarray
    b: np.ndarray
    rs: np.ndarray           # rule-set id per piece
    rs_rules: list           # rule-set id -> list of rule dicts
    hyd: np.ndarray = None   # per piece: has a hydrant rule
    d0: dt.date = dt.date(2022, 12, 20)
    nd: int = 1130
    labels: list = field(default_factory=list)

    @classmethod
    def from_frame(cls, cur: pd.DataFrame, rules: list, d0=dt.date(2022, 12, 20), d1=dt.date(2026, 1, 10)):
        cur = cur.sort_values(["cid", "side", "a"]).reset_index(drop=True)
        codes, uniq = pd.factorize(cur.r.fillna(""))
        rs_rules = [[rules[int(x)] for x in s.split(",")] if s else [] for s in uniq]
        m = cls(rules=rules, cid=cur.cid.values.astype(np.int64), side=(cur.side.values == "R").astype(np.int8),
                a=cur.a.values.astype(float), b=cur.b.values.astype(float), rs=codes.astype(np.int64),
                rs_rules=rs_rules, d0=d0, nd=(d1 - d0).days + 1)
        m.hyd = np.array([any(r.get("k") == "hydrant" for r in rr) for rr in rs_rules])[m.rs]
        m.frame = cur
        m._prepare()
        return m

    # date classes ------------------------------------------------
    def _prepare(self):
        days = [self.d0 + dt.timedelta(i) for i in range(self.nd)]
        self.days = days
        ordn = np.array([d.toordinal() for d in days])
        mon = np.array([d.month for d in days])
        dom = np.array([d.day for d in days])
        md = mon * 100 + dom
        wd = np.array([d.weekday() for d in days])
        hol = np.array([engine.is_holiday(d) for d in days])
        V = np.zeros((len(self.rules), self.nd), dtype=np.uint8)
        for i, r in enumerate(self.rules):
            ok = np.ones(self.nd, bool)
            if r.get("eff"):
                ok &= ordn >= dt.date.fromisoformat(r["eff"][:10]).toordinal()
            if r.get("exp"):
                ok &= ordn <= dt.date.fromisoformat(r["exp"][:10]).toordinal()
            w = r.get("w") or {}
            if w.get("dr"):
                lo, hi = (dt.date.fromisoformat(x).toordinal() for x in w["dr"])
                ok &= (ordn >= lo) & (ordn <= hi)
            if w.get("md"):
                lo, hi = w["md"]
                ok &= ((md >= lo) & (md <= hi)) if lo <= hi else ((md >= lo) | (md <= hi))
            if w.get("m"):
                ok &= ((w["m"] >> (mon - 1)) & 1).astype(bool)
            if w.get("dom"):
                lo, hi = w["dom"]
                ok &= (dom >= lo) & (dom <= hi)
            if w.get("xh"):
                ok &= ~hol
            wde = np.where(hol & bool(w.get("hs")), 6, wd)
            V[i] = np.where(ok, wde + 1, 0)
        cls = np.zeros((len(self.rs_rules), self.nd), dtype=np.int16)
        rep = []
        for k, rr in enumerate(self.rs_rules):
            if not rr:
                # no rules: weekday alone can't matter, one class
                rep.append([0])
                continue
            M = V[[r["id"] for r in rr]]
            _, first, inv = np.unique(M.T, axis=0, return_index=True, return_inverse=True)
            cls[k] = inv.reshape(-1)
            rep.append(list(first))
        self.cls, self.rep = cls, rep
        self.keys = np.zeros(0, np.int64)        # sorted (rule set, day class) keys with a profile
        self.key_rows = np.zeros(0, np.int64)
        self.P = np.zeros((4096, SLOTS), dtype=np.int16)
        self.n_prof = 0
        self.label_id: dict[str, int] = {}
        # register every label the rules can produce, so label tables never grow mid-evaluation
        for c in ("FREE", "PAID", "PERMIT", "PERMIT_POSSIBLE", "UNKNOWN", "NO_PARKING", "NO_STANDING", "NO_STOPPING"):
            self._label({"code": c})
        for r in self.rules:
            if r["c"] in ("RESERVED", "UNUSABLE", "NO_PARKING"):
                self._label({"code": r["c"], "rule": r})

    def _label(self, st) -> int:
        c = st["code"]
        r = st.get("rule") or {}
        if c in ("RESERVED", "UNUSABLE") or (c == "NO_PARKING" and r.get("k") == "seasonal"):
            c = f"{c}/{r.get('k')}"
        if c not in self.label_id:
            self.label_id[c] = len(self.labels)
            self.labels.append(c)
        return self.label_id[c]

    def _profile(self, rs: int, c: int, full: bool = False) -> np.ndarray:
        """96 slot labels for rule set rs on a day of class c. The state only changes where a rule window
        starts or ends, so engine.state runs at those slots (and the next one) and is carried forward."""
        rr = self.rs_rules[rs]
        day = self.days[self.rep[rs][c]]
        base = dt.datetime(day.year, day.month, day.day, 0, 1)
        if not rr:
            return np.full(SLOTS, self._label({"code": "FREE"}), np.int16)
        if full:
            at = range(SLOTS)
        else:
            b = {0}
            for r in rr:
                for _, st, en in (r.get("w") or {}).get("w") or [[127, 0, 1440]]:
                    for x in (st, en):
                        k = (int(x) % 1440) // 15
                        b.update((k, min(k + 1, SLOTS - 1)))
            at = sorted(b)
        out = np.empty(SLOTS, np.int16)
        nxt = list(at[1:]) + [SLOTS]
        for s0, s1 in zip(at, nxt):
            out[s0:s1] = self._label(engine.state(rr, base + dt.timedelta(minutes=15 * s0)))
        return out

    def lookup(self, rs: np.ndarray, didx: np.ndarray, slot: np.ndarray) -> np.ndarray:
        """Label id of rule sets rs at (day index, 15-minute slot)."""
        didx = np.clip(didx, 0, self.nd - 1)
        key = rs.astype(np.int64) * 4096 + self.cls[rs, didx]
        pos = np.searchsorted(self.keys, key)
        pos_c = np.minimum(pos, len(self.keys) - 1)
        miss = (len(self.keys) == 0) | (self.keys[pos_c] != key) if len(self.keys) else np.ones(len(key), bool)
        if miss.any():
            new = np.unique(key[miss])
            rows = np.empty(len(new), np.int64)
            for i, k in enumerate(new.tolist()):
                if self.n_prof >= len(self.P):
                    self.P = np.vstack([self.P, np.zeros_like(self.P)])
                self.P[self.n_prof] = self._profile(k // 4096, k % 4096)
                rows[i] = self.n_prof
                self.n_prof += 1
            keys = np.concatenate([self.keys, new])
            order = np.argsort(keys, kind="stable")
            self.keys, self.key_rows = keys[order], np.concatenate([self.key_rows, rows])[order]
            pos = np.searchsorted(self.keys, key)
        return self.P[self.key_rows[pos], slot]

    def tables(self, entries: list[dict], fam_agree: dict, agree_any_nonfree=False):
        """Boolean tables over labels: agree[fam, label], exact[entry, label], restricted, unknown."""
        L = len(self.labels)
        base = [s.split("/")[0] for s in self.labels]
        agree = np.zeros((len(FAMS), L), bool)
        for f, i in FAM.items():
            states = fam_agree.get(f, [])
            for j, s in enumerate(self.labels):
                agree[i, j] = (s != "FREE") if agree_any_nonfree else (s in states or base[j] in states)
        exact = np.zeros((max(e["id"] for e in entries) + 1, L), bool)
        stricter = np.zeros_like(exact)
        for e in entries:
            for j, s in enumerate(self.labels):
                kind = s.split("/")[1] if "/" in s else None
                exact[e["id"], j] = base[j] == e["expected"] and (e["kind"] is None or e["kind"] == kind)
                stricter[e["id"], j] = base[j] in e["stricter"]
        unknown = np.array([b == "UNKNOWN" for b in base])
        restricted = np.array([b not in ("FREE", "UNKNOWN") for b in base])
        return agree, exact, stricter, restricted, unknown


# ---------------------------------------------------------------- tickets -> arrays
def ticket_arrays(t: pd.DataFrame, m: Model) -> dict:
    """t: geocoded tickets with cid, side, m, pos_precision_m, form, ts, family, entry."""
    ok = t.cid.notna() & t.family.isin(FAMS)
    t = t[ok]
    window = t.form.isin(["side_offset", "offset", "intersection"]).values
    mm = t.m.values.astype(float)
    pr = np.where(window, t.pos_precision_m.values.astype(float), 0.0)
    ts = t.ts.values.astype("datetime64[m]")
    days = (ts.astype("datetime64[D]") - np.datetime64(m.d0)).astype(int)
    mins = (ts - ts.astype("datetime64[D]")).astype(int)
    return dict(idx=t.index.values, cid=t.cid.values.astype(np.int64),
                side=np.select([t.side.values == "L", t.side.values == "R"], [0, 1], -1).astype(np.int8),
                lo=mm - pr, hi=mm + pr, didx=days, slot=mins // 15,
                # windowed forms (offset, intersection) already carry their uncertainty: no extra tolerance
                tolx=np.where(window, 0.0, 1.0),
                fam=t.family.astype(str).map(FAM).values.astype(np.int8), entry=t.entry.values.astype(np.int64))


def pairs(T: dict, m: Model, sel: np.ndarray, reach: float, reach_tol: float = 0.0) -> pd.DataFrame:
    """Ticket x curb-piece pairs on the same centreline edge within `reach` metres."""
    tk = pd.DataFrame({"t": sel, "cid": T["cid"][sel]})
    pc = pd.DataFrame({"p": np.arange(len(m.cid)), "cid": m.cid})
    j = tk.merge(pc, on="cid", how="inner")
    t, p = j.t.values, j.p.values
    dist = np.maximum.reduce([np.zeros(len(t)), m.a[p] - T["hi"][t], T["lo"][t] - m.b[p]])
    keep = dist <= reach - (1 - T["tolx"][t]) * reach_tol
    t, p, dist = t[keep], p[keep], dist[keep]
    same = (T["side"][t] == -1) | (m.side[p] == T["side"][t])
    overlap = np.minimum(T["hi"][t], m.b[p]) - np.maximum(T["lo"][t], m.a[p])
    return pd.DataFrame({"t": t, "p": p, "dist": dist, "same": same, "overlap": overlap})


@dataclass
class Settings:
    tol: float = 15.0
    near_time_min: int = 60
    near_pos_m: float = 30.0
    near_miss: bool = True
    window_min_overlap_m: float = 5.0     # windowed tickets: a piece must overlap the window by a car length
    agree_any_nonfree: bool = False


def ladder(T, m: Model, P: pd.DataFrame, s: Settings, fam_agree, entries, didx=None, slot=None):
    """Outcome per ticket for the tickets in P (others NO_CURB). Returns dict of arrays over all tickets."""
    n = len(T["cid"])
    didx = T["didx"] if didx is None else didx
    slot = T["slot"] if slot is None else slot
    t, p = P.t.values, P.p.values
    s0 = m.lookup(m.rs[p], didx[t], slot[t])
    agree, exact, stricter, restricted, unknown = m.tables(entries, fam_agree, s.agree_any_nonfree)
    fam = T["fam"][t]
    ag = agree[fam, s0] | ((fam == FAM["hydrant"]) & m.hyd[p] & (not s.agree_any_nonfree))
    tol_t = s.tol * T["tolx"][t]
    in_tol = np.where(T["tolx"][t] > 0, P.dist.values <= tol_t, P.overlap.values >= s.window_min_overlap_m)
    same = P.same.values

    def any_by(mask):
        out = np.zeros(n, bool)
        out[t[mask]] = True
        return out

    has = any_by(in_tol)
    a1 = any_by(ag & in_tol & same)
    a2 = any_by(ag & in_tol & ~same)
    out = np.full(n, O["NO_CURB"], np.int8)
    out[has] = O["MISSING_RULE"]
    unk = any_by(unknown[s0] & in_tol)
    res = any_by(restricted[s0] & in_tol)
    out[has & unk] = O["MODEL_UNKNOWN"]
    out[has & res] = O["TYPE_MISMATCH"]
    if s.near_miss:
        npos = any_by(ag & ~in_tol & (P.dist.values <= tol_t + s.near_pos_m))
        out[has & npos] = O["NEAR_MISS_POSITION"]
        # time: +-60 min on the same day, and the same time on the 6 other weekdays
        open_ = has & ~a1 & ~a2
        q = in_tol & open_[t]
        tq, pq = t[q], p[q]
        hit = np.zeros(len(tq), bool)
        k = s.near_time_min // 15
        g = didx[tq].astype(np.int64) * SLOTS + slot[tq]
        for d in list(range(-k, 0)) + list(range(1, k + 1)):
            x = g + d
            hit |= agree[T["fam"][tq], m.lookup(m.rs[pq], x // SLOTS, x % SLOTS)]
        for dd in (-3, -2, -1, 1, 2, 3):
            hit |= agree[T["fam"][tq], m.lookup(m.rs[pq], didx[tq] + dd, slot[tq])]
        ntime = np.zeros(n, bool)
        ntime[tq[hit]] = True
        out[ntime] = O["NEAR_MISS_TIME"]
    out[a2] = O["AGREE_OTHER_SIDE"]
    out[a1] = O["AGREE"]

    # exact type (signed prohibitions that agree), model state and curb piece of each ticket
    ex = any_by(ag & in_tol & exact[T["entry"][t], s0] & np.where(a1[t], same, True))
    st = any_by(ag & in_tol & stricter[T["entry"][t], s0] & np.where(a1[t], same, True))
    order = np.lexsort((P.dist.values, ~same, t))
    first = np.unique(t[order], return_index=True)[1]
    near_t, near_p, near_s = t[order][first], p[order][first], s0[order][first]
    piece = np.full(n, -1, np.int64)
    piece[near_t] = near_p
    state = np.full(n, -1, np.int16)
    state[near_t] = near_s
    # the most restrictive state on the ticket's curb within tolerance (explains TYPE_MISMATCH)
    pri = np.array([engine.PRI.get(lb.split("/")[0], 9) for lb in m.labels])
    q = in_tol & same
    o2 = np.lexsort((pri[s0[q]], t[q]))
    f2 = np.unique(t[q][o2], return_index=True)[1]
    strict = np.full(n, -1, np.int16)
    strict[t[q][o2][f2]] = s0[q][o2][f2]
    return dict(outcome=out, exact=ex, stricter=st, piece=piece, state=state, strict_state=strict)


def evaluate(T, m: Model, s: Settings, fam_agree, entries, chunk=400_000, reach=None, didx=None, slot=None):
    n = len(T["cid"])
    res = {k: None for k in ("outcome", "exact", "stricter", "piece", "state", "strict_state")}
    parts = []
    reach = (s.tol + s.near_pos_m) if reach is None else reach
    for lo in range(0, n, chunk):
        sel = np.arange(lo, min(n, lo + chunk))
        P = pairs(T, m, sel, reach, s.tol)
        r = ladder(T, m, P, s, fam_agree, entries, didx, slot)
        parts.append({k: v[sel] for k, v in r.items()})
    for k in res:
        res[k] = np.concatenate([p[k] for p in parts]) if parts else np.array([])
    return res


# ---------------------------------------------------------------- statistics
def curb_day_weights(piece, didx, fam) -> np.ndarray:
    """One vote per curb piece x day (x family): each ticket gets 1 / tickets in its curb-day."""
    k = pd.DataFrame({"p": piece, "d": didx, "f": fam})
    n = k.groupby(["p", "d", "f"]).p.transform("size").values
    return 1.0 / n


def bootstrap(cluster: np.ndarray, metrics: dict[str, tuple[np.ndarray, np.ndarray]], B=1000, seed=0, block=50):
    """95% cluster-bootstrap CIs for ratio metrics sum(num)/sum(den), resampling clusters with replacement.
    metrics: name -> (num per ticket, den per ticket). Returns name -> (estimate, lo, hi)."""
    cl, inv = np.unique(cluster, return_inverse=True)
    K = len(cl)
    names = list(metrics)
    N = np.zeros((K, len(names)))
    D = np.zeros((K, len(names)))
    for j, nm in enumerate(names):
        num, den = metrics[nm]
        N[:, j] = np.bincount(inv, weights=num, minlength=K)
        D[:, j] = np.bincount(inv, weights=den, minlength=K)
    rng = np.random.default_rng(seed)
    est = N.sum(0) / np.maximum(D.sum(0), 1e-12)
    draws = []
    for b0 in range(0, B, block):
        nb = min(block, B - b0)
        W = np.stack([np.bincount(rng.integers(0, K, K), minlength=K) for _ in range(nb)]).astype(float)
        draws.append((W @ N) / np.maximum(W @ D, 1e-12))
    X = np.vstack(draws)
    lo, hi = np.percentile(X, [2.5, 97.5], axis=0)
    return {nm: (float(est[j]), float(lo[j]), float(hi[j])) for j, nm in enumerate(names)}, X


def load_model(rules=None) -> Model:
    import json

    from .data import WORK
    cur = pd.read_parquet(WORK / "curbs.parquet", columns=["cid", "side", "a", "b", "r"])
    rules = rules if rules is not None else json.load(open(WORK / "rules.json"))
    return Model.from_frame(cur, rules)


def fam_agree_and_entries():
    return codebook.families(), codebook.entries()
