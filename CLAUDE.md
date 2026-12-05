# FloodGuard: master brief for every agent and session

## Mission

Win **1st place** in the Uzspace Hackathon, **Challenge 1: Flood Impact Analysis** (Sardoba Dam Breach, Syrdarya, Uzbekistan, breach 2020-05-01).
Final deadline: **2026-12-06 12:00 UTC+05:00**. Internal target: everything pushed by **11:00**.

The jury rewards **credible evidence, sound and reproducible method, practical usability and honest limitations over visual polish**. Visual quality still matters: the 3D viewer must look modern and professional. But every visual has to serve the evidence.

| Criterion | Weight | What earns it here |
|---|---|---|
| Working solution & live demo | 30% | 3D viewer on real data, priority list, 60-second demo path, video |
| Data & methods | 20% | Directional SAR change rule, permanent-water handling, EPSG:32642, uncertainty discussion |
| Validation & quality | 20% | 36-point sample check, dev/validation split respected, error examples, sensitivity analysis |
| Reproducibility & docs | 15% | One command `python -m src.run_all`, pinned deps, README, all `outputs/` files |
| Independent contribution | 15% | Documented parameter choices, honest AI disclosure, the team can explain every module |

## Non-negotiable rules (from the official brief)

1. New flood = **directional backscatter decrease** (`post - pre < T`, negative T), never `abs()`. Exclude `permanent_water_mask == 1`. Reservoir drawdown must never count as new flood.
2. All areas and lengths in **EPSG:32642**. Only `priority_locations` lat/lon and web files use EPSG:4326.
3. Roads: **clip** geometry to the flood extent and measure the clipped length. Drivable total = `is_drivable == True`. Report a per-`highway` breakdown. Road totals are **indicative** (OSM postdates 2020).
4. Cropland = `cropland_mask_2020.tif == 1` (WorldCover 2020 class 40).
5. Tune **only** on the 10 dev points (`dev_examples.gpkg`, column `label`). The 36 validation points (`suggested_label`) are for reporting only. **Flood-detection code must never read the validation set.**
6. Validation: 5 mutually exclusive categories summing to 36. "Uncertain cases" = `suggested_label == "uncertain"` only (8 points). Category strings exactly: `Correctly detected flooding`, `False positives`, `Missed flooding`, `Correctly non-flooded`, `Uncertain cases`. Sample counts describe the sample only, **not** area-wide accuracy.
7. Do not use Sentinel-2 2020-04-19 / 2020-05-04 in detection (it would break validation independence).
8. Interpretation: inside the footprint = **potentially exposed**. Not damage, not closure, not people.
9. State these limitations: wet irrigated fields (May), flooded vegetation and buildings (double-bounce), the 1-day optical (May 4) vs SAR (May 5) gap, and that the map shows May 5 and not the peak.
10. Never commit `data/`. Everything in the repo is in **English**.

## Required outputs (exact paths)

`outputs/summary_metrics.csv` (template rows: `metric,value,unit,notes`, 9 metrics), `outputs/exposed_roads_by_class.csv` (`highway,is_drivable,exposed_km`), `outputs/validation_results.csv` (`point_id,suggested_label,model_output,category`, 36 rows), `outputs/priority_locations.csv` + `.geojson` (template columns `location_id,lat,lon,asset_type,priority_rank,priority_reason,confidence,notes`, at least 10 rows, `FL-001…`), `outputs/new_flood_extent.gpkg`, `outputs/exposed_roads.gpkg`, `outputs/exposed_cropland.tif` (all EPSG:32642).

## Data facts (verified 2026-12-05)

- Pack root: `data/uzspace_ch1_sardoba_flood_pack/` (`src/config.py` finds it). Grid **2903 × 3018 px at 10 m**, EPSG:32642, bounds 433760, 4466690, 462790, 4496870. All rasters share this grid. SAR float32 dB, NoData −9999 (0% NoData in the AOI).
- AOI 87,612.5 ha. Permanent water 2,269.9 ha. Cropland 64,186.8 ha. Roads 1,263 features, 832.94 km (563.58 km drivable). Classes: trunk, primary, secondary, tertiary, unclassified, residential, living_street (+ links) are drivable; service, track, path, footway, construction are not.
- Roads columns: `osm_id, highway, name, ref, surface, is_drivable, length_m, length_km` (MultiLineString).
- Validation and dev columns: `stratum, s2_pre_mndwi, s2_post_mndwi, worldcover_class, near_road_m, …, point_id, split, suggested_label|label, lon, lat`. Labels: `flooded`, `non_flooded`, `uncertain`. Validation counts: 14 / 14 / 8.
- Speckle filtering is **not** mentioned in the pack README, so we filter ourselves.
- Dev-point insight (3×3 median):
  - Flooded points have post VV −17.4 to −18.8 dB.
  - Non-flooded points have post VV −7.3 to −8.1 dB.
  - DEV-01 (flooded) has dVV only −2.3 but dVH −6.4, so VV-only with −3 dB would miss it. Use VV and VH change together.
  - DEV-02 (flooded) shows no SAR signal (post VV −10.0). Likely flooded vegetation, shallow water or recession: a documented limitation.
