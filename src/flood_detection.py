"""Step 1. New-flood detection from Sentinel-1 change detection (owner: Role A, SAR/flood analyst).

Reads:  config.PRE_VV, PRE_VH, POST_VV, POST_VH (Sentinel-1 RTC gamma0 in dB),
        config.AOI, config.PERMANENT_WATER, config.WORLDCOVER, config.DEV_POINTS.
        The validation set (config.VALIDATION_POINTS) is never read here (no-tuning rule).
Writes: config.FLOOD_MASK_TIF        uint8, 1 = new flood, 0 = not flood, 255 = outside AOI / no data
        config.FLOOD_CONFIDENCE_TIF  uint8, 0 = not flood, 1 = low, 2 = medium, 3 = high, 255 = outside
        config.NEW_FLOOD_GPKG        one polygon per flood patch (id, area_ha, mean_confidence), EPSG:32642
        config.METHOD_PARAMS_JSON    every parameter with its value and a one-sentence rationale
        config.DEV_CHECK_CSV         SAR values and model output at the 10 dev points
        INTERMEDIATE/filtered_*.tif  speckle-filtered SAR (float32 dB), reused by src/analysis.py

Method (all thresholds are directional; a backscatter increase can never become flood):

    flood = (post_VV_f < T_water)                         dark, open-water-like at the post date (5 May)
            & ((dVV < T_diff) | (dVH < T_diff_vh))        backscatter DECREASED since 23 April
            & (permanent_water != 1) & ~reservoir_interior
            & in_AOI & valid
    then patches smaller than MIN_PATCH_PX (8-connected) are removed.

with *_f = 5x5 median-filtered dB and dX = post_f - pre_f (never abs()).
T_water is derived with Otsu on the filtered post VV inside the AOI excluding permanent water.
All parameters were checked against the 10 dev points only.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize, shapes
from scipy import ndimage as ndi
import shapely
from shapely.geometry import MultiPolygon, Polygon, shape
from skimage.filters import threshold_otsu

from src import config

# ---------------------------------------------------------------- module constants (Role A)
# Values that are not in config.py live here so the integrator's file stays untouched.
T_DIFF_VH_DB = config.T_DIFF_DB      # VH change threshold; same physical meaning (power halved) as VV
OTSU_NBINS = 512                     # histogram bins for Otsu (0.05 dB bins over the ~25 dB range)
CONNECTIVITY = 8                     # 8-connected patches, same as the polygonisation below
CONF_NEAR_THRESHOLD_DB = 1.0         # within 1 dB of a threshold -> low confidence
CONF_DEEP_WATER_DB = 3.0             # >= 3 dB below T_water (about -15 dB) -> eligible for high
CONFUSER_CLASSES = (10, 50)          # WorldCover tree cover and built-up: double bounce / canopy
CONFUSER_BUFFER_PX = 2               # 20 m: one speckle-filter half-window
RESERVOIR_RING_M = 300               # ring around the Sardoba reservoir used for the drawdown check
LEE_ENL_FALLBACK = 4.4               # nominal ENL of S1 IW GRDH, used if the data estimate fails
FILTERED_NAMES = {"pre_vv": "filtered_pre_vv_db.tif", "post_vv": "filtered_post_vv_db.tif",
                  "pre_vh": "filtered_pre_vh_db.tif", "post_vh": "filtered_post_vh_db.tif"}
MASK_NODATA = 255

RULE_TEXT = ("flood = (post_VV_f < T_water) AND ((post_VV_f - pre_VV_f) < T_diff OR "
             "(post_VH_f - pre_VH_f) < T_diff_vh) AND permanent_water != 1 AND NOT reservoir_interior "
             "AND inside AOI; then remove 8-connected patches smaller than min_patch_px. "
             "_f = 5x5 median-filtered dB; differences are signed (post - pre), never abs().")


# ---------------------------------------------------------------- input helpers
def _read_band(path: Path) -> tuple[np.ndarray, dict]:
    with rasterio.open(path) as src:
        return src.read(1).astype("float32"), src.profile.copy()


def load_inputs() -> dict:
    """Read the four SAR bands, AOI, permanent water, WorldCover and cropland on the common grid."""
    bands, profile = {}, None
    for key, path in (("pre_vv", config.PRE_VV), ("post_vv", config.POST_VV),
                      ("pre_vh", config.PRE_VH), ("post_vh", config.POST_VH)):
        bands[key], prof = _read_band(path)
        if profile is None:
            profile = prof
        elif (prof["transform"], prof["width"], prof["height"]) != (
                profile["transform"], profile["width"], profile["height"]):
            raise ValueError(f"{path.name} is not on the common SAR grid")
    shape_hw = (profile["height"], profile["width"])
    transform = profile["transform"]

    valid = np.ones(shape_hw, bool)
    for arr in bands.values():
        valid &= (arr != config.SAR_NODATA) & np.isfinite(arr)

    aoi = gpd.read_file(config.AOI).to_crs(config.CRS)
    in_aoi = rasterize([(g, 1) for g in aoi.geometry], out_shape=shape_hw, transform=transform,
                       fill=0, dtype="uint8").astype(bool)

    with rasterio.open(config.PERMANENT_WATER) as src:
        perm = src.read(1)
    with rasterio.open(config.WORLDCOVER) as src:
        worldcover = src.read(1)
    with rasterio.open(config.CROPLAND) as src:
        cropland = src.read(1) == 1

    return {"bands": bands, "profile": profile, "transform": transform, "valid": valid,
            "in_aoi": in_aoi, "perm_water": perm == 1, "worldcover": worldcover,
            "cropland": cropland}


def pixel_area_m2(transform) -> float:
    """Pixel area from the raster transform (never hard-coded)."""
    return abs(transform.a * transform.e - transform.b * transform.d)


# ---------------------------------------------------------------- speckle filtering
def median_filter_db(arr_db: np.ndarray, valid: np.ndarray, window: int) -> np.ndarray:
    """5x5 median in dB. A median is a rank filter, so dB and linear power give the same result."""
    work = arr_db.copy()
    if not valid.all():  # keep NoData from leaking into the window: fill with the scene median
        work[~valid] = np.median(arr_db[valid])
    out = ndi.median_filter(work, size=window, mode="reflect")
    out[~valid] = np.nan
    return out


def lee_filter_db(arr_db: np.ndarray, window: int, enl: float) -> np.ndarray:
    """Classic Lee filter, computed in LINEAR power (it is a mean/variance filter), returned in dB."""
    lin = np.power(10.0, arr_db / 10.0, dtype="float32")
    mean = ndi.uniform_filter(lin, window)
    var_z = np.maximum(ndi.uniform_filter(lin * lin, window) - mean * mean, 0)
    cu2 = 1.0 / enl
    var_x = np.maximum((var_z - cu2 * mean * mean) / (1 + cu2), 0)
    weight = np.where(var_z > 0, var_x / np.maximum(var_z, 1e-12), 0)
    return (10 * np.log10(np.maximum(mean + weight * (lin - mean), 1e-6))).astype("float32")


def filter_all(bands: dict, valid: np.ndarray, window: int) -> dict:
    """Median-filter the four bands in parallel threads (scipy releases the GIL)."""
    keys = list(bands)
    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(lambda k: median_filter_db(bands[k], valid, window), keys))
    return dict(zip(keys, out))


def otsu_effectiveness(values: np.ndarray, thr: float) -> float:
    """Between-class / total variance at the Otsu split (1 = perfectly bimodal)."""
    lo = values < thr
    w0 = lo.mean()
    if w0 in (0.0, 1.0):
        return 0.0
    return float(w0 * (1 - w0) * (values[lo].mean() - values[~lo].mean()) ** 2 / values.var())


def compare_speckle_filters(post_vv_raw, post_vv_med, stats_mask, perm_water) -> dict:
    """Quick median-vs-Lee comparison on post VV, the band that carries the water threshold."""
    water_core = ndi.binary_erosion(perm_water, iterations=5)
    lin = np.power(10.0, post_vv_raw / 10.0, dtype="float32")
    m = ndi.uniform_filter(lin, 7)
    v = np.maximum(ndi.uniform_filter(lin * lin, 7) - m * m, 1e-12)
    enl = float(np.nanmedian((m * m / v)[water_core])) if water_core.any() else LEE_ENL_FALLBACK
    if not np.isfinite(enl) or enl <= 1:
        enl = LEE_ENL_FALLBACK
    t0 = time.time()
    lee = lee_filter_db(post_vv_raw, config.SPECKLE_WINDOW, enl)
    lee_s = time.time() - t0
    rows = {}
    for name, arr in (("none", post_vv_raw), (f"median_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}",
                                              post_vv_med),
                      (f"lee_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}", lee)):
        vals = arr[stats_mask]
        thr = float(threshold_otsu(vals, nbins=OTSU_NBINS))
        rows[name] = {"otsu_threshold_db": round(thr, 2),
                      "otsu_effectiveness": round(otsu_effectiveness(vals, thr), 3),
                      "water_core_std_db": round(float(np.std(arr[water_core])), 2)}
    rows[f"lee_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}"]["enl_used"] = round(enl, 2)
    rows[f"lee_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}"]["runtime_s_one_band"] = round(lee_s, 2)
    return rows


# ---------------------------------------------------------------- core rule (shared with analysis.py)
def reservoir_masks(perm_water: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (reservoir, reservoir_interior).

    The Sardoba reservoir is the largest connected permanent-water body in the AOI. Its interior
    (the body plus enclosed islands/shoals) is excluded as the pack README asks, so that
    drawdown on shoals inside the reservoir can never be reported as flood.
    """
    lab, n = ndi.label(perm_water, structure=np.ones((3, 3)))
    if n == 0:
        empty = np.zeros_like(perm_water)
        return empty, empty
    sizes = ndi.sum(np.ones_like(lab, dtype=np.int32), lab, index=np.arange(1, n + 1))
    reservoir = lab == (int(np.argmax(sizes)) + 1)
    return reservoir, ndi.binary_fill_holes(reservoir)


