"""(Runs inside Unreal, editor world) Building sites, staged structures and harvestable resource nodes around the wreck.
  * SimNode actors (tags sim_node:<id>, node_type:tree|rock|scrap|bush) + hidden stumps the bridge shows after felling,
  * SimBuild actors (tags sim_build:<project>, sim_part:<n>): the finished structures, hidden until the story builds them,
  * carry props (SimPool res_wood/res_stone/res_scrap/res_fiber),
  * clears scattered plants/stones from the sites and from inside the wreck,
  * writes the site positions to site.json for the harness. Idempotent (tag AP_Res). Run after PCG generation."""
import json
import math
import os
import random

import unreal

EAL = unreal.EditorAssetLibrary
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
SMES = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
AT = unreal.AssetToolsHelpers.get_asset_tools()
MEL = unreal.MaterialEditingLibrary
PR, NAU, TR = unreal.GeometryScript_Primitives, unreal.GeometryScript_NewAssetUtils, unreal.GeometryScript_MeshTransforms
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
ROOT = os.path.join(PROJ, "Tools", "SurvivalSim")
SITE = json.load(open(os.path.join(ROOT, "site.json"), encoding="utf-8"))
TAG, D, M = "AP_Res", "/Game/AlienPlanet/Build", 100.0
MAT = "/Game/AlienPlanet/Materials"
rng = random.Random(58)
world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
V, R = unreal.Vector, lambda p=0, y=0, r=0: unreal.Rotator(roll=r, pitch=p, yaw=y)


def tags(a):
    return [str(t) for t in a.tags]


for a in EAS.get_all_level_actors():
    if TAG in tags(a):
        EAS.destroy_actor(a)

TERRAIN_IGN = [a for a in EAS.get_all_level_actors() if not a.get_actor_label().startswith("T_near_")]


def ground(x, y):
    """Terrain height and normal at (x, y) cm."""
    for dx in (0, 13, -17):
        h = unreal.SystemLibrary.line_trace_single(world, V(x + dx, y, 200000), V(x + dx, y, -200000), unreal.TraceTypeQuery.ECC_VISIBILITY,
                                                   True, TERRAIN_IGN, unreal.DrawDebugTrace.NONE, True)
        if h:
            t = h.to_tuple()
            return t[4].z, t[6]
    raise RuntimeError(f"no ground at {x} {y}")


def local(lx, ly):
    """Site-local real metres (nose = +x) -> world cm."""
    yaw = math.radians(SITE["site_yaw"])
    return ((SITE["site_m"][0] + lx * math.cos(yaw) - ly * math.sin(yaw)) * M, (SITE["site_m"][1] + lx * math.sin(yaw) + ly * math.cos(yaw)) * M)


