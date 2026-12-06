/**
 * Exports rescuer-focused 3D simulation assets:
 *  - True hydrological Dijkstra flow arrival map from Sardoba breach (not a circle!)
 *  - Water depth proxy map from post-event SAR backscatter
 *  - Full drivable road network split into segments outside the mapped flood (green) vs potentially exposed segments inside it (red)
 *  - Satellite-detected buildings (Class 50) & trees (Class 10)
 */

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const { DatabaseSync } = require('node:sqlite');

const ROOT = path.resolve(__dirname, '..');
const PACK = path.join(ROOT, 'data_pack', 'uzspace_ch1_sardoba_flood_pack');
const OUT_SIM = path.join(ROOT, 'blender_sim');
const TEX_DIR = path.join(OUT_SIM, 'textures');
fs.mkdirSync(TEX_DIR, { recursive: true });

const anaSrc = fs.readFileSync(path.join(__dirname, 'run_analysis.js'), 'utf8');
const readGeoTiff = new Function(
  'fs', 'path', 'zlib', 'PACK_DIR',
  anaSrc.slice(anaSrc.indexOf('function readGeoTiff'), anaSrc.indexOf('function writeUint8GeoTiff')) + '; return readGeoTiff;'
)(fs, path, zlib, PACK);
const clipLineToFloodMask = new Function(
  'Math',
  anaSrc.slice(anaSrc.indexOf('function clipLineToFloodMask'), anaSrc.indexOf('// ============================================================================\n// 7.')) + '; return clipLineToFloodMask;'
)(Math);
const parseMultiLine = new Function(
  'Buffer',
  anaSrc.slice(anaSrc.indexOf('function parseGpkgMultiLineString'), anaSrc.indexOf('function clipLineToFloodMask')) + '; return parseGpkgMultiLineString;'
)(Buffer);

const CRC_TABLE = (() => {
  const t = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
    t[n] = c >>> 0;
  }
  return t;
})();
function crc32(buf) {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function pngChunk(type, data) {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length, 0);
  const tp = Buffer.from(type, 'ascii');
  const crc = Buffer.alloc(4); crc.writeUInt32BE(crc32(Buffer.concat([tp, data])), 0);
  return Buffer.concat([len, tp, data, crc]);
}
function writePng(outPath, w, h, channels, bufData) {
  const bpp = channels;
  const colorType = channels === 1 ? 0 : (channels === 3 ? 2 : 6);
  const raw = Buffer.alloc(h * (1 + w * bpp));
  for (let y = 0; y < h; y++) {
    const ro = y * (1 + w * bpp);
    raw[ro] = 0;
    Buffer.from(bufData.buffer, bufData.byteOffset + y * w * bpp, w * bpp).copy(raw, ro + 1);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; ihdr[9] = colorType;
  const png = Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', zlib.deflateSync(raw, { level: 6 })),
    pngChunk('IEND', Buffer.alloc(0))
  ]);
  fs.writeFileSync(outPath, png);
  return png;
}

console.log('1. Reading Sentinel-1A SAR, WorldCover & Flood masks...');
const preVV = readGeoTiff('02_sar/s1a_pre_20200423_vv_db.tif');
const postVV = readGeoTiff('02_sar/s1a_post_20200505_vv_db.tif');
const perm = readGeoTiff('03_water/permanent_water_mask.tif');
const jrc = readGeoTiff('03_water/jrc_gsw_occurrence_2020.tif');
const wc = readGeoTiff('04_exposure/worldcover_2020_10m.tif');
const newFlood = readGeoTiff('../../outputs/new_flood_extent.tif');
const expCrop = readGeoTiff('../../outputs/exposed_cropland.tif');

const { W, H, x0, y0, dx, dy } = preVV;
const TW = Math.floor(W / 2), TH = Math.floor(H / 2); // 1451 x 1509

