"""Step 1b. Sensitivity analysis and method figures (owner: Role A, SAR/flood analyst).

Reads:  Role A outputs (method_params.json, dev_check.csv, flood_mask.tif, flood_confidence.tif,
        intermediate/filtered_*.tif), the AOI, permanent water, WorldCover, cropland and OSM roads.
        The validation set (config.VALIDATION_POINTS) is never read here.
Writes: config.SENSITIVITY_CSV  flood area under alternative thresholds (35 combinations)
        config.FIGURES/*.png    histograms, sensitivity curve, 6-step method carousel, drawdown check

Run after src.flood_detection:  .venv/bin/python -m src.analysis
"""
from __future__ import annotations

import json
import textwrap
import time

import geopandas as gpd
import matplotlib
import matplotlib.font_manager

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import rasterio  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, ListedColormap  # noqa: E402
from matplotlib.lines import Line2D  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402
from scipy import ndimage as ndi  # noqa: E402
from shapely.geometry import box  # noqa: E402

from src import config  # noqa: E402
from src import flood_detection as fd  # noqa: E402

# ---------------------------------------------------------------- module constants (Role A)
SENS_T_DIFF = [-1.5, -2.0, -2.5, -3.0, -3.5, -4.0, -5.0]   # dB, applied to VV and VH together
SENS_T_WATER_OFFSETS = [-2.0, -1.0, 0.0, 1.0, 2.0]          # dB around the Otsu value
# Step-carousel window: 3 x 3 km on the north-eastern flood front: non-flooded fields in the west,
# the canal embankment, fish ponds (permanent water) inside the flood and roads. EPSG:32642 metres.
STEP_WINDOW_CENTER = (455760.0, 4488070.0)
STEP_WINDOW_SIZE_M = 3000.0
DRAWDOWN_MARGIN_M = 1000.0      # map margin around the Sardoba reservoir for drawdown_check.png
DPI = 150

# Palette (validated reference palette of the team's dataviz guide; light surface)
INK, INK2, MUTED, GRID, AXIS = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
BLUE, ORANGE, AQUA, YELLOW, RED = "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e34948"
CONF_COLORS = ["#86b6ef", "#2a78d6", "#0d366b"]               # ordinal blue ramp: low, medium, high
DIVERGING = LinearSegmentedColormap.from_list(
    "dec_blue_inc_red", ["#0d366b", "#2a78d6", "#9ec5f4", "#f0efec", "#f3a9a8", "#e34948", "#8f1f1f"])


def _font() -> str:
    """First installed font of the viewer's family (Inter), falling back to Noto Sans / DejaVu Sans."""
    installed = {fnt.name for fnt in matplotlib.font_manager.fontManager.ttflist}
    return next((n for n in ("Inter", "Noto Sans", "DejaVu Sans") if n in installed), "DejaVu Sans")


def _style() -> None:
    plt.rcParams.update({
        "figure.facecolor": "white", "axes.facecolor": "white", "savefig.facecolor": "white",
        "font.family": _font(), "font.size": 12, "axes.unicode_minus": False,
        "axes.edgecolor": AXIS, "axes.labelcolor": INK2, "axes.titlecolor": INK,
        "axes.titlesize": 14, "axes.titleweight": "bold", "axes.titlelocation": "left",
        "axes.labelsize": 12, "xtick.color": MUTED, "ytick.color": MUTED,
        "xtick.labelsize": 11, "ytick.labelsize": 11, "axes.spines.top": False,
        "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "legend.frameon": False, "legend.fontsize": 11, "text.color": INK,
    })


# ---------------------------------------------------------------- loading
def _load() -> dict:
    """Load Role A outputs and the rasters the figures need (never the validation set)."""
    if not config.METHOD_PARAMS_JSON.exists():
        raise FileNotFoundError("Run `python -m src.flood_detection` first (method_params.json missing).")
    params = json.loads(config.METHOD_PARAMS_JSON.read_text())
    p = params["parameters"]
    inp = fd.load_inputs()
    inp.pop("bands")  # raw bands are not needed; the method works on the filtered ones

    paths = {k: config.INTERMEDIATE / v for k, v in fd.FILTERED_NAMES.items()}
    if all(pth.exists() for pth in paths.values()):
        f = {}
        for k, pth in paths.items():
            with rasterio.open(pth) as src:
                a = src.read(1).astype("float32")
            a[a == config.SAR_NODATA] = np.nan
            f[k] = a
    else:  # standalone run without intermediates: recompute the filter
        raw = fd.load_inputs()["bands"]
        f = fd.filter_all(raw, inp["valid"], config.SPECKLE_WINDOW)

    with rasterio.open(config.FLOOD_MASK_TIF) as src:
        final = src.read(1) == 1
    with rasterio.open(config.FLOOD_CONFIDENCE_TIF) as src:
        conf = src.read(1)
    conf[conf == fd.MASK_NODATA] = 0

    reservoir, reservoir_interior = fd.reservoir_masks(inp["perm_water"] & inp["in_aoi"])
    valid_aoi = inp["valid"] & inp["in_aoi"]
    roads = gpd.read_file(config.ROADS).to_crs(config.CRS)
    dev = pd.read_csv(config.DEV_CHECK_CSV)
    return {
        "params": params, "f": f, "final": final, "conf": conf, "inp": inp,
        "valid_aoi": valid_aoi, "allowed": valid_aoi & ~inp["perm_water"] & ~reservoir_interior,
        "reservoir": reservoir, "reservoir_interior": reservoir_interior,
        "t_water": float(p["t_water_db"]["value"]), "otsu": float(p["t_water_db"]["otsu_value_db"]),
        "t_diff": float(p["t_diff_db"]["value"]), "t_diff_vh": float(p["t_diff_vh_db"]["value"]),
        "roads": roads,
        "dev": dev, "px_ha": fd.pixel_area_m2(inp["transform"]) / 1e4,
    }


