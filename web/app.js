import { state, freeUntil, styleClass, LABEL, fmtTime, fmtDur, holidayName, addMin } from './engine.js';

const $ = (id) => document.getElementById(id);
const TZ_NOW = () => new Date();
const CLASSES = ['free', 'free_short', 'short', 'paid', 'permit', 'nopark', 'nostop', 'unusable', 'unknown'];
const SIDE_WORD = { north: 'north side', south: 'south side', east: 'east side', west: 'west side' };

let META = { tile_zoom: 14, min_zoom: 13 };
const tiles = new Map();          // "x/y" -> {feats: [...]}
const pending = new Set();
const byId = new Map();           // feature id -> feature record
const live = { closures: [], events: [], cuts: [] };
const S = {
  date: null, // Date at 00:00 of chosen day
  bin: 0,
  freeOnly: false, minStay: 0, showPaid: true, permitArea: '', accessible: false, showLive: true,
};

// ------------------------------------------------------------------ time controls
function currentTime() { return addMin(S.date, S.bin * 15); }
function setNow() {
  const n = TZ_NOW();
  S.date = new Date(n.getFullYear(), n.getMonth(), n.getDate());
  S.bin = Math.floor((n.getHours() * 60 + n.getMinutes()) / 15);
  syncControls();
}
function syncControls() {
  const d = S.date;
  $('date').value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  $('time').value = S.bin;
  const t = currentTime();
  const hol = holidayName(t);
  const label = `${t.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(t)}`;
  $('timeLabel').textContent = label;
  $('time').setAttribute('aria-valuetext', `${t.toLocaleDateString('en-CA', { weekday: 'long', month: 'long', day: 'numeric' })}, ${fmtTime(t)}${hol ? ', ' + hol : ''}`);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  document.querySelectorAll('.days button').forEach((b) => {
    const target = dayTarget(b.dataset.d);
    b.setAttribute('aria-checked', String(target.getTime() === S.date.getTime()));
  });
  showBanner();
}
function dayTarget(code) {
  const today = new Date(); today.setHours(0, 0, 0, 0);
  if (code === 'today') return today;
  const wd = Number(code); // 0=Mon
  const cur = (today.getDay() + 6) % 7;
  const delta = (wd - cur + 7) % 7;
  return new Date(today.getFullYear(), today.getMonth(), today.getDate() + delta);
}
function buildDays() {
  const box = document.querySelector('.days');
  const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const mk = (code, text) => {
    const b = document.createElement('button'); b.type = 'button'; b.dataset.d = code; b.textContent = text;
    b.setAttribute('role', 'radio');
    b.onclick = () => { S.date = dayTarget(code); syncControls(); refresh(); };
    box.appendChild(b);
  };
  mk('today', 'Today');
  names.forEach((n, i) => mk(String(i), n));
}

// ------------------------------------------------------------------ map
const params = new URLSearchParams(location.hash.slice(1));
const start = {
  center: [Number(params.get('lon')) || -79.4205, Number(params.get('lat')) || 43.6497],
  zoom: Number(params.get('z')) || 15.5,
};
// Standalone mode (e.g. hosted where external tiles/fonts are blocked): plain background,
// street labels drawn as HTML from our own data, no glyph-based symbol layers.
const STANDALONE = document.documentElement.dataset.mode === 'standalone';
const LOCAL_STYLE = { version: 8, sources: {}, layers: [{ id: 'bg', type: 'background',
  paint: { 'background-color': matchMedia('(prefers-color-scheme: dark)').matches ? '#1d2024' : '#f3f1ec' } }] };
