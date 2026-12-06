/**
 * FloodGuard — Reproducible Sardoba Flood Impact Analysis Pipeline
 * Uzspace Hackathon — Challenge 1: Flood Impact Analysis
 *
 * Computes all metrics strictly inside 01_aoi/pilot_boundary.gpkg in EPSG:32642 (UTM Zone 42N),
 * exports all 7 required deliverables in outputs/, and updates docs/data.js + PNG overlays.
 *
 * Zero external npm packages required (uses built-in Node.js fs, zlib, node:sqlite).
 */

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');
const { DatabaseSync } = require('node:sqlite');

const ROOT = path.resolve(__dirname, '..');
const PACK_CANDIDATES = [
  path.join(ROOT, 'data_pack', 'uzspace_ch1_sardoba_flood_pack'),
  path.join(ROOT, 'uzspace_ch1_sardoba_flood_pack'),
  path.join(ROOT, 'data', 'uzspace_ch1_sardoba_flood_pack'),
  path.join(ROOT, 'data')
];
const PACK_DIR = PACK_CANDIDATES.find(d => fs.existsSync(path.join(d, '02_sar', 's1a_pre_20200423_vv_db.tif')));
if (!PACK_DIR) {
  console.error('ERROR: Local Data Pack not found. Unpack uzspace_ch1_sardoba_flood_pack.zip into data_pack/.');
  process.exit(1);
}

const OUT_DIR = path.join(ROOT, 'outputs');
const DASH_DIR = path.join(ROOT, 'docs');
const ASSET_DIR = path.join(DASH_DIR, 'assets');
fs.mkdirSync(OUT_DIR, { recursive: true });
fs.mkdirSync(ASSET_DIR, { recursive: true });

// ============================================================================
// 1. GeoTIFF Reader & Writer (EPSG:32642, Tiled Deflate, Predictor 2 & 3)
// ============================================================================
function readGeoTiff(relPath) {
  const fullPath = path.join(PACK_DIR, relPath);
  const buf = fs.readFileSync(fullPath);
  const le = buf.toString('ascii', 0, 2) === 'II';
  const u16 = o => le ? buf.readUInt16LE(o) : buf.readUInt16BE(o);
  const u32 = o => le ? buf.readUInt32LE(o) : buf.readUInt32BE(o);
  const f64 = o => le ? buf.readDoubleLE(o) : buf.readDoubleBE(o);

  const ifd = u32(4);
  const n = u16(ifd);
  const tags = {};
  for (let i = 0; i < n; i++) {
    const p = ifd + 2 + i * 12;
    const tag = u16(p), type = u16(p + 2), cnt = u32(p + 4);
    const val = (cnt === 1 && type === 3) ? u16(p + 8) : u32(p + 8);
    tags[tag] = { type, cnt, val };
  }

  const W = tags[256].val, H = tags[257].val;
  const bps = tags[258].val;
  const pred = tags[317] ? tags[317].val : 1;
  const tw = tags[322].val, th = tags[323].val;
  const nTiles = tags[324].cnt;
  const tileOffsets = [], tileCounts = [];
  for (let i = 0; i < nTiles; i++) {
    tileOffsets.push(u32(tags[324].val + i * 4));
    tileCounts.push(u32(tags[325].val + i * 4));
  }
  const dx = f64(tags[33550].val), dy = f64(tags[33550].val + 8);
  const x0 = f64(tags[33922].val + 24), y0 = f64(tags[33922].val + 32);

  // Extract raw GeoKey metadata blobs so we can write standard EPSG:32642 GeoTIFFs
  const geoMeta = {
    pixelScale: buf.subarray(tags[33550].val, tags[33550].val + 24),
    tiepoint: buf.subarray(tags[33922].val, tags[33922].val + 48),
    geoKeyDir: buf.subarray(tags[34735].val, tags[34735].val + tags[34735].cnt * 2),
    geoAscii: buf.subarray(tags[34737].val, tags[34737].val + tags[34737].cnt)
  };

  const tilesAcross = Math.ceil(W / tw);
  const out = bps === 32 ? new Float32Array(W * H) : new Uint8Array(W * H);
  const tmp = new Uint8Array(4), dv = new DataView(tmp.buffer);

  for (let t = 0; t < nTiles; t++) {
    const raw = zlib.inflateSync(buf.subarray(tileOffsets[t], tileOffsets[t] + tileCounts[t]));
    const tx = (t % tilesAcross) * tw, ty = Math.floor(t / tilesAcross) * th;
    if (bps === 8) {
      if (pred === 2) {
        for (let r = 0; r < th; r++) {
          const ro = r * tw;
          for (let c = 1; c < tw; c++) raw[ro + c] = (raw[ro + c] + raw[ro + c - 1]) & 0xff;
        }
      }
      for (let r = 0; r < th; r++) {
        const y = ty + r;
        if (y >= H) break;
        const maxC = Math.min(tw, W - tx), ro = r * tw, dst = y * W + tx;
        for (let c = 0; c < maxC; c++) out[dst + c] = raw[ro + c];
      }
    } else {
      const rb = tw * 4;
      for (let r = 0; r < th; r++) {
        const ro = r * rb;
        if (pred === 3) {
          for (let i = 1; i < rb; i++) raw[ro + i] = (raw[ro + i] + raw[ro + i - 1]) & 0xff;
        }
        const y = ty + r;
        if (y >= H) continue;
        const maxC = Math.min(tw, W - tx), dst = y * W + tx;
        for (let c = 0; c < maxC; c++) {
          tmp[0] = raw[ro + c];
          tmp[1] = raw[ro + tw + c];
          tmp[2] = raw[ro + 2 * tw + c];
          tmp[3] = raw[ro + 3 * tw + c];
          out[dst + c] = dv.getFloat32(0, false);
        }
      }
    }
  }
  return { W, H, dx, dy, x0, y0, data: out, geoMeta };
}

function writeUint8GeoTiff(outPath, W, H, arr, geoMeta, nodataStr = '255\0') {
  const tw = 256, th = 256;
  const tilesX = Math.ceil(W / tw), tilesY = Math.ceil(H / th);
  const nTiles = tilesX * tilesY;
  const compTiles = [];

  for (let ty = 0; ty < tilesY; ty++) {
    for (let tx = 0; tx < tilesX; tx++) {
      const tile = Buffer.alloc(tw * th, 0);
      for (let r = 0; r < th; r++) {
        const y = ty * th + r;
        if (y >= H) continue;
        const maxC = Math.min(tw, W - tx * tw);
        const srcOff = y * W + tx * tw;
        for (let c = 0; c < maxC; c++) tile[r * tw + c] = arr[srcOff + c];
      }
      compTiles.push(zlib.deflateSync(tile, { level: 6 }));
    }
  }

  // Build IFD (15 tags sorted in ascending tag order)
  const nodataBuf = Buffer.from(nodataStr, 'ascii');
  const nTags = 15;
  const ifdOffset = 8;
  const ifdSize = 2 + nTags * 12 + 4;
  let cur = ifdOffset + ifdSize;
  const align2 = n => (n % 2 === 0 ? n : n + 1);

  const offTileOffsets = cur; cur += nTiles * 4;
  const offTileCounts = cur; cur += nTiles * 4;
  const offPixelScale = cur; cur += geoMeta.pixelScale.length;
  const offTiepoint = cur; cur += geoMeta.tiepoint.length;
  const offGeoKeyDir = cur; cur = align2(cur + geoMeta.geoKeyDir.length);
  const offGeoAscii = cur; cur = align2(cur + geoMeta.geoAscii.length);
  const offNodata = cur; cur = align2(cur + nodataBuf.length);

  const tileDataOffsets = [];
  for (const ct of compTiles) {
    tileDataOffsets.push(cur);
    cur += ct.length;
  }

  const out = Buffer.alloc(cur);
  out.write('II', 0, 'ascii');
  out.writeUInt16LE(42, 2);
  out.writeUInt32LE(ifdOffset, 4);
  out.writeUInt16LE(nTags, ifdOffset);

  const entries = [
    [256, 4, 1, W],                                   // ImageWidth
    [257, 4, 1, H],                                   // ImageLength
    [258, 3, 1, 8],                                   // BitsPerSample
    [259, 3, 1, 8],                                   // Compression = Deflate
    [262, 3, 1, 1],                                   // Photometric = MinIsBlack
    [277, 3, 1, 1],                                   // SamplesPerPixel
    [284, 3, 1, 1],                                   // PlanarConfiguration
    [322, 3, 1, tw],                                  // TileWidth
    [323, 3, 1, th],                                  // TileLength
    [324, 4, nTiles, offTileOffsets],                 // TileOffsets
    [325, 4, nTiles, offTileCounts],                  // TileByteCounts
    [339, 3, 1, 1],                                   // SampleFormat = UInt
    [33550, 12, 3, offPixelScale],                    // ModelPixelScaleTag
    [33922, 12, 6, offTiepoint],                      // ModelTiepointTag
    [34735, 3, geoMeta.geoKeyDir.length / 2, offGeoKeyDir] // GeoKeyDirectoryTag
  ];
  // Also include GeoAsciiParamsTag (34737) & GDAL_NODATA (42113) -> total 17 tags!
  // Let's rebuild cleanly with 17 tags:
  return writeUint8GeoTiffFull(outPath, W, H, compTiles, geoMeta, nodataBuf, tw, th);
}

