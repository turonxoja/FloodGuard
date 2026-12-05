# FloodGuard

**Where did the Sardoba water go, and what did it reach?** FloodGuard maps likely new flooding from a Sentinel-1 radar pair, separates it from permanent water and estimates the potentially exposed cropland and roads. It ranks places to inspect first and shows all the evidence in an interactive 3D viewer.

**Live 3D viewer:** https://turonxoja.github.io/FloodGuard/ (GitHub Pages, served from `docs/`) · **Run locally:** see [§6](#6-running-the-prototype-and-reproducing-the-results)

| Likely newly flooded area | Potentially exposed cropland | Potentially exposed drivable roads | Potentially exposed roads, all classes |
|---|---|---|---|
| **13,467.1 ha** | **7,368.3 ha** | **49.12 km** *(indicative)* | **109.86 km** *(indicative)* |

*Sentinel-1 snapshot of 5 May 2020, 4 days after the breach, inside the pilot boundary (87,612.5 ha). An asset inside the mapped flood footprint is* **potentially exposed***. This does not establish damage, road closure or the presence of people.*

---

## 1. Team and challenge

- **Team:** FloodGuard
- **Challenge:** Challenge 1, Flood Impact Analysis: Flood Extent and Exposed Assets (Uzspace Hackathon, 5–6 December 2026)
- **Event:** Sardoba Dam Breach, Syrdarya Region, Uzbekistan. Breach on 1 May 2020. Pilot area is the northern breach outflow plain (Sardoba, Akaltyn and Mirzaabad districts).

## 2. Team members and roles

| Name | GitHub | Role | Responsibilities |
|---|---|---|---|
| **Erkinjon Abdullayev** | abdullayeverkinjon7771-alt | Presenter | Pitch and Q&A lead, slides and 3-minute video, project narrative (§3), final submission |
| **Muhammadqodir Mirzaboyev** | Mirzaboyev-testing | Developer | Pipeline architecture and integration (`src/config.py`, `src/run_all.py`), priority scoring (`src/priority.py`), web export (`src/export_web.py`), dependencies and reproducibility |
| **Shagzodbek Shamsiyev** | shaxzod2207 | Researcher | SAR flood-detection method (`src/flood_detection.py`): change rule, Otsu and −3 dB thresholds, VV/VH choice, permanent-water and reservoir handling. Sensitivity analysis and figures (`src/analysis.py`). Data sources and limitations (§4–5). |
| **Turonxoja Avazxonov** | turonxoja | Tester | Exposure checks (`src/exposure.py`: hectares, clipped road km, vector/raster cross-check), 36-point sample check and error analysis (`src/validation.py`), output schema checks, fresh-clone reproduction test, viewer test on the demo laptop, repository and GitHub Pages |
| **Umarxon Abitxonov** | umarxon7887 | Designer | 3D viewer UI/UX and visual design (`docs/`), legend and colour system, method-figure style, slide and video visuals |

## 3. Project description and proposed solution

After a flood, response teams need to know where the water spread and which roads and fields it reached. Ground reports are slow and partial. FloodGuard turns two free Copernicus Sentinel-1 radar images, which see through clouds, into:

1. **A new-flood map** separated from permanent water, with a per-pixel confidence class (high / medium / low).
2. **Exposure totals**: flooded hectares, potentially exposed cropland, and drivable and all roads (clipped length, per OSM class).
3. **A ranked list of 15 places to inspect first**, each with a reason and a confidence.
4. **A diagnostic sample check** on 36 independent reference points, with error analysis.
5. **A 3D web viewer**. Users inspect the pre/post radar evidence and the acquisition dates and see how the boundary was derived. They can explore exposure, validation and priorities, or play a 60-second guided tour.

## 4. Methodology and data sources

### 4.1 Pipeline

```
Sentinel-1 VV/VH pre (23 Apr) + post (5 May), gamma0 RTC dB, 10 m, EPSG:32642
   │  5x5 median speckle filter (pack is unfiltered)
   ▼
directional change rule  ──►  minus permanent water + reservoir interior  ──►  remove patches < 0.1 ha
   ▼
flood_mask.tif + confidence  ──►  cropland / road exposure  ──►  36-point check  ──►  priority list  ──►  3D viewer
```