const map = new maplibregl.Map({
  container: 'map', style: STANDALONE ? LOCAL_STYLE : 'https://tiles.openfreemap.org/styles/positron', center: start.center, zoom: start.zoom,
  maxBounds: [[-79.9, 43.45], [-78.95, 43.95]], attributionControl: { compact: true },
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');

const COLORS = {
  free: '#1b7a3a', free_short: '#7cc47f', short: '#b9dcb9', paid: '#2166ac', permit: '#7b3294',
  nopark: '#e66101', nostop: '#c2185b', unusable: '#8a8a8a', unknown: '#b5b5b5',
};
const DASH = { permit: [3, 1.5], nopark: [1.5, 1], nostop: [0.3, 1.2], unknown: [2, 2] };
const WIDTH = { unusable: 0.6, unknown: 0.6, short: 0.7 };

map.on('load', async () => {
  map.addSource('curbs', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, promoteId: 'id' });
  for (const c of CLASSES) {
    const paint = {
      'line-color': COLORS[c],
      'line-width': ['interpolate', ['linear'], ['zoom'], 13, 1.6 * (WIDTH[c] || 1), 16, 4 * (WIDTH[c] || 1), 19, 9 * (WIDTH[c] || 1)],
      'line-offset': ['interpolate', ['linear'], ['zoom'],
        13, ['case', ['==', ['get', 's'], 'R'], 1.5, -1.5], 16, ['case', ['==', ['get', 's'], 'R'], 5, -5],
        19, ['case', ['==', ['get', 's'], 'R'], 14, -14]],
      'line-opacity': ['case', ['boolean', ['feature-state', 'sel'], false], 1, 0.92],
    };
    if (DASH[c]) paint['line-dasharray'] = DASH[c];
    map.addLayer({ id: `curb-${c}`, type: 'line', source: 'curbs', filter: ['==', ['get', 'k'], c], minzoom: META.min_zoom, paint,
      layout: { 'line-cap': c === 'nostop' ? 'round' : 'butt' } });
    map.on('mouseenter', `curb-${c}`, () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', `curb-${c}`, () => { map.getCanvas().style.cursor = ''; });
  }
  map.addLayer({ id: 'curb-sel', type: 'line', source: 'curbs', minzoom: META.min_zoom,
    filter: ['==', ['get', 'id'], -1],
    paint: { 'line-color': '#f5a623', 'line-width': 10, 'line-opacity': 0.45,
      'line-offset': ['interpolate', ['linear'], ['zoom'], 13, ['case', ['==', ['get', 's'], 'R'], 1.5, -1.5], 16, ['case', ['==', ['get', 's'], 'R'], 5, -5], 19, ['case', ['==', ['get', 's'], 'R'], 14, -14]] } }, 'curb-free');
  map.addSource('paidlabels', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  if (!STANDALONE) map.addLayer({ id: 'paid-label', type: 'symbol', source: 'curbs', minzoom: 17.5, filter: ['==', ['get', 'k'], 'paid'],
    layout: { 'symbol-placement': 'line', 'text-field': '$', 'text-size': 12, 'symbol-spacing': 80 },
    paint: { 'text-color': '#2166ac', 'text-halo-color': '#fff', 'text-halo-width': 2 } });
  map.addSource('live', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({ id: 'live-pt', type: 'circle', source: 'live', filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-radius': 6, 'circle-color': ['match', ['get', 'kind'], 'event', '#f5a623', 'cut', '#795548', '#d32f2f'],
      'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
  map.addLayer({ id: 'live-line', type: 'line', source: 'live', filter: ['!=', ['geometry-type'], 'Point'],
    paint: { 'line-color': '#d32f2f', 'line-width': 3, 'line-dasharray': [1, 1], 'line-opacity': 0.7 } });
  const livePopup = (e) => {
    const p = e.features[0].properties;
    new maplibregl.Popup({ maxWidth: '280px' }).setLngLat(e.lngLat)
      .setHTML(`<b>${esc(p.title || '')}</b><br><small>${esc(p.desc || '')}</small>`).addTo(map);
  };
  map.on('click', (e) => {
    // generous hit box so thin curb lines are easy to tap
    const r = 10, { x, y } = e.point;
    const hits = map.queryRenderedFeatures([[x - r, y - r], [x + r, y + r]], { layers: CLASSES.map((c) => `curb-${c}`) });
    if (!hits.length) return;
    let best = hits[0], bd = Infinity;
    for (const h of hits) {
      const f = byId.get(h.properties.id); if (!f) continue;
      for (const c of f.coords) { const p = map.project(c); const d = Math.hypot(p.x - x, p.y - y); if (d < bd) { bd = d; best = h; } }
    }
    openSheet(best.properties.id);
  });
  map.on('click', 'live-pt', livePopup);
  map.on('click', 'live-line', livePopup);
  try { META = await (await fetch('data/meta.json')).json(); } catch { /* offline */ }
  if (new URLSearchParams(location.search).get('debug') === '1') {
    // QA layer: sign-based tickets where the model says FREE (candidates for sign/by-law mismatches)
    const qa = await fetch('data/qa_conflicts.json').then((r) => r.json()).catch(() => []);
    map.addSource('qa', { type: 'geojson', data: { type: 'FeatureCollection', features: qa.map((c) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: c.pt }, properties: { title: `Ticket code ${c.code} at ${c.addr}`, desc: c.when } })) } });
    map.addLayer({ id: 'qa', type: 'circle', source: 'qa', paint: { 'circle-radius': 5, 'circle-color': '#000', 'circle-stroke-color': '#ff0', 'circle-stroke-width': 2 } });
    map.on('click', 'qa', livePopup);
  }
  fillAbout();
  loadLive();
  loadVisible();
});
map.on('moveend', () => { loadVisible(); writeHash(); if (STANDALONE) drawLabels(); });

// HTML street-name labels (standalone mode only): one per street per ~250 m, longest piece wins
let labelMarkers = [];
function drawLabels() {
  labelMarkers.forEach((m) => m.remove()); labelMarkers = [];
  if (map.getZoom() < 15) return;
  const b = map.getBounds(); const cell = map.getZoom() >= 17 ? 0.0012 : 0.0025;
  const best = new Map();
  for (const { feats } of tiles.values()) for (const f of feats) {
    const [lon, lat] = f.mid; if (!b.contains([lon, lat])) continue;
    const k = `${f.street}|${Math.round(lon / cell)}|${Math.round(lat / cell)}`;
    const len = f.b - f.a; const cur = best.get(k);
    if (!cur || len > cur.len) best.set(k, { f, len });
  }
  const placed = [];
  const cands = [...best.values()].sort((x, y) => y.len - x.len);
  for (const { f } of cands) {
    if (placed.length >= 160) break;
    const pm = map.project(f.mid);
    if (placed.some((q) => { const d = Math.hypot(q.p.x - pm.x, q.p.y - pm.y); return d < 45 || (q.s === f.street && d < 260); })) continue;
    placed.push({ p: pm, s: f.street });
    const c = f.coords; const p0 = map.project(c[0]), p1 = map.project(c[c.length - 1]);
    let ang = Math.atan2(p1.y - p0.y, p1.x - p0.x) * 180 / Math.PI; if (ang > 90) ang -= 180; if (ang < -90) ang += 180;
    const el = document.createElement('div'); el.className = 'slabel'; el.textContent = f.street;
    el.style.transform = `rotate(${ang}deg)`;
    const inner = document.createElement('div'); inner.appendChild(el);
    labelMarkers.push(new maplibregl.Marker({ element: inner }).setLngLat(f.mid).addTo(map));
  }
}

function tileXY(lon, lat, z) {
  const n = 2 ** z;
  return [Math.floor((lon + 180) / 360 * n),
    Math.floor((1 - Math.log(Math.tan(lat * Math.PI / 180) + 1 / Math.cos(lat * Math.PI / 180)) / Math.PI) / 2 * n)];
}
async function loadVisible() {
  const z = META.tile_zoom || 14;
  const zoomOk = map.getZoom() >= (META.min_zoom || 13);
  $('zoomHint').hidden = zoomOk;
  if (!zoomOk) return;
  const b = map.getBounds();
  const [x0, y0] = tileXY(b.getWest(), b.getNorth(), z);
  const [x1, y1] = tileXY(b.getEast(), b.getSouth(), z);
  const jobs = [];
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
    const k = `${x}/${y}`;
    if (tiles.has(k) || pending.has(k)) continue;
    pending.add(k);
    jobs.push(fetch(`data/tiles/${z}/${k}.json`).then((r) => (r.ok ? r.json() : null)).then((d) => {
      pending.delete(k);
      const feats = [];
      if (d) {
        const rules = {};
        for (const [id, r] of Object.entries(d.r)) { r.id = Number(id); rules[id] = r; }
        for (const f of d.f) {
          const [id, cid, side, compass, street, rids, flat, a, bb, fromX, toX] = f;
          const coords = [];
          for (let i = 0; i < flat.length; i += 2) coords.push([flat[i], flat[i + 1]]);
          const rec = { id, cid, side, compass, street, rules: rids ? rids.split(',').map((x) => rules[x]).filter(Boolean) : [],
            coords, a, b: bb, fromX, toX, mid: coords[Math.floor(coords.length / 2)] };
          feats.push(rec); byId.set(id, rec);
        }
      }
      tiles.set(k, { feats });
    }).catch(() => pending.delete(k)));
  }
  if (jobs.length) { await Promise.all(jobs); markClosures(); refresh(); if (STANDALONE) drawLabels(); }
}

// ------------------------------------------------------------------ styling
function opts() { return { permitArea: S.permitArea, accessible: S.accessible }; }
let refreshQueued = false;
function refresh() {
  if (refreshQueued) return; refreshQueued = true;
  requestAnimationFrame(() => { refreshQueued = false; doRefresh(); });
}
function classify(f, t) {
  const o = { ...opts(), closed: S.showLive && f.closed && isToday(t) };
  const s = state(f.rules, t, o);
  let stay = 0;
  if (s.code === 'FREE') {
    const horizon = Math.max(S.minStay, 120) + 15;
    stay = freeUntil(f.rules, t, o, horizon).stay;
  }
  return { s, k: styleClass(s, S.minStay, stay), stay };
}
function doRefresh() {
  const t = currentTime();
  const features = [];
  for (const { feats } of tiles.values()) {
    for (const f of feats) {
      const { k } = classify(f, t);
      if (S.freeOnly && !(k === 'free' || k === 'free_short')) continue;
      if (!S.showPaid && k === 'paid' && !S.freeOnly) continue;
      features.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: f.coords }, properties: { id: f.id, s: f.side, k } });
    }
  }
  const src = map.getSource('curbs');
  if (src) src.setData({ type: 'FeatureCollection', features });
  if (!$('sheet').hidden && openId != null) openSheet(openId, true);
  if (!$('listview').hidden) renderList();
}

