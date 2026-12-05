// Guided 60-second tour: the live-demo path and the video script.
// Seven declarative stops. Each stop sets the full layer scene it needs, so stepping
// back and forth always produces the same picture. A frame loop drives timed actions
// (camera moves, fades, crossfade), which makes pausing exact.
import { el, escapeHtml, fmt, fmtDate, fmtSigned, bbox, daysBetween, geojsonArea } from './util.js';
import { TERRAIN, ALL_LAYERS } from './config.js';

const BASE_SCENE = ['aoi'];

export class Tour {
  /**
   * @param {object} ctx {fm, compare, data, ui: {selectTab, pulseKpis, setFade, selectPriority, closeDetail, setTerrainUi}}
   */
  constructor(ctx) {
    Object.assign(this, ctx);
    this.root = document.getElementById('tour');
    this.$title = document.getElementById('tour-title');
    this.$text = document.getElementById('tour-text');
    this.$step = document.getElementById('tour-step');
    this.$progress = document.getElementById('tour-progress');
    this.$pause = document.getElementById('tour-pause');
    this.active = false;
    this.paused = false;
    this.steps = this._buildSteps();
    this.$progress.replaceChildren(...this.steps.map(() => el('span', {}, el('i'))));
    document.getElementById('tour-prev').addEventListener('click', () => this.go(this.index - 1));
    document.getElementById('tour-next').addEventListener('click', () => this.go(this.index + 1));
    document.getElementById('tour-exit').addEventListener('click', () => this.stop());
    this.$pause.addEventListener('click', () => this.togglePause());
    // Any user camera gesture pauses the tour instead of fighting it.
    this.fm.map.on('movestart', (e) => { if (this.active && !this.paused && e.originalEvent) this.pause(); });
  }

  get total() { return this.steps.reduce((a, s) => a + s.duration, 0); }