function writeUint8GeoTiffFull(outPath, W, H, compTiles, geoMeta, nodataBuf, tw, th) {
  const nTiles = compTiles.length;
  const nTags = 17;
  const ifdOffset = 8;
  const ifdSize = 2 + nTags * 12 + 4;
  const align2 = n => (n % 2 === 0 ? n : n + 1);
  let cur = ifdOffset + ifdSize;

  const offTileOffsets = cur; cur += nTiles * 4;
  const offTileCounts = cur; cur += nTiles * 4;
  const offPixelScale = cur; cur += geoMeta.pixelScale.length;
  const offTiepoint = cur; cur += geoMeta.tiepoint.length;
  const offGeoKeyDir = cur; cur = align2(cur + geoMeta.geoKeyDir.length);
  const offGeoAscii = cur; cur = align2(cur + geoMeta.geoAscii.length);
  const offNodata = cur; cur = align2(cur + nodataBuf.length);

  const tileDataOffsets = [];
  for (const ct of compTiles) {
    tileDataOffsets.push(cur);
    cur += ct.length;
  }

  const out = Buffer.alloc(cur);
  out.write('II', 0, 'ascii');
  out.writeUInt16LE(42, 2);
  out.writeUInt32LE(ifdOffset, 4);
  out.writeUInt16LE(nTags, ifdOffset);

  const entries = [
    [256, 4, 1, W],
    [257, 4, 1, H],
    [258, 3, 1, 8],
    [259, 3, 1, 8],
    [262, 3, 1, 1],
    [277, 3, 1, 1],
    [284, 3, 1, 1],
    [322, 3, 1, tw],
    [323, 3, 1, th],
    [324, 4, nTiles, offTileOffsets],
    [325, 4, nTiles, offTileCounts],
    [339, 3, 1, 1],
    [33550, 12, 3, offPixelScale],
    [33922, 12, 6, offTiepoint],
    [34735, 3, geoMeta.geoKeyDir.length / 2, offGeoKeyDir],
    [34737, 2, geoMeta.geoAscii.length, offGeoAscii],
    [42113, 2, nodataBuf.length, offNodata]
  ];

  entries.forEach((e, idx) => {
    const p = ifdOffset + 2 + idx * 12;
    out.writeUInt16LE(e[0], p);
    out.writeUInt16LE(e[1], p + 2);
    out.writeUInt32LE(e[2], p + 4);
    if (e[2] === 1 && e[1] === 3) {
      out.writeUInt16LE(e[3], p + 8);
      out.writeUInt16LE(0, p + 10);
    } else {
      out.writeUInt32LE(e[3], p + 8);
    }
  });
  out.writeUInt32LE(0, ifdOffset + 2 + nTags * 12);

  for (let i = 0; i < nTiles; i++) {
    out.writeUInt32LE(tileDataOffsets[i], offTileOffsets + i * 4);
    out.writeUInt32LE(compTiles[i].length, offTileCounts + i * 4);
    compTiles[i].copy(out, tileDataOffsets[i]);
  }
  geoMeta.pixelScale.copy(out, offPixelScale);
  geoMeta.tiepoint.copy(out, offTiepoint);
  geoMeta.geoKeyDir.copy(out, offGeoKeyDir);
  geoMeta.geoAscii.copy(out, offGeoAscii);
  nodataBuf.copy(out, offNodata);

  fs.writeFileSync(outPath, out);
}

// ============================================================================
// 2. Exact WGS84 / UTM Zone 42N (EPSG:32642) -> WGS84 (EPSG:4326) Converter
// ============================================================================
function utm42ToLonLat(easting, northing) {
  const a = 6378137.0;
  const f = 1 / 298.257223563;
  const e2 = 2 * f - f * f;
  const ep2 = e2 / (1 - e2);
  const k0 = 0.9996;
  const lon0 = (69 * Math.PI) / 180; // Zone 42 central meridian = 69E

  const x = easting - 500000.0;
  const y = northing;
  const M = y / k0;
  const e1 = (1 - Math.sqrt(1 - e2)) / (1 + Math.sqrt(1 - e2));
  const mu = M / (a * (1 - e2 / 4 - (3 * e2 * e2) / 64 - (5 * e2 * e2 * e2) / 256));

  const phi1 = mu
    + ((3 * e1) / 2 - (27 * Math.pow(e1, 3)) / 32) * Math.sin(2 * mu)
    + ((21 * e1 * e1) / 16 - (55 * Math.pow(e1, 4)) / 32) * Math.sin(4 * mu)
    + ((151 * Math.pow(e1, 3)) / 96) * Math.sin(6 * mu)
    + ((1097 * Math.pow(e1, 4)) / 512) * Math.sin(8 * mu);

  const sinP = Math.sin(phi1), cosP = Math.cos(phi1), tanP = Math.tan(phi1);
  const N1 = a / Math.sqrt(1 - e2 * sinP * sinP);
  const T1 = tanP * tanP;
  const C1 = ep2 * cosP * cosP;
  const R1 = (a * (1 - e2)) / Math.pow(1 - e2 * sinP * sinP, 1.5);
  const D = x / (N1 * k0);

  const lat = phi1 - ((N1 * tanP) / R1) * (
    (D * D) / 2
    - ((5 + 3 * T1 + 10 * C1 - 4 * C1 * C1 - 9 * ep2) * Math.pow(D, 4)) / 24
    + ((61 + 90 * T1 + 298 * C1 + 45 * T1 * T1 - 252 * ep2 - 3 * C1 * C1) * Math.pow(D, 6)) / 720
  );
  const lon = lon0 + (
    D
    - ((1 + 2 * T1 + C1) * Math.pow(D, 3)) / 6
    + ((5 - 2 * C1 + 28 * T1 - 3 * C1 * C1 + 8 * ep2 + 24 * T1 * T1) * Math.pow(D, 5)) / 120
  ) / cosP;

  return [+(lon * 180 / Math.PI).toFixed(6), +(lat * 180 / Math.PI).toFixed(6)];
}

// ============================================================================
// 3. Pure-Node RGBA PNG Encoder (for Dashboard SAR & Flood Overlays)
// ============================================================================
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

function writeGrayPng(outPath, w, h, gray) {
  const raw = Buffer.alloc(h * (1 + w));
  for (let y = 0; y < h; y++) {
    const rowOff = y * (1 + w);
    raw[rowOff] = 0;
    Buffer.from(gray.buffer, gray.byteOffset + y * w, w).copy(raw, rowOff + 1);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; ihdr[9] = 0; // 8-bit Grayscale
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const idat = zlib.deflateSync(raw, { level: 6 });
  const buf = Buffer.concat([sig, pngChunk('IHDR', ihdr), pngChunk('IDAT', idat), pngChunk('IEND', Buffer.alloc(0))]);
  fs.writeFileSync(outPath, buf);
  return buf;
}

function writeRgbaPng(outPath, w, h, rgba) {
  const raw = Buffer.alloc(h * (1 + w * 4));
  for (let y = 0; y < h; y++) {
    const rowOff = y * (1 + w * 4);
    raw[rowOff] = 0; // filter None
    Buffer.from(rgba.buffer, rgba.byteOffset + y * w * 4, w * 4).copy(raw, rowOff + 1);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4);
  ihdr[8] = 8; ihdr[9] = 6; // 8-bit RGBA
  const sig = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]);
  const idat = zlib.deflateSync(raw, { level: 6 });
  const buf = Buffer.concat([
    sig,
    pngChunk('IHDR', ihdr),
    pngChunk('IDAT', idat),
    pngChunk('IEND', Buffer.alloc(0))
  ]);
  fs.writeFileSync(outPath, buf);
  return buf;
}

// ============================================================================
// 4. Spatial Filtering & Connected Components
// ============================================================================
function boxFilter5x5(src, W, H) {
  const horiz = new Float32Array(W * H);
  const dst = new Float32Array(W * H);
  for (let y = 0; y < H; y++) {
    const ro = y * W;
    for (let x = 0; x < W; x++) {
      if (src[ro + x] < -900) { horiz[ro + x] = -9999; continue; }
      let s = 0, n = 0;
      for (let k = -2; k <= 2; k++) {
        const xx = x + k;
        if (xx >= 0 && xx < W && src[ro + xx] > -900) { s += src[ro + xx]; n++; }
      }
      horiz[ro + x] = s / n;
    }
  }
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      const idx = y * W + x;
      if (horiz[idx] < -900) { dst[idx] = -9999; continue; }
      let s = 0, n = 0;
      for (let k = -2; k <= 2; k++) {
        const yy = y + k;
        if (yy >= 0 && yy < H && horiz[yy * W + x] > -900) { s += horiz[yy * W + x]; n++; }
      }
      dst[idx] = s / n;
    }
  }
  return dst;
}

