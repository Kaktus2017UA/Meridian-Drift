"""Procedural alien-planet terrain generator (run with Blender's Python: blender -b --python gen_terrain.py).

Coordinates: metres. +X = north, +Y = east, +Z = up (Unreal convention, converted when writing glTF).
Outputs (Tools/AlienPlanet/Generated/terrain):
  T_near_{i}_{j}.glb   16 tiles, 600 m each, 1 m grid, centred on origin (2.4 km play area)
  T_far.glb            24 km horizon mesh, 24 m grid, dropped under the play area
  water_lake.glb       lake surface (z = 0)
  masks_*.png          2.4 km masks at 2 m/px for PCG density sampling
  terrain_info.json    sampling metadata, player start, lake parameters
Vertex colour channels: R = shore wetness, G = rock/cliff, B = scree/sediment, A = large-scale variation.
"""
import json, os, struct, sys, time
import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Generated", "terrain")
os.makedirs(OUT, exist_ok=True)
SEED = 7717
T0 = time.time()

def log(*a):
    print(f"[{time.time()-T0:6.1f}s]", *a, flush=True)

# ---------------------------------------------------------------- noise
rng = np.random.default_rng(SEED)
PERM = np.concatenate([rng.permutation(256)] * 2).astype(np.int32)
ANG = rng.random(256) * 2 * np.pi
GX, GY = np.cos(ANG), np.sin(ANG)

def perlin(x, y):
    xi = np.floor(x).astype(np.int64); yi = np.floor(y).astype(np.int64)
    xf = x - xi; yf = y - yi
    xi &= 255; yi &= 255
    def g(ix, iy, dx, dy):
        h = PERM[PERM[ix] + iy]
        return GX[h] * dx + GY[h] * dy
    u = xf * xf * xf * (xf * (xf * 6 - 15) + 10)
    v = yf * yf * yf * (yf * (yf * 6 - 15) + 10)
    n00 = g(xi, yi, xf, yf); n10 = g((xi + 1) & 255, yi, xf - 1, yf)
    n01 = g(xi, (yi + 1) & 255, xf, yf - 1); n11 = g((xi + 1) & 255, (yi + 1) & 255, xf - 1, yf - 1)
    a = n00 + u * (n10 - n00); b = n01 + u * (n11 - n01)
    return (a + v * (b - a)) * 1.414

def fbm(x, y, oct, freq, lac=2.03, gain=0.5, off=0.0):
    s = np.zeros_like(x); a = 1.0; f = freq; norm = 0
    for i in range(oct):
        s += a * perlin(x * f + off + i * 17.3, y * f - off + i * 31.7)
        norm += a; a *= gain; f *= lac
    return s / norm

def ridged(x, y, oct, freq, lac=2.1, gain=0.55, off=0.0):
    s = np.zeros_like(x); a = 1.0; f = freq; w = 1.0; norm = 0
    for i in range(oct):
        n = 1.0 - np.abs(perlin(x * f + off + i * 9.1, y * f + off - i * 5.3))
        n = n * n * w
        w = np.clip(n * 1.6, 0, 1)
        s += a * n; norm += a; a *= gain; f *= lac
    return s / norm

def smoothstep(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0, 1)
    return t * t * (3 - 2 * t)

# ---------------------------------------------------------------- terrain function
LAKE_C = (60.0, 40.0)        # lake centre (x north, y east) metres
LAKE_R = (210.0, 330.0)      # semi axes (north, east)
LAKE_DEPTH = 14.0
PLAY_HALF = 1200.0           # near play area half size

def lake_dist(x, y):
    dx = (x - LAKE_C[0]) / LAKE_R[0]; dy = (y - LAKE_C[1]) / LAKE_R[1]
    ang = np.arctan2(dy, dx)
    wobble = 1.0 + 0.10 * np.sin(3 * ang + 0.7) + 0.06 * np.sin(5 * ang + 2.1) + 0.04 * np.sin(9 * ang)
    return np.sqrt(dx * dx + dy * dy) / wobble