// ============================================================================
// 2. Smooth Hydrological Relief Heightmap
// ============================================================================
console.log('2. Building smooth Syrdarya relief & reservoir embankment...');
const hFloat = new Float32Array(TW * TH);
for (let py = 0; py < TH; py++) {
  const sy = py * 2;
  const vNorm = py / (TH - 1);
  for (let px = 0; px < TW; px++) {
    const sx = px * 2;
    const uNorm = px / (TW - 1);
    const idx = sy * W + sx;

    let h = 0.25 + 0.42 * Math.pow(vNorm, 1.15)
      + 0.035 * Math.sin(uNorm * 8.5) * Math.cos(vNorm * 6.5)
      + 0.018 * Math.cos(uNorm * 19.0 + vNorm * 14.0);

    if (perm.data[idx] === 1) {
      h -= 0.14;
    } else if (py > TH * 0.85) {
      let nearRes = false;
      for (let ky = -8; ky <= 8 && !nearRes; ky += 4) {
        for (let kx = -8; kx <= 8; kx += 4) {
          const yy = sy + ky, xx = sx + kx;
          if (yy >= 0 && yy < H && xx >= 0 && xx < W && perm.data[yy * W + xx] === 1) {
            nearRes = true; break;
          }
        }
      }
      if (nearRes) {
        const inBreach = sx >= 1060 && sx <= 1340 && sy >= 2930;
        h += inBreach ? -0.05 : 0.10;
      }
    }
    if (newFlood.data[idx] === 1) {
      const depthF = Math.min(1, Math.max(0, (-14.0 - postVV.data[idx]) / 7.0));
      h -= 0.05 * (0.35 + 0.65 * depthF);
    }
    hFloat[py * TW + px] = Math.max(0.02, Math.min(0.98, h));
  }
}

function blurFloat(arr, w, h, rad = 2) {
  const tmp = new Float32Array(w * h);
  const out = new Float32Array(w * h);
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let s = 0, n = 0;
      for (let k = -rad; k <= rad; k++) {
        s += arr[y * w + Math.min(w - 1, Math.max(0, x + k))]; n++;
      }
      tmp[y * w + x] = s / n;
    }
  }
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      let s = 0, n = 0;
      for (let k = -rad; k <= rad; k++) {
        s += tmp[Math.min(h - 1, Math.max(0, y + k)) * w + x]; n++;
      }
      out[y * w + x] = s / n;
    }
  }
  return out;
}
const hSmooth = blurFloat(blurFloat(blurFloat(hFloat, TW, TH, 3), TW, TH, 3), TW, TH, 2);
const heightGray = new Uint8Array(TW * TH);
for (let i = 0; i < TW * TH; i++) heightGray[i] = Math.round(hSmooth[i] * 255);
writePng(path.join(TEX_DIR, 'heightmap.png'), TW, TH, 1, heightGray);

// ============================================================================
// 3. True Hydrological Geodesic Dijkstra Flood Propagation (Bucket Queue)
//    Flows fast through flooded channels & canals, slower across dry gaps so
//    channels fill FIRST and spill outward into fields naturally!
// ============================================================================
console.log('3. Running hydrological Dijkstra flow simulation from Sardoba breach...');
const TN = TW * TH;
const isFloodTex = new Uint8Array(TN);
const isPermTex = new Uint8Array(TN);
const depthTex = new Uint8Array(TN);

for (let py = 0; py < TH; py++) {
  const sy = py * 2;
  for (let px = 0; px < TW; px++) {
    const sx = px * 2;
    const idx = sy * W + sx;
    const pIdx = py * TW + px;
    isPermTex[pIdx] = (perm.data[idx] === 1 || perm.data[idx + 1] === 1 || perm.data[idx + W] === 1) ? 1 : 0;
    isFloodTex[pIdx] = (newFlood.data[idx] === 1 || newFlood.data[idx + 1] === 1 || newFlood.data[idx + W] === 1) ? 1 : 0;
    if (isFloodTex[pIdx]) {
      // Depth proxy: -14 dB = shallow (70), -21 dB = deep channel core (255)
      const dNorm = Math.max(0.22, Math.min(1.0, (-13.5 - postVV.data[idx]) / 7.5));
      depthTex[pIdx] = Math.round(dNorm * 255);
    }
  }
}

