"""
FloodGuard — Photoreal Blender 4.0 scene builder
Uzspace Hackathon — Challenge 1: Sardoba Dam Breach Flood Impact Analysis

What it builds (1 Blender unit = 1 km, EPSG:32642 AOI centred on the origin):
  * 01_Terrain        — official AOI albedo/heightmap inside the 87,612.54 ha pilot boundary,
                        plus an ILLUSTRATIVE context landscape outside it (procedural fields,
                        canals, villages, steppe and distant ranges) out to a ~150 km horizon.
  * 02_Reservoir_Water — perfectly flat, level water bodies (Sardoba Reservoir, ponds) from the
                        permanent-water mask; the reservoir continues south of the AOI cut-line.
  * 03_Flood_Water_5May — smooth, mirror-like flood sheet from the 5 May 2020 Sentinel-1 extent.
  * Buildings (7,195), trees (1,494), outside-flood / potentially exposed roads and the AOI outline live in the
    "Analysis_Overlays" collection so they can be hidden with one click for a clean render.
  * Camera_Hero_Still (active) for stills + Camera_Rescue_Heli with a 240-frame fly-over.

Run:  blender -b --python build_blender_scene.py
Outputs: sardoba_3d_diorama.blend (all textures packed) and textures/context_albedo.png
Only data already exported by scripts/export_3d_assets.js is used — no numbers are invented.
"""

import json
import math
import os
from collections import deque

import bpy
import numpy as np

SIM_DIR = os.path.dirname(os.path.abspath(__file__))
TEX_DIR = os.path.join(SIM_DIR, "textures")
JSON_PATH = os.path.join(SIM_DIR, "scene_instances.json")
BLEND_OUT = os.path.join(SIM_DIR, "sardoba_3d_diorama.blend")
CTX_PNG = os.path.join(TEX_DIR, "context_albedo.png")

with open(JSON_PATH, "r", encoding="utf-8") as f:
    DATA = json.load(f)

SW = float(DATA["sceneWidthKm"])
SH = float(DATA["sceneHeightKm"])
H_SCALE = float(DATA["heightScale"])
rng_seed = 7

# ----------------------------------------------------------------------------
# Fresh scene
# ----------------------------------------------------------------------------
bpy.ops.wm.read_factory_settings(use_empty=False)
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
scene = bpy.context.scene
scene.frame_start, scene.frame_end = 1, 240
scene.render.fps = 24
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
scene.unit_settings.system = "NONE"


def load_img(name, non_color=False):
    img = bpy.data.images.load(os.path.join(TEX_DIR, name), check_existing=True)
    if non_color:
        img.colorspace_settings.name = "Non-Color"
    return img


def img_array(img, channels=4):
    """Pixels as float32 array [H, W, C]; row 0 = bottom (south)."""
    w, h = img.size
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    return buf.reshape(h, w, 4)[:, :, :channels]


img_albedo = load_img("terrain_albedo.png")
img_height = load_img("heightmap.png", True)
img_perm = load_img("perm_water_mask.png", True)
img_flood = load_img("flood_smooth.png", True)

ALB = img_array(img_albedo, 3)          # sRGB-encoded values as stored in the PNG
HM = img_array(img_height, 1)[:, :, 0] * H_SCALE
PERM = img_array(img_perm, 1)[:, :, 0]
FLOOD = img_array(img_flood, 1)[:, :, 0]
AH, AW = ALB.shape[:2]
HH, HW = HM.shape


# ----------------------------------------------------------------------------
# Vectorised noise helpers
# ----------------------------------------------------------------------------
def vhash(a, b):
    h = np.sin(a * 127.1 + b * 311.7) * 43758.5453
    return h - np.floor(h)


def vnoise(x, y):
    i, j = np.floor(x), np.floor(y)
    fx, fy = x - i, y - j
    sx, sy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
    a, b = vhash(i, j), vhash(i + 1, j)
    c, d = vhash(i, j + 1), vhash(i + 1, j + 1)
    return a + (b - a) * sx + (c - a) * sy + (a - b - c + d) * sx * sy


def fbm(x, y):
    return (vnoise(x, y) * 0.5 + vnoise(x * 2.03, y * 2.03) * 0.25 +
            vnoise(x * 4.1, y * 4.1) * 0.125 + vnoise(x * 8.3, y * 8.3) * 0.0625)


def ridged(x, y):
    s, amp, f = 0.0, 0.55, 1.0
    for _ in range(5):
        r = 1.0 - np.abs(2.0 * vnoise(x * f, y * f) - 1.0)
        s = s + r * r * amp
        f *= 2.07
        amp *= 0.5
    return s


def smooth01(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3 - 2 * t)


def sample_bilinear(arr, u, v):
    """arr row 0 = south; u,v in [0,1] (clamped)."""
    h, w = arr.shape[:2]
    fx = np.clip(u, 0, 1) * (w - 1)
    fy = np.clip(v, 0, 1) * (h - 1)
    x0 = np.floor(fx).astype(np.int64)
    y0 = np.floor(fy).astype(np.int64)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    tx, ty = fx - x0, fy - y0
    if arr.ndim == 3:
        tx, ty = tx[..., None], ty[..., None]
    return ((arr[y0, x0] * (1 - tx) + arr[y0, x1] * tx) * (1 - ty) +
            (arr[y1, x0] * (1 - tx) + arr[y1, x1] * tx) * ty)