function cleanMaskConnectedComponents(mask, perm, W, H, minPatchPx = 25, maxHolePx = 8) {
  const N = W * H;
  const out = new Uint8Array(mask);

  // Step A: Fill tiny interior pinholes (<= maxHolePx, 4-connected non-flood not touching border and not perm water)
  const vis0 = new Uint8Array(N);
  const q = new Int32Array(N);
  for (let i = 0; i < N; i++) {
    if (out[i] !== 0 || vis0[i]) continue;
    let head = 0, tail = 0, touchesBorder = false, hasPerm = false;
    q[tail++] = i; vis0[i] = 1;
    while (head < tail) {
      const cur = q[head++];
      const x = cur % W, y = (cur - x) / W;
      if (x === 0 || x === W - 1 || y === 0 || y === H - 1) touchesBorder = true;
      if (perm[cur] === 1) hasPerm = true;
      const nbrs = [x > 0 ? cur - 1 : -1, x < W - 1 ? cur + 1 : -1, y > 0 ? cur - W : -1, y < H - 1 ? cur + W : -1];
      for (const nb of nbrs) {
        if (nb >= 0 && !vis0[nb] && out[nb] === 0) {
          vis0[nb] = 1; q[tail++] = nb;
        }
      }
    }
    if (!touchesBorder && !hasPerm && tail <= maxHolePx) {
      for (let k = 0; k < tail; k++) out[q[k]] = 1;
    }
  }

  // Step B: Remove small isolated patches (< minPatchPx, 4-connected so polygonization is clean & manifold)
  const compId = new Int32Array(N);
  const compSizes = [0];
  let nextId = 1;
  for (let i = 0; i < N; i++) {
    if (out[i] !== 1 || compId[i] !== 0) continue;
    let head = 0, tail = 0;
    q[tail++] = i; compId[i] = nextId;
    while (head < tail) {
      const cur = q[head++];
      const x = cur % W, y = (cur - x) / W;
      const nbrs = [x > 0 ? cur - 1 : -1, x < W - 1 ? cur + 1 : -1, y > 0 ? cur - W : -1, y < H - 1 ? cur + W : -1];
      for (const nb of nbrs) {
        if (nb >= 0 && out[nb] === 1 && compId[nb] === 0) {
          compId[nb] = nextId; q[tail++] = nb;
        }
      }
    }
    if (tail < minPatchPx) {
      for (let k = 0; k < tail; k++) { out[q[k]] = 0; compId[q[k]] = 0; }
    } else {
      compSizes[nextId] = tail;
      nextId++;
    }
  }
  return { mask: out, compId, compSizes };
}

// ============================================================================
// 5. Polygonize 4-Connected Raster Components -> Exact EPSG:32642 Polygons
// ============================================================================
function polygonizeComponents(mask, compId, numComps, W, H, x0, y0, dx, dy) {
  // Collect directed grid boundary edges per component ID c (1..numComps-1).
  // Grid vertex (vx, vy) in [0..W] x [0..H] maps to (x0 + vx*dx, y0 - vy*dy).
  // Around pixel (c, r) with mask==1 (where y goes DOWN as r increases, so geographic Y goes UP as r decreases):
  // Top edge (c,r)->(c+1,r): in geographic coords (x increases, y constant) -> CW!
  // Let's orient edges COUNTER-CLOCKWISE in geographic (X, Y) coordinates:
  // Pixel geographic box: X in [c, c+1], Y in [-r-1, -r]:
  // CCW outer loop around single pixel:
  //   bottom: (c, r+1) -> (c+1, r+1)
  //   right:  (c+1, r+1) -> (c+1, r)
  //   top:    (c+1, r) -> (c, r)
  //   left:   (c, r) -> (c, r+1)
  const edgesByComp = Array.from({ length: numComps }, () => []);

  for (let r = 0; r < H; r++) {
    const ro = r * W;
    for (let c = 0; c < W; c++) {
      if (mask[ro + c] !== 1) continue;
      const cid = compId[ro + c];
      // bottom (r+1)
      if (r === H - 1 || mask[(r + 1) * W + c] === 0) edgesByComp[cid].push([c, r + 1, c + 1, r + 1]);
      // right (c+1)
      if (c === W - 1 || mask[ro + c + 1] === 0) edgesByComp[cid].push([c + 1, r + 1, c + 1, r]);
      // top (r)
      if (r === 0 || mask[(r - 1) * W + c] === 0) edgesByComp[cid].push([c + 1, r, c, r]);
      // left (c)
      if (c === 0 || mask[ro + c - 1] === 0) edgesByComp[cid].push([c, r, c, r + 1]);
    }
  }

  const polygons = [];
  const VSTRIDE = W + 2;

  for (let cid = 1; cid < numComps; cid++) {
    const edges = edgesByComp[cid];
    if (!edges.length) continue;

    // Build outgoing adjacency map from start vertex key -> array of edge indices
    const adj = new Map();
    const used = new Uint8Array(edges.length);
    for (let i = 0; i < edges.length; i++) {
      const k = edges[i][1] * VSTRIDE + edges[i][0];
      let arr = adj.get(k);
      if (!arr) { arr = []; adj.set(k, arr); }
      arr.push(i);
    }

    const rings = [];
    for (let i = 0; i < edges.length; i++) {
      if (used[i]) continue;
      const pts = [];
      let curIdx = i;
      while (!used[curIdx]) {
        used[curIdx] = 1;
        const [x1, y1, x2, y2] = edges[curIdx];
        pts.push([x1, y1]);
        const nextKey = y2 * VSTRIDE + x2;
        const candidates = adj.get(nextKey);
        if (!candidates) break;
        let chosen = -1;
        if (candidates.length === 1) {
          if (!used[candidates[0]]) chosen = candidates[0];
        } else {
          // Saddle vertex (2 outgoing edges): turn RIGHT in screen / keep hugging interior of component cid!
          // Incoming vector (dxIn, dyIn) in grid coords (c right, r down):
          // Since interior of pixel is to the LEFT of CCW geographic edge (= RIGHT in screen y-down coords):
          // Right-turn in (c, r) y-down coords keeps the two diagonally-touching holes separate!
          const dxIn = x2 - x1, dyIn = y2 - y1;
          // Preferred right-turn direction in (c, r): (-dyIn, dxIn)
          const prefDx = -dyIn, prefDy = dxIn;
          for (const cand of candidates) {
            if (used[cand]) continue;
            if (edges[cand][2] - edges[cand][0] === prefDx && edges[cand][3] - edges[cand][1] === prefDy) {
              chosen = cand; break;
            }
          }
          if (chosen === -1) {
            for (const cand of candidates) if (!used[cand]) { chosen = cand; break; }
          }
        }
        if (chosen === -1) break;
        curIdx = chosen;
      }

      // Simplify collinear points along straight grid lines
      const simp = [];
      const m = pts.length;
      for (let k = 0; k < m; k++) {
        const prev = pts[(k - 1 + m) % m];
        const curr = pts[k];
        const next = pts[(k + 1) % m];
        if ((curr[0] - prev[0]) * (next[1] - curr[1]) === (curr[1] - prev[1]) * (next[0] - curr[0])) continue;
        simp.push([x0 + curr[0] * dx, y0 - curr[1] * dy]);
      }
      if (simp.length >= 3) {
        simp.push([simp[0][0], simp[0][1]]); // close ring
        let area2 = 0;
        for (let k = 0; k < simp.length - 1; k++) {
          area2 += simp[k][0] * simp[k + 1][1] - simp[k + 1][0] * simp[k][1];
        }
        rings.push({ coords: simp, signedArea: area2 * 0.5 });
      }
    }

    // Separate outer ring (signedArea > 0) and hole rings (signedArea < 0)
    const outers = rings.filter(r => r.signedArea > 0).sort((a, b) => b.signedArea - a.signedArea);
    const holes = rings.filter(r => r.signedArea < 0);
    if (outers.length > 0) {
      // 4-connected component has exactly 1 outer ring; attach all interior holes to it
      const polyRings = [outers[0].coords, ...holes.map(h => h.coords)];
      const netAreaM2 = outers[0].signedArea + holes.reduce((s, h) => s + h.signedArea, 0);
      polygons.push({ cid, rings: polyRings, areaHa: +(netAreaM2 / 10000).toFixed(4) });
    }
  }
  return polygons;
}

// ============================================================================
// 6. Exact Road Network Clipping in EPSG:32642 (Grid DDA Line Subdivision)
// ============================================================================
function parseGpkgMultiLineString(blob) {
  const b = Buffer.from(blob);
  const envSizes = [0, 32, 48, 48, 64];
  let off = 8 + envSizes[(b[3] >> 1) & 7];
  const le = b[off] === 1;
  const u32 = o => le ? b.readUInt32LE(o) : b.readUInt32BE(o);
  const f64 = o => le ? b.readDoubleLE(o) : b.readDoubleBE(o);
  const gType = u32(off + 1);
  off += 5;

  const lines = [];
  if (gType === 2) { // LineString
    const nPts = u32(off); off += 4;
    const pts = [];
    for (let i = 0; i < nPts; i++) { pts.push([f64(off), f64(off + 8)]); off += 16; }
    lines.push(pts);
  } else if (gType === 5) { // MultiLineString
    const nLines = u32(off); off += 4;
    for (let l = 0; l < nLines; l++) {
      const subLe = b[off] === 1;
      const su32 = o => subLe ? b.readUInt32LE(o) : b.readUInt32BE(o);
      const sf64 = o => subLe ? b.readDoubleLE(o) : b.readDoubleBE(o);
      const nPts = su32(off + 5); off += 9;
      const pts = [];
      for (let i = 0; i < nPts; i++) { pts.push([sf64(off), sf64(off + 8)]); off += 16; }
      lines.push(pts);
    }
  }
  return lines;
}