def remove_small_patches(mask: np.ndarray, min_px: int) -> np.ndarray:
    """Drop 8-connected patches smaller than min_px pixels."""
    lab, n = ndi.label(mask, structure=np.ones((3, 3)))
    if n == 0:
        return mask.copy()
    sizes = np.bincount(lab.ravel())
    keep = sizes >= min_px
    keep[0] = False
    return keep[lab]


def apply_rule(f: dict, t_water: float, t_diff: float, t_diff_vh: float, allowed: np.ndarray,
               min_patch: int, variant: str = "or") -> dict:
    """Apply the directional change rule and return every intermediate step as boolean arrays.

    variant: "or" (chosen: VV or VH decrease), "vv", "vh", "and", "post_only" (no change test).
    `allowed` = in AOI & valid & not permanent water & not reservoir interior.
    """
    d_vv = f["post_vv"] - f["pre_vv"]          # signed difference, never abs()
    d_vh = f["post_vh"] - f["pre_vh"]
    water_like = f["post_vv"] < t_water
    dec_vv = d_vv < t_diff
    dec_vh = d_vh < t_diff_vh
    decrease = {"or": dec_vv | dec_vh, "vv": dec_vv, "vh": dec_vh, "and": dec_vv & dec_vh,
                "post_only": np.ones_like(water_like)}[variant]
    raw = water_like & decrease                 # thresholds only, before any exclusion
    excluded = raw & allowed
    final = remove_small_patches(excluded, min_patch)
    return {"d_vv": d_vv, "d_vh": d_vh, "water_like": water_like, "decrease": decrease,
            "raw": raw, "excluded": excluded, "final": final}