def box_blur(a, r):
    if r <= 0:
        return a
    p = np.pad(a, r, mode="edge")
    c = np.cumsum(np.cumsum(p, 0), 1)
    c = np.pad(c, ((1, 0), (1, 0)))
    k = 2 * r + 1
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


# coarse blurred heightmap for extending the plain smoothly beyond the AOI
BG = 24
BLUR = np.zeros((BG, BG), dtype=np.float64)
for j in range(BG):
    for i in range(BG):
        BLUR[j, i] = HM[j * HH // BG:(j + 1) * HH // BG, i * HW // BG:(i + 1) * HW // BG].mean()


def height_ext(u, v):
    """Height (km, exaggerated like the web view) + mountain part, for any u,v."""
    h_edge = sample_bilinear(HM, u, v)
    ox = np.maximum(0, np.maximum(-u, u - 1)) * SW
    oy = np.maximum(0, np.maximum(-v, v - 1)) * SH
    d = np.hypot(ox, oy)
    x, y = (u - 0.5) * SW, (v - 0.5) * SH
    t = smooth01(0, 3.5, d)
    h = h_edge * (1 - t) + sample_bilinear(BLUR, u, v) * t
    h = h + (fbm(x * 0.07 + 11, y * 0.07 + 5) - 0.5) * 0.55 * smooth01(4, 16, d)
    warp = (vnoise(x * 0.025, y * 0.025) - 0.5) * 34
    m_s = smooth01(42, 92, -y + warp)
    m_ne = smooth01(58, 108, x * 0.62 + y * 0.78 + warp)
    mask = np.maximum(m_s, m_ne * 0.85)
    mtn = mask * ridged(x * 0.045 + 3.7, y * 0.045 + 1.3) * 4.6
    inside = (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
    h = np.where(inside, h_edge, h + mtn)
    mtn = np.where(inside, 0.0, mtn)
    return h, mtn, d


# ----------------------------------------------------------------------------
# 1. Illustrative context albedo outside the AOI (baked once to a 4096² texture)
# ----------------------------------------------------------------------------
CU0, CU1 = -2.0, 3.0      # texture covers u,v in [-2, 3]  (~145 x 151 km, ~35 m / px)
CTX_RES = 4096
PAL = np.array([
    [0.45, 0.60, 0.34], [0.53, 0.66, 0.41], [0.46, 0.65, 0.36], [0.38, 0.55, 0.30],
    [0.60, 0.65, 0.46], [0.71, 0.69, 0.55], [0.63, 0.60, 0.47]], dtype=np.float64)
PAL_EDGES = np.array([0.34, 0.50, 0.62, 0.70, 0.80, 0.92])


def pal(hv):
    return PAL[np.searchsorted(PAL_EDGES, hv)]


def mix(a, b, t):
    if np.ndim(t) == np.ndim(a) - 1:
        t = t[..., None]
    return a * (1 - t) + b * t


def context_block(u, v):
    x, y = (u - 0.5) * SW, (v - 0.5) * SH
    A = 0.36
    qx, qy = math.cos(A) * x - math.sin(A) * y, math.sin(A) * x + math.cos(A) * y
    bsx, bsy = 2.1, 1.4
    bx, by = np.floor(qx / bsx), np.floor(qy / bsy)
    bfx, bfy = qx - bx * bsx, qy - by * bsy
    alt = (vhash(bx + 3.1, by + 3.1) > 0.80).astype(np.float64)
    sw = 0.10 + 0.14 * vhash(bx + 7.3, by + 7.3)
    coord = bfx * (1 - alt) + bfy * alt
    sid = np.floor(coord / sw)
    sf = coord - sid * sw
    hc = vhash(bx * 17.13 + sid, by * 17.13 + alt * 5.0)
    col = pal(hc)
    alx = qx * (1 - alt) + qy * alt
    aly = qy * (1 - alt) + qx * alt
    tex = vnoise(alx * 85.0 + hc * 40, aly * 5.0) * 0.5 + vnoise(qx * 7.0 + hc * 13, qy * 7.0) * 0.5
    col = col * (0.90 + 0.18 * tex)[..., None]
    edge = np.minimum(sf, sw - sf)
    col = mix(col, np.array([0.70, 0.68, 0.55]), (1 - smooth01(0.004, 0.012, edge)) * 0.5)
    be = np.minimum(np.minimum(bfx, bsx - bfx), np.minimum(bfy, bsy - bfy))
    RW = 0.022
    belt = (vhash(bx + 11, by + 11) > 0.45) * (1 - smooth01(RW + 0.012, RW + 0.032, be)) * (be > RW)
    col = mix(col, np.array([0.24, 0.40, 0.21]), belt * 0.85)
    col = mix(col, np.array([0.74, 0.70, 0.58]), 1 - smooth01(RW * 0.6, RW, be))
    cy = np.abs(((qy / 6.3 + 0.37) % 1.0) - 0.5) * 6.3
    canal = 1 - smooth01(0.014, 0.026, cy)
    cbelt = (1 - smooth01(0.026, 0.060, cy)) * (1 - canal)
    col = mix(col, np.array([0.26, 0.42, 0.23]), cbelt * 0.65)
    col = mix(col, np.array([0.20, 0.40, 0.42]), canal * 0.9)
    rx = np.abs(((qx / 5.6 + 0.21) % 1.0) - 0.5) * 5.6
    col = mix(col, np.array([0.62, 0.61, 0.57]), 1 - smooth01(0.018, 0.032, rx))
    vn = vnoise(x * 0.30 + 13, y * 0.30 + 13) * 0.65 + vnoise(x * 0.95 + 4, y * 0.95 + 4) * 0.35
    vil = smooth01(0.70, 0.75, vn) * 0.85
    hx, hy = np.floor(qx * 24), np.floor(qy * 24)
    fx, fy = qx * 24 - hx, qy * 24 - hy
    house = (vhash(hx, hy) > 0.45) * (fx > 0.2) * (fx < 0.8) * (fy > 0.2) * (fy < 0.8)
    vcol = mix(np.broadcast_to(np.array([0.60, 0.60, 0.53]), col.shape), np.array([0.76, 0.72, 0.66]), house * 0.6)
    garden = vnoise(x * 9.0, y * 9.0) > 0.5
    vcol = mix(vcol, np.array([0.30, 0.46, 0.25]), garden * 0.65)
    col = mix(col, vcol, vil)
    r = np.hypot(x, y)
    st = smooth01(34, 78, r + (vnoise(x * 0.05, y * 0.05) - 0.5) * 30)
    steppe = mix(np.broadcast_to(np.array([0.73, 0.67, 0.52]), col.shape), np.array([0.63, 0.59, 0.46]),
                 vnoise(x * 0.4, y * 0.4)) * (0.94 + 0.10 * vnoise(x * 3, y * 3))[..., None]
    col = mix(col, steppe, st)

    # near the AOI edge: continue the real fields (mirrored) and fade into the context
    mu = 1 - np.abs((u % 2.0) - 1)
    mv = 1 - np.abs((v % 2.0) - 1)
    mir = ALB[np.clip(np.rint(mv * (AH - 1)).astype(np.int64), 0, AH - 1),
              np.clip(np.rint(mu * (AW - 1)).astype(np.int64), 0, AW - 1)].astype(np.float64)
    ox = np.maximum(0, np.maximum(-u, u - 1)) * SW
    oy = np.maximum(0, np.maximum(-v, v - 1)) * SH
    d_out = np.hypot(ox, oy)
    w = smooth01(0.0, 1.2, d_out + (vnoise(x * 1.3, y * 1.3) - 0.5) * 0.7)
    col = mix(mir, col, w)

    # tan dam embankment where the Sardoba Reservoir continues south of the AOI cut-line
    pe = sample_bilinear(PERM[:1, :], u, np.zeros_like(u)) > 0.5
    dy = -v * SH
    dam = pe & (v < 0) & (dy > 4.25) & (dy < 4.42)
    col[dam] = [0.76, 0.72, 0.62]
    lum = (col * np.array([0.3, 0.59, 0.11])).sum(-1, keepdims=True)
    col = col * 0.94 + lum * 0.06
    return np.clip(col, 0, 1)


print("Baking context albedo ...")
ctx = np.zeros((CTX_RES, CTX_RES, 4), dtype=np.float32)
ctx[..., 3] = 1.0
us_c = CU0 + (np.arange(CTX_RES) + 0.5) / CTX_RES * (CU1 - CU0)
for r0 in range(0, CTX_RES, 128):
    vs_c = CU0 + (np.arange(r0, r0 + 128) + 0.5) / CTX_RES * (CU1 - CU0)
    U, V = np.meshgrid(us_c, vs_c)
    ctx[r0:r0 + 128, :, :3] = context_block(U, V)
img_ctx = bpy.data.images.new("context_albedo", CTX_RES, CTX_RES, alpha=False)
img_ctx.pixels.foreach_set(ctx.ravel())
img_ctx.filepath_raw = CTX_PNG
img_ctx.file_format = "PNG"
img_ctx.save()
del ctx

# ----------------------------------------------------------------------------
# 2. Terrain mesh — dense over the AOI, coarser to a ~150 km round horizon
# ----------------------------------------------------------------------------
print("Building terrain ...")
N, A_IN, HI, R_OUT = 440, 0.75, 0.62, 4.5
s = np.linspace(-1, 1, N + 1)
a_s = np.abs(s)
axis = 0.5 + np.sign(s) * np.where(a_s <= A_IN, a_s / A_IN * HI, HI + ((a_s - A_IN) / (1 - A_IN)) ** 2 * R_OUT)
UU, VV = np.meshgrid(axis, axis)
HZ, MTN, DOUT = height_ext(UU, VV)
XX, YY = (UU - 0.5) * SW, (VV - 0.5) * SH
verts = np.stack([XX, YY, HZ], -1).reshape(-1, 3)
NV = N + 1
ii, jj = np.meshgrid(np.arange(N), np.arange(N))
a0 = (jj * NV + ii).ravel()
faces = np.stack([a0, a0 + 1, a0 + NV + 1, a0 + NV], -1)

t_mesh = bpy.data.meshes.new("Terrain_Mesh")
t_mesh.from_pydata(verts.tolist(), [], faces.tolist())
t_mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), dtype=bool))
uv_layer = t_mesh.uv_layers.new(name="UVMap")
loop_vi = np.empty(len(t_mesh.loops), dtype=np.int64)
t_mesh.loops.foreach_get("vertex_index", loop_vi)
uv_v = np.stack([UU.ravel(), VV.ravel()], -1)
uv_layer.data.foreach_set("uv", uv_v[loop_vi].ravel().astype(np.float32))
inside = ((UU >= 0) & (UU <= 1) & (VV >= 0) & (VV <= 1)).astype(np.float32).ravel()
for name, vals in (("aoi_inside", inside), ("mtn", MTN.ravel()), ("r_km", np.hypot(XX, YY).ravel())):
    at = t_mesh.attributes.new(name, "FLOAT", "POINT")
    at.data.foreach_set("value", vals.astype(np.float32))