# ---------------------------------------------------------------- 1. sensitivity
def sensitivity(d: dict) -> pd.DataFrame:
    """Flood area for T_diff x T_water combinations (OR rule, same exclusions and cleanup)."""
    f, px_ha, crop = d["f"], d["px_ha"], d["inp"]["cropland"]
    dev_pts = fd.sample_dev_points(f, d["inp"]["transform"], d["final"].shape)
    rows = []
    for off in SENS_T_WATER_OFFSETS:
        tw = round(d["otsu"] + off, 2)
        for td in SENS_T_DIFF:
            st = fd.apply_rule(f, tw, td, td, d["allowed"], config.MIN_PATCH_PX, "or")
            m = st["final"]
            ag = fd.dev_agreement(dev_pts, m)
            rows.append({"t_diff_db": td, "t_water_db": tw, "t_diff_vh_db": td, "t_water_offset_db": off,
                         "flood_ha": round(float(m.sum() * px_ha), 1),
                         "cropland_ha": round(float((m & crop).sum() * px_ha), 1),
                         "dev_agree": f"{ag['agree']}/{ag['of']}",
                         "is_chosen": bool(abs(td - d["t_diff"]) < 1e-6 and abs(tw - d["t_water"]) < 0.006)})
    df = pd.DataFrame(rows)
    config.SENSITIVITY_CSV.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(config.SENSITIVITY_CSV, index=False)
    return df


# ---------------------------------------------------------------- 2a. histograms
DEV_STYLES = {"flooded": (BLUE, "o", "flooded"), "non_flooded": (ORANGE, "s", "non-flooded"),
              "uncertain": (MUTED, "D", "uncertain")}


def _dev_strip(ax, dev: pd.DataFrame, col: str, show_labels: bool, annotate=()) -> plt.Axes:
    """Thin strip above a histogram showing the dev-point values, one row per label."""
    strip = ax.inset_axes([0, 1.03, 1, 0.2], sharex=ax)
    for y, (lab, (color, marker, _)) in zip((2, 1, 0), DEV_STYLES.items()):
        sub = dev[dev["label"] == lab]
        strip.scatter(sub[col], np.full(len(sub), y), s=60, marker=marker, color=color,
                      edgecolor="white", linewidth=1.0, zorder=5)
        for _, r in sub[sub["point_id"].isin(annotate)].iterrows():
            strip.annotate(f"{r['point_id']}: flooded, no SAR signal", (r[col], y), xytext=(8, 0),
                           textcoords="offset points", va="center", ha="left", fontsize=9.5, color=INK2)
    strip.set_ylim(-0.7, 2.7)
    strip.set_yticks([2, 1, 0])
    strip.set_yticklabels([s[2] for s in DEV_STYLES.values()] if show_labels else [], fontsize=9.5)
    strip.tick_params(axis="x", labelbottom=False, length=0)
    strip.tick_params(axis="y", length=0)
    strip.grid(axis="y", visible=False)
    for side in ("left", "bottom"):
        strip.spines[side].set_visible(False)
    strip.set_facecolor("#f6f6f4")
    strip.text(0.995, 0.06, "dev points (tuning set)", transform=strip.transAxes, ha="right", va="bottom",
               fontsize=9, color=MUTED)
    return strip


def _density(vals: np.ndarray, bins: np.ndarray) -> np.ndarray:
    h, _ = np.histogram(vals, bins=bins)
    return 100 * h / h.sum() / np.diff(bins)  # % of pixels per dB


