"""Shared configuration and file contract for the FloodGuard pipeline.

Every module imports paths and parameters from here, so team members never
hard-code paths and the whole pipeline can be re-run with one command.

Data pack layout (Challenge 1, Sardoba): unzip uzspace_ch1_sardoba_flood_pack.zip
into ./data/ so that ./data/01_aoi/ exists (a single extra top folder is also fine).
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Optional overrides (used by tests / parallel development only):
#   FLOODGUARD_DATA  -> data pack location   (default ./data)
#   FLOODGUARD_OUT   -> outputs folder       (default ./outputs)
#   FLOODGUARD_WEB   -> web root folder      (default ./docs)
_ENV_DATA = os.environ.get("FLOODGUARD_DATA")
_ENV_OUT = os.environ.get("FLOODGUARD_OUT")
_ENV_WEB = os.environ.get("FLOODGUARD_WEB")


def _find_pack_root(base: Path) -> Path:
    """Return the folder that contains 01_aoi/, either data/ itself or one level below."""
    candidates = [base, *sorted(p for p in base.glob("*") if p.is_dir())]
    for folder in candidates:
        if (folder / "01_aoi").is_dir():
            return folder
    return base


DATA = _find_pack_root(Path(_ENV_DATA) if _ENV_DATA else ROOT / "data")

# ---------------------------------------------------------------- inputs
AOI = DATA / "01_aoi" / "pilot_boundary.gpkg"

SAR_DIR = DATA / "02_sar"
PRE_VV = SAR_DIR / "s1a_pre_20200423_vv_db.tif"
PRE_VH = SAR_DIR / "s1a_pre_20200423_vh_db.tif"
POST_VV = SAR_DIR / "s1a_post_20200505_vv_db.tif"
POST_VH = SAR_DIR / "s1a_post_20200505_vh_db.tif"
PRE_DATE = "2020-04-23"
POST_DATE = "2020-05-05"
BREACH_DATE = "2020-05-01"
PRE_SCENE = "S1A_IW_GRDH_1SDV_20200423T012955_20200423T013020_032248_03BAF3_rtc"
POST_SCENE = "S1A_IW_GRDH_1SDV_20200505T012956_20200505T013021_032423_03C11E_rtc"

JRC_OCCURRENCE = DATA / "03_water" / "jrc_gsw_occurrence_2020.tif"
PERMANENT_WATER = DATA / "03_water" / "permanent_water_mask.tif"

WORLDCOVER = DATA / "04_exposure" / "worldcover_2020_10m.tif"
CROPLAND = DATA / "04_exposure" / "cropland_mask_2020.tif"
ROADS = DATA / "04_exposure" / "osm_roads.gpkg"

DEV_POINTS = DATA / "05_validation" / "dev_examples.gpkg"          # tuning allowed (column: label)
VALIDATION_POINTS = DATA / "05_validation" / "validation_points.gpkg"  # NO tuning (column: suggested_label)

TEMPLATES = DATA / "06_templates"

# ---------------------------------------------------------------- constants (from the challenge brief)
CRS = "EPSG:32642"      # all areas and lengths are computed in this CRS
WEB_CRS = "EPSG:4326"   # priority_locations lat/lon and web layers only
SAR_NODATA = -9999.0
WORLDCOVER_CROPLAND = 40
WORLDCOVER_BUILTUP = 50
DRIVABLE_CLASSES = {
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "unclassified", "residential", "living_street",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
}

# ---------------------------------------------------------------- method parameters
# The flood analyst owns the final values. They are chosen on DEV_POINTS only, written to
# METHOD_PARAMS_JSON and justified in README.md. Never tune them on VALIDATION_POINTS.
# (The data pack README does not mention speckle filtering, so we filter ourselves.)
SPECKLE_FILTER = "median"
SPECKLE_WINDOW = 5          # pixels
T_DIFF_DB = -3.0            # change rule: post - pre < T_DIFF_DB (directional decrease, never abs())
T_WATER_DB = None           # post VV water threshold; None = derive with Otsu, then record the value
MIN_PATCH_PX = 10           # remove flood patches smaller than this (10 px = 0.1 ha at 10 m)

# ---------------------------------------------------------------- outputs (required by the brief)
OUT = Path(_ENV_OUT) if _ENV_OUT else ROOT / "outputs"
INTERMEDIATE = OUT / "intermediate"                   # gitignored
FLOOD_MASK_TIF = INTERMEDIATE / "flood_mask.tif"      # uint8 0/1 on the SAR grid, EPSG:32642
FLOOD_CONFIDENCE_TIF = INTERMEDIATE / "flood_confidence.tif"  # uint8 0=none 1=low 2=medium 3=high
METHOD_PARAMS_JSON = OUT / "method_params.json"       # final parameters + rationale (flood analyst)
DEV_CHECK_CSV = OUT / "dev_check.csv"                 # 10 dev points: values and model output
SENSITIVITY_CSV = OUT / "sensitivity.csv"             # flooded ha under alternative thresholds
VALIDATION_SUMMARY = OUT / "validation_summary.csv"   # 5 category counts + example ids
VALIDATION_DETAILS = OUT / "validation_details.csv"   # per point SAR values and notes
DATA_CONTEXT = OUT / "data_context.csv"               # dates, coverage gaps, indicative flags
PRIORITY_GEOJSON = OUT / "priority_locations.geojson"

SUMMARY_METRICS = OUT / "summary_metrics.csv"
ROADS_BY_CLASS = OUT / "exposed_roads_by_class.csv"
VALIDATION_RESULTS = OUT / "validation_results.csv"
PRIORITY_LOCATIONS = OUT / "priority_locations.csv"
NEW_FLOOD_GPKG = OUT / "new_flood_extent.gpkg"
EXPOSED_ROADS_GPKG = OUT / "exposed_roads.gpkg"
EXPOSED_CROPLAND_TIF = OUT / "exposed_cropland.tif"

# ---------------------------------------------------------------- web viewer (GitHub Pages serves docs/)
WEB_ROOT = Path(_ENV_WEB) if _ENV_WEB else ROOT / "docs"
WEB_DATA = WEB_ROOT / "data"        # GeoJSON in EPSG:4326 + PNG overlays + metrics.json (export_web)
FIGURES = WEB_ROOT / "figures"      # method figures: histograms, sensitivity, step images (analysis)