function clipLineToFloodMask(lines, mask, W, H, x0, y0, dx, dy) {
  const clippedLines = [];
  let totalLenM = 0;

  for (const pts of lines) {
    let curLine = null;
    for (let i = 0; i < pts.length - 1; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[i + 1];
      const segDx = x2 - x1, segDy = y2 - y1;
      const segLen = Math.hypot(segDx, segDy);
      if (segLen < 1e-9) continue;

      // Collect all grid line intersections t in (0, 1)
      const ts = [0, 1];
      if (Math.abs(segDx) > 1e-12) {
        const cMin = Math.ceil((Math.min(x1, x2) - x0) / dx);
        const cMax = Math.floor((Math.max(x1, x2) - x0) / dx);
        for (let c = cMin; c <= cMax; c++) {
          const gx = x0 + c * dx;
          const t = (gx - x1) / segDx;
          if (t > 1e-9 && t < 1 - 1e-9) ts.push(t);
        }
      }
      if (Math.abs(segDy) > 1e-12) {
        const rMin = Math.ceil((y0 - Math.max(y1, y2)) / dy);
        const rMax = Math.floor((y0 - Math.min(y1, y2)) / dy);
        for (let r = rMin; r <= rMax; r++) {
          const gy = y0 - r * dy;
          const t = (gy - y1) / segDy;
          if (t > 1e-9 && t < 1 - 1e-9) ts.push(t);
        }
      }
      ts.sort((a, b) => a - b);

      for (let k = 0; k < ts.length - 1; k++) {
        const ta = ts[k], tb = ts[k + 1];
        if (tb - ta < 1e-9) continue;
        const tm = 0.5 * (ta + tb);
        const xm = x1 + tm * segDx, ym = y1 + tm * segDy;
        const col = Math.floor((xm - x0) / dx);
        const row = Math.floor((y0 - ym) / dy);
        const inside = col >= 0 && col < W && row >= 0 && row < H && mask[row * W + col] === 1;
        if (inside) {
          const pa = [x1 + ta * segDx, y1 + ta * segDy];
          const pb = [x1 + tb * segDx, y1 + tb * segDy];
          totalLenM += (tb - ta) * segLen;
          if (!curLine) {
            curLine = [pa, pb];
          } else {
            const last = curLine[curLine.length - 1];
            if (Math.hypot(last[0] - pa[0], last[1] - pa[1]) < 1e-5) {
              curLine.push(pb);
            } else {
              clippedLines.push(curLine);
              curLine = [pa, pb];
            }
          }
        } else if (curLine) {
          clippedLines.push(curLine);
          curLine = null;
        }
      }
    }
    if (curLine) clippedLines.push(curLine);
  }
  return { clippedLines, totalLenM };
}

// ============================================================================
// 7. GeoPackage Binary Geometry Builders (POLYGON & MULTILINESTRING, EPSG:32642)
// ============================================================================
function buildGpkgHeader(srsId, minX, minY, maxX, maxY) {
  const hdr = Buffer.alloc(40);
  hdr.write('GP', 0, 'ascii');
  hdr[2] = 0;          // version 0
  hdr[3] = 0x03;       // little-endian (bit 0 = 1) + XY envelope (indicator 1 << 1 = 2) => 3
  hdr.writeInt32LE(srsId, 4);
  hdr.writeDoubleLE(minX, 8);
  hdr.writeDoubleLE(maxX, 16);
  hdr.writeDoubleLE(minY, 24);
  hdr.writeDoubleLE(maxY, 32);
  return hdr;
}

function encodeGpkgPolygon(rings, srsId = 32642) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  let byteLen = 9; // byteOrder(1) + wkbType(4) + numRings(4)
  for (const r of rings) {
    byteLen += 4 + r.length * 16;
    for (const [x, y] of r) {
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
    }
  }
  const wkb = Buffer.alloc(byteLen);
  let off = 0;
  wkb[off++] = 1; // LE
  wkb.writeUInt32LE(3, off); off += 4; // wkbPolygon
  wkb.writeUInt32LE(rings.length, off); off += 4;
  for (const r of rings) {
    wkb.writeUInt32LE(r.length, off); off += 4;
    for (const [x, y] of r) {
      wkb.writeDoubleLE(x, off); wkb.writeDoubleLE(y, off + 8); off += 16;
    }
  }
  return Buffer.concat([buildGpkgHeader(srsId, minX, minY, maxX, maxY), wkb]);
}

function encodeGpkgMultiLineString(lines, srsId = 32642) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  let byteLen = 9; // byteOrder(1) + wkbType(4) + numLineStrings(4)
  for (const l of lines) {
    byteLen += 9 + l.length * 16;
    for (const [x, y] of l) {
      if (x < minX) minX = x; if (x > maxX) maxX = x;
      if (y < minY) minY = y; if (y > maxY) maxY = y;
    }
  }
  const wkb = Buffer.alloc(byteLen);
  let off = 0;
  wkb[off++] = 1;
  wkb.writeUInt32LE(5, off); off += 4; // wkbMultiLineString
  wkb.writeUInt32LE(lines.length, off); off += 4;
  for (const l of lines) {
    wkb[off++] = 1;
    wkb.writeUInt32LE(2, off); off += 4; // wkbLineString
    wkb.writeUInt32LE(l.length, off); off += 4;
    for (const [x, y] of l) {
      wkb.writeDoubleLE(x, off); wkb.writeDoubleLE(y, off + 8); off += 16;
    }
  }
  return Buffer.concat([buildGpkgHeader(srsId, minX, minY, maxX, maxY), wkb]);
}

function createCleanGpkgFromTemplate(outPath, tableName, geomTypeName, description, minX, minY, maxX, maxY, createTableSql) {
  if (fs.existsSync(outPath)) fs.unlinkSync(outPath);
  fs.copyFileSync(path.join(PACK_DIR, '01_aoi', 'pilot_boundary.gpkg'), outPath);
  const db = new DatabaseSync(outPath);
  const triggers = db.prepare("SELECT name FROM sqlite_master WHERE type='trigger'").all();
  for (const tr of triggers) db.exec(`DROP TRIGGER IF EXISTS "${tr.name}"`);
  db.exec('DROP TABLE IF EXISTS "rtree_pilot_boundary_geom"');
  db.exec('DROP TABLE IF EXISTS "pilot_boundary"');
  db.exec("DELETE FROM gpkg_extensions WHERE table_name = 'pilot_boundary'");
  db.exec('DELETE FROM gpkg_geometry_columns');
  db.exec('DELETE FROM gpkg_ogr_contents');
  db.exec('DELETE FROM gpkg_contents');
  db.exec(createTableSql);
  db.prepare(`INSERT INTO gpkg_contents (table_name, data_type, identifier, description, last_change, min_x, min_y, max_x, max_y, srs_id)
    VALUES (?, 'features', ?, ?, '2026-12-05T12:00:00Z', ?, ?, ?, ?, 32642)`)
    .run(tableName, tableName, description, minX, minY, maxX, maxY);
  db.prepare(`INSERT INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m) VALUES (?, 'geom', ?, 32642, 0, 0)`).run(tableName, geomTypeName);
  return db;
}

// ============================================================================
// MAIN EXECUTION
// ============================================================================
console.log('1. Reading Sentinel-1A SAR & reference rasters...');
const preVV = readGeoTiff('02_sar/s1a_pre_20200423_vv_db.tif');
const postVV = readGeoTiff('02_sar/s1a_post_20200505_vv_db.tif');
const preVH = readGeoTiff('02_sar/s1a_pre_20200423_vh_db.tif');
const postVH = readGeoTiff('02_sar/s1a_post_20200505_vh_db.tif');
const perm = readGeoTiff('03_water/permanent_water_mask.tif');
const crop = readGeoTiff('04_exposure/cropland_mask_2020.tif');
const wc = readGeoTiff('04_exposure/worldcover_2020_10m.tif');

const { W, H, dx, dy, x0, y0 } = preVV;
const N = W * H;

console.log('2. Applying 5x5 spatial speckle filter & dual-pol flood rule...');
const preVVs = boxFilter5x5(preVV.data, W, H);
const postVVs = boxFilter5x5(postVV.data, W, H);
const preVHs = boxFilter5x5(preVH.data, W, H);
const postVHs = boxFilter5x5(postVH.data, W, H);

const rawFlood = new Uint8Array(N);
for (let i = 0; i < N; i++) {
  if (perm.data[i] === 1) continue; // Exclude permanent water & Sardoba Reservoir
  if (preVVs[i] < -900 || postVVs[i] < -900) continue;
  if (preVVs[i] <= -16.5 && preVHs[i] <= -22.5) continue; // Exclude pre-existing open water

  const dVV = postVVs[i] - preVVs[i];
  const dVH = postVHs[i] - preVHs[i];
  const primaryCond = (dVV <= -2.5 && postVVs[i] <= -14.2 && (dVH <= -2.0 || postVHs[i] <= -21.0));
  const smoothSoilCond = (dVH <= -3.5 && postVHs[i] <= -21.5 && postVVs[i] <= -15.0 && dVV <= -1.5);
  if (primaryCond || smoothSoilCond) rawFlood[i] = 1;
}

const { mask: newFlood, compId, compSizes } = cleanMaskConnectedComponents(rawFlood, perm.data, W, H, 25, 8);

// Compute Flood & Cropland Exposure Metrics (1 px = 10m x 10m = 100 m^2 = 0.01 ha)
let floodPx = 0, exposedCropPx = 0, permPx = 0;
const exposedCropMask = new Uint8Array(N);
for (let i = 0; i < N; i++) {
  if (perm.data[i] === 1) permPx++;
  if (newFlood[i] === 1) {
    floodPx++;
    if (crop.data[i] === 1) {
      exposedCropPx++;
      exposedCropMask[i] = 1;
    }
  }
}
const newlyFloodedAreaHa = +(floodPx * 0.01).toFixed(2);
const exposedCroplandHa = +(exposedCropPx * 0.01).toFixed(2);
console.log(`   Likely newly flooded area: ${newlyFloodedAreaHa} ha`);
console.log(`   Potentially exposed cropland: ${exposedCroplandHa} ha`);

