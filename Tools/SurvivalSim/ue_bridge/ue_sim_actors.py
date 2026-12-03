"""(Runs inside Unreal, editor world) Place the simulation's actors that Python cannot spawn at runtime:
  * one AI-possessed Character per survivor in harness/config.json (Manny/Quinn + ABP_Unarmed),
    each with two attached TextRenderActors (name tag + speech bubble),
  * a hidden pool of props per catalogue type that the bridge reveals when the story spawns an item.
Idempotent: removes actors tagged SimActor first."""
import json
import math
import os

import unreal

EAL = unreal.EditorAssetLibrary
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
ROOT = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()), "Tools", "SurvivalSim")
CFG = json.load(open(os.path.join(ROOT, "harness", "config.json"), encoding="utf-8"))
CAT = json.load(open(os.path.join(ROOT, "catalog.json"), encoding="utf-8"))
SITE = json.load(open(os.path.join(ROOT, "site.json"), encoding="utf-8"))
MESHES = {"manny": "/Game/Characters/Mannequins/Meshes/SKM_Manny_Simple", "quinn": "/Game/Characters/Mannequins/Meshes/SKM_Quinn_Simple"}
MATS = {("manny", 1): ["Manny/MI_Manny_01_New", "Manny/MI_Manny_02_New"], ("manny", 2): ["Manny/MI_Manny_02_New", "Manny/MI_Manny_01_New"],
        ("quinn", 1): ["Quinn/MI_Quinn_01", "Quinn/MI_Quinn_02"], ("quinn", 2): ["Quinn/MI_Quinn_02", "Quinn/MI_Quinn_01"]}
COLORS = {"mara": (255, 140, 140), "jonah": (128, 216, 128), "lena": (200, 158, 242), "viktor": (242, 184, 92)}
POOL = 4
TAG = "SimActor"

for a in EAS.get_all_level_actors():
    if TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)
world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def ground(x, y):
    for dx in (0, 37, -53):
        h = unreal.SystemLibrary.line_trace_single(world, unreal.Vector(x + dx, y, 200000), unreal.Vector(x + dx, y, -200000),
                                                   unreal.TraceTypeQuery.ECC_VISIBILITY, False, [], unreal.DrawDebugTrace.NONE, True)
        if h:
            return h.to_tuple()[4].z
    return SITE["ground_cm"]


def site_local(lx, ly):
    sx, sy = SITE["site_m"]
    yaw = math.radians(SITE["site_yaw"]); sc = SITE.get("ship_scale", 1.6)
    lx, ly = lx * sc, ly * sc
    return (sx + lx * math.cos(yaw) - ly * math.sin(yaw)) * 100, (sy + lx * math.sin(yaw) + ly * math.cos(yaw)) * 100


def spawn(cls, loc, yaw=0.0):
    a = EAS.spawn_actor_from_class(cls, unreal.Vector(loc.x, loc.y, 500000), unreal.Rotator(0, 0, yaw))
    a.set_actor_location(loc, False, False)
    return a


def text_actor(parent, z, size, rgb, label, text):
    t = spawn(unreal.TextRenderActor, parent.get_actor_location() + unreal.Vector(0, 0, z))
    tr = t.get_editor_property("text_render")
    tr.set_editor_property("horizontal_alignment", unreal.HorizTextAligment.EHTA_CENTER)
    tr.set_editor_property("vertical_alignment", unreal.VerticalTextAligment.EVRTA_TEXT_BOTTOM)
    tr.set_world_size(size)
    tr.set_text_render_color(unreal.Color(r=rgb[0], g=rgb[1], b=rgb[2], a=255))
    tr.set_text(text)
    tr.set_mobility(unreal.ComponentMobility.MOVABLE)
    tr.set_cast_shadow(False)
    t.attach_to_actor(parent, "", unreal.AttachmentRule.KEEP_WORLD, unreal.AttachmentRule.KEEP_WORLD, unreal.AttachmentRule.KEEP_WORLD, False)
    t.set_actor_label(label)
    t.set_folder_path("AlienPlanet/Simulation/Survivors")
    return t


