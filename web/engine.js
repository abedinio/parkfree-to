// ParkFreeTO rule engine (browser). Mirrors pipeline/engine.py.
// A curb piece carries rule ids; each rule has a code, a date-aware "when", and limits.
// state(rules, date, opts) applies the priority order from SPEC section 2.

export const DEFAULT_MAX = 180;
const PRI = { TEMP: 1, NO_STOPPING: 2, NO_STANDING: 3, NO_PARKING: 4, RESERVED: 4, UNUSABLE: 4,
  UNKNOWN: 5, NOT_CITY: 5, PAID: 6, PERMIT: 7, PERMIT_POSSIBLE: 7, FREE_LIMIT: 8 };

// ---------- Ontario public holidays (as used by Toronto by-laws, incl. Civic Holiday)
const holCache = new Map();
function nthWeekday(y, m, wd, n) { // m 0-based, wd 0=Sun
  const d = new Date(y, m, 1); const off = (wd - d.getDay() + 7) % 7;
  return new Date(y, m, 1 + off + 7 * (n - 1));
}
function easter(y) {
  const a = y % 19, b = Math.floor(y / 100), c = y % 100, d = Math.floor(b / 4), e = b % 4,
    f = Math.floor((b + 8) / 25), g = Math.floor((b - f + 1) / 3), h = (19 * a + b - d - g + 15) % 30,
    i = Math.floor(c / 4), k = c % 4, l = (32 + 2 * e + 2 * i - h - k) % 7, m = Math.floor((a + 11 * h + 22 * l) / 451),
    month = Math.floor((h + l - 7 * m + 114) / 31), day = ((h + l - 7 * m + 114) % 31) + 1;
  return new Date(y, month - 1, day);
}
const key = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
export function holidays(y) {
  if (holCache.has(y)) return holCache.get(y);
  const obs = (d) => { // weekend holidays observed on the next weekday
    const w = d.getDay(); if (w === 6) return new Date(d.getFullYear(), d.getMonth(), d.getDate() + 2);
    if (w === 0) return new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1); return d; };
  const e = easter(y);
  const vic = new Date(y, 4, 24); while (vic.getDay() !== 1) vic.setDate(vic.getDate() - 1);
  const list = [
    ['New Year\'s Day', obs(new Date(y, 0, 1))], ['Family Day', nthWeekday(y, 1, 1, 3)],
    ['Good Friday', new Date(y, e.getMonth(), e.getDate() - 2)], ['Victoria Day', vic],
    ['Canada Day', obs(new Date(y, 6, 1))], ['Civic Holiday', nthWeekday(y, 7, 1, 1)],
    ['Labour Day', nthWeekday(y, 8, 1, 1)], ['Thanksgiving', nthWeekday(y, 9, 1, 2)],
    ['Christmas Day', new Date(y, 11, 25)], ['Boxing Day', new Date(y, 11, 26)],
  ];
  // Christmas/Boxing Day observed
  const xmas = new Date(y, 11, 25).getDay();
  if (xmas === 6) { list[8][1] = new Date(y, 11, 27); list[9][1] = new Date(y, 11, 28); }
  if (xmas === 0) { list[8][1] = new Date(y, 11, 26); list[9][1] = new Date(y, 11, 27); }
  if (xmas === 5) { list[9][1] = new Date(y, 11, 28); }
  const m = new Map(list.map(([n, d]) => [key(d), n]));
  holCache.set(y, m); return m;
}
export const holidayName = (d) => holidays(d.getFullYear()).get(key(d)) || null;

// ---------- when-object evaluation
const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export function active(rule, t, isHol) {
  const w = rule.w || {};
  const ds = iso(t);
  if (rule.eff && ds < rule.eff) return false;
  if (rule.exp && ds > rule.exp) return false;
  if (w.dr && (ds < w.dr[0] || ds > w.dr[1])) return false;
  if (w.md) {
    const x = (t.getMonth() + 1) * 100 + t.getDate(); const [a, b] = w.md;
    if (a <= b ? (x < a || x > b) : (x < a && x > b)) return false;
  }
  if (w.m && !((w.m >> t.getMonth()) & 1)) return false;
  if (w.dom && (t.getDate() < w.dom[0] || t.getDate() > w.dom[1])) return false;
  let wd = (t.getDay() + 6) % 7; // Mon=0
  if (isHol) { if (w.xh) return false; if (w.hs) wd = 6; }
  const mins = t.getHours() * 60 + t.getMinutes();
  for (const [days, st, en] of w.w || [[127, 0, 1440]]) if (((days >> wd) & 1) && mins >= st && mins < en) return true;
  return false;
}