// 3. Export GeoTIFF rasters (outputs/exposed_cropland.tif & outputs/new_flood_extent.tif)
console.log('3. Writing EPSG:32642 GeoTIFF & GeoPackage flood layers...');
writeUint8GeoTiff(path.join(OUT_DIR, 'exposed_cropland.tif'), W, H, exposedCropMask, crop.geoMeta, '255\0');
writeUint8GeoTiff(path.join(OUT_DIR, 'new_flood_extent.tif'), W, H, newFlood, crop.geoMeta, '255\0');

// Polygonize newFlood -> outputs/new_flood_extent.gpkg
const floodPolys = polygonizeComponents(newFlood, compId, compSizes.length, W, H, x0, y0, dx, dy);
const sumPolyHa = floodPolys.reduce((s, p) => s + p.areaHa, 0);
console.log(`   Polygonized ${floodPolys.length} flood polygons (vector area = ${sumPolyHa.toFixed(2)} ha vs raster = ${newlyFloodedAreaHa} ha)`);

{
  const gpkgPath = path.join(OUT_DIR, 'new_flood_extent.gpkg');
  const db = createCleanGpkgFromTemplate(
    gpkgPath,
    'new_flood_extent',
    'POLYGON',
    'Likely newly flooded area (permanent water excluded)',
    x0, y0 - H * dy, x0 + W * dx, y0,
    `CREATE TABLE "new_flood_extent" (
      "fid" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
      "geom" POLYGON,
      "patch_id" INTEGER,
      "area_ha" REAL,
      "pre_sar_date" TEXT,
      "post_sar_date" TEXT
    )`
  );
  db.exec('BEGIN');
  const ins = db.prepare('INSERT INTO "new_flood_extent" (geom, patch_id, area_ha, pre_sar_date, post_sar_date) VALUES (?, ?, ?, ?, ?)');
  for (const p of floodPolys) {
    ins.run(encodeGpkgPolygon(p.rings, 32642), p.cid, p.areaHa, '2020-04-23', '2020-05-05');
  }
  db.prepare(`INSERT INTO gpkg_ogr_contents (table_name, feature_count) VALUES ('new_flood_extent', ?)`).run(floodPolys.length);
  db.exec('COMMIT');
  db.close();
}

// 4. Clip OSM Roads against newFlood in EPSG:32642
console.log('4. Clipping OSM road network in EPSG:32642...');
const roadsDb = new DatabaseSync(path.join(PACK_DIR, '04_exposure', 'osm_roads.gpkg'), { readOnly: true });
const roadRows = roadsDb.prepare('SELECT fid, geom, osm_id, highway, name, ref, surface, is_drivable, length_m, length_km FROM osm_roads').all();
roadsDb.close();

const classStats = new Map();
for (const r of roadRows) {
  const key = `${r.highway}|${r.is_drivable ? 1 : 0}`;
  if (!classStats.has(key)) classStats.set(key, { highway: r.highway, is_drivable: !!r.is_drivable, total_km: 0, exposed_m: 0 });
  classStats.get(key).total_km += r.length_km;
}

const exposedRoadFeatures = [];
let exposedDrivableM = 0, exposedAllM = 0;

for (const r of roadRows) {
  const lines = parseGpkgMultiLineString(r.geom);
  const { clippedLines, totalLenM } = clipLineToFloodMask(lines, newFlood, W, H, x0, y0, dx, dy);
  if (totalLenM > 0.01 && clippedLines.length > 0) {
    exposedAllM += totalLenM;
    if (r.is_drivable) exposedDrivableM += totalLenM;
    const key = `${r.highway}|${r.is_drivable ? 1 : 0}`;
    classStats.get(key).exposed_m += totalLenM;

    // Representative midpoint of longest clipped sub-line for priority ranking & map popup
    let bestLine = clippedLines[0], bestL = 0;
    for (const cl of clippedLines) {
      let l = 0;
      for (let i = 0; i < cl.length - 1; i++) l += Math.hypot(cl[i + 1][0] - cl[i][0], cl[i + 1][1] - cl[i][1]);
      if (l > bestL) { bestL = l; bestLine = cl; }
    }
    const midPt = bestLine[Math.floor(bestLine.length / 2)];
    exposedRoadFeatures.push({
      osm_id: r.osm_id,
      highway: r.highway,
      name: r.name || '',
      ref: r.ref || '',
      surface: r.surface || '',
      is_drivable: r.is_drivable ? 1 : 0,
      exposed_length_m: +totalLenM.toFixed(2),
      exposed_length_km: +(totalLenM / 1000).toFixed(4),
      clippedLines,
      midUtm: midPt
    });
  }
}

const exposedDrivableRoadsKm = +(exposedDrivableM / 1000).toFixed(2);
const exposedAllRoadsKm = +(exposedAllM / 1000).toFixed(2);
console.log(`   Potentially exposed drivable roads (indicative): ${exposedDrivableRoadsKm} km`);
console.log(`   Potentially exposed all mapped roads (indicative): ${exposedAllRoadsKm} km`);

// Write outputs/exposed_roads.gpkg
{
  const gpkgPath = path.join(OUT_DIR, 'exposed_roads.gpkg');
  const db = createCleanGpkgFromTemplate(
    gpkgPath,
    'exposed_roads',
    'MULTILINESTRING',
    'Potentially exposed OSM road segments clipped to new flood extent (indicative)',
    x0, y0 - H * dy, x0 + W * dx, y0,
    `CREATE TABLE "exposed_roads" (
      "fid" INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
      "geom" MULTILINESTRING,
      "osm_id" INTEGER,
      "highway" TEXT,
      "name" TEXT,
      "ref" TEXT,
      "surface" TEXT,
      "is_drivable" BOOLEAN,
      "exposed_length_m" REAL,
      "exposed_length_km" REAL,
      "status_note" TEXT
    )`
  );
  db.exec('BEGIN');
  const ins = db.prepare(`INSERT INTO "exposed_roads" (geom, osm_id, highway, name, ref, surface, is_drivable, exposed_length_m, exposed_length_km, status_note)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'indicative (OSM postdates May 2020)')`);
  for (const f of exposedRoadFeatures) {
    ins.run(encodeGpkgMultiLineString(f.clippedLines, 32642), f.osm_id, f.highway, f.name, f.ref, f.surface, f.is_drivable, f.exposed_length_m, f.exposed_length_km);
  }
  db.prepare(`INSERT INTO gpkg_ogr_contents (table_name, feature_count) VALUES ('exposed_roads', ?)`).run(exposedRoadFeatures.length);
  db.exec('COMMIT');
  db.close();
}

// Write outputs/exposed_roads_by_class.csv
const roadsByClassArr = [...classStats.values()]
  .map(c => ({
    highway: c.highway,
    is_drivable: c.is_drivable,
    exposed_km: +(c.exposed_m / 1000).toFixed(3),
    total_aoi_km: +c.total_km.toFixed(2)
  }))
  .sort((a, b) => (b.is_drivable - a.is_drivable) || (b.exposed_km - a.exposed_km));

fs.writeFileSync(
  path.join(OUT_DIR, 'exposed_roads_by_class.csv'),
  ['highway,is_drivable,exposed_km', ...roadsByClassArr.map(r => `${r.highway},${r.is_drivable ? 'True' : 'False'},${r.exposed_km.toFixed(3)}`)].join('\n') + '\n'
);

// ============================================================================
// 5. 36-Point Self-Diagnostic Validation (No-Tuning Rule Strictly Honored)
// ============================================================================
console.log('5. Running self-diagnostic check across all 36 validation points...');
const valDb = new DatabaseSync(path.join(PACK_DIR, '05_validation', 'validation_points.gpkg'), { readOnly: true });
const valRows = valDb.prepare('SELECT * FROM validation_points ORDER BY point_id').all();
valDb.close();

let cntTP = 0, cntFP = 0, cntFN = 0, cntTN = 0, cntUnc = 0;
const valDetails = [];

