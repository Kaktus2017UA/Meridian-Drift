"""Procedural giant alien trees ("umbrella spires"), built with Blender's Python and exported as glTF.
Run: blender -b --python gen_alien_trees.py
Shape: curved trunk forking 4-5 times into an umbrella crown; every branch tip carries a dense rosette of
strap leaves. Two material slots: M_Bark (tiling bark UVs) and M_Leaf (UVs onto the strap-leaf islands of the
Poly Haven quiver-tree leaf atlas). Units are metres; Z up in Blender (the glTF exporter converts axes).
"""
import math, os, random
import bpy, bmesh
from mathutils import Vector, Matrix, Quaternion

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Generated", "trees")
os.makedirs(OUT, exist_ok=True)

# u centres of the strap-leaf islands in quiver_tree_01_leaf_diff (v: 0.38 base -> 0.95 tip)
LEAF_U = [0.078, 0.183, 0.29, 0.39, 0.488, 0.59, 0.69]
LEAF_HW = 0.03


def perp(d):
    a = Vector((0, 0, 1)) if abs(d.z) < 0.9 else Vector((1, 0, 0))
    u = d.cross(a).normalized()
    return u, d.cross(u).normalized()


class TreeBuilder:
    def __init__(self, seed, height):
        self.rng = random.Random(seed)
        self.H = height
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.new("UVMap")
        self.tips = []

    # ------------------------------------------------------------ tubes
    def tube(self, pts, radii, sides=16, v_scale=1.0):
        rings = []
        frames = []
        for i, p in enumerate(pts):
            d = (pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]).normalized()
            frames.append(d)
        u0, v0 = perp(frames[0])
        prev_u = u0
        vacc = 0.0
        for i, p in enumerate(pts):
            d = frames[i]
            # parallel-transport the reference vector to avoid twisting
            u = (prev_u - d * prev_u.dot(d)).normalized()
            v = d.cross(u)
            prev_u = u
            if i > 0:
                vacc += (pts[i] - pts[i - 1]).length
            ring = []
            for k in range(sides + 1):
                a = 2 * math.pi * k / sides
                # bark furrows: slight radial noise
                rr = radii[i] * (1.0 + 0.05 * math.sin(a * 5 + i * 0.7))
                ring.append((self.bm.verts.new(p + (u * math.cos(a) + v * math.sin(a)) * rr), k / sides,
                             vacc / (2 * math.pi * max(radii[0], 0.05)) * v_scale))
            rings.append(ring)
        for i in range(len(rings) - 1):
            for k in range(sides):
                a, b = rings[i][k], rings[i][k + 1]
                c, d_ = rings[i + 1][k + 1], rings[i + 1][k]
                f = self.bm.faces.new((a[0], b[0], c[0], d_[0]))
                f.material_index = 0
                for loop, src in zip(f.loops, (a, b, c, d_)):
                    loop[self.uv].uv = (src[1] * 2.0, src[2])
        # cap the end
        return rings

    def curve(self, p0, d, length, n, bend, wobble):
        pts = [p0.copy()]
        p = p0.copy(); dd = d.copy()
        for i in range(n):
            dd = (dd + Vector((0, 0, bend)) + Vector((self.rng.uniform(-wobble, wobble), self.rng.uniform(-wobble, wobble), 0))).normalized()
            p = p + dd * (length / n)
            pts.append(p.copy())
        return pts, dd

    def branch(self, p0, d, length, r0, depth):
        n = max(4, int(length / 0.45))
        pts, dend = self.curve(p0, d, length, n, 0.025 if depth > 0 else 0.06, 0.05)
        r1 = r0 * 0.68
        radii = [r0 + (r1 - r0) * (i / n) ** 0.8 for i in range(n + 1)]
        # root flare on the trunk
        if depth == self.max_depth:
            for i in range(min(4, n + 1)):
                radii[i] *= 1.0 + 0.55 * (1 - i / 4) ** 2
        self.tube(pts, radii, sides=16 if r0 > 0.15 else 10)
        end = pts[-1]
        if depth == 0:
            self.tips.append((end, dend, r1))
            return
        k = self.rng.choice((2, 3, 3)) if depth < self.max_depth else self.rng.choice((3, 4))
        az0 = self.rng.uniform(0, 2 * math.pi)
        for j in range(k):
            az = az0 + 2 * math.pi * j / k + self.rng.uniform(-0.3, 0.3)
            spread = math.radians(self.rng.uniform(28, 42))
            u, v = perp(dend)
            nd = (dend * math.cos(spread) + (u * math.cos(az) + v * math.sin(az)) * math.sin(spread)).normalized()
            nd.z = max(nd.z, 0.25)
            nd.normalize()
            self.branch(end - dend * r1 * 0.6, nd, length * self.rng.uniform(0.62, 0.74), r1 * 0.88, depth - 1)

    # ------------------------------------------------------------ leaves
    def leaf(self, base, d, length, width):
        u, v = perp(d)
        n = 9
        isl = self.rng.choice(LEAF_U)
        prev = None
        droop = self.rng.uniform(0.15, 0.35)
        twist = self.rng.uniform(-0.4, 0.4)
        side = (u * math.cos(twist) + v * math.sin(twist)).normalized()
        upn = d.cross(side).normalized()
        for i in range(n + 1):
            t = i / n
            p = base + d * (length * t) + Vector((0, 0, -droop * length * t * t))
            w = width * (1 - t) ** 0.8 + 0.004
            ridge = upn * (w * 0.25)
            row = [(self.bm.verts.new(p - side * w), isl - LEAF_HW, 0.38 + 0.57 * t),
                   (self.bm.verts.new(p + ridge), isl, 0.38 + 0.57 * t),
                   (self.bm.verts.new(p + side * w), isl + LEAF_HW, 0.38 + 0.57 * t)]
            if prev:
                for a, b in ((0, 1), (1, 2)):
                    q = (prev[a], prev[b], row[b], row[a])
                    f = self.bm.faces.new([x[0] for x in q])
                    f.material_index = 1
                    for loop, src in zip(f.loops, q):
                        loop[self.uv].uv = (src[1], 1.0 - src[2])
            prev = row

    def rosettes(self, per_tip):
        for end, d, r in self.tips:
            for i in range(per_tip):
                el = math.radians(self.rng.uniform(-5, 80))
                az = self.rng.uniform(0, 2 * math.pi)
                dd = Vector((math.cos(az) * math.cos(el), math.sin(az) * math.cos(el), math.sin(el)))
                L = self.rng.uniform(1.5, 2.7) * (self.H / 18.0)
                self.leaf(end + dd * r * 0.5, dd, L, 0.10 * (self.H / 18.0) + 0.03)

    def build(self, max_depth=4, per_tip=34):
        self.max_depth = max_depth
        lean = Vector((self.rng.uniform(-0.12, 0.12), self.rng.uniform(-0.12, 0.12), 1)).normalized()
        self.branch(Vector((0, 0, -0.6)), lean, self.H * 0.40, self.H * 0.048, max_depth)
        self.rosettes(per_tip)

    def to_object(self, name, mat_bark, mat_leaf):
        me = bpy.data.meshes.new(name)
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        self.bm.to_mesh(me)
        self.bm.free()
        ob = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(ob)
        me.materials.append(mat_bark); me.materials.append(mat_leaf)
        for p in me.polygons:
            p.use_smooth = True
        return ob


bpy.ops.wm.read_factory_settings(use_empty=True)
mb = bpy.data.materials.new("M_Bark"); ml = bpy.data.materials.new("M_Leaf")
mb.use_nodes = True; ml.use_nodes = True
ml.use_backface_culling = False
specs = [("SM_AlienUmbrellaTree_A", 11, 15.0, 4, 58), ("SM_AlienUmbrellaTree_B", 23, 19.0, 4, 64),
         ("SM_AlienUmbrellaTree_C", 37, 24.0, 5, 40)]
for name, seed, h, depth, per in specs:
    for o in list(bpy.context.scene.collection.objects):
        bpy.data.objects.remove(o, do_unlink=True)
    tb = TreeBuilder(seed, h)
    tb.build(depth, per)
    ob = tb.to_object(name, mb, ml)
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.export_scene.gltf(filepath=os.path.join(OUT, name + ".glb"), export_format="GLB", use_selection=True,
                              export_materials="EXPORT", export_yup=True)
    print("TREE", name, "tris", sum(len(p.vertices) - 2 for p in ob.data.polygons), "tips", len(tb.tips),
          "bbox", [round(v, 1) for v in ob.dimensions])
