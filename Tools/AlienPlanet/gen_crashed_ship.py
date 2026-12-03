"""Crashed transport ship, built procedurally with Blender's Python and exported as glTF parts.
Run: blender -b --python gen_crashed_ship.py
All parts share one "crash site" frame (metres, X = ship's original flight direction, Z up), so in Unreal every
part is placed at the same site origin/rotation. Material slots: M_Hull, M_HullBurnt, M_Glass, M_Interior.
"""
import math, os, random
import bpy, bmesh
from mathutils import Vector, Matrix, Euler

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Generated", "ship")
os.makedirs(OUT, exist_ok=True)
rng = random.Random(4242)

bpy.ops.wm.read_factory_settings(use_empty=True)
MATS = {n: bpy.data.materials.new(n) for n in ("M_Hull", "M_HullBurnt", "M_Glass", "M_Interior")}
for m in MATS.values():
    m.use_nodes = True
MAT_ORDER = ["M_Hull", "M_HullBurnt", "M_Glass", "M_Interior"]


def new_obj(name):
    me = bpy.data.meshes.new(name)
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    for n in MAT_ORDER:
        me.materials.append(MATS[n])
    return ob


def profile(t, n):
    """Fuselage cross-section at normalised station t (0 nose .. 1 tail): list of (y, z) points, CCW."""
    if t < 0.22:   # nose: taper and droop
        s = 0.18 + 0.82 * math.sin(t / 0.22 * math.pi / 2) ** 0.8
        zoff = -0.35 * (1 - t / 0.22)
    elif t > 0.8:  # tail taper upward
        s = 1.0 - 0.45 * ((t - 0.8) / 0.2) ** 1.3
        zoff = 0.35 * (t - 0.8) / 0.2
    else:
        s, zoff = 1.0, 0.0
    w, h = 2.15 * s, 1.75 * s
    pts = []
    for k in range(n):
        a = 2 * math.pi * k / n
        c, si = math.cos(a), math.sin(a)
        # superellipse (boxy transport hull) with a flatter belly
        e = 3.2
        y = w * math.copysign(abs(c) ** (2 / e), c)
        z = h * math.copysign(abs(si) ** (2 / e), si)
        if z < 0:
            z *= 0.82
        pts.append((y, z + zoff))
    return pts


def fuselage(ob, x0, x1, L, n=48, step=0.35, jag_front=False, jag_back=False):
    bm = bmesh.new()
    uv = bm.loops.layers.uv.new("UVMap")
    rings = []
    xs = [x0 + i * step for i in range(int((x1 - x0) / step) + 1)]
    for ri, x in enumerate(xs):
        t = x / L
        ring = []
        for k, (y, z) in enumerate(profile(t, n)):
            jx = 0.0
            if jag_back and ri == len(xs) - 1:
                jx = rng.uniform(-0.9, 0.3)
            if jag_front and ri == 0:
                jx = rng.uniform(-0.3, 0.9)
            ring.append(bm.verts.new((x + jx, y, z)))
        rings.append(ring)
    burnt_from = L * 0.3
    for i in range(len(rings) - 1):
        for k in range(n):
            a, b = rings[i][k], rings[i][(k + 1) % n]
            c, d = rings[i + 1][(k + 1) % n], rings[i + 1][k]
            f = bm.faces.new((a, b, c, d))
            # scorched belly near the break and along the impact side
            zc = (a.co.z + c.co.z) / 2
            near_break = (jag_back and i > len(rings) - 5) or (jag_front and i < 4)
            f.material_index = 1 if (near_break or (zc < -0.9 and rng.random() < 0.85)) else 0
            for loop, (kk, ii) in zip(f.loops, ((k, i), (k + 1, i), (k + 1, i + 1), (k, i + 1))):
                loop[uv].uv = (kk / n * 4.0, xs[ii] / 3.0)
    # inner shell at the open break so the interior reads (two-sided material also helps)
    bm.normal_update()
    bm.to_mesh(ob.data)
    bm.free()
    for p in ob.data.polygons:
        p.use_smooth = True


def box(bm, center, size, rot=(0, 0, 0), mat=0):
    m = Matrix.LocRotScale(Vector(center), Euler(rot).to_quaternion(), Vector(size))
    res = bmesh.ops.create_cube(bm, size=1.0, matrix=m)
    for f in {f for v in res["verts"] for f in v.link_faces}:
        f.material_index = mat
    return res


