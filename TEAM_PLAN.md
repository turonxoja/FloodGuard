# FloodGuard team plan (internal)

Deadline: **6 December 2026, 12:00 (UTC+05:00)**. Our own target is to submit by **11:30**.

## Status (5 Dec, ~15:30)

The full pipeline, all required `outputs/` and the 3D viewer are done and run on the real data pack. They were built with AI agents from `CLAUDE.md` (see README §7).
**What each human owner must do now** (Independent Contribution = 15% of the score, and the jury asks about every module):

1. Read your module end to end and run it: `python -m src.<module>`.
2. Be able to explain *why* each parameter or rule was chosen. The answers are in `outputs/method_params.json` and the module docstrings.
3. Rehearse your module's Q&A answers in `presentation/pitch_plan.md`.
4. Check that your name, role and responsibilities in README §2 and §7 are correct.

## Roles and ownership

Each person owns their own files, so nobody edits the same file at the same time.

| Role | Owner (GitHub) | Owns files | Delivers |
|---|---|---|---|
| **A. SAR / flood method (Researcher)** | Shagzodbek Shamsiyev (shaxzod2207) | `src/flood_detection.py`, `src/analysis.py` | `outputs/intermediate/flood_mask.tif`, `outputs/new_flood_extent.gpkg`, threshold justification (histograms, dev-point check) for README §4 |
| **B. Exposure checks & validation (Tester)** | Turonxoja Avazxonov (turonxoja) | `src/exposure.py`, `src/validation.py` | `summary_metrics.csv`, `exposed_roads_by_class.csv`, `exposed_roads.gpkg`, `exposed_cropland.tif`, `validation_results.csv` (36 rows) |
| **C. Pipeline, priority & web export (Developer)** | Muhammadqodir Mirzaboyev (Mirzaboyev-testing) | `src/config.py`, `src/priority.py`, `src/export_web.py`, `src/run_all.py`, `requirements.txt` | `priority_locations.csv` (≥ 10), `docs/data/*` for the viewer, one-command reproducibility, pinned dependencies, optional Copernicus DEM slope/HAND filter |
| **D. 3D web viewer (Designer)** | Umarxon Abitxonov (umarxon7887) | `docs/` (except `docs/data/`) | MapLibre 3D viewer: terrain, pre/post SAR slider, layers, priority 3D columns with popups, metrics panel, "how the boundary was identified" panel, validation tab, GitHub Pages |
| **E. Presenter** | Erkinjon Abdullayev (abdullayeverkinjon7771-alt) | `README.md`, `presentation/` | Requirements checklist, README (7 sections + AI disclosure), ≤ 10 slides, ≤ 3 min video, Q&A answers, 60-second demo path, final submission |

## Contracts between roles (do not change without telling the team)

- All paths and parameters live in `src/config.py`. Never hard-code paths.
- A → B, C: `outputs/intermediate/flood_mask.tif` is uint8 (0/1) on the SAR 10 m grid, EPSG:32642.
- C → D: `docs/data/*.geojson` is in EPSG:4326. `docs/data/metrics.json` holds the 4 numbers. `docs/data/overlays.json` holds the PNG corner coordinates.
- B and C do not wait for A: they test with a placeholder mask (`post_VV < -18 dB`) and switch to the real mask when it lands.
- D does not wait for data: start now with small mock GeoJSON around Sardoba (about 40.5° N, 68.2° E) and swap in real files later.

## Checkpoints

| Time | Checkpoint | Who |
|---|---|---|
| 14:00 | Data pack downloaded, everyone has run `pip install`, data viewed in QGIS | all |
| 18:00 | First flood mask + first 4 numbers | A, B |
| 21:00 | All 7 `outputs/` files committed (core score secured) | A, B, C |
| 23:00 | Viewer shows real data (leave campus) | C, D |
| 03:00 | Method panel, GitHub Pages live, README draft | C, D, E |
| 10:00 | Slides + video done, README final | E (+ all for review) |
| 11:30 | Submit GitHub link on the platform + slides to the Telegram leaders group | E |

## Git rules

1. Before every push: `git pull --rebase`, then `git push`. Make small commits often.
2. Never commit `data/` or zip files (already in `.gitignore`).
3. Set your own GitHub email so your commits count as yours:
   `git config user.email "<your GitHub email>"`
4. Write commit messages in English.

## Hard rules from the brief (Role E checks before submission)

- [ ] New flood = **directional decrease** (post − pre < threshold), never `abs()`
- [ ] Permanent water (`permanent_water_mask == 1`) excluded; reservoir drawdown never counted
- [ ] All areas and lengths computed in **EPSG:32642**
- [ ] Roads **clipped** to the flood extent; drivable total uses `is_drivable == True`; per-class breakdown included
- [ ] Road totals labelled **indicative**
- [ ] Thresholds tuned on the 10 dev points only; 36 validation points used for reporting only
- [ ] 5 categories sum to 36; "uncertain" means `suggested_label == uncertain` only (8 points)
- [ ] Limitations stated: wet soil and irrigation, vegetation and buildings (double-bounce), the 1-day optical vs SAR gap, the map shows 5 May and not the peak
- [ ] `priority_locations` has ≥ 10 rows with lat/lon in EPSG:4326 and a clear reason for each
- [ ] README has all 7 sections, including the AI disclosure
- [ ] Video ≤ 3 min; slides ≤ 10; everything in English