### 4.2 Flood rule (`src/flood_detection.py`)

```
flood = (post_VV_f < T_water) AND ((post_VV_f − pre_VV_f) < T_diff OR (post_VH_f − pre_VH_f) < T_diff_vh)
        AND permanent_water != 1 AND NOT reservoir_interior AND inside AOI
then remove 8-connected patches smaller than 10 px (0.1 ha)          (_f = 5x5 median-filtered dB)
```

Differences are **signed (post − pre)**, never absolute. Reservoir drawdown and drying fields *increase* backscatter, so a directional decrease rule cannot count them as flood.

| Parameter | Value | How it was chosen (10 development points only) |
|---|---|---|
| Speckle filter | median 5×5 (dB) | Separates land and water as well as a 5×5 Lee filter: Otsu effectiveness 0.712 vs 0.700, against 0.668 unfiltered. It needs no ENL assumption and keeps field edges. |
| T_water (post VV) | **−12.29 dB** | Otsu on the filtered post-event histogram inside the AOI, excluding permanent water. It falls in the 8 dB gap between flooded dev points (−19.3 to −16.6 dB) and non-flooded ones (−8.3 to −6.7 dB). No manual adjustment. |
| T_diff (VV and VH) | **−3 dB** | Literature default (backscatter power halved). It is about 2 robust standard deviations of the VV change over stable built-up pixels (1.57 dB). |
| VV/VH combination | OR, both directional | All variants agree with 8 of 9 labelled dev points, so the choice is physical. DEV-01 is flooded with ΔVV −3.45 but ΔVH −5.93, and DEV-05 relies on VV. OR gives the largest worst-case change margin on flooded dev points: 2.93 dB, against 0.45 for VV only. |
| Permanent water | `permanent_water_mask == 1` + filled reservoir interior | Brief default (JRC GSW ≥ 80% or WorldCover 2020 = 80). It removes 342 ha of candidates. |
| Minimum patch | 10 px = 0.1 ha | Removes isolated speckle (93.5 ha in total). No opening or hole filling, so every flood pixel is a real decrease. |
| Confidence | low / medium / high | **Low:** within 1 dB of a threshold, or within 20 m of WorldCover built-up or trees (double-bounce, wet soil). **High:** post VV ≤ T_water − 3 dB and both polarisations decreased. |

Full parameter rationale: [`outputs/method_params.json`](outputs/method_params.json). Dev-point check: [`outputs/dev_check.csv`](outputs/dev_check.csv). Figures are in [`docs/figures/`](docs/figures/), for example `steps_overview.png`, which shows all six steps on one 3×3 km window.

**Reservoir drawdown check** ([`docs/figures/drawdown_check.png`](docs/figures/drawdown_check.png)):
- Inside the Sardoba reservoir the median ΔVV is **+2.2 dB**. 35% of pixels brightened by more than 3 dB and only 0.2% darkened.
- **0 ha** of new flood is reported inside permanent water.
- An `abs()` rule would have flagged 492 ha in and around the reservoir, and 472 ha of that is backscatter *increase*.

### 4.3 Exposure (`src/exposure.py`)

- **Cropland:** flood ∩ `cropland_mask_2020.tif == 1` (WorldCover 2020 class 40, the event year), counted in pixels × pixel area read from the raster transform.
- **Roads:** OSM lines are **clipped** to the dissolved flood polygons, and only the clipped length is measured, in EPSG:32642.
  - Drivable total: `is_drivable == True`.
  - The all-roads total and the per-class breakdown include track, service, path, footway and construction.
  - Cross-check: vector clip 109.86 km vs raster sampling 109.84 km (0.0% difference).
- All areas and lengths are computed in **EPSG:32642 (UTM 42N)**.

### 4.4 Priority locations (`src/priority.py`)

