"""Write a complete MOCK data set for the 3D web viewer into docs/data/ (owner: Role D).

Why this exists
---------------
The viewer (docs/) is built in parallel with the analysis pipeline. This script lets the
viewer be developed and demoed before `src/export_web.py` produces the real files. Every
file follows the "Web data contract" in CLAUDE.md, and `metrics.json` carries
`"is_mock": true`, which makes the viewer show a "MOCK DATA" badge.

What is real and what is fake
-----------------------------
* Real inputs (visual context only): the AOI polygon, the Sentinel-1 VV rasters used for
  the pre / post / difference overlays, the permanent-water and cropland masks, and the
  OSM road geometries.
* Fake: the flood mask (a crude, untuned rule on a 30 m decimated grid, NOT the team's
  method), every number in metrics.json, the priority points, the validation points
  (random positions and random categories; the real validation set is never read) and
  the sensitivity table.

Nothing here is a result. `src/export_web.py` overwrites these files with real ones.
Run `python tools/make_mock_web_data.py --clean` to delete the mock files (only works
while docs/data/metrics.json still says `"is_mock": true`).

Usage:
    .venv/bin/python tools/make_mock_web_data.py            # write mock files
    .venv/bin/python tools/make_mock_web_data.py --clean    # remove them again
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from rasterio import features
from rasterio.enums import Resampling
from rasterio.warp import calculate_default_transform, reproject, transform_bounds
from scipy import ndimage
from shapely.geometry import Point, shape

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "data" / "uzspace_ch1_sardoba_flood_pack"
WEB = ROOT / "docs"
OUT = WEB / "data"
FIG = WEB / "figures"

UTM = "EPSG:32642"
WGS = "EPSG:4326"
MERC = "EPSG:3857"
DECIMATE = 3            # read rasters at 30 m: plenty for a mock, keeps PNGs small
MAX_OVERLAY_PX = 1024   # long side of mock PNG overlays (contract allows up to 2048)
RNG = np.random.default_rng(20200501)

MOCK_FILES = [
    "aoi.geojson", "new_flood.geojson", "exposed_roads.geojson", "roads.geojson",
    "priority.geojson", "validation.geojson", "overlays.json", "metrics.json",
    "sar_pre_vv.png", "sar_post_vv.png", "sar_diff_vv.png", "flood_confidence.png",
    "permanent_water.png", "exposed_cropland.png",
]
STEP_FIGURES = [
    ("steps_1_pre.png", "Pre-event radar (23 Apr 2020)"),
    ("steps_2_post.png", "Post-event radar (05 May 2020)"),
    ("steps_3_diff.png", "Directional change (post - pre)"),
    ("steps_4_threshold.png", "Thresholds applied"),
    ("steps_5_permanent_water.png", "Permanent water removed"),
    ("steps_6_final.png", "Final new-flood extent"),
]


# ----------------------------------------------------------------------------- helpers
def read_decimated(path: Path, resampling=Resampling.average):
    """Read band 1 at 1/DECIMATE resolution; return (array, transform, crs)."""
    with rasterio.open(path) as src:
        h, w = src.height // DECIMATE, src.width // DECIMATE
        arr = src.read(1, out_shape=(h, w), resampling=resampling).astype("float32")
        transform = src.transform * src.transform.scale(src.width / w, src.height / h)
        if src.nodata is not None:
            arr[arr == src.nodata] = np.nan
        return arr, transform, src.crs


def to_mercator(arr, transform, crs, dst_transform, dst_shape, resampling):
    """Warp an array onto the shared EPSG:3857 overlay grid."""
    out = np.full(dst_shape, np.nan, dtype="float32")
    reproject(arr, out, src_transform=transform, src_crs=crs, dst_transform=dst_transform,
              dst_crs=MERC, resampling=resampling, src_nodata=np.nan, dst_nodata=np.nan)
    return out


def save_rgba(path: Path, rgba: np.ndarray) -> None:
    import matplotlib.image as mpimg
    mpimg.imsave(path, np.clip(rgba, 0, 1))


def hex_rgb(h: str):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)], dtype="float32")


def write_geojson(gdf: gpd.GeoDataFrame, name: str, precision: int = 5) -> None:
    gdf = gdf.to_crs(WGS).copy()
    for col in gdf.columns:
        if col != "geometry" and str(gdf[col].dtype).startswith("datetime"):
            gdf[col] = gdf[col].dt.strftime("%Y-%m-%d")
    fc = json.loads(gdf.to_json(drop_id=True))
    fc.pop("crs", None)

    def rnd(c):
        if isinstance(c, (list, tuple)):
            return [rnd(x) for x in c]
        return round(c, precision)

    for f in fc["features"]:
        f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
    (OUT / name).write_text(json.dumps(fc, separators=(",", ":")))


# ----------------------------------------------------------------------------- main
def clean() -> None:
    metrics = OUT / "metrics.json"
    if not metrics.exists() or not json.loads(metrics.read_text()).get("is_mock"):
        sys.exit("docs/data/metrics.json is missing or not mock: refusing to delete anything.")
    for name in MOCK_FILES:
        (OUT / name).unlink(missing_ok=True)
    print(f"Removed {len(MOCK_FILES)} mock files from {OUT}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    existing = OUT / "metrics.json"
    if existing.exists() and not json.loads(existing.read_text()).get("is_mock", False):
        sys.exit("docs/data/metrics.json holds REAL data (is_mock false): not overwriting.")

    # --- AOI
    aoi = gpd.read_file(PACK / "01_aoi" / "pilot_boundary.geojson").to_crs(WGS)
    write_geojson(aoi, "aoi.geojson", precision=6)
    aoi_utm = aoi.to_crs(UTM)

    # --- rasters at 30 m (real inputs, used for visual context only)
    pre, tr, crs = read_decimated(PACK / "02_sar" / "s1a_pre_20200423_vv_db.tif")
    post, _, _ = read_decimated(PACK / "02_sar" / "s1a_post_20200505_vv_db.tif")
    pre_vh, _, _ = read_decimated(PACK / "02_sar" / "s1a_pre_20200423_vh_db.tif")
    post_vh, _, _ = read_decimated(PACK / "02_sar" / "s1a_post_20200505_vh_db.tif")
    perm, _, _ = read_decimated(PACK / "03_water" / "permanent_water_mask.tif", Resampling.mode)
    crop, _, _ = read_decimated(PACK / "04_exposure" / "cropland_mask_2020.tif", Resampling.mode)
    pre_f, post_f = ndimage.median_filter(pre, 3), ndimage.median_filter(post, 3)
    diff = post_f - pre_f
    dvh = ndimage.median_filter(post_vh, 3) - ndimage.median_filter(pre_vh, 3)
    px_ha = abs(tr.a * tr.e) / 10_000

    # MOCK flood rule (crude, untuned; stands in for the real flood_confidence.tif)
    not_perm = perm != 1
    conf = np.zeros(pre.shape, dtype="uint8")
    conf[(diff < -3.0) & (post_f < -14.5) & not_perm] = 1
    conf[(diff < -4.5) & (post_f < -15.5) & not_perm] = 2
    conf[(diff < -6.0) & (post_f < -16.5) & not_perm] = 3
    flood = conf >= 2
    flood = ndimage.binary_opening(flood, iterations=1)
    lab, n = ndimage.label(flood)
    sizes = ndimage.sum(flood, lab, range(1, n + 1))
    flood = np.isin(lab, np.where(sizes * px_ha >= 3.0)[0] + 1)
    conf[~flood & (conf >= 2)] = 1

    # --- flood polygons (EPSG:32642 for area, then 4326)
    polys = [shape(g) for g, v in features.shapes(flood.astype("uint8"), mask=flood, transform=tr) if v == 1]
    fl = gpd.GeoDataFrame(geometry=polys, crs=crs).to_crs(UTM)
    fl["geometry"] = fl.geometry.simplify(15)
    fl["area_ha"] = (fl.geometry.area / 10_000).round(2)
    fl = fl[fl.area_ha >= 3].sort_values("area_ha", ascending=False).reset_index(drop=True)
    fl.insert(0, "id", np.arange(1, len(fl) + 1))
    write_geojson(fl[["id", "area_ha", "geometry"]], "new_flood.geojson")
    flood_union = fl.union_all()

    # --- roads (real OSM geometry) and mock exposure
    roads = gpd.read_file(PACK / "04_exposure" / "osm_roads.gpkg").to_crs(UTM)
    drv = roads[roads.is_drivable.astype(bool)].copy()
    ctx = drv[["highway", "name", "geometry"]].copy()
    ctx["geometry"] = ctx.geometry.simplify(10)
    write_geojson(ctx, "roads.geojson")

    ex = roads.copy()
    ex["geometry"] = ex.geometry.intersection(flood_union)
    ex = ex[~ex.geometry.is_empty].copy()
    ex["exposed_km"] = (ex.geometry.length / 1000).round(3)
    ex = ex[ex.exposed_km > 0.005]
    ex["is_drivable"] = ex.is_drivable.astype(bool)
    write_geojson(ex[["highway", "is_drivable", "name", "exposed_km", "geometry"]], "exposed_roads.geojson")
    by_class = (ex.groupby(["highway", "is_drivable"], as_index=False)["exposed_km"].sum()
                .sort_values("exposed_km", ascending=False))

    # --- shared EPSG:3857 overlay grid
    left, bottom, right, top = rasterio.transform.array_bounds(*pre.shape, tr)
    dst_tr, dw, dh = calculate_default_transform(crs, MERC, pre.shape[1], pre.shape[0],
                                                 left, bottom, right, top)
    scale = max(dw, dh) / MAX_OVERLAY_PX
    if scale > 1:
        dw, dh = int(round(dw / scale)), int(round(dh / scale))
        dst_tr, dw, dh = calculate_default_transform(crs, MERC, pre.shape[1], pre.shape[0],
                                                     left, bottom, right, top,
                                                     dst_width=dw, dst_height=dh)
    shp = (dh, dw)
    mb = rasterio.transform.array_bounds(dh, dw, dst_tr)
    w, s, e, n_ = transform_bounds(MERC, WGS, mb[0], mb[1], mb[2], mb[3])
    coords = [[round(w, 6), round(n_, 6)], [round(e, 6), round(n_, 6)],
              [round(e, 6), round(s, 6)], [round(w, 6), round(s, 6)]]

    bil, near = Resampling.bilinear, Resampling.nearest
    m_pre = to_mercator(pre_f, tr, crs, dst_tr, shp, bil)
    m_post = to_mercator(post_f, tr, crs, dst_tr, shp, bil)
    m_diff = to_mercator(diff, tr, crs, dst_tr, shp, bil)
    m_conf = to_mercator(conf.astype("float32"), tr, crs, dst_tr, shp, near)
    m_perm = to_mercator(perm, tr, crs, dst_tr, shp, near)
    m_crop = to_mercator(((crop == 1) & flood).astype("float32"), tr, crs, dst_tr, shp, near)
    valid = ~np.isnan(m_pre)

    def gray(db):
        g = np.clip((db + 25) / 25, 0, 1) ** 0.9
        rgba = np.zeros(shp + (4,), "float32")
        rgba[..., 0] = rgba[..., 1] = rgba[..., 2] = np.nan_to_num(g)
        rgba[..., 3] = valid
        return rgba

    save_rgba(OUT / "sar_pre_vv.png", gray(m_pre))
    save_rgba(OUT / "sar_post_vv.png", gray(m_post))

    # directional change: decreases (candidate new water) -> strong blue; increases -> faint
    # orange, because the flood rule ignores them. |change| < 1 dB stays transparent.
    d = np.nan_to_num(m_diff)
    rgba = np.zeros(shp + (4,), "float32")
    neg, pos = d < 0, d > 0
    rgba[neg, :3] = hex_rgb("#3b82f6")
    rgba[pos, :3] = hex_rgb("#f97316")
    rgba[..., 3] = np.where(neg, np.clip((-d - 1) / 7, 0, 0.92), np.clip((d - 1) / 9, 0, 0.45)) * valid
    save_rgba(OUT / "sar_diff_vv.png", rgba)

    rgba = np.zeros(shp + (4,), "float32")
    for v, col, a in [(1, "#7dd3fc", 0.45), (2, "#22d3ee", 0.75), (3, "#06b6d4", 0.95)]:
        sel = np.nan_to_num(m_conf) == v
        rgba[sel, :3], rgba[sel, 3] = hex_rgb(col), a
    save_rgba(OUT / "flood_confidence.png", rgba)

    rgba = np.zeros(shp + (4,), "float32")
    sel = np.nan_to_num(m_perm) == 1
    rgba[sel, :3], rgba[sel, 3] = hex_rgb("#1e3a8a"), 0.9
    save_rgba(OUT / "permanent_water.png", rgba)

    rgba = np.zeros(shp + (4,), "float32")
    sel = np.nan_to_num(m_crop) == 1
    rgba[sel, :3], rgba[sel, 3] = hex_rgb("#f59e0b"), 0.85
    save_rgba(OUT / "exposed_cropland.png", rgba)

    overlays = {
        "coordinates": coords,
        "layers": [
            {"id": "sar_pre_vv", "file": "sar_pre_vv.png", "label": "Sentinel-1 VV, pre-event", "date": "2020-04-23"},
            {"id": "sar_post_vv", "file": "sar_post_vv.png", "label": "Sentinel-1 VV, post-event", "date": "2020-05-05"},
            {"id": "sar_diff_vv", "file": "sar_diff_vv.png", "label": "VV change (post - pre)", "date": "2020-05-05"},
            {"id": "flood_confidence", "file": "flood_confidence.png", "label": "Flood confidence", "date": "2020-05-05"},
            {"id": "permanent_water", "file": "permanent_water.png", "label": "Permanent water (JRC GSW)", "date": "2020"},
            {"id": "exposed_cropland", "file": "exposed_cropland.png", "label": "Potentially exposed cropland", "date": "2020-05-05"},
        ],
    }
    (OUT / "overlays.json").write_text(json.dumps(overlays, indent=1))

    # --- priority points (fake reasons, real-looking positions on flood / roads)
    cands = []
    drv_ex = ex[ex.is_drivable].sort_values("exposed_km", ascending=False)
    for _, r in drv_ex.head(7).iterrows():
        cands.append(("road", r.geometry.interpolate(0.5, normalized=True),
                      f"MOCK: {r.highway} road segment inside the flood footprint ({r.exposed_km:.2f} km exposed)"))
    for _, r in fl.head(5).iterrows():
        cands.append(("cropland", r.geometry.representative_point(),
                      f"MOCK: large contiguous flooded cropland block ({r.area_ha:.0f} ha)"))
    cands = cands[:12]
    while len(cands) < 12:
        cands.append(("settlement", fl.geometry.iloc[len(cands)].representative_point(), "MOCK: settlement edge near flood"))
    pts = gpd.GeoDataFrame({"asset_type": [c[0] for c in cands], "priority_reason": [c[2] for c in cands]},
                           geometry=[c[1] for c in cands], crs=UTM)
    pts["score"] = np.round(np.sort(RNG.uniform(0.35, 0.97, len(pts)))[::-1], 3)
    pts["priority_rank"] = np.arange(1, len(pts) + 1)
    pts["location_id"] = [f"FL-{i:03d}" for i in pts.priority_rank]
    pts["confidence"] = np.where(pts.score > 0.75, "high", np.where(pts.score > 0.55, "medium", "low"))
    pts["notes"] = "MOCK DATA. S1A post 2020-05-05"
    rc = [~tr * (p.x, p.y) for p in pts.to_crs(crs).geometry]
    ri = [(int(r), int(c)) for c, r in rc]

    def samp(a):
        return [round(float(a[min(max(r, 0), a.shape[0] - 1), min(max(c, 0), a.shape[1] - 1)]), 2) for r, c in ri]

    pts["pre_vv"], pts["post_vv"], pts["d_vv"], pts["d_vh"] = samp(pre_f), samp(post_f), samp(diff), samp(dvh)
    ll = pts.to_crs(WGS)
    pts["lat"], pts["lon"] = ll.geometry.y.round(6), ll.geometry.x.round(6)
    cols = ["location_id", "lat", "lon", "asset_type", "priority_rank", "priority_reason", "confidence",
            "notes", "score", "pre_vv", "post_vv", "d_vv", "d_vh", "geometry"]
    write_geojson(pts[cols], "priority.geojson", precision=6)

    # --- validation points: random positions, random categories (real set NOT read)
    minx, miny, maxx, maxy = aoi_utm.total_bounds
    poly = aoi_utm.geometry.iloc[0].buffer(-1500)
    vpts = []
    while len(vpts) < 36:
        p = Point(RNG.uniform(minx, maxx), RNG.uniform(miny, maxy))
        if poly.contains(p):
            vpts.append(p)
    plan = ([("flooded", "flooded", "Correctly detected flooding")] * 10
            + [("non_flooded", "flooded", "False positives")] * 3
            + [("flooded", "non_flooded", "Missed flooding")] * 4
            + [("non_flooded", "non_flooded", "Correctly non-flooded")] * 11
            + [("uncertain", "flooded", "Uncertain cases")] * 4
            + [("uncertain", "non_flooded", "Uncertain cases")] * 4)
    strata = {"flooded": "flooded_cropland", "non_flooded": "dry_cropland", "uncertain": "wet_irrigated"}
    val = gpd.GeoDataFrame({
        "point_id": [f"VAL-{i:02d}" for i in range(1, 37)],
        "suggested_label": [p[0] for p in plan],
        "model_output": [p[1] for p in plan],
        "category": [p[2] for p in plan],
        "stratum": [strata[p[0]] for p in plan],
    }, geometry=vpts, crs=UTM)
    write_geojson(val, "validation.geojson", precision=6)

    # --- sensitivity (computed with the crude mock rule, so curves look plausible)
    sens = []
    for t_water in (-14.0, -15.5, -17.0):
        for t_diff in (-1.5, -2.0, -2.5, -3.0, -3.5, -4.0, -4.5, -5.0, -6.0):
            m = (diff < t_diff) & (post_f < t_water) & not_perm
            sens.append({"t_diff_db": t_diff, "t_water_db": t_water, "flood_ha": round(float(m.sum() * px_ha), 1)})

    flood_ha = float(fl.area_ha.sum())
    crop_ha = float(((crop == 1) & flood).sum() * px_ha)
    metrics = {
        "is_mock": True,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": {
            "name": "Sardoba Dam Breach", "breach_date": "2020-05-01",
            "pre_date": "2020-04-23", "post_date": "2020-05-05",
            "pre_scene": "S1A_IW_GRDH_1SDV_20200423T012955_20200423T013020_032248_03BAF3_rtc",
            "post_scene": "S1A_IW_GRDH_1SDV_20200505T012956_20200505T013021_032423_03C11E_rtc",
        },
        "metrics": {
            "flood_ha": round(flood_ha, 1), "cropland_ha": round(crop_ha, 1),
            "drivable_km": round(float(ex[ex.is_drivable].exposed_km.sum()), 2),
            "all_roads_km": round(float(ex.exposed_km.sum()), 2),
        },
        "indicative": {"roads": True, "cropland": False},
        "roads_by_class": [{"highway": r.highway, "is_drivable": bool(r.is_drivable), "exposed_km": round(float(r.exposed_km), 2)}
                           for r in by_class.itertuples()],
        "validation": {"counts": {"correct_flood": 10, "false_positive": 3, "missed_flood": 4,
                                  "correct_non_flood": 11, "uncertain": 8}, "total": 36},
        "method": {
            "rule": "(ΔVV < T_diff OR ΔVH < T_diff_VH) AND post VV < T_water AND permanent_water ≠ 1",
            "parameters": [
                {"name": "speckle_filter", "label": "Speckle filter", "value": "median 5×5", "unit": "px",
                 "rationale": "MOCK: suppresses speckle while keeping field edges"},
                {"name": "t_diff_db", "label": "Change threshold T_diff (VV)", "value": -3.0, "unit": "dB",
                 "rationale": "MOCK: separates flooded from dry dev points"},
                {"name": "t_diff_vh_db", "label": "Change threshold T_diff (VH)", "value": -4.0, "unit": "dB",
                 "rationale": "MOCK: catches DEV-01 where VV change is weak"},
                {"name": "t_water_db", "label": "Water threshold T_water", "value": -15.5, "unit": "dB",
                 "rationale": "MOCK: Otsu split of post VV"},
                {"name": "min_patch_px", "label": "Minimum patch", "value": 10, "unit": "px",
                 "rationale": "MOCK: removes isolated speckle pixels (0.1 ha)"},
            ],
        },
        "sensitivity": sens,
        "method_steps": [
            {"title": "1 · Pre-event radar", "image": "figures/steps_1_pre.png",
             "text": "MOCK: Sentinel-1 VV backscatter on 23 Apr 2020, eight days before the breach."},
            {"title": "2 · Post-event radar", "image": "figures/steps_2_post.png",
             "text": "MOCK: 05 May 2020. Open water reflects the radar pulse away and appears dark."},
            {"title": "3 · Directional change", "image": "figures/steps_3_diff.png",
             "text": "MOCK: post − pre. Only decreases count as candidate new water; increases are ignored."},
            {"title": "4 · Thresholds", "image": "figures/steps_4_threshold.png",
             "text": "MOCK: change below T_diff AND post VV below T_water, tuned on the 10 dev points only."},
            {"title": "5 · Remove permanent water", "image": "figures/steps_5_permanent_water.png",
             "text": "MOCK: JRC permanent water is masked so reservoir drawdown never counts as new flood."},
            {"title": "6 · Final extent", "image": "figures/steps_6_final.png",
             "text": "MOCK: small patches removed; the result is the likely newly flooded area on 05 May."},
        ],
        "limitations": [
            "MOCK: Wet irrigated fields in May can look like water (false positives).",
            "MOCK: Flooded vegetation and buildings can brighten (double-bounce) and be missed.",
            "MOCK: Optical reference (04 May) and SAR (05 May) are one day apart.",
            "MOCK: The map shows 05 May, not the flood peak.",
            "MOCK: OSM roads postdate 2020, so road totals are indicative.",
        ],
        "data_context": {
            "aoi_ha": 87612.5, "permanent_water_ha": 2269.9, "cropland_ha": 64186.8,
            "roads_total_km": 832.94, "roads_drivable_km": 563.58,
            "sar_pre": "S1A 2020-04-23 (8 days before breach)",
            "sar_post": "S1A 2020-05-05 (4 days after breach)",
            "crs_analysis": "EPSG:32642 (UTM 42N)",
        },
    }
    (OUT / "metrics.json").write_text(json.dumps(metrics, indent=1, ensure_ascii=False))

    make_placeholder_figures(pre_f, post_f, diff, conf, perm, flood)
    total = sum((OUT / f).stat().st_size for f in MOCK_FILES)
    print(f"Wrote {len(MOCK_FILES)} MOCK files to {OUT} ({total / 1e6:.2f} MB); "
          f"{len(fl)} flood polygons, {len(ex)} exposed road pieces, flood {flood_ha:.0f} ha")


def make_placeholder_figures(pre, post, diff, conf, perm, flood) -> None:
    """Placeholder step images, written only when docs/figures/ lacks them (Role A owns the real ones)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    FIG.mkdir(parents=True, exist_ok=True)
    panels = {
        "steps_1_pre.png": (pre, "gray", (-25, 0)),
        "steps_2_post.png": (post, "gray", (-25, 0)),
        "steps_3_diff.png": (diff, "RdBu_r", (-8, 8)),
        "steps_4_threshold.png": (((diff < -3) & (post < -14.5)).astype(float), "Blues", (0, 1)),
        "steps_5_permanent_water.png": (np.where(perm == 1, 2, (conf >= 1).astype(float)), "cividis", (0, 2)),
        "steps_6_final.png": (flood.astype(float), "Blues", (0, 1)),
    }
    written = 0
    for name, title in STEP_FIGURES:
        path = FIG / name
        if path.exists():
            continue
        arr, cmap, (vmin, vmax) = panels[name]
        fig, ax = plt.subplots(figsize=(6.4, 4.2), dpi=100, facecolor="#0b1220")
        ax.imshow(arr, cmap=cmap, vmin=vmin, vmax=vmax, interpolation="nearest")
        ax.set_axis_off()
        ax.set_title(f"PLACEHOLDER · {title}", color="#e2e8f0", fontsize=11)
        ax.text(0.5, 0.5, "PLACEHOLDER", transform=ax.transAxes, ha="center", va="center",
                fontsize=34, color="white", alpha=0.18, rotation=20, weight="bold")
        fig.tight_layout()
        fig.savefig(path, facecolor=fig.get_facecolor())
        plt.close(fig)
        written += 1
    print(f"Placeholder figures written: {written} (existing files are never overwritten)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--clean", action="store_true", help="delete the mock files from docs/data/")
    args = ap.parse_args()
    clean() if args.clean else main()