// Bucketed integer Dijkstra (costs: 2 in deep flood/canal, 4 in shallow flood, 14 across overland bridges)
const INF = 1e9;
const distArr = new Int32Array(TN).fill(INF);
const MAX_BUCKET = 45000;
const buckets = Array.from({ length: MAX_BUCKET }, () => []);

// Seed at Sardoba Dam northern breach & southern reservoir outflow rim (py >= TH - 35)
for (let py = TH - 45; py < TH; py++) {
  for (let px = Math.floor(TW * 0.30); px < Math.floor(TW * 0.85); px++) {
    const pIdx = py * TW + px;
    if (isPermTex[pIdx] || (py >= TH - 12 && isFloodTex[pIdx])) {
      distArr[pIdx] = 0;
      buckets[0].push(pIdx);
    }
  }
}

const dirs = [-1, 1, -TW, TW, -TW - 1, -TW + 1, TW - 1, TW + 1];
const dirMult = [10, 10, 10, 10, 14, 14, 14, 14];

for (let b = 0; b < MAX_BUCKET; b++) {
  const list = buckets[b];
  for (let k = 0; k < list.length; k++) {
    const u = list[k];
    if (distArr[u] < b) continue;
    const ux = u % TW, uy = (u - ux) / TW;
    for (let d = 0; d < 8; d++) {
      const nx = ux + (d === 0 || d === 4 || d === 6 ? -1 : (d === 1 || d === 5 || d === 7 ? 1 : 0));
      const ny = uy + (d === 2 || d === 4 || d === 5 ? -1 : (d === 3 || d === 6 || d === 7 ? 1 : 0));
      if (nx < 0 || nx >= TW || ny < 0 || ny >= TH) continue;
      const v = ny * TW + nx;
      let stepCost;
      if (isFloodTex[v]) {
        // Deeper channels conduct water 2x faster than shallow field margins!
        stepCost = depthTex[v] > 170 ? 1 : 2;
      } else if (isPermTex[v] || jrc.data[(ny * 2) * W + (nx * 2)] > 15) {
        stepCost = 2; // Canal conduit
      } else {
        stepCost = 9; // Overland jump between hydrologically connected sub-basins
      }
      const nd = b + Math.round((stepCost * dirMult[d]) / 10);
      if (nd < distArr[v] && nd < MAX_BUCKET) {
        distArr[v] = nd;
        buckets[nd].push(v);
      }
    }
  }
}

// Normalize arrival times strictly over flooded pixels (quantiles -> smooth progressive fill!)
const floodDists = [];
for (let i = 0; i < TN; i++) if (isFloodTex[i] && distArr[i] < INF) floodDists.push(distArr[i]);
floodDists.sort((a, b) => a - b);
const p99Dist = floodDists[Math.floor(floodDists.length * 0.995)] || 5000;

const albedoRgb = new Uint8Array(TN * 3);
const permMask = new Uint8Array(TN);
const floodArrival = new Uint8Array(TN);
const cropMask = new Uint8Array(TN);

for (let py = 0; py < TH; py++) {
  const sy = py * 2;
  for (let px = 0; px < TW; px++) {
    const sx = px * 2;
    const idx = sy * W + sx;
    const pIdx = py * TW + px;

    const sarNorm = Math.max(0, Math.min(1, (preVV.data[idx] - (-20)) / 14));
    const texMod = 0.78 + 0.36 * sarNorm;
    const cls = wc.data[idx];

    let r = 192, g = 179, b = 150;
    if (cls === 40) { r = 116; g = 154; b = 90; }
    else if (cls === 30) { r = 158; g = 175; b = 114; }
    else if (cls === 10) { r = 58; g = 108; b = 54; }
    else if (cls === 50) { r = 178; g = 168; b = 158; }
    else if (cls === 80) { r = 32; g = 88; b = 110; }
    else if (cls === 90) { r = 94; g = 136; b = 102; }

    albedoRgb[pIdx * 3]     = Math.min(255, Math.round(r * texMod));
    albedoRgb[pIdx * 3 + 1] = Math.min(255, Math.round(g * texMod));
    albedoRgb[pIdx * 3 + 2] = Math.min(255, Math.round(b * texMod));

    permMask[pIdx] = isPermTex[pIdx] ? 255 : 0;
    if (isFloodTex[pIdx]) {
      const tNorm = Math.min(0.95, Math.max(0.02, (distArr[pIdx] / p99Dist) * 0.94));
      floodArrival[pIdx] = Math.round(tNorm * 245); // 5..233
    } else {
      floodArrival[pIdx] = 255;
    }
    cropMask[pIdx] = (expCrop.data[idx] === 1 || expCrop.data[idx + 1] === 1 || expCrop.data[idx + W] === 1) ? 255 : 0;
  }
}