# ---------------------------------------------------------------- survivors
abp = EAL.load_asset("/Game/Characters/Mannequins/Anims/Unarmed/ABP_Unarmed")
for spec in CFG["agents"]:
    x, y = site_local(*spec["start_local"])
    z = ground(x, y) + 100
    ch = spawn(unreal.Character, unreal.Vector(x, y, z), (hash(spec["id"]) % 360))
    ch.set_actor_label(f"Survivor_{spec['name'].split()[0]}")
    ch.set_folder_path("AlienPlanet/Simulation/Survivors")
    ch.tags = [unreal.Name(TAG), unreal.Name("SimAgent"), unreal.Name(f"sim_agent:{spec['id']}")]
    mesh = ch.get_editor_property("mesh")
    mesh.set_skeletal_mesh_asset(EAL.load_asset(MESHES[spec["mesh"]]))
    mesh.set_anim_instance_class(abp.generated_class())
    mesh.set_editor_property("animation_mode", unreal.AnimationMode.ANIMATION_BLUEPRINT)
    mesh.set_relative_location_and_rotation(unreal.Vector(0, 0, -90), unreal.Rotator(0, 0, -90), False, False)
    for i, mp in enumerate(MATS[(spec["mesh"], spec.get("variant", 1))]):
        m = EAL.load_asset("/Game/Characters/Mannequins/Materials/" + mp)
        if m and i < mesh.get_num_materials():
            mesh.set_material(i, m)
    ch.set_editor_property("auto_possess_ai", unreal.AutoPossessAI.PLACED_IN_WORLD_OR_SPAWNED)
    ch.set_editor_property("use_controller_rotation_yaw", False)
    cm = ch.get_editor_property("character_movement")
    cm.set_editor_property("orient_rotation_to_movement", True)
    cm.set_editor_property("rotation_rate", unreal.Rotator(0, 0, 300))
    cm.set_editor_property("max_walk_speed", 210.0)
    cm.set_editor_property("max_acceleration", 900.0)
    cm.set_editor_property("braking_deceleration_walking", 900.0)
    np_ = cm.get_editor_property("nav_movement_properties")
    np_.set_editor_property("use_acceleration_for_paths", True)  # drives ABP walk cycle
    cm.set_editor_property("nav_movement_properties", np_)
    col = COLORS.get(spec["id"], (255, 255, 255))
    t1 = text_actor(ch, 112, 13, col, f"SimTag_{spec['id']}", spec["name"])
    t1.tags = [unreal.Name(TAG), unreal.Name(f"sim_tag:{spec['id']}")]
    t2 = text_actor(ch, 150, 16, (255, 255, 255), f"SimBubble_{spec['id']}", "")
    t2.tags = [unreal.Name(TAG), unreal.Name(f"sim_bubble:{spec['id']}")]
    print("SURVIVOR", spec["name"], round(x), round(y), round(z))


# ---------------------------------------------------------------- hidden prop pools
def first_mesh(name, typ=""):
    if EAL.does_asset_exist(f"/Game/AlienPlanet/Props/Merged/SM_Item_{typ}"):
        return EAL.load_asset(f"/Game/AlienPlanet/Props/Merged/SM_Item_{typ}")
    for f in (f"/Game/AlienPlanet/Props/{name}_2k", f"/Game/AlienPlanet/Props/{name}"):
        if EAL.does_directory_exist(f):
            for p in EAL.list_assets(f, recursive=True):
                a = EAL.load_asset(p)
                if isinstance(a, unreal.StaticMesh):
                    return a


px, py = site_local(-40, 30)
gz = ground(px, py)
n = 0
for typ, info in CAT["items"].items():
    sm = first_mesh(info["mesh"], typ)
    for k in range(POOL if typ != "fire_pit" else 2):
        a = spawn(unreal.StaticMeshActor, unreal.Vector(px + n * 60, py, gz - 3000))
        a.static_mesh_component.set_static_mesh(sm)
        a.static_mesh_component.set_mobility(unreal.ComponentMobility.MOVABLE)
        a.set_actor_hidden_in_game(True)
        a.set_actor_enable_collision(False)
        a.set_actor_label(f"SimPool_{typ}_{k}")
        a.set_folder_path("AlienPlanet/Simulation/Pool")
        a.tags = [unreal.Name(TAG), unreal.Name("SimPool"), unreal.Name(f"sim_type:{typ}")]
        n += 1
LES.save_current_level()
print("SIM_ACTORS_OK pool", n)