t_mesh.update()

# ----------------------------------------------------------------------------
# 3. Terrain material
# ----------------------------------------------------------------------------
HAZE = (0.74, 0.81, 0.90, 1.0)


def new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.node_tree.nodes.clear()
    return m, m.node_tree.nodes, m.node_tree.links


mat_t, tn, tl = new_mat("Mat_Terrain")
t_out = tn.new("ShaderNodeOutputMaterial")
t_bsdf = tn.new("ShaderNodeBsdfPrincipled")
t_bsdf.inputs["Roughness"].default_value = 0.92
t_uv = tn.new("ShaderNodeUVMap")
t_uv.uv_map = "UVMap"


def tex_node(img, vector, interp="Linear", ext="EXTEND"):
    t = tn.new("ShaderNodeTexImage")
    t.image = img
    t.extension = ext
    t.interpolation = interp
    tl.new(vector, t.inputs["Vector"])
    return t


def attr(name):
    a = tn.new("ShaderNodeAttribute")
    a.attribute_name = name
    return a.outputs["Fac"]


def mathn(op, a, b=None, clamp=False):
    m = tn.new("ShaderNodeMath")
    m.operation = op
    m.use_clamp = clamp
    for k, val in enumerate((a, b)):
        if val is None:
            continue
        if isinstance(val, (int, float)):
            m.inputs[k].default_value = val
        else:
            tl.new(val, m.inputs[k])
    return m.outputs[0]


