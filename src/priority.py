"""Step 4. Priority inspection locations (owner: Role C, pipeline & priority).

Reads:  config.EXPOSED_ROADS_GPKG, config.EXPOSED_CROPLAND_TIF, config.WORLDCOVER, config.FLOOD_MASK_TIF,
        config.FLOOD_CONFIDENCE_TIF (optional), config.ROADS (access / naming), the SAR rasters (popup values)
Writes: config.PRIORITY_LOCATIONS  (template columns: location_id, lat, lon, asset_type, priority_rank,
                                    priority_reason, confidence, notes; lat/lon EPSG:4326, 6 decimals)
        config.PRIORITY_GEOJSON    (same + kind, score, magnitude, pre_vv, post_vv, d_vv, d_vh), EPSG:4326

Candidates (all geometry work in EPSG:32642)
  a) road             exposed DRIVABLE road pieces, grouped by OSM ref (else name, else "unnamed") and
                      split into spatial clusters (pieces closer than ROAD_CLUSTER_M join). Untagged
                      ways inherit the ref/name of a same-class tagged way within ROAD_NAME_SNAP_M
                      (OSM splits one corridor into many ways). Point = middle of the longest continuous
                      exposed stretch, so it always lies on the flooded carriageway.
                      Road confidence comes from the SAR MARGINS, not from flood_confidence.tif:
                      WorldCover class 50 maps paved roads themselves as built-up, and the detection
                      downgrades every flood pixel within 20 m of built-up to "low", so the class raster
                      would call every road exposure uncertain (a land-cover artefact, not SAR doubt).
                      For the flood pixels within ROAD_CONF_BUFFER_M of the exposed pieces we take the
                      speckle-filtered (same median window as detection) post VV and the change margin
                      m = min(dVV - T_diff, dVH - T_diff_vh), thresholds read from method_params.json:
                        high      median post VV <= T_water - 3 dB  and  median m <= -2 dB
                        medium    median post VV <  T_water         and  median m <  0
                        uncertain otherwise
                      (mapped to classes 3 / 2 / 1 for the confidence factor below).
  b) cropland         contiguous blocks of exposed cropland (8-connected labels of exposed_cropland.tif).
                      Point = block pixel farthest from the block edge (always inside the block).
  c) settlement_edge  WorldCover class 50 built-up pixels within SETTLEMENT_BUFFER_M of the flood
                      (Euclidean distance transform), clustered when closer than SETTLEMENT_CLUSTER_M.
                      Point = the built-up pixel of the cluster closest to the flood margin.
  d) uncertain        low-confidence flood (confidence == 1: close to a threshold, or beside built-up /
                      trees where double-bounce blurs the signal) components that touch a drivable road
                      or built-up area. Confidence is "uncertain" by definition: they are listed for a
                      ground check that would confirm or reject the flood signal where it matters.

Scoring (documented 0..1 scale, multiplicative so a tiny exposure of a big asset stays low):

    score = importance x magnitude x confidence_factor

    importance  asset value 0..1
                road: trunk/motorway 1.0, primary 0.9, secondary 0.75, tertiary 0.6,
                      unclassified/residential/living_street 0.4 (links take their parent class)
                settlement_edge 0.8 (homes and services: highest consequence after trunk/primary roads)
                cropland 0.5 (livelihood, large areas, lower consequence per hectare)
                uncertain: the highest importance among the assets it touches
    magnitude   log-saturating size term  min(1, ln(1 + x) / ln(1 + x_ref)):
                road x = exposed km (x_ref 5 km), cropland x = block ha (x_ref 1000 ha),
                settlement x = built-up ha within 200 m + 2 x built-up ha inside the flood (x_ref 100 ha),
                uncertain x = low-confidence zone ha (x_ref 100 ha)
                The log keeps one huge block from swamping everything; x_ref is set near the largest
                asset of its kind in this AOI so the size term still separates the biggest ones.
    confidence_factor = 0.5 + 0.5 x c,  c = (mean flood confidence class - 1) / 2  (classes 1..3)
                so high-confidence flood ranks first; low confidence halves the score but never zeroes it.

Labels: mean confidence >= 2.5 -> high, >= 1.8 -> medium, otherwise uncertain.

Selection and ranking ("round-robin top-4, then score"):
  1. Ranks 1-4 hold the best candidate of each kind (road, settlement_edge, cropland, uncertain), so the
     head of the list mirrors the brief's examples. The road seed is the best trunk/motorway/primary
     crossing if one exists, otherwise the best road. Seeds are claimed in order of their score and
     ordered by score among themselves.
  2. The rest is filled in score order up to N_TARGET (15), with at least QUOTA points per kind and at
     most MAX_PER_KIND, and ranked by score after the four seeds.
  Throughout, a point closer than MIN_DIST_M (1 km) to a selected point is skipped and one road (same
  ref/name) gives at most MAX_PER_ROAD points.

Names: OSM names in Cyrillic (part of the AOI lies in Kazakhstan) are transliterated to Latin with a simple
Russian/Kazakh/Uzbek table ("улица Жастар" -> "Zhastar street"); a road ref (e.g. A373a) is preferred.
"""
from __future__ import annotations