// ------------------------------------------------------------------ curb sheet
let openId = null;
function sideText(f) { return SIDE_WORD[f.compass] || ''; }
function betweenText(f) {
  const a = f.fromX && f.fromX !== 'end' ? f.fromX : 'dead end';
  const b = f.toX && f.toX !== 'end' ? f.toX : 'dead end';
  return `${a} → ${b}`;
}
function describe(s, fu, t) {
  if (s.code === 'FREE') {
    const lim = Number.isFinite(s.max) ? `max stay ${fmtDur(s.max)}` : 'no time limit for your permit';
    const until = fu.until ? `free until ${fu.until.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(fu.until)}` : 'free all week';
    let then = '';
    if (fu.until) { const n = state(byId.get(openId)?.rules || [], fu.until, opts()); then = `, then ${LABEL[n.code] || n.code}`; }
    return { cls: 'free', head: `FREE: you can stay ${fmtDur(fu.stay)}`, sub: `${until}${then}. ${lim}${s.holder ? ' (permit holder)' : ''}.` };
  }
  if (s.code === 'PAID') {
    const fee = s.fee ? `$${(s.fee / 100).toFixed(2)}/h` : 'fee';
    const until = fu.until ? ` until ${fmtTime(fu.until)}, then ${LABEL[state(byId.get(openId).rules, fu.until, opts()).code]}` : '';
    return { cls: 'paid', head: `PAID: ${fee}, max ${fmtDur(s.max)}`, sub: `Pay at the machine or with the Green P app${until}.` };
  }
  const k = styleClass(s, 0, 0);
  const next = nextChange(byId.get(openId).rules, t);
  const sub = next ? `${LABEL[next.s.code]}${next.s.code === 'FREE' ? '' : ''} from ${next.t.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(next.t)}.` : 'All week.';
  const head = s.code === 'PERMIT' || s.code === 'PERMIT_POSSIBLE'
    ? `${LABEL[s.code].toUpperCase()}${s.rule?.area ? ` (area ${s.rule.area})` : ''}`
    : (LABEL[s.code] || s.code).toUpperCase() + (s.rule?.k ? ` (${s.rule.k.replace(/_/g, ' ')})` : '');
  return { cls: k, head, sub };
}
function nextChange(rules, t) {
  const s0 = state(rules, t, opts());
  let x = addMin(t, 15 - (t.getMinutes() % 15));
  for (let i = 0; i < 7 * 96; i++) {
    const s = state(rules, x, opts());
    if (s.code !== s0.code) return { t: x, s };
    x = addMin(x, 15);
  }
  return null;
}
function openSheet(id, keep) {
  const f = byId.get(id); if (!f) return;
  openId = id;
  map.setFilter('curb-sel', ['==', ['get', 'id'], id]);
  const t = currentTime();
  const o = { ...opts(), closed: S.showLive && f.closed && isToday(t) };
  const s = state(f.rules, t, o);
  const fu = freeUntil(f.rules, t, o);
  const d = describe(s, fu, t);
  // 24-hour timeline for the chosen day
  let bars = '';
  for (let i = 0; i < 96; i++) {
    const ti = addMin(S.date, i * 15);
    const si = state(f.rules, ti, { ...opts(), closed: S.showLive && f.closed && isToday(ti) });
    const k = styleClass(si, 0, 999);
    bars += `<span class="tl-${k}" title="${fmtTime(ti)}: ${LABEL[si.code] || si.code}"></span>`;
  }
  const nowPct = (S.bin / 96) * 100;
  const activeIds = new Set(s.rules.map((r) => r.id));
  const rulesHtml = f.rules.length ? f.rules.map((r) => `
      <div class="rule"><b>${esc(r.src)}${activeIds.has(r.id) ? ' · <span style="color:var(--nopark)">in force now</span>' : ''}</b>
      ${esc(r.t || '')}<br><span class="muted">${r.bl ? 'By-law ' + esc(r.bl) + ' · ' : ''}${r.eff ? 'effective ' + r.eff + ' · ' : ''}${r.exp ? 'until ' + r.exp + ' · ' : ''}</span>
      <span class="conf ${r.cf}">${esc(r.cf || '')} confidence</span></div>`).join('')
    : '<div class="rule"><b>No specific by-law rule found for this curb</b>Toronto\'s default applies: free parking for up to 3 hours, unless signs say otherwise.<span class="conf medium">default</span></div>';
  const warn = [];
  warn.push('Watch for driveways and laneways (no parking within 60 cm). They aren\'t in the data.');
  if (f.closed && S.showLive) warn.push('<b>Road closure today</b> on or near this block (City road restrictions feed).');
  const near = nearbyLive(f.mid, 250);
  if (near.length) warn.push(...near.slice(0, 3).map((n) => `${n.kind === 'event' ? 'Event nearby' : n.kind === 'cut' ? 'Utility work nearby' : 'Restriction nearby'}: ${esc(n.title)}`));
  if (!f.rules.length || f.rules.every((r) => r.cf !== 'high')) warn.push('Lower-confidence data on this curb: check the signs.');
  const [lon, lat] = f.mid;
  const isApple = /iPhone|iPad|Mac/.test(navigator.userAgent);
  const dir = isApple ? `https://maps.apple.com/?daddr=${lat},${lon}` : `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}`;
  $('sheetBody').innerHTML = `
    <h2 id="sheetTitle">${esc(f.street)}, ${sideText(f)}</h2>
    <div class="sub">${esc(betweenText(f))}</div>
    <div class="status ${d.cls}" aria-live="polite">${esc(d.head)}</div>
    <div>${esc(d.sub)}</div>
    <div class="muted">At ${t.toLocaleDateString('en-CA', { weekday: 'long', month: 'short', day: 'numeric' })}, ${fmtTime(t)}${holidayName(t) ? ' (' + holidayName(t) + ')' : ''} · per by-law: always obey posted signs</div>
    <div class="timeline" role="img" aria-label="24-hour timeline for this curb">${bars}<i class="now" style="left:${nowPct}%"></i></div>
    <div class="ticks"><span>12 am</span><span>6 am</span><span>12 pm</span><span>6 pm</span><span>12 am</span></div>
    <div class="warnings">${warn.map((w) => '⚠ ' + w).join('<br>')}</div>
    <a class="btn small" href="${dir}" target="_blank" rel="noopener">Directions</a>
    <h3 style="font-size:14px;margin:12px 0 2px">Rules on this curb</h3>${rulesHtml}`;
  $('sheet').hidden = false;
  if (!keep) $('sheet').querySelector('.close').focus({ preventScroll: true });
}

