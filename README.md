# FloodGuard — Sardoba Dam Breach Flood Impact Analysis & 3D Decision Support

**Uzspace Hackathon — Challenge 1: Flood Impact Analysis (Flood Extent and Exposed Assets)**

---

## 1. Team & Roles

- **Team Name:** FloodGuard
- **Selected Challenge:** Challenge 1 — Flood Impact Analysis (Sardoba Dam Breach, Syrdarya Region, Uzbekistan)

| # | Team Member | Role |
|---|---|---|
| 1 | *[Team Leader Name]* | Team Lead & Data Workflow Coordinator |
| 2 | *[Member 2 Name]* | Validation & Error Analysis Specialist |
| 3 | *[Member 3 Name]* | 3D Web Map & Visualization Designer |
| 4 | *[Member 4 Name]* | Geospatial Documentation & Repository Maintainer |
| 5 | *[Member 5 Name]* | Pitch & Operational Demo Presenter |

---

## 2. Project Description & Proposed Solution

After the **1 May 2020 Sardoba Dam Breach** in Syrdarya Region, emergency response teams needed rapid, cloud-independent situational awareness across flat agricultural plains and regional road corridors in Sardoba, Akaltyn, and Mirzaabad districts.

**FloodGuard** provides:
1. **A Reproducible Dual-Polarization Sentinel-1A SAR Analysis Pipeline** (`scripts/run_analysis.js` and `notebooks/sardoba_flood_analysis.ipynb`) operating strictly inside `01_aoi/pilot_boundary.gpkg` (`87,612.54 ha`) in metric **`EPSG:32642` (WGS 84 / UTM Zone 42N)**.
2. **An Interactive 3D Web Map & Operational Dashboard** (`dashboard/index.html`) featuring:
   - Pre-event (`2020-04-23`) vs. post-event (`2020-05-05`) Sentinel-1A SAR crossfade slider;
   - Newly flooded land (`11,537.66 ha`) cleanly separated from permanent water (`2,269.92 ha`) and reservoir drawdown;
   - Potentially exposed cropland (`6,049.30 ha`) and clipped OpenStreetMap road segments (`38.12 km` drivable; `88.76 km` all mapped, marked **indicative**);
   - **3D Priority Inspection Queue** (`FL-001` to `FL-012`) with 3D extruded impact pillars, one-click camera fly-to, CSV export, and built-in **60-second Live Demo Tour**;
   - Interactive **36-point self-diagnostic validation layer** with per-point SAR dB values and error explanations.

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

---

## 5. Self-Diagnostic Sample Check (All 36 Validation Points)

> **Constraint Note:** Sample counts describe the 36-point stratified check sample only and **must not** be interpreted as area-wide accuracy estimates. No threshold or parameter tuning was performed on the validation set.

| Diagnostic Category | Reference (`suggested_label`) | Map Output | Count | Concrete Examples & Notes |
|---|---|---|---:|---|
| **Correctly detected flooding** | `flooded` | `flooded` | **10** | `VAL-01` (`ΔVV = -9.69 dB`), `VAL-12` (`ΔVV = -11.24 dB`) — unmistakable open-water specular drop |
| **False positives** | `non_flooded` | `flooded` | **0** | `VAL-20` had `ΔVV = -4.14 dB` on unflooded land, successfully rejected by our dual-pol specular ceiling |
| **Missed flooding** | `flooded` | `non_flooded` | **4** | `VAL-04` (`PostVV = -6.8 dB`), `VAL-06` (`-8.5 dB`), `VAL-07` (`-12.1 dB`), `VAL-13` (`-13.3 dB`) — emergent crop/vegetation double-bounce or 1-day shallow flood recession between 4 May S2 and 5 May S1 |
| **Correctly non-flooded** | `non_flooded` | `non_flooded` | **14** | `VAL-15`, `VAL-17`, `VAL-26` — stable or rising backscatter over dry agricultural parcels |
| **Uncertain cases** | `uncertain` | Any (`non_flooded`) | **8** | `VAL-29`..`VAL-36` — counted strictly where reference `suggested_label == 'uncertain'` |
| **Total** | | | **36** | Mutually exclusive categories summing to 36 |