def fig_hist_post_vv(d: dict) -> None:
    f, perm = d["f"], d["inp"]["perm_water"]
    land = f["post_vv"][d["valid_aoi"] & ~perm]
    water = f["post_vv"][d["valid_aoi"] & perm]
    bins = np.arange(-28, 2.01, 0.25)
    centers = 0.5 * (bins[1:] + bins[:-1])
    dl, dw = _density(land, bins), _density(water, bins)
    fig = plt.figure(figsize=(10.67, 6.2))
    ax = fig.add_axes([0.08, 0.12, 0.62, 0.62])
    ax.axvspan(bins[0], d["t_water"], color=BLUE, alpha=0.06, linewidth=0)
    ax.fill_between(centers, dl, step="mid", color=BLUE, alpha=0.18, linewidth=0)
    ax.step(centers, dl, where="mid", color=BLUE, linewidth=2, label="AOI without permanent water")
    ax.step(centers, dw, where="mid", color=AQUA, linewidth=1.6, label="permanent water (reference)")
    top = max(dl.max(), dw.max()) * 1.1
    ax.axvline(d["t_water"], color=INK, linestyle="--", linewidth=1.5)
    ax.text(d["t_water"] + 0.4, top * 0.93, f"Otsu threshold\nT_water = {d['t_water']:.2f} dB",
            ha="left", va="top", fontsize=11, color=INK)
    ax.text(bins[0] + 0.6, top * 0.93, "water-like:\nflood candidate", ha="left", va="top", fontsize=11,
            color=INK2)
    ax.set_xlim(bins[0], bins[-1])
    ax.set_ylim(0, top)
    ax.set_xlabel("Post-event VV backscatter, 5 May 2020 (dB, 5x5 median filtered)")
    ax.set_ylabel("% of pixels per dB")
    strip = _dev_strip(ax, d["dev"], "post_vv", True, annotate=("DEV-02",))
    strip.set_title("Post-event VV is bimodal: Otsu splits water-like from land", pad=10)
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), title="Pixels in the AOI", alignment="left")
    fl = d["dev"][d["dev"]["label"] == "flooded"]
    nf = d["dev"][d["dev"]["label"] == "non_flooded"]
    fl_sig = fl[fl["post_vv"] < d["t_water"]]
    note = (f"Dev points (5x5 median values)\n"
            f"flooded, SAR signal: {fl_sig['post_vv'].min():.1f} to {fl_sig['post_vv'].max():.1f} dB\n"
            f"non-flooded: {nf['post_vv'].min():.1f} to {nf['post_vv'].max():.1f} dB\n\n"
            f"Otsu lies inside this gap:\n"
            f"{d['t_water'] - fl_sig['post_vv'].max():.1f} dB above the brightest\nSAR-visible flooded point, "
            f"{nf['post_vv'].min() - d['t_water']:.1f} dB below the\ndarkest non-flooded point.")
    ax.text(1.02, 0.55, note, transform=ax.transAxes, va="top", ha="left", fontsize=10.5, color=INK2,
            linespacing=1.4)
    fig.savefig(config.FIGURES / "hist_post_vv.png", dpi=DPI)
    plt.close(fig)


