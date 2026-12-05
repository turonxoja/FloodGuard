"""Step 2. Cropland and road exposure (owner: Role B, exposure & validation).

Reads:  config.FLOOD_MASK_TIF, config.NEW_FLOOD_GPKG, config.CROPLAND, config.ROADS,
        config.AOI, the four SAR rasters (NoData share only), config.PERMANENT_WATER
Writes: config.EXPOSED_CROPLAND_TIF   uint8 0/1 on the SAR grid, EPSG:32642
        config.EXPOSED_ROADS_GPKG     road pieces CLIPPED to the flood polygons, EPSG:32642
        config.ROADS_BY_CLASS         highway,is_drivable,exposed_km
        config.SUMMARY_METRICS        first 4 template rows (the 5 diag_* rows: validation.run)
        config.DATA_CONTEXT           key,value: dates, scenes, coverage gaps, indicative flags

Method and why:
  * Flooded area and exposed cropland are counted on the raster grid (pixel count x pixel area,
    pixel area read from the GeoTIFF transform), because the flood mask is the primary product
    and the cropland layer shares its 10 m grid exactly. No resampling, no vector rounding.
  * Roads are measured on vector geometry: the flood polygons are dissolved (so edges shared by
    neighbouring polygons cannot double count) and every OSM line is CLIPPED to them. The
    exposed length is the length of the clipped geometry in EPSG:32642, never the full segment.
  * A raster cross-check (road lines densified every ROAD_SAMPLE_STEP_M metres and sampled on
    the flood mask) must agree with the vector clip within ROAD_CROSSCHECK_TOL; otherwise a
    warning is printed and recorded in data_context.csv.
  * Road totals are INDICATIVE: the OSM extract postdates May 2020. Cropland is WorldCover 2020,
    the event year, so it is not flagged as indicative.
  * Everything inside the footprint is "potentially exposed" only: not damage, not closure.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
import shapely
from rasterio.features import geometry_mask

from src import config

# ---------------------------------------------------------------- module constants
ROAD_SAMPLE_STEP_M = 2.0        # densification step for the raster cross-check (5x finer than a pixel)
ROAD_CROSSCHECK_TOL = 0.10      # accept |vector - raster| / vector up to 10 %
ROAD_NOTE = "INDICATIVE: OSM geometry postdates May 2020"
DIAG_METRICS = (
    "diag_correctly_detected_flooding", "diag_false_positives", "diag_missed_flooding",
    "diag_correctly_non_flooded", "diag_uncertain_cases",
)


# ---------------------------------------------------------------- shared helpers (also used by other modules)
def read_band(path, masked_nodata: bool = False):
    """Read band 1 and the profile. Float SAR NoData becomes NaN when masked_nodata is True."""
    with rasterio.open(path) as src:
        arr = src.read(1)
        profile = src.profile.copy()
    if masked_nodata:
        arr = arr.astype("float32")
        arr[arr == config.SAR_NODATA] = np.nan
    return arr, profile


def pixel_area_m2(transform) -> float:
    """Pixel area in m2 from the affine transform (never hard-coded)."""
    return abs(transform.a * transform.e - transform.b * transform.d)


def aoi_mask(shape, transform) -> np.ndarray:
    """Boolean raster, True inside the pilot boundary."""
    aoi = gpd.read_file(config.AOI).to_crs(config.CRS)
    return geometry_mask(aoi.geometry, out_shape=shape, transform=transform, invert=True)


def check_grid(profile, ref_profile, name: str) -> None:
    """Fail loudly if two rasters are not on the same grid (no silent resampling)."""
    same = (profile["width"] == ref_profile["width"] and profile["height"] == ref_profile["height"]
            and profile["transform"].almost_equals(ref_profile["transform"])
            and rasterio.crs.CRS.from_user_input(profile["crs"]) == rasterio.crs.CRS.from_user_input(ref_profile["crs"]))
    if not same:
        raise ValueError(f"{name} is not on the flood-mask grid; refusing to resample silently")


def load_summary_template() -> pd.DataFrame:
    """The official summary_metrics template (metric,value,unit,notes) with empty values."""
    df = pd.read_csv(config.TEMPLATES / "summary_metrics_template.csv", dtype=str, keep_default_na=False)
    df["value"] = ""
    return df


def update_summary_metrics(values: dict, notes_suffix: dict | None = None, fresh: bool = False) -> pd.DataFrame:
    """Fill `value` for the given metric rows and write config.SUMMARY_METRICS.

    fresh=True starts from the template (exposure.run does this so diag rows from an older
    mask can never survive); otherwise the existing file is updated in place (validation.run).
    """
    if fresh or not config.SUMMARY_METRICS.exists():
        df = load_summary_template()
    else:
        df = pd.read_csv(config.SUMMARY_METRICS, dtype=str, keep_default_na=False)
    template = load_summary_template()
    if list(df["metric"]) != list(template["metric"]):
        df = template.merge(df[["metric", "value"]], on="metric", how="left", suffixes=("_t", ""))
        df = df[["metric", "value", "unit", "notes"]].fillna("")
    for metric, value in values.items():
        if metric not in set(df["metric"]):
            raise KeyError(f"{metric} is not a template metric")
        df.loc[df["metric"] == metric, "value"] = str(value)
    for metric, suffix in (notes_suffix or {}).items():
        base = template.loc[template["metric"] == metric, "notes"].iloc[0]
        df.loc[df["metric"] == metric, "notes"] = f"{base}; {suffix}" if suffix else base
    config.SUMMARY_METRICS.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(config.SUMMARY_METRICS, index=False)
    return df


def _to_multiline(geom):
    """Keep only line parts of a clip result and return a MultiLineString (or None)."""
    if geom is None or geom.is_empty:
        return None
    parts = [g for g in shapely.get_parts(geom) if g.geom_type == "LineString" and not g.is_empty]
    if not parts:
        # GeometryCollection: unpack once more
        parts = [p for g in shapely.get_parts(geom) for p in shapely.get_parts(g)
                 if p.geom_type == "LineString" and not p.is_empty]
    return shapely.MultiLineString(parts) if parts else None


# ---------------------------------------------------------------- road exposure
def clip_roads_to_flood(roads: gpd.GeoDataFrame, flood: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Clip every road to the dissolved flood polygons and keep its attributes.

    The dissolved flood is exploded into non-overlapping parts so a spatial index can pair
    each road only with the polygons it touches (fast and exact).
    """
    flood = flood.to_crs(config.CRS)
    flood_union = shapely.make_valid(shapely.union_all(flood.geometry.values))
    parts = [p for p in shapely.get_parts(flood_union) if p.geom_type in ("Polygon", "MultiPolygon")]
    parts = gpd.GeoSeries(parts, crs=config.CRS)
    road_idx, part_idx = parts.sindex.query(roads.geometry, predicate="intersects")
    pieces = shapely.intersection(roads.geometry.to_numpy()[road_idx], parts.to_numpy()[part_idx])
    clipped = (gpd.GeoDataFrame({"road_idx": road_idx}, geometry=pieces, crs=config.CRS)
               .dissolve(by="road_idx"))
    clipped["geometry"] = [_to_multiline(g) for g in clipped.geometry]
    clipped = clipped[clipped.geometry.notna()]
    out = roads.drop(columns="geometry").iloc[clipped.index].copy()
    out = gpd.GeoDataFrame(out, geometry=clipped.geometry.values, crs=config.CRS)
    out["exposed_m"] = out.geometry.length
    out = out[out["exposed_m"] > 0]
    out["exposed_km"] = out["exposed_m"] / 1000.0
    return out


