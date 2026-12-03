"""(Runs inside Unreal) Crash site for the survival simulation:
imports the procedural wreck + CC0 props, builds ship materials, places the wreck, starting supplies, a navmesh
volume and moves the PlayerStart next to the wreck. Idempotent (actors tagged AP_Crash)."""
import glob, json, math, os, unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
GEN = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated", "ship")
PH = os.path.join(PROJ, "SourceAssets", "PolyHaven")
CAT = json.load(open(os.path.join(PROJ, "Tools", "SurvivalSim", "catalog.json"), encoding="utf-8"))
SITE = (-260.0, 260.0)     # metres
SITE_YAW = -45.0           # ship nose points north-west, towards the lake
SHIP_SCALE = 1.6           # ~40 m transport
TAG = "AP_Crash"
M = 100.0
MAT = "/Game/AlienPlanet/Materials"


def imp(files, dest):
    tasks = []
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0]
        if EAL.does_directory_exist(f"{dest}/{name}") and EAL.list_assets(f"{dest}/{name}", recursive=True) and "Ship" not in dest:
            continue
        t = unreal.AssetImportTask(); t.filename = f; t.destination_path = dest
        t.automated = True; t.replace_existing = True; t.save = False
        tasks.append(t)
    if tasks:
        AT.import_asset_tasks(tasks)


def first_mesh(folder):
    if not EAL.does_directory_exist(folder) or not EAL.list_assets(folder, recursive=True):
        folder = folder + "_2k"
    for p in EAL.list_assets(folder, recursive=True):
        a = EAL.load_asset(p)
        if isinstance(a, unreal.StaticMesh):
            return a
    raise RuntimeError(f"no mesh in {folder}")


# ---------------------------------------------------------------- imports
for g in glob.glob(os.path.join(GEN, "*.glb")):
    name = os.path.splitext(os.path.basename(g))[0]
    if EAL.does_directory_exist(f"/Game/AlienPlanet/Ship/{name}"):
        EAL.delete_directory(f"/Game/AlienPlanet/Ship/{name}")
imp(glob.glob(os.path.join(GEN, "*.glb")), "/Game/AlienPlanet/Ship")
props = sorted({v["mesh"] for v in CAT["items"].values()})
imp([glob.glob(os.path.join(PH, "models", p, "*.gltf"))[0] for p in props], "/Game/AlienPlanet/Props")
tex_sets = ["metal_plate_02", "rusty_painted_metal", "metal_grate_rusty", "rust_coarse_01"]
tasks = []
for d in tex_sets:
    for f in glob.glob(os.path.join(PH, "textures", d, "*")):
        base = os.path.splitext(os.path.basename(f))[0]
        if "_ao_" in base or "_rough_" in base or "_disp_" in base or EAL.does_asset_exist(f"/Game/AlienPlanet/Textures/{d}/{base}"):
            continue
        t = unreal.AssetImportTask(); t.filename = f; t.destination_path = f"/Game/AlienPlanet/Textures/{d}"
        t.automated = True; t.replace_existing = True; t.save = False
        tasks.append(t)
if tasks:
    AT.import_asset_tasks(tasks)
for d in tex_sets:
    for p in EAL.list_assets(f"/Game/AlienPlanet/Textures/{d}"):
        tx = EAL.load_asset(p); n = tx.get_name()
        if "_nor_gl" in n:
            tx.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
            tx.set_editor_property("srgb", False); tx.set_editor_property("flip_green_channel", True)
        elif "_arm" in n:
            tx.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS); tx.set_editor_property("srgb", False)

# ---------------------------------------------------------------- materials (two-sided copy of the scan master for open hulls)
ts_path = f"{MAT}/M_AP_ScanTwoSided"
if not EAL.does_asset_exist(ts_path):
    EAL.duplicate_asset(f"{MAT}/M_AP_Scan", ts_path)
ts = EAL.load_asset(ts_path)
ts.set_editor_property("two_sided", True)
MEL.recompile_material(ts); EAL.save_loaded_asset(ts)


def tex(d, kind):
    for p in EAL.list_assets(f"/Game/AlienPlanet/Textures/{d}"):
        if f"_{kind}" in p:
            return EAL.load_asset(p)