# ---------------------------------------------------------------- small building-kit meshes and materials
def emissive(name, rgb, power):
    path = f"{MAT}/{name}"
    if EAL.does_asset_exist(path):
        return EAL.load_asset(path)
    m = AT.create_asset(name, MAT, unreal.Material, unreal.MaterialFactoryNew())
    m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_UNLIT)
    c = MEL.create_material_expression(m, unreal.MaterialExpressionConstant3Vector, -300, 0)
    c.set_editor_property("constant", unreal.LinearColor(rgb[0] * power, rgb[1] * power, rgb[2] * power, 1))
    MEL.connect_material_property(c, "", unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    MEL.recompile_material(m)
    EAL.save_loaded_asset(m)
    return m


BARK = EAL.load_asset(f"{MAT}/Instances/Trees/MI_AP_TreeBark")
HULL = EAL.load_asset(f"{MAT}/Instances/Ship/MI_Ship_Hull")
BURNT = EAL.load_asset(f"{MAT}/Instances/Ship/MI_Ship_HullBurnt")
FLAME, REDLIGHT = emissive("M_AP_Flame", (1.0, 0.32, 0.05), 60.0), emissive("M_AP_RedLamp", (1.0, 0.03, 0.02), 80.0)
PO = unreal.GeometryScriptPrimitiveOptions()


def kit(name, build, mat):
    path = f"{D}/{name}"
    if not EAL.does_asset_exist(path):
        dm = unreal.new_object(unreal.DynamicMesh)
        build(dm)
        o = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
        NAU.create_new_static_mesh_asset_from_mesh(dm, path, o)
        sm = EAL.load_asset(path)
        SMES.remove_collisions(sm)
        SMES.add_simple_collisions(sm, unreal.ScriptCollisionShapeType.BOX)
    sm = EAL.load_asset(path)
    sm.set_material(0, mat)
    EAL.save_loaded_asset(sm, False)
    return sm


BASE = unreal.GeometryScriptPrimitiveOriginMode.BASE
I = unreal.Transform()
POLE = kit("SM_Kit_Pole", lambda d: PR.append_cylinder(d, PO, I, 6.0, 100.0, 10, 0, True, BASE), BARK)          # 1 m, scale Z
LOG = kit("SM_Kit_Log", lambda d: PR.append_cylinder(d, PO, unreal.Transform(location=V(-80, 0, 15), rotation=R(p=-90)), 14.0, 160.0, 12, 0, True, BASE), BARK)
PANEL = kit("SM_Kit_Panel", lambda d: PR.append_box(d, PO, I, 200.0, 120.0, 4.0, 4, 3, 0, BASE), HULL)
PLANK = kit("SM_Kit_Plank", lambda d: PR.append_box(d, PO, I, 200.0, 22.0, 5.0, 0, 0, 0, BASE), BARK)
SCRAP = kit("SM_Kit_Scrap", lambda d: PR.append_box(d, PO, I, 150.0, 95.0, 5.0, 3, 3, 0, BASE), BURNT)
CONE = kit("SM_Kit_Flame", lambda d: PR.append_cone(d, PO, I, 16.0, 1.0, 60.0, 10, 3, True, BASE), FLAME)
LAMP = kit("SM_Kit_Lamp", lambda d: PR.append_box(d, PO, I, 12.0, 12.0, 16.0, 0, 0, 0, BASE), REDLIGHT)
SOIL_MAT = EAL.load_asset(f"{MAT}/M_AP_Scan")


def scan(species, part=None):
    for p in EAL.list_assets(f"/Game/AlienPlanet/Scans/{species}", recursive=True):
        a = EAL.load_asset(p)
        if isinstance(a, unreal.StaticMesh) and (part is None or part in a.get_name()):
            return a
    raise RuntimeError(species)


def item_mesh(typ):
    return EAL.load_asset(f"/Game/AlienPlanet/Props/Merged/SM_Item_{typ}")


STONES = [scan("namaqualand_boulder_05"), scan("namaqualand_boulder_06")]


def place(sm, x, y, z, rot=None, scale=(1, 1, 1), label="", tg=(), folder="AlienPlanet/Resources", collision="BlockAll", nav=True):
    a = EAS.spawn_actor_from_class(unreal.StaticMeshActor, V(x, y, 500000))
    a.set_actor_location_and_rotation(V(x, y, z), rot or R(), False, False)
    a.set_actor_scale3d(V(*scale))
    c = a.static_mesh_component
    c.set_static_mesh(sm)
    c.set_mobility(unreal.ComponentMobility.MOVABLE)
    c.set_collision_profile_name(collision)
    c.set_editor_property("can_ever_affect_navigation", nav)
    a.set_actor_label(label)
    a.set_folder_path(folder)
    a.tags = [unreal.Name(TAG)] + [unreal.Name(t) for t in tg]
    return a


# ---------------------------------------------------------------- choose flat, free building sites near the wreck
WRECK = [(-48, 14, -14, 12), (-3, 18, -8, 6), (-55, -38, 8, 22)]      # local metres: rear hull, cockpit, wing (x0, x1, y0, y1)
taken = [a.get_actor_location() for a in EAS.get_all_level_actors() if "SimItem" in tags(a) or "AP_Hero" in tags(a)]


def flatness(x, y, r):
    zs = [ground(x + r * M * math.cos(k * math.pi / 4), y + r * M * math.sin(k * math.pi / 4))[0] for k in range(8)] + [ground(x, y)[0]]
    return max(zs) - min(zs)


def free_spot(lx, ly, r, spread=26):
    best = None
    for k in range(120):
        ang, d = rng.uniform(0, 2 * math.pi), spread * math.sqrt(k / 120)
        px, py = lx + d * math.cos(ang), ly + d * math.sin(ang)
        if any(x0 - r < px < x1 + r and y0 - r < py < y1 + r for x0, x1, y0, y1 in WRECK):
            continue
        x, y = local(px, py)
        if any(math.hypot(x - t.x, y - t.y) < (r + 2.0) * M for t in taken):
            continue
        z, n = ground(x, y)
        if z < 180:
            continue
        s = flatness(x, y, r) + d * 2.0
        if best is None or s < best[0]:
            best = (s, x, y, z)
    if best is None:
        raise RuntimeError(f"no free spot near {lx} {ly}")
    taken.append(V(best[1], best[2], best[3]))
    return best[1:]


gen = next((a for a in EAS.get_all_level_actors() if "sim_id:generator_1" in tags(a)), None)
gl = gen.get_actor_location()
SITES = {"camp": free_spot(20, -22, 3.5), "shelter": free_spot(4, -28, 5.0), "water_still": free_spot(32, -14, 3.0),
         "food_plot": free_spot(-14, -32, 4.0)}
bx, by = gl.x, gl.y
cand = []
for k in range(16):
    x, y = bx + 560 * math.cos(k * math.pi / 8), by + 560 * math.sin(k * math.pi / 8)
    if not any(math.hypot(x - t.x, y - t.y) < 350 for t in taken if math.hypot(t.x - bx, t.y - by) > 10):
        cand.append((flatness(x, y, 1.5), x, y, ground(x, y)[0]))
SITES["distress_beacon"] = min(cand)[1:]
count = {}


def part(project, sm, dx, dy, dz, rot=None, scale=(1, 1, 1), collision="BlockAll", idx=None, yaw=0.0, nav=False, extra=()):
    """One piece of a structure. dx, dy, dz in metres from the site centre, standing on the real ground under it."""
    cx, cy, cz = SITES[project]
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    x, y = cx + (dx * c - dy * s) * M, cy + (dx * s + dy * c) * M
    n = count.get(project, 0) if idx is None else idx
    count[project] = max(count.get(project, 0), n + 1)
    rr = rot or R()
    return place(sm, x, y, cz + dz * M, unreal.Rotator(roll=rr.roll, pitch=rr.pitch, yaw=rr.yaw + yaw), scale, f"Build_{project}_{n}",
                 ["SimBuild", f"sim_build:{project}", f"sim_part:{n}", *extra], "AlienPlanet/Resources/Build", collision, nav)


def post(project, dx, dy, h, yaw=0.0, lean=0.0, sc=1.0):
    cx, cy, cz = SITES[project]
    c, s = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    z = ground(cx + (dx * c - dy * s) * M, cy + (dx * s + dy * c) * M)[0]
    return part(project, POLE, dx, dy, (z - cz) / M - 0.35, R(p=lean), (sc, sc, h + 0.35), yaw=yaw, nav=True)


def light(project, dz, color, lumens, radius):
    cx, cy, cz = SITES[project]
    lt = EAS.spawn_actor_from_class(unreal.PointLight, V(cx, cy, cz + dz * M))
    lc = lt.get_editor_property("point_light_component")
    lc.set_mobility(unreal.ComponentMobility.MOVABLE)
    lc.set_editor_property("intensity_units", unreal.LightUnits.LUMENS)
    lc.set_editor_property("intensity", lumens)
    lc.set_editor_property("attenuation_radius", radius)
    lc.set_editor_property("light_color", unreal.Color(r=color[0], g=color[1], b=color[2], a=255))
    lc.set_visibility(False)
    lt.set_actor_label(f"BuildLight_{project}")
    lt.tags = [unreal.Name(t) for t in (TAG, "SimBuildLight", f"sim_build:{project}")]
    lt.set_folder_path("AlienPlanet/Resources/Build")


# ---- camp: stone ring, seats, then the fire
for k in range(9):
    a = k * 2 * math.pi / 9
    part("camp", STONES[k % 2], 0.75 * math.cos(a), 0.75 * math.sin(a), -0.04, R(y=k * 53), (0.32, 0.32, 0.32), "NoCollision")
for k, (dx, dy, y) in enumerate(((2.1, 0, 90), (-1.1, 1.85, 30), (-1.1, -1.85, -30))):
    part("camp", LOG, dx, dy, 0.0, R(y=y), (1.0, 1.15, 1.15), "BlockAll", nav=True)
for k in range(3):
    part("camp", LOG, 0.15 * math.cos(k * 2.1), 0.15 * math.sin(k * 2.1), 0.02, R(y=k * 60), (0.5, 0.45, 0.45), "NoCollision")
for k in range(4):
    part("camp", CONE, 0.14 * math.cos(k * 1.6), 0.14 * math.sin(k * 1.6), 0.15, R(y=k * 40), (0.9 - 0.12 * k, 0.9 - 0.12 * k, 1.1 + 0.15 * k),
         "NoCollision", idx=15, extra=["sim_flame"])
light("camp", 0.9, (255, 150, 70), 90000.0, 1900.0)

# ---- shelter: lean-to of hull panels on poles, open towards the fire
cx, cy, cz = SITES["shelter"]
SY = math.degrees(math.atan2(SITES["camp"][1] - cy, SITES["camp"][0] - cx)) - 90.0     # local +y faces the camp fire
for dx in (-2.0, 2.0):
    post("shelter", dx, 1.5, 2.5, SY)
for dx in (-2.0, 2.0):
    post("shelter", dx, -1.5, 1.5, SY)
part("shelter", POLE, -2.15, 1.5, 2.42, R(p=-90), (1.0, 1.0, 4.3), yaw=SY)
part("shelter", POLE, -2.15, -1.5, 1.42, R(p=-90), (1.0, 1.0, 4.3), yaw=SY)
for dx in (-1.9, -0.65, 0.65, 1.9):
    part("shelter", POLE, dx, -1.75, 1.36, R(y=90, p=-71.6), (0.8, 0.8, 3.55), yaw=SY)
for k, dx in enumerate((-1.45, 0.0, 1.45)):
    part("shelter", PANEL, dx, -0.02, 2.06 + 0.012 * k, R(y=90, p=18.4), (1.75, 1.28, 1.0), yaw=SY)
for k, dx in enumerate((-1.0, 1.0)):
    part("shelter", PANEL, dx, -1.56, 0.62, R(r=88), (1.02, 1.15, 1.0), yaw=SY, nav=True)
for dx, sg in ((-2.06, 1), (2.06, -1)):
    part("shelter", PANEL, dx, -0.25, 0.68, R(y=90, r=sg * 88), (1.15, 1.15, 1.0), yaw=SY, nav=True)
for k in range(6):
    part("shelter", item_mesh("firewood"), -1.7 + 0.68 * k, -0.3 + 0.25 * (k % 2), 2.22, R(y=90 + k * 9, p=18.4), (1.0, 1.1, 0.5), "NoCollision", yaw=SY)
for dx in (-0.95, 0.95):
    part("shelter", PLANK, dx, -0.3, 0.08, R(y=90), (1.0, 3.4, 1.6), "NoCollision", yaw=SY)

# ---- water still: stone hearth, tripod with pot, canisters
for k in range(6):
    part("water_still", STONES[k % 2], 0.5 * math.cos(k), 0.5 * math.sin(k), -0.04, R(y=k * 70), (0.3, 0.3, 0.3), "NoCollision")
for k in range(3):
    a = k * 2 * math.pi / 3
    part("water_still", POLE, 0.85 * math.cos(a), 0.85 * math.sin(a), -0.1, R(y=math.degrees(a), p=24), (0.6, 0.6, 2.1), "NoCollision")
part("water_still", item_mesh("cooking_pot"), 0, 0, 0.75, R(), (1.6, 1.6, 1.6), "NoCollision")
part("water_still", PANEL, 1.5, 0.0, 0.45, R(y=90), (0.6, 0.6, 1.0), "BlockAll", nav=True)
for dy in (-0.3, 0.3):
    part("water_still", EAL.load_asset("/Game/AlienPlanet/Props/plastic_jerrycan_2k/StaticMeshes/plastic_jerrycan_2k") or item_mesh("power_cell"),
         1.5, dy, 0.5, R(y=dy * 80), (1, 1, 1), "NoCollision")

# ---- distress beacon: braced mast with a red lamp
for k in range(3):
    a = k * 2 * math.pi / 3
    part("distress_beacon", STONES[k % 2], 0.35 * math.cos(a), 0.35 * math.sin(a), -0.05, R(y=k * 90), (0.45, 0.45, 0.45), "BlockAll", nav=True)
for k in range(3):
    part("distress_beacon", POLE, 0, 0, -0.4 + 2.2 * k, R(), (1.2 - 0.25 * k, 1.2 - 0.25 * k, 2.6), "BlockAll")
for k in range(3):
    a = k * 2 * math.pi / 3 + 0.5
    part("distress_beacon", POLE, 1.5 * math.cos(a), 1.5 * math.sin(a), -0.1, R(y=math.degrees(a), p=33), (0.5, 0.5, 2.8), "NoCollision")
part("distress_beacon", PANEL, 0.55, 0.0, 0.5, R(p=60), (0.4, 0.6, 1.0), "NoCollision")
part("distress_beacon", LAMP, 0, 0, 6.5, R(), (1.3, 1.3, 1.3), "NoCollision", extra=["sim_blink"])
light("distress_beacon", 6.7, (255, 30, 20), 60000.0, 2500.0)

# ---- food plot: log border, beds, then the plants
for dx, dy, y, l in ((0, 1.7, 0, 2.6), (0, -1.7, 0, 2.6), (2.1, 0, 90, 2.1), (-2.1, 0, 90, 2.1)):
    part("food_plot", LOG, dx, dy, -0.08, R(y=y), (l, 0.8, 0.8), "NoCollision")
for dy in (-0.9, 0.0, 0.9):
    part("food_plot", STONES[0], 0.0, dy, -0.26, R(), (2.6, 0.75, 0.75), "NoCollision")
for k in range(9):
    part("food_plot", scan("cheiridopsis_succulent", "_h_"), -1.3 + 1.3 * (k % 3), -0.9 + 0.9 * (k // 3), 0.06, R(y=k * 40), (1.2, 1.2, 1.5), "NoCollision")

# stockpiles that appear while materials are being delivered
for pk, (sx_, sy_, sz_) in SITES.items():
    for k, (res, sm, sc) in enumerate((("wood", LOG, 0.9), ("stone", STONES[0], 0.5), ("scrap", SCRAP, 0.7), ("fiber", item_mesh("firewood"), 0.7))):
        for j in range(3):
            x, y = sx_ + 330 + 45 * (j % 3), sy_ - 160 + 110 * k
            place(sm, x, y, ground(x, y)[0] + 2 + (16 if j == 2 else 0), R(y=90 + 8 * j), (sc, sc, sc), f"Pile_{pk}_{res}_{j}",
                  ["SimPile", f"sim_build:{pk}", f"sim_res:{res}", f"sim_part:{j}"], "AlienPlanet/Resources/Piles", "NoCollision", False)

# ---------------------------------------------------------------- resource nodes
NODES = []
quiver = [scan("quiver_tree_01"), scan("quiver_tree_02")]
bush = [scan("othonna_cerarioides", "_a"), scan("othonna_cerarioides", "_b"), scan("searsia_lucida", "_d_")]
rocks = [scan("namaqualand_boulder_02"), scan("namaqualand_boulder_04"), scan("namaqualand_boulder_03")]


def node(kind, n, spots, meshes, scale, sink, tilt=3):
    for k in range(n):
        lx, ly, spread = spots[k % len(spots)]
        x, y, z = free_spot(lx, ly, 1.6, spread)
        sc = rng.uniform(*scale)
        sm = meshes[k % len(meshes)]
        nid = f"{kind}_{k + 1}"
        rot = R(p=rng.uniform(-tilt, tilt), y=rng.uniform(0, 360), r=rng.uniform(-tilt, tilt))
        place(sm, x, y, z - sink * sc, rot, (sc, sc, sc), f"Node_{nid}", ["SimNode", f"sim_node:{nid}", f"node_type:{kind}"], "AlienPlanet/Resources/Nodes")
        if kind == "tree":
            place(POLE, x, y, z - 10, R(), (2.6, 2.6, 0.55), f"Stump_{nid}", ["SimStump", f"sim_node:{nid}"], "AlienPlanet/Resources/Nodes", "NoCollision", False)
        NODES.append((nid, x, y, z))


node("tree", 18, [(45, -45, 30), (20, -62, 28), (-30, -55, 28), (60, 5, 26), (-5, 55, 28)], quiver, (2.1, 3.2), 8)
node("rock", 12, [(48, -20, 26), (-45, -40, 26), (30, 40, 26), (-70, 20, 26)], rocks, (0.7, 1.1), 14)
node("bush", 14, [(35, -38, 28), (8, -50, 28), (-25, -42, 28), (40, 18, 26)], bush, (0.8, 1.2), 4)
for k in range(10):
    x, y, z = free_spot(-62 + 7 * (k % 5), -10 + 18 * (k // 5), 1.6, 18)
    nid = f"scrap_{k + 1}"
    place(SCRAP, x, y, z + 10, R(p=rng.uniform(12, 35), y=rng.uniform(0, 360), r=rng.uniform(-10, 10)), (1.0, 1.0, 1.0), f"Node_{nid}",
          ["SimNode", f"sim_node:{nid}", "node_type:scrap"], "AlienPlanet/Resources/Nodes")
    NODES.append((nid, x, y, z))

# carry props
px, py = local(-64, 60)
for k, (res, sm, sc) in enumerate((("wood", LOG, 0.75), ("stone", STONES[1], 0.4), ("scrap", SCRAP, 0.5), ("fiber", item_mesh("firewood"), 0.6))):
    for j in range(4):
        a = place(sm, px + 100 * j, py + 100 * k, ground(px, py)[0] - 4000, R(), (sc, sc, sc), f"Carry_{res}_{j}", ["SimPool", f"sim_type:res_{res}"],
                  "AlienPlanet/Resources/Pool", "NoCollision", False)
        a.set_actor_hidden_in_game(True)

# ---------------------------------------------------------------- clear scattered instances from sites, nodes and the wreck
keep_out = [(x, y, r * M) for pk, r in (("camp", 4.5), ("shelter", 5.5), ("water_still", 3.5), ("food_plot", 4.5), ("distress_beacon", 3.0))
            for x, y, z in (SITES[pk],)] + [(x, y, 230.0) for _, x, y, _ in NODES]
for x0, x1, y0, y1 in WRECK[:2]:
    for ix in range(int(x0), int(x1), 4):
        for iy in range(int(y0), int(y1), 4):
            keep_out.append((*local(ix, iy), 300.0))
removed = 0
for vol in EAS.get_all_level_actors():
    if vol.get_actor_label() != "PCG_AP_Biome":
        continue
    for c in vol.get_components_by_class(unreal.InstancedStaticMeshComponent):
        hit = set()
        for x, y, r in keep_out:
            hit.update(c.get_instances_overlapping_sphere(V(x, y, ground(x, y)[0]), r, True))
        if hit:
            c.remove_instances(sorted(hit, reverse=True))
            removed += len(hit)
print("cleared instances", removed)

SITE["build_sites"] = {k: [round(v[0] / M, 2), round(v[1] / M, 2)] for k, v in SITES.items()}
SITE["shelter_front"] = [round((cx + 260 * math.cos(math.radians(SY + 90))) / M, 2), round((cy + 260 * math.sin(math.radians(SY + 90))) / M, 2)]
json.dump(SITE, open(os.path.join(ROOT, "site.json"), "w", encoding="utf-8"), indent=2)
print("sites", SITE["build_sites"], "parts", count, "nodes", len(NODES))
unreal.SystemLibrary.execute_console_command(world, "RebuildNavigation")
LES.save_current_level()
print("RESOURCES_OK")