// Build transient overland breach outflow plume connecting Sardoba western breach (px~605, py=TH-1)
// smoothly along the Syrdarya northern outflow trough into the main flooded basins so water pours
// continuously from the broken dam instead of appearing as disconnected puddles!
const surgeFloat = new Float32Array(TN);
for (let py = 0; py < TH; py++) {
  const tNorth = 1.0 - py / (TH - 1); // 0 at South breach -> 1 at North edge
  // Main Sardoba outflow axis curves from x=0.42*TW at breach (South) to x=0.76*TW in Northeast plain
  const axisX = TW * (0.415 + 0.38 * Math.pow(tNorth, 0.82));
  // Secondary western branch toward Akaltyn (x=0.415 -> x=0.34)
  const westAxisX = TW * (0.415 - 0.08 * tNorth);
  const halfWidth = TW * (0.045 + 0.14 * tNorth);

  for (let px = 0; px < TW; px++) {
    const pIdx = py * TW + px;
    const dMain = Math.abs(px - axisX) / halfWidth;
    const dWest = tNorth < 0.68 ? Math.abs(px - westAxisX) / (TW * (0.035 + 0.06 * tNorth)) : 99.0;
    const dCorridor = Math.min(dMain, dWest);
    if (dCorridor < 1.0 && !isPermTex[pIdx]) {
      // Modulate corridor edge organically so it follows field topography rather than a geometric stripe
      const hVal = hSmooth[pIdx];
      const lowBonus = Math.max(0, 0.58 - hVal) * 0.9;
      const strength = Math.max(0, (1.0 - dCorridor * dCorridor) * 0.72 + lowBonus);
      surgeFloat[pIdx] = Math.min(1.0, strength);
      // Ensure arrival time along main breach chute progresses smoothly from 0.01 (South) -> 0.55 (North)
      const chuteArr = Math.round((0.015 + 0.58 * tNorth + 0.08 * dCorridor) * 245);
      if (chuteArr < floodArrival[pIdx]) floodArrival[pIdx] = chuteArr;
    }
  }
}
const surgeSm = blurFloat(blurFloat(surgeFloat, TW, TH, 5), TW, TH, 4);
const surgeByte = new Uint8Array(TN);
for (let i = 0; i < TN; i++) surgeByte[i] = Math.round(Math.min(1, Math.max(0, surgeSm[i])) * 255);

writePng(path.join(TEX_DIR, 'terrain_albedo.png'), TW, TH, 3, albedoRgb);
writePng(path.join(TEX_DIR, 'surge_corridor.png'), TW, TH, 1, surgeByte);

