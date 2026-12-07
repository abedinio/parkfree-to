import { state, freeUntil, styleClass, LABEL, fmtTime, fmtDur, holidayName, addMin } from './engine.js?v=__BUILD__';
import { isOpen, isFreeAt, cost, canStay, maxStay, openUntil, nextOpen, lotClass, TYPE_LABEL, FORM_LABEL, money } from './offstreet.js?v=__BUILD__';
import { estimate as gpEstimate, freeAt as gpFreeAt } from './greenp.js?v=__BUILD__';

const $ = (id) => document.getElementById(id);
const TZ_NOW = () => new Date();
const CLASSES = ['free', 'free_short', 'short', 'paid', 'permit', 'nopark', 'nostop', 'unusable', 'unknown', 'notcity'];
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
  // off-street
  showLots: true, showGreenp: true, stay: 120, lotPrice: 'any', lotOpen: true, lotUnknown: false,
  lotTypes: new Set(['municipal', 'garage', 'surface', 'customer', 'other']),
};
const LOTS = { list: [], byId: new Map(), sources: {}, ptiles: new Set(), pzoom: 14, polys: new Map(), loaded: new Set(), built: '' };
// Green P car parks with current rates (web/data/greenp.json, pipeline/greenp.py)
const GP = { list: [], byId: new Map(), fetched: null };
// Rates for named-operator lots collected from operator websites (web/data/operator_rates.json, pipeline/operator_rates.py)
const OPR = { lots: new Map(), built: '' };
const OPR_HIDDEN = new Set(['Not public', 'Not parking']);
const GP_COLOR = '#2166ac';   // paid blue, as in the legend; green only when free at the chosen time
const LOT_COLORS = { lfree: '#1b7a3a', lcust: '#1b7a3a', lpaid: '#2166ac', lpaidq: '#2166ac', lclosed: '#8a8a8a', lunk: '#8a8a8a' };
const LOT_HOLLOW = ['lcust', 'lpaidq', 'lunk'];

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
  maxBounds: [[-80.4, 42.95], [-78.3, 44.65]], attributionControl: { compact: true },   // Toronto + GTHA
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'bottom-right');
map.addControl(new maplibregl.ScaleControl({ unit: 'metric' }), 'bottom-left');

