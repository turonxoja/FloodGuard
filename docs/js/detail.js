// Detail card for one priority location: rank, reason, SAR evidence and coordinates.
import { el, icon, fmt, fmtSigned, copyText, toast } from './util.js';
import { COLORS } from './config.js';

const card = () => document.getElementById('detail-card');

function evidenceRow(label, value, { kind }) {
  const v = Number(value);
  const ok = Number.isFinite(v);
  const bar = el('span', { class: 'ev-bar', 'aria-hidden': 'true' });
  if (ok && kind === 'level') {
    // backscatter level on a −25 … 0 dB scale
    const w = Math.max(0, Math.min(1, (v + 25) / 25)) * 100;
    bar.append(el('i', { style: { left: '0', width: `${w}%`, background: 'linear-gradient(90deg,#3f3f46,#e4e4e7)' } }));
  } else if (ok && kind === 'change') {
    // change on a ±10 dB scale around a centred zero line; decrease = blue (candidate water)
    const w = Math.min(Math.abs(v), 10) / 10 * 50;
    bar.append(el('i', { style: v < 0 ? { right: '50%', width: `${w}%`, background: COLORS.diffDec } : { left: '50%', width: `${w}%`, background: COLORS.diffInc } }));
    bar.append(el('span', { class: 'zero', style: { left: '50%' } }));
  }
  return [el('span', { class: 'ev-k' }, label), bar, el('span', { class: 'ev-v' }, ok ? `${kind === 'change' ? fmtSigned(v, 1) : fmtSigned(v, 1).replace('+', '')} dB` : '–')];
}

/** Render and show the card for a priority feature (properties from FloodMap.priorityById). */
export function openDetail(p, { onClose } = {}) {
  const c = card();
  const lat = Number(p.lat), lon = Number(p.lon);
  const coordText = Number.isFinite(lat) && Number.isFinite(lon) ? `${lat.toFixed(5)}, ${lon.toFixed(5)}` : '–';
  const conf = String(p.confidence || '').toLowerCase();
  const close = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Close details (Esc)' }, icon('close'));
  close.addEventListener('click', () => { closeDetail(); onClose?.(); });

  const copyBtn = el('button', { class: 'icon-btn', type: 'button', 'aria-label': 'Copy coordinates', title: 'Copy lat, lon' }, icon('copy'));
  copyBtn.addEventListener('click', async () => {
    const ok = await copyText(coordText);
    copyBtn.replaceChildren(icon(ok ? 'check' : 'copy'));
    toast(ok ? `Copied ${coordText}` : 'Copy failed: select the text instead', { kind: ok ? 'info' : 'warn', timeout: 2200 });
    setTimeout(() => copyBtn.replaceChildren(icon('copy')), 1600);
  });

  const hasEvidence = ['pre_vv', 'post_vv', 'd_vv', 'd_vh'].some((k) => Number.isFinite(Number(p[k])));
  c.replaceChildren(
    el('div', { class: 'd-head' },
      el('div', { class: 'd-rank', 'aria-label': `Rank ${p._rank}` }, el('span', {}, el('small', {}, 'RANK'), String(p._rank))),
      el('div', {}, el('h2', { class: 'd-title', id: 'detail-title' }, String(p.asset_type || 'Location').replace(/_/g, ' ')),
        el('div', { class: 'd-id' }, p.location_id || '')),
      close),
    el('p', { class: 'd-reason' }, p.priority_reason || 'No reason given.'),
    el('div', { class: 'd-tags' },
      conf ? el('span', { class: `conf conf-${conf}` }, `${conf} confidence`) : '',
      Number.isFinite(Number(p.score)) ? el('span', { class: 'tag tag-accent' }, `score ${fmt(p.score, 2)}`) : '',
      el('span', { class: 'tag' }, 'potentially exposed')),
    hasEvidence ? el('div', { class: 'd-section' },
      el('div', { class: 'section-title' }, 'Sentinel-1 evidence', el('span', { class: 'row-meta' }, 'dB')),
      el('div', { class: 'ev' },
        ...evidenceRow('Pre VV', p.pre_vv, { kind: 'level' }),
        ...evidenceRow('Post VV', p.post_vv, { kind: 'level' }),
        ...evidenceRow('ΔVV', p.d_vv, { kind: 'change' }),
        ...evidenceRow('ΔVH', p.d_vh, { kind: 'change' }))) : '',
    el('div', { class: 'd-section' },
      el('div', { class: 'section-title' }, 'Location', el('span', { class: 'row-meta' }, 'WGS 84 · lat, lon')),
      el('div', { class: 'coords' }, el('span', { class: 'tnum' }, coordText), copyBtn),
      p.notes ? el('p', { class: 'd-notes' }, p.notes) : '',
      Number.isFinite(lat) && Number.isFinite(lon)
        ? el('div', { class: 'd-links' }, el('a', { href: `https://www.openstreetmap.org/?mlat=${lat.toFixed(5)}&mlon=${lon.toFixed(5)}#map=15/${lat.toFixed(5)}/${lon.toFixed(5)}`, target: '_blank', rel: 'noopener' }, icon('external'), 'Open in OpenStreetMap'))
        : ''),
  );
  c.hidden = false;
  c.style.animation = 'none';
  void c.offsetWidth; // restart the entrance animation
  c.style.animation = '';
}

export function closeDetail() {
  const c = card();
  if (c) c.hidden = true;
}

export const isDetailOpen = () => !card()?.hidden;