Each location gets `score = importance × magnitude × confidence_factor`:
- **Importance:** trunk 1.0, primary 0.9, secondary 0.75, tertiary 0.6, minor drivable 0.4, settlement edge 0.8, cropland 0.5.
- **Magnitude:** log-saturating, based on exposed km or ha.
- **Confidence factor:** 0.5 + 0.5·c.

There are four candidate types: drivable road stretches, the largest contiguous flooded cropland blocks, built-up area within 200 m of the flood edge, and high-impact low-confidence zones touching roads or settlements.
- Road confidence comes from the SAR margins along the road, because WorldCover maps paved roads themselves as built-up.
- Ranks 1–4 hold the best candidate of each type. The rest are ranked by score.
- Selected points are at least 1 km apart.

The full formula is in the module docstring.

### 4.5 Validation (`src/validation.py`)

- The flood mask is sampled at each of the 36 validation points (single pixel; the points sit on pixel centres).
- The 5 categories are mutually exclusive. "Uncertain cases" are exactly the 8 points whose `suggested_label == uncertain`.
- **The validation set was never read by the detection code and no parameter was tuned on it.**
- Sentinel-2 imagery (2020-04-19 / 2020-05-04) was **not** used for detection, so the sample check is independent of the map.

### 4.6 Data sources

| Data | Details | Licence / attribution |
|---|---|---|
| Copernicus Sentinel-1A IW GRD, gamma0 RTC, VV + VH, dB | Pre `S1A_IW_GRDH_1SDV_20200423T012955_…_03BAF3`, post `S1A_IW_GRDH_1SDV_20200505T012956_…_03C11E`. Same relative orbit 151 (descending), 10 m grid. Organiser data pack. | Contains modified Copernicus Sentinel data [2020] |
| Permanent water | JRC Global Surface Water occurrence 2020 ≥ 80% OR ESA WorldCover 2020 class 80 | EC JRC / Google (Pekel et al., 2016); ESA WorldCover (CC BY 4.0) |
| Cropland and built-up | ESA WorldCover 2020 v100 (classes 40 and 50) | © ESA WorldCover project 2020, CC BY 4.0 |
| Roads | OpenStreetMap, 1,263 features, 832.94 km (563.58 km drivable). The current extract postdates 2020, so it is **indicative**. | © OpenStreetMap contributors, ODbL |
| Validation (reporting only) | 36 stratified points from Sentinel-2 L2A MNDWI, 2020-04-19 vs 2020-05-04. 10 separate dev points used for tuning. | Organiser data pack |
| Viewer basemap and terrain | Sentinel-2 cloudless 2020 by EOX IT Services GmbH; Mapterhorn terrain tiles | EOX (CC BY-NC-SA 4.0); © Mapterhorn |

## 5. Results

### 5.1 Summary metrics ([`outputs/summary_metrics.csv`](outputs/summary_metrics.csv))

| Metric | Value | Note |
|---|---|---|
| Likely newly flooded area | 13,467.1 ha | 15.4% of the AOI; 2,035 polygons; high / medium / low confidence = 8,384 / 3,112 / 1,970 ha |
| Potentially exposed cropland | 7,368.3 ha | WorldCover 2020 (event year) |
| Potentially exposed drivable roads | 49.12 km | **Indicative** (OSM postdates May 2020) |
| Potentially exposed roads, all classes | 109.86 km | **Indicative** |

**Exposed roads by OSM class** ([`outputs/exposed_roads_by_class.csv`](outputs/exposed_roads_by_class.csv)):

| Class | Drivable | km | | Class | Drivable | km |
|---|---|---|---|---|---|---|
| track | no | 53.42 | | living_street | yes | 0.92 |
| unclassified | yes | 28.98 | | tertiary | yes | 0.47 |
| trunk | yes | 8.12 | | path | no | 0.43 |
| residential | yes | 7.38 | | primary | yes | 0.06 |
| service | no | 6.87 | | trunk_link | yes | 0.05 |
| secondary | yes | 3.13 | | footway | no | 0.02 |