def base_height(x, y, detail=True):
    """Height in metres before erosion."""
    # domain warp
    wx = x + 180 * fbm(x, y, 4, 1 / 2200.0, off=3.3)
    wy = y + 180 * fbm(x, y, 4, 1 / 2200.0, off=7.9)
    r = np.sqrt(x * x + y * y)
    rolling = (22 * fbm(wx, wy, 6, 1 / 900.0) + 7 * fbm(wx, wy, 5, 1 / 160.0, off=1.1)
               + 9 * (ridged(wx, wy, 4, 1 / 340.0, off=1.7) - 0.35))
    # mountain range, rising away from the basin, highest to the north-east
    dir_bias = 0.75 + 0.25 * np.cos(np.arctan2(y, x) - 0.6)
    mmask = smoothstep(900, 3200, r) * dir_bias
    mount = 1350 * ridged(wx, wy, 9, 1 / 5200.0, off=11.0) ** 1.75 * mmask
    # sharp crags, couloirs and arêtes on the high ground (scaled by how high the range already is)
    crag = (110 * ridged(wx, wy, 6, 1 / 900.0, off=31.0) ** 2.2 + 35 * ridged(wx, wy, 5, 1 / 260.0, off=33.0) ** 1.5)
    mount = mount + crag * mmask * smoothstep(60, 500, mount)
    foothill = 160 * ridged(wx, wy, 6, 1 / 1400.0, off=4.0) * smoothstep(500, 1500, r)
    # northern escarpment: meandering mesa with broken cliffs ~90-150 m high
    esc_line = (640 + 170 * fbm(x, y, 3, 1 / 1100.0, off=21.0) + 45 * fbm(x, y, 4, 1 / 180.0, off=23.0)
                + 18 * ridged(x, y, 3, 1 / 60.0, off=24.0))
    esc_w = 18 + 30 * (0.5 + 0.5 * fbm(x, y, 2, 1 / 400.0, off=25.0))
    esc_x = smoothstep(esc_line - esc_w, esc_line + esc_w, x)
    ymask = smoothstep(-1700, -900, y + 200 * fbm(x, y, 2, 1 / 800.0, off=26.0)) * (1 - smoothstep(700, 1500, y))
    esc = esc_x * ymask
    mesa_top = 120 + 45 * fbm(wx, wy, 4, 1 / 600.0, off=5.5) + 25 * ridged(wx, wy, 4, 1 / 250.0, off=5.9)
    mesa = esc * mesa_top
    # terraced strata only on the cliff face (where the escarpment rises)
    face = esc_x * (1 - esc_x) * 4.0 * ymask
    # irregular strata: step height and sharpness vary laterally, strength varies along the cliff
    step_h = 9.0 + 6.0 * (0.5 + 0.5 * fbm(x, y, 2, 1 / 350.0, off=28.0))
    t = mesa / step_h + 1.4 * fbm(x, y, 3, 1 / 70.0, off=27.0)
    sharp = 0.18 + 0.14 * (0.5 + 0.5 * fbm(x, y, 2, 1 / 150.0, off=29.0))
    terr = (np.floor(t) + smoothstep(0.5 - sharp, 0.5 + sharp, t - np.floor(t))) * step_h
    tstr = 0.15 + 0.4 * smoothstep(0.1, 0.7, 0.5 + 0.5 * fbm(x, y, 2, 1 / 420.0, off=30.0))
    mesa = mesa + face * tstr * (terr - mesa)
    # western rock spine (jagged ridge close to the lake's west shore)
    spine_d = np.abs((y + 560) + 0.45 * (x - 100) + 90 * fbm(x, y, 3, 1 / 500.0, off=2.0))
    spine = (95 * (1 - smoothstep(20, 190, spine_d)) * smoothstep(-650, -200, x) * (1 - smoothstep(450, 800, x)))
    spine *= 0.45 + 0.55 * ridged(x, y, 5, 1 / 260.0, off=8.0)
    # scattered rock domes / outcrops in the basin for composition
    domes = np.zeros_like(x)
    for k, (dx_, dy_, rr, hh, ang, el) in enumerate(((-520, 380, 140, 34, 0.5, 2.2), (-180, 650, 110, 22, 1.4, 1.8),
                                                      (380, -380, 120, 30, 2.3, 2.6), (-720, -150, 170, 40, 0.9, 2.0),
                                                      (260, 720, 90, 18, 2.9, 1.6), (-430, -440, 90, 16, 1.9, 2.4))):
        # warped, elongated, rotated ridges rather than round domes
        qx = x + 45 * fbm(x, y, 3, 1 / 140.0, off=k * 3.1); qy = y + 45 * fbm(x, y, 3, 1 / 140.0, off=k * 5.7)
        ca, sa = np.cos(ang), np.sin(ang)
        u = ((qx - dx_) * ca + (qy - dy_) * sa) / (rr * el); v = (-(qx - dx_) * sa + (qy - dy_) * ca) / rr
        dd = np.sqrt(u * u + v * v)
        prof = np.clip(1 - dd, 0, 1)
        domes += hh * prof ** 1.2 * (0.55 + 0.7 * ridged(qx, qy, 5, 1 / 70.0, off=k * 1.3))
    h = 6 + rolling + foothill + mount + mesa + spine + domes
    # gently lower the basin floor around the lake so the shore sits a few metres above water
    ld = lake_dist(x, y)
    basin = 1 - smoothstep(1.0, 1.9, ld)
    h = h * (1 - 0.75 * basin) + basin * 0.75 * (3.0 + 1.5 * fbm(x, y, 3, 1 / 90.0))
    # lake bed
    bed = -LAKE_DEPTH * np.clip(1 - ld * ld, 0, 1) ** 0.6 + 0.8 * fbm(x, y, 3, 1 / 40.0, off=6.0) - 0.6
    w = 1 - smoothstep(0.92, 1.18, ld)
    h = h * (1 - w) + np.minimum(h, bed) * w
    if detail:
        h += micro_detail(x, y, h)
    return h