import json
import math
import re

import numpy as np
import pandas as pd
import geopandas as gpd
import rasterio
import shapely
from rasterio.features import rasterize
from rasterio.windows import Window
from rasterio.windows import transform as window_transform
from scipy import ndimage

from src import config
from src.exposure import check_grid, pixel_area_m2, read_band
from src.validation import find_param, window_median

# ---------------------------------------------------------------- module constants
N_TARGET = 15
MIN_DIST_M = 1000.0
MAX_PER_ROAD = 2
QUOTA = {"road": 2, "cropland": 2, "settlement_edge": 2, "uncertain": 2}      # minimum per kind
MAX_PER_KIND = {"road": 5, "cropland": 5, "settlement_edge": 5, "uncertain": 3}  # balanced field plan
PLACE_MAX_M = 500.0             # name a nearby street only when it is this close
ROAD_CLUSTER_M = 300.0          # exposed pieces of the same road closer than this form one crossing
MIN_ROAD_KM = 0.05              # ignore slivers shorter than 50 m
CROPLAND_TOP = 15               # cropland blocks considered
MIN_CROPLAND_HA = 5.0
SETTLEMENT_BUFFER_M = 200.0
SETTLEMENT_CLUSTER_M = 100.0
MIN_SETTLEMENT_HA = 0.5
MIN_UNCERTAIN_HA = 1.0
UNCERTAIN_MERGE_PX = 2          # low-confidence fragments within 20 m are one zone
ROAD_CONF_BUFFER_M = 40.0       # confidence of a road crossing = flood pixels within 40 m of its exposed pieces
ROAD_NAME_SNAP_M = 100.0        # untagged OSM ways inherit ref/name of a same-class tagged way this close
ROAD_HIGH_WATER_MARGIN_DB = 3.0  # high: median post VV at least 3 dB below T_water ...
ROAD_HIGH_CHANGE_MARGIN_DB = 2.0  # ... and median change at least 2 dB beyond T_diff
MAJOR_ROADS = {"motorway", "trunk", "primary"}
LABEL_TO_CLASS = {"high": 3.0, "medium": 2.0, "uncertain": 1.0}
SEED_KINDS = ("road", "settlement_edge", "cropland", "uncertain")

CLASS_WEIGHT = {"motorway": 1.0, "trunk": 1.0, "primary": 0.9, "secondary": 0.75, "tertiary": 0.6,
                "unclassified": 0.4, "residential": 0.4, "living_street": 0.4}
CLASS_ROLE = {"motorway": "motorway", "trunk": "main inter-regional corridor", "primary": "regional through-route",
              "secondary": "district connector road", "tertiary": "local connector road",
              "unclassified": "rural access road", "residential": "village access street",
              "living_street": "village access street"}
IMPORTANCE = {"settlement_edge": 0.8, "cropland": 0.5}
X_REF = {"road": 5.0, "cropland": 1000.0, "settlement_edge": 100.0, "uncertain": 100.0}
COLUMNS = ["location_id", "lat", "lon", "asset_type", "priority_rank", "priority_reason", "confidence", "notes"]


# ---------------------------------------------------------------- scoring helpers
def base_class(highway: str) -> str:
    return highway[:-5] if highway.endswith("_link") else highway


def class_weight(highway: str) -> float:
    return CLASS_WEIGHT.get(base_class(highway), 0.4)


def magnitude(kind: str, x: float) -> float:
    return min(1.0, math.log1p(max(x, 0.0)) / math.log1p(X_REF[kind]))


def confidence_factor(mean_conf: float) -> float:
    c = min(max((mean_conf - 1.0) / 2.0, 0.0), 1.0)
    return 0.5 + 0.5 * c


def confidence_label(mean_conf: float) -> str:
    if mean_conf >= 2.5:
        return "high"
    if mean_conf >= 1.8:
        return "medium"
    return "uncertain"


CYR2LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh", "з": "z", "и": "i",
    "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "",
    "э": "e", "ю": "yu", "я": "ya",
    # Kazakh
    "ә": "a", "ғ": "gh", "қ": "q", "ң": "ng", "ө": "o", "ұ": "u", "ү": "u", "һ": "h", "і": "i",
    # Uzbek Cyrillic
    "ў": "o'", "ҳ": "h",
}
STREET_WORDS = [  # (pattern on the Cyrillic name, English template)
    (re.compile(r"^(?:улица|ул\.)\s+(.+)$", re.I), "{} street"),
    (re.compile(r"^(.+?)\s+(?:көшесі|көше|кўчаси|кучаси)$", re.I), "{} street"),
    (re.compile(r"^(?:проспект|даңғылы)\s+(.+)$", re.I), "{} avenue"),
    (re.compile(r"^(?:переулок|пер\.)\s+(.+)$", re.I), "{} lane"),
    (re.compile(r"^(.+?)\s+ko['ʻ‘’`]?chasi$", re.I), "{} street"),     # Uzbek Latin "street"
]