// ------------------------------------------------------------------ list view
function distM(a, b) {
  const dx = (a[0] - b[0]) * 111320 * Math.cos(b[1] * Math.PI / 180), dy = (a[1] - b[1]) * 110540;
  return Math.hypot(dx, dy);
}
function renderList() {
  const c = map.getCenter(); const ctr = [c.lng, c.lat]; const t = currentTime();
  const rows = [];
  for (const { feats } of tiles.values()) for (const f of feats) {
    const d = distM(f.mid, ctr); if (d > 300) continue;
    const o = { ...opts(), closed: S.showLive && f.closed && isToday(t) };
    const s = state(f.rules, t, o); if (s.code !== 'FREE') continue;
    const fu = freeUntil(f.rules, t, o, 24 * 60);
    if (fu.stay < S.minStay) continue;
    const len = Math.round(f.b - f.a); if (len < 6) continue;
    rows.push({ f, d, fu, len });
  }
  rows.sort((x, y) => y.fu.stay - x.fu.stay || x.d - y.d);
  $('listMeta').textContent = `${rows.length} free curb pieces at ${fmtTime(t)}, sorted by how long you can stay.`;
  $('listItems').innerHTML = rows.slice(0, 40).map((r, i) => `<li tabindex="0" data-id="${r.f.id}">
    <b>${esc(r.f.street)}</b>, ${sideText(r.f)} (${esc(betweenText(r.f))}): free for ${fmtDur(r.fu.stay)}${r.fu.until ? ' (until ' + fmtTime(r.fu.until) + ')' : ''} · about ${r.len} m of curb · ${Math.round(r.d)} m away</li>`).join('');
  $('listItems').querySelectorAll('li').forEach((li) => {
    const go = () => { const f = byId.get(Number(li.dataset.id)); map.easeTo({ center: f.mid, zoom: Math.max(map.getZoom(), 17) }); openSheet(f.id); };
    li.onclick = go; li.onkeydown = (e) => { if (e.key === 'Enter') go(); };
  });
}