  /* ------------------------------------------------------------------ script */
  _buildSteps() {
    const d = this.data, M = d.metrics || {}, k = M.metrics || {}, ev = M.event || {};
    const fm = this.fm;
    const aoiHa = Number(M.data_context?.aoi_ha) || Number(d.aoi?.features?.[0]?.properties?.area_ha) || (geojsonArea(d.aoi) / 1e4) || null;
    const floodBox = bbox(d.flood) || fm.bounds;
    // "Hotspot": the ten largest flood patches, i.e. the main flood body, for close-ups.
    const biggest = [...(d.flood?.features || [])].sort((a, b) => (Number(b.properties?.area_ha) || 0) - (Number(a.properties?.area_ha) || 0)).slice(0, 10);
    const hotBox = bbox({ features: biggest }) || floodBox;
    const lag = daysBetween(ev.breach_date, ev.post_date);
    const before = daysBetween(ev.pre_date, ev.breach_date);
    const params = Array.isArray(M.method?.parameters) ? M.method.parameters : [];
    const pval = (n) => params.find((p) => p.name === n)?.value ?? M.method?.[n]?.value ?? M.method?.[n];
    const tDiff = Number(pval('t_diff_db'));
    const prio = [...fm.priorityById.entries()].sort((a, b) => a[1]._rank - b[1]._rank);
    const top = prio[0];
    const b = (v, digits = 0, unit = '') => `<b>${fmt(v, digits)}${unit ? ` ${unit}` : ''}</b>`;

    const cam = (box, { pitch = 58, bearing = -12, padding = 30, duration = 3800, zoomDelta = 0 } = {}) => {
      // Extra bottom padding keeps the framed area clear of the caption card.
      const pad = { top: padding, left: padding, right: padding, bottom: padding + 170 };
      const c = fm.map.cameraForBounds(box, { padding: pad, pitch, bearing }) || {};
      return { ...c, zoom: (c.zoom ?? fm.map.getZoom()) + zoomDelta, pitch, bearing, duration, curve: 1.25, essential: true };
    };

    return [
      {
        title: `${escapeHtml(ev.name || 'Sardoba Dam breach')} · ${fmtDate(ev.breach_date)}`,
        text: `The dam failed on ${fmtDate(ev.breach_date)}. This is our study area downstream in Syrdarya region${aoiHa ? `: ${b(aoiHa, 0, 'ha')} of mostly irrigated farmland` : ''}, in 3D with ${TERRAIN.defaultExaggeration}× terrain exaggeration because the plain is very flat.`,
        duration: 8000, tab: 'impact', scene: ['aoi', 'roads'],
        actions: [
          { at: 0, camera: () => cam(fm.bounds, { pitch: 60, bearing: -24, duration: 4200 }) },
          { at: 4300, camera: () => ({ bearing: -8, pitch: 62, duration: 3600, easing: (t) => t, essential: true }), ease: true },
        ],
        onEnter: () => this.ui.setTerrainUi?.(),
      },
      {
        title: `Before: radar on ${fmtDate(ev.pre_date)}`,
        text: `Sentinel-1 VV backscatter${before ? `, ${before} days before the breach` : ''}. Rough fields and buildings return a bright signal; smooth surfaces such as open water look dark.`,
        duration: 8000, tab: 'impact', scene: ['aoi', 'sar_pre_vv'], fade: 0,
        actions: [{ at: 0, camera: () => cam(floodBox, { pitch: 52, bearing: -10, duration: 3600, padding: 20 }) }],
      },
      {
        title: `After: radar on ${fmtDate(ev.post_date)}`,
        text: `${lag != null ? `${lag} days after the breach. ` : ''}Flood water acts like a mirror and reflects the radar away from the satellite, so newly flooded fields turn dark.`,
        duration: 9000, tab: 'impact', scene: ['aoi', 'sar_pre_vv', 'sar_post_vv'], fade: 0,
        actions: [
          { at: 700, dur: 3800, tween: (t) => this.ui.setFade(t) },
          { at: 0, camera: () => ({ bearing: 6, pitch: 56, duration: 8500, easing: (t) => t, essential: true }), ease: true },
        ],
      },
      {
        title: 'Change map: post − pre',
        text: `Only a <b>decrease</b> in backscatter counts as candidate new water${Number.isFinite(tDiff) ? ` (ΔVV < ${fmtSigned(tDiff, 1)} dB)` : ''}. The rule is directional, never |Δ|, so brightening fields are ignored. Blue = decrease.`,
        duration: 8000, tab: 'method', scene: ['aoi', 'sar_diff_vv'], fade: 1,
        actions: [{ at: 0, camera: () => ({ bearing: 14, pitch: 58, duration: 7500, easing: (t) => t, essential: true }), ease: true }],
      },
      {
        title: 'Permanent water removed → new flood',
        text: `JRC permanent water (navy) is masked out, so reservoir drawdown can never count as new flood. What remains: ${b(k.flood_ha, 0, 'ha')} likely newly flooded on ${fmtDate(ev.post_date, true)} (cyan).`,
        duration: 9000, tab: 'impact', scene: ['aoi', 'sar_diff_vv', 'permanent_water'], fade: 1,
        actions: [
          { at: 2600, scene: ['aoi', 'permanent_water', 'new_flood'] },
          { at: 2700, run: () => this.ui.pulseKpis(['flood']) },
          { at: 0, camera: () => cam(floodBox, { pitch: 55, bearing: 4, duration: 4000, padding: 10 }) },
        ],
      },
      {
        title: 'What is potentially exposed',
        text: `${b(k.cropland_ha, 0, 'ha')} of cropland and ${b(k.drivable_km, 1, 'km')} of drivable roads lie inside the footprint (${b(k.all_roads_km, 1, 'km')} all roads; roads are indicative, OSM postdates 2020). Potentially exposed, not damaged.`,
        duration: 9000, tab: 'impact', scene: ['aoi', 'permanent_water', 'new_flood', 'exposed_cropland', 'exposed_roads', 'roads'],
        actions: [
          { at: 900, run: () => this.ui.pulseKpis(['cropland', 'road-drv', 'road-all'], 3200) },
          { at: 0, camera: () => cam(hotBox, { pitch: 60, bearing: 22, duration: 6000, padding: 10, zoomDelta: 0.2 }) },
        ],
      },
      {
        title: top ? `Priority #1: ${escapeHtml(String(top[1].asset_type || 'location').replace(/_/g, ' '))}` : 'Priority locations',
        text: top
          ? `${escapeHtml(top[1].priority_reason || '')}. ${prio.length} ranked locations give field teams a checking order; the full list is on the Priorities tab.`
          : 'Ranked locations appear here once priority.geojson is available.',
        duration: 9000, tab: 'priority', scene: ['aoi', 'new_flood', 'exposed_roads', 'priority'],
        actions: top ? [
          { at: 200, run: () => this.ui.selectPriority(top[0], { fly: true, duration: 3800 }) },
        ] : [{ at: 0, camera: () => cam(fm.bounds, { duration: 3000 }) }],
      },
    ];
  }

  /* ------------------------------------------------------------------ control */
  start() {
    if (this.active) return;
    if (this.compare?.active) this.ui.exitSwipe();
    this.active = true;
    this.paused = false;
    document.body.classList.add('is-touring');
    this.root.hidden = false;
    this._setTourButton(true);
    this.go(0);
    this._loop();
    this.root.querySelector('#tour-pause').focus({ preventScroll: true });
  }