const COLORS = {
  free: '#1b7a3a', free_short: '#7cc47f', short: '#b9dcb9', paid: '#2166ac', permit: '#7b3294',
  nopark: '#e66101', nostop: '#c2185b', unusable: '#8a8a8a', unknown: '#b5b5b5', notcity: '#a1887f',
};
const DASH = { permit: [3, 1.5], nopark: [1.5, 1], nostop: [0.3, 1.2], unknown: [2, 2], notcity: [0.6, 1.4] };
const WIDTH = { unusable: 0.6, unknown: 0.6, notcity: 0.7, short: 0.7 };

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
  // off-street lots: outlines under the curbs, markers on top (circles, so they never look like curb lines)
  const lotColor = ['match', ['get', 'k'], ...Object.entries(LOT_COLORS).flat(), '#8a8a8a'];
  map.addSource('lotpoly', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, promoteId: 'id' });
  map.addLayer({ id: 'lot-fill', type: 'fill', source: 'lotpoly', minzoom: 14,
    paint: { 'fill-color': lotColor, 'fill-opacity': ['case', ['in', ['get', 'k'], ['literal', LOT_HOLLOW]], 0.06, 0.16] } }, 'curb-sel');
  map.addLayer({ id: 'lot-line', type: 'line', source: 'lotpoly', minzoom: 14,
    paint: { 'line-color': lotColor, 'line-width': 1.4, 'line-dasharray': [2, 1.5], 'line-opacity': 0.8 } }, 'curb-sel');
  map.addSource('lots', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, promoteId: 'id' });
  map.addSource('live', { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
  map.addLayer({ id: 'live-pt', type: 'circle', source: 'live', filter: ['==', ['geometry-type'], 'Point'],
    paint: { 'circle-radius': 6, 'circle-color': ['match', ['get', 'kind'], 'event', '#f5a623', 'cut', '#795548', '#d32f2f'],
      'circle-stroke-color': '#fff', 'circle-stroke-width': 1.5 } });
  map.addLayer({ id: 'live-line', type: 'line', source: 'live', filter: ['!=', ['geometry-type'], 'Point'],
    paint: { 'line-color': '#d32f2f', 'line-width': 3, 'line-dasharray': [1, 1], 'line-opacity': 0.7 } });
  map.addLayer({ id: 'lot-sel', type: 'circle', source: 'lots', filter: ['==', ['get', 'id'], ''],
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 9, 16, 15], 'circle-color': '#f5a623', 'circle-opacity': 0.5 } });
  map.addLayer({ id: 'lot-pt', type: 'circle', source: 'lots', minzoom: 11,
    paint: {
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 3, 14, 5.5, 17, 9],
      'circle-color': ['case', ['in', ['get', 'k'], ['literal', LOT_HOLLOW]], '#ffffff', lotColor],
      'circle-stroke-color': ['case', ['in', ['get', 'k'], ['literal', LOT_HOLLOW]], lotColor, '#ffffff'],
      'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 11, 1.2, 16, 2.5],
    } });
  if (!STANDALONE) map.addLayer({ id: 'lot-p', type: 'symbol', source: 'lots', minzoom: 15,
    layout: { 'text-field': 'P', 'text-font': ['Noto Sans Bold'], 'text-size': 11, 'text-allow-overlap': true },
    paint: { 'text-color': ['case', ['in', ['get', 'k'], ['literal', LOT_HOLLOW]], lotColor, '#ffffff'] } });
  map.addSource('greenp', { type: 'geojson', data: { type: 'FeatureCollection', features: [] }, promoteId: 'id' });
  map.addLayer({ id: 'gp-sel', type: 'circle', source: 'greenp', minzoom: 12, filter: ['==', ['get', 'id'], ''],
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 11, 17, 17], 'circle-color': '#f5a623', 'circle-opacity': 0.5 } });
  map.addLayer({ id: 'gp-pt', type: 'circle', source: 'greenp', minzoom: 12,
    paint: { 'circle-radius': ['interpolate', ['linear'], ['zoom'], 12, 5, 15, 8, 17, 11], 'circle-color': ['case', ['get', 'free'], '#1b7a3a', GP_COLOR],
      'circle-stroke-color': '#ffffff', 'circle-stroke-width': 2 } });
  if (!STANDALONE) map.addLayer({ id: 'gp-p', type: 'symbol', source: 'greenp', minzoom: 13,
    layout: { 'text-field': 'P', 'text-font': ['Noto Sans Bold'], 'text-size': 12, 'text-allow-overlap': true },
    paint: { 'text-color': '#ffffff' } });
  for (const id of ['lot-pt', 'lot-fill', 'gp-pt']) {
    map.on('mouseenter', id, () => { map.getCanvas().style.cursor = 'pointer'; });
    map.on('mouseleave', id, () => { map.getCanvas().style.cursor = ''; });
  }
  const livePopup = (e) => {
    const p = e.features[0].properties;
    new maplibregl.Popup({ maxWidth: '280px' }).setLngLat(e.lngLat)
      .setHTML(`<b>${esc(p.title || '')}</b><br><small>${esc(p.desc || '')}</small>`).addTo(map);
  };
  map.on('click', (e) => {
    // generous hit box so thin curb lines are easy to tap
    const r = 10, { x, y } = e.point;
    const box = [[x - r, y - r], [x + r, y + r]];
    const gpHit = map.getLayer('gp-pt') && map.queryRenderedFeatures(box, { layers: ['gp-pt'] });
    if (gpHit && gpHit.length) { openGreenp(gpHit[0].properties.id); return; }
    const lotHit = map.getLayer('lot-pt') && map.queryRenderedFeatures(box, { layers: ['lot-pt'] });
    if (lotHit && lotHit.length) { openLot(lotHit[0].properties.id); return; }
    const hits = map.queryRenderedFeatures(box, { layers: CLASSES.map((c) => `curb-${c}`) });
    if (!hits.length) {
      const inLot = map.getLayer('lot-fill') && map.queryRenderedFeatures(e.point, { layers: ['lot-fill'] });
      if (inLot && inLot.length) openLot(inLot[0].properties.id);
      return;
    }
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
    // Validation hotspots: segments where tickets keep disagreeing with the model (docs/validation_report.md)
    const qa = await fetch('data/qa_conflicts.json').then((r) => r.json()).catch(() => []);
    const QA_LABEL = { EXPLAINED_UNLOCATED: 'Unlocated by-law rule', TIME_WINDOW: 'Time window', POSITION: 'Position', UNEXPLAINED: 'Unexplained' };
    map.addSource('qa', { type: 'geojson', data: { type: 'FeatureCollection', features: qa.map((c) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: c.pt }, properties: {
      label: c.label || '',
      title: `Hotspot: ${QA_LABEL[c.label] || c.label || 'ticket conflict'}`,
      desc: `${c.n_tickets ?? 1} tickets on ${c.n_days ?? 1} days (mostly ${(c.outcome || 'MISSING_RULE').replace(/_/g, ' ').toLowerCase()}). Top code ${c.code}, e.g. ${c.addr}. Latest ${c.when}.` } })) } });
    map.addLayer({ id: 'qa', type: 'circle', source: 'qa', paint: { 'circle-radius': 6, 'circle-color': ['match', ['get', 'label'], 'EXPLAINED_UNLOCATED', '#7b2cbf', 'TIME_WINDOW', '#e85d04', 'POSITION', '#0077b6', '#000'], 'circle-stroke-color': '#ff0', 'circle-stroke-width': 2 } });
    map.on('click', 'qa', livePopup);
  }
  fillAbout();
  loadLive();
  loadLots();
  loadGreenp();
  loadVisible();
});
map.on('moveend', () => { loadVisible(); writeHash(); if (STANDALONE) drawLabels(); refreshLots(currentTime()); });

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
  loadLotPolys();
}
async function loadLotPolys() {
  if (!LOTS.ptiles.size || map.getZoom() < 14) return;
  const z = LOTS.pzoom, b = map.getBounds();
  const [x0, y0] = tileXY(b.getWest(), b.getNorth(), z), [x1, y1] = tileXY(b.getEast(), b.getSouth(), z);
  const jobs = [];
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) {
    const k = `${x}/${y}`;
    if (!LOTS.ptiles.has(k) || LOTS.loaded.has(k)) continue;
    LOTS.loaded.add(k);
    jobs.push(fetch(`data/offstreet/poly/${z}/${k}.json`).then((r) => (r.ok ? r.json() : {})).then((d) => {
      for (const [id, rings] of Object.entries(d)) {
        LOTS.polys.set(id, rings.map((flat) => { const c = []; for (let i = 0; i < flat.length; i += 2) c.push([flat[i], flat[i + 1]]); return c; }));
      }
    }).catch(() => LOTS.loaded.delete(k)));
  }
  if (jobs.length) { await Promise.all(jobs); refresh(); }
}
async function loadGreenp() {
  try {
    const d = await (await fetch('data/greenp.json')).json();
    GP.list = d.carparks || []; GP.fetched = d.fetched_at;
    for (const c of GP.list) GP.byId.set(c.id, c);
  } catch { /* no current Green P rates yet: the 2019 Green P lots stay in the off-street layer */ }
  fillAbout(); refresh();
}
async function loadLots() {
  try {
    const o = await (await fetch('data/operator_rates.json')).json();
    OPR.built = o.built || ''; for (const [id, r] of Object.entries(o.lots || {})) OPR.lots.set(id, r);
  } catch { /* no operator rates */ }
  try {
    const d = await (await fetch('data/offstreet/index.json')).json();
    LOTS.list = d.lots; LOTS.sources = d.sources || {}; LOTS.built = d.built;
    LOTS.ptiles = new Set(d.ptiles || []); LOTS.pzoom = d.pzoom || 14;
    for (const f of d.lots) LOTS.byId.set(f.id, f);
  } catch { /* off-street data missing: curbs still work */ }
  fillAbout(); loadLotPolys(); refresh();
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
  refreshLots(t);
  if (!$('sheet').hidden && openId != null) openSheet(openId, true);
  if (!$('sheet').hidden && openLotId != null) openLot(openLotId, true);
  if (!$('sheet').hidden && openGpId != null) openGreenp(openGpId, true);
  if (!$('listview').hidden) renderList();
}

