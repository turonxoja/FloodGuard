// Small DOM, formatting and geometry helpers shared by the viewer modules.

/** Create an element: el('div', {class: 'x', onclick: fn}, child, 'text'). */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'style' && typeof v === 'object') {
      for (const [prop, val] of Object.entries(v)) {
        if (prop.startsWith('--')) node.style.setProperty(prop, val);
        else node.style[prop] = val;
      }
    }
    else if (k === 'html') node.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (k === 'dataset') Object.assign(node.dataset, v);
    else node.setAttribute(k, v === true ? '' : v);
  }
  for (const c of children.flat()) {
    if (c === undefined || c === null || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

/** SVG <use> icon from the sprite in index.html. */
export function icon(name, cls = 'icon') {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', cls);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', `#i-${name}`);
  svg.append(use);
  return svg;
}

export const escapeHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[c]));

const nf = (d) => new Intl.NumberFormat('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
/** Format a number with thousands separators; returns an en dash for missing values. */
export function fmt(v, digits = 0) {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '–';
  return nf(digits).format(Number(v));
}
/** Signed number, e.g. "−3.2" with a real minus sign. */
export function fmtSigned(v, digits = 1) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '–';
  const n = Number(v);
  const s = nf(digits).format(Math.abs(n));
  return n < 0 ? `−${s}` : n > 0 ? `+${s}` : s;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** "2020-05-05" -> "05 May 2020" (or "05 May" with short=true). Parsed as plain text, no timezone shifts. */
export function fmtDate(iso, short = false) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  if (!m) return iso ? String(iso) : '–';
  const d = `${m[3]} ${MONTHS[Number(m[2]) - 1]}`;
  return short ? d : `${d} ${m[1]}`;
}
/** Whole days between two ISO dates. */
export function daysBetween(a, b) {
  const pa = Date.parse(`${a}T00:00:00Z`), pb = Date.parse(`${b}T00:00:00Z`);
  return Number.isFinite(pa) && Number.isFinite(pb) ? Math.round((pb - pa) / 86400000) : null;
}

/** "speckle_filter" -> "Speckle filter". */
export const humanize = (k) => String(k).replace(/_/g, ' ').replace(/\b(db|ha|km|aoi|sar|crs|osm|jrc|vv|vh)\b/gi, (w) => w.toUpperCase())
  .replace(/^./, (c) => c.toUpperCase());

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export const clamp = (v, a, b) => Math.min(b, Math.max(a, v));

/* ------------------------------------------------------------------ toasts */
const shownOnce = new Set();
/** Show a short, non-blocking message. `once` keys de-duplicate repeated warnings. */
export function toast(message, { kind = 'info', timeout = 5200, once } = {}) {
  if (once) {
    if (shownOnce.has(once)) return;
    shownOnce.add(once);
  }
  const host = document.getElementById('toasts');
  if (!host) return;
  const t = el('div', { class: `toast${kind === 'warn' ? ' is-warn' : ''}`, role: kind === 'warn' ? 'alert' : 'status' },
    icon(kind === 'warn' ? 'info' : 'check'), el('span', {}, message));
  host.append(t);
  setTimeout(() => {
    t.classList.add('is-out');
    setTimeout(() => t.remove(), 260);
  }, timeout);
}

/** Copy text to the clipboard (with a fallback for non-secure contexts). */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = el('textarea', { style: { position: 'fixed', opacity: '0' } });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

/* ------------------------------------------------------------------ geometry */
const R = 6378137;
const rad = (d) => (d * Math.PI) / 180;
function ringArea(ring) {
  // Spherical excess approximation (same as Turf/Mapbox geojson-area).
  let area = 0;
  for (let i = 0, n = ring.length; i < n; i++) {
    const [x1, y1] = ring[i];
    const [x2, y2] = ring[(i + 1) % n];
    area += rad(x2 - x1) * (2 + Math.sin(rad(y1)) + Math.sin(rad(y2)));
  }
  return Math.abs((area * R * R) / 2);
}
/** Approximate geodesic area (m²) of a GeoJSON FeatureCollection of polygons. */
export function geojsonArea(fc) {
  let total = 0;
  for (const f of fc?.features || []) {
    const g = f.geometry;
    if (!g) continue;
    const polys = g.type === 'Polygon' ? [g.coordinates] : g.type === 'MultiPolygon' ? g.coordinates : [];
    for (const p of polys) p.forEach((ring, i) => { total += (i === 0 ? 1 : -1) * ringArea(ring); });
  }
  return total;
}

/** Bounding box [[w,s],[e,n]] of any GeoJSON FeatureCollection. */
export function bbox(fc) {
  let w = Infinity, s = Infinity, e = -Infinity, n = -Infinity;
  const visit = (c) => {
    if (typeof c[0] === 'number') {
      if (c[0] < w) w = c[0];
      if (c[0] > e) e = c[0];
      if (c[1] < s) s = c[1];
      if (c[1] > n) n = c[1];
    } else c.forEach(visit);
  };
  for (const f of fc?.features || []) if (f.geometry) visit(f.geometry.coordinates);
  return Number.isFinite(w) ? [[w, s], [e, n]] : null;
}

/** Regular polygon (default hexagon) of radius r metres around [lon, lat]. */
export function polygonAround([lon, lat], r, sides = 6, rotationDeg = 30) {
  const dLat = r / 111320;
  const dLon = r / (111320 * Math.cos(rad(lat)));
  const ring = [];
  for (let i = 0; i < sides; i++) {
    const a = rad(rotationDeg + (360 / sides) * i);
    ring.push([lon + dLon * Math.cos(a), lat + dLat * Math.sin(a)]);
  }
  ring.push(ring[0]);
  return ring;
}

export const prefersReducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
export const isNarrow = () => window.matchMedia('(max-width: 900px)').matches;
