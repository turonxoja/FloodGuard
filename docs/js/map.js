// MapLibre map: basemap, 3D terrain, all data layers, highlighting and camera helpers.
import * as maplibregl from '../lib/maplibre-gl.mjs';
import { BASEMAP, TERRAIN, VIEW, COLORS, CATEGORIES, DATA_DIR, LAYER_BY_ID } from './config.js';
import { el, escapeHtml, fmt, fmtSigned, bbox, polygonAround, isNarrow, toast } from './util.js';

export { maplibregl };

const OVERLAY_ORDER = ['sar_pre_vv', 'sar_post_vv', 'sar_diff_vv', 'flood_confidence', 'permanent_water', 'exposed_cropland'];
const OVERLAY_OPACITY = {
  sar_pre_vv: 0.95, sar_post_vv: 0.95, sar_diff_vv: 0.9,
  flood_confidence: 0.85, permanent_water: 0.9, exposed_cropland: 0.85,
};
const FADE_MS = 450;
// Layer types that MapLibre drapes onto 3D terrain via render-to-texture.
const DRAPED_TYPES = new Set(['raster', 'fill', 'line', 'hillshade', 'background']);

/** Sky / fog matching the dark UI (visible near the horizon at high pitch). */
const SKY = {
  'sky-color': '#0b1630',
  'horizon-color': '#1c2b4a',
  'fog-color': '#0b1220',
  'sky-horizon-blend': 0.6,
  'horizon-fog-blend': 0.7,
  'fog-ground-blend': 0.85,
  'atmosphere-blend': 0.4,
};

/** Base style shared by the main and the swipe-compare map. */
export function baseStyle() {
  const dem = { type: 'raster-dem', url: TERRAIN.url, encoding: TERRAIN.encoding, tileSize: TERRAIN.tileSize, maxzoom: TERRAIN.maxzoom, attribution: TERRAIN.attribution };
  return {
    version: 8,
    sources: {
      s2: { type: 'raster', tiles: BASEMAP.tiles, tileSize: BASEMAP.tileSize, maxzoom: BASEMAP.maxzoom, attribution: BASEMAP.attribution },
      'terrain-dem': { ...dem },
      'hillshade-dem': { ...dem },
    },
    sky: SKY,
    layers: [
      { id: 'background', type: 'background', paint: { 'background-color': '#0b1220' } },
      {
        id: 'basemap', type: 'raster', source: 's2',
        paint: { 'raster-saturation': -0.2, 'raster-brightness-max': 0.86, 'raster-contrast': 0.04, 'raster-fade-duration': 250 },
      },
      {
        id: 'hillshade', type: 'hillshade', source: 'hillshade-dem',
        paint: {
          'hillshade-exaggeration': 0.3,
          'hillshade-shadow-color': '#060a14',
          'hillshade-highlight-color': 'rgba(255,255,255,0.12)',
          'hillshade-accent-color': '#0b1220',
        },
      },
    ],
  };
}

const toBool = (v) => v === true || v === 1 || (typeof v === 'string' && ['true', '1', 'yes'].includes(v.toLowerCase()));

export class FloodMap extends EventTarget {
  constructor(container) {
    super();
    this.container = container;
    this.state = { visible: {}, sarFade: 0, basemap: 'satellite', terrainWanted: true, terrainOk: null, exaggeration: TERRAIN.defaultExaggeration };
    this.sublayers = {};      // logical id -> [{id, prop, value}]
    this.priorityById = new Map();
    this.markers = new Map();
    this.hoverId = null;
    this.selectedId = null;
    this.validationHighlight = null;
    this.bounds = VIEW.bounds;
  }

