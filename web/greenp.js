// Green P car parks: cost estimate. Mirrors pipeline/greenp.py (estimate, free_at); tests/test_greenp.py
// checks they agree. The rules are documented in that module's docstring. Results are estimates only.
import { holidayName } from './engine.js?v=__BUILD__';

const isHol = (d) => !!holidayName(d);
const dayStart = (t) => new Date(t.getFullYear(), t.getMonth(), t.getDate());
const prevDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate() - 1);
const wd = (d) => (d.getDay() + 6) % 7;            // Mon = 0, as in the day masks
const at = (d, min) => new Date(d.getFullYear(), d.getMonth(), d.getDate(), 0, min);
const r2 = (x) => Math.round(x * 100) / 100;

export function periodsFor(cp, day) {
  const ps = cp.periods || [];
  if (isHol(day) && ps.some((p) => p.hol)) return ps.filter((p) => p.hol);
  return ps.filter((p) => (p.days >> wd(day)) & 1);
}

function items(cp, day) {
  const out = [];
  for (const p of periodsFor(cp, day)) {
    for (const i of p.items) {
      if (i.days != null && !((i.days >> wd(day)) & 1) && !(i.hol && isHol(day))) continue;
      out.push(i);
    }
  }
  return out;
}

function span(i, day) {
  if (i.start_min == null || i.end_min == null) return null;
  const s = at(day, i.start_min);
  let e = at(day, i.end_min);
  if (e <= s) e = at(day, i.end_min + 1440);
  return [s, e];
}

// items of `kinds` with their windows, for windows starting today or yesterday (overnight)
function windows(cp, t, kinds) {
  const out = [];
  let day = dayStart(t);
  for (const back of [0, 1]) {
    if (back) day = prevDay(day);
    for (const i of items(cp, day)) {
      if (!kinds.includes(i.kind)) continue;
      const w = span(i, day);
      if (w && (back === 0 || dayStart(w[1]) > day)) out.push([i, w]);
    }
  }
  return out;
}

/** Estimated cost in dollars for `stayMin` minutes from t, or null ("see rates"). */
export function estimate(cp, t, stayMin) {
  if (cp.changing_rates || stayMin <= 0) return null;
  const end = new Date(t.getTime() + stayMin * 60000);
  const today = periodsFor(cp, dayStart(t));
  if (!today.length && !periodsFor(cp, prevDay(dayStart(t))).length) return null;
  if (today.some((p) => p.partial)) return null;
  for (const [, [s, e]] of windows(cp, t, ['free'])) if (s <= t && end <= e) return 0;
  const half = cp.half_hour;
  if (half) {
    let cost = Math.ceil(stayMin / 30) * half;
    const caps = []; let partial = false;
    for (const [i, [s, e]] of windows(cp, t, ['day_max', 'night_max'])) {
      if (i.no_max || i.amount == null) continue;
      if (s <= t && end <= e) caps.push(i.amount);
      else if (s < end && t < e) partial = true;
    }
    if (caps.length) return r2(Math.min(cost, Math.min(...caps)));
    if (partial) return null;
    const m24 = items(cp, dayStart(t)).filter((i) => i.kind === 'max_24h' && i.amount != null).map((i) => i.amount);
    if (m24.length) cost = Math.min(cost, Math.min(...m24) * Math.ceil(stayMin / 1440));
    return r2(cost);
  }
  for (const [i, [s, e]] of windows(cp, t, ['flat'])) if (s <= t && t < e && i.amount != null) return r2(i.amount);
  return null;
}

/** Explicitly free at t (a parsed `free` item covers t). A $0.00 half-hour rate is not free. */
export function freeAt(cp, t) {
  return windows(cp, t, ['free']).some(([, [s, e]]) => s <= t && t < e);
}
