// Sensitivity mini-chart: flooded area vs change threshold, one line per water threshold.
// Inline SVG, no chart library. Hover shows a crosshair with the values; a table view
// is provided below the chart for accessibility.
import { el, fmt, fmtSigned } from './util.js';

const NS = 'http://www.w3.org/2000/svg';
const RAMP = ['#67e8f9', '#22d3ee', '#0891b2', '#0e7490'];

function s(tag, attrs = {}, text) {
  const n = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== undefined && v !== null) n.setAttribute(k, v);
  if (text !== undefined) n.textContent = text;
  return n;
}

function niceTicks(lo, hi, count = 4) {
  const span = hi - lo || 1;
  const step0 = span / count;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= step0) || step0;
  const start = Math.floor(lo / step) * step;
  const ticks = [];
  for (let v = start; v <= hi + step * 0.5; v += step) ticks.push(+v.toFixed(6));
  return ticks;
}

/**
 * @param {Array<{t_diff_db:number,t_water_db:number|null,flood_ha:number}>} rows
 * @param {{t_diff?:number, t_water?:number}} chosen
 */
export function sensitivityChart(rows, chosen = {}) {
  const data = (rows || []).filter((r) => Number.isFinite(Number(r.t_diff_db)) && Number.isFinite(Number(r.flood_ha)))
    .map((r) => ({ x: Number(r.t_diff_db), w: r.t_water_db === null || r.t_water_db === undefined ? null : Number(r.t_water_db), y: Number(r.flood_ha) }));
  const wrap = el('div', { class: 'chart chart-wrap' });
  if (data.length < 2) {
    wrap.append(el('div', { class: 'empty' }, 'Sensitivity table not available yet.'));
    return wrap;
  }

  const groups = new Map();
  for (const d of data) {
    const k = d.w === null ? 'all' : String(d.w);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(d);
  }
  // Order series from the loosest (highest) to the strictest water threshold.
  const keys = [...groups.keys()].sort((a, b) => (a === 'all' ? 0 : Number(b) - Number(a)));
  keys.forEach((k) => groups.get(k).sort((a, b) => a.x - b.x));
  const xs = [...new Set(data.map((d) => d.x))].sort((a, b) => a - b);

  const W = 340, H = 196, m = { l: 46, r: 64, t: 14, b: 34 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const xMin = xs[0], xMax = xs[xs.length - 1];
  const yMax = Math.max(...data.map((d) => d.y)) * 1.08 || 1;
  const X = (v) => m.l + ((v - xMin) / (xMax - xMin || 1)) * iw;
  const Y = (v) => m.t + ih - (v / yMax) * ih;
  const color = (i) => (keys.length === 1 ? '#22d3ee' : RAMP[Math.min(i, RAMP.length - 1)]);

  const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Line chart: flooded area in hectares against the change threshold in dB, one line per water threshold.' });
  const grid = s('g', { class: 'grid' });
  const axis = s('g', { class: 'axis' });
  for (const t of niceTicks(0, yMax, 4)) {
    if (t > yMax) continue;
    grid.append(s('line', { x1: m.l, x2: m.l + iw, y1: Y(t), y2: Y(t) }));
    axis.append(s('text', { x: m.l - 6, y: Y(t) + 3.5, 'text-anchor': 'end' }, t >= 1000 ? `${fmt(t / 1000, t % 1000 ? 1 : 0)}k` : fmt(t)));
  }
  for (const x of xs) {
    axis.append(s('text', { x: X(x), y: m.t + ih + 14, 'text-anchor': 'middle' }, fmtSigned(x, Number.isInteger(x) ? 0 : 1).replace('+', '')));
  }
  axis.append(s('text', { class: 'axis-title', x: m.l + iw / 2, y: H - 3, 'text-anchor': 'middle' }, 'Change threshold T_diff (dB) · stricter ←'));
  axis.append(s('text', { class: 'axis-title', x: 10, y: m.t + ih / 2, 'text-anchor': 'middle', transform: `rotate(-90 10 ${m.t + ih / 2})` }, 'Flooded area (ha)'));
  svg.append(grid, axis);

  const series = s('g', { class: 'series' });
  keys.forEach((k, i) => {
    const pts = groups.get(k);
    const d = pts.map((p, j) => `${j ? 'L' : 'M'}${X(p.x).toFixed(1)},${Y(p.y).toFixed(1)}`).join('');
    series.append(s('path', { d, stroke: color(i) }));
    const last = pts[pts.length - 1];
    if (keys.length > 1) {
      series.append(s('text', { class: 'series-label', x: X(last.x) + 6, y: Y(last.y) + 3.5 }, `${fmtSigned(Number(k), 1)} dB`));
    }
  });
  svg.append(series);

  // Chosen parameter combination
  const cw = chosen.t_water;
  const chosenPt = data.find((d) => Math.abs(d.x - chosen.t_diff) < 1e-6 && (d.w === null || cw === undefined || cw === null || Math.abs(d.w - cw) < 1e-6));
  if (chosenPt) {
    const cx = X(chosenPt.x), cy = Y(chosenPt.y);
    svg.append(s('line', { x1: cx, x2: cx, y1: m.t, y2: m.t + ih, stroke: 'rgba(255,255,255,.35)', 'stroke-dasharray': '2 3' }));
    svg.append(s('circle', { class: 'chosen-ring', cx, cy, r: 6.5 }));
    svg.append(s('circle', { cx, cy, r: 3, fill: '#fff' }));
  }
  // Hover crosshair + tooltip
  const hover = s('g', { class: 'hover', visibility: 'hidden' });
  const vline = s('line', { class: 'crosshair', y1: m.t, y2: m.t + ih });
  hover.append(vline);
  const dots = keys.map((_, i) => { const c = s('circle', { r: 4, fill: color(i), stroke: '#0d1424', 'stroke-width': 2 }); hover.append(c); return c; });
  svg.append(hover);
  const hit = s('rect', { x: m.l, y: m.t, width: iw, height: ih, fill: 'transparent' });
  svg.append(hit);
  const tip = el('div', { class: 'chart-tip', hidden: true });

  const showAt = (clientX) => {
    const r = svg.getBoundingClientRect();
    const vx = ((clientX - r.left) / r.width) * W;
    let best = xs[0];
    for (const x of xs) if (Math.abs(X(x) - vx) < Math.abs(X(best) - vx)) best = x;
    vline.setAttribute('x1', X(best)); vline.setAttribute('x2', X(best));
    const lines = [];
    keys.forEach((k, i) => {
      const p = groups.get(k).find((q) => q.x === best);
      if (p) { dots[i].setAttribute('cx', X(p.x)); dots[i].setAttribute('cy', Y(p.y)); dots[i].setAttribute('visibility', 'visible'); }
      else dots[i].setAttribute('visibility', 'hidden');
      if (p) lines.push(`${k === 'all' ? 'Flooded' : `T_water ${fmtSigned(Number(k), 1)} dB`}: <b>${fmt(p.y)} ha</b>`);
    });
    hover.setAttribute('visibility', 'visible');
    tip.innerHTML = `<div>T_diff <b>${fmtSigned(best, 1)} dB</b></div>${lines.map((l) => `<div>${l}</div>`).join('')}`;
    tip.hidden = false;
    tip.style.left = `${(X(best) / W) * r.width}px`;
    tip.style.top = `${(m.t / H) * r.height}px`;
  };
  hit.addEventListener('pointermove', (e) => showAt(e.clientX));
  hit.addEventListener('pointerleave', () => { hover.setAttribute('visibility', 'hidden'); tip.hidden = true; });

  wrap.append(svg, tip);
  if (chosenPt) {
    wrap.append(el('p', { class: 'chart-note' }, el('span', { class: 'chart-ring', 'aria-hidden': 'true' }),
      `Chosen: T_diff ${fmtSigned(chosenPt.x, 1)} dB${chosenPt.w !== null ? `, T_water ${fmtSigned(chosenPt.w, 1)} dB` : ''} → `,
      el('b', {}, `${fmt(chosenPt.y)} ha`), ' in this run'));
  }

  if (keys.length > 1) {
    wrap.append(el('div', { class: 'chart-legend' },
      ...keys.map((k, i) => el('span', {}, el('i', { style: { background: color(i) } }), `T_water ${fmtSigned(Number(k), 1)} dB`))));
  }

  // Table view (accessibility / exact values)
  const table = el('table', { class: 'params', style: { marginTop: '6px' } },
    el('thead', {}, el('tr', {}, el('th', {}, 'T_diff'), ...keys.map((k) => el('td', { style: { textAlign: 'right', fontWeight: 500, color: 'var(--text-3)' } }, k === 'all' ? 'ha' : `T_w ${fmtSigned(Number(k), 1)}`)))),
    el('tbody', {}, ...xs.map((x) => el('tr', {},
      el('th', {}, `${fmtSigned(x, 1)} dB`),
      ...keys.map((k) => { const p = groups.get(k).find((q) => q.x === x); return el('td', {}, p ? fmt(p.y) : '–'); })))));
  wrap.append(el('details', { class: 'disclosure', style: { marginTop: '10px' } },
    el('summary', {}, 'Table view', el('span', { class: 'row-meta' }, 'hectares')), el('div', { class: 'disclosure-body' }, table)));
  return wrap;
}