// ------------------------------------------------------------------ search
const shardCache = new Map();
let xIndex = null;
const norm = (s) => s.toLowerCase().replace(/[^a-z0-9 ]/g, ' ').replace(/\s+/g, ' ').trim();
const ABBR = { street: 'st', avenue: 'ave', road: 'rd', boulevard: 'blvd', drive: 'dr', crescent: 'cres', court: 'crt', place: 'pl', west: 'w', east: 'e', north: 'n', south: 's' };
const abbr = (s) => s.split(' ').map((w) => ABBR[w] || w).join(' ');
async function shard(ch) {
  if (!shardCache.has(ch)) shardCache.set(ch, fetch(`data/search/${ch}.json`).then((r) => (r.ok ? r.json() : {})).catch(() => ({})));
  return shardCache.get(ch);
}
async function search(q) {
  const n = norm(q); if (n.length < 3) return [];
  const m = n.match(/^(\d+[a-z]?)\s+(.+)$/);
  if (m) {
    const [_, num, st] = m; const sq = abbr(st);
    const idx = await shard(sq[0]);
    const out = [];
    for (const [street, nums] of Object.entries(idx)) {
      if (!street.startsWith(sq) && !street.startsWith(st)) continue;
      if (nums[num]) out.push({ label: `${num} ${titleCase(street)}`, ll: nums[num] });
      if (out.length >= 8) break;
    }
    return out;
  }
  if (!xIndex) xIndex = await (await fetch('data/search/x.json')).json();
  const parts = q.toLowerCase().split(/\s*(?:\/|&|\band\b|\bat\b)\s*/).map((x) => abbr(norm(x))).filter(Boolean);
  const out = [];
  for (const [desc, ll] of Object.entries(xIndex)) {
    const dn = abbr(norm(desc));
    if (parts.every((p) => dn.includes(p))) { out.push({ label: desc, ll }); if (out.length >= 8) break; }
  }
  return out;
}
const titleCase = (s) => s.replace(/\b\w/g, (c) => c.toUpperCase());
let sel = -1, lastResults = [];
function showResults(rs) {
  lastResults = rs; sel = -1;
  const ul = $('results');
  ul.innerHTML = rs.map((r, i) => `<li role="option" id="opt${i}" aria-selected="false">${esc(r.label)}</li>`).join('') || (($('q').value.length > 2) ? '<li aria-disabled="true">No match</li>' : '');
  ul.hidden = !ul.innerHTML;
  ul.querySelectorAll('li[role=option]').forEach((li, i) => { li.onclick = () => pick(i); });
}
function pick(i) {
  const r = lastResults[i]; if (!r) return;
  $('results').hidden = true; $('q').value = r.label;
  map.flyTo({ center: r.ll, zoom: 17, essential: true });
  new maplibregl.Marker({ color: '#f5a623' }).setLngLat(r.ll).addTo(map);
}
let qTimer;
$('q').addEventListener('input', () => { clearTimeout(qTimer); qTimer = setTimeout(async () => showResults(await search($('q').value)), 180); });
$('q').addEventListener('keydown', (e) => {
  const lis = $('results').querySelectorAll('li[role=option]');
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    e.preventDefault(); if (!lis.length) return;
    sel = (sel + (e.key === 'ArrowDown' ? 1 : -1) + lis.length) % lis.length;
    lis.forEach((li, i) => li.setAttribute('aria-selected', String(i === sel)));
    $('q').setAttribute('aria-activedescendant', `opt${sel}`);
  } else if (e.key === 'Enter') { pick(sel >= 0 ? sel : 0); } else if (e.key === 'Escape') { $('results').hidden = true; }
});