  stop({ finished = false } = {}) {
    if (!this.active) return;
    this.active = false;
    cancelAnimationFrame(this._raf);
    this.root.hidden = true;
    document.body.classList.remove('is-touring');
    this._setTourButton(false);
    this.ui.onTourEnd?.(finished);
  }

  _setTourButton(on) {
    const btn = document.getElementById('tour-btn');
    btn.setAttribute('aria-pressed', String(on));
    btn.querySelector('use').setAttribute('href', on ? '#i-close' : '#i-play');
    btn.querySelector('span').textContent = on ? 'Stop tour' : '60-second tour';
  }

  togglePause() { if (this.paused) this.resume(); else this.pause(); }

  pause() {
    if (!this.active || this.paused) return;
    this.paused = true;
    this.fm.map.stop();
    this._setPauseIcon();
  }

  resume() {
    if (!this.active || !this.paused) return;
    this.paused = false;
    this._last = performance.now();
    // Re-issue an unfinished camera move with the time it had left.
    const c = this._camera;
    if (c && this.elapsed < c.at + c.opts.duration) {
      const remaining = Math.max(700, c.at + c.opts.duration - this.elapsed);
      const opts = { ...c.opts, duration: remaining };
      if (c.ease) this.fm.map.easeTo(opts); else this.fm.map.flyTo(opts);
    }
    this._setPauseIcon();
  }

  _setPauseIcon() {
    this.$pause.querySelector('use').setAttribute('href', this.paused ? '#i-play' : '#i-pause');
    this.$pause.setAttribute('aria-label', this.paused ? 'Resume tour' : 'Pause tour');
  }

  go(i) {
    if (!this.active) return;
    if (i < 0) i = 0;
    if (i >= this.steps.length) { this.stop({ finished: true }); return; }
    this.index = i;
    this.elapsed = 0;
    this._last = performance.now();
    this._camera = null;
    const s = this.steps[i];
    s.actions.forEach((a) => { a.done = false; });
    this.$step.textContent = `Step ${i + 1} of ${this.steps.length}`;
    this.$title.innerHTML = s.title;
    this.$text.innerHTML = s.text;
    [...this.$progress.children].forEach((seg, j) => {
      seg.classList.toggle('done', j < i);
      seg.firstChild.style.transform = j < i ? 'scaleX(1)' : 'scaleX(0)';
    });
    if (s.tab) this.ui.selectTab(s.tab);
    if (i !== this.steps.length - 1) this.ui.closeDetail();
    if (typeof s.fade === 'number') this.ui.setFade(s.fade);
    this._scene(s.scene);
    s.onEnter?.();
    if (this.paused) { this.paused = false; this._setPauseIcon(); }
    this._tick(0);
  }

  /** Make exactly these logical layers visible (fading the rest out). */
  _scene(ids) {
    const want = new Set([...BASE_SCENE, ...ids]);
    for (const def of ALL_LAYERS) {
      if (!this.fm.hasLayer(def.id)) continue;
      const on = want.has(def.id);
      if (this.fm.isVisible(def.id) !== on) this.fm.setLayerVisible(def.id, on);
    }
  }

  _tick(dt) {
    const s = this.steps[this.index];
    this.elapsed += dt;
    for (const a of s.actions) {
      if (a.tween) {
        if (this.elapsed >= a.at && !a.done) {
          const t = Math.min(1, (this.elapsed - a.at) / a.dur);
          a.tween(t * t * (3 - 2 * t));
          if (t >= 1) a.done = true;
        }
        continue;
      }
      if (a.done || this.elapsed < a.at) continue;
      a.done = true;
      if (a.camera) {
        const opts = a.camera();
        this._camera = { opts, at: a.at, ease: !!a.ease };
        if (a.ease) this.fm.map.easeTo(opts); else this.fm.map.flyTo(opts);
      }
      if (a.scene) this._scene(a.scene);
      a.run?.();
    }
    const seg = this.$progress.children[this.index]?.firstChild;
    if (seg) seg.style.transform = `scaleX(${Math.min(1, this.elapsed / s.duration)})`;
    if (this.elapsed >= s.duration) this.go(this.index + 1);
  }

  _loop() {
    const frame = () => {
      if (!this.active) return;
      const now = performance.now();
      // Wall-clock time keeps the tour at 60 s even at low FPS; the cap covers background tabs.
      const dt = Math.min(1000, Math.max(0, now - (this._last || now)));
      this._last = now;
      if (!this.paused) this._tick(dt);
      this._raf = requestAnimationFrame(frame);
    };
    this._raf = requestAnimationFrame(frame);
  }
}
