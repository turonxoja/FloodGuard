// Static configuration for the FloodGuard viewer. Colours come from css/app.css
// (custom properties on :root) so the map and the UI share one palette.

const rootStyle = getComputedStyle(document.documentElement);
/** Read a CSS custom property (e.g. css('--c-flood')). */
export const css = (name) => rootStyle.getPropertyValue(name).trim();

export const DATA_DIR = 'data/';

/** Files of the web data contract (CLAUDE.md, "Web data contract"). */
export const FILES = {
  metrics: 'metrics.json',
  overlays: 'overlays.json',
  aoi: 'aoi.geojson',
  flood: 'new_flood.geojson',
  exposedRoads: 'exposed_roads.geojson',
  roads: 'roads.geojson',
  priority: 'priority.geojson',
  validation: 'validation.geojson',
};

export const BASEMAP = {
  tiles: ['https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg'],
  tileSize: 256,
  maxzoom: 15, // native resolution ~10 m (z14); overzoom beyond
  attribution:
    '<a href="https://s2maps.eu" target="_blank" rel="noopener">Sentinel-2 cloudless 2020</a> by ' +
    '<a href="https://eox.at" target="_blank" rel="noopener">EOX IT Services GmbH</a> ' +
    '(contains modified Copernicus Sentinel data 2020)',
};

export const TERRAIN = {
  url: 'https://tiles.mapterhorn.com/tilejson.json',
  encoding: 'terrarium',
  tileSize: 512,
  maxzoom: 12, // tiles above z12 return 404 over the AOI (checked 2026-12-05)
  attribution: '<a href="https://mapterhorn.com/attribution" target="_blank" rel="noopener">© Mapterhorn</a>',
  defaultExaggeration: 8,
  metadataTimeoutMs: 9000,
};

export const VIEW = {
  // Fallback if aoi.geojson is missing: AOI bbox from the challenge brief.
  bounds: [[68.2169, 40.3481], [68.5618, 40.6218]],
  pitch: 58,
  bearing: -12,
};

/** Validation categories: exact strings from the brief, keys from metrics.validation.counts. */
export const CATEGORIES = [
  { key: 'correct_flood', label: 'Correctly detected flooding', color: css('--c-val-tp'), short: 'Correct flood' },
  { key: 'false_positive', label: 'False positives', color: css('--c-val-fp'), short: 'False positive' },
  { key: 'missed_flood', label: 'Missed flooding', color: css('--c-val-fn'), short: 'Missed flood' },
  { key: 'correct_non_flood', label: 'Correctly non-flooded', color: css('--c-val-tn'), short: 'Correct dry' },
  { key: 'uncertain', label: 'Uncertain cases', color: css('--c-val-unc'), short: 'Uncertain', ring: true },
];

export const COLORS = {
  flood: css('--c-flood'),
  floodLine: css('--c-flood-line'),
  permWater: css('--c-perm-water'),
  permWaterEdge: css('--c-perm-water-edge'),
  cropland: css('--c-cropland'),
  roadExposed: css('--c-road-exposed'),
  roadExposedOther: css('--c-road-exposed-other'),
  roadContext: css('--c-road-context'),
  aoi: css('--c-aoi'),
  priority: css('--c-priority'),
  priority2: css('--c-priority-2'),
  priorityHi: css('--c-priority-hi'),
  conf1: css('--c-conf-1'),
  conf2: css('--c-conf-2'),
  conf3: css('--c-conf-3'),
  diffDec: css('--c-diff-dec'),
  diffInc: css('--c-diff-inc'),
  bg: css('--bg'),
};

/**
 * Logical layers shown in the Layers panel. Each one maps to one or more MapLibre
 * layers (created in map.js). `overlay` = id in overlays.json; `source` = data file key.
 */
export const LAYER_GROUPS = [
  {
    title: 'Radar · Sentinel-1',
    layers: [
      { id: 'sar_pre_vv', label: 'Pre-event VV', sub: 'S1A · 23 Apr 2020 · −22 → −2 dB', overlay: 'sar_pre_vv', visible: false,
        swatch: { type: 'ramp', css: `linear-gradient(90deg, ${css('--c-sar-lo')}, ${css('--c-sar-hi')})` } },
      { id: 'sar_post_vv', label: 'Post-event VV', sub: 'S1A · 05 May 2020 · −22 → −2 dB', overlay: 'sar_post_vv', visible: false,
        swatch: { type: 'ramp', css: `linear-gradient(90deg, ${css('--c-sar-lo')}, ${css('--c-sar-hi')})` } },
      { id: 'sar_diff_vv', label: 'Change ΔVV', sub: 'post − pre · blue = decrease · ±8 dB, |Δ| < 3 hidden', overlay: 'sar_diff_vv', visible: false,
        swatch: { type: 'ramp', css: `linear-gradient(90deg, ${COLORS.diffDec}, #1f2937 50%, ${COLORS.diffInc})` } },
    ],
  },
  {
    title: 'Flood analysis',
    layers: [
      { id: 'flood_confidence', label: 'Flood confidence', sub: 'low → high', overlay: 'flood_confidence', visible: false,
        swatch: { type: 'ramp', css: `linear-gradient(90deg, ${COLORS.conf1}, ${COLORS.conf2}, ${COLORS.conf3})` } },
      { id: 'permanent_water', label: 'Permanent water', sub: 'JRC GSW · excluded', overlay: 'permanent_water', visible: true,
        swatch: { type: 'fill', color: COLORS.permWater, edge: COLORS.permWaterEdge } },
      { id: 'new_flood', label: 'Likely new flood', sub: '05 May 2020', source: 'flood', visible: true, countKey: 'flood',
        swatch: { type: 'fill-soft', color: COLORS.flood, edge: COLORS.floodLine } },
    ],
  },
  {
    title: 'Exposure',
    layers: [
      { id: 'exposed_cropland', label: 'Exposed cropland', sub: 'WorldCover 2020 · class 40', overlay: 'exposed_cropland', visible: false,
        swatch: { type: 'fill', color: COLORS.cropland } },
      { id: 'exposed_roads', label: 'Exposed roads', sub: 'solid drivable · dashed other', source: 'exposedRoads', visible: true,
        countKey: 'exposedRoads', swatch: { type: 'line2', color: COLORS.roadExposed, color2: COLORS.roadExposedOther } },
      { id: 'roads', label: 'Drivable road network', sub: 'OSM context', source: 'roads', visible: true,
        swatch: { type: 'line', color: COLORS.roadContext, h: '1.5px' } },
    ],
  },
  {
    title: 'Reference',
    layers: [
      { id: 'aoi', label: 'Study area (AOI)', sub: 'pilot boundary', source: 'aoi', visible: true,
        swatch: { type: 'outline', color: COLORS.aoi } },
      { id: 'validation', label: 'Validation points', sub: 'independent sample', source: 'validation', visible: false,
        countKey: 'validation', swatch: { type: 'dots' } },
      { id: 'priority', label: 'Priority locations', sub: '3D columns · height = score', source: 'priority', visible: true,
        countKey: 'priority', swatch: { type: 'column' } },
    ],
  },
];

export const ALL_LAYERS = LAYER_GROUPS.flatMap((g) => g.layers);
export const LAYER_BY_ID = Object.fromEntries(ALL_LAYERS.map((l) => [l.id, l]));