Almost half of the exposed length is farm **track**. Separating drivable roads therefore keeps the road totals from overstating disruption.

**Robustness** ([`outputs/sensitivity.csv`](outputs/sensitivity.csv), [`docs/figures/sensitivity.png`](docs/figures/sensitivity.png)):
- Across ±1 dB around both thresholds, the flooded area stays within **11,680–15,626 ha**.
- Across the full tested grid (T_diff −1.5 to −5 dB, T_water ±2 dB) it ranges from 9,716 to 17,711 ha.
- Dev-point agreement is 8 of 9 everywhere on that grid.

### 5.2 Diagnostic sample check: 36 validation points ([`outputs/validation_results.csv`](outputs/validation_results.csv))

| Diagnostic category | Reference | Map | Count | Example locations and notes |
|---|---|---|---|---|
| Correctly detected flooding | flooded | flooded | **11** | VAL-01, VAL-02, VAL-03: median post VV −17.3 dB, ΔVV −7.3 dB |
| False positives | non_flooded | flooded | **0** | None in this sample |
| Missed flooding | flooded | non_flooded | **3** | VAL-04: backscatter *increased* (ΔVV +8.0), possible double-bounce from flooded vegetation. VAL-06: same pattern (ΔVH +4.1). VAL-07: weak signal near the thresholds, 10 m from the mapped flood edge (boundary or mixed pixel). |
| Correctly non-flooded | non_flooded | non_flooded | **14** | VAL-15, VAL-16: median post VV −8.8 dB, ΔVV +1.2 dB |
| Uncertain cases | uncertain | any | **8** | VAL-29 to VAL-36: ambiguous Sentinel-2 MNDWI; mapped as flooded at 0 of 8 |
| **Total** | | | **36** | |

25 of the 28 points with a clear reference label agree with the map. **These counts describe this checked sample only and are not an area-wide accuracy estimate.** Per-point SAR values and automatic error notes: [`outputs/validation_details.csv`](outputs/validation_details.csv).

### 5.3 Priority locations to inspect first ([`outputs/priority_locations.csv`](outputs/priority_locations.csv), 15 rows)

| Rank | ID | Type | Confidence | Reason |
|---|---|---|---|---|
| 1 | FL-001 | settlement_edge | high | 60.5 ha of built-up area within 200 m of the flood edge, 20.5 ha inside the footprint |
| 2 | FL-002 | road | medium | Trunk road A373a (Toshkent–Jizzax road): 4.35 km potentially exposed; main inter-regional corridor |
| 3 | FL-003 | mixed | uncertain | 81.3 ha of low-confidence flood touching trunk road A373a and built-up area; ground check recommended |
| 4 | FL-004 | cropland | high | Largest contiguous flooded cropland block, 741.3 ha |
| 5 | FL-005 | settlement_edge | high | 31.9 ha of built-up area within 200 m of the flood edge, 40 m from Zhastar street |

### 5.4 Data context ([`outputs/data_context.csv`](outputs/data_context.csv))

- **SAR dates:** pre 2020-04-23 and post 2020-05-05 (01:30 UTC), 4 days after the breach.
- **Coverage:** SAR covers 100% of the AOI, with no NoData gaps.
- **Cropland:** WorldCover 2020 matches the event year, so the cropland total is not indicative.
- **Roads:** current OSM, so road totals are **indicative**.
- **Validation reference:** the optical image is from 4 May, one day before the radar pass.

### 5.5 Limitations and sources of uncertainty

- **Flooded vegetation, trees and settlements** can *brighten* through double-bounce instead of darkening. A decrease-only rule misses them (VAL-04, VAL-06, DEV-02), so flood near built-up areas and trees is under-mapped and graded low confidence.
- **Wet, freshly irrigated fields in May** can darken and look like flood. No false positive appeared in the sample, but the risk remains. Pixels close to the thresholds are graded low confidence.
- **Timing:** the map shows 5 May 2020, not the peak extent. Water may have receded or spread between the 4 May optical reference and the 5 May radar pass.
- **Otsu T_water (−12.29 dB)** is more permissive than typical open-water values (−15 to −18 dB). The confidence classes and the sensitivity table show how the result changes with stricter thresholds.
- **No DEM / HAND filter** is applied because the data pack contains no terrain data. A Copernicus DEM GLO-30 HAND filter is the next step.
- **Single-pixel sampling** at validation points is sensitive to flood-edge effects (VAL-07 is 10 m from the edge).
- **Roads** are current OSM geometry (indicative). Exposed km sums both carriageways where OSM maps them separately.