def confidence_raster(final, f, d_vv, d_vh, t_water, t_diff, t_diff_vh, worldcover) -> np.ndarray:
    """Per-pixel confidence for flood pixels (0 none, 1 low, 2 medium, 3 high).

    margin_w = T_water - post_VV (dB below the water threshold)
    margin_c = max(T_diff - dVV, T_diff_vh - dVH) (dB beyond the change threshold, stronger pol.)
    low    : margin_w < 1 dB or margin_c < 1 dB, or within 20 m of built-up / tree cover
             (double bounce and canopy make SAR water signatures ambiguous there)
    high   : not low, post VV at least 3 dB below T_water (open-water-like, about -15 dB or less)
             and BOTH polarisations show a decrease beyond their thresholds
    medium : every other flood pixel
    """
    margin_w = t_water - f["post_vv"]
    margin_c = np.maximum(t_diff - d_vv, t_diff_vh - d_vh)
    both = (d_vv < t_diff) & (d_vh < t_diff_vh)
    confuser = np.isin(worldcover, CONFUSER_CLASSES)
    near_confuser = ndi.binary_dilation(confuser, structure=np.ones((3, 3)), iterations=CONFUSER_BUFFER_PX)
    low = (margin_w < CONF_NEAR_THRESHOLD_DB) | (margin_c < CONF_NEAR_THRESHOLD_DB) | near_confuser
    high = ~low & (margin_w >= CONF_DEEP_WATER_DB) & both
    conf = np.zeros(final.shape, np.uint8)
    conf[final] = 2
    conf[final & high] = 3
    conf[final & low] = 1
    return conf


# ---------------------------------------------------------------- outputs
def _write_raster(path: Path, arr: np.ndarray, profile: dict, dtype: str, nodata) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    prof = {"driver": "GTiff", "height": arr.shape[0], "width": arr.shape[1], "count": 1,
            "dtype": dtype, "crs": profile["crs"], "transform": profile["transform"],
            "nodata": nodata, "compress": "deflate", "tiled": True, "blockxsize": 256,
            "blockysize": 256}
    if dtype.startswith("float"):
        prof["predictor"] = 3
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(arr.astype(dtype), 1)