def mi(name, d, tint, bright, dust=0.15, sat=1.0):
    path = f"{MAT}/Instances/Ship/{name}"
    m = EAL.load_asset(path) if EAL.does_asset_exist(path) else AT.create_asset(
        name, f"{MAT}/Instances/Ship", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(m, ts)
    MEL.set_material_instance_texture_parameter_value(m, "BaseColor", tex(d, "diff"))
    MEL.set_material_instance_texture_parameter_value(m, "Normal", tex(d, "nor_gl"))
    MEL.set_material_instance_texture_parameter_value(m, "Roughness", tex(d, "arm"))
    MEL.set_material_instance_vector_parameter_value(m, "AlienTint", unreal.LinearColor(*tint))
    MEL.set_material_instance_scalar_parameter_value(m, "AlienHue", 0.0)
    MEL.set_material_instance_scalar_parameter_value(m, "AlienSaturation", sat)
    MEL.set_material_instance_scalar_parameter_value(m, "AlienBrightness", bright)
    MEL.set_material_instance_scalar_parameter_value(m, "DustAmount", dust)
    MEL.update_material_instance(m); EAL.save_loaded_asset(m)
    return m


SHIP_MATS = {
    "M_Hull": mi("MI_Ship_Hull", "metal_plate_02", (0.92, 0.95, 1.0, 1), 1.35, dust=0.08, sat=0.15),
    "M_HullBurnt": mi("MI_Ship_HullBurnt", "rust_coarse_01", (0.45, 0.38, 0.36, 1), 0.22, dust=0.05, sat=0.4),
    "M_Glass": mi("MI_Ship_Glass", "metal_plate_02", (0.08, 0.12, 0.14, 1), 0.25, dust=0.05, sat=0.2),
    "M_Interior": mi("MI_Ship_Interior", "metal_grate_rusty", (0.6, 0.6, 0.62, 1), 0.45, dust=0.0, sat=0.4),
}
MEL.set_material_instance_scalar_parameter_value(SHIP_MATS["M_Glass"], "RoughnessScale", 0.15)
MEL.update_material_instance(SHIP_MATS["M_Glass"])

for p in EAL.list_assets("/Game/AlienPlanet/Ship", recursive=True):
    sm = EAL.load_asset(p)
    if not isinstance(sm, unreal.StaticMesh):
        continue
    ns = sm.get_editor_property("nanite_settings"); ns.enabled = True; sm.set_editor_property("nanite_settings", ns)
    sm.get_editor_property("body_setup").set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
    for i, s in enumerate(sm.static_materials):
        key = str(s.material_slot_name)
        for k, m in SHIP_MATS.items():
            if key.startswith(k):
                sm.set_material(i, m)
    EAL.save_loaded_asset(sm)
for p in EAL.list_assets("/Game/AlienPlanet/Props", recursive=True):
    sm = EAL.load_asset(p)
    if isinstance(sm, unreal.StaticMesh):
        ns = sm.get_editor_property("nanite_settings"); ns.enabled = True; sm.set_editor_property("nanite_settings", ns)
        EAL.save_loaded_asset(sm)

# ---------------------------------------------------------------- placement helpers
for a in EAS.get_all_level_actors():
    if TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)
world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
cy_, sy_ = math.cos(math.radians(SITE_YAW)), math.sin(math.radians(SITE_YAW))


def site_to_world(lx, ly):
    lx, ly = lx * SHIP_SCALE, ly * SHIP_SCALE
    return SITE[0] + lx * cy_ - ly * sy_, SITE[1] + lx * sy_ + ly * cy_


def ground(x, y, ignore_crash=True):
    ign = [a for a in EAS.get_all_level_actors() if TAG in [str(t) for t in a.tags]] if ignore_crash else []
    for dx in (0, 0.37, -0.53):
        h = unreal.SystemLibrary.line_trace_single(world, unreal.Vector((x + dx) * M, y * M, 150000), unreal.Vector((x + dx) * M, y * M, -50000),
                                                   unreal.TraceTypeQuery.ECC_VISIBILITY, True, ign, unreal.DrawDebugTrace.NONE, True)
        if h:
            return h.to_tuple()[4].z
    raise RuntimeError(f"no ground at {x},{y}")


def spawn_mesh(sm, label, loc, rot, folder, tags, collision="BlockAll"):
    a = EAS.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(loc[0], loc[1], 500000))
    a.set_actor_location(unreal.Vector(*loc), False, False)
    a.set_actor_rotation(rot, False)
    a.static_mesh_component.set_static_mesh(sm)
    a.static_mesh_component.set_collision_profile_name(collision)
    a.set_actor_label(label); a.set_folder_path(folder)
    a.tags = [unreal.Name(t) for t in tags]
    return a


