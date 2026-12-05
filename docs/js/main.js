// FloodGuard viewer bootstrap: loads data and map in parallel, then wires the panels,
// the swipe compare, the guided tour and keyboard shortcuts together.
import { FloodMap, maplibregl } from './map.js';
import { loadAll } from './data.js';
import { SwipeCompare } from './compare.js';
import { Tour } from './tour.js';
import { openDetail, closeDetail, isDetailOpen } from './detail.js';
import {
  renderBrand, buildLayersPanel, bindSceneControls, initTabs, selectTab, initChrome, setCollapsed,
  renderImpact, renderMethod, renderValidation, renderPriority, renderAbout, pulseKpis, initRange, refreshRange,
} from './panels.js';
import { toast, el, isNarrow } from './util.js';
import { TERRAIN } from './config.js';

const $ = (id) => document.getElementById(id);
const setLoader = (text) => { const n = $('loader-text'); if (n) n.textContent = text; };

function fatal(title, message) {
  const box = $('fatal');
  box.replaceChildren(el('h2', {}, title), el('p', {}, message));
  box.hidden = false;
}

async function main() {
  const fm = new FloodMap('map');
  setLoader('Loading map and flood layers…');
  const dataP = loadAll();
  let mapOk = true;
  try {
    await fm.init();
  } catch (err) {
    mapOk = false;
    console.error('[FloodGuard] map initialisation failed', err);
    fatal('3D map unavailable', 'This browser could not start WebGL2, which the 3D map needs. The analysis panels still show all results. Try a recent Chrome, Edge or Firefox with hardware acceleration enabled.');
  }
  const data = await dataP;

  // ---------------------------------------------------------------- header, mock badge, missing files
  const M = data.metrics;
  renderBrand(M);
  if (M?.is_mock) {
    $('mock-badge').hidden = false;
    document.body.classList.add('is-mock');
    document.title = `[MOCK] ${document.title}`;
  }
  if (data.missing.length) {
    toast(`Some data files are missing: ${data.missing.join(', ')}. The viewer shows what is available.`, { kind: 'warn', timeout: 8000, once: 'missing' });
  }

  initTabs(onTabChange);
  if (!mapOk) {
    // Panels-only mode: render what does not need the map.
    const stub = { priorityById: new Map(), hasLayer: () => false, isVisible: () => false, setLayerVisible() {}, highlightValidation() {}, flyToValidationPoint() {} };
    renderImpact(data, stub);
    renderMethod(data);
    renderValidation(data, stub);
    renderPriority(data, stub);
    renderAbout(data, {});
    document.body.classList.remove('is-loading');
    return;
  }

  setLoader('Building layers…');
  fm.addData(data);
  const version = maplibregl.getVersion?.() || '';

  // ---------------------------------------------------------------- panels
  buildLayersPanel(fm, data);
  bindSceneControls(fm);
  initChrome(fm);
  renderImpact(data, fm);
  renderMethod(data);
  renderValidation(data, fm);
  renderAbout(data, { version });

  // Priority selection / hover, synced between list, columns and markers
  let selectedId = null;
  const listNodes = renderPriority(data, fm, {
    onSelect: (id) => selectPriority(id, { fly: true }),
    onHover: (id) => hoverPriority(id),
  });
  function hoverPriority(id) {
    fm.setPriorityHover(id);
    Object.entries(listNodes).forEach(([k, n]) => n.classList.toggle('is-hover', Number(k) === id));
  }
  function selectPriority(id, { fly = true, duration } = {}) {
    const p = fm.priorityById.get(id);
    if (!p) return;
    selectedId = id;
    if (!fm.isVisible('priority')) fm.setLayerVisible('priority', true);
    fm.setPrioritySelected(id);
    Object.entries(listNodes).forEach(([k, n]) => n.setAttribute('aria-current', String(Number(k) === id)));
    listNodes[id]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    openDetail(p, { onClose: deselectPriority });
    if (fly) fm.flyToPriority(id, duration ? { duration } : undefined);
  }
  function deselectPriority() {
    if (selectedId == null) return;
    selectedId = null;
    closeDetail();
    fm.setPrioritySelected(null);
    Object.values(listNodes).forEach((n) => n.setAttribute('aria-current', 'false'));
    fm.applyPadding();
  }
  fm.addEventListener('priority-click', (e) => {
    if (tour.active) tour.pause();
    if (!isNarrow()) selectTab('priority');
    selectPriority(e.detail.id, { fly: true });
  });
  fm.addEventListener('priority-hover', (e) => hoverPriority(e.detail.id));

  // ---------------------------------------------------------------- SAR crossfade scrubber
  const fade = $('sar-fade');
  initRange(fade);
  const setFade = (t, { fromUser = false } = {}) => {
    const v = Math.round(t * 100);
    if (Number(fade.value) !== v) { fade.value = String(v); refreshRange(fade); }
    fade.setAttribute('aria-valuetext', v === 0 ? 'Pre-event radar' : v === 100 ? 'Post-event radar' : `${v}% post-event`);
    fm.setSarFade(t); // first, so a layer switched on below fades in to the new value
    if (fromUser) {
      if (!fm.isVisible('sar_pre_vv') && fm.hasLayer('sar_pre_vv')) fm.setLayerVisible('sar_pre_vv', true);
      if (!fm.isVisible('sar_post_vv') && fm.hasLayer('sar_post_vv')) fm.setLayerVisible('sar_post_vv', true);
    }
  };
  fade.addEventListener('input', () => setFade(Number(fade.value) / 100, { fromUser: true }));
  if (!fm.hasLayer('sar_pre_vv') || !fm.hasLayer('sar_post_vv')) {
    fade.disabled = true;
    $('swipe-btn').disabled = true;
  }

  // ---------------------------------------------------------------- swipe compare
  const compare = new SwipeCompare(fm);
  const swipeBtn = $('swipe-btn');
  async function toggleSwipe(force) {
    const on = force ?? !compare.active;
    if (on) {
      const ok = await compare.enable();
      if (ok === false) return;
      swipeBtn.setAttribute('aria-pressed', 'true');
      $('scrubber').classList.add('is-swipe');
      document.body.classList.add('is-swipe');
      toast('Swipe mode: drag the handle (or use ← →). Esc to exit.', { timeout: 3500 });
    } else {
      compare.disable();
      swipeBtn.setAttribute('aria-pressed', 'false');
      $('scrubber').classList.remove('is-swipe');
      document.body.classList.remove('is-swipe');
    }
  }
  swipeBtn.addEventListener('click', () => toggleSwipe());

  // ---------------------------------------------------------------- tabs -> helpful layer defaults
  function onTabChange(name) {
    if (!mapOk) return;
    if (name === 'validation' && fm.hasLayer('validation') && !fm.isVisible('validation')) fm.setLayerVisible('validation', true);
    if (name === 'priority' && fm.hasLayer('priority') && !fm.isVisible('priority')) fm.setLayerVisible('priority', true);
  }

  // ---------------------------------------------------------------- tour
  const tour = new Tour({
    fm, compare, data,
    ui: {
      selectTab: (t) => selectTab(t),
      pulseKpis,
      setFade: (t) => setFade(t),
      selectPriority: (id, opts) => selectPriority(id, opts),
      closeDetail: () => deselectPriority(),
      exitSwipe: () => toggleSwipe(false),
      setTerrainUi: () => {
        if (fm.state.terrainOk) {
          if (!fm.state.terrainWanted) fm.setTerrainEnabled(true);
          if (fm.state.exaggeration !== TERRAIN.defaultExaggeration) fm.setExaggeration(TERRAIN.defaultExaggeration);
        }
      },
      onTourEnd: (finished) => {
        fm.applyPadding();
        $('tour-btn').focus({ preventScroll: true });
        if (finished) toast('Tour finished. Explore the layers, or click any column for details.', { timeout: 4500 });
      },
    },
  });
  const tourBtn = $('tour-btn');
  tourBtn.disabled = false;
  tourBtn.addEventListener('click', () => (tour.active ? tour.stop() : tour.start()));
  $('home-btn').addEventListener('click', () => { deselectPriority(); fm.flyHome(); });

  // ---------------------------------------------------------------- keyboard
  document.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
    const tgt = e.target;
    const typing = tgt instanceof HTMLElement && (tgt.matches('input, textarea, select, [contenteditable], [role="slider"]') || tgt.closest('.carousel'));
    if (e.key === 'Escape') {
      if (tour.active) { tour.stop(); return; }
      if (isDetailOpen()) { deselectPriority(); return; }
      if (compare.active) { toggleSwipe(false); return; }
      if (document.body.classList.contains('layers-open')) { $('layers-fab').click(); return; }
      fm.popup.remove();
      return;
    }
    if (typing) return;
    if (tour.active) {
      if (e.key === ' ') { e.preventDefault(); tour.togglePause(); return; }
      if (e.key === 'ArrowRight') { e.preventDefault(); tour.go(tour.index + 1); return; }
      if (e.key === 'ArrowLeft') { e.preventDefault(); tour.go(tour.index - 1); return; }
    }
    if (tgt instanceof HTMLElement && tgt.closest('[role="tablist"]') && e.key.startsWith('Arrow')) return;
    const key = e.key.toLowerCase();
    if (key === 't') { tour.active ? tour.stop() : tour.start(); }
    else if (key === 'h') { deselectPriority(); fm.flyHome(); }
    else if (key === 's' && !swipeBtn.disabled) toggleSwipe();
    else if (key === 'l') setCollapsed('layers-panel', !$('layers-panel').classList.contains('is-collapsed'));
    else if (key === 'p') setCollapsed('info-panel', !$('info-panel').classList.contains('is-collapsed'));
    else if (['1', '2', '3', '4', '5'].includes(key)) selectTab(['impact', 'method', 'validation', 'priority', 'about'][Number(key) - 1], { focus: false });
  });

  // ---------------------------------------------------------------- intro camera
  document.body.classList.remove('is-loading');
  setTimeout(() => fm.flyHome({ duration: 2600 }), 250);
  // Expose for debugging in the console (not used by the app itself).
  window.floodguard = { fm, data, tour, compare };
}

main().catch((err) => {
  console.error('[FloodGuard] fatal', err);
  document.body.classList.remove('is-loading');
  fatal('Something went wrong', `The viewer could not start: ${err?.message || err}. Check that the page is served over http(s) (not file://) and that docs/data/ exists.`);
});
