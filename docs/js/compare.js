// Swipe compare: a second, non-interactive map showing the post-event radar, clipped to
// the right of a draggable handle and kept in sync with the main map's camera.
import { maplibregl, baseStyle } from './map.js';
import { DATA_DIR } from './config.js';
import { clamp, toast } from './util.js';

export class SwipeCompare {
  constructor(floodMap) {
    this.fm = floodMap;
    this.root = document.getElementById('compare');
    this.handle = document.getElementById('swipe');
    this.active = false;
    this.x = 0.5;
    this._sync = () => this._syncCamera();
    // Live inside the main map container, above its canvas but below its controls/markers layer.
    const container = floodMap.map.getContainer();
    container.insertBefore(this.root, container.querySelector('.maplibregl-control-container'));
    this._bindHandle();
  }

  get available() {
    const d = this.fm.data;
    return !!(d?.overlays?.coordinates && d.overlayOk?.sar_pre_vv && d.overlayOk?.sar_post_vv);
  }

  async enable() {
    if (this.active) return;
    if (!this.available) {
      toast('Swipe needs both pre- and post-event radar overlays.', { kind: 'warn' });
      return false;
    }
    this.active = true;
    this.root.hidden = false;
    this._prevVisible = { pre: this.fm.isVisible('sar_pre_vv'), post: this.fm.isVisible('sar_post_vv'), fade: this.fm.state.sarFade };
    // Main map shows "pre", the compare map shows "post".
    this.fm.setLayerVisible('sar_pre_vv', true);
    this.fm.setLayerVisible('sar_post_vv', false);
    this._buildMap();
    this._setX(this.x);
    this.fm.map.on('move', this._sync);
    return true;
  }

  disable() {
    if (!this.active) return;
    this.active = false;
    this.fm.map.off('move', this._sync);
    this.root.hidden = true;
    if (this.map) { this.map.remove(); this.map = null; }
    const p = this._prevVisible || {};
    this.fm.setLayerVisible('sar_pre_vv', !!p.pre);
    this.fm.setLayerVisible('sar_post_vv', !!p.post);
  }

  _buildMap() {
    const d = this.fm.data;
    const post = d.overlays.layers.find((l) => l.id === 'sar_post_vv');
    const style = baseStyle();
    style.sources.post = { type: 'image', url: DATA_DIR + post.file, coordinates: d.overlays.coordinates };
    style.sources.aoi = { type: 'geojson', data: d.aoi || { type: 'FeatureCollection', features: [] } };
    style.layers.push(
      { id: 'post', type: 'raster', source: 'post', paint: { 'raster-opacity': 0.95, 'raster-fade-duration': 0 } },
      { id: 'aoi-line', type: 'line', source: 'aoi', paint: { 'line-color': '#f8fafc', 'line-width': 1.6, 'line-dasharray': [3, 2], 'line-opacity': 0.9 } },
    );
    const main = this.fm.map;
    if (this.fm.state.basemap !== 'satellite') style.layers.find((l) => l.id === 'basemap').layout = { visibility: 'none' };
    // Terrain must be in the style from the start: with 8x exaggeration a flat compare map
    // would sit kilometres below the main map and the two halves would not line up.
    const terrain = main.getTerrain();
    if (terrain) style.terrain = { ...terrain };
    else style.layers.find((l) => l.id === 'hillshade').layout = { visibility: 'none' };
    this.map = new maplibregl.Map({
      container: 'compare-map',
      style,
      interactive: false,
      attributionControl: false,
      center: main.getCenter(), zoom: main.getZoom(), bearing: main.getBearing(), pitch: main.getPitch(),
      maxPitch: 85,
      centerClampedToGround: false, // follow the main map's centre elevation exactly
      fadeDuration: 0,
    });
    this.map.on('error', () => { /* tiles failing in the compare map are already reported by the main map */ });
    this.map.once('style.load', () => this._syncCamera());
  }

  /** Mirror camera and terrain of the main map (called on every main-map move). */
  _syncCamera() {
    if (!this.map) return;
    const m = this.fm.map;
    const t = m.getTerrain();
    const ct = this.map.getTerrain();
    if (this.map.isStyleLoaded() && (!!t !== !!ct || (t && ct && t.exaggeration !== ct.exaggeration))) {
      this.map.setTerrain(t ? { ...t } : null);
      this.map.setLayoutProperty('hillshade', 'visibility', t ? 'visible' : 'none');
    }
    this.map.jumpTo({
      center: m.getCenter(), zoom: m.getZoom(), bearing: m.getBearing(), pitch: m.getPitch(),
      padding: m.getPadding(), elevation: m.getCenterElevation(),
    });
  }

  _setX(x) {
    this.x = clamp(x, 0.02, 0.98);
    const px = `${(this.x * 100).toFixed(2)}%`;
    this.root.style.setProperty('--swipe-x', px);
    this.handle.setAttribute('aria-valuenow', String(Math.round(this.x * 100)));
  }

  _bindHandle() {
    let dragging = false;
    const move = (clientX) => this._setX(clientX / window.innerWidth);
    this.handle.addEventListener('pointerdown', (e) => {
      e.stopPropagation();
      dragging = true;
      this.handle.setPointerCapture(e.pointerId);
      move(e.clientX);
    });
    this.handle.addEventListener('pointermove', (e) => { if (dragging) move(e.clientX); });
    const end = () => { dragging = false; };
    this.handle.addEventListener('pointerup', end);
    this.handle.addEventListener('pointercancel', end);
    this.handle.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') e.stopPropagation(); // keep arrow keys from panning the map
      const step = e.shiftKey ? 0.1 : 0.03;
      if (e.key === 'ArrowLeft') { this._setX(this.x - step); e.preventDefault(); }
      if (e.key === 'ArrowRight') { this._setX(this.x + step); e.preventDefault(); }
      if (e.key === 'Home') { this._setX(0.02); e.preventDefault(); }
      if (e.key === 'End') { this._setX(0.98); e.preventDefault(); }
    });
  }

  /** Animate the handle (used by the tour). */
  animateTo(x, ms = 1200) {
    const from = this.x, t0 = performance.now();
    const step = () => {
      const k = Math.min(1, Math.max(0, (performance.now() - t0) / ms));
      const e = k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
      this._setX(from + (x - from) * e);
      if (k < 1 && this.active) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
}