// ---------- state of one curb piece at time t
// opts: {permitArea, accessible, closed}
export function state(rules, t, opts = {}) {
  const isHol = !!holidayName(t);
  const act = rules.filter((r) => active(r, t, isHol));
  if (opts.closed) return { code: 'TEMP', label: 'No parking (temporary closure)', rules: act };
  let best = null;
  for (const r of act) {
    let code = r.c;
    if ((code === 'PERMIT' || code === 'PERMIT_POSSIBLE') && opts.permitArea && r.area === opts.permitArea) continue; // holder: exempt
    if (code === 'PAID' && opts.accessible) continue; // accessible permit: free at machines/mobile-only zones
    const p = PRI[code] ?? 9;
    if (!best || p < best.p) best = { p, r, code };
  }
  // a by-law exemption from the general time limit (GTHA, e.g. Mississauga Schedule 1) replaces that limit while active
  const exempt = act.filter((r) => r.c === 'FREE_LIMIT' && r.mx && r.k === 'limit_exemption');
  const limit = (exempt.length ? exempt : act.filter((r) => r.c === 'FREE_LIMIT' && r.mx))
    .reduce((m, r) => Math.min(m, r.mx), Infinity);
  const holder = opts.permitArea && act.some((r) => (r.c === 'PERMIT' || r.c === 'PERMIT_POSSIBLE') && r.area === opts.permitArea);
  if (!best || best.code === 'FREE_LIMIT') {
    let mx = Number.isFinite(limit) ? limit : DEFAULT_MAX;
    if (holder) mx = Infinity; // permit holders may exceed the time limit on their licensed street (ref R12)
    return { code: 'FREE', max: mx, rules: act, holder };
  }
  if (best.code === 'PAID') {
    const mx = Math.min(best.r.mx || DEFAULT_MAX, limit);
    return { code: 'PAID', max: mx, fee: best.r.fee, rules: act };
  }
  return { code: best.code, rule: best.r, rules: act };
}

const STEP = 15;
export function addMin(t, m) { return new Date(t.getTime() + m * 60000); }

// "If I park here at t, when do I have to move?" Walk forward 15-min steps while still FREE.
export function freeUntil(rules, t, opts = {}, horizonMin = 7 * 24 * 60) {
  const s0 = state(rules, t, opts);
  if (s0.code !== 'FREE' && s0.code !== 'PAID') return { until: null, stay: 0, s0 };
  const sameKind = (s) => s.code === s0.code;
  let u = new Date(t);
  u.setSeconds(0, 0);
  const first = addMin(u, STEP - (u.getMinutes() % STEP));
  let x = first;
  let lim = horizonMin;
  while ((x - t) / 60000 < lim) {
    const s = state(rules, x, opts);
    if (!sameKind(s)) break;
    x = addMin(x, STEP);
  }
  const changeMin = Math.round((x - t) / 60000);
  const stay = Math.min(changeMin, s0.max ?? DEFAULT_MAX);
  return { until: changeMin >= horizonMin ? null : x, stay, s0 };
}

// classes used for map styling
export function styleClass(s, minStay, stay) {
  switch (s.code) {
    case 'FREE': return stay < Math.max(minStay, 1) ? 'short' : (stay < 120 ? 'free_short' : 'free');
    case 'PAID': return 'paid';
    case 'PERMIT': case 'PERMIT_POSSIBLE': return 'permit';
    case 'NO_STOPPING': case 'NO_STANDING': return 'nostop';
    case 'NO_PARKING': case 'RESERVED': case 'TEMP': return 'nopark';
    case 'UNUSABLE': return 'unusable';
    case 'NOT_CITY': return 'notcity';
    default: return 'unknown';
  }
}

export const LABEL = {
  FREE: 'Free', PAID: 'Paid', PERMIT: 'Permit only', PERMIT_POSSIBLE: 'Permit possible',
  NO_STOPPING: 'No stopping', NO_STANDING: 'No standing', NO_PARKING: 'No parking', RESERVED: 'Reserved',
  UNUSABLE: 'No parking (hydrant / intersection)', UNKNOWN: 'Unknown: check signs', NOT_CITY: 'Not in City by-laws: check signs', TEMP: 'No parking (temporary)',
};

export const fmtTime = (d) => d.toLocaleTimeString('en-CA', { hour: 'numeric', minute: '2-digit' });
export function fmtDur(m) {
  if (!Number.isFinite(m)) return 'no limit';
  const h = Math.floor(m / 60), mm = m % 60;
  return h ? (mm ? `${h} h ${mm} min` : `${h} h`) : `${mm} min`;
}
