"""Step 5. Export layers for the 3D viewer (owner: Role C, pipeline & priority).

Writes into config.WEB_DATA (docs/data/), all in EPSG:4326, following the "Web data contract" in CLAUDE.md:
  aoi.geojson, new_flood.geojson, exposed_roads.geojson, roads.geojson, priority.geojson,
  validation.geojson, overlays.json, metrics.json and six RGBA PNG overlays:
  sar_pre_vv.png, sar_post_vv.png, sar_diff_vv.png, flood_confidence.png, permanent_water.png,
  exposed_cropland.png.

Choices and why:
  * Vector layers are simplified in EPSG:32642 (metres) BEFORE reprojecting, so the tolerance is a
    true ground distance (flood polygons 10 m, context roads 10 m, exposed roads 2 m). Flood slivers
    below 0.1 ha are dropped from the web layer only; all numbers still come from outputs/.
  * PNG overlays are warped to EPSG:3857 (the map's own projection) so the image is an axis-aligned
    rectangle and the four lon/lat corners in overlays.json place it exactly. Long side <= 2048 px.
    Pixels outside the pilot boundary are transparent.
  * Pre and post SAR use the SAME fixed stretch (SAR_STRETCH_DB) so their grey levels are directly
    comparable in the slider; downsampling averages linear power, not dB.
  * The difference image uses the same median filter as detection (config.SPECKLE_WINDOW) and a
    diverging palette: blue = backscatter decrease (candidate new water), red = increase. Changes
    smaller than DIFF_CLEAR_DB are transparent so only meaningful change is coloured.
  * Coordinates are rounded (5 decimals ~1 m for lines/polygons, 6 for points) to keep docs/data small.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from matplotlib import colormaps
from PIL import Image
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.warp import Resampling, reproject, transform_bounds
from scipy import ndimage

from src import config
from src.exposure import read_band
from src.validation import find_param as _find

# ---------------------------------------------------------------- module constants
WEB_MERCATOR = "EPSG:3857"
MAX_PX = 2048                       # categorical overlays (compress well)
MAX_PX_SAR = 1600                   # noisy SAR layers: ~25 m display pixels keep docs/data under ~8 MB
SAR_STRETCH_DB = (-22.0, -2.0)      # same stretch for pre and post (comparable grey levels)
SAR_GREY_LEVELS = 32                # display quantisation (0.65 dB steps): invisible on speckle, halves PNG size
DIFF_RANGE_DB = 8.0                 # colour saturates at +-8 dB
DIFF_STEP_DB = 1.0                  # display quantisation of the change image
DIFF_CLEAR_DB = abs(config.T_DIFF_DB)   # |change| below the detection threshold magnitude is transparent
FLOOD_SIMPLIFY_M = 10.0
ROAD_SIMPLIFY_M = 10.0
EXPOSED_SIMPLIFY_M = 2.0
MIN_WEB_POLY_HA = 0.1
POLY_DECIMALS = 5
POINT_DECIMALS = 6
CONF_COLORS = {1: (158, 202, 225), 2: (66, 146, 198), 3: (8, 48, 107)}     # light -> deep blue
PERMANENT_WATER_COLOR = (11, 31, 75)                                       # dark navy
CROPLAND_COLOR = (245, 158, 11)                                            # amber
OVERLAY_ALPHA = 215


# ---------------------------------------------------------------- vector helpers
def write_geojson(gdf: gpd.GeoDataFrame, name: str, decimals: int = POLY_DECIMALS) -> None:
    path = config.WEB_DATA / name
    if path.exists():
        path.unlink()
    gdf.to_crs(config.WEB_CRS).to_file(path, driver="GeoJSON", RFC7946="YES",
                                       COORDINATE_PRECISION=decimals, WRITE_NAME="NO")


def export_vectors() -> dict:
    aoi = gpd.read_file(config.AOI).to_crs(config.CRS)
    write_geojson(aoi[["event_name", "area_ha", "geometry"]], "aoi.geojson")

    flood = gpd.read_file(config.NEW_FLOOD_GPKG).to_crs(config.CRS)
    if "id" not in flood.columns:
        flood["id"] = np.arange(1, len(flood) + 1)
    flood["area_ha"] = (flood.geometry.area / 1e4).round(2)
    flood = flood[flood["area_ha"] >= MIN_WEB_POLY_HA].copy()
    flood["geometry"] = flood.geometry.simplify(FLOOD_SIMPLIFY_M, preserve_topology=True)
    flood = flood[~flood.geometry.is_empty]
    cols = ["id", "area_ha"] + (["mean_confidence"] if "mean_confidence" in flood.columns else [])
    if "mean_confidence" in flood.columns:
        flood["mean_confidence"] = flood["mean_confidence"].astype(float).round(2)
    write_geojson(flood[cols + ["geometry"]], "new_flood.geojson")

    exp = gpd.read_file(config.EXPOSED_ROADS_GPKG).to_crs(config.CRS)
    exp["geometry"] = exp.geometry.simplify(EXPOSED_SIMPLIFY_M, preserve_topology=True)
    exp["exposed_km"] = exp["exposed_km"].astype(float).round(3)
    exp["is_drivable"] = exp["is_drivable"].astype(bool)
    write_geojson(exp[["highway", "is_drivable", "name", "ref", "exposed_km", "geometry"]], "exposed_roads.geojson")

    roads = gpd.read_file(config.ROADS).to_crs(config.CRS)
    roads = roads[roads["is_drivable"].astype(bool)].copy()
    roads["geometry"] = roads.geometry.simplify(ROAD_SIMPLIFY_M, preserve_topology=True)
    write_geojson(roads[["highway", "name", "ref", "geometry"]], "roads.geojson")

    pr = gpd.read_file(config.PRIORITY_GEOJSON)
    write_geojson(pr, "priority.geojson", POINT_DECIMALS)

    vp = gpd.read_file(config.VALIDATION_POINTS).to_crs(config.CRS)
    res = pd.read_csv(config.VALIDATION_RESULTS)
    v = vp[["point_id", "stratum", "geometry"]].merge(res, on="point_id", how="inner")
    if config.VALIDATION_DETAILS.exists():
        det = pd.read_csv(config.VALIDATION_DETAILS)
        keep = [c for c in ("point_id", "post_vv", "d_vv", "d_vh", "s2_pre_mndwi", "s2_post_mndwi", "note")
                if c in det.columns]
        v = v.merge(det[keep], on="point_id", how="left")
    v = gpd.GeoDataFrame(v, geometry="geometry", crs=config.CRS)
    first = ["point_id", "suggested_label", "model_output", "category", "stratum"]
    write_geojson(v[first + [c for c in v.columns if c not in first + ["geometry"]] + ["geometry"]],
                  "validation.geojson", POINT_DECIMALS)
    return {"flood_polygons_web": int(len(flood))}


# ---------------------------------------------------------------- raster helpers
def web_grid(src_profile, max_px: int = MAX_PX) -> tuple:
    """Target EPSG:3857 grid covering the SAR grid footprint, long side max_px.

    The bounds are identical for every max_px (pixel size adapts), so all overlays share the
    same four corner coordinates in overlays.json.
    """
    t = src_profile["transform"]
    left, top = t.c, t.f
    right, bottom = left + t.a * src_profile["width"], top + t.e * src_profile["height"]
    l, b, r, tt = transform_bounds(src_profile["crs"], WEB_MERCATOR, left, bottom, right, top, densify_pts=51)
    scale = max(r - l, tt - b) / max_px
    width, height = int(math.ceil((r - l) / scale)), int(math.ceil((tt - b) / scale))
    transform = rasterio.transform.from_bounds(l, b, r, tt, width, height)
    return transform, width, height, (l, b, r, tt)


def aoi_inside(dst_transform, width, height) -> np.ndarray:
    aoi = gpd.read_file(config.AOI).to_crs(WEB_MERCATOR)
    return rasterize(((g, 1) for g in aoi.geometry), out_shape=(height, width), transform=dst_transform,
                     fill=0, dtype="uint8").astype(bool)


def warp(arr: np.ndarray, src_profile, dst_transform, width, height, resampling, src_nodata=None, dst_nodata=None,
         dtype="float32") -> np.ndarray:
    dst = np.full((height, width), dst_nodata if dst_nodata is not None else 0, dtype=dtype)
    reproject(source=arr, destination=dst, src_transform=src_profile["transform"], src_crs=src_profile["crs"],
              dst_transform=dst_transform, dst_crs=WEB_MERCATOR, resampling=resampling,
              src_nodata=src_nodata, dst_nodata=dst_nodata)
    return dst


def save_png(rgba: np.ndarray, name: str) -> None:
    img = Image.fromarray(np.ascontiguousarray(rgba, dtype="uint8"))     # (h, w, 4) uint8 -> RGBA
    assert img.mode == "RGBA"
    img.save(config.WEB_DATA / name, optimize=True)


def filtered_db(path) -> np.ndarray:
    """SAR dB with the same median filter as detection (config.SPECKLE_WINDOW); NoData stays NaN."""
    db, _ = read_band(path, masked_nodata=True)
    valid = np.isfinite(db)
    filt = ndimage.median_filter(np.nan_to_num(db, nan=-30.0), size=int(config.SPECKLE_WINDOW))
    return np.where(valid, filt, np.nan).astype("float32")


def sar_png(db: np.ndarray, name, prof, grid, inside) -> None:
    """Grey SAR image with the fixed dB stretch.

    Shows the same median-filtered radar the detection uses, averages linear power (not dB)
    when downsampling, and quantises to SAR_GREY_LEVELS grey levels for a small PNG.
    """
    dst_t, w, h, _ = grid
    lin = np.where(np.isfinite(db), 10.0 ** (db / 10.0), np.nan).astype("float32")
    lin_w = warp(lin, prof, dst_t, w, h, Resampling.average, src_nodata=np.nan, dst_nodata=np.nan)
    with np.errstate(divide="ignore", invalid="ignore"):
        db_w = 10.0 * np.log10(lin_w)
    lo, hi = SAR_STRETCH_DB
    n = SAR_GREY_LEVELS - 1
    g = np.round(np.clip((np.nan_to_num(db_w, nan=lo) - lo) / (hi - lo), 0, 1) * n) * (255.0 / n)
    valid = np.isfinite(db_w) & inside
    rgba = np.zeros((h, w, 4), "uint8")
    for k in range(3):
        rgba[..., k] = np.where(valid, g, 0).astype("uint8")
    rgba[..., 3] = np.where(valid, 255, 0)
    save_png(rgba, name)


def diff_png(pre_f: np.ndarray, post_f: np.ndarray, prof, grid, inside) -> None:
    """Directional change post - pre (filtered dB): blue decrease, red increase, small change clear."""
    dst_t, w, h, _ = grid
    d = (post_f - pre_f).astype("float32")          # NaN where either date is NoData
    d_w = warp(d, prof, dst_t, w, h, Resampling.average, src_nodata=np.nan, dst_nodata=np.nan)
    q = np.round(np.nan_to_num(d_w) / DIFF_STEP_DB) * DIFF_STEP_DB
    norm = np.clip((q + DIFF_RANGE_DB) / (2 * DIFF_RANGE_DB), 0, 1)
    rgba = (colormaps["RdBu_r"](norm) * 255).astype("uint8")       # low (decrease) blue, high red
    mag = np.clip((np.abs(q) - DIFF_CLEAR_DB) / (DIFF_RANGE_DB - DIFF_CLEAR_DB), 0, 1)
    alpha = np.where((np.abs(q) >= DIFF_CLEAR_DB) & np.isfinite(d_w) & inside, 110 + 145 * mag, 0).astype("uint8")
    rgba[..., 3] = alpha
    rgba[alpha == 0, :3] = 0                                        # uniform transparent pixels compress well
    save_png(rgba, "sar_diff_vv.png")


def class_png(arr: np.ndarray, colors: dict, name: str, prof, grid, inside) -> None:
    """Categorical overlay: mode resampling keeps classes crisp and representative."""
    dst_t, w, h, _ = grid
    a = warp(arr.astype("uint8"), prof, dst_t, w, h, Resampling.mode, dtype="uint8")
    rgba = np.zeros((h, w, 4), "uint8")
    for value, rgb in colors.items():
        sel = (a == value) & inside
        rgba[sel, :3] = rgb
        rgba[sel, 3] = OVERLAY_ALPHA
    save_png(rgba, name)


def export_overlays() -> dict:
    _, prof = read_band(config.POST_VV)
    sgrid = web_grid(prof, MAX_PX_SAR)
    s_inside = aoi_inside(*sgrid[:3])
    pre_f, post_f = filtered_db(config.PRE_VV), filtered_db(config.POST_VV)
    sar_png(pre_f, "sar_pre_vv.png", prof, sgrid, s_inside)
    sar_png(post_f, "sar_post_vv.png", prof, sgrid, s_inside)
    diff_png(pre_f, post_f, prof, sgrid, s_inside)
    del pre_f, post_f

    grid = web_grid(prof, MAX_PX)
    dst_t, w, h, (l, b, r, t) = grid
    inside = aoi_inside(dst_t, w, h)

    conf_path = config.FLOOD_CONFIDENCE_TIF if config.FLOOD_CONFIDENCE_TIF.exists() else config.FLOOD_MASK_TIF
    conf, _ = read_band(conf_path)
    class_png(conf, CONF_COLORS if conf_path == config.FLOOD_CONFIDENCE_TIF else {1: CONF_COLORS[2]},
              "flood_confidence.png", prof, grid, inside)
    pw, _ = read_band(config.PERMANENT_WATER)
    class_png((pw == 1).astype("uint8"), {1: PERMANENT_WATER_COLOR}, "permanent_water.png", prof, grid, inside)
    ec, _ = read_band(config.EXPOSED_CROPLAND_TIF)
    class_png((ec == 1).astype("uint8"), {1: CROPLAND_COLOR}, "exposed_cropland.png", prof, grid, inside)

    tr = Transformer.from_crs(WEB_MERCATOR, config.WEB_CRS, always_xy=True)
    corners = [tr.transform(x, y) for x, y in ((l, t), (r, t), (r, b), (l, b))]   # TL, TR, BR, BL
    lo, hi = SAR_STRETCH_DB
    layers = [
        {"id": "sar_pre_vv", "file": "sar_pre_vv.png", "label": "Radar before (Sentinel-1 VV)",
         "date": config.PRE_DATE, "legend": f"grey {lo:g} dB (black) to {hi:g} dB (white); water is dark; "
                                             f"{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW} median filtered"},
        {"id": "sar_post_vv", "file": "sar_post_vv.png", "label": "Radar after (Sentinel-1 VV)",
         "date": config.POST_DATE, "legend": f"grey {lo:g} dB (black) to {hi:g} dB (white); same stretch and "
                                              f"filter as the pre image"},
        {"id": "sar_diff_vv", "file": "sar_diff_vv.png", "label": "Radar change VV (after - before)",
         "date": f"{config.PRE_DATE} to {config.POST_DATE}",
         "legend": f"blue = decrease (new water), red = increase, -{DIFF_RANGE_DB:g} to +{DIFF_RANGE_DB:g} dB; "
                   f"|change| < {DIFF_CLEAR_DB:g} dB transparent; {config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW} median filtered"},
        {"id": "flood_confidence", "file": "flood_confidence.png", "label": "New flood, by confidence",
         "date": config.POST_DATE, "legend": "light = low, mid = medium, deep blue = high confidence"},
        {"id": "permanent_water", "file": "permanent_water.png", "label": "Permanent water (excluded)",
         "date": "JRC GSW 2020 / WorldCover 2020", "legend": "dark navy; never counted as new flood"},
        {"id": "exposed_cropland", "file": "exposed_cropland.png", "label": "Potentially exposed cropland",
         "date": f"{config.POST_DATE} x WorldCover 2020", "legend": "amber = flood AND WorldCover 2020 cropland"},
    ]
    overlays = {"coordinates": [[round(x, 6), round(y, 6)] for x, y in corners],
                "image_crs": WEB_MERCATOR, "layers": layers}
    (config.WEB_DATA / "overlays.json").write_text(json.dumps(overlays, indent=2))
    return overlays


# ---------------------------------------------------------------- metrics.json
def _num(df: pd.DataFrame, metric: str):
    v = df.loc[df["metric"] == metric, "value"]
    if v.empty or str(v.iloc[0]).strip() == "":
        return None
    x = float(v.iloc[0])
    return int(x) if df.loc[df["metric"] == metric, "unit"].iloc[0] == "count" else x


def load_sensitivity() -> list:
    if not config.SENSITIVITY_CSV.exists():
        return []
    s = pd.read_csv(config.SENSITIVITY_CSV)
    lower = {c.lower(): c for c in s.columns}
    alias = {"t_diff_db": ["t_diff_db", "t_diff", "diff_db", "t_diff_dB"],
             "t_water_db": ["t_water_db", "t_water", "water_db", "t_water_dB"],
             "flood_ha": ["flood_ha", "flooded_ha", "area_ha", "flood_area_ha"]}
    for target, names in alias.items():
        if target not in s.columns:
            for n in names:
                if n.lower() in lower:
                    s = s.rename(columns={lower[n.lower()]: target})
                    break
    s = s.astype(object).where(pd.notna(s), None)
    return s.to_dict(orient="records")


def figure_path(i: int, default: str) -> str:
    """Use the step figure analysis.py actually produced (steps_<i>_*.png), else the agreed default name."""
    found = sorted(config.FIGURES.glob(f"steps_{i}_*.png")) if config.FIGURES.exists() else []
    return f"figures/{found[0].name}" if found else f"figures/{default}"


_PARAM_LABELS = {
    "speckle_filter": ("Speckle filter", ""),
    "t_water_db": ("Water threshold T_water (post VV, Otsu)", "dB"),
    "t_diff_db": ("Change threshold T_diff (VV)", "dB"),
    "t_diff_vh_db": ("Change threshold T_diff (VH)", "dB"),
    "change_combination": ("VV / VH combination", ""),
    "permanent_water_exclusion": ("Permanent water exclusion", ""),
    "min_patch_px": ("Minimum flood patch (10 m pixels)", "px"),
    "morphology": ("Morphology", ""),
    "confidence": ("Confidence classes", ""),
}


def web_method(raw: dict) -> dict:
    """Compact method block for the viewer: rule + one row per parameter (value, unit, rationale)."""
    rows = []
    for key, spec in (raw.get("parameters") or {}).items():
        if not isinstance(spec, dict):
            continue
        label, unit = _PARAM_LABELS.get(key, (key.replace("_", " ").capitalize(), ""))
        value = spec.get("value")
        if isinstance(value, dict):  # e.g. confidence classes -> "low: ...; medium: ...; high: ..."
            value = "; ".join(f"{k}: {v}" for k, v in value.items())
        rows.append({"name": key, "label": label, "value": value, "unit": unit,
                     "rationale": spec.get("rationale", "")})
    return {"rule": raw.get("rule", ""), "tuning_set": raw.get("tuning_set", ""), "parameters": rows,
            "t_water_db": raw.get("t_water_db"), "t_diff_db": raw.get("t_diff_db")}


def build_metrics() -> dict:
    sm = pd.read_csv(config.SUMMARY_METRICS, dtype=str, keep_default_na=False)
    method = json.loads(config.METHOD_PARAMS_JSON.read_text()) if config.METHOD_PARAMS_JSON.exists() else {}
    t_diff = _find(method, ["t_diff_db", "T_DIFF_DB", "t_diff"], config.T_DIFF_DB)
    t_water = _find(method, ["t_water_db", "T_WATER_DB", "t_water", "otsu_db"], config.T_WATER_DB)
    win = _find(method, ["speckle_window", "speckle_window_px", "SPECKLE_WINDOW"], config.SPECKLE_WINDOW)
    mmu = _find(method, ["min_patch_px", "MIN_PATCH_PX"], config.MIN_PATCH_PX)
    tw = f"{t_water:g} dB" if t_water is not None else "the Otsu threshold"
    rule = next((str(v) for k, v in method.items() if k.lower() in ("change_rule", "rule", "flood_rule")
                 and isinstance(v, str)), "")
    pol = "in VV or VH" if (" OR " in rule.upper() and "VH" in rule.upper()) else ""

    rbc = pd.read_csv(config.ROADS_BY_CLASS)
    rbc["is_drivable"] = rbc["is_drivable"].astype(str).str.lower().eq("true")
    counts = {key: _num(sm, metric) for metric, key in (
        ("diag_correctly_detected_flooding", "correct_flood"), ("diag_false_positives", "false_positive"),
        ("diag_missed_flooding", "missed_flood"), ("diag_correctly_non_flooded", "correct_non_flood"),
        ("diag_uncertain_cases", "uncertain"))}
    vsum = pd.read_csv(config.VALIDATION_SUMMARY, keep_default_na=False) if config.VALIDATION_SUMMARY.exists() else None
    dc = pd.read_csv(config.DATA_CONTEXT, dtype=str, keep_default_na=False) if config.DATA_CONTEXT.exists() else None

    steps = [
        ("1. Pre-event radar (23 Apr 2020)", "steps_1_pre.png",
         "Sentinel-1 radar image eight days before the breach. Dry fields and settlements return a bright "
         "signal; smooth open water reflects the radar away and looks dark."),
        ("2. Post-event radar (5 May 2020)", "steps_2_post.png",
         "Same satellite orbit four days after the 1 May breach. Newly flooded land turns dark because the "
         "water surface acts like a mirror."),
        ("3. Change: only decreases count", "steps_3_change.png",
         f"We subtract before from after. Only a backscatter DECREASE of more than {abs(t_diff):g} dB"
         f"{' ' + pol if pol else ''} counts (never an absolute change), so brightening fields are not "
         f"mistaken for water."),
        ("4. Water threshold on the post image", "steps_4_water.png",
         f"A pixel must also be dark enough to be open water after the event (post VV below {tw}). "
         + ("The value comes from the image histogram (Otsu) and was checked on the 10 development points only."
            if _find(method, ["otsu_db", "otsu_value_db"]) is not None
            else "Thresholds were set on the 10 development points only.")),
        ("5. Permanent water removed", "steps_5_permanent.png",
         "Rivers, canals and the Sardoba reservoir (JRC occurrence >= 80% or WorldCover water) are excluded, "
         "so the reservoir drawdown after the breach is never counted as new flood."),
        ("6. Final new-flood extent", "steps_6_final.png",
         f"After a {int(win)}x{int(win)} median speckle filter and removal of patches under {int(mmu)} pixels, "
         f"the remaining area is the 5 May new-flood footprint, graded by confidence."),
    ]
    limitations = [
        "The map shows the situation on 5 May 2020 (radar pass 4 days after the 1 May breach), not the peak "
        "flood extent; water that had already drained or not yet arrived is not mapped.",
        "Wet, freshly irrigated cotton and wheat fields in May can darken the radar like water and may appear as "
        "false flooding; requiring both a strong decrease and a dark post-event signal limits but does not remove this.",
        "Flooded vegetation and flooded buildings can brighten the radar (double-bounce) instead of darkening it; "
        "a decrease-only rule cannot see them, so flooding in tall crops, orchards and settlements is likely under-mapped.",
        "The optical reference used for validation (Sentinel-2, 4 May) is one day before the radar pass (5 May); "
        "water may have spread or receded in between, so some disagreements are timing rather than model error.",
        "The 36 validation points are a small stratified sample: the five counts are diagnostics for this sample "
        "only, not an area-wide accuracy.",
        "Road exposure uses today's OpenStreetMap network, which postdates May 2020, so road lengths are indicative.",
        "Inside the footprint means potentially exposed: satellite radar cannot confirm structural damage, road "
        "closure or the presence of people.",
        "Permanent water is excluded by design, so flooding over permanent water areas themselves is not assessed.",
        f"At 10 m resolution with speckle filtering, features smaller than about {int(mmu)} pixels "
        f"({int(mmu) * 0.01:g} ha), narrow canals and single road lanes are not resolved individually.",
    ]
    metrics = {
        "is_mock": False,
        "provisional": bool(method.get("provisional", False)),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "event": {"name": "Sardoba Dam Breach", "breach_date": config.BREACH_DATE, "pre_date": config.PRE_DATE,
                  "post_date": config.POST_DATE, "pre_scene": config.PRE_SCENE, "post_scene": config.POST_SCENE},
        "metrics": {"flood_ha": _num(sm, "likely_newly_flooded_area"),
                    "cropland_ha": _num(sm, "potentially_exposed_cropland"),
                    "drivable_km": _num(sm, "potentially_exposed_drivable_roads"),
                    "all_roads_km": _num(sm, "potentially_exposed_all_roads")},
        "units": {"flood_ha": "ha", "cropland_ha": "ha", "drivable_km": "km", "all_roads_km": "km"},
        "indicative": {"roads": True, "cropland": False},
        "roads_by_class": [{"highway": r.highway, "is_drivable": bool(r.is_drivable),
                            "exposed_km": float(r.exposed_km)} for r in rbc.itertuples()],
        "validation": {
            "counts": counts,
            "total": int(sum(v for v in counts.values() if v is not None)),
            "note": "Sample counts for 36 stratified points only, not area-wide accuracy",
            "summary": vsum.to_dict(orient="records") if vsum is not None else [],
        },
        "method": web_method(method),
        "sensitivity": load_sensitivity(),
        "method_steps": [{"title": ttl, "text": txt, "image": figure_path(i, img)}
                         for i, (ttl, img, txt) in enumerate(steps, start=1)],
        "limitations": limitations,
        "data_context": dict(zip(dc["key"], dc["value"])) if dc is not None else {},
    }
    (config.WEB_DATA / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False))
    return metrics


# ---------------------------------------------------------------- main
def run() -> dict:
    config.WEB_DATA.mkdir(parents=True, exist_ok=True)
    info = export_vectors()
    export_overlays()
    m = build_metrics()
    files = sorted(p for p in config.WEB_DATA.iterdir() if p.is_file() and not p.name.startswith("."))
    total = sum(p.stat().st_size for p in files)
    for p in files:
        print(f"[export_web]   {p.name:<24} {p.stat().st_size / 1024:8.1f} KB")
    print(f"[export_web] {len(files)} files, total {total / 1e6:.2f} MB in {config.WEB_DATA} "
          f"({info['flood_polygons_web']} flood polygons on the web layer)")
    if total > 8e6:
        print("[export_web] WARNING: docs/data is above the ~8 MB budget")
    return {"total_bytes": total, "metrics": m["metrics"]}


if __name__ == "__main__":
    run()