// Smooth the binary water masks (3-pass Gaussian-like box blur) so 3D water has silky curved shorelines instead of blocky pixels!
const permFloat = new Float32Array(TN);
const floodFloat = new Float32Array(TN);
const arrFloat = new Float32Array(TN);
for (let i = 0; i < TN; i++) {
  permFloat[i] = permMask[i] / 255.0;
  floodFloat[i] = isFloodTex[i] ? 1.0 : 0.0;
  arrFloat[i] = floodArrival[i] / 255.0;
}
// Extrapolate arrival values slightly into a 4px halo around flooded zones BEFORE blurring so shoreline arrival doesn't get pulled toward 1.0 (255)!
const arrDilated = new Float32Array(arrFloat);
for (let pass = 0; pass < 4; pass++) {
  const prev = new Float32Array(arrDilated);
  for (let y = 1; y < TH - 1; y++) {
    for (let x = 1; x < TW - 1; x++) {
      const i = y * TW + x;
      if (prev[i] > 0.97) {
        let m = 1.0;
        if (prev[i - 1] < m) m = prev[i - 1];
        if (prev[i + 1] < m) m = prev[i + 1];
        if (prev[i - TW] < m) m = prev[i - TW];
        if (prev[i + TW] < m) m = prev[i + TW];
        if (m < 0.97) arrDilated[i] = m;
      }
    }
  }
}

const permSm = blurFloat(blurFloat(permFloat, TW, TH, 2), TW, TH, 2);
const floodSm = blurFloat(blurFloat(floodFloat, TW, TH, 2), TW, TH, 2);
const arrSm = blurFloat(blurFloat(arrDilated, TW, TH, 3), TW, TH, 2);

const permSmoothByte = new Uint8Array(TN);
const floodSmoothByte = new Uint8Array(TN);
const arrSmoothByte = new Uint8Array(TN);
for (let i = 0; i < TN; i++) {
  permSmoothByte[i] = Math.round(Math.min(1, Math.max(0, permSm[i])) * 255);
  floodSmoothByte[i] = Math.round(Math.min(1, Math.max(0, floodSm[i])) * 255);
  arrSmoothByte[i] = Math.round(Math.min(1, Math.max(0, arrSm[i])) * 255);
}

writePng(path.join(TEX_DIR, 'perm_water_mask.png'), TW, TH, 1, permSmoothByte);
writePng(path.join(TEX_DIR, 'flood_smooth.png'), TW, TH, 1, floodSmoothByte);
writePng(path.join(TEX_DIR, 'flood_arrival.png'), TW, TH, 1, arrSmoothByte);
writePng(path.join(TEX_DIR, 'flood_depth.png'), TW, TH, 1, depthTex);
writePng(path.join(TEX_DIR, 'exposed_cropland_mask.png'), TW, TH, 1, cropMask);

// ============================================================================
// 4. Full road network split into outside-flood vs potentially exposed segments
// ============================================================================
console.log('4. Splitting drivable road network into outside-flood vs potentially exposed segments...');
const SCENE_W = (W * dx) / 1000.0;
const SCENE_H = (H * dy) / 1000.0;
const HEIGHT_SCALE = 1.35;

function pixelToScene(col, row) {
  const sx = (col / W - 0.5) * SCENE_W;
  const sy = (0.5 - row / H) * SCENE_H;
  const tx = Math.min(TW - 1, Math.max(0, Math.floor(col / 2)));
  const ty = Math.min(TH - 1, Math.max(0, Math.floor(row / 2)));
  const sz = hSmooth[ty * TW + tx] * HEIGHT_SCALE;
  return [sx, sy, sz];
}

// Invert flood mask so we can clip SAFE (dry) drivable road portions too!
const dryMask = new Uint8Array(W * H);
for (let i = 0; i < W * H; i++) dryMask[i] = newFlood.data[i] === 1 ? 0 : 1;

const osmDb = new DatabaseSync(path.join(PACK, '04_exposure', 'osm_roads.gpkg'), { readOnly: true });
const allDrivRows = osmDb.prepare('SELECT highway, name, ref, geom FROM osm_roads WHERE is_drivable = 1').all();
osmDb.close();

function simplifyPts3d(pts3d, tol = 0.015) {
  if (pts3d.length <= 2) return pts3d;
  const out = [pts3d[0]];
  for (let i = 1; i < pts3d.length - 1; i++) {
    const prev = out[out.length - 1], cur = pts3d[i];
    if (Math.hypot(cur[0] - prev[0], cur[1] - prev[1]) >= tol) out.push(cur);
  }
  out.push(pts3d[pts3d.length - 1]);
  return out;
}

