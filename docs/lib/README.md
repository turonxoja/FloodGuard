# Vendored web libraries

The viewer has no build step, so third-party code is checked in here and loaded with
relative paths (GitHub Pages serves `/docs` as a static site).

| File | Library | Version | Source | License |
|---|---|---|---|---|
| `maplibre-gl.mjs` | MapLibre GL JS (ES module bundle) | **6.21.0** | `https://unpkg.com/maplibre-gl@6.21.0/dist/maplibre-gl.mjs` | BSD-3-Clause (`LICENSE.txt`) |
| `maplibre-gl-worker.mjs` | MapLibre GL JS web worker | **6.21.0** | `https://unpkg.com/maplibre-gl@6.21.0/dist/maplibre-gl-worker.mjs` | BSD-3-Clause |
| `maplibre-gl.css` | MapLibre GL JS stylesheet | **6.21.0** | `https://unpkg.com/maplibre-gl@6.21.0/dist/maplibre-gl.css` | BSD-3-Clause |
| `LICENSE.txt` | MapLibre GL JS license text | 6.21.0 | `https://unpkg.com/maplibre-gl@6.21.0/LICENSE.txt` | |

Notes:

- MapLibre v6 ships as ES modules only (no UMD `maplibre-gl.js`). The viewer imports it with
  `import * as maplibregl from '../lib/maplibre-gl.mjs'`. The worker is found automatically
  next to the module via `import.meta.url`, so both `.mjs` files must stay in this folder.
- v6 requires WebGL2. The viewer shows an error card if the browser cannot create a WebGL2 context.
- The only change to the upstream files: the trailing `//# sourceMappingURL=` comment was
  removed from both `.mjs` files, because the source maps are not vendored (they are about
  6 MB each) and browsers would otherwise log a 404 in the developer tools.
- Downloaded 2026-12-05. SHA-256 of the upstream files (before removing the comment):
  `maplibre-gl.mjs` 4e2ae64b895d3e7830fafb50b17a3ef4a11ccd648e5ddcc7c35d6263a4e4b8f1,
  `maplibre-gl-worker.mjs` ca8f8620e73ccfbb761624c9a54773630c7e2cff6ce1d2db52839a801aaddba8,
  `maplibre-gl.css` a90798a1953017790e590f7e1bd35ff103a8a4263972cb47290b78adf86f8c20.

To update: download the same three files for the new exact version, remove the
`sourceMappingURL` lines, and update this table.
