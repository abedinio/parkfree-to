"""Sign crops -> sign type, times and curb side; repeated sightings merged. Pre-fills the review only.

Usage: python -m pipeline.signread.read   (after pipeline.signread.candidates)

Reading (on-device, free):
- text: Apple Vision text recognition (tools/ocr/ocr.swift, built on demand into data/work/bin/ocr)
- colour: share of red pixels (prohibition ring / slash) and green pixels (permissive green P)
- type from the words (PERMIT, NO STOPPING, $ / PAY, ...) or Mapillary's own class when it has one. Signs that are
  clearly something else (construction orange, warning yellow, solid red no-entry / stop, street-name blades, speed
  limits and other words) are dropped; the rest go to review as CHECK with the type left for the reviewer. A plate
  with only times and days is joined to the sign right above or below it in the same photo.
- times through pipeline/timeparse.py after fixing typical recognition slips (730AM -> 7:30AM).
Placing: bearing to the sign and distance from its apparent height (sign_height_m) give a ground point, snapped to
the nearest curb piece within snap_m; only curb pieces with no by-law rule are kept. Sightings of one curb side of
the same type within cluster_m are one sign. Writes data/work/signread/signs.json.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from collections import defaultdict

import numpy as np
from PIL import Image

from ..observe import geom
from ..observe.compare import TO_M, area_subset, load_curbs
from ..observe.fetch import CFG as OCFG
from ..observe.parked import Curbs
from ..observe.report import cross_streets
from ..timeparse import parse
from .candidates import CFG, CROPS, OUT, ROOT, gap_pieces

OCR_SRC = ROOT / "tools" / "ocr" / "ocr.swift"
OCR_BIN = ROOT / "data" / "work" / "bin" / "ocr"
CODES = ["NO_STOPPING", "NO_STANDING", "NO_PARKING", "FREE_LIMIT", "PAID", "PERMIT"]
DAY = r"(MON|TUE|WED|THU|FRI|SAT|SUN)[A-Z]*\.?"
TIME = r"\d{1,2}(?::\d{2})?\s*[AP]M"


# ------------------------------------------------------------------ text
def ocr(paths: list[str]) -> dict[str, list]:
    """{path: [[text, conf, x, y, w, h]]}; cached in data/work/signread/ocr.jsonl."""
    cache_p = OUT / "ocr.jsonl"
    cache = {}
    if cache_p.exists():
        for line in cache_p.read_text().splitlines():
            r = json.loads(line)
            cache[r["f"]] = r["t"]
    todo = [p for p in paths if p not in cache]
    if todo:
        if not OCR_BIN.exists() or OCR_BIN.stat().st_mtime < OCR_SRC.stat().st_mtime:
            OCR_BIN.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["swiftc", "-O", str(OCR_SRC), "-o", str(OCR_BIN)], check=True)
        with open(cache_p, "a") as f:
            for i in range(0, len(todo), 100):
                res = subprocess.run([str(OCR_BIN), *todo[i:i + 100]], capture_output=True, text=True, check=True)
                for line in res.stdout.splitlines():
                    r = json.loads(line)
                    cache[r["f"]] = r["t"]
                    f.write(line + "\n")
    return {p: cache.get(p, []) for p in paths}


def normalise(text: str) -> str:
    t = " " + text.upper().replace("\n", " ") + " "
    t = re.sub(r"\bNOON\b", "12PM", t)
    t = re.sub(r"\bMIDNIGHT\b", "12AM", t)
    t = re.sub(r"(\d)\s*[.:]?\s*(\d{2})\s*([AP])\.?\s*M\b\.?", r"\1:\2\3M", t)      # 730AM, 7.30 A.M.
    t = re.sub(r"(\d)\s*([AP])\.?\s*M\b\.?", r"\1\2M", t)                           # 7 A.M.
    t = re.sub(r"\s+", " ", t)
    return t.strip()


def times_text(t: str) -> str | None:
    """'7:30AM - 6:30PM MON - FRI' style text for timeparse, or 'Anytime', or None."""
    if re.search(r"\bANY\s*TIME\b", t):
        return "Anytime"
    ts = re.findall(TIME, t)
    if len(ts) < 2:
        return None
    days = re.search(rf"{DAY}(\s*(-|TO|&|,)\s*{DAY})*", t)
    out = f"{ts[0]} - {ts[1]}" + (f" {days.group(0)}" if days else "")
    return out


def max_minutes(t: str) -> int | None:
    m = re.search(r"\b(\d{1,2})\s*(HR|HRS|HOUR|HOURS|H)\b", t)
    if m:
        return int(m.group(1)) * 60
    m = re.search(r"\b(\d{1,3})\s*(MIN|MINS|MINUTES)\b", t)
    return int(m.group(1)) if m else None


def colours(path) -> dict:
    """Shares of sign red (faded, shaded or magenta-tinted), construction orange, warning yellow and green, plus
    the crop's aspect ratio (street-name blades and direction signs are wide)."""
    im = Image.open(path).convert("RGB")
    im.thumbnail((128, 128))
    h, s, v = [np.asarray(c, dtype=int) for c in im.convert("HSV").split()]
    R, G, B = [np.asarray(c, dtype=int) for c in im.split()]
    return {"red": float(((R > 40) & (R - G > 25) & (R - B > 15)).mean()),
            "orange": float(((h >= 9) & (h <= 28) & (s > 150) & (v > 120)).mean()),
            "yellow": float(((h > 28) & (h <= 45) & (s > 120) & (v > 120)).mean()),
            "green": float(((h > 75) & (h < 120) & (s > 90) & (v > 60)).mean()),
            "aspect": im.width / max(1, im.height)}


