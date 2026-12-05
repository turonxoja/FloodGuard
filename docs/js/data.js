// Loads every file of the web data contract in parallel. A missing or broken file
// never stops the viewer: it is reported in `missing` and the UI shows an empty state.
import { DATA_DIR, FILES } from './config.js';

async function fetchJson(name) {
  const res = await fetch(DATA_DIR + name, { cache: 'no-cache' });
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
  return res.json();
}

/** HEAD request to see whether a PNG overlay exists, without downloading it twice. */
async function exists(path) {
  try {
    const res = await fetch(path, { method: 'HEAD', cache: 'no-cache' });
    return res.ok;
  } catch {
    return false;
  }
}

const isFC = (d) => d && d.type === 'FeatureCollection' && Array.isArray(d.features);

/**
 * @returns {Promise<{metrics, overlays, aoi, flood, exposedRoads, roads, priority, validation,
 *                    overlayOk: Object<string, boolean>, missing: string[]}>}
 */
export async function loadAll() {
  const keys = Object.keys(FILES);
  const settled = await Promise.allSettled(keys.map((k) => fetchJson(FILES[k])));
  const out = { missing: [], overlayOk: {} };
  settled.forEach((r, i) => {
    const key = keys[i];
    if (r.status === 'fulfilled') {
      const isGeo = FILES[key].endsWith('.geojson');
      if (isGeo && !isFC(r.value)) {
        out[key] = null;
        out.missing.push(FILES[key]);
        console.warn(`[FloodGuard] ${FILES[key]} is not a FeatureCollection`);
      } else out[key] = r.value;
    } else {
      out[key] = null;
      out.missing.push(FILES[key]);
      console.warn(`[FloodGuard] could not load ${FILES[key]}:`, r.reason?.message || r.reason);
    }
  });

  const layers = out.overlays?.layers || [];
  const okList = await Promise.all(layers.map((l) => exists(DATA_DIR + l.file)));
  layers.forEach((l, i) => {
    out.overlayOk[l.id] = okList[i];
    if (!okList[i]) out.missing.push(l.file);
  });
  return out;
}