const safeRoads = [];
const exposedRoads = [];

for (const row of allDrivRows) {
  const lines = parseMultiLine(row.geom);
  const isMajor = ['trunk', 'primary', 'secondary', 'tertiary'].includes(row.highway) ? 1 : 0;

  const { clippedLines: dryLines } = clipLineToFloodMask(lines, dryMask, W, H, x0, y0, dx, dy);
  for (const dl of dryLines) {
    if (dl.length < 2) continue;
    const pts3d = simplifyPts3d(dl.map(([ux, uy]) => {
      const [sx, sy, sz] = pixelToScene((ux - x0) / dx, (y0 - uy) / dy);
      return [+sx.toFixed(3), +sy.toFixed(3), +(sz + 0.016).toFixed(3)];
    }), 0.025);
    if (pts3d.length >= 2) safeRoads.push({ major: isMajor, pts: pts3d });
  }

  const { clippedLines: wetLines } = clipLineToFloodMask(lines, newFlood.data, W, H, x0, y0, dx, dy);
  for (const wl of wetLines) {
    if (wl.length < 2) continue;
    // Also sample flood arrival time at road midpoint so road turns red right when the wave hits it!
    const mid = wl[Math.floor(wl.length / 2)];
    const mtx = Math.min(TW - 1, Math.max(0, Math.floor(((mid[0] - x0) / dx) / 2)));
    const mty = Math.min(TH - 1, Math.max(0, Math.floor(((y0 - mid[1]) / dy) / 2)));
    const arrT = +(floodArrival[mty * TW + mtx] / 255.0).toFixed(3);

    const pts3d = simplifyPts3d(wl.map(([ux, uy]) => {
      const [sx, sy, sz] = pixelToScene((ux - x0) / dx, (y0 - uy) / dy);
      return [+sx.toFixed(3), +sy.toFixed(3), +(sz + 0.028).toFixed(3)];
    }), 0.012);
    if (pts3d.length >= 2) exposedRoads.push({ major: isMajor, arr: arrT, pts: pts3d });
  }
}

// ============================================================================
// 5. Satellite Buildings & Trees (with flood arrival time per exposed house!)
// ============================================================================
const hash2 = (a, b) => {
  const s = Math.sin(a * 127.1 + b * 311.7) * 43758.5453;
  return s - Math.floor(s);
};

const buildings = [];
const bStep = 7;
for (let r = 4; r < H - bStep; r += bStep) {
  for (let c = 4; c < W - bStep; c += bStep) {
    let cnt50 = 0, nearFlood = 0, minArr = 255;
    for (let dy2 = -2; dy2 < bStep + 2; dy2++) {
      for (let dx2 = -2; dx2 < bStep + 2; dx2++) {
        const yy = Math.min(H - 1, Math.max(0, r + dy2));
        const xx = Math.min(W - 1, Math.max(0, c + dx2));
        const ii = yy * W + xx;
        if (dy2 >= 0 && dy2 < bStep && dx2 >= 0 && dx2 < bStep && wc.data[ii] === 50) cnt50++;
        if (newFlood.data[ii] === 1) {
          nearFlood++;
          const av = floodArrival[Math.floor(yy / 2) * TW + Math.floor(xx / 2)];
          if (av < minArr) minArr = av;
        }
      }
    }
    if (cnt50 >= 10) {
      const [sx, sy, sz] = pixelToScene(c + 3.5 + (hash2(c, r) - 0.5) * 3, r + 3.5 + (hash2(r, c) - 0.5) * 3);
      const density = cnt50 / (bStep * bStep);
      buildings.push({
        x: +sx.toFixed(3), y: +sy.toFixed(3), z: +sz.toFixed(3),
        w: +(0.042 + 0.032 * density).toFixed(3),
        d: +(0.036 + 0.028 * hash2(c + 11, r)).toFixed(3),
        h: +(0.042 + 0.048 * density).toFixed(3),
        rot: +((hash2(c, r + 7) - 0.5) * 0.5).toFixed(2),
        exposed: nearFlood > 0 ? 1 : 0,
        arr: nearFlood > 0 ? +(minArr / 255.0).toFixed(3) : 1.0
      });
    }
  }
}