NOT_PARKING = {"MAXIMUM", "SPEED", "KM", "ONE", "WAY", "DETOUR", "CONSTRUCTION", "SLOW", "LANE", "LANES", "YIELD",
               "SIGNAL", "EXIT", "EXITS", "CLOSED", "KEEP", "ENTRANCE", "PEDESTRIANS", "CROSSING", "AHEAD", "BEGINS",
               "ENDS", "EXPWY", "REDUCTIONS", "TURN", "TURNS", "GAP", "BUMP", "SCHOOL", "QUIET", "HOSPITAL", "STREET",
               "ST", "AVE", "RD", "DR", "STATION"}


def classify(text: str, value: str, col: dict) -> dict:
    """-> {code, conf, why, times, mx}. code None = clearly not a parking sign; 'TAB' = a times-only plate;
    'CHECK' = could be a parking sign, type not read (the reviewer picks it). Colour alone never sets a type:
    at these sizes a No Stopping octagon, a No Parking P and a turn-ban arrow can't be told apart reliably."""
    t = normalise(text)
    tt, mx = times_text(t), max_minutes(t)
    words = set(re.findall(r"[A-Z$]+", t))
    r = {"code": None, "conf": "low", "why": "", "times": tt, "mx": mx, "text": t}
    if "PERMIT" in words:
        return r | {"code": "PERMIT", "conf": "medium", "why": "text PERMIT"}
    if "$" in t or words & {"PAY", "PAID", "METER", "METERED"}:
        return r | {"code": "PAID", "conf": "medium", "why": "text $ / PAY"}
    for w, c in (("STOPPING", "NO_STOPPING"), ("STANDING", "NO_STANDING")):
        if w in words:
            return r | {"code": c, "conf": "medium", "why": f"text {w}"}
    if re.search(r"NO\s*PARKING", t):
        return r | {"code": "NO_PARKING", "conf": "medium", "why": "text NO PARKING"}
    for k, c in (("regulatory--no-stopping", "NO_STOPPING"), ("regulatory--no-standing", "NO_STANDING"),
                 ("regulatory--no-parking", "NO_PARKING")):
        if value.startswith(k):
            return r | {"code": c, "conf": "medium", "why": f"Mapillary class {value}"}
    if col["green"] >= CFG["green_min"] and mx:
        return r | {"code": "FREE_LIMIT", "conf": "low", "why": "green sign with a time limit"}
    if col["orange"] > 0.15:
        return r | {"why": "orange (construction)"}
    if col["yellow"] > 0.20:
        return r | {"why": "yellow (warning)"}
    if col["red"] > 0.40:
        return r | {"why": "solid red (no entry / stop)"}
    if col["aspect"] > 2.2:
        return r | {"why": "wide (street name / direction)"}
    if words & NOT_PARKING:
        return r | {"why": "text of another sign: " + ", ".join(sorted(words & NOT_PARKING))}
    if tt and col["red"] < CFG["red_min"]:
        return r | {"code": "TAB", "why": "times only"}
    hint = "red ring" if col["red"] >= CFG["red_min"] else "no red"
    return r | {"code": "CHECK", "why": f"type not read ({hint})"}