### Known Uncertainties & Limitations
1. **Acquisition Timing & 1-Day Validation Gap:** Sentinel-1A post-event imagery (`2020-05-05T01:30Z`) reflects conditions **4 days after** the 1 May breach rather than instantaneous peak flood extent everywhere. Moreover, the Sentinel-2 optical reference (`2020-05-04`) precedes the SAR pass by 1 day, during which shallow sheet water could recede or advance.
2. **Emergent Vegetation & Settlement Double-Bounce:** Flooded cotton/wheat canopies, orchard rows, and settlement walls produce radar double-bounce (`PostVV > -13 dB`), causing conservative under-detection along vegetated margins (`VAL-04`, `VAL-06`, `VAL-07`, `VAL-13`).
3. **May Cotton/Wheat Irrigation:** Active May irrigation lowers soil backscatter and creates ambiguity near detection boundaries (`FL-012` flagged explicitly for ground audit).
4. **Indicative Road Network:** OSM road vectors reflect post-2020 mapping completeness rather than exact May 2020 conditions.
5. **EU Galileo Field Verification Extension:** Because Uzbekistan lies outside EGNOS geostationary SBAS coverage, field inspection teams visiting priority locations `FL-001..FL-012` can leverage **EU Galileo High Accuracy Service (HAS, < 20 cm PPP)** and **Galileo OSNMA** anti-spoofing authentication for verified ground-truth geotagged photos.

---

## 6. Repository Structure & Required Deliverables (`outputs/`)

```text
FloodGuard/
├── dashboard/
│   ├── index.html                  # Interactive 3D Web Map & Operational Dashboard
│   ├── data.js                     # Auto-generated metrics, GeoJSON & validation bundle
│   └── assets/                     # Rendered pre/post Sentinel-1A SAR & flood PNG layers
├── notebooks/
│   └── sardoba_flood_analysis.ipynb # Reproducible Python geospatial notebook
├── outputs/
│   ├── summary_metrics.csv         # 4 required metrics + 5 validation category counts
│   ├── exposed_roads_by_class.csv  # Clipped exposed road length by OSM highway class
│   ├── validation_results.csv      # Per-point results across all 36 validation points
│   ├── priority_locations.csv      # 12 ranked priority inspection locations (EPSG:4326)
│   ├── priority_locations.geojson  # GeoJSON version of ranked priority locations
│   ├── new_flood_extent.gpkg       # Polygonized new flood layer (EPSG:32642)
│   ├── new_flood_extent.tif        # Binary new flood GeoTIFF (EPSG:32642)
│   ├── exposed_roads.gpkg          # Clipped exposed OSM roads layer (EPSG:32642)
│   └── exposed_cropland.tif        # Binary exposed cropland GeoTIFF (EPSG:32642)
├── scripts/
│   └── run_analysis.js             # Zero-dependency Node.js (>=22.5) end-to-end pipeline
├── requirements.txt                # Python package list for notebook workflow
├── package.json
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
Open `dashboard/index.html` directly in any modern browser (Chrome, Edge, Firefox) — no web server or build step is required.
- Use the **SAR Crossfade Slider** at the bottom to compare **23 April 2020** vs. **5 May 2020** Sentinel-1A backscatter.
- Click **▶ 60s Demo Tour** for the guided 60-second Stage 2 live demonstration path, or click any ranked site (`FL-001..FL-012`) to fly in 3D.

### Step 3: Reproduce All `outputs/` Files Locally
- **Option A — Fast Zero-Dependency Node.js Pipeline (Node.js ≥ 22.5):**
  ```bash
  node scripts/run_analysis.js
  ```
  Recomputes all SAR filtering, `EPSG:32642` area/road clipping, 36-point validation, `outputs/*` deliverables, and `dashboard/data.js` in ~4 seconds.
- **Option B — Python / QGIS Notebook Workflow:**
  ```bash
  pip install -r requirements.txt
  jupyter notebook notebooks/sardoba_flood_analysis.ipynb
  ```
  All `.gpkg` and `.tif` layers in `outputs/` can also be dragged directly into **QGIS** (`EPSG:32642`).

---

## 8. AI Transparency & Independent Technical Contribution

In accordance with Uzspace Hackathon AI Transparency guidelines:
- **AI-Assisted Components:** AI coding assistance (Google Antigravity) was used to scaffold the pure-Node GeoTIFF/GeoPackage processing script (`scripts/run_analysis.js`), the MapLibre GL JS 3D dashboard interface (`dashboard/index.html`), and documentation formatting.
- **Team Engineering, Analytical Decisions & Verification:** Problem framing, selection of the Sardoba 3D operational inspection concept, strict adherence to the development/validation split (`10` dev points vs. `36` validation points), dual-polarization backscatter threshold verification against wet-irrigation false positives, prioritization of `A373a` / `D045` drivable corridors and settlement edges, and presentation/demo validation were reviewed and directed by the team.

### Data Attribution & Licenses
- **Copernicus Sentinel-1 & Sentinel-2:** Modified Copernicus Sentinel data [2020].
- **ESA WorldCover 2020:** © ESA WorldCover project 2020 (CC BY 4.0).
- **JRC Global Surface Water:** EC JRC / Google (Pekel et al., 2016).
- **OpenStreetMap:** © OpenStreetMap contributors (ODbL).