def micro_detail(x, y, h):
    rough = 0.9 * fbm(x, y, 4, 1 / 14.0, off=13.0) + 0.35 * fbm(x, y, 3, 1 / 3.5, off=2.2)
    pebble = 0.25 * (ridged(x, y, 2, 1 / 6.0, off=4.4) - 0.5)
    return rough + pebble

# ---------------------------------------------------------------- master field + erosion
def grid(cx, cy, half, step):
    n = int(round(2 * half / step)) + 1
    xs = cx - half + np.arange(n) * step
    ys = cy - half + np.arange(n) * step
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    return X, Y

def thermal_erosion(h, step, iters, talus_deg=33.0, rate=0.35):
    talus = np.tan(np.radians(talus_deg)) * step
    for _ in range(iters):
        acc = np.zeros_like(h)
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nb = np.roll(np.roll(h, dx, 0), dy, 1)
            d = h - nb
            move = np.where(d > talus, (d - talus) * rate * 0.25, 0.0)
            acc -= move
            acc += np.roll(np.roll(move, -dx, 0), -dy, 1)
        h = h + acc
    return h

def droplet_erosion(h, step, n_drops, rng):
    """Lightweight particle hydraulic erosion (carves gullies). Operates in place on a float32 grid."""
    H, W = h.shape
    inertia, cap, dep, ero, evap, minslope = 0.05, 4.0, 0.3, 0.3, 0.02, 0.01
    px = rng.uniform(1, H - 2, n_drops); py = rng.uniform(1, W - 2, n_drops)
    for k in range(n_drops):
        x, y = px[k], py[k]; dx = dy = 0.0; vel = 1.0; water = 1.0; sed = 0.0
        for _ in range(48):
            ix, iy = int(x), int(y)
            if ix < 1 or iy < 1 or ix >= H - 2 or iy >= W - 2: break
            fx, fy = x - ix, y - iy
            h00 = h[ix, iy]; h10 = h[ix + 1, iy]; h01 = h[ix, iy + 1]; h11 = h[ix + 1, iy + 1]
            gx = (h10 - h00) * (1 - fy) + (h11 - h01) * fy
            gy = (h01 - h00) * (1 - fx) + (h11 - h10) * fx
            hc = h00 * (1 - fx) * (1 - fy) + h10 * fx * (1 - fy) + h01 * (1 - fx) * fy + h11 * fx * fy
            dx = dx * inertia - gx * (1 - inertia); dy = dy * inertia - gy * (1 - inertia)
            ln = (dx * dx + dy * dy) ** 0.5
            if ln < 1e-6: break
            dx /= ln; dy /= ln
            x += dx; y += dy
            jx, jy = int(x), int(y)
            if jx < 1 or jy < 1 or jx >= H - 2 or jy >= W - 2: break
            gx2, gy2 = x - jx, y - jy
            hn = (h[jx, jy] * (1 - gx2) * (1 - gy2) + h[jx + 1, jy] * gx2 * (1 - gy2)
                  + h[jx, jy + 1] * (1 - gx2) * gy2 + h[jx + 1, jy + 1] * gx2 * gy2)
            dh = hn - hc
            c = max(-dh, minslope) * vel * water * cap
            if sed > c or dh > 0:
                amt = min(dh, sed) if dh > 0 else (sed - c) * dep
                sed -= amt
                h[ix, iy] += amt * (1 - fx) * (1 - fy); h[ix + 1, iy] += amt * fx * (1 - fy)
                h[ix, iy + 1] += amt * (1 - fx) * fy; h[ix + 1, iy + 1] += amt * fx * fy
            else:
                amt = min((c - sed) * ero, -dh)
                sed += amt
                h[ix, iy] -= amt * (1 - fx) * (1 - fy); h[ix + 1, iy] -= amt * fx * (1 - fy)
                h[ix, iy + 1] -= amt * (1 - fx) * fy; h[ix + 1, iy + 1] -= amt * fx * fy
            vel = max(0.0, vel * vel + dh * 4.0) ** 0.5
            water *= (1 - evap)
    return h

