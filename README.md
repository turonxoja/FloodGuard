# FloodGuard — Sardoba Dam Breach Flood Impact Analysis & 3D Decision Support

> ### ▶ Live product: **[turonxoja.github.io/FloodGuard](https://turonxoja.github.io/FloodGuard/)**
> Opens in any browser, no installation. 3D rescue view directly: [turonxoja.github.io/FloodGuard/sim3d.html](https://turonxoja.github.io/FloodGuard/sim3d.html)

**Uzspace Hackathon — Challenge 1: Flood Impact Analysis (Flood Extent and Exposed Assets)**

---

## 1. Team & Roles

- **Team Name:** FloodGuard
- **Selected Challenge:** Challenge 1 — Flood Impact Analysis (Sardoba Dam Breach, Syrdarya Region, Uzbekistan)

| Name | GitHub | Role | Responsibilities |
|---|---|---|---|
| Erkinjon Abdullayev | [@abdullayeverkinjon7771-alt](https://github.com/abdullayeverkinjon7771-alt) | Presenter | Pitch and Q&A lead, slides and 3-minute video, project narrative (§2), final submission |
| Muhammadqodir Mirzaboyev | [@Mirzaboyev-testing](https://github.com/Mirzaboyev-testing) | Developer | Pipeline architecture and integration (`scripts/run_analysis.js`, `notebooks/sardoba_flood_analysis.ipynb`), priority-location selection (pipeline step 6), web/3D data export (`docs/data.js`, `scripts/export_3d_assets.js`), dependencies and reproducibility (`package.json`, `requirements.txt`) |
| Shagzodbek Shamsiyev | [@shaxzod2207](https://github.com/shaxzod2207) | Researcher | SAR flood-detection method: 5×5 speckle filter, dual-polarisation change rule (ΔVV ≤ −2.5 dB, PostVV ≤ −14.2 dB, VH confirmation) chosen on the 10 dev examples, permanent-water and reservoir-drawdown handling, connected-component cleanup. Data sources and limitations (§4–5) |
| Turonxoja Avazxonov | [@turonxoja](https://github.com/turonxoja) | Designer | 3D viewer UI/UX and visual design (`docs/`), legend and colour system, Blender scene and renders (`blender_sim/`), slide and video visuals |
| Umarxon Abitxonov | [@umarxon7887](https://github.com/umarxon7887) | Tester | Exposure checks (cropland hectares, clipped road km, vector/raster area cross-check), 36-point sample check and error analysis (`outputs/validation_results.csv`), output schema checks against `06_templates/`, fresh-clone reproduction test, viewer test on the demo laptop, repository and GitHub Pages |

Per-member detail, AI-use breakdown and Q&A preparation: [TEAM_CONTRIBUTIONS.md](TEAM_CONTRIBUTIONS.md).

---

## 2. Project Description & Proposed Solution

After the **1 May 2020 Sardoba Dam Breach** in Syrdarya Region, emergency response teams needed rapid, cloud-independent situational awareness across flat agricultural plains and regional road corridors in Sardoba, Akaltyn, and Mirzaabad districts.

**FloodGuard** provides:
1. **A Reproducible Dual-Polarization Sentinel-1A SAR Analysis Pipeline** (`scripts/run_analysis.js` and `notebooks/sardoba_flood_analysis.ipynb`) operating strictly inside `01_aoi/pilot_boundary.gpkg` (`87,612.54 ha`) in metric **`EPSG:32642` (WGS 84 / UTM Zone 42N)**.
2. **An Interactive Web Map & Operational Dashboard** (`docs/index.html`, zero-dependency HTML5 Canvas, EN/UZ) featuring:
   - Pre-event (`2020-04-23`) vs. post-event (`2020-05-05`) Sentinel-1A SAR comparison (Before / After / Split views);
   - Newly flooded land (`11,537.66 ha`) cleanly separated from permanent water (`2,269.92 ha`) and reservoir drawdown;
   - Potentially exposed cropland (`6,049.30 ha`) and clipped OpenStreetMap road segments (`38.12 km` drivable; `88.76 km` all mapped, marked **indicative**);
   - **Priority Inspection Queue** (`FL-001` to `FL-012`) with click-to-zoom on each site and CSV export;
   - Interactive **36-point self-diagnostic validation table** with per-point SAR dB values, error explanations and CSV export.
3. **A WebGL 3D Rescue Simulation** (`docs/sim3d.html`, no external 3D library): pre-breach, modelled surge, 5 May radar impact and present-state views; roads inside vs. outside the mapped flood (potentially exposed, not confirmed closed); 7,195 settlement footprints and 1,494 trees from WorldCover. The surge animation is an illustrative flow model; the 5 May state is the Sentinel-1 result.
4. **A Blender 4.0 photoreal scene builder** (`blender_sim/build_blender_scene.py`) for presentation stills.

> **Interpretation Rule:** An asset inside the mapped flood footprint is **potentially exposed** only. Satellite radar observations do not establish confirmed structural damage, road closure, or the presence of people.

---

## 3. Summary of Required Reporting Metrics (`EPSG:32642`)

All area and length metrics are computed strictly inside `01_aoi/pilot_boundary.gpkg` (`87,612.54 ha`) in `EPSG:32642`:

| Metric | Value | Unit | Context & Notes |
|---|---:|---|---|
| **Likely newly flooded area** | **11,537.66** | ha | Excludes `permanent_water_mask == 1` (`2,269.92 ha`) and Sardoba Reservoir drawdown |
| **Potentially exposed cropland** | **6,049.30** | ha | Intersected with `04_exposure/cropland_mask_2020.tif` (ESA WorldCover 2020 class 40 — exact event year) |
| **Potentially exposed drivable roads** | **38.12** | km | **Indicative** (OSM postdates May 2020); clipped inside flood footprint (`is_drivable == True`) |
| **Potentially exposed all mapped roads** | **88.76** | km | **Indicative** (OSM postdates May 2020); includes rural `track` (`45.25 km`) and `service` (`4.96 km`) |

### Exposed Roads Breakdown by OpenStreetMap `highway` Class (`outputs/exposed_roads_by_class.csv`)

| OSM `highway` | `is_drivable` | Exposed Length (km) | Total in Pilot AOI (km) |
|---|---|---:|---:|
| `unclassified` | True | 26.307 | 183.75 |
| `residential` | True | 5.631 | 180.02 |
| `trunk` (`A373a`) | True | 4.116 | 30.82 |
| `secondary` (`D045`, `KZ13-02`) | True | 1.488 | 49.49 |
| `living_street` | True | 0.327 | 62.94 |
| `tertiary` | True | 0.235 | 37.00 |
| `trunk_link` | True | 0.015 | 0.26 |
| `primary` / `primary_link` / `secondary_link` | True | 0.000 | 19.30 |
| `track` | False | 45.254 | 233.17 |
| `service` | False | 4.960 | 29.14 |
| `path` | False | 0.404 | 1.92 |
| `footway` | False | 0.020 | 4.98 |
| `construction` | False | 0.000 | 0.15 |

---

## 4. Methodology, Data Sources & Parameter Justification

### Data Sources (Official Sardoba Local Data Pack)
- **Pilot Boundary:** `01_aoi/pilot_boundary.gpkg` (`EPSG:32642`, `2903 × 3018` grid at `10 m × 10 m`).
- **Copernicus Sentinel-1A SAR (`02_sar/`):** Relative Orbit 151 (Descending), IW GRD radiometrically terrain-corrected `gamma0` in dB (`NoData = -9999.0`), pre-event `2020-04-23T01:30:08Z` vs. post-event `2020-05-05T01:30:08Z` (`VV` and `VH`).
- **Permanent Water Reference (`03_water/`):** `permanent_water_mask.tif` (`1` where EC JRC Global Surface Water occurrence ≥ 80% or ESA WorldCover 2020 == 80). Note: JRC occurrence alone misses recently filled portions of Sardoba Reservoir; combining JRC with WorldCover 2020 plus directional decrease prevents reservoir drawdown from inflating flood totals.
- **Exposure Layers (`04_exposure/`):** ESA WorldCover 2020 v100 (`cropland_mask_2020.tif`, class 40 Cropland; `worldcover_2020_10m.tif`, class 50 Built-up) and OpenStreetMap roads (`osm_roads.gpkg`).
- **Development & Validation Sets (`05_validation/`):** 10 labeled development points (`dev_examples.gpkg`) and 36 stratified validation points (`validation_points.gpkg` / `.csv`) derived from cloud-filtered Copernicus Sentinel-2 L2A (`2020-04-19` vs. `2020-05-04`). No Sentinel-2 imagery was used inside our flood detector, keeping the validation check independent.

### SAR Change-Detection Pipeline (Tuned Strictly on `dev_examples.gpkg` Only)
1. **Speckle Filtering (`5×5` Box Mean):** A `50 m × 50 m` local spatial mean is applied to `pre_vv`, `post_vv`, `pre_vh`, and `post_vh` to suppress single-look radar speckle while preserving road corridors and agricultural parcel edges.
2. **Permanent Water & Reservoir Drawdown Exclusion:** Pixels with `permanent_water_mask == 1` or pre-existing open water (`PreVV ≤ -16.5 dB` and `PreVH ≤ -22.5 dB`) are masked out. Detection strictly requires a **negative directional backscatter change** (`Post − Pre < 0`), preventing backscatter increases over drained reservoir margins from being misclassified.
3. **Dual-Polarization Thresholds:** Smooth open water acts as a specular reflector with low post-event backscatter in both polarizations, whereas rough-to-smooth dry soil changes or May furrow irrigation often drop in `VV` without reaching specular water ceilings. Exploring `DEV-01..DEV-10` only:
   - **Primary Specular Drop:** `ΔVV ≤ -2.5 dB` AND `PostVV ≤ -14.2 dB` AND (`ΔVH ≤ -2.0 dB` OR `PostVH ≤ -21.0 dB`).
   - **Smooth Pre-Event Bare-Soil Branch:** `ΔVH ≤ -3.5 dB` AND `PostVH ≤ -21.5 dB` AND `PostVV ≤ -15.0 dB` AND `ΔVV ≤ -1.5 dB` (captures pre-event smooth fallow parcels such as `DEV-01` where `PreVV` was already `-14.1 dB` while `VH` dropped `-6.05 dB`).
4. **Connected-Component Cleanup:** Interior pinholes `≤ 8 pixels` (`0.08 ha`) are filled, and isolated patches `< 25 pixels` (`0.25 ha`) are removed (`4-connected`), yielding `880` topologically clean flood polygons whose vector area (`11,537.66 ha`) matches the raster pixel count identically.

### Development-Set Check (the only points used for tuning — `outputs/dev_examples_results.csv`)
`node scripts/run_analysis.js` re-evaluates the final rule on all 10 development points every run. **8 of 9 labelled dev points are classified correctly**; `DEV-10` has an `uncertain` reference label.

| Point | Label | Map | ΔVV (dB) | Post VV (dB) | ΔVH (dB) | Post VH (dB) | Note |
|---|---|---|---:|---:|---:|---:|---|
| `DEV-01` | flooded | flooded | −3.22 | −17.30 | −6.05 | −22.45 | Caught only by the smooth-soil VH branch (pre-event VV already dark) |
| `DEV-02` | flooded | **non_flooded** | −0.10 | −11.30 | −0.60 | −20.01 | **Missed:** no backscatter drop at all on 5 May (likely vegetated/emergent flooding or water already gone); no threshold catches it without flooding dry fields, so we accepted this miss |
| `DEV-03`–`DEV-05` | flooded | flooded | −5.35 … −7.64 | −16.59 … −19.14 | −4.04 … −6.67 | ≤ −24.32 | Clear specular drop |
| `DEV-06`–`DEV-09` | non_flooded | non_flooded | −0.94 … +4.74 | −7.11 … −7.75 | −0.07 … +3.87 | ≥ −17.99 | Stable/rising backscatter on dry fields |
| `DEV-10` | uncertain | non_flooded | +0.47 | −9.04 | +3.62 | −13.82 | Not scored |

**Why these values:** the four clearly flooded dev points (`DEV-01`, `DEV-03`–`DEV-05`) have post-event VV ≤ −16.6 dB and ΔVV ≤ −3.2 dB, while dry dev points stay at VV ≈ −7 dB with ΔVV ≥ −0.94 dB. `ΔVV ≤ −2.5 dB` and `PostVV ≤ −14.2 dB` sit inside this gap, with margin on both sides. The VH condition rejects VV-only drops caused by wet or ploughed soil.

### Threshold Sensitivity (`outputs/threshold_sensitivity.csv`, validation set not used)
| Variant | New-flood area (ha) | Change vs. chosen | Dev correct |
|---|---:|---:|---:|
| **Chosen** (ΔVV −2.5, PostVV −14.2, min patch 25 px) | **11,537.66** | 0.0 % | 8/9 |
| ΔVV −2.0 / −3.0 dB | 11,668.34 / 11,353.04 | +1.1 % / −1.6 % | 8/9 |
| PostVV −13.7 / −14.7 dB | 11,854.59 / 11,166.68 | +2.7 % / −3.2 % | 8/9 |
| Min patch 10 / 50 px | 11,617.41 / 11,457.60 | +0.7 % / −0.7 % | 8/9 |

Moving any threshold by ±0.5 dB changes the flooded area by at most 3.2 %, so the headline numbers do not depend on one finely tuned value.

### Data Context & Coverage
| Layer | Date | Represents event date? | Coverage gaps |
|---|---|---|---|
| Sentinel-1A VV/VH (orbit 151, desc.) | 2020-04-23 / 2020-05-05 | Yes (4 days after breach, not the peak) | **None:** 0 NoData pixels in all four rasters across the 8,761,254-pixel AOI grid |
| Permanent water mask (JRC GSW ≥ 80 % or WorldCover 80) | JRC 1984–2020, WorldCover 2020 | Yes | JRC alone misses the recently filled reservoir; WorldCover fills it |
| Cropland (WorldCover 2020 class 40) | 2020 | Yes (same year) | Global 10 m product; small parcels and field edges may be misclassified |
| OSM roads | Current extract (post-2020) | **No → road totals are indicative** | Mapping completeness varies; rural tracks under-mapped |
| Validation reference (Sentinel-2 L2A) | 2020-04-19 / 2020-05-04 | 1 day before the SAR post image | Cloud-filtered with SCL; `expert_verified = False` for all points in the pack |

---

## 5. Self-Diagnostic Sample Check (All 36 Validation Points)

> **Constraint Note:** Sample counts describe the 36-point stratified check sample only and **must not** be interpreted as area-wide accuracy estimates. No threshold or parameter tuning was performed on the validation set.

| Diagnostic Category | Reference (`suggested_label`) | Map Output | Count | Concrete Examples & Notes |
|---|---|---|---:|---|
| **Correctly detected flooding** | `flooded` | `flooded` | **10** | `VAL-01` (`ΔVV = -9.69 dB`), `VAL-12` (`ΔVV = -11.24 dB`) — unmistakable open-water specular drop |
| **False positives** | `non_flooded` | `flooded` | **0** | `VAL-20` had `ΔVV = -4.14 dB` on unflooded land, successfully rejected by our dual-pol specular ceiling |
| **Missed flooding** | `flooded` | `non_flooded` | **4** | Two error types. **Bright on 5 May:** `VAL-04` (ΔVV = +5.13 dB, PostVV = −6.8 dB) and `VAL-06` (ΔVV = +1.26 dB, PostVV = −8.5 dB) show no drop at all (likely emergent crop double-bounce, or water gone between 4 May S2 and 5 May S1). **Near-threshold:** `VAL-07` (ΔVV = −2.15 dB, PostVV = −12.1 dB) and `VAL-13` (ΔVV = −1.96 dB, PostVV = −13.3 dB) did darken, but not past ΔVV ≤ −2.5 dB / PostVV ≤ −14.2 dB (shallow or partly vegetated water) |
| **Correctly non-flooded** | `non_flooded` | `non_flooded` | **14** | `VAL-15`, `VAL-17`, `VAL-26` — stable or rising backscatter over dry agricultural parcels |
| **Uncertain cases** | `uncertain` | Any (`non_flooded`) | **8** | `VAL-29`..`VAL-36` — counted strictly where reference `suggested_label == 'uncertain'` |
| **Total** | | | **36** | Mutually exclusive categories summing to 36 |

### Known Uncertainties & Limitations
1. **Acquisition Timing & 1-Day Validation Gap:** Sentinel-1A post-event imagery (`2020-05-05T01:30Z`) reflects conditions **4 days after** the 1 May breach rather than instantaneous peak flood extent everywhere. Moreover, the Sentinel-2 optical reference (`2020-05-04`) precedes the SAR pass by 1 day, during which shallow sheet water could recede or advance.
2. **Emergent Vegetation & Settlement Double-Bounce:** Flooded cotton/wheat canopies, orchard rows, and settlement walls can return *more* radar energy (double-bounce) instead of less. `VAL-04` and `VAL-06` stay bright on 5 May (PostVV −6.8 and −8.5 dB, ΔVV positive), so no decrease-based rule can catch them.
   **Conservative thresholds:** `VAL-07` and `VAL-13` darkened by about −2 dB (PostVV −12.1 and −13.3 dB) but stayed above our thresholds. Catching them would need both looser ΔVV *and* looser PostVV limits, which would also add dry fields with wet soil. We deliberately did not re-tune on validation points.
3. **May Cotton/Wheat Irrigation:** Active May irrigation lowers soil backscatter and creates ambiguity near detection boundaries (`FL-012` flagged explicitly for ground audit).
4. **Indicative Road Network:** OSM road vectors reflect post-2020 mapping completeness rather than exact May 2020 conditions. A road segment inside the flood footprint is **potentially exposed**, not confirmed closed; a segment outside it is not confirmed passable.
5. **Smooth Surfaces (Asphalt, Runways, Bare Smooth Soil):** Smooth surfaces also reflect radar away from the sensor and look dark, like water. Asphalt is dark on *both* dates, so the directional-decrease rule (ΔVV ≤ −2.5 dB) normally rejects it. Freshly smoothed or levelled fields between the two dates can still create false detections; the VH condition reduces but does not remove this risk.
6. **Radar Shadow & Layover:** The outflow plain is flat (no steep slopes facing away from the sensor), so radar shadow is negligible inside the AOI. We therefore did not apply a DEM/HAND filter. Adding Copernicus DEM GLO-30 HAND filtering is listed as future work.
7. **Sample Check Is Not an Accuracy Estimate:** 36 points (only 28 with a definite label) cannot support area-wide accuracy statistics. The reference labels come from Sentinel-2 MNDWI and are marked `expert_verified = False` in the pack.
8. **EU Galileo Field Verification Extension:** Because Uzbekistan lies outside EGNOS geostationary SBAS coverage, field inspection teams visiting priority locations `FL-001..FL-012` can leverage **EU Galileo High Accuracy Service (HAS, < 20 cm PPP)** and **Galileo OSNMA** anti-spoofing authentication for verified ground-truth geotagged photos.

**Future work:** Copernicus DEM GLO-30 / HAND filtering of elevated false positives, comparison with the UN-SPIDER / Sentinel Asia Sardoba reference maps, and a second post-event Sentinel-1 date to track recession.

---

## 6. Repository Structure & Required Deliverables (`outputs/`)

```text
FloodGuard/
├── docs/                           # Web app (also served by GitHub Pages)
│   ├── index.html                  # Interactive 3D Web Map & Operational Dashboard
│   ├── sim3d.html                  # WebGL 3D flood & rescue simulation
│   ├── data.js                     # Auto-generated metrics, GeoJSON & validation bundle
│   ├── overlays.js                 # Auto-generated SAR / flood overlay images
│   ├── sim3d_data.js               # Auto-generated 3D terrain, roads & settlement data
│   └── assets/                     # Rendered pre/post Sentinel-1A SAR & flood PNG layers
├── blender_sim/
│   └── build_blender_scene.py      # Blender 4.0 photoreal scene builder (blender -b --python)
├── notebooks/
│   └── sardoba_flood_analysis.ipynb # Reproducible Python geospatial notebook
├── outputs/
│   ├── summary_metrics.csv         # 4 required metrics + 5 validation category counts
│   ├── exposed_roads_by_class.csv  # Clipped exposed road length by OSM highway class
│   ├── validation_results.csv      # Per-point results across all 36 validation points
│   ├── dev_examples_results.csv    # Final rule re-checked on the 10 development (tuning) points
│   ├── threshold_sensitivity.csv   # ±0.5 dB / min-patch sensitivity of the flood area
│   ├── priority_locations.csv      # 12 ranked priority inspection locations (EPSG:4326)
│   ├── priority_locations.geojson  # GeoJSON version of ranked priority locations
│   ├── new_flood_extent.gpkg       # Polygonized new flood layer (EPSG:32642)
│   ├── new_flood_extent.tif        # Binary new flood GeoTIFF (EPSG:32642)
│   ├── exposed_roads.gpkg          # Clipped exposed OSM roads layer (EPSG:32642)
│   └── exposed_cropland.tif        # Binary exposed cropland GeoTIFF (EPSG:32642)
├── scripts/
│   ├── run_analysis.js             # Zero-dependency Node.js (>=22.5) end-to-end pipeline
│   └── export_3d_assets.js         # Exports 3D terrain/roads/settlements for the web sim & Blender
├── requirements.txt                # Python package list for notebook workflow
├── package.json
├── TEAM_CONTRIBUTIONS.md           # Who did what, AI use, Q&A preparation
└── README.md
```

---

## 7. Installation & Reproduction Instructions

### Step 1: Download the Official Local Data Pack (Not Committed to Git)
Download `uzspace_ch1_sardoba_flood_pack.zip` (~88 MB) from the official Challenge 1 Google Drive / `hackathon.uzspace.uz` portal and unpack it into `data_pack/` so the folder path is:
```text
FloodGuard/data_pack/uzspace_ch1_sardoba_flood_pack/
```
*(Raw data pack files are excluded via `.gitignore` per hackathon rules.)*

### Step 2: Launch the Interactive 3D Dashboard Prototype
Open `docs/index.html` directly in any modern browser (Chrome, Edge, Firefox) — no web server or build step is required.
- Use **Before (23 Apr) / After (5 May) / Split** to compare Sentinel-1A backscatter.
- Click any ranked site (`FL-001..FL-012`) to zoom to it; open the **3D Rescue Simulation** tab for the WebGL 3D view.
- Live version (GitHub Pages): **https://turonxoja.github.io/FloodGuard/** (3D view: https://turonxoja.github.io/FloodGuard/sim3d.html).

### Step 3: Reproduce All `outputs/` Files Locally
- **Option A — Fast Zero-Dependency Node.js Pipeline (Node.js ≥ 22.5):**
  ```bash
  node scripts/run_analysis.js
  ```
  Recomputes all SAR filtering, `EPSG:32642` area/road clipping, the 10-point development check, threshold sensitivity, the 36-point validation, `outputs/*` deliverables, and `docs/data.js` in a few seconds to about half a minute, depending on the machine. **This script is the reference implementation:** all numbers in this README come from it.
- **Option B — Python / QGIS Notebook Workflow:**
  ```bash
  pip install -r requirements.txt
  jupyter notebook notebooks/sardoba_flood_analysis.ipynb
  ```
  The notebook repeats the same detection rule in rasterio/geopandas and reproduces the same four metrics and 36-point counts. It does not regenerate the priority list (it keeps the Node.js `priority_locations.csv`), and its `validation_results.csv` has no `notes` column. All `.gpkg` and `.tif` layers in `outputs/` can also be dragged directly into **QGIS** (`EPSG:32642`).

---

## 8. AI Transparency & Independent Technical Contribution

In accordance with Uzspace Hackathon AI Transparency guidelines:
- **AI-Assisted Components:** AI coding assistance (Google Antigravity) was used to scaffold the pure-Node GeoTIFF/GeoPackage processing script (`scripts/run_analysis.js`), the Canvas-based web dashboard interface (`docs/index.html`), and documentation formatting. Claude Code (Anthropic) was used to write the WebGL shaders and UI of the 3D rescue simulation (`docs/sim3d.html`) and the Blender 4.0 scene builder (`blender_sim/build_blender_scene.py`). The voice-over in the product video is an AI text-to-speech voice (ElevenLabs) reading the team's own script.
- **Outside-AOI context terrain:** In the 3D views, the landscape outside the dashed 87,612.54 ha AOI boundary is procedurally generated illustrative context, not analysed data. All analysis stays inside the AOI.
- **Per-member breakdown:** see [TEAM_CONTRIBUTIONS.md](TEAM_CONTRIBUTIONS.md) for who did what, where AI was used, and Q&A preparation.
- **Team Engineering, Analytical Decisions & Verification:** Problem framing, selection of the Sardoba 3D operational inspection concept, strict adherence to the development/validation split (`10` dev points vs. `36` validation points), dual-polarization backscatter threshold verification against wet-irrigation false positives, prioritization of `A373a` / `D045` drivable corridors and settlement edges, and presentation/demo validation were reviewed and directed by the team.

### Data Attribution & Licenses
- **Copernicus Sentinel-1 & Sentinel-2:** Modified Copernicus Sentinel data [2020].
- **ESA WorldCover 2020:** © ESA WorldCover project 2020 (CC BY 4.0).
- **JRC Global Surface Water:** EC JRC / Google (Pekel et al., 2016).
- **OpenStreetMap:** © OpenStreetMap contributors (ODbL).