for (const r of valRows) {
  const b = Buffer.from(r.geom);
  const off = 8 + [0, 32, 48, 48, 64][(b[3] >> 1) & 7];
  const le = b[off] === 1;
  const ux = le ? b.readDoubleLE(off + 5) : b.readDoubleBE(off + 5);
  const uy = le ? b.readDoubleLE(off + 13) : b.readDoubleBE(off + 13);
  const col = Math.min(W - 1, Math.max(0, Math.floor((ux - x0) / dx)));
  const row = Math.min(H - 1, Math.max(0, Math.floor((y0 - uy) / dy)));
  const idx = row * W + col;

  const predFlood = newFlood[idx] === 1;
  const modelOutput = predFlood ? 'flooded' : 'non_flooded';
  const ref = r.suggested_label;

  let category = '';
  let note = '';
  const dVV = +(postVVs[idx] - preVVs[idx]).toFixed(2);
  const dVH = +(postVHs[idx] - preVHs[idx]).toFixed(2);

  if (ref === 'uncertain') {
    category = 'uncertain_cases';
    cntUnc++;
    note = `Reference suggested_label=uncertain (S2 post MNDWI=${Number(r.s2_post_mndwi).toFixed(2)}); SAR dVV=${dVV} dB`;
  } else if (ref === 'flooded' && predFlood) {
    category = 'correctly_detected_flooding';
    cntTP++;
    note = `Clear specular backscatter drop (dVV=${dVV} dB, postVV=${postVVs[idx].toFixed(1)} dB)`;
  } else if (ref === 'non_flooded' && predFlood) {
    category = 'false_positives';
    cntFP++;
    note = `Likely wet irrigated parcel or 1-day flood advance between 4 May S2 and 5 May S1 (dVV=${dVV} dB)`;
  } else if (ref === 'flooded' && !predFlood) {
    category = 'missed_flooding';
    cntFN++;
    note = dVV < 0
      ? `Near-threshold miss: backscatter dropped but not past dVV<=-2.5 dB / postVV<=-14.2 dB (shallow or partly vegetated water) (dVV=${dVV} dB, postVV=${postVVs[idx].toFixed(1)} dB)`
      : `No backscatter drop: likely emergent vegetation/crop double-bounce or 1-day flood recession between 4 May S2 and 5 May S1 (dVV=${dVV} dB, postVV=${postVVs[idx].toFixed(1)} dB)`;
  } else {
    category = 'correctly_non_flooded';
    cntTN++;
    note = `Stable/higher backscatter over unflooded land (dVV=${dVV} dB)`;
  }

  valDetails.push({
    point_id: r.point_id,
    suggested_label: ref,
    model_output: modelOutput,
    category,
    lat: +Number(r.lat).toFixed(6),
    lon: +Number(r.lon).toFixed(6),
    stratum: r.stratum,
    s2_post_mndwi: +Number(r.s2_post_mndwi).toFixed(3),
    pre_vv_db: +preVVs[idx].toFixed(2),
    post_vv_db: +postVVs[idx].toFixed(2),
    delta_vv_db: dVV,
    delta_vh_db: dVH,
    notes: note
  });
}

console.log(`   Validation counts (sum=${cntTP + cntFP + cntFN + cntTN + cntUnc}): TP=${cntTP}, FP=${cntFP}, FN=${cntFN}, TN=${cntTN}, Uncertain=${cntUnc}`);

