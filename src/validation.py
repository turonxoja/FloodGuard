"""Step 3. 36-point diagnostic sample check (owner: Role B, exposure & validation).

Reads:  config.FLOOD_MASK_TIF, config.FLOOD_CONFIDENCE_TIF (optional), config.VALIDATION_POINTS
        (column suggested_label), the four SAR rasters, config.METHOD_PARAMS_JSON (thresholds,
        only to explain errors in plain words)
Writes: config.VALIDATION_RESULTS   point_id,suggested_label,model_output,category (36 rows)
        config.VALIDATION_SUMMARY   category,reference_condition,model_output_rule,count,example_ids,note
        config.VALIDATION_DETAILS   per point SAR values, confidence, S2 MNDWI, auto note
        config.SUMMARY_METRICS      the five diag_* rows

Categories (mutually exclusive, must sum to 36):
  suggested_label == "uncertain"            -> Uncertain cases (8 points), whatever the model says
  flooded     & model flooded               -> Correctly detected flooding
  non_flooded & model flooded               -> False positives
  flooded     & model non-flooded           -> Missed flooding
  non_flooded & model non-flooded           -> Correctly non-flooded

Sampling choice: the model output is the SINGLE flood-mask pixel that contains the point.
The validation points sit exactly on 10 m pixel centres, and the mask is already speckle
filtered and cleaned of small patches, so a further 3x3 majority would only smooth the
product a second time and blur edge cases. The 3x3 median of the raw SAR values is still
reported in validation_details.csv to explain each decision.

This module runs AFTER detection and never feeds anything back: thresholds are never changed
after looking at these results. Counts describe this 36-point sample only, not area-wide accuracy.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
from scipy import ndimage

from src import config
from src.exposure import read_band, update_summary_metrics

# ---------------------------------------------------------------- module constants
SAMPLING = "single_pixel"            # see module docstring
SAR_WINDOW = 3                       # 3x3 median for the reported SAR values (explanation only)
NEAR_THRESHOLD_DB = 1.5              # "near threshold" when within this many dB of a threshold
INCREASE_DB = 3.0                    # a rise this large hints at double-bounce (flooded vegetation / buildings)
EDGE_DISTANCE_M = 30.0               # a flood edge this close suggests a boundary / geolocation effect
FALLBACK_T_WATER_DB = -15.0          # used only to word the notes if method_params.json lacks it
EXAMPLE_IDS_MAX = 6

CATEGORIES = [
    ("Correctly detected flooding", "flooded", "flooded", "diag_correctly_detected_flooding", "correct_flood"),
    ("False positives", "non_flooded", "flooded", "diag_false_positives", "false_positive"),
    ("Missed flooding", "flooded", "non_flooded", "diag_missed_flooding", "missed_flood"),
    ("Correctly non-flooded", "non_flooded", "non_flooded", "diag_correctly_non_flooded", "correct_non_flood"),
    ("Uncertain cases", "uncertain", "any", "diag_uncertain_cases", "uncertain"),
]
WORLDCOVER_NAMES = {10: "tree cover", 20: "shrubland", 30: "grassland", 40: "cropland", 50: "built-up",
                    60: "bare / sparse vegetation", 70: "snow and ice", 80: "permanent water",
                    90: "herbaceous wetland", 95: "mangroves", 100: "moss and lichen"}


# ---------------------------------------------------------------- helpers
def categorize(label: str, model: str) -> str:
    """Category per the brief. 'uncertain' wins regardless of the model output."""
    if label == "uncertain":
        return "Uncertain cases"
    if label == "flooded":
        return "Correctly detected flooding" if model == "flooded" else "Missed flooding"
    if label == "non_flooded":
        return "False positives" if model == "flooded" else "Correctly non-flooded"
    raise ValueError(f"unexpected suggested_label {label!r}")


def find_param(obj, names, default=None):
    """Search a (nested) method_params dict for the first matching key, case-insensitively."""
    wanted = {n.lower() for n in names}
    stack = [obj]
    while stack:
        cur = stack.pop(0)
        if isinstance(cur, dict):
            for k, v in cur.items():
                if str(k).lower() not in wanted:
                    continue
                if isinstance(v, dict):          # e.g. {"value": -16.2, "rationale": "..."}
                    v = v.get("value", v.get("db"))
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    return float(v)
            stack.extend(v for v in cur.values() if isinstance(v, (dict, list)))
        elif isinstance(cur, list):
            stack.extend(v for v in cur if isinstance(v, (dict, list)))
    return default


def load_thresholds() -> tuple[float, float]:
    params = {}
    if config.METHOD_PARAMS_JSON.exists():
        params = json.loads(config.METHOD_PARAMS_JSON.read_text())
    t_diff = find_param(params, ["t_diff_db", "T_DIFF_DB", "t_diff", "diff_threshold_db"], config.T_DIFF_DB)
    t_water = find_param(params, ["t_water_db", "T_WATER_DB", "t_water", "water_threshold_db", "otsu_db"],
                         config.T_WATER_DB if config.T_WATER_DB is not None else FALLBACK_T_WATER_DB)
    return t_diff, t_water


def window_median(arr: np.ndarray, rows, cols, size: int) -> np.ndarray:
    """NaN-aware size x size median around each (row, col)."""
    h = size // 2
    out = np.full(len(rows), np.nan, dtype="float32")
    for i, (r, c) in enumerate(zip(rows, cols)):
        win = arr[max(r - h, 0):r + h + 1, max(c - h, 0):c + h + 1]
        if np.isfinite(win).any():
            out[i] = np.nanmedian(win)
    return out


def explain(row, t_diff: float, t_water: float) -> str:
    """Short plain-English note for each point, focused on likely error causes."""
    pvv, dvv, dvh = row["post_vv"], row["d_vv"], row["d_vh"]
    dmin = min(dvv, dvh)
    sig = f"post VV {pvv:.1f} dB, dVV {dvv:+.1f}, dVH {dvh:+.1f}"
    s2 = f"S2 MNDWI {row['s2_pre_mndwi']:+.2f} -> {row['s2_post_mndwi']:+.2f}"
    edge = (f"; flood edge {row['dist_to_flood_m']:.0f} m away (boundary effect possible)"
            if 0 < row["dist_to_flood_m"] <= EDGE_DISTANCE_M else "")
    cat = row["category"]
    lc = WORLDCOVER_NAMES.get(int(row["worldcover_class"]), f"class {int(row['worldcover_class'])}")
    if cat == "Correctly detected flooding":
        return f"clear open-water signal ({sig}); {s2}"
    if cat == "Correctly non-flooded":
        return f"no water signal ({sig}); {s2}"
    if cat == "Uncertain cases":
        return f"ambiguous optical reference ({s2}); model says {row['model_output']} ({sig})"
    if cat == "False positives":
        near = " near threshold" if pvv > t_water - NEAR_THRESHOLD_DB else ""
        if lc == "cropland":
            cause = f"wet irrigated cropland or fresh tillage: {sig}{near}"
        else:
            cause = f"smooth or wet {lc} surface darkened: {sig}{near}"
        return f"{cause}; {s2} shows no open water{edge}"
    # Missed flooding
    water_ok = pvv < t_water
    change_ok = dmin < t_diff
    if not water_ok and not change_ok:
        if max(dvv, dvh) > INCREASE_DB:
            cause = (f"backscatter INCREASED ({sig}): possible double-bounce from flooded vegetation or "
                     f"structures, which a decrease-only rule cannot detect")
        elif pvv > t_water + 3:
            cause = (f"no SAR water signal ({sig}): flooded vegetation, shallow water under crops, "
                     f"or water receded between S2 (4 May) and S1 (5 May)")
        else:
            cause = f"weak SAR signal near thresholds ({sig}): shallow or partial water / mixed pixel"
    elif water_ok and not change_ok:
        cause = (f"dark already before the event (pre VV {row['pre_vv']:.1f} dB) so the decrease is small "
                 f"({sig}): wet or flooded field before 23 Apr")
    elif change_ok and not water_ok:
        cause = (f"backscatter dropped but stays above the water threshold {t_water:.1f} dB ({sig}): "
                 f"flooded vegetation / emergent crops or mixed pixel")
    else:
        cause = f"raw values meet both rules ({sig}) but the pixel was removed by speckle filter or minimum patch size"
    return f"{cause}; {s2}{edge}"


# ---------------------------------------------------------------- main
def run() -> dict:
    mask, prof = read_band(config.FLOOD_MASK_TIF)
    transform = prof["transform"]
    pts = gpd.read_file(config.VALIDATION_POINTS)
    if pts.crs is None or pts.crs.to_epsg() != 32642:
        pts = pts.to_crs(config.CRS)
    pts = pts.sort_values("point_id").reset_index(drop=True)
    assert len(pts) == 36, f"expected 36 validation points, got {len(pts)}"

    rows, cols = rasterio.transform.rowcol(transform, pts.geometry.x.values, pts.geometry.y.values)
    rows, cols = np.asarray(rows), np.asarray(cols)
    inside = (rows >= 0) & (rows < mask.shape[0]) & (cols >= 0) & (cols < mask.shape[1])
    assert inside.all(), "some validation points fall outside the raster grid"

    flooded = mask[rows, cols] == 1
    pts["model_output"] = np.where(flooded, "flooded", "non_flooded")
    pts["category"] = [categorize(l, m) for l, m in zip(pts["suggested_label"], pts["model_output"])]

    # ---------------- validation_results.csv (exact schema)
    res = pts[["point_id", "suggested_label", "model_output", "category"]]
    config.VALIDATION_RESULTS.parent.mkdir(parents=True, exist_ok=True)
    res.to_csv(config.VALIDATION_RESULTS, index=False)

    counts = {c[0]: int((pts["category"] == c[0]).sum()) for c in CATEGORIES}
    assert sum(counts.values()) == 36, counts
    assert counts["Uncertain cases"] == int((pts["suggested_label"] == "uncertain").sum())

    # ---------------- details: SAR values (3x3 median), confidence, distance to flood
    t_diff, t_water = load_thresholds()
    det = pts[["point_id", "suggested_label", "model_output", "category", "stratum",
               "worldcover_class", "s2_pre_mndwi", "s2_post_mndwi", "near_road_m", "lon", "lat"]].copy()
    for name, path in (("pre_vv", config.PRE_VV), ("post_vv", config.POST_VV),
                       ("pre_vh", config.PRE_VH), ("post_vh", config.POST_VH)):
        arr, _ = read_band(path, masked_nodata=True)
        det[name] = window_median(arr, rows, cols, SAR_WINDOW).round(2)
    det["d_vv"] = (det["post_vv"] - det["pre_vv"]).round(2)
    det["d_vh"] = (det["post_vh"] - det["pre_vh"]).round(2)
    if config.FLOOD_CONFIDENCE_TIF.exists():
        conf, _ = read_band(config.FLOOD_CONFIDENCE_TIF)
        det["confidence_class"] = conf[rows, cols].astype(int)
    else:
        det["confidence_class"] = np.where(flooded, -1, 0)
    px = abs(transform.a)
    dist_px = ndimage.distance_transform_edt(mask != 1)
    det["dist_to_flood_m"] = (dist_px[rows, cols] * px).round(0)
    det["sampling"] = SAMPLING
    det["t_diff_db"] = t_diff
    det["t_water_db"] = t_water
    det["note"] = [explain(r, t_diff, t_water) for _, r in det.iterrows()]
    det.to_csv(config.VALIDATION_DETAILS, index=False)

    # ---------------- summary
    summ = []
    for cat, ref, mod, _metric, _key in CATEGORIES:
        sub = det[det["category"] == cat]
        rule = "flooded or non_flooded (not scored)" if mod == "any" else mod
        if cat == "False positives" and len(sub):
            crop_n = int((sub["worldcover_class"] == 40).sum())
            note = (f"{crop_n} of {len(sub)} on cropland; typical cause: wet irrigated fields / tillage darkening "
                    f"(median post VV {sub['post_vv'].median():.1f} dB, dVV {sub['d_vv'].median():+.1f})")
        elif cat == "Missed flooding" and len(sub):
            no_sig = int(((sub["post_vv"] > t_water + 3) & (sub[["d_vv", "d_vh"]].min(axis=1) > t_diff)).sum())
            rise = int((sub[["d_vv", "d_vh"]].max(axis=1) > INCREASE_DB).sum())
            note = (f"{no_sig} of {len(sub)} show no SAR water signal (flooded vegetation, shallow water or "
                    f"recession between S2 4 May and S1 5 May), {rise} of them with a backscatter increase "
                    f"(possible double-bounce); median post VV {sub['post_vv'].median():.1f} dB")
        elif cat == "Uncertain cases":
            note = (f"suggested_label == uncertain (ambiguous S2 MNDWI); model said flooded at "
                    f"{int((sub['model_output'] == 'flooded').sum())} of {len(sub)}; not scored")
        elif len(sub):
            note = f"median post VV {sub['post_vv'].median():.1f} dB, dVV {sub['d_vv'].median():+.1f}"
        else:
            note = "none in this sample"
        note += "; single-pixel sampling of the flood mask; sample counts only, not area-wide accuracy"
        summ.append({"category": cat, "reference_condition": ref, "model_output_rule": rule,
                     "count": len(sub), "example_ids": ";".join(sub["point_id"].head(EXAMPLE_IDS_MAX)),
                     "note": note})
    summ = pd.DataFrame(summ)
    summ.to_csv(config.VALIDATION_SUMMARY, index=False)

    update_summary_metrics({metric: counts[cat] for cat, _r, _m, metric, _k in CATEGORIES})

    print("[validation] " + " | ".join(f"{c}: {n}" for c, n in counts.items()) + f" | total {sum(counts.values())}")
    for _, r in det[det["category"].isin(["False positives", "Missed flooding"])].iterrows():
        print(f"[validation]   {r['point_id']} {r['category']}: {r['note']}")
    return {key: counts[cat] for cat, _r, _m, _metric, key in CATEGORIES}


if __name__ == "__main__":
    run()