# ------------------------------------------------------------------ place
def ground_point(img, box):
    x0, y0, x1, y1 = box
    a = geom.depression(y1, img) - geom.depression(y0, img)
    if a <= 0:
        return None
    d = CFG["sign_height_m"] / (2 * math.tan(math.radians(a) / 2))
    if d > CFG["max_sign_m"]:
        return None
    lon, lat = img["computed_geometry"]["coordinates"]
    x, y = TO_M.transform(lon, lat)
    b = geom.bearing((x0 + x1) / 2, img, OCFG["pano_center_bearing_offset_deg"])
    return (*geom.offset(x, y, b, d), d)


def join_tabs(reads):
    """A times-only plate right above or below a sign in the same photo gives that sign its times."""
    by_img = defaultdict(list)
    for r in reads:
        by_img[r["image_id"]].append(r)
    for L in by_img.values():
        tabs = [r for r in L if r["code"] == "TAB"]
        for s in [r for r in L if r["code"] in CODES + ["CHECK"] and not r["times"]]:
            x0, y0, x1, y1 = s["box"]
            h = y1 - y0
            for t in tabs:
                tx0, ty0, tx1, ty1 = t["box"]
                if min(x1, tx1) - max(x0, tx0) > 0.3 * (x1 - x0) and (abs(ty0 - y1) < 1.5 * h or abs(y0 - ty1) < 1.5 * h):
                    s["times"] = t["times"]
                    s["why"] += " + times plate"
                    s["text"] += " / " + t["text"]
                    break
    return [r for r in reads if r["code"] in CODES + ["CHECK"]]


def extent(a: float, b: float, m: float) -> list:
    """Pre-filled stretch for the review: the whole piece, or sign_reach_m either side of the sign on long pieces."""
    if b - a <= CFG["long_piece_m"]:
        return ["", ""]
    return [round(max(a, m - CFG["sign_reach_m"])), round(min(b, m + CFG["sign_reach_m"]))]


def cluster(reads):
    """Same curb side, same type, within cluster_m -> one sign (largest crop first)."""
    out = []
    groups = defaultdict(list)
    for r in reads:
        groups[(r["cid"], r["side"], r["code"])].append(r)
    for (cid, side, code), L in groups.items():
        L.sort(key=lambda r: -r["px"])
        used = [False] * len(L)
        for i, r in enumerate(L):
            if used[i]:
                continue
            members = [r]
            used[i] = True
            for j in range(i + 1, len(L)):
                if not used[j] and math.hypot(L[j]["x"] - r["x"], L[j]["y"] - r["y"]) <= CFG["cluster_m"]:
                    used[j] = True
                    members.append(L[j])
            out.append(members)
    return out