def raster_road_crosscheck(roads: gpd.GeoDataFrame, flood_mask: np.ndarray, transform) -> float:
    """Raster estimate of exposed road km: densify lines, sample the mask, sum segment lengths."""
    total_m = 0.0
    for geom in roads.geometry:
        for line in shapely.get_parts(geom):
            dense = shapely.segmentize(line, ROAD_SAMPLE_STEP_M)
            xy = shapely.get_coordinates(dense)
            if len(xy) < 2:
                continue
            mid = (xy[1:] + xy[:-1]) / 2.0
            seg = np.hypot(*(xy[1:] - xy[:-1]).T)
            rows, cols = rasterio.transform.rowcol(transform, mid[:, 0], mid[:, 1])
            rows, cols = np.asarray(rows), np.asarray(cols)
            ok = (rows >= 0) & (rows < flood_mask.shape[0]) & (cols >= 0) & (cols < flood_mask.shape[1])
            hit = np.zeros(len(mid), bool)
            hit[ok] = flood_mask[rows[ok], cols[ok]] == 1
            total_m += float(seg[hit].sum())
    return total_m / 1000.0


# ---------------------------------------------------------------- data context
def build_data_context(extra: dict) -> pd.DataFrame:
    """Key/value table of dates, scenes, coverage gaps and indicative flags."""
    aoi = gpd.read_file(config.AOI).to_crs(config.CRS)
    vv, prof = read_band(config.POST_VV)
    inside = aoi_mask(vv.shape, prof["transform"])
    px_ha = pixel_area_m2(prof["transform"]) / 1e4
    nodata_share = {}
    for name, path in (("pre_vv", config.PRE_VV), ("pre_vh", config.PRE_VH),
                       ("post_vv", config.POST_VV), ("post_vh", config.POST_VH)):
        arr, _ = read_band(path)
        bad = (arr == config.SAR_NODATA) | ~np.isfinite(arr)
        nodata_share[name] = 100.0 * float(bad[inside].sum()) / float(inside.sum())
    pw, _ = read_band(config.PERMANENT_WATER)
    crop, _ = read_band(config.CROPLAND)
    roads = gpd.read_file(config.ROADS).to_crs(config.CRS)
    max_gap = max(nodata_share.values())
    rows = {
        "event_name": "Sardoba Dam Breach, Syrdarya Region, Uzbekistan",
        "breach_date": config.BREACH_DATE,
        "pre_date": config.PRE_DATE,
        "pre_scene": config.PRE_SCENE,
        "post_date": config.POST_DATE,
        "post_scene": config.POST_SCENE,
        "sar_product": "Sentinel-1A IW GRD, relative orbit 151 descending, gamma0 RTC in dB (VV and VH), same orbit pre and post",
        "timing_note": ("Post-event scene acquired 2020-05-05 01:30 UTC, 4 days after the 1 May breach: "
                        "the map shows the 5 May situation, not the peak flood extent"),
        "crs": config.CRS,
        "grid": f"{prof['width']} x {prof['height']} px at {abs(prof['transform'].a):g} m",
        "pixel_area_m2": f"{pixel_area_m2(prof['transform']):g}",
        "aoi_area_ha": f"{aoi.area.sum() / 1e4:.1f}",
        "sar_nodata_share_in_aoi_pct": "; ".join(f"{k} {v:.2f}" for k, v in nodata_share.items()),
        "coverage_gaps": ("none: SAR covers 100% of the AOI in all four rasters" if max_gap == 0
                          else f"SAR NoData covers up to {max_gap:.2f}% of the AOI; those pixels are never flagged as flood"),
        "permanent_water_source": ("JRC Global Surface Water occurrence >= 80% (item 60E_50Nv1_3_2020) OR "
                                   "ESA WorldCover 2020 class 80; excluded so reservoir drawdown is never new flood"),
        "permanent_water_ha_in_aoi": f"{float(((pw == 1) & inside).sum()) * px_ha:.1f}",
        "cropland_source": "ESA WorldCover 2020 v100 class 40 (event year 2020, not indicative)",
        "cropland_ha_in_aoi": f"{float(((crop == 1) & inside).sum()) * px_ha:.1f}",
        "roads_source": ("OpenStreetMap current extract (postdates May 2020): road exposure is INDICATIVE; "
                         "drivable = is_drivable == True"),
        "roads_total_km": f"{roads.geometry.length.sum() / 1000:.2f}",
        "roads_drivable_km": f"{roads.loc[roads['is_drivable'].astype(bool)].geometry.length.sum() / 1000:.2f}",
        "validation_source": ("Sentinel-2 L2A (R034, tile 42TVK) 2020-04-19 vs 2020-05-04 MNDWI, 36 points for reporting only; "
                              "the optical post image is 1 day before the SAR pass (4 May vs 5 May)"),
        "dev_source": "10 dev points (dev_examples.gpkg, column label): the only points used for tuning",
        "interpretation": "Inside the footprint = potentially exposed only; not damage, not road closure, not people",
    }
    rows.update(extra)
    return pd.DataFrame({"key": list(rows), "value": [str(v) for v in rows.values()]})