// ------------------------------------------------------------------ live overlays
const isToday = (t) => { const n = new Date(); return t.getFullYear() === n.getFullYear() && t.getMonth() === n.getMonth() && t.getDate() === n.getDate(); };
async function loadLive() {
  const get = (u) => fetch(u).then((r) => (r.ok ? r.json() : [])).catch(() => []);
  // live_base: '' -> files deployed with the site; or the raw URL of the `live` branch (see README)
  const base = META.live_base || 'live/';
  const [closures, events, cuts] = await Promise.all([get(base + 'closures.json'), get(base + 'events.json'), get(base + 'utilitycuts.json')]);
  live.closures = closures.items || []; live.events = events.items || []; live.cuts = cuts.items || [];
  live.updated = closures.updated;
  drawLive(); markClosures(); refresh(); showBanner();
}
function drawLive() {
  const feats = [];
  if (S.showLive) {
    for (const c of live.closures) {
      if (c.line) feats.push({ type: 'Feature', geometry: { type: 'LineString', coordinates: c.line }, properties: { kind: 'closure', title: c.title, desc: c.desc } });
      else if (c.pt) feats.push({ type: 'Feature', geometry: { type: 'Point', coordinates: c.pt }, properties: { kind: 'closure', title: c.title, desc: c.desc } });
    }
    for (const e of live.events) if (e.pt) feats.push({ type: 'Feature', geometry: { type: 'Point', coordinates: e.pt }, properties: { kind: 'event', title: e.title, desc: e.desc } });
    for (const c of live.cuts) if (c.pt) feats.push({ type: 'Feature', geometry: { type: 'Point', coordinates: c.pt }, properties: { kind: 'cut', title: c.title, desc: c.desc } });
  }
  map.getSource('live')?.setData({ type: 'FeatureCollection', features: feats });
}
function segDist(p, a, b) {
  const k = 111320 * Math.cos(p[1] * Math.PI / 180), q = 110540;
  const ax = (a[0] - p[0]) * k, ay = (a[1] - p[1]) * q, bx = (b[0] - p[0]) * k, by = (b[1] - p[1]) * q;
  const dx = bx - ax, dy = by - ay; const L = dx * dx + dy * dy;
  let tt = L ? -(ax * dx + ay * dy) / L : 0; tt = Math.max(0, Math.min(1, tt));
  return Math.hypot(ax + tt * dx, ay + tt * dy);
}
function markClosures() {
  const lines = live.closures.filter((c) => c.line && c.full);
  for (const { feats } of tiles.values()) for (const f of feats) {
    f.closed = false;
    for (const c of lines) {
      for (let i = 0; i + 1 < c.line.length; i++) if (segDist(f.mid, c.line[i], c.line[i + 1]) < 20) { f.closed = true; break; }
      if (f.closed) break;
    }
  }
}
function nearbyLive(p, r) {
  if (!S.showLive) return [];
  const out = [];
  for (const [kind, arr] of [['closure', live.closures], ['event', live.events], ['cut', live.cuts]]) {
    for (const x of arr) { const q = x.pt || (x.line && x.line[0]); if (q && distM(q, p) < r) out.push({ kind, title: x.title }); }
  }
  return out;
}
function showBanner() {
  const msgs = [];
  if (META.snow_emergency) msgs.push('Major snowstorm declared: no parking on snow routes until the City lifts it.');
  const t = S.date && currentTime();
  if (t && holidayName(t)) msgs.push(`${holidayName(t)}: holiday rules apply (many rush-hour and weekday rules are off).`);
  if (t && !isToday(t) && S.showLive) msgs.push('Closures and events are shown for today only.');
  $('banner').hidden = !msgs.length; $('banner').textContent = msgs.join(' ');
}