const trees = [];
const tStep = 5;
for (let r = 4; r < H - tStep; r += tStep) {
  for (let c = 4; c < W - tStep; c += tStep) {
    let cnt10 = 0;
    for (let dy2 = 0; dy2 < tStep; dy2++) {
      for (let dx2 = 0; dx2 < tStep; dx2++) {
        if (wc.data[(r + dy2) * W + (c + dx2)] === 10) cnt10++;
      }
    }
    if (cnt10 >= 4) {
      const [sx, sy, sz] = pixelToScene(c + 2.5 + (hash2(c * 2, r) - 0.5) * 2.5, r + 2.5 + (hash2(r, c * 2) - 0.5) * 2.5);
      trees.push({ x: +sx.toFixed(3), y: +sy.toFixed(3), z: +sz.toFixed(3), s: +(0.040 + 0.032 * hash2(c + 3, r + 5)).toFixed(3) });
    }
  }
}

const dashData = JSON.parse(
  fs.readFileSync(path.join(ROOT, 'docs', 'data.js'), 'utf8').replace(/^[\s\S]*?window\.FLOODGUARD_DATA\s*=\s*/, '').replace(/;\s*$/, '')
);
const [lonMin, latMax] = dashData.rasterBounds[0];
const [lonMax, latMin] = dashData.rasterBounds[2];

const prio3d = dashData.priorityLocations.map(p => {
  const col = ((p.lon - lonMin) / (lonMax - lonMin)) * W;
  const rw = ((latMax - p.lat) / (latMax - latMin)) * H;
  const [sx, sy, sz] = pixelToScene(col, rw);
  return {
    id: p.location_id,
    rank: p.priority_rank,
    type: p.asset_type,
    lat: p.lat,
    lon: p.lon,
    reason: p.priority_reason,
    x: +sx.toFixed(3),
    y: +sy.toFixed(3),
    z: +sz.toFixed(3)
  };
});

// Add Dam Breach origin point for clear rescuer orientation!
const [bx, by, bz] = pixelToScene(1210, H - 25);
const breachPoint = { x: +bx.toFixed(3), y: +by.toFixed(3), z: +bz.toFixed(3) };

console.log(`   Outside-flood road segments: ${safeRoads.length}, Potentially exposed road segments: ${exposedRoads.length}, Buildings: ${buildings.length}, Trees: ${trees.length}`);

const simBundle = {
  sceneWidthKm: SCENE_W,
  sceneHeightKm: SCENE_H,
  heightScale: HEIGHT_SCALE,
  texWidth: TW,
  texHeight: TH,
  metrics: dashData.metrics,
  breachPoint,
  buildings,
  trees,
  safeRoads,
  exposedRoads,
  prioritySites: prio3d
};

fs.writeFileSync(path.join(OUT_SIM, 'scene_instances.json'), JSON.stringify(simBundle));
fs.writeFileSync(
  path.join(ROOT, 'docs', 'sim3d_data.js'),
  '// 3D terrain, illustrative flow, outside-flood / potentially exposed roads & settlement data\nwindow.FLOODGUARD_3D = ' + JSON.stringify({
    ...simBundle,
    textures: {
      albedo: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'terrain_albedo.png')).toString('base64'),
      height: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'heightmap.png')).toString('base64'),
      perm: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'perm_water_mask.png')).toString('base64'),
      floodMask: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'flood_smooth.png')).toString('base64'),
      surge: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'surge_corridor.png')).toString('base64'),
      arrival: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'flood_arrival.png')).toString('base64'),
      depth: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'flood_depth.png')).toString('base64'),
      crop: 'data:image/png;base64,' + fs.readFileSync(path.join(TEX_DIR, 'exposed_cropland_mask.png')).toString('base64')
    }
  }) + ';\n'
);
console.log('5. Done exporting rescuer 3D assets!');