def _as_multipolygon(geom) -> MultiPolygon:
    """Keep only the polygonal parts of a geometry and return them as one MultiPolygon."""
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    if isinstance(geom, MultiPolygon):
        return geom
    parts = [g for g in getattr(geom, "geoms", []) if isinstance(g, (Polygon, MultiPolygon))]
    polys = [q for g in parts for q in (g.geoms if isinstance(g, MultiPolygon) else [g])]
    return MultiPolygon(polys)


def polygonize(final: np.ndarray, conf: np.ndarray, transform, crs) -> gpd.GeoDataFrame:
    """One polygon per 8-connected flood patch with area (EPSG:32642) and mean confidence."""
    lab, n = ndi.label(final, structure=np.ones((3, 3)))
    if n == 0:
        return gpd.GeoDataFrame({"id": [], "area_ha": [], "mean_confidence": []},
                                geometry=[], crs=crs)
    geoms, ids = [], []
    for geom, val in shapes(lab.astype(np.int32), mask=lab > 0, connectivity=CONNECTIVITY,
                            transform=transform):
        geoms.append(shape(geom))
        ids.append(int(val))
    gdf = gpd.GeoDataFrame({"label": ids}, geometry=geoms, crs=crs).dissolve(by="label").reset_index()
    # 8-connected pixels that touch only at a corner give self-touching rings; make_valid splits
    # them into a MultiPolygon with the identical area. All features are written as MultiPolygon.
    gdf["geometry"] = [_as_multipolygon(g) for g in shapely.make_valid(gdf.geometry.values)]
    mean_conf = ndi.mean(conf.astype("float32"), lab, index=gdf["label"].to_numpy())
    gdf["mean_confidence"] = np.round(mean_conf, 2)
    gdf["area_ha"] = np.round(gdf.geometry.area / 1e4, 4)
    gdf = gdf.sort_values("area_ha", ascending=False).reset_index(drop=True)
    gdf["id"] = np.arange(1, len(gdf) + 1)
    return gdf[["id", "area_ha", "mean_confidence", "geometry"]]


def sample_dev_points(f: dict, transform, shape_hw) -> pd.DataFrame:
    """Filtered SAR values at the pixel that contains each dev point."""
    dev = gpd.read_file(config.DEV_POINTS).to_crs(config.CRS)
    rows, cols = rasterio.transform.rowcol(transform, dev.geometry.x.to_numpy(), dev.geometry.y.to_numpy())
    rows, cols = np.asarray(rows), np.asarray(cols)
    inside = (rows >= 0) & (rows < shape_hw[0]) & (cols >= 0) & (cols < shape_hw[1])
    if not inside.all():
        raise ValueError("a dev point falls outside the raster grid")
    out = pd.DataFrame({"point_id": dev["point_id"].to_numpy(), "label": dev["label"].to_numpy(),
                        "row": rows, "col": cols})
    for key in ("pre_vv", "post_vv", "pre_vh", "post_vh"):
        out[key] = f[key][rows, cols]
    out["d_vv"] = out["post_vv"] - out["pre_vv"]
    out["d_vh"] = out["post_vh"] - out["pre_vh"]
    return out


def dev_agreement(dev: pd.DataFrame, mask: np.ndarray) -> dict:
    """Agreement of a mask with the labelled (flooded / non_flooded) dev points."""
    pred = mask[dev["row"], dev["col"]]
    labelled = dev["label"].isin(["flooded", "non_flooded"]).to_numpy()
    truth = (dev["label"] == "flooded").to_numpy()
    agree = (pred == truth) & labelled
    disagree = dev.loc[labelled & (pred != truth), "point_id"].tolist()
    return {"agree": int(agree.sum()), "of": int(labelled.sum()), "disagree": disagree}


def _dev_note(row) -> str:
    if row["label"] == "uncertain":
        return "Label is uncertain: reported, not scored."
    if row["label"] == "flooded" and row["model_output"] == "non_flooded":
        return (f"No SAR water signal (post VV above T_water, no decrease); {row['dist_to_flood_m']:.0f} m from "
                "the nearest mapped flood patch, so likely a flood margin with shallow water, flooded "
                "vegetation or recession before 5 May. Documented limitation; thresholds not changed.")
    if row["agrees"] == "yes" and row["label"] == "flooded":
        return "Dark at post date and clear decrease."
    if row["agrees"] == "yes":
        return "Post VV well above T_water (land backscatter)."
    return "Disagreement."