def latin(text: str) -> str:
    """Transliterate Cyrillic to Latin (case kept on the first letter); Latin text is unchanged."""
    out = []
    for ch in text:
        low = ch.lower()
        if low in CYR2LAT:
            lat = CYR2LAT[low]
            out.append(lat.capitalize() if ch != low else lat)
        else:
            out.append(ch)
    return "".join(out)


def english_name(name: str) -> str:
    """'улица Жастар' -> 'Zhastar street', 'Үлгілі көшесі' -> 'Ulgili street'; Latin names unchanged."""
    name = name.strip()
    for pat, tpl in STREET_WORDS:
        m = pat.match(name)
        if m:
            return tpl.format(latin(m.group(1)).strip())
    return latin(name)


def road_label(highway: str, ref: str, name: str, lower: bool = False) -> str:
    """E.g. 'Trunk road A373a (Toshkent-Jizzax road)'; names are transliterated to Latin, never re-cased."""
    cls = base_class(highway).replace("_", " ")
    ref, name = latin(ref), english_name(name)
    ident = " ".join(x for x in (ref, f"({name})" if name else "") if x)
    head = cls if lower else cls.capitalize()
    if ident:
        return f"{head} road {ident}"
    return f"{'unnamed' if lower else 'Unnamed'} {cls} road"


def _flag(value) -> bool:
    """True only for a real boolean True (missing values in a DataFrame column are NaN)."""
    return isinstance(value, (bool, np.bool_)) and bool(value)


def pixel_xy(transform, rows, cols):
    xs, ys = rasterio.transform.xy(transform, rows, cols)
    return np.asarray(xs, float), np.asarray(ys, float)


# ---------------------------------------------------------------- context lookup
class RoadIndex:
    """Nearest drivable / named road lookups for access notes and place hints."""

    def __init__(self, roads: gpd.GeoDataFrame):
        self.drv = roads[roads["is_drivable"]].reset_index(drop=True)
        self.named = roads[(roads["name"] != "") | (roads["ref"] != "")].reset_index(drop=True)

    @staticmethod
    def _nearest(gdf, x, y):
        pt = shapely.Point(x, y)
        idx, dist = gdf.sindex.nearest(pt, return_distance=True)
        row = gdf.iloc[int(idx[1][0])]
        return row, float(dist[0])

    def access(self, x, y) -> str:
        row, d = self._nearest(self.drv, x, y)
        return f"access: nearest drivable road {road_label(row['highway'], row['ref'], row['name'], lower=True)} at {d:.0f} m"

    def place(self, x, y) -> str:
        row, d = self._nearest(self.named, x, y)
        label = latin(row["ref"]) if row["ref"] else english_name(row["name"])
        if d > PLACE_MAX_M:
            return ""
        return f"{d:.0f} m from {label}" if d > 30 else f"on {label}"