// ------------------------------------------------------------------ off-street lots
const typeGroup = (ty) => ({ municipal: 'municipal', underground: 'garage', multistorey: 'garage', surface: 'surface',
  private: 'surface', plaza: 'customer', retail: 'customer', other: 'other' }[ty] || 'other');
// Does a lot pass the filters at time t? Returns its map class, or null when filtered out.
function lotPasses(f, t) {
  if (GP.list.length && f.src && f.src.startsWith('greenp')) return null;   // shown by the current Green P layer
  if (OPR_HIDDEN.has(OPR.lots.get(f.id)?.status)) return null;               // staff-only or pick-up/drop-off, not parking
  if (!S.lotTypes.has(typeGroup(f.ty))) return null;
  const k = lotClass(f, t);
  if (k === 'lunk' && !S.lotUnknown) return null;
  if (k === 'lclosed' && S.lotOpen) return null;
  if (S.minStay && k !== 'lclosed' && !canStay(f, t, S.minStay)) return null;
  if (S.lotPrice !== 'any') {
    if (k === 'lclosed') return null;
    const c = lotPrice(f, t);
    if (!c.ok || c.cents === null || c.cents > Number(S.lotPrice)) return null;
  }
  if (S.freeOnly && !(k === 'lfree' || k === 'lcust')) return null;
  if (!S.showPaid && !S.freeOnly && (k === 'lpaid' || k === 'lpaidq')) return null;
  return k;
}
// price for the planned stay; customer lots count as free (for customers) unless tagged paid
function lotPrice(f, t, stay = S.stay) {
  const c = cost(f, t, stay);
  if (c.cents === null && c.ok && f.acc === 'customers' && f.fee !== 'paid') return { cents: 0, known: false, ok: true, cust: true };
  return c;
}
function refreshLots(t) {
  const pts = [], polys = [];
  if (S.showLots && map.getZoom() >= 11) {
    // only lots in (and around) the view: panning refreshes them
    const b = map.getBounds(); const pw = (b.getEast() - b.getWest()) * 0.5, ph = (b.getNorth() - b.getSouth()) * 0.5;
    const W = b.getWest() - pw, E = b.getEast() + pw, Sb = b.getSouth() - ph, N = b.getNorth() + ph;
    for (const f of LOTS.list) {
      const [x, y] = f.ll; if (x < W || x > E || y < Sb || y > N) continue;
      const k = lotPasses(f, t); if (!k) continue;
      pts.push({ type: 'Feature', geometry: { type: 'Point', coordinates: f.ll }, properties: { id: f.id, k } });
      const rings = LOTS.polys.get(f.id);
      if (rings) for (const ring of rings) polys.push({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: { id: f.id, k } });
    }
  }
  map.getSource('lots')?.setData({ type: 'FeatureCollection', features: pts });
  const gp = S.showGreenp ? GP.list.map((c) => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [c.lon, c.lat] },
    properties: { id: c.id, free: gpFreeAt(c, t) } })) : [];
  map.getSource('greenp')?.setData({ type: 'FeatureCollection', features: gp });
  map.getSource('lotpoly')?.setData({ type: 'FeatureCollection', features: polys });
}
const DAYN = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const hm = (m) => { const d = new Date(2000, 0, 1, 0, m); return m === 1440 ? 'midnight' : fmtTime(d); };
function daysText(mask) {
  if (mask === 127) return 'Every day';
  const on = DAYN.map((_, i) => (mask >> i) & 1);
  const runs = []; let i = 0;
  while (i < 7) { if (!on[i]) { i++; continue; } let j = i; while (j + 1 < 7 && on[j + 1]) j++; runs.push(j > i ? `${DAYN[i]}–${DAYN[j]}` : DAYN[i]); i = j + 1; }
  return runs.join(', ');
}
function hoursText(f) {
  if (f.h247) return 'Open 24 hours';
  if (f.hrs) {
    const w = f.hrs.w;
    const t = (w.w || []).map(([m, a, b]) => `${daysText(m)} ${hm(a)}–${hm(b)}`).join('; ');
    return t + (w.xh ? '; closed on holidays' : '');
  }
  if (f.src && f.src.startsWith('greenp')) return 'Open 24 hours unless the rate card says otherwise';
  return 'Hours not in the data: check signs at the entrance';
}
function lotHead(f, t) {
  const k = lotClass(f, t);
  if (k === 'lclosed') {
    const n = nextOpen(f, t);
    return { k, head: 'CLOSED at this time', sub: n ? `Opens ${n.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(n)}.` : 'Not open in the next 7 days.' };
  }
  const ms = maxStay(f, t);
  const until = openUntil(f, t);
  const open = until ? `Open until ${until.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(until)}` : (f.hrs || f.h247 || f.src.startsWith('greenp') ? 'Open 24 hours' : 'Open (no hours in the data)');
  const lim = f.mx ? ` · max stay ${fmtDur(f.mx)}` : '';
  const dot = (x) => (x.endsWith('.') ? x : x + '.');
  const c = lotPrice(f, t);
  if (k === 'lunk') return { k, head: 'ACCESS UNKNOWN: may be private', sub: `${dot(open + lim)} The map data doesn't say who may park here.` };
  if (k === 'lcust') return { k, head: f.fee === 'free' ? 'FREE FOR CUSTOMERS' : 'CUSTOMERS ONLY: usually free while you shop', sub: `${dot(open + lim)} Time limits may be posted at the lot.` };
  if (k === 'lfree') {
    let x = new Date(t); let n = 0;
    while (n < 7 * 96 && isFreeAt(f, x) && isOpen(f, x)) { x = addMin(x, 15 - (x.getMinutes() % 15) || 15); n++; }
    const fu = f.fee === 'free' ? '' : ` until ${x.toLocaleDateString('en-CA', { weekday: 'short' })} ${fmtTime(x)}`;
    return { k, head: `FREE${fu}`, sub: dot(open + lim) };
  }
  if (!c.ok) return { k, head: `CAN'T STAY ${fmtDur(S.stay).toUpperCase()}`, sub: `${open}${lim}: you can stay up to ${fmtDur(Math.floor(ms))}.` };
  const op = OPR.lots.get(f.id);
  if (c.cents === null && op?.status === 'Rate found') return { k, head: 'PAID: see posted rates', sub: `${dot(open + lim)} ${op.hourly ? 'Posted: ' + op.hourly + '. ' : ''}Rates from ${op.source || 'the operator'} are below.` };
  if (c.cents === null) return { k, head: 'PAID: price not published', sub: `${dot(open + lim)} Check the pay machine for rates.` };
  return { k, head: `${money(c.cents).toUpperCase()} for ${fmtDur(S.stay)}${c.known ? '' : ' or more'}`, sub: dot(open + lim) };
}
let openLotId = null;
function openLot(id, keep) {
  const f = LOTS.byId.get(id); if (!f) return;
  openLotId = id; openId = null; openGpId = null;
  map.setFilter('curb-sel', ['==', ['get', 'id'], -1]);
  if (map.getLayer('gp-sel')) map.setFilter('gp-sel', ['==', ['get', 'id'], '']);
  map.setFilter('lot-sel', ['==', ['get', 'id'], id]);
  const t = currentTime();
  const h = lotHead(f, t);
  let bars = '';
  for (let i = 0; i < 96; i++) {
    const ti = addMin(S.date, i * 15); const k = lotClass(f, ti);
    bars += `<span class="tl-${k}" title="${fmtTime(ti)}: ${k === 'lclosed' ? 'closed' : k === 'lfree' || k === 'lcust' ? 'free' : 'paid'}"></span>`;
  }
  const stays = [[60, '1 h'], [120, '2 h'], [180, '3 h'], [480, '8 h'], [1440, '24 h']];
  const priceCells = stays.map(([m, lbl]) => {
    const c = lotPrice(f, t, m);
    const cc = cost(f, t, m);
    const v = !cc.ok ? 'can\'t stay' : cc.cents === null ? (c.cust ? 'customers' : '?') : money(cc.cents) + (cc.known ? '' : '+');
    return `<div>${lbl}<b>${v}</b></div>`;
  }).join('');
  const card = (f.card || []).map(([title, lines]) => `<tr><th colspan="2">${esc(title)}</th></tr>` +
    lines.map(([w, v]) => `<tr><td>${esc(w)}</td><td>${esc(v)}</td></tr>`).join('')).join('');
  const base = f.r && f.r.c != null ? `${money(f.r.c)} per ${f.r.u === 30 ? 'half hour' : f.r.u === 60 ? 'hour' : f.r.u === 1440 ? 'day' : fmtDur(f.r.u)}` : '';
  const warn = [];
  if (f.acc === 'customers') warn.push('Customer parking only: you may be ticketed or towed if you leave the premises.');
  if (f.acc === 'unknown') warn.push('Access unknown: this may be private (for example residents or staff only).');
  if (f.src && f.src.startsWith('greenp')) warn.push(`Rates are from the City's Green P open data (${esc(f.upd || '2019')}); today's rates are likely higher.`);
  for (const n of f.notes || []) warn.push(esc(n));
  if (f.ht) warn.push(`Height limit ${f.ht} m.`);
  const facts = [
    TYPE_LABEL[f.ty] + (f.form && FORM_LABEL[f.form] && !TYPE_LABEL[f.ty].toLowerCase().includes(FORM_LABEL[f.form]) ? `, ${FORM_LABEL[f.form]}` : ''),
    f.op && !f.n.includes(f.op) ? `Operator: ${esc(f.op)}` : '',
    f.cap ? `${f.cap} spaces` : '', f.dis ? `${f.dis} accessible spaces` : '',
  ].filter(Boolean).join(' · ');
  const dest = (f.ent && f.ent[0]) || f.ll;
  const isApple = /iPhone|iPad|Mac/.test(navigator.userAgent);
  const dir = isApple ? `https://maps.apple.com/?daddr=${dest[1]},${dest[0]}` : `https://www.google.com/maps/dir/?api=1&destination=${dest[1]},${dest[0]}`;
  const srcName = f.src.startsWith('greenp') ? `Green P Parking open data (as of ${esc(f.upd)})${f.poly ? ', outline from OpenStreetMap' : ''}`
    : f.src === 'curated' ? `Curated entry (${esc(f.csrc || '')}, ${esc(f.upd || '')})` : `OpenStreetMap (as of ${esc(f.upd)})`;
  const fix = `https://www.openstreetmap.org/note/new#map=19/${f.ll[1]}/${f.ll[0]}`;
  $('sheetBody').innerHTML = `
    <h2 id="sheetTitle">${esc(f.n)}</h2>
    <div class="sub">${facts}</div>
    <div class="status ${h.k}" aria-live="polite">${esc(h.head)}</div>
    <div>${esc(h.sub)}</div>
    <div class="muted">At ${t.toLocaleDateString('en-CA', { weekday: 'long', month: 'short', day: 'numeric' })}, ${fmtTime(t)}${holidayName(t) ? ' (' + holidayName(t) + ')' : ''} · prices and availability can change: always check on-site signs and payment machines</div>
    <div class="timeline" role="img" aria-label="24-hour timeline for this lot">${bars}<i class="now" style="left:${(S.bin / 96) * 100}%"></i></div>
    <div class="ticks"><span>12 am</span><span>6 am</span><span>12 pm</span><span>6 pm</span><span>12 am</span></div>
    <h3 style="font-size:14px;margin:10px 0 2px">Price if you arrive at ${fmtTime(t)}</h3>
    <div class="prices">${priceCells}</div>
    <div class="muted">${base ? 'Base rate ' + base + '. ' : ''}${esc(hoursText(f))}.${f.pay ? ' Pay by: ' + esc(f.pay.join(', ')) + '.' : ''}</div>
    ${warn.length ? `<div class="warnings">${warn.map((w) => '⚠ ' + w).join('<br>')}</div>` : ''}
    <a class="btn small" href="${dir}" target="_blank" rel="noopener">Directions${f.ent ? ' (to entrance)' : ''}</a>
    ${card ? `<h3 style="font-size:14px;margin:12px 0 2px">Rate card</h3><table class="card">${card}</table>` : ''}
    ${oprHtml(f)}
    <div class="rule"><b>Source</b>${srcName}. <span class="conf ${f.cf}">${esc(f.cf)} confidence</span><br>
      ${f.url ? `<a href="${esc(f.url)}" target="_blank" rel="noopener">${f.src.startsWith('greenp') ? 'Green P page' : 'View on OpenStreetMap'}</a> · ` : ''}<a href="${fix}" target="_blank" rel="noopener">Report a correction</a></div>`;
  $('sheet').hidden = false;
  if (!keep) $('sheet').querySelector('.close').focus({ preventScroll: true });
}