  /** Create the map. Resolves once the style is loaded. Throws if WebGL2 is unavailable. */
  init() {
    this.map = new maplibregl.Map({
      container: this.container,
      style: baseStyle(),
      bounds: VIEW.bounds,
      fitBoundsOptions: { padding: 40 },
      pitch: 45,
      bearing: VIEW.bearing,
      maxPitch: 80,
      attributionControl: false,
      hash: false,
      fadeDuration: 150,
      cancelPendingTileRequestsWhileZooming: true,
    });
    const m = this.map;
    // Bottom-right stack (top to bottom): scale, navigation, attribution. Full credits are on the About tab.
    m.addControl(new maplibregl.AttributionControl({
      compact: isNarrow(), // phones: collapsible (i) button; laptops/projectors: always visible
      customAttribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a> contributors · ESA WorldCover · JRC GSW',
    }), 'bottom-right');
    m.addControl(new maplibregl.NavigationControl({ visualizePitch: true, showZoom: true, showCompass: true }), 'bottom-right');
    m.addControl(new maplibregl.ScaleControl({ unit: 'metric', maxWidth: 100 }), 'bottom-right');

    if (isNarrow()) {
      // Compact attribution starts expanded; fold it on phones so it does not cover the map.
      setTimeout(() => {
        const a = this.container && document.getElementById(this.container)?.querySelector('.maplibregl-ctrl-attrib');
        a?.classList.remove('maplibregl-compact-show');
        a?.removeAttribute('open');
      }, 5000);
    }

    this.popup = new maplibregl.Popup({ closeButton: true, closeOnClick: false, maxWidth: '280px', offset: 12, className: 'fg-popup' });

    m.on('error', (e) => this._onError(e));
    window.addEventListener('resize', () => this.applyPadding());

    // Resolve as soon as the style is parsed ("style.load"), not on "load", which waits for
    // every basemap and terrain tile: data layers then appear without waiting for the network.
    return new Promise((resolve) => {
      const ready = () => {
        if (this._ready) return;
        this._ready = true;
        this.applyPadding(false);
        this._watchTerrain();
        resolve(this);
      };
      if (m.isStyleLoaded()) ready();
      else { m.once('style.load', ready); m.once('load', ready); }
    });
  }

  /* ------------------------------------------------------------------ errors and terrain */
  _onError(e) {
    const sid = e.sourceId || e.source?.id || '';
    const msg = e.error?.message || String(e.error || '');
    if (sid === 'terrain-dem' || sid === 'hillshade-dem' || /mapterhorn/i.test(msg)) {
      this._terrainErrors = (this._terrainErrors || 0) + 1;
      if (!this.state.terrainOk || this._terrainErrors > 12) this._failTerrain();
      return;
    }
    if (sid === 's2' || /maps\.eox\.at/i.test(msg)) {
      toast('Satellite basemap tiles could not be loaded (offline?). Data layers still work.', { kind: 'warn', once: 'basemap' });
      return;
    }
    if (sid.startsWith('ov-')) {
      toast(`Overlay ${sid.slice(3)} could not be loaded.`, { kind: 'warn', once: sid });
      return;
    }
    console.warn('[FloodGuard] map error', sid, msg);
  }

  /** Enable terrain only after the DEM TileJSON has loaded, so an offline demo stays flat but working. */
  _watchTerrain() {
    const started = performance.now();
    const tick = () => {
      if (this.state.terrainOk === false) return;
      const src = this.map.getSource('terrain-dem');
      if (src && Array.isArray(src.tiles) && src.tiles.length) {
        this.state.terrainOk = true;
        if (this.state.terrainWanted) this._applyTerrain();
        this._emit('terrain', { ok: true });
        return;
      }
      if (performance.now() - started > TERRAIN.metadataTimeoutMs) {
        this._failTerrain();
        return;
      }
      setTimeout(tick, 250);
    };
    tick();
  }

  _failTerrain() {
    if (this.state.terrainOk === false) return;
    this.state.terrainOk = false;
    try { this.map.setTerrain(null); } catch { /* ignore */ }
    try { this.map.setLayoutProperty('hillshade', 'visibility', 'none'); } catch { /* ignore */ }
    toast('3D terrain is unavailable (offline?). The map continues in flat mode.', { kind: 'warn', once: 'terrain' });
    this._emit('terrain', { ok: false });
  }

  _applyTerrain() {
    if (!this.state.terrainOk) return;
    const on = this.state.terrainWanted;
    this.map.setTerrain(on ? { source: 'terrain-dem', exaggeration: this.state.exaggeration } : null);
    this.map.setLayoutProperty('hillshade', 'visibility', on ? 'visible' : 'none');
    this._emit('terrain-change', { on, exaggeration: this.state.exaggeration });
  }

