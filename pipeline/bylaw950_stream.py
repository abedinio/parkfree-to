"""Step 2.1: stream the 814 MB Chapter 950 JSON (never json.load) into a compact
parquet with one row per regulation, plus a schedule inventory.

Output: data/work/rules_950.parquet, docs/inventory_950.md
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import ijson
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "bylaw950.json"
WORK = ROOT / "data" / "work"

FIELD_RE = re.compile(r"templateID_950_(\w+?)_(.+)$")


def stream(path: Path = RAW):
    with open(path, "rb") as f:
        for r in ijson.items(f, "value.item", use_float=True):
            fields = {}
            template = None
            for k, v in (r.get("byLawDetailFields") or {}).items():
                if v is None or v == "":
                    continue
                m = FIELD_RE.match(k)
                if not m:
                    continue
                template = m.group(1)
                fields[m.group(2)] = v
            parsed = {}
            for p in r.get("parsedTableData") or []:
                val = p.get("value") or {}
                st = val.get("SuperType")
                obj = (val.get("ParsedObject") or {}).get(st) if st else None
                parsed[p.get("key")] = {"type": st, "obj": obj, "match": val.get("Match")}
            yield {
                "id": r.get("id"),
                "schedule": r.get("displayName"),
                "template": template,
                "fields": json.dumps(fields),
                "parsed": json.dumps(parsed),
                "status": r.get("latestRegulationActionByStatus"),
                "effective": r.get("latestRegulationActionEffectiveDate"),
                "expiry": r.get("latestRegulationActionExpiryDate"),
                "bylaw": r.get("latestRegulationActionByLaw"),
                "actions": json.dumps([
                    {k: a.get(k) for k in ("regulationAction", "regulationBylawNumber",
                                           "regulationEffective", "regulationExpiry")}
                    for a in r.get("regulationActions") or []]),
                "pubstatus": r.get("regulationPubstatus"),
                "modified": r.get("__ModifiedOn"),
            }


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    rows = list(stream())
    df = pd.DataFrame(rows)
    df.to_parquet(WORK / "rules_950.parquet", index=False)
    inv = df.groupby(["template", "schedule", "status"], dropna=False).size().unstack(fill_value=0)
    (ROOT / "docs").mkdir(exist_ok=True)
    with open(ROOT / "docs" / "inventory_950.md", "w") as f:
        f.write(f"# Chapter 950 schedule inventory\n\n{len(df)} records streamed from `bylaw950.json`.\n\n")
        f.write(inv.to_markdown() if hasattr(inv, "to_markdown") else inv.to_string())
        f.write("\n")
    print(inv.to_string())
    print(len(df), "records")


if __name__ == "__main__":
    main()