// ------------------------------------------------------------------ Green P car park card
let openGpId = null;
const dollars = (x) => (x === 0 ? 'free' : `$${x.toFixed(2)}`);
const gpDate = () => (GP.fetched ? new Date(GP.fetched).toLocaleDateString('en-CA', { year: 'numeric', month: 'short', day: 'numeric' }) : '');
function gpHead(c, t) {
  if (gpFreeAt(c, t)) return { k: 'lfree', head: 'FREE at this time', sub: 'The rate card lists free parking now.' };
  if (c.changing_rates) return { k: 'lpaidq', head: 'PAID: rates vary', sub: 'This car park has changing rates. See the rates below or the Green P page.' };
  const e = gpEstimate(c, t, S.stay);
  if (e == null) return { k: 'lpaidq', head: 'PAID: see rates', sub: `No estimate for a ${fmtDur(S.stay)} stay from this rate card.` };
  return { k: e === 0 ? 'lfree' : 'lpaid', head: `ABOUT ${dollars(e).toUpperCase()} for ${fmtDur(S.stay)} (estimate)`, sub: 'Worked out from the posted rates.' };
}
function openGreenp(id, keep) {
  const c = GP.byId.get(id); if (!c) return;
  openGpId = id; openId = null; openLotId = null;
  map.setFilter('curb-sel', ['==', ['get', 'id'], -1]);
  if (map.getLayer('lot-sel')) map.setFilter('lot-sel', ['==', ['get', 'id'], '']);
  map.setFilter('gp-sel', ['==', ['get', 'id'], id]);
  const t = currentTime();
  const h = gpHead(c, t);
  const stays = [[60, '1 h'], [120, '2 h'], [180, '3 h'], [480, '8 h'], [1440, '24 h']];
  const priceCells = stays.map(([m, lbl]) => { const e = gpEstimate(c, t, m); return `<div>${lbl}<b>${e == null ? '?' : dollars(e)}</b></div>`; }).join('');
  const head = (p) => (p.free ? 'Free parking' : (p.days ? daysText(p.days) : '') + (p.hol ? (p.days ? ' and holidays' : 'Holidays') : ''));
  const rows = (c.periods || []).map((p) => `<tr><th colspan="2">${esc(head(p))}</th></tr>` +
    p.items.map((i) => { const k = i.text.lastIndexOf(': '); return k > 0 ? `<tr><td>${esc(i.text.slice(0, k))}</td><td>${esc(i.text.slice(k + 2))}</td></tr>` : `<tr><td colspan="2">${esc(i.text)}</td></tr>`; }).join('')).join('');
  const other = (c.unparsed || []).length ? `<tr><th colspan="2">Other rates (as posted)</th></tr>` + c.unparsed.map((u) => `<tr><td colspan="2">${esc(u)}</td></tr>`).join('') : '';
  const ev = (c.ev || []).length ? `<tr><th colspan="2">EV charging</th></tr>` + c.ev.flatMap((e) => e.rates.map((i) => `<tr><td colspan="2">${esc(i.text)}</td></tr>`)).join('') : '';
  const warn = [];
  if (c.alert) warn.push(esc(c.alert));
  if (c.changing_rates) warn.push('Rates at this car park change (for example for events): no estimate.');
  for (const n of c.notes || []) warn.push(esc(n));
  if (c.max_height) warn.push(`Height limit ${c.max_height} m.`);
  const facts = [c.type === 'garage' ? 'Green P garage' : 'Green P surface car park', c.ttc ? 'TTC commuter lot' : '',
    c.capacity ? `${c.capacity} spaces` : '', c.monthly_permit ? `monthly permit $${c.monthly_permit.toFixed(2)}` : ''].filter(Boolean).join(' · ');
  const isApple = /iPhone|iPad|Mac/.test(navigator.userAgent);
  const dir = isApple ? `https://maps.apple.com/?daddr=${c.lat},${c.lon}` : `https://www.google.com/maps/dir/?api=1&destination=${c.lat},${c.lon}`;
  $('sheetBody').innerHTML = `
    <h2 id="sheetTitle">${esc(c.name)}</h2>
    <div class="sub">${esc(facts)}</div>
    <div class="status ${h.k}" aria-live="polite">${esc(h.head)}</div>
    <div>${esc(h.sub)}</div>
    <div class="muted">At ${t.toLocaleDateString('en-CA', { weekday: 'long', month: 'short', day: 'numeric' })}, ${fmtTime(t)}${holidayName(t) ? ' (' + holidayName(t) + ')' : ''}</div>
    <h3 style="font-size:14px;margin:10px 0 2px">Estimated price if you arrive at ${fmtTime(t)}</h3>
    <div class="prices">${priceCells}</div>
    <div class="muted">${c.half_hour ? `$${c.half_hour.toFixed(2)} per half hour. ` : 'No half-hour rate listed. '}Estimates use the half-hour rate and any maximum or flat rate that covers your whole stay; "?" means see the rates.${(c.payment_methods || []).length ? ' Pay by: ' + esc(c.payment_methods.join(', ')) + '.' : ''}</div>
    ${warn.length ? `<div class="warnings">${warn.map((w) => '⚠ ' + w).join('<br>')}</div>` : ''}
    <a class="btn small" href="${dir}" target="_blank" rel="noopener">Directions</a>
    ${rows || other || ev ? `<h3 style="font-size:14px;margin:12px 0 2px">Rates</h3><table class="card">${rows}${other}${ev}</table>` : ''}
    <div class="rule gp-foot">Rates from Green P (Toronto Parking Authority), fetched ${esc(gpDate())}. Rates posted at the car park apply.<br>
      <a href="${esc(c.url)}" target="_blank" rel="noopener">Green P page</a></div>`;
  $('sheet').hidden = false;
  if (!keep) $('sheet').querySelector('.close').focus({ preventScroll: true });
}

