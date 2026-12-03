"""Step 3: paid on-street parking from Chapter 910.

Source: By-law 253-2026 (enacted 2026-03-26), which deletes and *replaces in full*
Chapter 910 Schedule I (Parking Machines) and Schedule V (Mobile Only Zones).
The consolidated Chapter 910 PDF on the Municipal Code site has no schedules.

The tables have no ruling lines, so rows are rebuilt from word coordinates:
column edges come from the "Column N" header on each page; a new row starts on
every line with a word in the Side column (Column 2).

Output: data/work/paid_910.parquet
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
PDF = ROOT / "data" / "raw" / "bylaw_253_2026.pdf"
AS_OF = "2026-03-26"
SIDES = {"North", "South", "East", "West", "Both"}


def page_columns(words):
    xs = sorted(w["x0"] for w in words if w["text"] == "Column")
    return xs if len(xs) == 6 else None


def extract(pdf_path: Path = PDF) -> pd.DataFrame:
    rows = []
    schedule = None
    cols = None
    with pdfplumber.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            if "SCHEDULE I\n" in text or text.strip().endswith("SCHEDULE I"):
                schedule = "I"
            if "SCHEDULE V" in text:
                schedule = "V"
            if schedule is None:
                continue
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            c = page_columns(words)
            if c:
                cols = c
            if not cols:
                continue
            header_bottom = max((w["bottom"] for w in words if w["text"] in ("Period)", "Period", "Limit)")), default=0)
            body = [w for w in words if w["top"] > header_bottom + 1 and not w["text"].startswith("City")]
            # group into lines
            lines: dict[int, list] = {}
            for w in body:
                key = round(w["top"])
                k2 = next((k for k in lines if abs(k - key) <= 2), key)
                lines.setdefault(k2, []).append(w)
            cur = None
            for top in sorted(lines):
                ws = sorted(lines[top], key=lambda w: w["x0"])
                cells = [[] for _ in range(6)]
                for w in ws:
                    ci = max(i for i in range(6) if w["x0"] >= cols[i] - 3) if w["x0"] >= cols[0] - 3 else 0
                    cells[ci].append(w["text"])
                # skip footers (page numbers)
                if all(not c for c in cells[1:]) and len(ws) == 1 and ws[0]["text"].isdigit():
                    continue
                side = " ".join(cells[1])
                if side in SIDES:
                    if cur:
                        rows.append(cur)
                    cur = {"schedule": schedule, "page": pno + 1, "cells": [[] for _ in range(6)]}
                if cur is None:
                    continue
                for i in range(6):
                    cur["cells"][i].extend(cells[i])
            if cur:
                rows.append(cur)
    out = []
    for r in rows:
        c = [" ".join(x).strip() for x in r["cells"]]
        out.append(dict(schedule=r["schedule"], page=r["page"], highway=c[0], side=c[1], between=c[2],
                        hours=c[3], fee=c[4], max_period=c[5]))
    return pd.DataFrame(out)


FEE_RE = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s*for\s*(\d+)?\s*(hour|hours|minutes|min)", re.I)
PERIOD_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(hour|hours|minutes|min)", re.I)


def fee_cents_per_hour(fee: str) -> int | None:
    m = FEE_RE.search(fee or "")
    if not m:
        return None
    amt = float(m.group(1))
    n = float(m.group(2) or 1)
    unit = m.group(3).lower()
    hours = n if unit.startswith("hour") else n / 60
    return round(amt / hours * 100)


def max_minutes(s: str) -> int | None:
    m = PERIOD_RE.search(s or "")
    if not m:
        return None
    n = float(m.group(1))
    return int(n * 60 if m.group(2).lower().startswith("hour") else n)


def main() -> None:
    df = extract()
    df["fee_cents_h"] = df.fee.map(fee_cents_per_hour)
    df["max_min"] = df.max_period.map(max_minutes)
    df["as_of"] = AS_OF
    out = ROOT / "data" / "work" / "paid_910.parquet"
    df.to_parquet(out, index=False)
    print(df.schedule.value_counts().to_dict(), len(df), "rows")
    print("fee parsed:", df.fee_cents_h.notna().mean().round(3), " max parsed:", df.max_min.notna().mean().round(3))
    print(df.sample(8, random_state=1).to_string())


if __name__ == "__main__":
    main()