def maprange(val, fmin, fmax, tmin=0.0, tmax=1.0, smooth=True):
    m = tn.new("ShaderNodeMapRange")
    if smooth:
        m.interpolation_type = "SMOOTHSTEP"
    m.inputs["From Min"].default_value = fmin
    m.inputs["From Max"].default_value = fmax
    m.inputs["To Min"].default_value = tmin
    m.inputs["To Max"].default_value = tmax
    tl.new(val, m.inputs["Value"])
    return m.outputs["Result"]


def mixrgb(fac, c1, c2, blend="MIX"):
    m = tn.new("ShaderNodeMix")
    m.data_type = "RGBA"
    m.blend_type = blend
    if isinstance(fac, (int, float)):
        m.inputs[0].default_value = fac
    else:
        tl.new(fac, m.inputs[0])
    for sock, c in ((m.inputs[6], c1), (m.inputs[7], c2)):
        if isinstance(c, tuple):
            sock.default_value = c
        else:
            tl.new(c, sock)
    return m.outputs[2]


tex_alb = tex_node(img_albedo, t_uv.outputs["UV"], "Cubic")
tex_fl_t = tex_node(img_flood, t_uv.outputs["UV"])
# wet, darker soil around the 5 May flood margins (inside AOI only)
wet = maprange(tex_fl_t.outputs["Color"], 0.05, 0.6, 1.0, 0.68)
alb_wet = mixrgb(1.0, tex_alb.outputs["Color"], wet, "MULTIPLY")

map_ctx = tn.new("ShaderNodeMapping")
map_ctx.inputs["Location"].default_value = (-CU0 / (CU1 - CU0), -CU0 / (CU1 - CU0), 0)
map_ctx.inputs["Scale"].default_value = (1 / (CU1 - CU0), 1 / (CU1 - CU0), 1)
tl.new(t_uv.outputs["UV"], map_ctx.inputs["Vector"])
tex_ctx = tex_node(img_ctx, map_ctx.outputs["Vector"], "Cubic")

# far steppe beyond the baked texture
geo = tn.new("ShaderNodeNewGeometry")
nz_far = tn.new("ShaderNodeTexNoise")
nz_far.inputs["Scale"].default_value = 0.08
nz_far.inputs["Detail"].default_value = 6.0
tl.new(geo.outputs["Position"], nz_far.inputs["Vector"])
far_col = mixrgb(nz_far.outputs["Fac"], (0.70, 0.64, 0.50, 1), (0.60, 0.56, 0.44, 1))
r_km = attr("r_km")
ctx_far = mixrgb(maprange(r_km, 60.0, 72.0), tex_ctx.outputs["Color"], far_col)

# mountain rock + snow (driven by the 'mtn' attribute)
mtn = attr("mtn")
nz_rock = tn.new("ShaderNodeTexNoise")
nz_rock.inputs["Scale"].default_value = 0.6
nz_rock.inputs["Detail"].default_value = 8.0
tl.new(geo.outputs["Position"], nz_rock.inputs["Vector"])
rock = mixrgb(nz_rock.outputs["Fac"], (0.55, 0.49, 0.41, 1), (0.42, 0.39, 0.35, 1))
land_out = mixrgb(maprange(mtn, 0.05, 0.7), ctx_far, rock)
snow_line = mathn("ADD", mtn, mathn("MULTIPLY", nz_rock.outputs["Fac"], 0.6))
snow = maprange(snow_line, 2.6, 3.2)
land_out = mixrgb(snow, land_out, (0.93, 0.95, 0.98, 1))

inside_attr = attr("aoi_inside")
base_col = mixrgb(maprange(inside_attr, 0.45, 0.55), land_out, alb_wet)
tl.new(base_col, t_bsdf.inputs["Base Color"])