function oprHtml(f) {
  const o = OPR.lots.get(f.id); if (!o) return '';
  const rows = [['Hourly', o.hourly], ['Day maximum', o.daymax], ['Evenings and weekends', o.evening_weekend], ['Monthly', o.monthly], ['Hours', o.hours]]
    .filter(([, v]) => v).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join('');
  const conf = o.match === 'medium' || o.match === 'low' ? ` Matched to ${esc(o.matched || 'an operator lot')} (${esc(o.match)} confidence): check it is the same lot.` : '';
  const when = OPR.built ? new Date(OPR.built + 'T12:00').toLocaleDateString('en-CA', { year: 'numeric', month: 'short', day: 'numeric' }) : '';
  return `<h3 style="font-size:14px;margin:12px 0 2px">Operator rates${o.status !== 'Rate found' ? ': ' + esc(o.status.toLowerCase()) : ''}</h3>
    ${rows ? `<table class="card">${rows}</table>` : ''}
    <div class="rule">${o.notes ? esc(o.notes) + '<br>' : ''}Rates as posted by ${esc(o.source || o.osm_operator || 'the operator')}, collected ${esc(when)}.${conf} Rates posted at the lot apply.
      ${o.url ? `<br><a href="${esc(o.url)}" target="_blank" rel="noopener">Operator page</a>` : ''}</div>`;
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
  openId = id; openLotId = null; openGpId = null;
  if (map.getLayer('gp-sel')) map.setFilter('gp-sel', ['==', ['get', 'id'], '']);
  if (map.getLayer('lot-sel')) map.setFilter('lot-sel', ['==', ['get', 'id'], '']);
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
    : '';
  const noRule = !f.rules.some((r) => !['hydrant', 'intersection', 'railway', 'cafeto'].includes(r.k));
  const defaultHtml = noRule
    ? '<div class="rule"><b>No by-law rule found: default 3-hour limit assumed</b>Toronto\'s default for unsigned City streets applies: free parking for up to 3 hours, unless signs say otherwise.<span class="conf low">default</span></div>'
    : '';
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
    <h3 style="font-size:14px;margin:12px 0 2px">Rules on this curb</h3>${defaultHtml}${rulesHtml}`;
  $('sheet').hidden = false;
  if (!keep) $('sheet').querySelector('.close').focus({ preventScroll: true });
}

// ------------------------------------------------------------------ list view
function distM(a, b) {
  const dx = (a[0] - b[0]) * 111320 * Math.cos(b[1] * Math.PI / 180), dy = (a[1] - b[1]) * 110540;
  return Math.hypot(dx, dy);
}
// Curbs and lots together. Score = price for the planned stay (cents) + 0.5 cent per metre of walking,
// so a free curb 200 m away beats a $5 lot next door, and a free lot beats a curb you can't stay at long enough.
function renderList() {
  const c = map.getCenter(); const ctr = [c.lng, c.lat]; const t = currentTime();
  const D = Math.max(S.stay, S.minStay);
  const rows = [];
  for (const { feats } of tiles.values()) for (const f of feats) {
    const d = distM(f.mid, ctr); if (d > 300) continue;
    const o = { ...opts(), closed: S.showLive && f.closed && isToday(t) };
    const s = state(f.rules, t, o); if (s.code !== 'FREE') continue;
    const fu = freeUntil(f.rules, t, o, 24 * 60);
    if (fu.stay < S.minStay) continue;
    const len = Math.round(f.b - f.a); if (len < 6) continue;
    const short = fu.stay < D;
    rows.push({ kind: 'curb', f, d, fu, len, score: (short ? 3000 + (D - fu.stay) * 10 : 0) + d * 0.5 });
  }
  if (S.showLots) for (const f of LOTS.list) {
    const d = distM(f.ll, ctr); if (d > 600) continue;
    const k = lotPasses(f, t); if (!k || k === 'lclosed') continue;
    const p = lotPrice(f, t, D);
    if (!p.ok) continue;
    const base = p.cents === null ? 5000 : p.cust ? 150 : p.cents;
    rows.push({ kind: 'lot', f, d, k, p, score: base + d * 0.5 });
  }
  rows.sort((x, y) => x.score - y.score);
  const nC = rows.filter((r) => r.kind === 'curb').length, nL = rows.length - nC;
  $('listMeta').textContent = `${nC} free curb pieces (within 300 m) and ${nL} lots (within 600 m) at ${fmtTime(t)}, best first for a ${fmtDur(D)} stay: price, then walking distance.`;
  $('listItems').innerHTML = rows.slice(0, 40).map((r) => {
    if (r.kind === 'curb') {
      return `<li tabindex="0" data-curb="${r.f.id}"><span class="tag curb">Curb</span>
    <b>${esc(r.f.street)}</b>, ${sideText(r.f)} (${esc(betweenText(r.f))}): free for ${fmtDur(r.fu.stay)}${r.fu.until ? ' (until ' + fmtTime(r.fu.until) + ')' : ''}${r.fu.stay < D ? ` · <i>shorter than your ${fmtDur(D)} stay</i>` : ''} · about ${r.len} m of curb · ${Math.round(r.d)} m away</li>`;
    }
    const op = OPR.lots.get(r.f.id);
    const price = r.p.cust ? 'customers only (usually free)' : r.p.cents === null ? (op?.status === 'Rate found' && op.hourly ? `posted ${esc(op.hourly)}` : 'price not published') : r.p.cents === 0 ? 'free' : `${money(r.p.cents)}${r.p.known ? '' : '+'} for ${fmtDur(D)}`;
    return `<li tabindex="0" data-lot="${esc(r.f.id)}"><span class="tag lot">Lot</span>
    <b>${esc(r.f.n)}</b> (${esc(TYPE_LABEL[r.f.ty])}): ${price} · ${Math.round(r.d)} m away</li>`;
  }).join('');
  $('listItems').querySelectorAll('li').forEach((li) => {
    const go = () => {
      if (li.dataset.curb) { const f = byId.get(Number(li.dataset.curb)); map.easeTo({ center: f.mid, zoom: Math.max(map.getZoom(), 17) }); openSheet(f.id); }
      else { const f = LOTS.byId.get(li.dataset.lot); map.easeTo({ center: f.ll, zoom: Math.max(map.getZoom(), 17) }); openLot(f.id); }
    };
    li.onclick = go; li.onkeydown = (e) => { if (e.key === 'Enter') go(); };
  });
  // Green P car parks with current rates: the 5 closest within 500 m
  const gp = S.showGreenp ? GP.list.map((g) => ({ g, d: distM([g.lon, g.lat], ctr) })).filter((r) => r.d <= 500).sort((a, b) => a.d - b.d).slice(0, 5) : [];
  $('gpHead').hidden = !gp.length;
  $('gpItems').innerHTML = gp.map(({ g, d }) => {
    const e = gpFreeAt(g, t) ? 0 : gpEstimate(g, t, D);
    const price = e == null ? 'see rates' : e === 0 ? 'free at this time' : `about ${dollars(e)} for ${fmtDur(D)} (estimate)`;
    return `<li tabindex="0" data-gp="${esc(g.id)}"><span class="tag lot">Green P</span> <b>${esc(g.name)}</b>: ${price} · ${Math.round(d)} m away</li>`;
  }).join('');
  $('gpItems').querySelectorAll('li').forEach((li) => {
    const go = () => { const g = GP.byId.get(li.dataset.gp); map.easeTo({ center: [g.lon, g.lat], zoom: Math.max(map.getZoom(), 17) }); openGreenp(g.id); };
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
      if (Array.isArray(nums)) {           // GTHA: house-number ranges [from, to, lon0, lat0, lon1, lat1] (ORN)
        const n = parseInt(num, 10);
        const r = nums.find(([a, b]) => n >= Math.min(a, b) && n <= Math.max(a, b) && (n - a) % 2 === 0);
        if (r) {
          const f = r[0] === r[1] ? 0.5 : (n - r[0]) / (r[1] - r[0]);
          out.push({ label: `${num} ${titleCase(street)}`, ll: [r[2] + (r[4] - r[2]) * f, r[3] + (r[5] - r[3]) * f] });
        }
      } else if (nums[num]) out.push({ label: `${num} ${titleCase(street)}`, ll: nums[num] });
      if (out.length >= 8) break;
    }
    return out;
  }
  if (!xIndex) {
    const get = (u) => fetch(u).then((r) => (r.ok ? r.json() : {})).catch(() => ({}));
    const [tor, gtha] = await Promise.all([get('data/search/x.json'), get('data/search/x_gtha.json')]);
    xIndex = { ...tor, ...gtha };
  }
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
document.querySelectorAll('[data-close]').forEach((b) => { b.onclick = () => { $(b.dataset.close).hidden = true; if (b.dataset.close === 'sheet') { openId = null; openLotId = null; openGpId = null; map.setFilter('curb-sel', ['==', ['get', 'id'], -1]); map.setFilter('lot-sel', ['==', ['get', 'id'], '']); if (map.getLayer('gp-sel')) map.setFilter('gp-sel', ['==', ['get', 'id'], '']); } }; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') ['sheet', 'filters', 'about', 'listview'].forEach((id) => { $(id).hidden = true; }); });
$('fFree').onchange = (e) => { S.freeOnly = e.target.checked; refresh(); };
$('fMin').onchange = (e) => { S.minStay = Number(e.target.value); refresh(); };
$('fPaid').onchange = (e) => { S.showPaid = e.target.checked; refresh(); };
$('fPermit').onchange = (e) => { S.permitArea = e.target.value; refresh(); };
$('fAccess').onchange = (e) => { S.accessible = e.target.checked; refresh(); };
$('fLive').onchange = (e) => { S.showLive = e.target.checked; drawLive(); refresh(); showBanner(); };
$('fLots').onchange = (e) => { S.showLots = e.target.checked; refresh(); };
$('fGreenp').onchange = (e) => { S.showGreenp = e.target.checked; refresh(); };
$('fStay').onchange = (e) => { S.stay = Number(e.target.value); refresh(); };
$('fPrice').onchange = (e) => { S.lotPrice = e.target.value; refresh(); };
$('fOpen').onchange = (e) => { S.lotOpen = e.target.checked; refresh(); };
$('fUnknown').onchange = (e) => { S.lotUnknown = e.target.checked; refresh(); };
document.querySelectorAll('input[name=lotType]').forEach((c) => { c.onchange = () => { if (c.checked) S.lotTypes.add(c.value); else S.lotTypes.delete(c.value); refresh(); }; });
$('time').addEventListener('input', (e) => { S.bin = Number(e.target.value); syncControls(); refresh(); writeHash(); });
$('date').addEventListener('change', (e) => { const [y, m, d] = e.target.value.split('-').map(Number); if (y) { S.date = new Date(y, m - 1, d); syncControls(); refresh(); writeHash(); } });
$('nowBtn').onclick = () => { setNow(); refresh(); writeHash(); };
$('nearme').onclick = () => {
  if (!navigator.geolocation) return note('Location is not available here. Search an address instead.');
  navigator.geolocation.getCurrentPosition((p) => {
    const ll = [p.coords.longitude, p.coords.latitude];
    map.flyTo({ center: ll, zoom: 17 }); new maplibregl.Marker({ color: '#2166ac' }).setLngLat(ll).addTo(map);
    setNow(); refresh();
    map.once('moveend', () => { $('listview').hidden = false; renderList(); });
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
  if (META.gtha) {
    items.push('<li>GTHA roads: <a href="https://geohub.lio.gov.on.ca/datasets/923cb3294384488e8a4ffbeb3b8f6cb2">Ontario Road Network (ORN) Composite</a>, Ontario GeoHub (Open Government Licence – Ontario)</li>');
    items.push('<li>GTHA by-law schedules: <a href="https://www.mississauga.ca/publication/traffic-by-law/">Mississauga Traffic By-law 0555-2000</a>, <a href="https://www.brampton.ca/EN/City-Hall/Bylaws/Pages/Traffic-By-law.aspx">Brampton Traffic By-law 93-93</a>, <a href="https://peelregion.ca/by-laws/by-law-number-15-2013">Peel Region By-law 15-2013</a>; general rules from each municipality\'s parking web pages (linked in each curb\'s details)</li>');
    items.push('<li>GTHA ticket check: <a href="https://data.mississauga.ca/">City of Mississauga</a> and <a href="https://geohub.brampton.ca/">City of Brampton</a> parking ticket open data</li>');
  }
  const gp = LOTS.sources.greenp, os = LOTS.sources.osm;
  if (OPR.lots.size) items.push(`<li>Rates for ${OPR.lots.size} operator-run lots (Impark, Indigo, GO Transit, universities and others) as posted on the operators' websites, collected ${OPR.built}. Shown as written; no cost estimate.</li>`);
  if (GP.list.length) items.push(`<li>Green P car parks and current rates: <a href="https://parking.greenp.com/find-parking/">Green P (Toronto Parking Authority)</a>, fetched ${gpDate()}. Costs shown are estimates; rates posted at the car park apply.</li>`);
  if (gp) items.push(`<li>Off-street: <a href="${gp.url}">Green P Parking</a> (City of Toronto open data, as of ${gp.as_of}; the City no longer refreshes it${GP.list.length ? '; replaced on the map by the current Green P rates' : ''}) and <a href="${os.url}">OpenStreetMap</a> parking lots (as of ${os.as_of}, ODbL)${LOTS.sources.curated?.count ? `, plus ${LOTS.sources.curated.count} curated corrections` : ''}</li>`);
  $('sources').innerHTML = items.join('') + `<li class="muted">Curb data built ${META.built || ''}${LOTS.built ? ' · off-street data built ' + LOTS.built : ''}</li>`;
  const sel = $('fPermit');
  if (sel.options.length > 1) return;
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
window.__pf = { S, byId, state, freeUntil, refresh, map, LOTS, openLot, renderList, GP, openGreenp };