def add_bm(ob, fn):
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    if not bm.loops.layers.uv:
        bm.loops.layers.uv.new("UVMap")
    fn(bm)
    # box-project UVs for everything (world-ish scale 2 m)
    uv = bm.loops.layers.uv.active
    for f in bm.faces:
        nrm = f.normal
        ax = max(range(3), key=lambda i: abs(nrm[i]))
        for l in f.loops:
            co = l.vert.co
            u, v = [(co.y, co.z), (co.x, co.z), (co.x, co.y)][ax]
            if l[uv].uv.length == 0:
                l[uv].uv = (u / 2.0, v / 2.0)
    bm.to_mesh(ob.data)
    bm.free()


def greebles(bm, x0, x1, L):
    for i in range(int((x1 - x0) / 1.6)):
        x = x0 + 0.8 + i * 1.6 + rng.uniform(-0.3, 0.3)
        t = x / L
        top = max(z for _, z in profile(t, 48))
        box(bm, (x, rng.uniform(-0.9, 0.9), top + 0.08), (rng.uniform(0.4, 1.2), rng.uniform(0.25, 0.7), 0.18), mat=0)
        if rng.random() < 0.5:
            box(bm, (x, rng.choice((-1, 1)) * 2.12, rng.uniform(-0.4, 0.6)), (rng.uniform(0.6, 1.4), 0.12, rng.uniform(0.2, 0.5)), mat=3)


def wing(bm, root_x, side, span, broken=False):
    """Swept tapered wing as a lofted thick plate. side = +1 right, -1 left."""
    n_s = 12
    prev = None
    for i in range(n_s + 1):
        s = i / n_s
        y = side * (2.0 + span * s)
        chord = 6.5 * (1 - 0.6 * s)
        xl = root_x - 2.5 * s           # sweep
        th = 0.45 * (1 - 0.65 * s)
        z = -0.4 + 0.25 * s
        pts = [(xl, y, z + th), (xl - chord, y, z + th * 0.4), (xl - chord, y, z - th * 0.3), (xl, y, z - th)]
        row = [bm.verts.new(p) for p in pts]
        if prev:
            for k in range(4):
                f = bm.faces.new((prev[k], prev[(k + 1) % 4], row[(k + 1) % 4], row[k]))
                f.material_index = 0 if rng.random() > 0.15 else 1
        prev = row
    bm.faces.new(prev).material_index = 3 if broken else 0


def nacelle(bm, cx, cy, cz, length=5.2, r=1.05, mat=0):
    n = 32
    rings = []
    for i in range(9):
        t = i / 8
        rr = r * (0.82 + 0.18 * math.sin(math.pi * min(1, t * 1.4)))
        x = cx - length * t
        rings.append([bm.verts.new((x, cy + rr * math.cos(2 * math.pi * k / n), cz + rr * math.sin(2 * math.pi * k / n))) for k in range(n)])
    for i in range(8):
        for k in range(n):
            f = bm.faces.new((rings[i][k], rings[i][(k + 1) % n], rings[i + 1][(k + 1) % n], rings[i + 1][k]))
            f.material_index = 1 if i >= 6 else mat
    # dark intake / exhaust caps
    bm.faces.new(rings[0][::-1]).material_index = 3
    bm.faces.new(rings[-1]).material_index = 3


def canopy(bm, x, z, L=4.0, w=1.5, h=0.9):
    n, m = 20, 10
    verts = []
    for i in range(m + 1):
        t = i / m
        row = []
        for k in range(n + 1):
            a = math.pi * k / n
            r = math.sin(math.pi * t) ** 0.6
            row.append(bm.verts.new((x - L * t, -math.cos(a) * w * r, z + math.sin(a) * h * r)))
        verts.append(row)
    for i in range(m):
        for k in range(n):
            f = bm.faces.new((verts[i][k], verts[i][k + 1], verts[i + 1][k + 1], verts[i + 1][k]))
            f.material_index = 2


def plate(bm, c, size, rot, mat):
    """Bent, buckled hull fragment."""
    nx, ny = 8, 6
    m = Matrix.LocRotScale(Vector(c), Euler(rot).to_quaternion(), Vector((1, 1, 1)))
    grid = []
    for i in range(nx + 1):
        row = []
        for j in range(ny + 1):
            u, v = (i / nx - 0.5) * size[0], (j / ny - 0.5) * size[1]
            z = 0.35 * math.sin(u * 0.8 + rng.random()) * (u / size[0] + 0.5) + rng.uniform(-0.05, 0.05)
            row.append(bm.verts.new(m @ Vector((u, v, z))))
        grid.append(row)
    for i in range(nx):
        for j in range(ny):
            bm.faces.new((grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1])).material_index = mat
    # thickness via solidify-like duplicate is skipped; materials are two-sided