  setTerrainEnabled(on) {
    this.state.terrainWanted = !!on;
    this._applyTerrain();
  }

  setExaggeration(x) {
    this.state.exaggeration = Number(x);
    if (this.state.terrainOk && this.state.terrainWanted) {
      this.map.setTerrain({ source: 'terrain-dem', exaggeration: this.state.exaggeration });
      this._emit('terrain-change', { on: true, exaggeration: this.state.exaggeration });
    }
  }

  setBasemap(kind) {
    this.state.basemap = kind;
    const sat = kind === 'satellite';
    this.map.setLayoutProperty('basemap', 'visibility', sat ? 'visible' : 'none');
    this.map.setPaintProperty('hillshade', 'hillshade-exaggeration', sat ? 0.3 : 0.65);
    this._refreshDrape('hillshade-dem');
    this._emit('basemap', { kind });
  }

  /* ------------------------------------------------------------------ data layers */
  addData(data) {
    const m = this.map;
    this.data = data;
    const fc = (d) => d || { type: 'FeatureCollection', features: [] };
    this.bounds = bbox(data.aoi) || VIEW.bounds;

    // Raster overlays (all share one corner set)
    const coords = data.overlays?.coordinates;
    const ovLayers = new Map((data.overlays?.layers || []).map((l) => [l.id, l]));
    for (const id of OVERLAY_ORDER) {
      const def = ovLayers.get(id);
      if (!def || !coords || !data.overlayOk[id]) continue;
      m.addSource(`ov-${id}`, { type: 'image', url: DATA_DIR + def.file, coordinates: coords });
      this._addLayer(id, { id: `ov-${id}`, type: 'raster', source: `ov-${id}`, paint: { 'raster-fade-duration': 0, 'raster-resampling': 'linear' } },
        'raster-opacity', OVERLAY_OPACITY[id]);
    }

    // New flood polygons
    m.addSource('flood', { type: 'geojson', data: fc(data.flood), generateId: true });
    this._addLayer('new_flood', { id: 'flood-fill', type: 'fill', source: 'flood', paint: { 'fill-color': COLORS.flood } }, 'fill-opacity', 0.42);
    this._addLayer('new_flood', {
      id: 'flood-line', type: 'line', source: 'flood',
      paint: { 'line-color': COLORS.floodLine, 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 0.5, 13, 1.4, 16, 2.2] },
    }, 'line-opacity', 0.9);

    // AOI outline (dark casing keeps it readable on bright imagery)
    m.addSource('aoi', { type: 'geojson', data: fc(data.aoi) });
    this._addLayer('aoi', { id: 'aoi-casing', type: 'line', source: 'aoi', paint: { 'line-color': '#000', 'line-width': 4, 'line-blur': 2 } }, 'line-opacity', 0.35);
    this._addLayer('aoi', { id: 'aoi-line', type: 'line', source: 'aoi', paint: { 'line-color': COLORS.aoi, 'line-width': 1.6, 'line-dasharray': [3, 2] } }, 'line-opacity', 0.9);

    // Context roads (drivable, thin)
    m.addSource('roads', { type: 'geojson', data: fc(data.roads) });
    this._addLayer('roads', {
      id: 'roads-line', type: 'line', source: 'roads', layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': COLORS.roadContext, 'line-width': ['interpolate', ['linear'], ['zoom'], 9, 0.4, 12, 1, 15, 2.2] },
    }, 'line-opacity', 0.5);

    // Exposed roads: thick, coral; drivable solid, other dashed
    const xr = fc(data.exposedRoads);
    xr.features.forEach((f) => { f.properties = { ...f.properties, is_drivable: toBool(f.properties?.is_drivable) }; });
    m.addSource('xroads', { type: 'geojson', data: xr, generateId: true });
    const xw = (a, b, c) => ['interpolate', ['linear'], ['zoom'], 9, a, 12, b, 15, c];
    this._addLayer('exposed_roads', {
      id: 'xroads-casing', type: 'line', source: 'xroads', layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': '#1a0606', 'line-width': xw(3.2, 5.5, 9) },
    }, 'line-opacity', 0.55);
    this._addLayer('exposed_roads', {
      id: 'xroads-other', type: 'line', source: 'xroads', filter: ['!=', ['get', 'is_drivable'], true],
      layout: { 'line-join': 'round' },
      paint: { 'line-color': COLORS.roadExposedOther, 'line-width': xw(1.4, 2.6, 4.5), 'line-dasharray': [1.6, 1.1] },
    }, 'line-opacity', 1);
    this._addLayer('exposed_roads', {
      id: 'xroads-line', type: 'line', source: 'xroads', filter: ['==', ['get', 'is_drivable'], true],
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': COLORS.roadExposed, 'line-width': xw(2, 3.6, 6) },
    }, 'line-opacity', 1);

