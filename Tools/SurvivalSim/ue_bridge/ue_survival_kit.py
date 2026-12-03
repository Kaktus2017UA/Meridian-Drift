"""(Runs inside Unreal, editor world) Survival kit: power, lights, tools and food.
  * imports the CC0 Poly Haven models used by catalogue items that have no mesh yet,
  * places the kit's starting items around the wreck, debris field and grove (tag AP_Kit, re-placed on every run),
  * tops up the hidden prop pools so every catalogue type can be spawned by the story (tag SimActor + SimPool),
  * attaches a switchable PointLight (hidden until the story switches it on) to every floodlight / lantern actor.
Run after ue_sim_actors.py (which rebuilds the pools). Idempotent."""
import glob
import json
import math
import os

import unreal

EAL = unreal.EditorAssetLibrary
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
AT = unreal.AssetToolsHelpers.get_asset_tools()
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
ROOT = os.path.join(PROJ, "Tools", "SurvivalSim")
PH = os.path.join(PROJ, "SourceAssets", "PolyHaven")
CAT = json.load(open(os.path.join(ROOT, "catalog.json"), encoding="utf-8"))
SITE = json.load(open(os.path.join(ROOT, "site.json"), encoding="utf-8"))
TAG = "AP_Kit"

# site-local metres (same frame as the crash site's starting supplies; ship nose = +x)
KIT_ITEMS = [
    ("power_cell", 3, -11), ("floodlight", 6, -12), ("lantern", 1, -9),          # comms-console side
    ("floodlight", -3, 12), ("fuel_can", -8, 10.5),                               # beside the generator
    ("equipment_crate", -20, -10), ("food_pack", -12, -11), ("food_pack", -5, 11.5),
    ("firewood", -34, 3), ("firewood", -38, -5), ("firewood", -31, 7),             # debris field
]
GROVE_ITEMS = [("tree_pod", 0, 0), ("tree_pod", 2, 1.5), ("firewood", -3, 2)]      # world metres from the grove
POOLS = {"ration_can": 12, "water_jug": 8, "medkit": 6, "fuel_can": 6, "tree_pod": 14, "firewood": 8, "lantern": 3, "food_pack": 4, "floodlight": 2, "power_cell": 2,
         "equipment_crate": 2, "axe": 2, "handsaw": 2, "shovel": 2, "cooking_pot": 2}

world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def tags(a):
    return [str(t) for t in a.tags]


# ---------------------------------------------------------------- imports
def mesh_folder(name):
    for f in (f"/Game/AlienPlanet/Props/{name}_2k", f"/Game/AlienPlanet/Props/{name}"):
        if EAL.does_directory_exist(f) and EAL.list_assets(f, recursive=True):
            return f
    return None


tasks = []
for typ, info in CAT["items"].items():
    if mesh_folder(info["mesh"]):
        continue
    files = glob.glob(os.path.join(PH, "models", info["mesh"], "*.gltf"))
    if not files:
        raise RuntimeError(f"model {info['mesh']} not downloaded (run Tools/AlienPlanet/fetch_polyhaven.py)")
    t = unreal.AssetImportTask()
    t.filename, t.destination_path = files[0], "/Game/AlienPlanet/Props"
    t.automated, t.replace_existing, t.save = True, True, True
    tasks.append(t)
if tasks:
    AT.import_asset_tasks(tasks)
    print("imported", len(tasks), "models")

MESH = {}
for typ, info in CAT["items"].items():
    f = mesh_folder(info["mesh"])
    for p in EAL.list_assets(f, recursive=True):
        a = EAL.load_asset(p)
        if isinstance(a, unreal.StaticMesh):
            ns = a.get_editor_property("nanite_settings")
            if not ns.enabled:
                ns.enabled = True
                a.set_editor_property("nanite_settings", ns)
                EAL.save_loaded_asset(a)
            MESH[typ] = a
            break
    merged = f"/Game/AlienPlanet/Props/Merged/SM_Item_{typ}"      # whole model (see ue_fix_meshes.py)
    if EAL.does_asset_exist(merged):
        MESH[typ] = EAL.load_asset(merged)


# ---------------------------------------------------------------- helpers
def ground(x, y):
    for dx in (0, 37, -53):
        h = unreal.SystemLibrary.line_trace_single(world, unreal.Vector(x + dx, y, 200000), unreal.Vector(x + dx, y, -200000),
                                                   unreal.TraceTypeQuery.ECC_VISIBILITY, True, [], unreal.DrawDebugTrace.NONE, True)
        if h:
            return h.to_tuple()[4].z
    return SITE["ground_cm"]


def site_local(lx, ly):
    sx, sy = SITE["site_m"]
    yaw = math.radians(SITE["site_yaw"]); sc = SITE.get("ship_scale", 1.6)
    lx, ly = lx * sc, ly * sc
    return (sx + lx * math.cos(yaw) - ly * math.sin(yaw)) * 100, (sy + lx * math.sin(yaw) + ly * math.cos(yaw)) * 100


def spawn_prop(typ, x, y, z, label, tag_list, hidden=False, yaw=0.0):
    a = EAS.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(x, y, 500000))
    a.set_actor_location(unreal.Vector(x, y, z), False, False)
    a.set_actor_rotation(unreal.Rotator(roll=0, pitch=0, yaw=yaw), False)
    c = a.static_mesh_component
    c.set_static_mesh(MESH[typ])
    c.set_mobility(unreal.ComponentMobility.MOVABLE)
    c.set_collision_profile_name("BlockAll" if not CAT["items"][typ].get("carry", True) else "OverlapAllDynamic")
    if hidden:
        a.set_actor_hidden_in_game(True)
        a.set_actor_enable_collision(False)
    a.set_actor_label(label)
    a.tags = [unreal.Name(t) for t in tag_list]
    return a