// Write outputs/validation_results.csv (exact required 4 columns first + diagnostic columns)
const csvEscape = v => /[,"\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
fs.writeFileSync(
  path.join(OUT_DIR, 'validation_results.csv'),
  [
    'point_id,suggested_label,model_output,category,lat,lon,delta_vv_db,notes',
    ...valDetails.map(v => [v.point_id, v.suggested_label, v.model_output, v.category, v.lat, v.lon, v.delta_vv_db, csvEscape(v.notes)].join(','))
  ].join('\n') + '\n'
);

// Write outputs/summary_metrics.csv matching 06_templates/summary_metrics_template.csv
fs.writeFileSync(
  path.join(OUT_DIR, 'summary_metrics.csv'),
  [
    'metric,value,unit,notes',
    `likely_newly_flooded_area,${newlyFloodedAreaHa.toFixed(2)},ha,Computed strictly inside 01_aoi/pilot_boundary.gpkg in EPSG:32642; excludes permanent_water_mask == 1 and reservoir drawdown`,
    `potentially_exposed_cropland,${exposedCroplandHa.toFixed(2)},ha,Intersection of new flood mask with 04_exposure/cropland_mask_2020.tif (ESA WorldCover 2020 class 40)`,
    `potentially_exposed_drivable_roads,${exposedDrivableRoadsKm.toFixed(2)},km,Indicative (OSM postdates May 2020); clipped length inside flood extent where is_drivable == True`,
    `potentially_exposed_all_roads,${exposedAllRoadsKm.toFixed(2)},km,Indicative (OSM postdates May 2020); clipped length across all highway classes in osm_roads.gpkg`,
    `diag_correctly_detected_flooding,${cntTP},count,Reference=flooded / Map=flooded (from 36 stratified validation points; sample count only)`,
    `diag_false_positives,${cntFP},count,Reference=non_flooded / Map=flooded (wet May irrigation or 1-day flood spread)`,
    `diag_missed_flooding,${cntFN},count,Reference=flooded / Map=non_flooded (2 with no backscatter drop: double-bounce or 1-day recession; 2 near-threshold drops)`,
    `diag_correctly_non_flooded,${cntTN},count,Reference=non_flooded / Map=non_flooded`,
    `diag_uncertain_cases,${cntUnc},count,Strictly points with Reference suggested_label == uncertain`
  ].join('\n') + '\n'
);

// ============================================================================
// 5b. Development-set check (10 dev points = the ONLY points used for tuning)
//     + threshold sensitivity (dev points and total area only; validation set NOT used)
// ============================================================================
console.log('5b. Development-set check & threshold sensitivity (dev_examples.gpkg only)...');
function readGpkgPointUtm(geomBlob) {
  const b = Buffer.from(geomBlob);
  const off = 8 + [0, 32, 48, 48, 64][(b[3] >> 1) & 7];
  const le = b[off] === 1;
  return [le ? b.readDoubleLE(off + 5) : b.readDoubleBE(off + 5), le ? b.readDoubleLE(off + 13) : b.readDoubleBE(off + 13)];
}
const devDb = new DatabaseSync(path.join(PACK_DIR, '05_validation', 'dev_examples.gpkg'), { readOnly: true });
const devRows = devDb.prepare('SELECT * FROM dev_examples ORDER BY point_id').all();
devDb.close();
const devIdx = devRows.map(r => {
  const [ux, uy] = readGpkgPointUtm(r.geom);
  const col = Math.min(W - 1, Math.max(0, Math.floor((ux - x0) / dx)));
  const row = Math.min(H - 1, Math.max(0, Math.floor((y0 - uy) / dy)));
  return row * W + col;
});

function detectFlood(p) {
  const m = new Uint8Array(N);
  for (let i = 0; i < N; i++) {
    if (perm.data[i] === 1) continue;
    if (preVVs[i] < -900 || postVVs[i] < -900) continue;
    if (preVVs[i] <= -16.5 && preVHs[i] <= -22.5) continue;
    const dVV = postVVs[i] - preVVs[i];
    const dVH = postVHs[i] - preVHs[i];
    if ((dVV <= p.dVV && postVVs[i] <= p.postVV && (dVH <= -2.0 || postVHs[i] <= -21.0)) ||
        (dVH <= -3.5 && postVHs[i] <= -21.5 && postVVs[i] <= -15.0 && dVV <= -1.5)) m[i] = 1;
  }
  return cleanMaskConnectedComponents(m, perm.data, W, H, p.minPatch, 8).mask;
}
function devScore(mask) {
  let correct = 0, scored = 0;
  devRows.forEach((r, k) => {
    if (r.label === 'uncertain') return;
    scored++;
    if ((mask[devIdx[k]] === 1) === (r.label === 'flooded')) correct++;
  });
  return { correct, scored };
}

// Per-point dev results for the chosen parameters
fs.writeFileSync(
  path.join(OUT_DIR, 'dev_examples_results.csv'),
  [
    'point_id,label,model_output,result,delta_vv_db,post_vv_db,delta_vh_db,post_vh_db',
    ...devRows.map((r, k) => {
      const i = devIdx[k];
      const pred = newFlood[i] === 1 ? 'flooded' : 'non_flooded';
      const result = r.label === 'uncertain' ? 'uncertain_reference' : (pred === r.label ? 'correct' : 'incorrect');
      return [r.point_id, r.label, pred, result,
        (postVVs[i] - preVVs[i]).toFixed(2), postVVs[i].toFixed(2),
        (postVHs[i] - preVHs[i]).toFixed(2), postVHs[i].toFixed(2)].join(',');
    })
  ].join('\n') + '\n'
);

// One-at-a-time sensitivity of the main thresholds (validation points never consulted)
const baseParams = { dVV: -2.5, postVV: -14.2, minPatch: 25 };
const variants = [
  ['chosen', {}],
  ['dVV_-2.0', { dVV: -2.0 }], ['dVV_-3.0', { dVV: -3.0 }],
  ['postVV_-13.7', { postVV: -13.7 }], ['postVV_-14.7', { postVV: -14.7 }],
  ['minPatch_10px', { minPatch: 10 }], ['minPatch_50px', { minPatch: 50 }]
];
const sensRows = [];
for (const [name, ov] of variants) {
  const p = { ...baseParams, ...ov };
  const mask = name === 'chosen' ? newFlood : detectFlood(p);
  let px = 0;
  for (let i = 0; i < N; i++) if (mask[i] === 1) px++;
  const s = devScore(mask);
  sensRows.push([name, p.dVV, p.postVV, p.minPatch, (px * 0.01).toFixed(2),
    (((px - floodPx) / floodPx) * 100).toFixed(1), `${s.correct}/${s.scored}`].join(','));
}
fs.writeFileSync(
  path.join(OUT_DIR, 'threshold_sensitivity.csv'),
  ['variant,dvv_threshold_db,post_vv_threshold_db,min_patch_px,new_flood_ha,change_vs_chosen_pct,dev_correct'].concat(sensRows).join('\n') + '\n'
);
const devChosen = devScore(newFlood);
console.log(`   Dev points correct (chosen params): ${devChosen.correct}/${devChosen.scored} (+1 uncertain reference)`);

// Data context: NoData coverage inside the AOI grid
const nodataCount = arr => { let c = 0; for (let i = 0; i < N; i++) if (arr[i] < -900) c++; return c; };
console.log(`   NoData pixels in AOI grid: preVV=${nodataCount(preVV.data)}, postVV=${nodataCount(postVV.data)}, preVH=${nodataCount(preVH.data)}, postVH=${nodataCount(postVH.data)} of ${N}`);

// ============================================================================
// 6. Generate Top 12 Priority Inspection Locations (CSV + GeoJSON)
// ============================================================================
console.log('6. Selecting Top 12 ranked priority inspection locations...');
const candidates = [];

// A) Top major drivable road crossings (prioritize primary/secondary/tertiary/unclassified, spaced >= 2.5 km apart)
const hwWeight = { motorway: 50, trunk: 45, primary: 35, primary_link: 30, secondary: 25, secondary_link: 20, tertiary: 12, unclassified: 2.2, residential: 1.8, living_street: 1.5 };
const sortedRoads = [...exposedRoadFeatures]
  .filter(r => r.is_drivable && r.exposed_length_m >= 120)
  .sort((a, b) => (b.exposed_length_m * (hwWeight[b.highway] || 1)) - (a.exposed_length_m * (hwWeight[a.highway] || 1)));

const chosenRoadPts = [];
for (const r of sortedRoads) {
  if (chosenRoadPts.length >= 5) break;
  if (chosenRoadPts.some(p => Math.hypot(p.ux - r.midUtm[0], p.uy - r.midUtm[1]) < 2800)) continue;
  const [lon, lat] = utm42ToLonLat(r.midUtm[0], r.midUtm[1]);
  const col = Math.floor((r.midUtm[0] - x0) / dx), row = Math.floor((y0 - r.midUtm[1]) / dy);
  const dVV = +(postVVs[row * W + col] - preVVs[row * W + col]).toFixed(1);
  const roadLabel = [r.ref, r.name].filter(Boolean).join(' ') || `OSM #${r.osm_id}`;
  chosenRoadPts.push({
    ux: r.midUtm[0], uy: r.midUtm[1], lat, lon,
    asset_type: 'road',
    score: 96 - chosenRoadPts.length * 4,
    confidence: Math.abs(dVV) >= 4.0 ? 'high' : 'medium',
    priority_reason: `Potentially exposed ${r.highway} drivable road (${roadLabel}): ${Math.round(r.exposed_length_m)} m clipped inside new flood corridor`,
    notes: `S1A 2020-05-05 dVV=${dVV} dB; indicative OSM geometry${r.surface ? ', surface=' + r.surface : ''}`
  });
}
candidates.push(...chosenRoadPts);

// B) Settlement edges (WorldCover 2020 == 50 Built-up adjacent to new flood clusters)
// Grid scan in 1 km blocks to find strongest flood + built-up contact zones
const blockW = 100, blockH = 100; // 1km x 1km blocks
const settleBlocks = [];
for (let by = 0; by < Math.floor(H / blockH); by++) {
  for (let bx = 0; bx < Math.floor(W / blockW); bx++) {
    let builtNearFlood = 0, floodInBlk = 0, sumX = 0, sumY = 0;
    for (let y = by * blockH + 2; y < (by + 1) * blockH - 2; y++) {
      for (let x = bx * blockW + 2; x < (bx + 1) * blockW - 2; x++) {
        const idx = y * W + x;
        if (newFlood[idx] === 1) floodInBlk++;
        if (wc.data[idx] === 50) {
          // Check if flood within 30m (3 px)
          let near = false;
          for (let ky = -3; ky <= 3 && !near; ky++) {
            for (let kx = -3; kx <= 3; kx++) {
              if (newFlood[(y + ky) * W + (x + kx)] === 1) { near = true; break; }
            }
          }
          if (near) { builtNearFlood++; sumX += x; sumY += y; }
        }
      }
    }
    if (builtNearFlood >= 25 && floodInBlk >= 150) {
      const cx = sumX / builtNearFlood, cy = sumY / builtNearFlood;
      settleBlocks.push({ builtNearFlood, floodHa: +(floodInBlk * 0.01).toFixed(1), ux: x0 + cx * dx, uy: y0 - cy * dy });
    }
  }
}
settleBlocks.sort((a, b) => b.builtNearFlood - a.builtNearFlood);
const chosenSettle = [];
for (const sb of settleBlocks) {
  if (chosenSettle.length >= 3) break;
  if ([...candidates, ...chosenSettle].some(p => Math.hypot(p.ux - sb.ux, p.uy - sb.uy) < 3000)) continue;
  const [lon, lat] = utm42ToLonLat(sb.ux, sb.uy);
  chosenSettle.push({
    ux: sb.ux, uy: sb.uy, lat, lon,
    asset_type: 'settlement_edge',
    score: 93 - chosenSettle.length * 5,
    confidence: 'medium',
    priority_reason: `Settlement margin (WorldCover built-up ${(sb.builtNearFlood * 0.01).toFixed(2)} ha within 30 m of ${sb.floodHa} ha floodwater); verify potential double-bounce`,
    notes: 'S1A 2020-05-05; inspect structures & drainage embankments on ground (radar double-bounce may mask water)'
  });
}
candidates.push(...chosenSettle);

// C) Largest contiguous flooded cropland zones (by 3km x 3km agricultural sectors)
const cropSectors = [];
const secS = 300; // 3 km
for (let sy = 0; sy < Math.ceil(H / secS); sy++) {
  for (let sx = 0; sx < Math.ceil(W / secS); sx++) {
    let cPx = 0, sxSum = 0, sySum = 0;
    const yMax = Math.min(H, (sy + 1) * secS), xMax = Math.min(W, (sx + 1) * secS);
    for (let y = sy * secS; y < yMax; y++) {
      for (let x = sx * secS; x < xMax; x++) {
        if (exposedCropMask[y * W + x] === 1) { cPx++; sxSum += x; sySum += y; }
      }
    }
    if (cPx >= 8000) { // >= 80 ha flooded cropland in 3x3 km sector
      const cx = Math.round(sxSum / cPx), cy = Math.round(sySum / cPx);
      cropSectors.push({ cropHa: +(cPx * 0.01).toFixed(1), ux: x0 + cx * dx, uy: y0 - cy * dy, cx, cy });
    }
  }
}
cropSectors.sort((a, b) => b.cropHa - a.cropHa);
const chosenCrop = [];
for (const cs of cropSectors) {
  if (chosenCrop.length >= 3) break;
  if ([...candidates, ...chosenCrop].some(p => Math.hypot(p.ux - cs.ux, p.uy - cs.uy) < 4000)) continue;
  const [lon, lat] = utm42ToLonLat(cs.ux, cs.uy);
  const dVV = +(postVVs[cs.cy * W + cs.cx] - preVVs[cs.cy * W + cs.cx]).toFixed(1);
  chosenCrop.push({
    ux: cs.ux, uy: cs.uy, lat, lon,
    asset_type: 'cropland',
    score: 88 - chosenCrop.length * 5,
    confidence: 'high',
    priority_reason: `Major contiguous flooded cropland basin (${cs.cropHa} ha exposed cropland within 3x3 km sector)`,
    notes: `ESA WorldCover 2020 class 40; S1A 2020-05-05 centroid dVV=${dVV} dB`
  });
}
candidates.push(...chosenCrop);

// D) High-impact uncertain agricultural / irrigation margin zone for field verification
for (let by = 0; by < Math.floor(H / 200); by++) {
  for (let bx = 0; bx < Math.floor(W / 200); bx++) {
    let ambigPx = 0, sxSum = 0, sySum = 0;
    for (let y = by * 200; y < (by + 1) * 200; y++) {
      for (let x = bx * 200; x < (bx + 1) * 200; x++) {
        const i = y * W + x;
        const dVV = postVVs[i] - preVVs[i];
        if (perm.data[i] === 0 && crop.data[i] === 1 && dVV <= -1.8 && dVV > -2.8 && postVVs[i] <= -13.2 && postVVs[i] > -14.8) {
          ambigPx++; sxSum += x; sySum += y;
        }
      }
    }
    if (ambigPx >= 600) {
      const cx = Math.round(sxSum / ambigPx), cy = Math.round(sySum / ambigPx);
      const ux = x0 + cx * dx, uy = y0 - cy * dy;
      if (!candidates.some(p => Math.hypot(p.ux - ux, p.uy - uy) < 3000)) {
        const [lon, lat] = utm42ToLonLat(ux, uy);
        candidates.push({
          ux, uy, lat, lon,
          asset_type: 'mixed',
          score: 74,
          confidence: 'uncertain',
          priority_reason: `Ambiguous shallow-flood vs. May cotton/wheat irrigation zone (${(ambigPx * 0.01).toFixed(1)} ha near threshold margin) requiring field check`,
          notes: 'Moderate SAR drop (-1.8 to -2.8 dB); prioritize field / optical / Galileo GNSS verification'
        });
        break;
      }
    }
  }
  if (candidates.length >= 12) break;
}

candidates.sort((a, b) => b.score - a.score);
const priorityLocations = candidates.slice(0, 12).map((c, idx) => ({
  location_id: `FL-${String(idx + 1).padStart(3, '0')}`,
  lat: c.lat,
  lon: c.lon,
  asset_type: c.asset_type,
  priority_rank: idx + 1,
  priority_reason: c.priority_reason,
  confidence: c.confidence,
  notes: c.notes,
  impact_score: c.score
}));

fs.writeFileSync(
  path.join(OUT_DIR, 'priority_locations.csv'),
  [
    'location_id,lat,lon,asset_type,priority_rank,priority_reason,confidence,notes',
    ...priorityLocations.map(p => [
      p.location_id, p.lat, p.lon, p.asset_type, p.priority_rank,
      csvEscape(p.priority_reason), p.confidence, csvEscape(p.notes)
    ].join(','))
  ].join('\n') + '\n'
);

fs.writeFileSync(
  path.join(OUT_DIR, 'priority_locations.geojson'),
  JSON.stringify({
    type: 'FeatureCollection',
    name: 'priority_locations',
    crs: { type: 'name', properties: { name: 'urn:ogc:def:crs:OGC:1.3:CRS84' } },
    features: priorityLocations.map(p => ({
      type: 'Feature',
      properties: {
        location_id: p.location_id,
        lat: p.lat,
        lon: p.lon,
        asset_type: p.asset_type,
        priority_rank: p.priority_rank,
        priority_reason: p.priority_reason,
        confidence: p.confidence,
        notes: p.notes
      },
      geometry: { type: 'Point', coordinates: [p.lon, p.lat] }
    }))
  }, null, 2)
);

// ============================================================================
// 7. Generate Dashboard PNG Overlays (2x downsampled 1451 x 1509 crisp RGBA) & data.js
// ============================================================================
console.log('7. Rendering SAR & flood PNG overlays for 3D Web Dashboard...');
const PW = Math.floor(W / 2), PH = Math.floor(H / 2);
const preGray = new Uint8Array(PW * PH);
const postGray = new Uint8Array(PW * PH);
const floodRgba = new Uint8Array(PW * PH * 4);
const permRgba = new Uint8Array(PW * PH * 4);
const cropRgba = new Uint8Array(PW * PH * 4);

const dbToByte = v => Math.max(0, Math.min(255, Math.round(((v - (-24)) / ((-4) - (-24))) * 255)));

for (let py = 0; py < PH; py++) {
  const sy = py * 2;
  for (let px = 0; px < PW; px++) {
    const sx = px * 2;
    const idx = sy * W + sx;
    const pIdx = py * PW + px;
    const o = pIdx * 4;

    preGray[pIdx] = dbToByte(preVV.data[idx]);
    postGray[pIdx] = dbToByte(postVV.data[idx]);

    // Crisp Copernicus EMS cartographic styling for 2x2 block
    const fSum = newFlood[idx] + newFlood[idx + 1] + newFlood[idx + W] + newFlood[idx + W + 1];
    if (fSum > 0) {
      // Check if on boundary for crisp dark-blue shoreline stroke
      const isEdge = fSum < 4
        || (sy >= 2 && newFlood[(sy - 2) * W + sx] === 0)
        || (sy + 2 < H && newFlood[(sy + 2) * W + sx] === 0)
        || (sx >= 2 && newFlood[sy * W + (sx - 2)] === 0)
        || (sx + 2 < W && newFlood[sy * W + (sx + 2)] === 0);
      if (isEdge) {
        floodRgba[o] = 29; floodRgba[o + 1] = 78; floodRgba[o + 2] = 216; floodRgba[o + 3] = 240; // #1d4ed8 border
      } else {
        floodRgba[o] = 59; floodRgba[o + 1] = 130; floodRgba[o + 2] = 246; floodRgba[o + 3] = 185; // #3b82f6 fill
      }
    }
    const pAny = perm.data[idx] === 1 || perm.data[idx + 1] === 1 || perm.data[idx + W] === 1 || perm.data[idx + W + 1] === 1;
    if (pAny) {
      permRgba[o] = 13; permRgba[o + 1] = 148; permRgba[o + 2] = 136; permRgba[o + 3] = 215; // #0d9488 permanent water
    }
    const cAny = exposedCropMask[idx] || exposedCropMask[idx + 1] || exposedCropMask[idx + W] || exposedCropMask[idx + W + 1];
    if (cAny) {
      cropRgba[o] = 234; cropRgba[o + 1] = 88; cropRgba[o + 2] = 12; cropRgba[o + 3] = 195; // #ea580c exposed cropland
    }
  }
}

const bPre = writeGrayPng(path.join(ASSET_DIR, 'pre_sar_vv.png'), PW, PH, preGray);
const bPost = writeGrayPng(path.join(ASSET_DIR, 'post_sar_vv.png'), PW, PH, postGray);
const bFlood = writeRgbaPng(path.join(ASSET_DIR, 'new_flood.png'), PW, PH, floodRgba);
const bPerm = writeRgbaPng(path.join(ASSET_DIR, 'perm_water.png'), PW, PH, permRgba);
const bCrop = writeRgbaPng(path.join(ASSET_DIR, 'exposed_cropland.png'), PW, PH, cropRgba);

// Write data-URI bundle so file:/// double-click works in MapLibre GL Web Workers without CORS errors
fs.writeFileSync(
  path.join(DASH_DIR, 'overlays.js'),
  '// Base64 data URIs for zero-server file:/// compatibility in MapLibre GL JS\nwindow.FLOODGUARD_OVERLAYS = ' + JSON.stringify({
    preSar: 'data:image/png;base64,' + bPre.toString('base64'),
    postSar: 'data:image/png;base64,' + bPost.toString('base64'),
    floodPng: 'data:image/png;base64,' + bFlood.toString('base64'),
    permPng: 'data:image/png;base64,' + bPerm.toString('base64'),
    cropPng: 'data:image/png;base64,' + bCrop.toString('base64')
  }) + ';\n'
);

// Exact 4 raster corners in EPSG:4326 [topLeft, topRight, bottomRight, bottomLeft]
const rasterBounds = [
  utm42ToLonLat(x0, y0),
  utm42ToLonLat(x0 + W * dx, y0),
  utm42ToLonLat(x0 + W * dx, y0 - H * dy),
  utm42ToLonLat(x0, y0 - H * dy)
];

const aoiGeoJson = JSON.parse(fs.readFileSync(path.join(PACK_DIR, '01_aoi', 'pilot_boundary.geojson'), 'utf8'));

// Convert clipped exposed roads to WGS84 GeoJSON for interactive map display
const exposedRoadsGeoJson = {
  type: 'FeatureCollection',
  features: exposedRoadFeatures.map(f => ({
    type: 'Feature',
    properties: {
      osm_id: f.osm_id,
      highway: f.highway,
      name: f.name,
      ref: f.ref,
      is_drivable: f.is_drivable === 1,
      exposed_m: f.exposed_length_m
    },
    geometry: {
      type: 'MultiLineString',
      coordinates: f.clippedLines.map(line => line.map(([ux, uy]) => utm42ToLonLat(ux, uy)))
    }
  }))
};

const dashboardData = {
  isDemo: false,
  project: {
    teamName: 'FloodGuard',
    challenge: 'Challenge 1: Flood Impact Analysis — Sardoba Dam Breach',
    eventDate: '2020-05-01',
    preSarDate: '2020-04-23T01:30Z',
    postSarDate: '2020-05-05T01:30Z',
    opticalRefDates: '2020-04-19 vs. 2020-05-04 (Sentinel-2 L2A R034)',
    crs: 'EPSG:32642 (WGS 84 / UTM Zone 42N)',
    orbit: 'Sentinel-1A Orbit 151 (Descending), IW GRD gamma0 RTC (10 m, dB)',
    aoiAreaHa: 87612.54,
    permanentWaterHa: +(permPx * 0.01).toFixed(2)
  },
  metrics: {
    newlyFloodedAreaHa,
    exposedCroplandHa,
    exposedDrivableRoadsKm,
    exposedAllRoadsKm
  },
  mapCenter: [68.395, 40.485],
  mapZoom: 10.35,
  rasterBounds,
  rasterOverlays: {
    preSar: 'assets/pre_sar_vv.png',
    postSar: 'assets/post_sar_vv.png',
    floodPng: 'assets/new_flood.png',
    permPng: 'assets/perm_water.png',
    cropPng: 'assets/exposed_cropland.png'
  },
  pilotBoundary: aoiGeoJson,
  exposedRoads: exposedRoadsGeoJson,
  roadsByClass: roadsByClassArr,
  priorityLocations,
  validationSummary: [
    { category: 'Correctly detected flooding', ref: 'flooded', pred: 'flooded', count: cntTP, notes: 'Clear post-breach specular backscatter decrease (dVV <= -2.5 dB)' },
    { category: 'False positives', ref: 'non_flooded', pred: 'flooded', count: cntFP, notes: 'Wet May cotton/wheat irrigation or 1-day water advance (4 May S2 -> 5 May S1)' },
    { category: 'Missed flooding', ref: 'flooded', pred: 'non_flooded', count: cntFN, notes: 'VAL-04/06: no backscatter drop (double-bounce or 1-day recession); VAL-07/13: drop just short of thresholds' },
    { category: 'Correctly non-flooded', ref: 'non_flooded', pred: 'non_flooded', count: cntTN, notes: 'Dry agricultural plain & excluded reservoir drawdown' },
    { category: 'Uncertain cases', ref: 'uncertain', pred: 'Any', count: cntUnc, notes: 'Strictly points with reference suggested_label == uncertain' }
  ],
  validationPoints: valDetails
};

fs.writeFileSync(
  path.join(DASH_DIR, 'data.js'),
  '// Auto-generated by scripts/run_analysis.js from official Sardoba Local Data Pack\nwindow.FLOODGUARD_DATA = ' + JSON.stringify(dashboardData, null, 2) + ';\n'
);

console.log('\nDONE! All outputs written to outputs/ and docs/data.js updated.');