FAR_HALF, FAR_STEP = 12000.0, 12.0
MID_HALF, MID_STEP = 1500.0, 4.0     # eroded field covering the play area + margin

log("master far field")
FX, FY = grid(0, 0, FAR_HALF, FAR_STEP)
far_h = base_height(FX, FY, detail=False)
far_h = thermal_erosion(far_h, FAR_STEP, 24, talus_deg=42)

log("mid field (eroded)")
MX, MY = grid(0, 0, MID_HALF, MID_STEP)
mid_raw = base_height(MX, MY, detail=False).astype(np.float32)
mid_er = mid_raw.copy()
mid_er = droplet_erosion(mid_er, MID_STEP, 60000, np.random.default_rng(SEED + 1))
log("droplets done")
mid_er = thermal_erosion(mid_er, MID_STEP, 30, talus_deg=35)
delta = np.clip(mid_er - mid_raw, -9.0, 6.0)
# blur the erosion delta a little so it reads as gullies/aprons rather than per-cell noise
for _ in range(2):
    delta = (delta + np.roll(delta, 1, 0) + np.roll(delta, -1, 0) + np.roll(delta, 1, 1) + np.roll(delta, -1, 1)) / 5.0
delta = delta.astype(np.float32)
# never let erosion fill/raise the lake basin
log("delta range", float(delta.min()), float(delta.max()))

def bilinear(field, half, step, x, y):
    n = field.shape[0]
    fx = np.clip((x + half) / step, 0, n - 1.0001); fy = np.clip((y + half) / step, 0, n - 1.0001)
    ix = fx.astype(np.int64); iy = fy.astype(np.int64); tx = fx - ix; ty = fy - iy
    return (field[ix, iy] * (1 - tx) * (1 - ty) + field[ix + 1, iy] * tx * (1 - ty)
            + field[ix, iy + 1] * (1 - tx) * ty + field[ix + 1, iy + 1] * tx * ty)

def near_height(x, y):
    h = base_height(x, y, detail=True) + bilinear(delta, MID_HALF, MID_STEP, x, y)
    return h