- Global percentiles: post VV p5 −18.6, p50 −9.3. dVV p5 −7.8.

## Architecture and ownership

```
src/config.py            integrator (main session) — agents do NOT edit it; ask for new constants
src/flood_detection.py   Role A  -> flood_mask.tif, flood_confidence.tif, new_flood_extent.gpkg, method_params.json, dev_check.csv
src/analysis.py          Role A  -> sensitivity.csv, docs/figures/*.png
src/exposure.py          Role B  -> exposed_cropland.tif, exposed_roads.gpkg, exposed_roads_by_class.csv, summary_metrics.csv, data_context.csv
src/validation.py        Role B  -> validation_results.csv, validation_summary.csv, validation_details.csv
src/priority.py          Role C  -> priority_locations.csv/.geojson
src/export_web.py        Role C  -> docs/data/*
src/run_all.py           Role C  -> flood_detection, analysis, exposure, validation, priority, export_web
docs/ (except data/, figures/)  Role D -> 3D web viewer (GitHub Pages serves /docs)
README.md, presentation/        Role E (presenter) + integrator
```

Run everything with `.venv/bin/python -m src.run_all`. Use `FLOODGUARD_OUT` and `FLOODGUARD_WEB` to write to a scratch folder while developing in parallel.

## Web data contract (`docs/data/`, all EPSG:4326)

- `aoi.geojson`: the pilot boundary polygon.
- `new_flood.geojson`: flood polygons simplified about 10 m, properties `{id, area_ha}`.
- `exposed_roads.geojson`: clipped lines `{highway, is_drivable, name, exposed_km}`.
- `roads.geojson`: drivable roads for context `{highway, name}`, simplified.
- `priority.geojson`: points with all priority columns plus `score, pre_vv, post_vv, d_vv, d_vh`.
- `validation.geojson`: points `{point_id, suggested_label, model_output, category, stratum}`.
- `overlays.json`: `{"coordinates": [[lon,lat] TL, TR, BR, BL], "layers": [{"id","file","label","date"}]}`.
  - PNG overlays are RGBA, warped to EPSG:3857, at most 2048 px on the long side.
  - Ids: `sar_pre_vv`, `sar_post_vv`, `sar_diff_vv`, `flood_confidence`, `permanent_water`, `exposed_cropland`.
- `metrics.json`, with these fields:
  - `is_mock`, `generated_at`
  - `event` with `{name, breach_date, pre_date, post_date, pre_scene, post_scene}`
  - `metrics` with `{flood_ha, cropland_ha, drivable_km, all_roads_km}`
  - `indicative` with `{roads: true, cropland: false}`
  - `roads_by_class` as a list of `{highway, is_drivable, exposed_km}`
  - `validation` with `{counts: {correct_flood, false_positive, missed_flood, correct_non_flood, uncertain}, total}`
  - `method` (parameters + rationale), `sensitivity` as a list of `{t_diff_db, t_water_db, flood_ha}`
  - `method_steps` as a list of `{title, text, image}`, `limitations` as a list, `data_context` as an object
- `docs/figures/`: method figures produced by `src/analysis.py` (referenced by `method_steps[].image` as `figures/<name>.png`).

## Engineering standards

- Deterministic, no hidden manual steps. Every number in the README comes from a file in `outputs/`.
- Read pixel area from the raster transform instead of hard-coding it.
- Keep web payload small (under about 8 MB total in `docs/data`).
- Clear English docstrings. Explain *why* a parameter value was chosen, not just what it is.
- Keep a short log of AI-assisted work for README §7. Every module has a human owner who can explain it.
- Do not commit or push unless the user asks.

## Viewer design principles

Modern, calm, professional "mission control" look:
- Full-bleed 3D map with floating glass panels, one accent colour per data layer and clear typography (Inter).
- Every number carries its unit, date and an "indicative" tag where the brief requires it.
- A guided **60-second tour** gives the demo path.
- Works on a 1366×768 laptop and on a 1920×1080 projector. Never hides the evidence behind decoration.