# ---------------------------------------------------------------- candidates
def inherit_names(drv: gpd.GeoDataFrame, roads: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Give untagged exposed ways the ref/name of an adjacent tagged way of the same class.

    OSM splits one road into many ways and some carry no ref/name (e.g. one carriageway of the
    A373). Within ROAD_NAME_SNAP_M they are the same corridor, so they are grouped and labelled with it.
    """
    drv = drv.copy()
    tagged = roads[(roads["ref"] != "") | (roads["name"] != "")].copy()
    tagged["base"] = tagged["highway"].map(base_class)
    for i in drv.index[(drv["ref"] == "") & (drv["name"] == "")]:
        same = tagged[tagged["base"] == base_class(drv.at[i, "highway"])]
        if same.empty:
            continue
        idx, dist = same.sindex.nearest(drv.at[i, "geometry"], return_distance=True, max_distance=ROAD_NAME_SNAP_M)
        if len(dist):
            src = same.iloc[int(idx[1][0])]
            drv.at[i, "ref"], drv.at[i, "name"] = src["ref"], src["name"]
    return drv


class SarMargins:
    """Speckle-filtered SAR margins on demand, computed only in small windows around road clusters."""

    def __init__(self, flood: np.ndarray, transform, t_water: float, t_diff: float, t_diff_vh: float, window: int):
        self.flood, self.transform, self.window = flood, transform, int(window)
        self.t_water, self.t_diff, self.t_diff_vh = t_water, t_diff, t_diff_vh
        self.bands = {name: read_band(path, masked_nodata=True)[0] for name, path in (
            ("pre_vv", config.PRE_VV), ("post_vv", config.POST_VV),
            ("pre_vh", config.PRE_VH), ("post_vh", config.POST_VH))}

    def _filtered(self, name, r0, r1, c0, c1):
        pad = self.window // 2 + 1
        a = self.bands[name]
        R0, C0 = max(r0 - pad, 0), max(c0 - pad, 0)
        R1, C1 = min(r1 + pad, a.shape[0]), min(c1 + pad, a.shape[1])
        win = a[R0:R1, C0:C1]
        f = ndimage.median_filter(np.nan_to_num(win, nan=np.nanmedian(win)), size=self.window)
        f = np.where(np.isfinite(win), f, np.nan)
        return f[r0 - R0:r1 - R0, c0 - C0:c1 - C0]

    def road(self, geoms) -> dict:
        """Medians over flood pixels within ROAD_CONF_BUFFER_M of the exposed pieces, plus the label."""
        area = shapely.union_all([g.buffer(ROAD_CONF_BUFFER_M) for g in geoms])
        minx, miny, maxx, maxy = area.bounds
        r0, c0 = rasterio.transform.rowcol(self.transform, minx, maxy)
        r1, c1 = rasterio.transform.rowcol(self.transform, maxx, miny)
        r0, c0 = max(int(r0), 0), max(int(c0), 0)
        r1, c1 = min(int(r1) + 1, self.flood.shape[0]), min(int(c1) + 1, self.flood.shape[1])
        win_t = window_transform(Window(c0, r0, c1 - c0, r1 - r0), self.transform)
        m = rasterize([(area, 1)], out_shape=(r1 - r0, c1 - c0), transform=win_t, fill=0, dtype="uint8").astype(bool)
        m &= self.flood[r0:r1, c0:c1]
        if not m.any():
            return {"label": "uncertain", "post_vv_med": np.nan, "margin_med": np.nan}
        post_vv = self._filtered("post_vv", r0, r1, c0, c1)
        d_vv = post_vv - self._filtered("pre_vv", r0, r1, c0, c1)
        d_vh = self._filtered("post_vh", r0, r1, c0, c1) - self._filtered("pre_vh", r0, r1, c0, c1)
        margin = np.minimum(d_vv - self.t_diff, d_vh - self.t_diff_vh)     # < 0: beyond the change threshold
        pv, mg = float(np.nanmedian(post_vv[m])), float(np.nanmedian(margin[m]))
        if pv <= self.t_water - ROAD_HIGH_WATER_MARGIN_DB and mg <= -ROAD_HIGH_CHANGE_MARGIN_DB:
            label = "high"
        elif pv < self.t_water and mg < 0:
            label = "medium"
        else:
            label = "uncertain"
        return {"label": label, "post_vv_med": pv, "margin_med": mg}


def road_candidates(exposed: gpd.GeoDataFrame, roads: gpd.GeoDataFrame, sar: SarMargins) -> list[dict]:
    drv = exposed[exposed["is_drivable"]].copy()
    if drv.empty:
        return []
    drv = inherit_names(drv, roads)
    # group key: ref, else name, else "unnamed:<class>" so untagged minor roads never borrow a higher class
    drv["key"] = [r or n or f"unnamed:{base_class(h)}" for r, n, h in zip(drv["ref"], drv["name"], drv["highway"])]
    pieces = drv.explode(index_parts=False).reset_index(drop=True)
    pieces = pieces[pieces.geometry.length > 0]
    out = []
    for key, grp in pieces.groupby("key", sort=False):
        # spatial clusters within the same road (or among unnamed roads)
        buf = shapely.union_all(grp.geometry.buffer(ROAD_CLUSTER_M / 2).values)
        blobs = list(shapely.get_parts(buf))
        tree = shapely.STRtree(blobs)
        cluster_id = [int(tree.query(g, predicate="intersects")[0]) for g in grp.geometry]
        grp = grp.assign(cluster=cluster_id)
        for _cid, cl in grp.groupby("cluster"):
            km = float(cl.geometry.length.sum()) / 1000.0
            if km < MIN_ROAD_KM:
                continue
            weights = cl["highway"].map(class_weight)
            top = cl.loc[weights.idxmax()]
            # merge touching clipped pieces into continuous stretches; point = middle of the longest
            stretches = list(shapely.get_parts(shapely.line_merge(shapely.union_all(cl.geometry.values))))
            longest = max(stretches, key=lambda g: g.length)
            pt = longest.interpolate(0.5, normalized=True)
            sm = sar.road(list(cl.geometry))
            mean_conf = LABEL_TO_CLASS[sm["label"]]
            imp = class_weight(top["highway"])
            mag = magnitude("road", km)
            named = not key.startswith("unnamed:")
            label = road_label(top["highway"], top["ref"], top["name"]) if named else \
                f"Unnamed {base_class(top['highway']).replace('_', ' ')} road(s)"
            reason = (f"{label}: {km:.2f} km potentially exposed inside the flood footprint "
                      f"(longest continuous stretch {longest.length / 1000:.2f} km); "
                      f"{CLASS_ROLE.get(base_class(top['highway']), 'drivable road')}")
            out.append({"kind": "road", "asset_type": "road", "x": pt.x, "y": pt.y, "road_key": key if named else None,
                        "importance": imp, "magnitude": mag, "mean_conf": mean_conf, "size": km,
                        "reason": reason, "access": "", "conf_label": sm["label"],
                        "post_vv_med": sm["post_vv_med"], "margin_med": sm["margin_med"],
                        "major": base_class(top["highway"]) in MAJOR_ROADS})
    return out


def cropland_candidates(exp_crop: np.ndarray, conf: np.ndarray, transform, px_ha: float) -> list[dict]:
    lab, n = ndimage.label(exp_crop, structure=np.ones((3, 3), bool))
    if n == 0:
        return []
    sizes = ndimage.sum(exp_crop, lab, index=np.arange(1, n + 1)) * px_ha
    order = np.argsort(sizes)[::-1][:CROPLAND_TOP]
    slices = ndimage.find_objects(lab)
    out = []
    for rank, i in enumerate(order, start=1):
        ha = float(sizes[i])
        if ha < MIN_CROPLAND_HA:
            break
        sl = slices[i]
        r0, c0 = max(sl[0].start - 1, 0), max(sl[1].start - 1, 0)
        sub = lab[r0:sl[0].stop + 1, c0:sl[1].stop + 1] == (i + 1)
        dist = ndimage.distance_transform_edt(sub)
        rr, cc = np.unravel_index(np.argmax(dist), dist.shape)
        x, y = pixel_xy(transform, [rr + r0], [cc + c0])
        cvals = conf[r0:sl[0].stop + 1, c0:sl[1].stop + 1][sub]
        cvals = cvals[cvals > 0]
        mean_conf = float(cvals.mean()) if len(cvals) else 1.0
        reason = (f"Contiguous flooded cropland block of {ha:.1f} ha (WorldCover 2020 cropland), "
                  f"#{rank} largest in the footprint; fields, irrigation canals and field access potentially exposed")
        out.append({"kind": "cropland", "asset_type": "cropland", "x": float(x[0]), "y": float(y[0]),
                    "road_key": None, "importance": IMPORTANCE["cropland"], "magnitude": magnitude("cropland", ha),
                    "mean_conf": mean_conf, "size": ha, "reason": reason, "access": None})
    return out


def settlement_candidates(builtup: np.ndarray, flood: np.ndarray, conf: np.ndarray, dist_flood_m: np.ndarray,
                          transform, px_ha: float, px_m: float) -> list[dict]:
    near = builtup & (dist_flood_m <= SETTLEMENT_BUFFER_M)
    if not near.any():
        return []
    merge = ndimage.distance_transform_edt(~near) * px_m <= SETTLEMENT_CLUSTER_M
    lab, n = ndimage.label(merge, structure=np.ones((3, 3), bool))
    lab = np.where(near, lab, 0)
    slices = ndimage.find_objects(lab)
    pad = int(math.ceil(SETTLEMENT_BUFFER_M / px_m))
    out = []
    for i, sl in enumerate(slices, start=1):
        if sl is None:
            continue
        sub = lab[sl] == i
        near_ha = float(sub.sum()) * px_ha
        if near_ha < MIN_SETTLEMENT_HA:
            continue
        inside_ha = float((sub & flood[sl]).sum()) * px_ha
        d = dist_flood_m[sl][sub]
        rr, cc = np.nonzero(sub)
        close = d <= d.min() + px_m
        mr, mc = rr[close].mean(), cc[close].mean()
        j = np.argmin((rr[close] - mr) ** 2 + (cc[close] - mc) ** 2)
        r, c = rr[close][j] + sl[0].start, cc[close][j] + sl[1].start
        x, y = pixel_xy(transform, [r], [c])
        # mean confidence of flood pixels around the cluster (within the buffer)
        R0, C0 = max(sl[0].start - pad, 0), max(sl[1].start - pad, 0)
        R1, C1 = sl[0].stop + pad, sl[1].stop + pad
        cv = conf[R0:R1, C0:C1][flood[R0:R1, C0:C1]]
        cv = cv[cv > 0]
        mean_conf = float(cv.mean()) if len(cv) else 1.0
        size = near_ha + 2.0 * inside_ha
        reason = (f"Built-up area at the flood margin: {near_ha:.1f} ha of WorldCover built-up within "
                  f"{SETTLEMENT_BUFFER_M:.0f} m of the flood edge, {inside_ha:.1f} ha inside the footprint")
        out.append({"kind": "settlement_edge", "asset_type": "settlement_edge", "x": float(x[0]), "y": float(y[0]),
                    "road_key": None, "importance": IMPORTANCE["settlement_edge"],
                    "magnitude": magnitude("settlement_edge", size), "mean_conf": mean_conf, "size": size,
                    "reason": reason, "access": None, "place": True})
    return out


def uncertain_candidates(conf: np.ndarray, flood: np.ndarray, builtup: np.ndarray, road_w: np.ndarray,
                         transform, px_ha: float) -> list[dict]:
    low = flood & (conf == 1)
    if not low.any():
        return []
    merged = ndimage.binary_dilation(low, iterations=UNCERTAIN_MERGE_PX)
    lab, n = ndimage.label(merged, structure=np.ones((3, 3), bool))
    lab = np.where(low, lab, 0)
    # highest road class weight adjacent to each pixel (3x3 max filter)
    road_near = ndimage.maximum_filter(road_w, size=3)
    touch_bu = ndimage.binary_dilation(builtup, iterations=1)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        sub = lab[sl] == i
        ha = float(sub.sum()) * px_ha
        if ha < MIN_UNCERTAIN_HA:
            continue
        rn = road_near[sl]
        on_road = sub & (rn > 0)
        on_bu = sub & touch_bu[sl]
        if not on_road.any() and not on_bu.any():
            continue
        w_max = int(rn[sub].max()) if on_road.any() else 0
        w_road = w_max / 100.0
        imp = max(w_road, IMPORTANCE["settlement_edge"] if on_bu.any() else 0.0)
        if on_road.any() and on_bu.any():
            asset, what = "mixed", "a drivable road and built-up area"
        elif on_road.any():
            asset, what = "road", "a drivable road"
        else:
            asset, what = "settlement_edge", "built-up area"
        # put the point where the most important touched asset is (the highest road class, else built-up)
        if on_road.any() and (w_road >= IMPORTANCE["settlement_edge"] or not on_bu.any()):
            hot = sub & (rn == w_max)
        else:
            hot = on_bu
        rr, cc = np.nonzero(hot)
        j = np.argmin((rr - rr.mean()) ** 2 + (cc - cc.mean()) ** 2)
        x, y = pixel_xy(transform, [rr[j] + sl[0].start], [cc[j] + sl[1].start])
        reason = (f"Low-confidence flood signal ({ha:.1f} ha, class 1: close to a threshold or beside built-up/trees) "
                  f"touching {what}; ground check recommended to confirm or reject the flood signal")
        out.append({"kind": "uncertain", "asset_type": asset, "x": float(x[0]), "y": float(y[0]),
                    "road_key": None, "importance": imp, "magnitude": magnitude("uncertain", ha),
                    "mean_conf": 1.0, "size": ha, "reason": reason, "access": None,
                    "road_hint": bool(on_road.any()), "road_weight": w_road,
                    "place": bool(on_bu.any() and not on_road.any())})
    return out


# ---------------------------------------------------------------- selection
def select(cands: pd.DataFrame) -> pd.DataFrame:
    cands = cands.sort_values("score", ascending=False).reset_index(drop=True)
    chosen: list[int] = []
    per_road: dict[str, int] = {}

    def road_key(i: int):
        key = cands.at[i, "road_key"]
        return key if isinstance(key, str) and key else None

    def ok(i: int) -> bool:
        r = cands.loc[i]
        if i in chosen:
            return False
        key = road_key(i)
        if key and per_road.get(key, 0) >= MAX_PER_ROAD:
            return False
        if sum(cands.at[j, "kind"] == r["kind"] for j in chosen) >= MAX_PER_KIND.get(r["kind"], N_TARGET):
            return False
        for j in chosen:
            if math.hypot(r["x"] - cands.at[j, "x"], r["y"] - cands.at[j, "y"]) < MIN_DIST_M:
                return False
        return True

    def take(i: int) -> None:
        chosen.append(i)
        key = road_key(i)
        if key:
            per_road[key] = per_road.get(key, 0) + 1

    # 1) round-robin seeds: the best candidate of each kind (road: trunk/motorway/primary preferred),
    #    claimed in order of their score so the strongest seed wins a spacing conflict
    seeds: list[int] = []
    order = cands.groupby("kind")["score"].max().sort_values(ascending=False).index
    for kind in [k for k in order if k in SEED_KINDS]:
        pool = cands.index[cands["kind"] == kind]
        if kind == "road" and "major" in cands.columns:
            major = [i for i in pool if _flag(cands.at[i, "major"])]
            pool = major + [i for i in pool if i not in major]
        for i in pool:
            if ok(i):
                take(i)
                seeds.append(i)
                break
    # 2) reserve the quota of every kind, best kinds first so strong candidates claim space first
    kinds = cands.groupby("kind")["score"].max().sort_values(ascending=False).index
    for kind in kinds:
        need = QUOTA.get(kind, 0)
        for i in cands.index[cands["kind"] == kind]:
            if need == 0:
                break
            if ok(i):
                take(i)
                need -= 1
    # 3) fill up by score
    for i in cands.index:
        if len(chosen) >= N_TARGET:
            break
        if ok(i):
            take(i)
    head = cands.loc[seeds].sort_values("score", ascending=False)
    tail = cands.loc[[i for i in chosen if i not in seeds]].sort_values("score", ascending=False)
    sel = pd.concat([head, tail]).reset_index(drop=True)
    sel["seed"] = [True] * len(head) + [False] * len(tail)
    return sel


# ---------------------------------------------------------------- main
def run() -> pd.DataFrame:
    flood_u8, prof = read_band(config.FLOOD_MASK_TIF)
    transform = prof["transform"]
    flood = flood_u8 == 1
    px_m = abs(transform.a)
    px_ha = pixel_area_m2(transform) / 1e4

    if config.FLOOD_CONFIDENCE_TIF.exists():
        conf, cprof = read_band(config.FLOOD_CONFIDENCE_TIF)
        check_grid(cprof, prof, "flood_confidence.tif")
        conf = np.where(flood, conf, 0).astype("uint8")
    else:  # no confidence product: treat every flood pixel as medium
        conf = np.where(flood, 2, 0).astype("uint8")
    exp_crop, eprof = read_band(config.EXPOSED_CROPLAND_TIF)
    check_grid(eprof, prof, "exposed_cropland.tif")
    wc, wprof = read_band(config.WORLDCOVER)
    check_grid(wprof, prof, "worldcover_2020_10m.tif")
    builtup = wc == config.WORLDCOVER_BUILTUP

    roads = gpd.read_file(config.ROADS).to_crs(config.CRS)
    roads["is_drivable"] = roads["is_drivable"].astype(bool)
    for col in ("name", "ref"):
        roads[col] = roads[col].fillna("").astype(str)
    exposed = gpd.read_file(config.EXPOSED_ROADS_GPKG).to_crs(config.CRS)
    exposed["is_drivable"] = exposed["is_drivable"].astype(bool)
    for col in ("name", "ref"):
        exposed[col] = exposed[col].fillna("").astype(str)

    # drivable road raster valued by class weight x 100 (higher classes drawn last, so they win)
    drv = roads[roads["is_drivable"]].copy()
    drv["w"] = drv["highway"].map(class_weight)
    drv = drv.sort_values("w")
    road_w = rasterize(((g, int(round(w * 100))) for g, w in zip(drv.geometry, drv["w"])),
                       out_shape=flood.shape, transform=transform, fill=0, all_touched=True, dtype="uint8")

    dist_flood_m = ndimage.distance_transform_edt(~flood) * px_m

    method = json.loads(config.METHOD_PARAMS_JSON.read_text()) if config.METHOD_PARAMS_JSON.exists() else {}
    t_diff = find_param(method, ["t_diff_db", "T_DIFF_DB", "t_diff"], config.T_DIFF_DB)
    t_diff_vh = find_param(method, ["t_diff_vh_db", "T_DIFF_VH_DB"], t_diff)
    t_water = find_param(method, ["t_water_db", "T_WATER_DB", "t_water", "otsu_db"],
                         config.T_WATER_DB if config.T_WATER_DB is not None else -15.0)
    window = find_param(method, ["speckle_window_px", "speckle_window", "SPECKLE_WINDOW"], config.SPECKLE_WINDOW)
    sar_margins = SarMargins(flood, transform, t_water, t_diff, t_diff_vh, int(window))

    cands = (road_candidates(exposed, roads, sar_margins)
             + cropland_candidates(exp_crop == 1, conf, transform, px_ha)
             + settlement_candidates(builtup, flood, conf, dist_flood_m, transform, px_ha, px_m)
             + uncertain_candidates(conf, flood, builtup, road_w, transform, px_ha))
    if not cands:
        raise RuntimeError("no priority candidates found: is the flood mask empty?")
    cdf = pd.DataFrame(cands)
    cdf["conf_factor"] = cdf["mean_conf"].map(confidence_factor)
    cdf["score"] = (cdf["importance"] * cdf["magnitude"] * cdf["conf_factor"]).round(4)
    cdf["confidence"] = np.where(cdf["kind"] == "uncertain", "uncertain", cdf["mean_conf"].map(confidence_label))
    if "conf_label" in cdf.columns:   # roads: label straight from the SAR margins
        cdf.loc[cdf["kind"] == "road", "confidence"] = cdf.loc[cdf["kind"] == "road", "conf_label"]
    del sar_margins
    print("[priority] candidates: " + ", ".join(f"{k} {v}" for k, v in cdf["kind"].value_counts().items()))

    sel = select(cdf)
    if len(sel) < 10:
        raise RuntimeError(f"only {len(sel)} priority locations selected (need >= 10)")

    # context: names, access, SAR values at the point
    ridx = RoadIndex(roads)
    reasons, notes = [], []
    for _, r in sel.iterrows():
        reason = r["reason"]
        if _flag(r.get("place")):
            place = ridx.place(r["x"], r["y"])
            reason += f"; {place}" if place else ""
        if r["kind"] == "uncertain" and _flag(r.get("road_hint")):
            same_class = ridx.drv[ridx.drv["highway"].map(class_weight) == r["road_weight"]]
            row, _d = RoadIndex._nearest(same_class if len(same_class) else ridx.drv, r["x"], r["y"])
            label = road_label(row["highway"], row["ref"], row["name"], lower=True)
            reason = reason.replace("touching a drivable road", f"touching {label}")
        reasons.append(reason)
        parts = [f"S1A post {config.POST_DATE} (4 days after breach, not the peak)"]
        if r["kind"] == "road":
            parts.append(f"{r['confidence']} confidence from SAR margins of flood pixels within "
                         f"{ROAD_CONF_BUFFER_M:.0f} m (median post VV {r['post_vv_med']:.1f} dB vs T_water {t_water:g}; "
                         + (f"median min(dVV, dVH) {r['margin_med'] + t_diff:+.1f} dB vs T_diff {t_diff:g}); "
                            if t_diff == t_diff_vh else
                            f"median change margin {r['margin_med']:+.1f} dB beyond T_diff {t_diff:g}/{t_diff_vh:g}); ")
                         + "WorldCover maps roads as built-up, so the class raster is not used for roads")
        else:
            parts.append(f"mean flood confidence {r['mean_conf']:.1f}/3 ({r['confidence']})")
        parts.append("potentially exposed only, not confirmed damage or closure")
        if r["kind"] != "road":
            parts.append(ridx.access(r["x"], r["y"]))
        notes.append("; ".join(parts))
    sel["priority_reason"] = reasons
    sel["notes"] = notes

    pts = gpd.GeoDataFrame(sel, geometry=gpd.points_from_xy(sel["x"], sel["y"]), crs=config.CRS)
    rows, cols = rasterio.transform.rowcol(transform, sel["x"].values, sel["y"].values)
    rows, cols = np.asarray(rows), np.asarray(cols)
    sar = {}
    for name, path in (("pre_vv", config.PRE_VV), ("post_vv", config.POST_VV),
                       ("pre_vh", config.PRE_VH), ("post_vh", config.POST_VH)):
        arr, _ = read_band(path, masked_nodata=True)
        sar[name] = window_median(arr, rows, cols, 3)
    sar = {k: v.astype("float64") for k, v in sar.items()}
    pts["pre_vv"] = np.round(sar["pre_vv"], 2)
    pts["post_vv"] = np.round(sar["post_vv"], 2)
    pts["d_vv"] = np.round(sar["post_vv"] - sar["pre_vv"], 2)
    pts["d_vh"] = np.round(sar["post_vh"] - sar["pre_vh"], 2)

    ll = pts.to_crs(config.WEB_CRS)
    pts["lon"] = ll.geometry.x.round(6)
    pts["lat"] = ll.geometry.y.round(6)
    pts["priority_rank"] = np.arange(1, len(pts) + 1)
    pts["location_id"] = [f"FL-{i:03d}" for i in pts["priority_rank"]]
    # The pilot boundary is a UTM rectangle; in lon/lat it spans 68.2169-68.5618 E, 40.3481-40.6218 N,
    # slightly wider than the rounded README bbox (68.22-68.56 E, 40.35-40.62 N), so test the polygon.
    aoi = shapely.union_all(gpd.read_file(config.AOI).to_crs(config.CRS).geometry.values)
    assert pts.geometry.within(aoi).all(), "priority point outside the pilot boundary"

    config.PRIORITY_LOCATIONS.parent.mkdir(parents=True, exist_ok=True)
    pts[COLUMNS].to_csv(config.PRIORITY_LOCATIONS, index=False)

    gj = pts.to_crs(config.WEB_CRS)[COLUMNS + ["kind", "score", "importance", "magnitude", "mean_conf",
                                              "pre_vv", "post_vv", "d_vv", "d_vh", "geometry"]].copy()
    gj["mean_conf"] = gj["mean_conf"].round(2)
    gj["magnitude"] = gj["magnitude"].round(3)
    if config.PRIORITY_GEOJSON.exists():
        config.PRIORITY_GEOJSON.unlink()
    gj.to_file(config.PRIORITY_GEOJSON, driver="GeoJSON", COORDINATE_PRECISION=6)

    print(f"[priority] {len(pts)} locations: " + ", ".join(f"{k} {v}" for k, v in pts["kind"].value_counts().items()))
    for _, r in pts.head(5).iterrows():
        print(f"[priority]   {r['location_id']} {r['asset_type']:<15} score {r['score']:.3f} {r['confidence']:<9} {r['priority_reason']}")
    return pts[COLUMNS]


if __name__ == "__main__":
    run()