# micro-relief bump so fields read at grazing angles
nz_bump = tn.new("ShaderNodeTexNoise")
nz_bump.inputs["Scale"].default_value = 60.0
nz_bump.inputs["Detail"].default_value = 4.0
tl.new(geo.outputs["Position"], nz_bump.inputs["Vector"])
bump = tn.new("ShaderNodeBump")
bump.inputs["Strength"].default_value = 0.08
bump.inputs["Distance"].default_value = 0.002
tl.new(nz_bump.outputs["Fac"], bump.inputs["Height"])
tl.new(bump.outputs["Normal"], t_bsdf.inputs["Normal"])

# aerial perspective (distance haze) — mixes towards the horizon colour
cam_d = tn.new("ShaderNodeCameraData")
haze_fac = maprange(cam_d.outputs["View Distance"], 22.0, 175.0, 0.0, 0.92)
haze_em = tn.new("ShaderNodeEmission")
haze_em.inputs["Color"].default_value = HAZE
haze_em.inputs["Strength"].default_value = 1.0
t_mix = tn.new("ShaderNodeMixShader")
tl.new(haze_fac, t_mix.inputs["Fac"])
tl.new(t_bsdf.outputs["BSDF"], t_mix.inputs[1])
tl.new(haze_em.outputs["Emission"], t_mix.inputs[2])
tl.new(t_mix.outputs["Shader"], t_out.inputs["Surface"])

t_obj = bpy.data.objects.new("01_Terrain", t_mesh)
t_obj.data.materials.append(mat_t)
scene.collection.objects.link(t_obj)

# ----------------------------------------------------------------------------
# 4. Flat, realistic water
# ----------------------------------------------------------------------------
print("Building water ...")
DS = 2
CW, CH = (HW - 1) // DS, (HH - 1) // DS          # cells ~40 m


def cells(arr):
    a = arr[:CH * DS, :CW * DS]
    return a.reshape(CH, DS, CW, DS).mean(axis=(1, 3))


HC = cells(HM)
PC = cells(PERM)
FC = cells(FLOOD)


def label(mask):
    lab = np.zeros(mask.shape, dtype=np.int32)
    n = 0
    h, w = mask.shape
    for sj, si in zip(*np.nonzero(mask)):
        if lab[sj, si]:
            continue
        n += 1
        lab[sj, si] = n
        dq = deque([(sj, si)])
        while dq:
            cj, ci = dq.popleft()
            for nj, ni in ((cj + 1, ci), (cj - 1, ci), (cj, ci + 1), (cj, ci - 1)):
                if 0 <= nj < h and 0 <= ni < w and mask[nj, ni] and not lab[nj, ni]:
                    lab[nj, ni] = n
                    dq.append((nj, ni))
    return lab, n


def build_water(name, cell_mask, cell_z, mat, extend_south=0.0):
    """Quads on 40 m cells; corner heights = max of adjacent water cells (keeps water level)."""
    zc = np.where(cell_mask, cell_z, -np.inf)
    zp = np.pad(zc, 1, constant_values=-np.inf)
    corner = np.maximum.reduce([zp[:-1, :-1], zp[:-1, 1:], zp[1:, :-1], zp[1:, 1:]])   # (CH+1, CW+1)
    cu = np.arange(CW + 1) / CW
    cv = np.arange(CH + 1) / CH
    vid = -np.ones((CH + 1, CW + 1), dtype=np.int64)
    used = np.zeros((CH + 1, CW + 1), dtype=bool)
    cj, ci = np.nonzero(cell_mask)
    for dj, di in ((0, 0), (0, 1), (1, 0), (1, 1)):
        used[cj + dj, ci + di] = True
    uj, ui = np.nonzero(used)
    vid[uj, ui] = np.arange(len(uj))
    vco = np.stack([(cu[ui] - 0.5) * SW, (cv[uj] - 0.5) * SH, corner[uj, ui]], -1)
    vuv = np.stack([cu[ui], cv[uj]], -1)
    fcs = np.stack([vid[cj, ci], vid[cj, ci + 1], vid[cj + 1, ci + 1], vid[cj + 1, ci]], -1)
    vco_l, vuv_l, fcs_l = [vco], [vuv], [fcs]
    if extend_south > 0:
        # continue water bodies touching the southern AOI edge (the Sardoba Reservoir)
        L = extend_south / SH
        bi = np.nonzero(cell_mask[0])[0]
        base = len(vco)
        ex_v, ex_uv, ex_f = [], [], []
        for k, i in enumerate(bi):
            z = corner[0, i]
            z2 = corner[0, i + 1]
            ex_v += [((cu[i] - 0.5) * SW, (-L - 0.5) * SH, z), ((cu[i + 1] - 0.5) * SW, (-L - 0.5) * SH, z2)]
            ex_uv += [(cu[i], -L), (cu[i + 1], -L)]
            p, q = base + 2 * k, base + 2 * k + 1
            ex_f.append((p, q, vid[0, i + 1], vid[0, i]))
        if ex_v:
            vco_l.append(np.array(ex_v))
            vuv_l.append(np.array(ex_uv))
            fcs_l.append(np.array(ex_f))
    vco = np.concatenate(vco_l)
    vuv = np.concatenate(vuv_l)
    fcs = np.concatenate(fcs_l)
    me = bpy.data.meshes.new(name + "_Mesh")
    me.from_pydata(vco.tolist(), [], fcs.tolist())
    me.polygons.foreach_set("use_smooth", np.ones(len(fcs), dtype=bool))
    uvl = me.uv_layers.new(name="UVMap")
    lv = np.empty(len(me.loops), dtype=np.int64)
    me.loops.foreach_get("vertex_index", lv)
    uvl.data.foreach_set("uv", vuv[lv].ravel().astype(np.float32))
    me.update()
    ob = bpy.data.objects.new(name, me)
    ob.data.materials.append(mat)
    scene.collection.objects.link(ob)
    return ob