def finish(ob, transform):
    ob.data.transform(transform)
    ob.data.update()
    for p in ob.data.polygons:
        p.use_smooth = True
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.shade_auto_smooth(angle=math.radians(35)) if hasattr(bpy.ops.object, "shade_auto_smooth") else None
    path = os.path.join(OUT, ob.name + ".glb")
    bpy.ops.export_scene.gltf(filepath=path, export_format="GLB", use_selection=True, export_materials="EXPORT", export_yup=True)
    print("PART", ob.name, len(ob.data.polygons), "faces", [round(v, 1) for v in ob.dimensions])


L = 26.0
# ---------------- front section (nose + cockpit), twisted off and pushed forward
front = new_obj("SM_Wreck_Front")
fuselage(front, 0.0, 10.5, L, jag_back=True)
add_bm(front, lambda bm: (canopy(bm, 4.6, 0.95), greebles(bm, 4.0, 10.0, L)))
# original frame has nose at x=0 pointing -X; flip so nose points +X then pose
T_front = Matrix.Translation((9.5, 3.2, 0.9)) @ Euler((math.radians(9), math.radians(-5), math.radians(17))).to_matrix().to_4x4() @ Matrix.Scale(-1, 4, (1, 0, 0))
# mirror flips winding: fix after transform
finish(front, T_front)

# ---------------- rear section with right wing stub, engines and tail fin, rolled and dug in
rear = new_obj("SM_Wreck_Rear")
fuselage(rear, 11.2, L, L, jag_front=True)
def rear_extras(bm):
    greebles(bm, 11.5, 24.0, L)
    wing(bm, 19.5, +1, 7.5)
    wing(bm, 19.5, -1, 2.2, broken=True)       # left wing sheared off near the root
    nacelle(bm, 24.0, 2.6, 0.6)
    # tail fin
    for i in range(6):
        pass
    fin = bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.LocRotScale(Vector((23.8, 0, 2.9)), Euler((0, math.radians(-25), 0)).to_quaternion(), Vector((3.2, 0.25, 2.4))))
    for f in {f for v in fin["verts"] for f in v.link_faces}:
        f.material_index = 0
add_bm(rear, rear_extras)
T_rear = Matrix.Translation((-8.0, 0.0, 0.35)) @ Euler((math.radians(-13), math.radians(3), math.radians(-6))).to_matrix().to_4x4() @ Matrix.Scale(-1, 4, (1, 0, 0))
finish(rear, T_rear)

# ---------------- detached left wing lying behind the wreck
lw = new_obj("SM_Wreck_WingLeft")
def lw_fn(bm):
    wing(bm, 0.0, -1, 7.5, broken=True)
add_bm(lw, lw_fn)
T_lw = Matrix.Translation((-24.0, -14.0, 0.6)) @ Euler((math.radians(-158), math.radians(6), math.radians(40))).to_matrix().to_4x4()
finish(lw, T_lw)

# ---------------- detached engine nacelle
eng = new_obj("SM_Wreck_Engine")
add_bm(eng, lambda bm: nacelle(bm, 0.0, 0.0, 0.0, mat=1))
T_eng = Matrix.Translation((-36.0, 7.5, 0.7)) @ Euler((math.radians(25), 0, math.radians(110))).to_matrix().to_4x4()
finish(eng, T_eng)

# ---------------- scattered hull plates along the skid path (behind the wreck, -X)
deb = new_obj("SM_Wreck_Debris")
def deb_fn(bm):
    for i in range(16):
        x = rng.uniform(-60, -12); y = rng.uniform(-9, 9) + x * 0.08
        plate(bm, (x, y, 0.15), (rng.uniform(1.0, 3.2), rng.uniform(0.8, 2.2)),
              (rng.uniform(-0.5, 0.5), rng.uniform(-0.4, 0.4), rng.uniform(0, 6.3)), rng.choice((0, 1, 1)))
    for i in range(10):
        box(bm, (rng.uniform(-50, -5), rng.uniform(-10, 10), 0.2), (rng.uniform(0.3, 1.2), rng.uniform(0.3, 0.9), rng.uniform(0.2, 0.6)),
            (rng.uniform(-0.6, 0.6), rng.uniform(-0.6, 0.6), rng.uniform(0, 6.3)), mat=rng.choice((1, 3)))
add_bm(deb, deb_fn)
finish(deb, Matrix.Identity(4))
print("SHIP_DONE")
