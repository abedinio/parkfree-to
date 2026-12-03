// ParkFreeTO off-street engine (browser). Mirrors pipeline/offstreet/engine.py; tests compare the two.
// A facility has fee ('free' | 'paid' | 'unknown'), hrs (opening hours, curb-rule shaped {w: when} or null),
// mx (max stay in minutes or null) and r, a rate card:
//   {u: 30, c: 150, p: [{d: 31, hol: false, all: false, c: 100, e: [entry, ...]}]}
// entries: {k:'max', s, e, c, en?} cap for slots in [s, e) (en: only if you arrived before en)
//          {k:'flat', s, e, c}  flat price if you arrive in [s, e)
//          {k:'free', s, e}     no charge   {k:'closed', s, e} no parking   {k:'roll', h, c} cap per h hours
// Windows are minutes after midnight of the period's day; e <= s runs past midnight.
import { active, holidayName, addMin } from './engine.js?v=__BUILD__';

const STEP = 15;
const dayStart = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
const minsFrom = (day, x) => (x - day) / 60000;
const isHol = (day) => !!holidayName(day);

function periods(r, day) {
  const ps = r.p || [];
  const always = ps.filter((p) => p.all), rest = ps.filter((p) => !p.all);
  if (isHol(day) && rest.some((p) => p.hol)) return rest.filter((p) => p.hol).concat(always);
  const wd = (day.getDay() + 6) % 7;
  return rest.filter((p) => ((p.d || 0) >> wd) & 1).concat(always);
}
function covers(en, day, x) {
  if (en.s === undefined) return true;
  const m = minsFrom(day, x); const end = en.e > en.s ? en.e : en.e + 1440;
  return m >= en.s && m < end;
}
function arrivedIn(en, day, t0) {
  if (en.en === undefined) return true;
  if (!t0) return false;
  const m0 = minsFrom(day, t0); return m0 >= en.s && m0 < en.en;
}
export function entriesAt(r, x, t0 = null) {
  const out = [];
  if (!r) return out;
  for (const back of [0, 1]) {
    const day = dayStart(x); day.setDate(day.getDate() - back);
    for (const p of periods(r, day)) {
      const pi = r.p.indexOf(p);
      (p.e || []).forEach((en, ei) => {
        if (en.k === 'roll') { if (back === 0) out.push({ pi, ei, en, p, day }); return; }
        if (covers(en, day, x) && arrivedIn(en, day, t0)) {
          if (back === 1 && en.e > en.s) return; // a same-day window from yesterday can't reach today
          out.push({ pi, ei, en, p, day });
        }
      });
    }
  }
  return out;
}

export function isOpen(f, x) {
  if (f.hrs && !active(f.hrs, x, !!holidayName(x))) return false;
  return !entriesAt(f.r, x).some((o) => o.en.k === 'closed');
}
export function isFreeAt(f, x) {
  if (f.fee === 'free') return true;
  return entriesAt(f.r, x).some((o) => o.en.k === 'free');
}
export function openUntil(f, t, horizon = 7 * 1440) {
  let x = new Date(t); x.setSeconds(0, 0); x = addMin(x, STEP - (x.getMinutes() % STEP));
  while ((x - t) / 60000 < horizon) { if (!isOpen(f, x)) return x; x = addMin(x, STEP); }
  return null;
}
export function nextOpen(f, t, horizon = 7 * 1440) {
  let x = new Date(t); x.setSeconds(0, 0); x = addMin(x, STEP - (x.getMinutes() % STEP));
  while ((x - t) / 60000 < horizon) { if (isOpen(f, x)) return x; x = addMin(x, STEP); }
  return null;
}
export function maxStay(f, t) {
  if (!isOpen(f, t)) return 0;
  const u = openUntil(f, t);
  const m = u ? (u - t) / 60000 : Infinity;
  return f.mx ? Math.min(m, f.mx) : m;
}

// Open for the whole stay (checked every 15 minutes) and within the max stay
export function canStay(f, t, stay) {
  if (f.mx && stay > f.mx) return false;
  if (!f.hrs && !f.r) return true;
  let m = 0;
  while (m < stay) {
    if (!isOpen(f, addMin(t, m))) return false;
    m += m ? STEP : (STEP - (t.getMinutes() % STEP) || STEP);
  }
  return true;
}

// Price in cents to park `stay` minutes from arrival t: {cents, known, ok}
export function cost(f, t, stay) {
  if (!canStay(f, t, stay)) return { cents: null, known: false, ok: false };
  if (f.fee === 'free') return { cents: 0, known: true, ok: true };
  const r = f.r;
  if (!r) return { cents: null, known: false, ok: true };
  for (const o of entriesAt(r, t)) if (o.en.k === 'flat') return { cents: o.en.c, known: true, ok: true };
  const unit = r.u || 30;
  const groups = new Map();
  let total = 0, known = true;
  const n = Math.ceil(stay / unit);
  for (let i = 0; i < n; i++) {
    const x = addMin(t, i * unit);
    const ents = entriesAt(r, x, t);
    if (ents.some((o) => o.en.k === 'free')) continue;
    const per = ents.length ? ents.map((o) => o.p) : periods(r, dayStart(x));
    const pc = per.find((p) => p.c !== undefined && p.c !== null);
    const c = pc ? pc.c : r.c;
    if (c === null || c === undefined) { known = false; continue; }
    let key = null, cap = 0;
    for (const o of ents) {
      if (o.en.k === 'max') { key = `${o.pi}/${o.ei}/${o.day.getTime()}`; cap = o.en.c; break; }
      if (o.en.k === 'roll') { key = `${o.pi}/${o.ei}/r${Math.floor((i * unit) / (o.en.h * 60))}`; cap = o.en.c; break; }
    }
    if (key === null) total += c;
    else { const g = groups.get(key) || [0, cap]; g[0] += c; groups.set(key, g); }
  }
  for (const [s, cap] of groups.values()) total += Math.min(s, cap);
  if (!known && total === 0) return { cents: null, known: false, ok: true };
  return { cents: total, known, ok: true };
}

// Map class for a facility at time t: lfree, lpaid, lpaidq (price unknown), lcust, lclosed, lunk
export function lotClass(f, t) {
  if (!isOpen(f, t)) return 'lclosed';
  if (f.acc === 'unknown' && f.fee !== 'free' && f.fee !== 'paid') return 'lunk';
  if (isFreeAt(f, t)) return f.acc === 'customers' ? 'lcust' : 'lfree';
  if (f.fee === 'paid' || f.r) return f.r && (f.r.c != null || (f.r.p || []).length) ? 'lpaid' : 'lpaidq';
  return f.acc === 'customers' ? 'lcust' : 'lpaidq';
}

export const TYPE_LABEL = {
  municipal: 'Green P (municipal)', underground: 'Underground garage', multistorey: 'Multi-storey garage',
  surface: 'Surface lot', plaza: 'Plaza lot (customers)', retail: 'Supermarket / retail lot (customers)',
  private: 'Private paid lot', other: 'Other lot (customers / visitors)',
};
export const FORM_LABEL = { underground: 'underground', multistorey: 'multi-storey', surface: 'surface' };
export const money = (c) => (c === 0 ? 'free' : `$${(c / 100).toFixed(2)}`);