def water_material(name, color, mask_img, exclude_img=None, ripple=0.012, rough=0.035, spec=0.5):
    m, n, l = new_mat(name)
    out = n.new("ShaderNodeOutputMaterial")
    bs = n.new("ShaderNodeBsdfPrincipled")
    bs.inputs["Base Color"].default_value = color
    bs.inputs["Roughness"].default_value = rough
    bs.inputs["IOR"].default_value = 1.333
    if "Specular IOR Level" in bs.inputs:
        bs.inputs["Specular IOR Level"].default_value = spec
    uvn = n.new("ShaderNodeUVMap")
    uvn.uv_map = "UVMap"
    t = n.new("ShaderNodeTexImage")
    t.image = mask_img
    t.extension = "EXTEND"
    l.new(uvn.outputs["UV"], t.inputs["Vector"])
    mr = n.new("ShaderNodeMapRange")
    mr.interpolation_type = "SMOOTHSTEP"
    mr.inputs["From Min"].default_value = 0.30
    mr.inputs["From Max"].default_value = 0.62
    l.new(t.outputs["Color"], mr.inputs["Value"])
    alpha = mr.outputs["Result"]
    if exclude_img is not None:
        t2 = n.new("ShaderNodeTexImage")
        t2.image = exclude_img
        t2.extension = "EXTEND"
        l.new(uvn.outputs["UV"], t2.inputs["Vector"])
        inv = n.new("ShaderNodeMapRange")
        inv.inputs["From Min"].default_value = 0.3
        inv.inputs["From Max"].default_value = 0.6
        inv.inputs["To Min"].default_value = 1.0
        inv.inputs["To Max"].default_value = 0.0
        l.new(t2.outputs["Color"], inv.inputs["Value"])
        mul = n.new("ShaderNodeMath")
        mul.operation = "MULTIPLY"
        l.new(alpha, mul.inputs[0])
        l.new(inv.outputs["Result"], mul.inputs[1])
        alpha = mul.outputs[0]
    l.new(alpha, bs.inputs["Alpha"])
    # very gentle wind ripples — water stays visually flat and mirror-like
    geo_w = n.new("ShaderNodeNewGeometry")
    nz = n.new("ShaderNodeTexNoise")
    nz.inputs["Scale"].default_value = 90.0
    nz.inputs["Detail"].default_value = 3.0
    l.new(geo_w.outputs["Position"], nz.inputs["Vector"])
    bp = n.new("ShaderNodeBump")
    bp.inputs["Strength"].default_value = ripple
    bp.inputs["Distance"].default_value = 0.001
    l.new(nz.outputs["Fac"], bp.inputs["Height"])
    l.new(bp.outputs["Normal"], bs.inputs["Normal"])
    # same aerial haze as the terrain
    cd = n.new("ShaderNodeCameraData")
    hz = n.new("ShaderNodeMapRange")
    hz.interpolation_type = "SMOOTHSTEP"
    hz.inputs["From Min"].default_value = 22.0
    hz.inputs["From Max"].default_value = 175.0
    hz.inputs["To Max"].default_value = 0.92
    l.new(cd.outputs["View Distance"], hz.inputs["Value"])
    em = n.new("ShaderNodeEmission")
    em.inputs["Color"].default_value = HAZE
    mx = n.new("ShaderNodeMixShader")
    l.new(hz.outputs["Result"], mx.inputs["Fac"])
    l.new(bs.outputs["BSDF"], mx.inputs[1])
    l.new(em.outputs["Emission"], mx.inputs[2])
    l.new(mx.outputs["Shader"], out.inputs["Surface"])
    m.blend_method = "HASHED"
    m.shadow_method = "NONE"
    return m


mat_res = water_material("Mat_Reservoir_Water", (0.010, 0.040, 0.055, 1.0), img_perm)
mat_fl = water_material("Mat_Flood_Water_5May", (0.060, 0.052, 0.036, 1.0), img_flood, img_perm, ripple=0.008, rough=0.11, spec=0.32)

# Reservoir & ponds: one perfectly level surface per connected water body
perm_mask = PC > 0.5
lab, nlab = label(perm_mask)
res_z = np.zeros_like(HC)
for k in range(1, nlab + 1):
    sel = lab == k
    res_z[sel] = np.percentile(HC[sel], 75) + 0.003
build_water("02_Reservoir_Water", perm_mask, res_z, mat_res, extend_south=4.3)

# 5 May flood sheet: heavily smoothed surface that stays just above the ground
flood_mask = (FC > 0.5) & (PC < 0.4)
hmax = np.maximum.reduce([np.pad(HC, 1, mode="edge")[dj:dj + CH, di:di + CW] for dj in range(3) for di in range(3)])
z_fl = np.maximum(box_blur(HC, 15), hmax) + 0.004
z_fl = box_blur(z_fl, 4)
z_fl = np.maximum(z_fl, HC + 0.002)
build_water("03_Flood_Water_5May", flood_mask, z_fl, mat_fl)

# ----------------------------------------------------------------------------
# 5. Analysis overlays: buildings, trees, roads, AOI outline (one collection)
# ----------------------------------------------------------------------------
print("Building overlays ...")
coll = bpy.data.collections.new("Analysis_Overlays")
scene.collection.children.link(coll)