# ---------------------------------------------------------------- the wreck (all parts share the site frame)
gz = ground(*SITE)
for p in EAL.list_assets("/Game/AlienPlanet/Ship", recursive=True):
    sm = EAL.load_asset(p)
    if isinstance(sm, unreal.StaticMesh):
        a = spawn_mesh(sm, sm.get_name(), (SITE[0] * M, SITE[1] * M, gz - 60), unreal.Rotator(roll=0, pitch=0, yaw=SITE_YAW),
                       "AlienPlanet/CrashSite", [TAG])
        a.set_actor_scale3d(unreal.Vector(SHIP_SCALE, SHIP_SCALE, SHIP_SCALE))

# ---------------------------------------------------------------- starting supplies scattered around the wreck (site-local metres)
START_ITEMS = [
    ("supply_crate", -4, 6), ("cargo_crate", -14, -7), ("cargo_crate", -28, 5), ("generator", -9, 8),
    ("water_jug", 2, -6), ("ration_can", 3, -5.5), ("medkit", -2, -7), ("toolbox", -16, -4),
    ("radio", 12, 6.5), ("fuel_can", -20, 9), ("propane", -11, 10), ("flashlight", 6, -7),
    ("wrench", -17, -5), ("hammer", -24, -1), ("suitcase", 8, 8), ("suitcase", -6, -9),
    ("extinguisher", 4, 5), ("water_can", -12, -9), ("sledgehammer", -31, -3),
]
counter = {}
for typ, lx, ly in START_ITEMS:
    info = CAT["items"][typ]
    sm = first_mesh(f"/Game/AlienPlanet/Props/{info['mesh']}")
    x, y = site_to_world(lx, ly)
    z = ground(x, y)
    counter[typ] = counter.get(typ, 0) + 1
    sid = f"{typ}_{counter[typ]}"
    big = not info["carry"]
    ia = spawn_mesh(sm, f"Item_{sid}", (x * M, y * M, z + 1.0), unreal.Rotator(roll=0, pitch=0, yaw=(lx * 37 + ly * 53) % 360),
                    "AlienPlanet/CrashSite/Items", [TAG, "SimItem", f"sim_id:{sid}", f"sim_type:{typ}"],
                    "BlockAll" if big else "OverlapAllDynamic")
    ia.static_mesh_component.set_mobility(unreal.ComponentMobility.MOVABLE)   # survivors carry these

# ---------------------------------------------------------------- navigation: a 700 m nav bounds volume around the site
nav = EAS.spawn_actor_from_class(unreal.NavMeshBoundsVolume, unreal.Vector(SITE[0] * M, SITE[1] * M, 500000))
o, e = nav.get_actor_bounds(False)
nav.set_actor_scale3d(unreal.Vector(35000 / max(e.x, 1), 35000 / max(e.y, 1), 6000 / max(e.z, 1)))
nav.set_actor_location(unreal.Vector(SITE[0] * M + 5000, SITE[1] * M - 5000, gz + 1000), False, False)
bcn = nav.get_component_by_class(unreal.BrushComponent)
if bcn:
    bcn.set_visibility(False)
nav.set_actor_label("NavBounds_CrashSite"); nav.set_folder_path("AlienPlanet/CrashSite"); nav.tags = [unreal.Name(TAG)]

# ---------------------------------------------------------------- player start beside the wreck, looking past the nose to the lake
for a in EAS.get_all_level_actors():
    if isinstance(a, unreal.PlayerStart):
        px, py = site_to_world(-2, -16)
        a.set_actor_location(unreal.Vector(px * M, py * M, ground(px, py) + 100), False, False)
        a.set_actor_rotation(unreal.Rotator(roll=0, pitch=0, yaw=SITE_YAW + 25), False)

# write site info for the bridge/harness
json.dump({"site_m": SITE, "site_yaw": SITE_YAW, "ground_cm": gz, "ship_scale": SHIP_SCALE},
          open(os.path.join(PROJ, "Tools", "SurvivalSim", "site.json"), "w"), indent=2)
LES.save_current_level()
EAL.save_directory("/Game/AlienPlanet", only_if_is_dirty=True, recursive=True)
print("CRASH_SITE_OK items", len(START_ITEMS))