# ---------------------------------------------------------------- main
def run() -> dict:
    flood, prof = read_band(config.FLOOD_MASK_TIF)
    flood = (flood == 1)
    transform = prof["transform"]
    px_ha = pixel_area_m2(transform) / 1e4

    crop, crop_prof = read_band(config.CROPLAND)
    check_grid(crop_prof, prof, "cropland_mask_2020.tif")
    exposed_crop = flood & (crop == 1)

    flood_ha = float(flood.sum()) * px_ha
    crop_ha = float(exposed_crop.sum()) * px_ha

    out_prof = prof.copy()
    out_prof.update(driver="GTiff", dtype="uint8", count=1, nodata=None, compress="deflate",
                    predictor=2, tiled=True, blockxsize=256, blockysize=256, crs=config.CRS)
    config.EXPOSED_CROPLAND_TIF.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(config.EXPOSED_CROPLAND_TIF, "w", **out_prof) as dst:
        dst.write(exposed_crop.astype("uint8"), 1)
        dst.update_tags(description="1 = flood_mask == 1 AND cropland_mask_2020 == 1 (potentially exposed cropland)")

    # ---------------- roads (vector clip)
    roads = gpd.read_file(config.ROADS).to_crs(config.CRS).reset_index(drop=True)
    roads["is_drivable"] = roads["is_drivable"].astype(bool)
    for col in ("name", "ref", "surface"):
        roads[col] = roads[col].fillna("").astype(str)
    flood_poly = gpd.read_file(config.NEW_FLOOD_GPKG)
    if flood_poly.crs is None or flood_poly.crs.to_epsg() != 32642:
        flood_poly = flood_poly.to_crs(config.CRS)
    poly_ha = float(flood_poly.area.sum()) / 1e4
    exposed = clip_roads_to_flood(roads, flood_poly)

    keep = ["osm_id", "highway", "name", "ref", "surface", "is_drivable", "exposed_km", "geometry"]
    exposed_out = exposed[keep].copy()
    exposed_out["segment_km"] = roads.loc[exposed.index, "geometry"].length.values / 1000.0
    exposed_out["exposed_km"] = exposed_out["exposed_km"].round(4)
    exposed_out["segment_km"] = exposed_out["segment_km"].round(4)
    exposed_out = exposed_out.sort_values("exposed_km", ascending=False).reset_index(drop=True)
    if config.EXPOSED_ROADS_GPKG.exists():
        config.EXPOSED_ROADS_GPKG.unlink()
    exposed_out.to_file(config.EXPOSED_ROADS_GPKG, driver="GPKG", layer="exposed_roads")

    all_km = float(exposed["exposed_m"].sum()) / 1000.0
    drv_km = float(exposed.loc[exposed["is_drivable"], "exposed_m"].sum()) / 1000.0

    # per-class breakdown: every class present in OSM (0 when not exposed), largest first
    classes = roads.groupby("highway", as_index=False)["is_drivable"].first()
    by_cls = exposed.groupby("highway")["exposed_m"].sum() / 1000.0
    classes["exposed_km"] = classes["highway"].map(by_cls).fillna(0.0).round(3)
    classes = classes.sort_values(["exposed_km", "highway"], ascending=[False, True])
    classes[["highway", "is_drivable", "exposed_km"]].to_csv(config.ROADS_BY_CLASS, index=False)

    # ---------------- raster cross-check of the road clip
    raster_all_km = raster_road_crosscheck(roads, flood.astype("uint8"), transform)
    rel = abs(raster_all_km - all_km) / all_km if all_km > 0 else 0.0
    crosscheck_ok = rel <= ROAD_CROSSCHECK_TOL
    crosscheck_txt = (f"vector clip {all_km:.2f} km vs raster sampling {raster_all_km:.2f} km "
                      f"({100 * rel:.1f}% difference, tolerance {100 * ROAD_CROSSCHECK_TOL:.0f}%): "
                      + ("OK" if crosscheck_ok else "CHECK: flood polygons and flood mask disagree"))
    if not crosscheck_ok:
        print(f"[exposure] WARNING road cross-check: {crosscheck_txt}")
    area_check_txt = f"raster {flood_ha:.1f} ha vs polygons {poly_ha:.1f} ha"

    # ---------------- summary metrics (first four rows; diag rows are filled by validation.run)
    values = {
        "likely_newly_flooded_area": f"{flood_ha:.1f}",
        "potentially_exposed_cropland": f"{crop_ha:.1f}",
        "potentially_exposed_drivable_roads": f"{drv_km:.2f}",
        "potentially_exposed_all_roads": f"{all_km:.2f}",
    }
    notes = {
        "likely_newly_flooded_area": f"Sentinel-1 {config.POST_DATE} snapshot (4 days after breach, not the peak)",
        "potentially_exposed_cropland": "WorldCover 2020 (event year); potentially exposed only",
        "potentially_exposed_drivable_roads": f"geometry clipped to flood polygons, EPSG:32642; {ROAD_NOTE}",
        "potentially_exposed_all_roads": f"geometry clipped to flood polygons, EPSG:32642; {ROAD_NOTE}",
    }
    update_summary_metrics(values, notes, fresh=True)

    # ---------------- data context
    extra = {
        "flood_mask_area_ha": f"{flood_ha:.1f}",
        "flood_polygons": f"{len(flood_poly)} polygons, {poly_ha:.1f} ha ({area_check_txt})",
        "road_crosscheck": crosscheck_txt,
        "exposed_road_features": str(len(exposed_out)),
    }
    build_data_context(extra).to_csv(config.DATA_CONTEXT, index=False)

    print(f"[exposure] flooded {flood_ha:,.1f} ha | cropland {crop_ha:,.1f} ha | "
          f"drivable {drv_km:.2f} km | all roads {all_km:.2f} km (indicative)")
    print(f"[exposure] road cross-check: {crosscheck_txt}")
    print(f"[exposure] area check: {area_check_txt}")
    return {"flood_ha": flood_ha, "cropland_ha": crop_ha, "drivable_km": drv_km, "all_roads_km": all_km}


if __name__ == "__main__":
    run()