def simple_mat(name, color, rough=0.8, emit=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes.get("Principled BSDF")
    b.inputs["Base Color"].default_value = (*color, 1.0)
    b.inputs["Roughness"].default_value = rough
    if emit > 0:
        b.inputs["Emission Color"].default_value = (*color, 1.0)
        b.inputs["Emission Strength"].default_value = emit
    return m


def mesh_obj(name, vco, fcs, mats, mat_idx=None, smooth=False, collection=coll):
    me = bpy.data.meshes.new(name + "_Mesh")
    me.from_pydata(vco, [], fcs)
    if mat_idx is not None:
        me.polygons.foreach_set("material_index", np.array(mat_idx, dtype=np.int32))
    if smooth:
        me.polygons.foreach_set("use_smooth", np.ones(len(fcs), dtype=bool))
    me.update()
    ob = bpy.data.objects.new(name, me)
    for m in mats:
        ob.data.materials.append(m)
    collection.objects.link(ob)
    return ob


ROOFS = [(0.66, 0.68, 0.70), (0.54, 0.60, 0.62), (0.72, 0.67, 0.60), (0.60, 0.62, 0.58), (0.76, 0.73, 0.68)]
mats_b = [simple_mat("Mat_Wall", (0.90, 0.88, 0.84))] + [simple_mat(f"Mat_Roof_{k}", c, 0.55) for k, c in enumerate(ROOFS)]
mat_risk = simple_mat("Mat_Building_AtRisk_Highlight", (0.96, 0.22, 0.12), 0.6)
mats_b.append(mat_risk)
bv, bf, bm = [], [], []
for b in DATA["buildings"]:
    cx, cy, cz = b["x"], b["y"], b["z"] - 0.008
    hw, hd, hh = b["w"] * 0.6, b["d"] * 0.6, b["h"] * 1.1
    cs, sn = math.cos(b["rot"]), math.sin(b["rot"])
    base = len(bv)
    for lx, ly in ((-hw, -hd), (hw, -hd), (hw, hd), (-hw, hd)):
        rx, ry = cx + lx * cs - ly * sn, cy + lx * sn + ly * cs
        bv.append((rx, ry, cz))
        bv.append((rx, ry, cz + hh))
    b0, t0, b1, t1, b2, t2, b3, t3 = range(base, base + 8)
    roof_i = 1 + int(abs(math.sin(cx * 13.1 + cy * 7.7) * 43758.5) % len(ROOFS))
    for fv in ((b0, b1, t1, t0), (b1, b2, t2, t1), (b2, b3, t3, t2), (b3, b0, t0, t3)):
        bf.append(fv)
        bm.append(0)
    bf.append((t0, t1, t2, t3))
    bm.append(roof_i)
b_obj = mesh_obj("10_Buildings", bv, bf, mats_b, bm)

mat_tree = simple_mat("Mat_Tree_Canopy", (0.10, 0.30, 0.12), 0.85)
tv, tf = [], []
for t in DATA["trees"]:
    h = abs(math.sin(t["x"] * 31.7 + t["y"] * 17.3) * 43758.5453) % 1.0
    sc = t["s"] * (0.85 + h * 0.4)
    r, zb, zm, zt = sc * 0.95, t["z"] + sc * 0.35, t["z"] + sc * 1.15, t["z"] + sc * 2.5
    base = len(tv)
    rot = h * math.pi
    for q in range(6):
        a = rot + q * math.pi / 3
        tv.append((t["x"] + math.cos(a) * r, t["y"] + math.sin(a) * r, zm))
    tv.append((t["x"], t["y"], zt))
    tv.append((t["x"], t["y"], zb))
    for q in range(6):
        tf.append((base + q, base + (q + 1) % 6, base + 6))
        tf.append((base + (q + 1) % 6, base + q, base + 7))
mesh_obj("11_Trees", tv, tf, [mat_tree])


def road_obj(name, segments, color, emit, w_major, w_minor, lift):
    rv, rf = [], []
    for seg in segments:
        hw = w_major if seg.get("major") else w_minor
        pts = seg["pts"]
        for i in range(len(pts) - 1):
            x1, y1, z1 = pts[i]
            x2, y2, z2 = pts[i + 1]
            ln = math.hypot(x2 - x1, y2 - y1)
            if ln < 1e-5:
                continue
            nx, ny = -(y2 - y1) / ln * hw, (x2 - x1) / ln * hw
            k = len(rv)
            rv += [(x1 + nx, y1 + ny, z1 + lift), (x1 - nx, y1 - ny, z1 + lift),
                   (x2 - nx, y2 - ny, z2 + lift), (x2 + nx, y2 + ny, z2 + lift)]
            rf.append((k, k + 1, k + 2, k + 3))
    return mesh_obj(name, rv, rf, [simple_mat("Mat_" + name, color, 0.6, emit)])


road_obj("12_Roads_Outside_Flood_Green", DATA["safeRoads"], (0.08, 0.60, 0.26), 0.3, 0.040, 0.022, 0.018)
road_obj("13_Potentially_Exposed_Roads_Red", DATA["exposedRoads"], (0.90, 0.10, 0.12), 0.7, 0.070, 0.045, 0.030)

# AOI outline (thin white ribbon on the ground)
ov, of = [], []
corners = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
W_LINE = 0.035
for (u1, v1), (u2, v2) in zip(corners[:-1], corners[1:]):
    steps = 120
    for k in range(steps):
        ua, va = u1 + (u2 - u1) * k / steps, v1 + (v2 - v1) * k / steps
        ub, vb = u1 + (u2 - u1) * (k + 1) / steps, v1 + (v2 - v1) * (k + 1) / steps
        if k % 2:
            continue     # dashed
        za = float(sample_bilinear(HM, np.array(ua), np.array(va))) + 0.02
        zb = float(sample_bilinear(HM, np.array(ub), np.array(vb))) + 0.02
        xa, ya, xb, yb = (ua - 0.5) * SW, (va - 0.5) * SH, (ub - 0.5) * SW, (vb - 0.5) * SH
        ln = math.hypot(xb - xa, yb - ya)
        nx, ny = -(yb - ya) / ln * W_LINE, (xb - xa) / ln * W_LINE
        q = len(ov)
        ov += [(xa + nx, ya + ny, za), (xa - nx, ya - ny, za), (xb - nx, yb - ny, zb), (xb + nx, yb + ny, zb)]
        of.append((q, q + 1, q + 2, q + 3))
mesh_obj("14_AOI_Boundary_87612ha", ov, of, [simple_mat("Mat_AOI_Line", (1.0, 1.0, 1.0), 0.5, 1.5)])

# ----------------------------------------------------------------------------
# 6. Sky, sun (clear May morning, sun from the ESE), cameras
# ----------------------------------------------------------------------------
SUN_ELEV, SUN_AZ = 36.0, 112.0       # degrees; azimuth clockwise from north
world = bpy.data.worlds.new("Sky_World")
scene.world = world
world.use_nodes = True
wn, wl = world.node_tree.nodes, world.node_tree.links
wn.clear()
w_out = wn.new("ShaderNodeOutputWorld")
w_bg = wn.new("ShaderNodeBackground")
w_sky = wn.new("ShaderNodeTexSky")
w_sky.sky_type = "NISHITA"
w_sky.sun_elevation = math.radians(SUN_ELEV)
w_sky.sun_rotation = math.radians(90.0 - SUN_AZ)    # Nishita: 0 = +X (east), CCW
w_sky.altitude = 400.0
w_sky.air_density = 1.0
w_sky.dust_density = 1.0
w_sky.sun_disc = True
wl.new(w_sky.outputs["Color"], w_bg.inputs["Color"])
w_bg.inputs["Strength"].default_value = 0.28
wl.new(w_bg.outputs["Background"], w_out.inputs["Surface"])

sun = bpy.data.lights.new("Sun", type="SUN")
sun.energy = 3.6
sun.color = (1.0, 0.93, 0.82)
sun.angle = math.radians(1.2)
if hasattr(sun, "shadow_cascade_max_distance"):
    sun.shadow_cascade_max_distance = 60.0
    sun.shadow_cascade_count = 4
sun_obj = bpy.data.objects.new("Sun", sun)
# light travels away from the sun: rotate -Z towards (az + 180°) at the given elevation
sun_obj.rotation_euler = (math.radians(90.0 - SUN_ELEV), 0.0, math.radians(-(SUN_AZ + 180.0)))
scene.collection.objects.link(sun_obj)

target = bpy.data.objects.new("Camera_Target", None)
target.location = (1.5, -3.0, 0.35)
scene.collection.objects.link(target)


def add_cam(name, loc, lens):
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    cd.clip_start = 0.05
    cd.clip_end = 400.0
    ob = bpy.data.objects.new(name, cd)
    ob.location = loc
    scene.collection.objects.link(ob)
    c = ob.constraints.new(type="TRACK_TO")
    c.target = target
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    return ob


hero = add_cam("Camera_Hero_Still", (17.0, -31.0, 8.5), 32.0)
heli = add_cam("Camera_Rescue_Heli", (-13.0, -37.0, 22.0), 35.0)
heli.keyframe_insert(data_path="location", frame=1)
heli.location = (12.0, -35.0, 20.5)
heli.keyframe_insert(data_path="location", frame=240)
scene.camera = hero

# ----------------------------------------------------------------------------
# 7. Render settings (EEVEE for fast previews; switch to Cycles for final stills)
# ----------------------------------------------------------------------------
scene.render.engine = "BLENDER_EEVEE"
ee = scene.eevee
for attr_name, val in (("use_ssr", True), ("use_ssr_halfres", False), ("use_gtao", True),
                       ("gtao_distance", 0.15), ("use_soft_shadows", True), ("use_bloom", False),
                       ("taa_render_samples", 64), ("shadow_cascade_size", "4096")):
    if hasattr(ee, attr_name):
        setattr(ee, attr_name, val)
scene.cycles.samples = 256
scene.cycles.use_denoising = True
try:
    scene.view_settings.view_transform = "AgX"
except Exception:
    scene.view_settings.view_transform = "Filmic"
try:
    scene.view_settings.look = "AgX - Medium High Contrast"
except Exception:
    pass

try:
    bpy.ops.file.pack_all()
except Exception as e:
    print("Pack warning:", e)

for scr in bpy.data.screens:
    for area in scr.areas:
        if area.type == "VIEW_3D":
            for sp in area.spaces:
                if sp.type == "VIEW_3D":
                    sp.shading.type = "MATERIAL"
                    sp.clip_start = 0.05
                    sp.clip_end = 400.0

bpy.ops.wm.save_as_mainfile(filepath=BLEND_OUT)
print("Saved photoreal Sardoba scene:", BLEND_OUT)