def main():
    cand = json.loads((OUT / "candidates.json").read_text())
    imgs = cand["images"]
    crops = [c for c in cand["crops"] if (CROPS / f"{c['image_id']}_{c['k']}.png").exists()]
    texts = ocr([str(CROPS / f"{c['image_id']}_{c['k']}.png") for c in crops])
    cur, rules, edges = load_curbs()
    gap = gap_pieces(cur, rules)
    X = cross_streets(cur, edges)
    reads = []
    for c in crops:
        p = str(CROPS / f"{c['image_id']}_{c['k']}.png")
        col = colours(p)
        txt = " ".join(t[0] for t in texts[p] if t[1] >= 0.3)
        r = classify(txt, c["value"], col)
        img = imgs[c["image_id"]]
        W = 2048
        H = round(2048 * (img.get("height") or 1024) / (img.get("width") or 2048))
        reads.append(r | {"image_id": c["image_id"], "k": c["k"], "box": c["box"], "value": c["value"],
                          "red": round(col["red"], 3),
                          "px": round((c["box"][3] - c["box"][1]) * H), "img_wh": [W, H]})
    reads = join_tabs(reads)
    # place on curbs
    placed = []
    for name in CFG["areas"]:
        sel, e, nodes = area_subset(cur, edges, OCFG["areas"][name])
        curbs = Curbs.build(e, sel.to_crs(2952).assign(cid=sel.cid.values), nodes)
        gid = sel.index.values
        for r in reads:
            if r.get("piece") is not None:
                continue
            gp = ground_point(imgs[r["image_id"]], r["box"])
            if gp is None:
                continue
            s = curbs.snap(gp[0], gp[1], CFG["snap_m"])
            if s is None:
                continue
            k = int(gid[s[4]])
            r.update(piece=k, x=gp[0], y=gp[1], dist=round(gp[2], 1), m=round(s[2], 1), cid=int(cur.cid.iat[k]), side=cur.side.iat[k],
                     gap=bool(gap[k]))
            placed.append(r)
    signs = []
    for n, members in enumerate(cluster([r for r in placed if r["gap"]])):
        best = members[0]
        k = best["piece"]
        times = next((m["times"] for m in members if m["times"]), None)
        mx = next((m["mx"] for m in members if m["mx"]), None)
        ok = parse(times)[1] if times and times != "Anytime" else True
        lon, lat = TO_M.transform(best["x"], best["y"], direction="INVERSE")
        g = cur.geometry.iat[k]
        signs.append({
            "id": f"{best['cid']}{best['side']}-{best['image_id']}-{best['k']}", "code": best["code"],
            "conf": max((m["conf"] for m in members), key=["low", "medium", "high"].index),
            "why": best["why"], "text": best["text"], "times": times or "Anytime", "times_read": bool(times),
            "times_ok": ok, "max_hours": round(mx / 60, 2) if mx else None,
            "piece": int(k), "cid": best["cid"], "side": best["side"], "street": cur.street.iat[k], "m": best["m"],
            "extent": extent(float(cur.a.iat[k]), float(cur.b.iat[k]), best["m"]),
            "cross": list(X.get(best["cid"], ("", ""))), "a": float(cur.a.iat[k]), "b": float(cur.b.iat[k]),
            "rules_now": [rules[int(i)]["c"] for i in cur.r.iat[k].split(",")] if cur.r.iat[k] else ["FREE (3 h default)"],
            "sign_pt": [round(lon, 6), round(lat, 6)], "coords": [[round(x, 6), round(y, 6)] for x, y in g.coords],
            "sightings": [{"image_id": m["image_id"], "k": m["k"], "box": m["box"], "px": m["px"], "dist": m["dist"],
                           "code": m["code"], "text": m["text"],
                           "when": imgs[m["image_id"]]["captured_at"], "creator": imgs[m["image_id"]]["creator"]}
                          for m in members],
        })
    signs.sort(key=lambda s: (s["street"], s["cid"], s["side"]))
    (OUT / "signs.json").write_text(json.dumps({"signs": signs}))
    from collections import Counter
    print(f"{len(crops)} crops -> {len(reads)} parking-sign readings -> {len(placed)} placed on curbs "
          f"({sum(r['gap'] for r in placed)} on no-rule curbs) -> {len(signs)} signs "
          f"{dict(Counter(s['code'] for s in signs))}; on {len({(s['cid'], s['side']) for s in signs})} curb sides")


if __name__ == "__main__":
    main()