## 6. Running the prototype and reproducing the results

### Installation (Python 3.12, tested on Ubuntu 24.04)

```bash
git clone https://github.com/turonxoja/FloodGuard.git
cd FloodGuard
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### Data (not committed to this repository)

Download `uzspace_ch1_sardoba_flood_pack.zip` (91.8 MB) from the official Challenge 1 Local Data Pack folder (Google Drive, linked in the challenge brief and on hackathon.uzspace.uz). Unzip it into `data/`, so that `data/uzspace_ch1_sardoba_flood_pack/01_aoi/` exists. `src/config.py` finds it automatically.

### Reproduce every result (about 2 minutes)

```bash
python -m src.run_all            # flood detection, analysis, exposure, validation, priority, web export
python -m src.run_all --from 3   # re-run only the later steps
```

### Open the 3D viewer locally

```bash
python -m http.server 8000 -d docs   # then open http://localhost:8000 (needs a WebGL2 browser)
```

The viewer runs on recent Chrome, Edge or Firefox with hardware acceleration. If terrain or basemap tiles cannot load (offline), it falls back to a flat map. Press **▶ 60-second tour** for the guided demo.

### Repository layout

| Path | Contents |
|---|---|
| `src/` | Pipeline modules, all paths in `src/config.py` |
| `outputs/` | All required deliverables plus method, sensitivity and validation details |
| `docs/` | 3D viewer (GitHub Pages): `index.html`, `js/`, `css/`, vendored MapLibre GL JS 6.21.0 in `lib/`, web layers in `data/`, method figures in `figures/` |
| `tools/` | Mock web data generator for viewer development |
| `presentation/` | Pitch plan, video script, Q&A preparation |

**Required outputs:**
- `outputs/summary_metrics.csv`
- `outputs/exposed_roads_by_class.csv`
- `outputs/validation_results.csv`
- `outputs/priority_locations.csv` and `.geojson`
- `outputs/new_flood_extent.gpkg`, `outputs/exposed_roads.gpkg`, `outputs/exposed_cropland.tif` (EPSG:32642)

## 7. Disclosure of AI-assisted components

This project was built during the hackathon with substantial help from an AI coding assistant (**Claude Code, Anthropic**), directed by the team. In the interest of transparency:

| Component | AI assistance | What the team decided and verified |
|---|---|---|
| Pipeline code (`src/*.py`) | Drafted by AI agents working from the team's written specification (`CLAUDE.md`) | Each module has a named owner who reviews it and explains it: detection and analysis, Shagzodbek Shamsiyev; exposure and validation, Turonxoja Avazxonov; priority, web export and pipeline, Muhammadqodir Mirzaboyev |
| Threshold selection and analysis | AI ran the dev-point analysis, sensitivity grid and figures | Rules fixed in advance by the team: dev points only, directional change, permanent-water exclusion, no tuning after validation (owner: Shagzodbek Shamsiyev) |
| 3D viewer (`docs/`) | Written by an AI agent from the team's feature and design brief | Design owner: Umarxon Abitxonov. Demo-laptop test: Turonxoja Avazxonov |
| README, pitch plan | Drafted with AI from the pipeline outputs | Narrative owner: Erkinjon Abdullayev. Every number in this README comes from a file in `outputs/` |

AI output alone is not evidence. All headline numbers are reproducible with `python -m src.run_all` from the official data pack, and the integrity checks (no flood inside permanent water, vector/raster road cross-check, category counts summing to 36) are enforced in code.
