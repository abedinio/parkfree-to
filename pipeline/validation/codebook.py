"""Load the infraction codebook and match tickets to it by description.

Usage: python -m pipeline.validation.codebook   (prints the in-scope share of ticket volume)
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FAMILIES = ("signed_prohibition", "paid", "permit", "time_limit", "hydrant", "out_of_scope")
STATES = {"NO_STOPPING", "NO_STANDING", "NO_PARKING", "RESERVED", "UNUSABLE", "PAID", "PERMIT", "FREE"}
OUT = {"id": -1, "description": None, "family": "out_of_scope", "expected": None, "kind": None, "stricter": [], "sign": False,
       "why": "Not in the codebook (below 0.1% of volume and not a compiled curb rule)", "code": None}


def norm(desc: str | None) -> str:
    return re.sub(r"\s+", " ", (desc or "").replace('"', "")).strip().upper()


@lru_cache(maxsize=4)
def raw(path: str | None = None) -> dict:
    return yaml.safe_load(open(path or HERE / "codebook.yaml"))


def families(path: str | None = None) -> dict[str, list[str]]:
    """family -> agreeing states (as written in the codebook, e.g. 'UNUSABLE/hydrant')."""
    return {f: list(v.get("agree") or []) for f, v in raw(path)["families"].items()}


@lru_cache(maxsize=4)
def load(path: str | None = None) -> dict[str, dict]:
    """Normalised description -> entry (with a stable integer id). Raises on a malformed codebook."""
    out: dict[str, dict] = {}
    for i, e in enumerate(raw(path)["codes"]):
        if e["family"] not in FAMILIES:
            raise ValueError(f"code {e['code']}: unknown family {e['family']}")
        exp = e.get("expected")
        if e["family"] != "out_of_scope" and exp not in STATES:
            raise ValueError(f"code {e['code']}: in-scope entry needs an expected state, got {exp}")
        entry = {"id": i, "code": str(e["code"]), "family": e["family"], "expected": exp, "kind": e.get("kind"),
                 "stricter": list(e.get("stricter") or []), "sign": bool(e.get("sign")), "why": e["why"],
                 "description": e["descriptions"][0]}
        for d in e["descriptions"]:
            k = norm(d)
            if k in out:
                raise ValueError(f"description listed twice: {d}")
            out[k] = entry
    return out


def entries(path: str | None = None) -> list[dict]:
    seen = {}
    for e in load(path).values():
        seen[e["id"]] = e
    return [seen[k] for k in sorted(seen)]


def lookup(desc: str | None) -> dict:
    return load().get(norm(desc), OUT)


def main():
    prof = json.load(open(ROOT / "data" / "work" / "validation" / "profile.json"))
    total = prof["total"]
    fam: dict[str, int] = {f: 0 for f in FAMILIES}
    missing = []
    for c in prof["codes"]:
        e = lookup(c["description"])
        fam[e["family"]] += c["n"]
        if e is OUT and c["share"] >= 0.001:
            missing.append(c)
    for f in FAMILIES:
        print(f"{f:20s} {fam[f]:>10,} {fam[f] / total:7.2%}")
    ins = total - fam["out_of_scope"]
    print(f"{'in scope':20s} {ins:>10,} {ins / total:7.2%}")
    if missing:
        print("codes >= 0.1% missing from the codebook:", [(c["code"], c["description"]) for c in missing])


if __name__ == "__main__":
    main()