    // Validation points: colour by category; "Uncertain" is a hollow ring (shape, not only colour)
    m.addSource('validation', { type: 'geojson', data: fc(data.validation), generateId: true });
    const catColor = ['match', ['get', 'category'], ...CATEGORIES.flatMap((c) => [c.label, c.color]), '#ffffff'];
    const isUnc = ['==', ['get', 'category'], 'Uncertain cases'];
    const dim = ['boolean', ['feature-state', 'dim'], false];
    this._addLayer('validation', {
      id: 'val-circles', type: 'circle', source: 'validation',
      paint: {
        'circle-radius': ['interpolate', ['linear'], ['zoom'], 9, ['case', ['boolean', ['feature-state', 'hl'], false], 7.5, 5], 14, ['case', ['boolean', ['feature-state', 'hl'], false], 12, 8.5]],
        'circle-color': catColor,
        'circle-opacity': ['case', isUnc, 0, dim, 0.15, 1],
        'circle-stroke-color': ['case', isUnc, catColor, '#ffffff'],
        'circle-stroke-width': ['case', isUnc, 2.6, ['boolean', ['feature-state', 'hl'], false], 2.4, 1.4],
        'circle-stroke-opacity': ['case', dim, 0.2, 1],
        'circle-pitch-alignment': 'viewport',
      },
    }, null);

    // Priority locations: 3D hexagonal columns, height proportional to score
    this._buildPriority(data.priority);