# ---------------------------------------------------------------- glTF writer
def write_glb(path, pos_ue, nrm_ue, uv, col, idx):
    """pos/nrm in UE axes (x north, y east, z up) metres -> glTF.
    Unreal's glTF importer maps glTF (x, y, z) -> UE (x, z, y), so write gl = (ue.x, ue.z, ue.y).
    That mapping is a reflection, so triangle winding is reversed to keep faces pointing up."""
    P = np.stack([pos_ue[:, 0], pos_ue[:, 2], pos_ue[:, 1]], 1).astype(np.float32)
    N = np.stack([nrm_ue[:, 0], nrm_ue[:, 2], nrm_ue[:, 1]], 1).astype(np.float32)
    I = idx.astype(np.uint32)[:, [0, 2, 1]].reshape(-1)
    UV = uv.astype(np.float32); C = col.astype(np.uint8)
    blobs = [I.tobytes(), P.tobytes(), N.tobytes(), UV.tobytes(), C.tobytes()]
    offs = []; buf = b""
    for b in blobs:
        offs.append(len(buf)); buf += b
        buf += b"\0" * ((4 - len(buf) % 4) % 4)
    nv = len(P)
    gltf = {
        "asset": {"version": "2.0", "generator": "AlienPlanet gen_terrain.py"},
        "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": os.path.splitext(os.path.basename(path))[0]}],
        "meshes": [{"name": os.path.splitext(os.path.basename(path))[0], "primitives": [{
            "attributes": {"POSITION": 1, "NORMAL": 2, "TEXCOORD_0": 3, "COLOR_0": 4},
            "indices": 0, "material": 0}]}],
        "materials": [{"name": "M_Terrain", "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 0.9}}],
        "buffers": [{"byteLength": len(buf)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": offs[0], "byteLength": len(blobs[0]), "target": 34963},
            {"buffer": 0, "byteOffset": offs[1], "byteLength": len(blobs[1]), "target": 34962},
            {"buffer": 0, "byteOffset": offs[2], "byteLength": len(blobs[2]), "target": 34962},
            {"buffer": 0, "byteOffset": offs[3], "byteLength": len(blobs[3]), "target": 34962},
            {"buffer": 0, "byteOffset": offs[4], "byteLength": len(blobs[4]), "target": 34962}],
        "accessors": [
            {"bufferView": 0, "componentType": 5125, "count": int(I.size), "type": "SCALAR"},
            {"bufferView": 1, "componentType": 5126, "count": nv, "type": "VEC3",
             "min": P.min(0).tolist(), "max": P.max(0).tolist()},
            {"bufferView": 2, "componentType": 5126, "count": nv, "type": "VEC3"},
            {"bufferView": 3, "componentType": 5126, "count": nv, "type": "VEC2"},
            {"bufferView": 4, "componentType": 5121, "normalized": True, "count": nv, "type": "VEC4"}],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((4 - len(js) % 4) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(buf)))
        f.write(struct.pack("<II", len(js), 0x4E4F534A)); f.write(js)
        f.write(struct.pack("<II", len(buf), 0x004E4942)); f.write(buf)

def grid_indices(nx, ny):
    i = np.arange(nx - 1)[:, None] * ny + np.arange(ny - 1)[None, :]
    i = i.reshape(-1)
    # with x north / y east / z up, CCW seen from above (+Z): (x,y)->(x,y+1)->(x+1,y)... ensure up-facing
    a, b, c, d = i, i + 1, i + ny, i + ny + 1
    return np.stack([a, c, b, b, c, d], 1).reshape(-1, 3)

def normals_from_h(h, step):
    gx = np.gradient(h, step, axis=0); gy = np.gradient(h, step, axis=1)
    n = np.stack([-gx, -gy, np.ones_like(h)], -1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True)

def vertex_colors(X, Y, h, nrm):
    slope = np.degrees(np.arccos(np.clip(nrm[..., 2], -1, 1)))
    ld = lake_dist(X, Y)
    wet = (1 - smoothstep(1.0, 1.35, ld)) * (1 - smoothstep(1.5, 4.0, h))
    rock = smoothstep(28, 44, slope)
    # scree: moderately steep areas at the foot of cliffs + noise
    scree = smoothstep(14, 26, slope) * (1 - rock) + 0.35 * smoothstep(0.2, 0.7, fbm(X, Y, 3, 1 / 60.0, off=40.0))
    var = 0.5 + 0.5 * fbm(X, Y, 4, 1 / 350.0, off=77.0)
    c = np.stack([wet, rock, np.clip(scree, 0, 1), np.clip(var, 0, 1)], -1)
    return (np.clip(c, 0, 1) * 255).astype(np.uint8), slope

def build_mesh(X, Y, h, step, uv_scale):
    nrm = normals_from_h(h, step)
    col, slope = vertex_colors(X, Y, h, nrm)
    nx, ny = h.shape
    pos = np.stack([X, Y, h], -1).reshape(-1, 3)
    uv = np.stack([Y.reshape(-1) / uv_scale, -X.reshape(-1) / uv_scale], 1)
    return pos, nrm.reshape(-1, 3), uv, col.reshape(-1, 4), grid_indices(nx, ny), slope

# ---------------------------------------------------------------- far mesh
log("far mesh")
far_ld = lake_dist(FX, FY)
fh = far_h.copy()
inside = (np.abs(FX) < PLAY_HALF - 30) & (np.abs(FY) < PLAY_HALF - 30)
fh[inside] -= 40.0                       # hide under the detailed tiles
pos, nrm, uv, col, idx, _ = build_mesh(FX, FY, fh, FAR_STEP, 50.0)
write_glb(os.path.join(OUT, "T_far.glb"), pos, nrm, uv, col, idx)
log("far written", len(pos), "verts")

# ---------------------------------------------------------------- near tiles
TILE, STEP, NT = 600.0, 1.0, 4
heights = {}
for i in range(NT):
    for j in range(NT):
        cx = -PLAY_HALF + TILE * (i + 0.5); cy = -PLAY_HALF + TILE * (j + 0.5)
        X, Y = grid(cx, cy, TILE / 2, STEP)
        # sample with a 1-cell border so normals match across tile seams
        Xb, Yb = grid(cx, cy, TILE / 2 + STEP, STEP)
        hb = near_height(Xb, Yb).astype(np.float64)
        nb = normals_from_h(hb, STEP)[1:-1, 1:-1]
        h = hb[1:-1, 1:-1]
        colr, slope = vertex_colors(X, Y, h, nb)
        pos = np.stack([X, Y, h], -1).reshape(-1, 3)
        uv = np.stack([Y.reshape(-1) / 4.0, -X.reshape(-1) / 4.0], 1)
        idx = grid_indices(*h.shape)
        write_glb(os.path.join(OUT, f"T_near_{i}_{j}.glb"), pos, nb.reshape(-1, 3), uv, colr.reshape(-1, 4), idx)
        heights[(i, j)] = (h, slope)
        log(f"tile {i},{j} h[{h.min():.1f},{h.max():.1f}]")

# ---------------------------------------------------------------- masks (2 m/px over the play area)
log("masks")
MS = 2.0
mx, my = grid(0, 0, PLAY_HALF, MS)
mh = near_height(mx, my)
mn = normals_from_h(mh, MS)
mslope = np.degrees(np.arccos(np.clip(mn[..., 2], -1, 1)))
mld = lake_dist(mx, my)
moist = np.clip(1 - smoothstep(1.0, 2.2, mld), 0, 1)
flat = 1 - smoothstep(8, 22, mslope)
dry = 1 - moist
clump = 0.5 + 0.5 * fbm(mx, my, 4, 1 / 120.0, off=91.0)
under = (mh < 0.4) | (mld < 1.0)

def save_mask(name, a):
    from PIL import Image  # noqa
masks = {
    # flora near water: dense lush succulents/iceplant
    "lush": np.clip(flat * (0.25 + 0.75 * moist) * smoothstep(0.35, 0.65, clump), 0, 1),
    # dry shrubland: quiver trees / bushes on gentle slopes away from water
    "shrub": np.clip(flat * dry * smoothstep(0.45, 0.8, clump) * (1 - smoothstep(60, 200, mh)), 0, 1),
    # rocks: slopes & cliff feet
    "rock": np.clip(smoothstep(16, 34, mslope) + 0.25 * smoothstep(0.6, 0.85, clump), 0, 1),
    # ground debris everywhere except underwater
    "debris": np.clip(0.3 + 0.7 * smoothstep(0.3, 0.7, 1 - clump), 0, 1),
}
for k in masks:
    masks[k][under] = 0.0

def write_png_gray(path, a):
    """Minimal 8-bit grayscale PNG writer (no PIL in Blender). Row 0 = -X (south); column 0 = -Y (west)."""
    import zlib
    a8 = (np.clip(a, 0, 1) * 255).astype(np.uint8)
    img = a8.T[::-1, :]          # image rows = +Y down? -> rows: Y descending top->bottom; cols: X ascending
    raw = b"".join(b"\0" + img[r].tobytes() for r in range(img.shape[0]))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", img.shape[1], img.shape[0], 8, 0, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    open(path, "wb").write(png)

for k, a in masks.items():
    write_png_gray(os.path.join(OUT, f"mask_{k}.png"), a)
np.save(os.path.join(OUT, "height_play_2m.npy"), mh.astype(np.float32))
np.save(os.path.join(OUT, "slope_play_2m.npy"), mslope.astype(np.float32))
for k, a in masks.items():
    np.save(os.path.join(OUT, f"mask_{k}.npy"), a.astype(np.float32))

# ---------------------------------------------------------------- lake surface mesh (z = 0)
log("water mesh")
ang = np.linspace(0, 2 * np.pi, 257)[:-1]
rings = np.linspace(0, 1.22, 40)
pts = []
for r in rings:
    a = ang
    dx = np.cos(a); dy = np.sin(a)
    wob = 1.0 + 0.10 * np.sin(3 * a + 0.7) + 0.06 * np.sin(5 * a + 2.1) + 0.04 * np.sin(9 * a)
    pts.append(np.stack([LAKE_C[0] + dx * LAKE_R[0] * r * wob, LAKE_C[1] + dy * LAKE_R[1] * r * wob], 1))
pts = np.concatenate(pts)
na = len(ang)
idx = []
for k in range(len(rings) - 1):
    for m in range(na):
        a0 = k * na + m; a1 = k * na + (m + 1) % na
        b0 = (k + 1) * na + m; b1 = (k + 1) * na + (m + 1) % na
        idx += [(a0, a1, b0), (a1, b1, b0)]
idx = np.array(idx)
# fix winding to face +Z
p3 = np.concatenate([pts, np.zeros((len(pts), 1))], 1)
e1 = p3[idx[:, 1]] - p3[idx[:, 0]]; e2 = p3[idx[:, 2]] - p3[idx[:, 0]]
flip = np.cross(e1, e2)[:, 2] < 0
idx[flip] = idx[flip][:, [0, 2, 1]]
nrm = np.tile([0, 0, 1.0], (len(pts), 1))
uvw = np.stack([pts[:, 1] / 10.0, -pts[:, 0] / 10.0], 1)
colw = np.full((len(pts), 4), 255, np.uint8)
write_glb(os.path.join(OUT, "water_lake.glb"), p3, nrm, uvw, colw, idx)

# ---------------------------------------------------------------- info
def h_at(x, y):
    return float(near_height(np.array([x]), np.array([y]))[0])

start = (-190.0, -40.0)
info = {
    "units": "metres; +X north, +Y east, +Z up",
    "play_half": PLAY_HALF, "tile": TILE, "tile_step": STEP, "tiles": NT,
    "far_half": FAR_HALF, "far_step": FAR_STEP,
    "lake_centre": LAKE_C, "lake_radii": LAKE_R, "water_level": 0.0,
    "mask_res_m": MS, "mask_size": int(mh.shape[0]),
    "player_start": [start[0], start[1], h_at(*start) + 1.0],
    "height_range_play": [float(mh.min()), float(mh.max())],
    "far_height_range": [float(far_h.min()), float(far_h.max())],
}
json.dump(info, open(os.path.join(OUT, "terrain_info.json"), "w"), indent=2)
log("DONE", info)