# ---------------------------------------------------------------- clean previous kit actors (items + lights)
for a in EAS.get_all_level_actors():
    if TAG in tags(a):
        EAS.destroy_actor(a)
existing_ids = set()
for a in EAS.get_all_level_actors():
    for t in tags(a):
        if t.startswith("sim_id:"):
            existing_ids.add(t[7:])

# ---------------------------------------------------------------- starting kit items
count = {}


def next_id(typ):
    k = count.get(typ, 0)
    while True:
        k += 1
        if f"{typ}_{k}" not in existing_ids:
            count[typ] = k
            existing_ids.add(f"{typ}_{k}")
            return f"{typ}_{k}"


gx, gy = CAT["places"]["grove"]["world_m"]
placements = [(typ, *site_local(lx, ly)) for typ, lx, ly in KIT_ITEMS] + [(typ, (gx + dx) * 100, (gy + dy) * 100) for typ, dx, dy in GROVE_ITEMS]
for typ, x, y in placements:
    sid = next_id(typ)
    a = spawn_prop(typ, x, y, ground(x, y) + 1, f"Item_{sid}", [TAG, "SimItem", f"sim_id:{sid}", f"sim_type:{typ}"],
                   yaw=(x * 0.37 + y * 0.53) % 360)
    a.set_folder_path("AlienPlanet/CrashSite/Kit")
    print("ITEM", sid, round(x), round(y))

# ---------------------------------------------------------------- pools: top up to the wanted count per type
pool_n = {}
for a in EAS.get_all_level_actors():
    if "SimPool" in tags(a):
        typ = next((t[9:] for t in tags(a) if t.startswith("sim_type:")), None)
        pool_n[typ] = pool_n.get(typ, 0) + 1
px, py = site_local(-40, 34)
gz = ground(px, py)
made = 0
for typ in CAT["items"]:
    want = POOLS.get(typ, 4 if typ != "fire_pit" else 2)
    for k in range(pool_n.get(typ, 0), want):
        a = spawn_prop(typ, px + made * 60, py, gz - 3000, f"SimPool_{typ}_{k}", ["SimActor", "SimPool", f"sim_type:{typ}"], hidden=True)
        a.set_folder_path("AlienPlanet/Simulation/Pool")
        made += 1
print("pool actors added", made)

# ---------------------------------------------------------------- existing items and pools: use the whole model
for a in EAS.get_all_level_actors():
    typ = next((t[9:] for t in tags(a) if t.startswith("sim_type:")), None)
    if isinstance(a, unreal.StaticMeshActor) and typ in MESH and a.static_mesh_component.static_mesh != MESH[typ]:
        a.static_mesh_component.set_static_mesh(MESH[typ])
        for c in a.get_attached_actors():
            if isinstance(c, unreal.PointLight):
                EAS.destroy_actor(c)          # re-created below at the right height

# ---------------------------------------------------------------- switchable lights on every light-type actor
n_lights = 0
for a in EAS.get_all_level_actors():
    if not isinstance(a, unreal.StaticMeshActor):
        continue
    typ = next((t[9:] for t in tags(a) if t.startswith("sim_type:")), None)
    li = CAT["items"].get(typ, {}).get("light") if typ else None
    if not li:
        continue
    old = [c for c in a.get_attached_actors() if isinstance(c, unreal.PointLight)]
    if old:
        lt = old[0]          # already has one: just refresh its settings from the catalogue
    else:
        o, ext = a.get_actor_bounds(False)
        z = min(o.z + ext.z, a.get_actor_location().z + li["height"] * 100)
        lt = EAS.spawn_actor_from_class(unreal.PointLight, unreal.Vector(o.x, o.y, 500000))
        lt.set_actor_location(unreal.Vector(o.x, o.y, z), False, False)
    lc = lt.get_editor_property("point_light_component")
    lc.set_mobility(unreal.ComponentMobility.MOVABLE)
    lc.set_editor_property("intensity_units", unreal.LightUnits.LUMENS)
    lc.set_editor_property("intensity", float(li["intensity"]))
    lc.set_editor_property("attenuation_radius", li["radius_m"] * 100.0)
    lc.set_editor_property("light_color", unreal.Color(r=int(li["color"][0] * 255), g=int(li["color"][1] * 255), b=int(li["color"][2] * 255), a=255))
    lc.set_editor_property("cast_shadows", typ == "floodlight")
    lc.set_editor_property("source_radius", 12.0 if typ == "floodlight" else 4.0)
    lc.set_visibility(False)
    lt.attach_to_actor(a, "", unreal.AttachmentRule.KEEP_WORLD, unreal.AttachmentRule.KEEP_WORLD, unreal.AttachmentRule.KEEP_WORLD, False)
    lt.set_actor_label(f"Light_{a.get_actor_label()}")
    lt.tags = [unreal.Name(t) for t in ((TAG,) if TAG in tags(a) else ("SimActor",) if "SimActor" in tags(a) else ("AP_Crash",))] + [unreal.Name("SimLight")]
    lt.set_folder_path("AlienPlanet/Simulation/Lights")
    n_lights += 1
print("lights attached", n_lights)

unreal.EditorLevelLibrary.editor_invalidate_viewports() if hasattr(unreal.EditorLevelLibrary, "editor_invalidate_viewports") else None
unreal.SystemLibrary.execute_console_command(world, "RebuildNavigation")
LES.save_current_level()
print("SURVIVAL_KIT_OK")