    // Initial visibility
    for (const [id, def] of Object.entries(LAYER_BY_ID)) {
      if (this.sublayers[id]) this.setLayerVisible(id, def.visible, { fade: false });
    }
    this._wireInteraction();
  }

  _addLayer(logicalId, spec, prop, value) {
    this.map.addLayer({ ...spec, layout: { ...(spec.layout || {}), visibility: 'none' } });
    if (prop) this.map.setPaintProperty(spec.id, prop, 0);
    (this.sublayers[logicalId] ||= []).push({ id: spec.id, prop, value });
  }

  _buildPriority(fc) {
    const feats = (fc?.features || []).filter((f) => f.geometry?.type === 'Point');
    if (!feats.length) return;
    const scores = feats.map((f) => Number(f.properties?.score)).filter(Number.isFinite);
    const lo = scores.length ? Math.min(...scores) : 0;
    const hi = scores.length ? Math.max(...scores) : 1;
    const ranks = feats.map((f) => Number(f.properties?.priority_rank) || 0);
    const maxRank = Math.max(...ranks, 1);
    const columns = [], halos = [];
    feats.forEach((f, i) => {
      const p = { ...f.properties };
      const id = i + 1;
      const rank = Number(p.priority_rank) || id;
      const s = Number(p.score);
      // Normalise height on score when present, otherwise on rank (rank 1 tallest).
      const t = Number.isFinite(s) && hi > lo ? (s - lo) / (hi - lo) : 1 - (rank - 1) / Math.max(maxRank - 1, 1);
      const height = Math.round(350 + t * 2150);
      const c = f.geometry.coordinates;
      const props = { ...p, _id: id, _h: height, _rank: rank, _top: rank === 1 };
      columns.push({ type: 'Feature', id, properties: props, geometry: { type: 'Polygon', coordinates: [polygonAround(c, 280)] } });
      halos.push({ type: 'Feature', id, properties: props, geometry: { type: 'Polygon', coordinates: [polygonAround(c, 640, 36, 0)] } });
      this.priorityById.set(id, { ...props, lon: Number(p.lon ?? c[0]), lat: Number(p.lat ?? c[1]), coordinates: c });
    });
    const m = this.map;
    m.addSource('prio-cols', { type: 'geojson', data: { type: 'FeatureCollection', features: columns } });
    m.addSource('prio-halo', { type: 'geojson', data: { type: 'FeatureCollection', features: halos } });
    const st = (k) => ['boolean', ['feature-state', k], false];
    this._addLayer('priority', {
      id: 'prio-halo', type: 'fill', source: 'prio-halo',
      paint: { 'fill-color': ['case', st('selected'), COLORS.priorityHi, COLORS.priority] },
    }, 'fill-opacity', 0.16);
    this._addLayer('priority', {
      id: 'prio-ring', type: 'line', source: 'prio-halo',
      paint: { 'line-color': ['case', st('selected'), COLORS.priorityHi, COLORS.priority], 'line-width': ['case', st('selected'), 2.2, 1.2], 'line-dasharray': [2, 1.5] },
    }, 'line-opacity', 0.8);
    this._addLayer('priority', {
      id: 'prio-columns', type: 'fill-extrusion', source: 'prio-cols',
      paint: {
        'fill-extrusion-color': ['case', st('selected'), COLORS.priorityHi, st('hover'), '#f0abfc',
          maxRank > 1 ? ['interpolate', ['linear'], ['get', '_rank'], 1, COLORS.priority, maxRank, COLORS.priority2] : COLORS.priority],
        // Shrink columns when zooming in so a close-up never turns into a wall of colour.
        'fill-extrusion-height': ['interpolate', ['linear'], ['zoom'],
          10, ['get', '_h'], 12.5, ['*', ['get', '_h'], 0.45], 15, ['*', ['get', '_h'], 0.15]],
        'fill-extrusion-base': 0,
        'fill-extrusion-vertical-gradient': true,
      },
    }, 'fill-extrusion-opacity', 0.9);

    // Rank badges as HTML markers: no glyph server needed (works offline)
    for (const [id, p] of this.priorityById) {
      const btn = el('button', {
        class: `rank-marker${p._rank === 1 ? ' is-top' : ''}`, type: 'button',
        'aria-label': `Priority ${p._rank}: ${p.asset_type || 'location'} ${p.location_id || ''}`,
        title: `#${p._rank} · ${p.location_id || ''}`,
      }, String(p._rank));
      const node = el('div', { class: 'rank-pin' }, btn);
      node.style.zIndex = String(1000 - p._rank); // rank 1 is drawn on top
      btn.addEventListener('click', (ev) => { ev.stopPropagation(); this._emit('priority-click', { id }); });
      btn.addEventListener('mouseenter', () => this._emit('priority-hover', { id }));
      btn.addEventListener('mouseleave', () => this._emit('priority-hover', { id: null }));
      const marker = new maplibregl.Marker({ element: node, anchor: 'top', offset: [0, 6] }).setLngLat(p.coordinates);
      this.markers.set(id, marker);
    }
    // Declutter: in the dense NE cluster badges overlap at overview zooms. Keep the best-ranked
    // badge of each overlapping group (plus the selected/hovered one) and hide the rest.
    const schedule = () => {
      if (this._declutterRaf) return;
      this._declutterRaf = requestAnimationFrame(() => { this._declutterRaf = null; this._declutter(); });
    };
    this.map.on('move', schedule);
    this.map.on('resize', schedule);
    this.map.on('idle', schedule);
    this._scheduleDeclutter = schedule;
  }

  _declutter() {
    if (!this.state.visible.priority || !this.markers.size) return;
    const MIN = 22; // px between badge centres (badges are 24 px)
    const kept = [];
    const order = [...this.priorityById.entries()].sort((a, b) => {
      const pin = (id) => (id === this.selectedId || id === this.hoverId ? 0 : 1);
      return pin(a[0]) - pin(b[0]) || a[1]._rank - b[1]._rank;
    });
    for (const [id, p] of order) {
      const node = this.markers.get(id)?.getElement();
      if (!node) continue;
      // Use the badge's real screen box: map.project() ignores terrain height in 3D.
      const r = node.firstChild.getBoundingClientRect();
      const pt = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      const pinned = id === this.selectedId || id === this.hoverId;
      const clash = kept.some((q) => Math.abs(q.x - pt.x) < MIN && Math.abs(q.y - pt.y) < MIN);
      const show = pinned || !clash;
      node.classList.toggle('is-hidden', !show);
      if (show) kept.push(pt);
    }
  }

  /* ------------------------------------------------------------------ visibility */
  hasLayer(id) { return !!this.sublayers[id]; }
  isVisible(id) { return !!this.state.visible[id]; }

  /** Show / hide a logical layer, fading its opacity for a smooth story. */
  setLayerVisible(id, on, { fade = true, opacity } = {}) {
    const subs = this.sublayers[id];
    if (!subs) return;
    on = !!on;
    this.state.visible[id] = on;
    this._anim ||= {};
    if (this._anim[id]) cancelAnimationFrame(this._anim[id]);
    if (on) subs.forEach((s) => this.map.setLayoutProperty(s.id, 'visibility', 'visible'));
    const targets = subs.map((s) => (on ? this._targetOpacity(id, s, opacity) : 0));
    const finish = () => {
      subs.forEach((s, i) => { if (s.prop) this._setOpacity(s, targets[i]); });
      if (!on) subs.forEach((s) => this.map.setLayoutProperty(s.id, 'visibility', 'none'));
      this._anim[id] = null;
    };
    if (!fade) finish();
    else {
      // JS-driven fade: under 3D terrain, draped layers are cached as textures and MapLibre does
      // not re-drape them for paint-only transitions, so each frame sets the value and refreshes.
      const from = subs.map((s) => (s.prop ? Number(this.map.getPaintProperty(s.id, s.prop)) || 0 : 0));
      const t0 = performance.now();
      const step = () => {
        // performance.now(), not the rAF timestamp: on slow frames the latter can predate t0.
        const k = Math.min(1, Math.max(0, (performance.now() - t0) / FADE_MS));
        const e = k * k * (3 - 2 * k);
        if (k >= 1) { finish(); return; }
        subs.forEach((s, i) => { if (s.prop) this._setOpacity(s, from[i] + (targets[i] - from[i]) * e); });
        this._anim[id] = requestAnimationFrame(step);
      };
      this._anim[id] = requestAnimationFrame(step);
    }
    if (id === 'priority') this._toggleMarkers(on);
    this._emit('visibility', { id, on });
  }

  /** Set a sublayer's opacity immediately and make sure terrain draping picks it up. */
  _setOpacity(s, value) {
    this.map.setPaintProperty(s.id, `${s.prop}-transition`, { duration: 0, delay: 0 });
    this.map.setPaintProperty(s.id, s.prop, value);
    const layer = this.map.getLayer(s.id);
    if (layer && DRAPED_TYPES.has(layer.type)) this._refreshDrape(layer.source);
  }

  /**
   * Force MapLibre to re-render the terrain texture of one source. Its render-to-texture cache
   * is keyed on the source's feature-state revision (not on paint values), so bumping a dummy
   * feature state is a cheap, public-API way to invalidate it.
   */
  _refreshDrape(sourceId) {
    if (!sourceId || !this.map.getTerrain()) return;
    this._rttRev = (this._rttRev || 0) + 1;
    try { this.map.setFeatureState({ source: sourceId, id: 987654321 }, { rtt: this._rttRev }); } catch { /* ignore */ }
  }

  _targetOpacity(id, s, override) {
    if (id === 'sar_post_vv') return s.value * this.state.sarFade;
    return override ?? s.value;
  }

  _toggleMarkers(on) {
    for (const mk of this.markers.values()) {
      if (on) mk.addTo(this.map); else mk.remove();
    }
    if (on) this._scheduleDeclutter?.();
  }

  /** Crossfade pre -> post radar (t in 0..1). Post is drawn above pre with opacity t. */
  setSarFade(t) {
    this.state.sarFade = t;
    const s = this.sublayers.sar_post_vv?.[0];
    if (!s || !this.state.visible.sar_post_vv) return;
    // A running fade-in would overwrite the slider value when it finishes: stop it.
    if (this._anim?.sar_post_vv) { cancelAnimationFrame(this._anim.sar_post_vv); this._anim.sar_post_vv = null; }
    this._setOpacity(s, s.value * t);
  }

  /* ------------------------------------------------------------------ highlighting */
  setPriorityHover(id) {
    if (this.hoverId === id) return;
    if (this.hoverId != null) {
      this._fs('prio-cols', this.hoverId, { hover: false });
      this.markers.get(this.hoverId)?.getElement().firstChild.classList.remove('is-hover');
    }
    this.hoverId = id;
    if (id != null) {
      this._fs('prio-cols', id, { hover: true });
      this.markers.get(id)?.getElement().firstChild.classList.add('is-hover');
    }
    this._scheduleDeclutter?.();
  }

  setPrioritySelected(id) {
    if (this.selectedId != null) {
      this._fs('prio-cols', this.selectedId, { selected: false });
      this._fs('prio-halo', this.selectedId, { selected: false });
      this.markers.get(this.selectedId)?.getElement().firstChild.classList.remove('is-selected');
    }
    this.selectedId = id;
    if (id != null) {
      this._fs('prio-cols', id, { selected: true });
      this._fs('prio-halo', id, { selected: true });
      this.markers.get(id)?.getElement().firstChild.classList.add('is-selected');
    }
    this._scheduleDeclutter?.();
  }

  /** Dim all validation points except those of one category (null = reset). */
  highlightValidation(categoryLabel) {
    this.validationHighlight = categoryLabel;
    const feats = this.data?.validation?.features || [];
    feats.forEach((f, i) => {
      const match = categoryLabel && f.properties?.category === categoryLabel;
      this._fs('validation', i, { dim: !!categoryLabel && !match, hl: !!match });
    });
  }

  _fs(source, id, state) {
    try { this.map.setFeatureState({ source, id }, state); } catch { /* source may be missing */ }
  }

  /* ------------------------------------------------------------------ interaction */
  _wireInteraction() {
    const m = this.map;
    const hitLayers = ['prio-columns', 'val-circles', 'xroads-line', 'xroads-other', 'flood-fill'].filter((l) => m.getLayer(l));
    const query = (pt) => {
      const box = [[pt.x - 5, pt.y - 5], [pt.x + 5, pt.y + 5]];
      const visible = hitLayers.filter((l) => m.getLayoutProperty(l, 'visibility') === 'visible');
      return visible.length ? m.queryRenderedFeatures(box, { layers: visible }) : [];
    };
    m.on('mousemove', (e) => {
      const hits = query(e.point);
      m.getCanvas().style.cursor = hits.length ? 'pointer' : '';
      const col = hits.find((h) => h.layer.id === 'prio-columns');
      const id = col ? col.id ?? col.properties._id : null;
      if (id !== this._lastHover) {
        this._lastHover = id;
        this._emit('priority-hover', { id });
      }
    });
    m.getCanvas().addEventListener('mouseleave', () => {
      if (this._lastHover != null) { this._lastHover = null; this._emit('priority-hover', { id: null }); }
    });
    m.on('click', (e) => {
      const hits = query(e.point);
      if (!hits.length) { this.popup.remove(); return; }
      const order = ['prio-columns', 'val-circles', 'xroads-line', 'xroads-other', 'flood-fill'];
      hits.sort((a, b) => order.indexOf(a.layer.id) - order.indexOf(b.layer.id));
      const f = hits[0];
      if (f.layer.id === 'prio-columns') {
        this.popup.remove();
        this._emit('priority-click', { id: f.id ?? f.properties._id });
        return;
      }
      this.showPopup(f, e.lngLat);
    });
  }

  showPopup(f, lngLat) {
    const p = f.properties || {};
    let html = '';
    if (f.layer.id === 'val-circles') {
      const cat = CATEGORIES.find((c) => c.label === p.category);
      html = `<div class="pop-k"><i style="background:${cat?.color || '#fff'}"></i>Validation point</div>
        <div class="pop-t">${escapeHtml(p.point_id)}</div>
        <div class="pop-dl"><span>Category</span><span>${escapeHtml(p.category)}</span>
        <span>Reference label</span><span>${escapeHtml(p.suggested_label)}</span>
        <span>Map output</span><span>${escapeHtml(p.model_output)}</span>
        <span>Stratum</span><span>${escapeHtml(String(p.stratum ?? '–').replace(/_/g, ' '))}</span></div>`;
    } else if (f.layer.id.startsWith('xroads')) {
      const drv = p.is_drivable === true || p.is_drivable === 'true';
      html = `<div class="pop-k"><i style="background:${drv ? COLORS.roadExposed : COLORS.roadExposedOther}"></i>Potentially exposed road</div>
        <div class="pop-t">${escapeHtml(p.name || p.highway || 'Unnamed road')}</div>
        <div class="pop-dl"><span>Class</span><span>${escapeHtml(p.highway)}</span>
        <span>Drivable</span><span>${drv ? 'yes' : 'no'}</span>
        <span>Inside footprint</span><span>${fmt(p.exposed_km, 2)} km</span></div>
        <div class="pop-k" style="margin-top:6px">Indicative · OSM postdates 2020</div>`;
    } else if (f.layer.id === 'flood-fill') {
      html = `<div class="pop-k"><i style="background:${COLORS.flood}"></i>Likely new flood · 05 May 2020</div>
        <div class="pop-t">Patch ${escapeHtml(p.id ?? '')}</div>
        <div class="pop-dl"><span>Area</span><span>${fmt(p.area_ha, 1)} ha</span></div>`;
    }
    if (html) this.popup.setLngLat(lngLat).setHTML(html).addTo(this.map);
  }

  flyToValidationPoint(pointId) {
    const feats = this.data?.validation?.features || [];
    const i = feats.findIndex((f) => f.properties?.point_id === pointId);
    if (i < 0) return;
    const f = feats[i];
    this.map.flyTo({ center: f.geometry.coordinates, zoom: 13.5, pitch: 50, duration: 1800, essential: true });
    this.map.once('moveend', () => this.showPopup({ properties: f.properties, layer: { id: 'val-circles' } }, f.geometry.coordinates));
  }

  /* ------------------------------------------------------------------ camera */
  /** Padding that keeps the visual centre between the floating panels. */
  computePadding(extraRight = 0) {
    const gap = 16;
    if (isNarrow()) {
      const sheet = document.getElementById('info-panel')?.getBoundingClientRect().height || 0;
      const top = (document.getElementById('brand')?.getBoundingClientRect().bottom || 80) + gap;
      return { top, bottom: sheet + 70, left: 10, right: 10 };
    }
    const left = (document.getElementById('col-left')?.getBoundingClientRect().right || 316) + gap;
    const info = document.getElementById('info-panel')?.getBoundingClientRect();
    const right = (info ? window.innerWidth - info.left : 400) + gap + extraRight;
    // While the tour runs, keep targets clear of the caption card at the bottom.
    const tourExtra = document.body.classList.contains('is-touring') ? 170 : 0;
    return { top: 40, bottom: 90 + tourExtra, left, right };
  }

  applyPadding(animate = true) {
    if (!this.map) return;
    const padding = this.computePadding(this._extraRight || 0);
    if (animate) this.map.easeTo({ padding, duration: 300 });
    else this.map.setPadding(padding);
  }

  setExtraRightPadding(px) {
    this._extraRight = px;
  }

  /** Camera that frames the AOI at a 3D pitch. */
  aoiCamera({ pitch = VIEW.pitch, bearing = VIEW.bearing } = {}) {
    const cam = this.map.cameraForBounds(this.bounds, { padding: 20, pitch, bearing });
    return { ...(cam || {}), pitch, bearing };
  }

  flyHome({ duration = 2200 } = {}) {
    this.map.flyTo({ ...this.aoiCamera(), duration, essential: true, curve: 1.3 });
  }

  flyToPriority(id, { duration = 2600 } = {}) {
    const p = this.priorityById.get(id);
    if (!p) return;
    const bearing = this.map.getBearing();
    this.map.flyTo({
      center: p.coordinates, zoom: 13, pitch: 58, bearing: bearing + (bearing < -5 ? 12 : -12),
      duration, essential: true, curve: 1.4,
      padding: this.computePadding(isNarrow() ? 0 : 340),
    });
  }

  _emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); }
}