// ------------------------------------------------------------------ panels, filters, misc
function toggle(id, btn) {
  const p = $(id); p.hidden = !p.hidden; if (btn) btn.setAttribute('aria-expanded', String(!p.hidden));
  if (!p.hidden) (p.querySelector('input,select,button,li') || p).focus?.();
}
$('filtersBtn').onclick = () => toggle('filters', $('filtersBtn'));
$('aboutBtn').onclick = () => toggle('about');
$('listBtn').onclick = () => { toggle('listview'); if (!$('listview').hidden) renderList(); };
document.querySelectorAll('[data-close]').forEach((b) => { b.onclick = () => { $(b.dataset.close).hidden = true; if (b.dataset.close === 'sheet') { openId = null; map.setFilter('curb-sel', ['==', ['get', 'id'], -1]); } }; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') ['sheet', 'filters', 'about', 'listview'].forEach((id) => { $(id).hidden = true; }); });
$('fFree').onchange = (e) => { S.freeOnly = e.target.checked; refresh(); };
$('fMin').onchange = (e) => { S.minStay = Number(e.target.value); refresh(); };
$('fPaid').onchange = (e) => { S.showPaid = e.target.checked; refresh(); };
$('fPermit').onchange = (e) => { S.permitArea = e.target.value; refresh(); };
$('fAccess').onchange = (e) => { S.accessible = e.target.checked; refresh(); };
$('fLive').onchange = (e) => { S.showLive = e.target.checked; drawLive(); refresh(); showBanner(); };
$('time').addEventListener('input', (e) => { S.bin = Number(e.target.value); syncControls(); refresh(); writeHash(); });
$('date').addEventListener('change', (e) => { const [y, m, d] = e.target.value.split('-').map(Number); if (y) { S.date = new Date(y, m - 1, d); syncControls(); refresh(); writeHash(); } });
$('nowBtn').onclick = () => { setNow(); refresh(); writeHash(); };
$('nearme').onclick = () => {
  if (!navigator.geolocation) return note('Location is not available here. Search an address instead.');
  navigator.geolocation.getCurrentPosition((p) => {
    const ll = [p.coords.longitude, p.coords.latitude];
    map.flyTo({ center: ll, zoom: 17 }); new maplibregl.Marker({ color: '#2166ac' }).setLngLat(ll).addTo(map);
    setNow(); refresh();
  }, () => note('Could not get your location here. Search an address or intersection instead.'), { enableHighAccuracy: true, timeout: 10000 });
};
function writeHash() {
  const c = map.getCenter(); const t = currentTime();
  const ts = `${$('date').value}T${String(t.getHours()).padStart(2, '0')}${String(t.getMinutes()).padStart(2, '0')}`;
  if (STANDALONE) return;
  history.replaceState(null, '', `#lat=${c.lat.toFixed(5)}&lon=${c.lng.toFixed(5)}&z=${map.getZoom().toFixed(1)}&t=${ts}`);
}
function fillAbout() {
  $('locRate').textContent = META.locate_rate || '~86%';
  const names = {
    'bylaw950.json': ['Traffic and Parking By-law Schedules (Ch. 950)', 'https://open.toronto.ca/dataset/traffic-and-parking-by-law-schedules/'],
    'centreline.geojson': ['Toronto Centreline (TCL)', 'https://open.toronto.ca/dataset/toronto-centreline-tcl/'],
    'intersections.geojson': ['Intersection File', 'https://open.toronto.ca/dataset/intersection-file-city-of-toronto/'],
    'address_points.csv': ['Address Points', 'https://open.toronto.ca/dataset/address-points-municipal-toronto-one-address-repository/'],
    'hydrants.geojson': ['Water Hydrants', 'https://open.toronto.ca/dataset/water-hydrants/'],
    'former_municipalities.geojson': ['Former Municipality Boundaries', 'https://open.toronto.ca/dataset/former-municipality-boundaries/'],
    'permit_areas.geojson': ['On-Street Permit Parking Area Maps', 'https://open.toronto.ca/dataset/on-street-permit-parking-area-maps/'],
    'cafeto.geojson': ['CaféTO locations', 'https://open.toronto.ca/dataset/cafeto-curb-lane-parklet-cafe-locations/'],
    'parking_tickets_2025.zip': ['Parking Tickets 2025', 'https://open.toronto.ca/dataset/parking-tickets/'],
    'parking_tickets_2024.zip': ['Parking Tickets 2024', 'https://open.toronto.ca/dataset/parking-tickets/'],
  };
  const items = Object.entries(names).map(([k, [n, u]]) => {
    const s = META.sources?.[k]; return `<li><a href="${u}">${n}</a>${s ? ` (downloaded ${s.fetched}${s.refreshed ? ', City refreshed ' + s.refreshed : ''})` : ''}</li>`;
  });
  items.push(`<li>Municipal Code Ch. 910 paid parking: <a href="https://www.toronto.ca/legdocs/bylaws/2026/law0253.pdf">By-law 253-2026</a> (as of ${META.paid_rules_as_of || '2026-03-26'})</li>`);
  items.push('<li>Municipal Code <a href="https://www.toronto.ca/legdocs/municode/1184_950.pdf">Ch. 950</a> and <a href="https://www.toronto.ca/legdocs/municode/1184_925.pdf">Ch. 925</a> (general rules)</li>');
  items.push('<li>Live: <a href="https://open.toronto.ca/dataset/road-restrictions/">Road Restrictions</a>, <a href="https://open.toronto.ca/dataset/festivals-events/">Festivals &amp; Events</a>, <a href="https://open.toronto.ca/dataset/utility-cut-permits/">Utility Cut Permits</a>' + (live.updated ? ` (updated ${live.updated})` : '') + '</li>');
  $('sources').innerHTML = items.join('') + `<li class="muted">Curb data built ${META.built || ''}</li>`;
  const sel = $('fPermit');
  for (const a of META.permit_areas || []) { const o = document.createElement('option'); o.value = a; o.textContent = a; sel.appendChild(o); }
}
function note(msg) { const b = $('banner'); b.textContent = msg; b.hidden = false; setTimeout(showBanner, 6000); }
function esc(s) { return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }

// ------------------------------------------------------------------ init
buildDays();
const tParam = params.get('t');
if (tParam && /^\d{4}-\d{2}-\d{2}T\d{4}$/.test(tParam)) {
  const [d, hm] = tParam.split('T'); const [y, m, dd] = d.split('-').map(Number);
  S.date = new Date(y, m - 1, dd); S.bin = Math.floor((Number(hm.slice(0, 2)) * 60 + Number(hm.slice(2))) / 15);
  syncControls();
} else setNow();
window.__pf = { S, byId, state, freeUntil, refresh, map };