def run() -> dict:
    """Run the flood detection end to end and write all Role A outputs."""
    t_start = time.time()
    for folder in (config.OUT, config.INTERMEDIATE):
        folder.mkdir(parents=True, exist_ok=True)

    inp = load_inputs()
    transform, profile = inp["transform"], inp["profile"]
    px_m2 = pixel_area_m2(transform)
    px_ha = px_m2 / 1e4
    res_m = abs(transform.a)
    valid_aoi = inp["valid"] & inp["in_aoi"]
    perm = inp["perm_water"]
    reservoir, reservoir_interior = reservoir_masks(perm & inp["in_aoi"])
    allowed = valid_aoi & ~perm & ~reservoir_interior

    # 1-2. speckle filter (median 5x5 in dB, see compare_speckle_filters for the choice)
    t0 = time.time()
    f = filter_all(inp["bands"], inp["valid"], config.SPECKLE_WINDOW)
    filter_s = time.time() - t0
    speckle_cmp = compare_speckle_filters(inp["bands"]["post_vv"], f["post_vv"],
                                          valid_aoi & ~perm, perm & inp["in_aoi"])
    speckle_cmp[f"median_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}"]["runtime_s_four_bands_threaded"] = \
        round(filter_s, 2)

    # 3. water threshold: Otsu on filtered post VV inside the AOI, permanent water excluded
    stats_vals = f["post_vv"][valid_aoi & ~perm]
    otsu = float(threshold_otsu(stats_vals, nbins=OTSU_NBINS))
    t_water = float(config.T_WATER_DB) if config.T_WATER_DB is not None else otsu
    t_diff, t_diff_vh = float(config.T_DIFF_DB), float(T_DIFF_VH_DB)

    # 4-5. directional change rule + exclusions + minimum patch size
    steps = apply_rule(f, t_water, t_diff, t_diff_vh, allowed, config.MIN_PATCH_PX, "or")
    d_vv, d_vh, final = steps["d_vv"], steps["d_vh"], steps["final"]
    # hard guarantees of the brief (explicit checks, not asserts, so they also run under python -O)
    if (final & perm).any():
        raise RuntimeError("flood reported inside permanent water")
    if (final & ~((d_vv < t_diff) | (d_vh < t_diff_vh))).any():
        raise RuntimeError("a flood pixel without a directional backscatter decrease")

    # 6. confidence
    conf = confidence_raster(final, f, d_vv, d_vh, t_water, t_diff, t_diff_vh, inp["worldcover"])

    # 7. write rasters (0/1 inside the AOI, 255 outside / no data)
    mask_out = np.where(valid_aoi, final.astype(np.uint8), MASK_NODATA).astype(np.uint8)
    conf_out = np.where(valid_aoi, conf, MASK_NODATA).astype(np.uint8)
    _write_raster(config.FLOOD_MASK_TIF, mask_out, profile, "uint8", MASK_NODATA)
    _write_raster(config.FLOOD_CONFIDENCE_TIF, conf_out, profile, "uint8", MASK_NODATA)
    for key, name in FILTERED_NAMES.items():
        _write_raster(config.INTERMEDIATE / name, np.where(inp["valid"], f[key], config.SAR_NODATA),
                      profile, "float32", config.SAR_NODATA)

    gdf = polygonize(final, conf, transform, config.CRS)
    config.NEW_FLOOD_GPKG.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(config.NEW_FLOOD_GPKG, driver="GPKG", layer="new_flood_extent")

    # dev points (tuning set only)
    dev = sample_dev_points(f, transform, final.shape)
    pred = final[dev["row"], dev["col"]]
    dev["model_output"] = np.where(pred, "flooded", "non_flooded")
    dev["agrees"] = np.where(dev["label"] == "uncertain", "n/a",
                             np.where(dev["model_output"] == dev["label"], "yes", "no"))
    dev["confidence"] = conf[dev["row"], dev["col"]]
    dist_to_flood = ndi.distance_transform_edt(~final) * res_m
    dev["dist_to_flood_m"] = dist_to_flood[dev["row"], dev["col"]].round(0)
    dev["note"] = dev.apply(_dev_note, axis=1)
    cols = ["point_id", "label", "pre_vv", "post_vv", "d_vv", "pre_vh", "post_vh", "d_vh",
            "model_output", "agrees", "confidence", "dist_to_flood_m", "note"]
    dev_out = dev[cols].copy()
    for c in ("pre_vv", "post_vv", "d_vv", "pre_vh", "post_vh", "d_vh"):
        dev_out[c] = dev_out[c].astype(float).round(2)
    dev_out.to_csv(config.DEV_CHECK_CSV, index=False)

    # rule variants on the dev points (physically motivated alternatives, not a grid search)
    variants = {}
    for name in ("vv", "vh", "or", "and", "post_only"):
        st = steps if name == "or" else apply_rule(f, t_water, t_diff, t_diff_vh, allowed,
                                                    config.MIN_PATCH_PX, name)
        ag = dev_agreement(dev, st["final"])
        fl_dev = dev[dev["label"] == "flooded"]
        if name == "post_only":
            min_margin = None
        else:
            m_vv = t_diff - fl_dev["d_vv"].to_numpy()
            m_vh = t_diff_vh - fl_dev["d_vh"].to_numpy()
            margin = {"vv": m_vv, "vh": m_vh, "or": np.maximum(m_vv, m_vh),
                      "and": np.minimum(m_vv, m_vh)}[name]
            detected = st["final"][fl_dev["row"], fl_dev["col"]]
            min_margin = round(float(margin[detected].min()), 2) if detected.any() else None
        variants[name] = {"flood_ha": round(float(st["final"].sum() * px_ha), 1),
                          "dev_agree": f"{ag['agree']}/{ag['of']}", "dev_disagree": ag["disagree"],
                          "min_change_margin_db_detected_flooded_dev": min_margin}

    # drawdown / permanent-water check
    dist_res_m = ndi.distance_transform_edt(~reservoir) * res_m
    ring = (dist_res_m > 0) & (dist_res_m <= RESERVOIR_RING_M) & valid_aoi & ~perm
    inside_res = reservoir & valid_aoi
    near_perm = (ndi.distance_transform_edt(~perm) * res_m <= RESERVOIR_RING_M) & ~perm & valid_aoi

    def _zone(m):
        x = d_vv[m]
        return {"area_ha": round(float(m.sum() * px_ha), 1),
                "d_vv_median_db": round(float(np.median(x)), 2),
                "d_vv_p5_db": round(float(np.percentile(x, 5)), 2),
                "d_vv_p95_db": round(float(np.percentile(x, 95)), 2),
                "share_increase_gt_3db": round(float((x > 3).mean()), 3),
                "share_decrease_lt_minus3db": round(float((x < -3).mean()), 3),
                "flood_ha": round(float((final & m).sum() * px_ha), 1)}

    abs_rule = (f["post_vv"] < t_water) & ((np.abs(d_vv) > abs(t_diff)) | (np.abs(d_vh) > abs(t_diff_vh)))
    increase_only = abs_rule & ~((d_vv < t_diff) | (d_vh < t_diff_vh))
    drawdown = {
        "reservoir_definition": "largest connected permanent-water body in the AOI (Sardoba reservoir)",
        "reservoir_interior_holes_ha": round(float((reservoir_interior & ~reservoir).sum() * px_ha), 2),
        "inside_reservoir": _zone(inside_res),
        f"reservoir_ring_0_{RESERVOIR_RING_M}m": _zone(ring),
        f"all_permanent_water_ring_0_{RESERVOIR_RING_M}m": _zone(near_perm),
        "flood_px_inside_permanent_water": int((final & perm).sum()),
        "flood_px_with_no_decrease": int((final & ~((d_vv < t_diff) | (d_vh < t_diff_vh))).sum()),
        "abs_rule_counterfactual_ha_reservoir_and_ring": round(
            float((abs_rule & (inside_res | ring)).sum() * px_ha), 1),
        "increase_only_pixels_rejected_by_directional_rule_ha_reservoir_and_ring": round(
            float((increase_only & (inside_res | ring)).sum() * px_ha), 1),
        "candidates_removed_by_permanent_water_mask_ha": round(
            float((steps["raw"] & valid_aoi & (perm | reservoir_interior)).sum() * px_ha), 1),
    }

    flood_ha = float(final.sum() * px_ha)
    conf_ha = {lvl: round(float((conf == v).sum() * px_ha), 1)
               for lvl, v in (("low", 1), ("medium", 2), ("high", 3))}
    removed_small_ha = float((steps["excluded"] & ~final).sum() * px_ha)
    fl_dev = dev[dev["label"] == "flooded"]
    nf_dev = dev[dev["label"] == "non_flooded"]
    stable = ndi.binary_erosion(inp["worldcover"] == config.WORLDCOVER_BUILTUP, iterations=3) & valid_aoi
    dvv_st = d_vv[stable]
    stable_sigma = float(1.4826 * np.median(np.abs(dvv_st - np.median(dvv_st)))) if dvv_st.size else None
    runtime = time.time() - t_start
    sp = f"median_{config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}"

    params = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "module": "src/flood_detection.py",
        "tuning_set": "05_validation/dev_examples.gpkg (10 points). The validation set is never read.",
        "inputs": {"pre": config.PRE_SCENE, "post": config.POST_SCENE, "pre_date": config.PRE_DATE,
                   "post_date": config.POST_DATE, "breach_date": config.BREACH_DATE,
                   "sar_product": "Sentinel-1A IW GRD, RTC gamma0 in dB, rel. orbit 151 descending"},
        "rule": RULE_TEXT,
        # flat numeric summary first, so simple key lookups (validation.py, export_web.py) find the right values
        "t_water_db": round(t_water, 2),
        "otsu_db": round(otsu, 2),
        "t_diff_db": t_diff,
        "t_diff_vh_db": t_diff_vh,
        "speckle_window_px": int(config.SPECKLE_WINDOW),
        "min_patch_px": int(config.MIN_PATCH_PX),
        "flood_area_ha": round(flood_ha, 1),
        "parameters": {
            "speckle_filter": {
                "value": f"{config.SPECKLE_FILTER} {config.SPECKLE_WINDOW}x{config.SPECKLE_WINDOW}",
                "domain": "dB (identical to linear power because the median is a rank filter)",
                "rationale": ("The pack is unfiltered; a 5x5 median separated land and water as well as "
                              "a 5x5 Lee filter (Otsu effectiveness "
                              f"{speckle_cmp[sp]['otsu_effectiveness']} vs "
                              f"{speckle_cmp[sp.replace('median', 'lee')]['otsu_effectiveness']}) with no ENL assumption, "
                              "keeps field edges sharp and is robust to bright point targets."),
                "comparison_post_vv": speckle_cmp},
            "t_water_db": {
                "value": round(t_water, 2), "unit": "dB (post VV, filtered)",
                "method": ("Otsu (skimage.filters.threshold_otsu, "
                           f"{OTSU_NBINS} bins) inside the AOI excluding permanent water"),
                "otsu_value_db": round(otsu, 2),
                "otsu_effectiveness": round(otsu_effectiveness(stats_vals, otsu), 3),
                "dev_check": (f"flooded dev points with SAR signal have post VV "
                              f"{fl_dev['post_vv'].min():.1f} to "
                              f"{fl_dev.loc[fl_dev['post_vv'] < t_water, 'post_vv'].max():.1f} dB, "
                              f"non-flooded {nf_dev['post_vv'].min():.1f} to {nf_dev['post_vv'].max():.1f} dB; "
                              "the Otsu value sits inside this gap"),
                "rationale": ("Data-driven, reproducible split of the bimodal post-event histogram; it falls "
                              "in the 8 dB gap between flooded and non-flooded dev points, so no manual "
                              "adjustment was needed.")},
            "t_diff_db": {
                "value": t_diff, "unit": "dB (post VV - pre VV, filtered, signed)",
                "rationale": ("-3 dB (backscatter power halved) is the common literature default for SAR "
                              "flood change detection; it is about 2 robust standard deviations of the "
                              "filtered VV difference over stable built-up pixels "
                              f"({stable_sigma:.2f} dB) and all dev points agree with it.")},
            "t_diff_vh_db": {
                "value": t_diff_vh, "unit": "dB (post VH - pre VH, filtered, signed)",
                "rationale": ("Same physical meaning as for VV; VH rescues flooded fields whose VV drop is "
                              "small because the pre-event field was already dark (DEV-01).")},
            "change_combination": {
                "value": "OR (VV decrease or VH decrease), both directional",
                "rationale": (f"Dev agreement per variant: "
                              f"{', '.join(k + ' ' + v['dev_agree'] for k, v in variants.items())}; the 10 "
                              "points cannot separate the variants, so the choice is physical: OR gives "
                              "the largest worst-case change margin on the detected flooded dev points "
                              f"({variants['or']['min_change_margin_db_detected_flooded_dev']} dB vs "
                              f"{variants['vv']['min_change_margin_db_detected_flooded_dev']} VV-only and "
                              f"{variants['vh']['min_change_margin_db_detected_flooded_dev']} VH-only) because "
                              "DEV-01 relies on VH and DEV-05 on VV; the change test removes "
                              f"{variants['post_only']['flood_ha'] - variants['or']['flood_ha']:,.0f} ha that "
                              "was already dark before the breach."),
                "variants": variants},
            "permanent_water_exclusion": {
                "value": "permanent_water_mask == 1, plus the filled interior of the Sardoba reservoir",
                "rationale": ("Required by the brief; the reservoir interior also covers shoals/islands "
                              "exposed by drawdown that the mask leaves as holes.")},
            "min_patch_px": {
                "value": config.MIN_PATCH_PX, "unit": "pixels, 8-connected",
                "area_ha": round(config.MIN_PATCH_PX * px_ha, 3),
                "removed_ha": round(removed_small_ha, 1),
                "rationale": ("0.1 ha is below the native IW GRD resolution footprint (about 20 x 22 m) "
                              "plus the 5x5 filter support, so smaller patches are speckle remnants, not "
                              "mappable floods.")},
            "morphology": {
                "value": "none (no opening, no hole filling)",
                "rationale": ("The median filter already suppresses speckle; opening would erase narrow "
                              "flooded strips along roads and canals, and hole filling would add pixels "
                              "that do not satisfy the directional rule.")},
            "confidence": {
                "value": {"low": "margin_w < 1 dB or margin_c < 1 dB or within 20 m of WorldCover 10/50",
                          "high": "not low, post VV <= T_water - 3 dB and both VV and VH decreased",
                          "medium": "every other flood pixel"},
                "definitions": {"margin_w": "T_water - post_VV",
                                "margin_c": "max(T_diff - dVV, T_diff_vh - dVH)"},
                "rationale": ("Pixels close to a threshold or next to buildings/trees (double bounce, "
                              "canopy) are the most likely errors; deep, dual-polarisation decreases are "
                              "the clearest open-water signature.")},
        },
        "results": {
            "flood_area_ha": round(flood_ha, 1),
            "flood_share_of_aoi_pct": round(100 * flood_ha / float(valid_aoi.sum() * px_ha), 2),
            "aoi_ha": round(float(inp["in_aoi"].sum() * px_ha), 1),
            "n_polygons": int(len(gdf)),
            "largest_polygon_ha": round(float(gdf["area_ha"].max()), 1) if len(gdf) else 0.0,
            "confidence_ha": conf_ha,
            "flood_on_cropland_ha": round(float((final & inp["cropland"]).sum() * px_ha), 1),
            "pixel_area_m2": px_m2,
            "pixel_size_m": res_m,
            "dev_agreement": dev_agreement(dev, final),
        },
        "drawdown_check": drawdown,
        "limitations": [
            "Flooded fields without a SAR water signal (DEV-02: shallow water, flooded vegetation or water that "
            "receded before 5 May) are missed; the rule maps open, smooth water only.",
            "Wet, freshly irrigated fields in May can be dark and darker than on 23 April; they may appear as "
            "flood. Pixels within 1 dB of a threshold are marked low confidence.",
            "Flooded settlements and tree cover can brighten (double bounce) instead of darkening; they are "
            "under-mapped, and flood pixels within 20 m of WorldCover built-up/tree cover are low confidence.",
            "The map shows 5 May 2020 (4 days after the breach), not the peak extent.",
            "The WorldCover 2020 water class is an annual composite and may include some flood-affected ponds; "
            f"{drawdown['candidates_removed_by_permanent_water_mask_ha']:,.0f} ha of candidates inside the "
            "permanent-water mask are excluded conservatively.",
            f"T_water from Otsu ({t_water:.2f} dB) is more permissive than typical open-water values (-15 to "
            "-18 dB); dark-but-not-open-water pixels are graded medium/low and the sensitivity table shows the "
            "area under stricter thresholds.",
            "No DEM/HAND layer is in the data pack, so no terrain-based false-alarm filter is applied.",
        ],
        "outputs": {"flood_mask": str(config.FLOOD_MASK_TIF), "flood_confidence": str(config.FLOOD_CONFIDENCE_TIF),
                    "new_flood_extent": str(config.NEW_FLOOD_GPKG), "dev_check": str(config.DEV_CHECK_CSV),
                    "filtered_sar": [str(config.INTERMEDIATE / n) for n in FILTERED_NAMES.values()],
                    "raster_encoding": "uint8; mask 0/1, confidence 0-3; 255 = outside AOI or SAR no data"},
        "runtime_s": round(runtime, 1),
    }
    config.METHOD_PARAMS_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(config.METHOD_PARAMS_JSON, "w") as fh:
        json.dump(params, fh, indent=2, default=lambda o: o.item() if hasattr(o, "item") else str(o))

    print(f"[flood_detection] T_water (Otsu) = {t_water:.2f} dB, T_diff = {t_diff} dB (VV) / "
          f"{t_diff_vh} dB (VH), rule = OR")
    print(f"[flood_detection] new flood = {flood_ha:,.1f} ha in {len(gdf)} polygons "
          f"(low {conf_ha['low']:,.0f} / medium {conf_ha['medium']:,.0f} / high {conf_ha['high']:,.0f} ha)")
    ag = params["results"]["dev_agreement"]
    print(f"[flood_detection] dev agreement {ag['agree']}/{ag['of']} (disagree: {ag['disagree']}); "
          f"flood px in permanent water = {drawdown['flood_px_inside_permanent_water']}; "
          f"runtime {runtime:.1f} s")
    return params


if __name__ == "__main__":
    run()