def fig_hist_change(d: dict) -> None:
    f, perm = d["f"], d["inp"]["perm_water"]
    land = d["valid_aoi"] & ~perm
    dark = land & (f["post_vv"] < d["t_water"])
    bins = np.arange(-16, 12.01, 0.25)
    centers = 0.5 * (bins[1:] + bins[:-1])
    specs = [("d_vv", "post_vv", "pre_vv", d["t_diff"], "VV change, post - pre (dB)"),
             ("d_vh", "post_vh", "pre_vh", d["t_diff_vh"], "VH change, post - pre (dB)")]
    dens = []
    for _, post, pre, _, _ in specs:
        diff = f[post] - f[pre]
        dens.append((_density(diff[land], bins), _density(diff[dark], bins)))
    top = max(max(a.max(), b.max()) for a, b in dens) * 1.12
    fig = plt.figure(figsize=(10.67, 5.8))
    axes = [fig.add_axes([0.08, 0.2, 0.42, 0.56]), fig.add_axes([0.56, 0.2, 0.42, 0.56])]
    for k, (ax, (key, _, _, thr, xlabel), (a, b)) in enumerate(zip(axes, specs, dens)):
        ax.axvspan(bins[0], thr, color=BLUE, alpha=0.06, linewidth=0)
        ax.step(centers, a, where="mid", color=MUTED, linewidth=1.6, label="all land in the AOI")
        ax.fill_between(centers, b, step="mid", color=BLUE, alpha=0.18, linewidth=0)
        ax.step(centers, b, where="mid", color=BLUE, linewidth=2,
                label=f"dark at post date (VV < {d['t_water']:.1f} dB)")
        ax.axvline(thr, color=INK, linestyle="--", linewidth=1.5)
        ax.text(thr + 0.4, top * 0.95, f"T_diff\n{thr:.0f} dB", ha="left", va="top", fontsize=10.5)
        ax.text(bins[0] + 0.5, top * 0.95, "decrease:\ncandidate", ha="left", va="top", fontsize=10.5,
                color=INK2)
        ax.text(bins[-1] - 0.5, top * 0.95, "increase:\nnever flood", ha="right", va="top", fontsize=10.5,
                color=INK2)
        ax.set_xlim(bins[0], bins[-1])
        ax.set_ylim(0, top)
        ax.set_xlabel(xlabel)
        if k:
            ax.tick_params(labelleft=False)
        strip = _dev_strip(ax, d["dev"], key, show_labels=(k == 0))
        if k == 0:
            ax.set_ylabel("% of pixels per dB")
            strip.set_title("Directional change: only backscatter decreases can become flood", pad=10)
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=2, bbox_to_anchor=(0.5, 0.0))
    fig.savefig(config.FIGURES / "hist_change.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------- 2b. sensitivity figure
def fig_sensitivity(d: dict, df: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(10.67, 5.8))
    ramp = ["#86b6ef", "#5598e7", "#2a78d6", "#1c5cab", "#0d366b"]  # ordinal blue, T_water low->high
    for color, off in zip(ramp, SENS_T_WATER_OFFSETS):
        sub = df[df["t_water_offset_db"] == off].sort_values("t_diff_db")
        lbl = f"T_water = Otsu {off:+.0f} dB ({sub['t_water_db'].iloc[0]:.1f})" if off else \
            f"T_water = Otsu ({sub['t_water_db'].iloc[0]:.2f} dB)"
        ax.plot(sub["t_diff_db"], sub["flood_ha"] / 1000, color=color, linewidth=2.6 if off == 0 else 1.8,
                marker="o", markersize=5, label=lbl, zorder=3 if off == 0 else 2)
    ch = df[df["is_chosen"]].iloc[0]
    ax.scatter([ch["t_diff_db"]], [ch["flood_ha"] / 1000], s=160, color=ORANGE, edgecolor="white",
               linewidth=2, zorder=6, label="chosen parameters")
    near = df[(df["t_diff_db"].between(d["t_diff"] - 1.0, d["t_diff"] + 1.0)) &
              (df["t_water_offset_db"].abs() <= 1.0)]
    lo, hi = near["flood_ha"].min(), near["flood_ha"].max()
    ax.annotate(f"{ch['flood_ha']:,.0f} ha\n(±1 dB on both thresholds: {lo:,.0f} to {hi:,.0f} ha)",
                (ch["t_diff_db"], ch["flood_ha"] / 1000), xytext=(-150, -78), textcoords="offset points",
                fontsize=11, ha="left", color=INK,
                arrowprops={"arrowstyle": "-", "color": INK2, "linewidth": 1})
    ax.set_xlim(max(SENS_T_DIFF) + 0.15, min(SENS_T_DIFF) - 0.15)  # stricter thresholds to the right
    ax.set_xlabel("Change threshold T_diff (dB, applied to VV and VH)  ->  stricter")
    ax.set_ylabel("New flood area (thousand ha)")
    ax.set_title("Sensitivity: flood area under alternative thresholds", pad=12)
    ax.legend(loc="lower left", fontsize=10.5)
    ax.set_ylim(0, df["flood_ha"].max() / 1000 * 1.1)
    fig.tight_layout()
    fig.savefig(config.FIGURES / "sensitivity.png", dpi=DPI)
    plt.close(fig)


# ---------------------------------------------------------------- 2c. step carousel
def _window(transform, shape_hw, cx, cy, size_m):
    """Row/col slice and UTM extent of a square window centred on (cx, cy)."""
    res = abs(transform.a)
    half = int(round(size_m / res / 2))
    r, c = rasterio.transform.rowcol(transform, cx, cy)
    r0, c0 = max(0, r - half), max(0, c - half)
    r1, c1 = min(shape_hw[0], r0 + 2 * half), min(shape_hw[1], c0 + 2 * half)
    x0, y1 = transform * (c0, r0)
    x1, y0 = transform * (c1, r1)
    return np.s_[r0:r1, c0:c1], (x0, x1, y0, y1)


def _scalebar(ax, extent, length_m=1000.0, color=INK) -> None:
    x0, x1, y0, y1 = extent
    pad = 0.04 * (x1 - x0)
    xs, ys = x0 + pad, y0 + pad
    ax.add_patch(plt.Rectangle((xs - pad * 0.35, ys - pad * 0.45), length_m + pad * 0.7, pad * 1.55,
                               facecolor="white", alpha=0.85, edgecolor="none", zorder=7))
    ax.plot([xs, xs + length_m], [ys, ys], color=color, linewidth=3, solid_capstyle="butt", zorder=8)
    ax.text(xs + length_m / 2, ys + pad * 0.25, f"{length_m / 1000:.0f} km", ha="center", va="bottom",
            fontsize=10, color=color, zorder=8)


def _overlay(ax, mask, color, extent, alpha=1.0, z=3) -> None:
    rgba = np.zeros(mask.shape + (4,))
    rgba[mask] = matplotlib.colors.to_rgba(color, alpha)
    ax.imshow(rgba, extent=extent, interpolation="nearest", zorder=z)


def _faded(ax, arr, extent) -> None:
    ax.imshow(arr, cmap="gray", vmin=-22, vmax=-3, extent=extent, interpolation="nearest", zorder=1)
    ax.imshow(np.ones(arr.shape), cmap=ListedColormap(["white"]), alpha=0.55, extent=extent, zorder=2)


def _plot_roads(ax, roads: gpd.GeoDataFrame) -> list:
    """Drivable roads as solid yellow lines, tracks / service ways thinner."""
    drv = roads["is_drivable"].astype(bool)
    if (~drv).any():
        roads[~drv].plot(ax=ax, color=YELLOW, linewidth=0.9, alpha=0.9, zorder=6)
    if drv.any():
        roads[drv].plot(ax=ax, color=YELLOW, linewidth=2.2, zorder=6)
    return [Line2D([], [], color=YELLOW, linewidth=2.2, label="drivable road (OSM)"),
            Line2D([], [], color=YELLOW, linewidth=0.9, label="track / service way (OSM)")]


def fig_steps(d: dict) -> list[str]:
    """Six images of the same 3 x 3 km window, identical layout, for the web step carousel.

    File names (steps_1_pre, steps_2_post, steps_3_diff, steps_4_threshold, steps_5_permanent_water,
    steps_6_final) match the viewer mock, so exactly one image exists per step index.
    """
    f, inp = d["f"], d["inp"]
    sl, ext = _window(inp["transform"], d["final"].shape, *STEP_WINDOW_CENTER, STEP_WINDOW_SIZE_M)
    st = fd.apply_rule(f, d["t_water"], d["t_diff"], d["t_diff_vh"], d["allowed"], config.MIN_PATCH_PX)
    pre, post = f["pre_vv"][sl], f["post_vv"][sl]
    dvv = st["d_vv"][sl]
    raw, excl, final = st["raw"][sl], st["excluded"][sl], d["final"][sl]
    rejected = st["water_like"][sl] & ~st["decrease"][sl]
    perm = (inp["perm_water"] | d["reservoir_interior"])[sl]
    conf = d["conf"][sl]
    roads = gpd.clip(d["roads"], box(ext[0], ext[2], ext[1], ext[3]))
    small = excl & ~final
    area = lambda m: m.sum() * d["px_ha"]  # noqa: E731

    pw_line = Line2D([], [], color=AQUA, linewidth=2, label="permanent water outline")
    steps = [
        ("pre", "1  Pre-event VV, 23 April 2020",
         "Sentinel-1 backscatter, 5x5 median filtered. Dark = smooth or wet surface."),
        ("post", "2  Post-event VV, 5 May 2020",
         "Four days after the breach: open flood water is very dark (below about -15 dB)."),
        ("diff", "3  Change: post - pre (VV)",
         "Blue = backscatter decrease (new water). Red = increase (never flood)."),
        ("threshold", "4  Thresholds applied",
         f"post VV < {d['t_water']:.2f} dB (Otsu)  AND  VV or VH change < {d['t_diff']:.0f} dB"),
        ("permanent_water", "5  Permanent water removed",
         "Reservoir and ponds (JRC occurrence >= 80 % or WorldCover water) never count."),
        ("final", "6  Final new-flood mask",
         f"Patches < {config.MIN_PATCH_PX} px (0.1 ha) removed. Colour = confidence."),
    ]
    files = []
    for i, (kind, title, sub) in enumerate(steps, start=1):
        fig = plt.figure(figsize=(8, 9.4))
        ax = fig.add_axes([0.05, 0.115, 0.9, 0.766])
        ax.set_axis_off()
        if kind in ("pre", "post", "diff"):
            if kind == "diff":
                im = ax.imshow(dvv, cmap=DIVERGING, vmin=-10, vmax=10, extent=ext,
                               interpolation="nearest", zorder=1)
            else:
                im = ax.imshow(pre if kind == "pre" else post, cmap="gray", vmin=-22, vmax=-3,
                               extent=ext, interpolation="nearest", zorder=1)
            ax.contour(perm.astype(float), levels=[0.5], colors=[AQUA], linewidths=1.4, extent=ext,
                       origin="upper", zorder=5)
            cax = fig.add_axes([0.27, 0.08, 0.5, 0.014])
            cb = fig.colorbar(im, cax=cax, orientation="horizontal")
            cb.outline.set_visible(False)
            cb.ax.tick_params(labelsize=10, length=2)
            if kind == "diff":
                cb.ax.axvline(d["t_diff"], color=INK, linewidth=2)
                fig.text(0.26, 0.087, "VV change (dB)", ha="right", va="center", fontsize=10.5, color=INK2)
                fig.text(0.78, 0.087, f"| = T_diff {d['t_diff']:.0f} dB", ha="left", va="center",
                         fontsize=10.5, color=INK2)
            else:
                fig.text(0.26, 0.087, "VV (dB)", ha="right", va="center", fontsize=10.5, color=INK2)
            handles = [pw_line] + _plot_roads(ax, roads)
            legend_y, ncol = 0.025, 3
        elif kind == "threshold":
            _faded(ax, post, ext)
            _overlay(ax, rejected, ORANGE, ext, alpha=0.8)
            _overlay(ax, raw, BLUE, ext)
            handles = [Patch(color=BLUE, label=f"candidate: dark AND decreased ({area(raw):,.0f} ha)"),
                       Patch(color=ORANGE, alpha=0.8,
                             label=f"dark but no decrease: rejected ({area(rejected):,.0f} ha)")]
            handles += _plot_roads(ax, roads)
            legend_y, ncol = 0.06, 2
        elif kind == "permanent_water":
            _faded(ax, post, ext)
            _overlay(ax, perm & ~raw, AQUA, ext, alpha=0.5)
            _overlay(ax, excl, BLUE, ext)
            _overlay(ax, raw & perm, RED, ext)
            handles = [Patch(color=BLUE, label=f"kept candidate ({area(excl):,.0f} ha)"),
                       Patch(color=RED, label=f"removed: inside permanent water ({area(raw & perm):,.0f} ha)"),
                       Patch(color=AQUA, alpha=0.5, label="permanent water")]
            handles += _plot_roads(ax, roads)
            legend_y, ncol = 0.06, 2
        else:
            _faded(ax, post, ext)
            _overlay(ax, perm, AQUA, ext, alpha=0.5)
            _overlay(ax, small, RED, ext)
            for lvl, color in zip((1, 2, 3), CONF_COLORS):
                _overlay(ax, conf == lvl, color, ext)
            handles = [Patch(color=c, label=f"{n} confidence ({area(conf == v):,.0f} ha)")
                       for v, n, c in zip((3, 2, 1), ("high", "medium", "low"), CONF_COLORS[::-1])]
            handles += [Patch(color=RED, label=f"removed small patch ({area(small):,.1f} ha)"),
                        Patch(color=AQUA, alpha=0.5, label="permanent water")]
            handles += _plot_roads(ax, roads)[:1]
            legend_y, ncol = 0.06, 2
        ax.set_xlim(ext[0], ext[1])
        ax.set_ylim(ext[2], ext[3])
        _scalebar(ax, ext)
        fig.text(0.05, 0.975, title, fontsize=19, fontweight="bold", color=INK, va="top")
        fig.text(0.05, 0.928, sub, fontsize=12, color=INK2, va="top")
        fig.legend(handles=handles, loc="center", ncol=ncol, bbox_to_anchor=(0.5, legend_y),
                   fontsize=10.5, handlelength=1.6, columnspacing=1.4)
        name = f"steps_{i}_{kind}.png"
        fig.savefig(config.FIGURES / name, dpi=DPI)
        plt.close(fig)
        files.append(name)

    # overview: the six images in a 2 x 3 grid (for slides)
    imgs = [plt.imread(config.FIGURES / n) for n in files]
    h, w = imgs[0].shape[:2]
    head_in = 0.6
    fig = plt.figure(figsize=(16, 16 * (2 * h) / (3 * w) + head_in))
    top = 1 - head_in / fig.get_figheight()
    for k, img in enumerate(imgs):
        r, c = divmod(k, 3)
        ax = fig.add_axes([c / 3, top - (r + 1) * top / 2, 1 / 3, top / 2])
        ax.imshow(img)
        ax.set_axis_off()
    fig.text(0.012, 1 - 0.15 / fig.get_figheight(), "How the new-flood boundary is identified: "
             "six steps on one 3 x 3 km window (north-eastern flood front)", fontsize=17,
             fontweight="bold", va="top")
    fig.savefig(config.FIGURES / "steps_overview.png", dpi=100)
    plt.close(fig)
    return files + ["steps_overview.png"]


# ---------------------------------------------------------------- 2d. drawdown check
def fig_drawdown(d: dict) -> None:
    f, inp = d["f"], d["inp"]
    res = d["reservoir"]
    if not res.any():
        return
    t = inp["transform"]
    rr, cc = np.where(res)
    m = int(DRAWDOWN_MARGIN_M / abs(t.a))
    r0, r1 = max(0, rr.min() - m), min(res.shape[0], rr.max() + 1 + m)
    c0, c1 = max(0, cc.min() - m), min(res.shape[1], cc.max() + 1 + m)
    sl = np.s_[r0:r1, c0:c1]
    x0, y1 = t * (c0, r0)
    x1, y0 = t * (c1, r1)
    ext = (x0, x1, y0, y1)
    dvv_full = f["post_vv"] - f["pre_vv"]
    dvh_full = f["post_vh"] - f["pre_vh"]
    dist = ndi.distance_transform_edt(~res) * abs(t.a)
    ring_full = (dist > 0) & (dist <= fd.RESERVOIR_RING_M) & d["valid_aoi"] & ~inp["perm_water"]
    decrease = (dvv_full < d["t_diff"]) | (dvh_full < d["t_diff_vh"])
    abs_rule = (f["post_vv"] < d["t_water"]) & ((np.abs(dvv_full) > abs(d["t_diff"])) |
                                                (np.abs(dvh_full) > abs(d["t_diff_vh"])))
    increase_only = abs_rule & ~decrease
    final = d["final"]
    dd = d["params"]["drawdown_check"]
    ins, ring = dd["inside_reservoir"], dd[f"reservoir_ring_0_{fd.RESERVOIR_RING_M}m"]

    fig_w, fig_h = 14.0, 9.0
    map_w = 0.47
    map_h = min(0.42, map_w * fig_w * (r1 - r0) / (c1 - c0) / fig_h)   # keep the map aspect exact
    map_y = 0.835 - map_h
    fig = plt.figure(figsize=(fig_w, fig_h))
    ax1 = fig.add_axes([0.02, map_y, map_w, map_h])
    ax2 = fig.add_axes([0.51, map_y, map_w, map_h])
    ax3 = fig.add_axes([0.07, 0.08, 0.44, min(0.32, map_y - 0.2)])

    im = ax1.imshow(dvv_full[sl], cmap=DIVERGING, vmin=-10, vmax=10, extent=ext, interpolation="nearest")
    _faded(ax2, f["post_vv"][sl], ext)
    _overlay(ax2, increase_only[sl], RED, ext, alpha=0.9)
    _overlay(ax2, final[sl], BLUE, ext)
    for ax in (ax1, ax2):
        ax.contour(res[sl].astype(float), levels=[0.5], colors=[INK], linewidths=1.3, extent=ext,
                   origin="upper", zorder=5)
        ax.contour(ring_full[sl].astype(float), levels=[0.5], colors=[INK2], linewidths=0.9,
                   linestyles="--", extent=ext, origin="upper", zorder=5)
        ax.set_axis_off()
        ax.set_xlim(ext[0], ext[1])
        ax.set_ylim(ext[2], ext[3])
        _scalebar(ax, ext)
    ax1.set_title("a  VV change: the drained reservoir and its margins brighten", fontsize=13)
    ax2.set_title("b  abs() rule vs the directional rule used here", fontsize=13)
    cax = fig.add_axes([0.12, map_y - 0.04, 0.28, 0.012])
    cb = fig.colorbar(im, cax=cax, orientation="horizontal")
    cb.outline.set_visible(False)
    cb.ax.tick_params(labelsize=9.5, length=2)
    cb.ax.axvline(d["t_diff"], color=INK, linewidth=2)
    fig.text(0.255, map_y - 0.07, "VV change (dB): blue = darker, red = brighter;  | = T_diff", ha="center",
             va="top", fontsize=10, color=INK2)
    ax2.legend(handles=[Patch(color=RED, label="flagged only by abs(change): increases"),
                        Patch(color=BLUE, label="new flood, directional rule"),
                        Line2D([], [], color=INK, label="reservoir (permanent water)"),
                        Line2D([], [], color=INK2, linestyle="--", label=f"{fd.RESERVOIR_RING_M} m ring")],
               loc="upper center", bbox_to_anchor=(0.5, -0.02), ncol=2, fontsize=10)

    bins = np.arange(-14, 16.01, 0.5)
    centers = 0.5 * (bins[1:] + bins[:-1])
    land = d["valid_aoi"] & ~inp["perm_water"]
    top = 0
    for msk, color, lbl in [(land, MUTED, "all land in the AOI"), (res & d["valid_aoi"], INK, "inside reservoir"),
                            (ring_full, ORANGE, f"reservoir ring 0-{fd.RESERVOIR_RING_M} m")]:
        dens = _density(dvv_full[msk], bins)
        top = max(top, dens.max())
        ax3.step(centers, dens, where="mid", color=color, linewidth=2, label=lbl)
    ax3.axvspan(bins[0], d["t_diff"], color=BLUE, alpha=0.07, linewidth=0)
    ax3.axvline(d["t_diff"], color=INK, linestyle="--", linewidth=1.4)
    ax3.text(d["t_diff"] - 0.4, top * 1.1, f"T_diff {d['t_diff']:.0f} dB", ha="right", va="top", fontsize=10)
    ax3.set_ylim(0, top * 1.15)
    ax3.set_xlim(bins[0], bins[-1])
    ax3.set_xlabel("VV change, post - pre (dB)")
    ax3.set_ylabel("% of pixels per dB")
    ax3.set_title("c  Distribution of VV change", fontsize=13)
    ax3.legend(loc="upper left", bbox_to_anchor=(1.01, 1.0), fontsize=10)

    lines = [
        ("Inside the reservoir", f"median change {ins['d_vv_median_db']:+.1f} dB; "
         f"{100 * ins['share_increase_gt_3db']:.0f}% of pixels brighter by > 3 dB, "
         f"{100 * ins['share_decrease_lt_minus3db']:.1f}% darker by > 3 dB"),
        (f"0-{fd.RESERVOIR_RING_M} m ring", f"median change {ring['d_vv_median_db']:+.1f} dB; "
         f"{ring['flood_ha']:.1f} ha mapped as flood, all of it a decrease"),
        ("abs() counterfactual", f"{dd['abs_rule_counterfactual_ha_reservoir_and_ring']:,.0f} ha would be flagged "
         f"in reservoir + ring, {dd['increase_only_pixels_rejected_by_directional_rule_ha_reservoir_and_ring']:,.0f} ha "
         "of it backscatter increase"),
        ("Guarantee", f"flood pixels inside permanent water: {dd['flood_px_inside_permanent_water']}; "
         f"flood pixels without a decrease: {dd['flood_px_with_no_decrease']}"),
    ]
    y = map_y - 0.13
    fig.text(0.70, y + 0.015, "Key numbers", fontsize=13, fontweight="bold", va="bottom")
    for head, body in lines:
        fig.text(0.70, y, head, fontsize=10.5, fontweight="bold", color=INK, va="top")
        wrapped = "\n".join(_wrap(body, 56))
        fig.text(0.70, y - 0.024, wrapped, fontsize=10.5, color=INK2, va="top", linespacing=1.25)
        y -= 0.024 + 0.0205 * (wrapped.count("\n") + 1) + 0.016
    fig.text(0.02, 0.975, "Drawdown check: the reservoir level drop is never counted as new flood",
             fontsize=18, fontweight="bold", va="top")
    fig.text(0.02, 0.937, "Sardoba reservoir (southern edge of the AOI). Water receding after the breach "
             "raises backscatter; the rule only accepts decreases and masks permanent water.",
             fontsize=11.5, color=INK2, va="top")
    fig.savefig(config.FIGURES / "drawdown_check.png", dpi=120)
    plt.close(fig)


def _wrap(text: str, width: int) -> list[str]:
    return textwrap.wrap(text, width)


# ---------------------------------------------------------------- main
def run() -> pd.DataFrame:
    t0 = time.time()
    _style()
    config.FIGURES.mkdir(parents=True, exist_ok=True)
    d = _load()
    df = sensitivity(d)
    chosen = df[df["is_chosen"]]
    flood_ha = d["params"]["results"]["flood_area_ha"]
    if len(chosen) != 1 or abs(float(chosen["flood_ha"].iloc[0]) - flood_ha) > 0.2:
        raise RuntimeError("sensitivity run at the chosen thresholds does not reproduce the flood mask")
    fig_hist_post_vv(d)
    fig_hist_change(d)
    fig_sensitivity(d, df)
    step_files = fig_steps(d)
    fig_drawdown(d)

    near = df[df["t_diff_db"].between(d["t_diff"] - 1.0, d["t_diff"] + 1.0) & (df["t_water_offset_db"].abs() <= 1)]
    print(f"[analysis] sensitivity: {len(df)} combinations, flood area {df['flood_ha'].min():,.0f} to "
          f"{df['flood_ha'].max():,.0f} ha over the full grid; {near['flood_ha'].min():,.0f} to "
          f"{near['flood_ha'].max():,.0f} ha within ±1 dB of both chosen thresholds "
          f"(chosen {flood_ha:,.0f} ha)")
    print(f"[analysis] dev agreement across grid: {df['dev_agree'].value_counts().to_dict()}")
    print(f"[analysis] figures -> {config.FIGURES}: hist_post_vv, hist_change, sensitivity, "
          f"{', '.join(n[:-4] for n in step_files)}, drawdown_check ({time.time() - t0:.1f} s)")
    return df


if __name__ == "__main__":
    run()
