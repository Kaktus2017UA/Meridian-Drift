"""(Runs inside Unreal, editor world) Make the operator an Earth-side observer:
  * BP_SurveyDrone: a fast flying DefaultPawn (WASD + mouse, E/Q or Space/C up/down) with collision so it can't clip terrain,
  * BP_MissionControlGameMode: spawns the drone instead of the first-person character; set on Lvl_AlienPlanet only,
  * a camera rig (CameraActors tagged sim_cam:<name>) the bridge switches between: overview, wreck, lake, cargo, follow.
Idempotent."""
import json
import math
import os

import unreal

EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
ROOT = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()), "Tools", "SurvivalSim")
SITE = json.load(open(os.path.join(ROOT, "site.json"), encoding="utf-8"))
DIR = "/Game/AlienPlanet/Simulation"


def make_bp(name, parent):
    path = f"{DIR}/{name}"
    if EAL.does_asset_exist(path):
        return EAL.load_asset(path)
    f = unreal.BlueprintFactory()
    f.set_editor_property("parent_class", parent)
    return AT.create_asset(name, DIR, unreal.Blueprint, f)


drone = make_bp("BP_SurveyDrone", unreal.DefaultPawn)
unreal.BlueprintEditorLibrary.compile_blueprint(drone)
cdo = unreal.get_default_object(drone.generated_class())
mv = cdo.get_editor_property("movement_component")
for k, v in (("max_speed", 2600.0), ("acceleration", 6000.0), ("deceleration", 9000.0)):
    mv.set_editor_property(k, v)
cdo.set_editor_property("add_default_movement_bindings", True)
unreal.BlueprintEditorLibrary.compile_blueprint(drone)
EAL.save_loaded_asset(drone)

gm = make_bp("BP_MissionControlGameMode", unreal.GameModeBase)
unreal.BlueprintEditorLibrary.compile_blueprint(gm)
gcdo = unreal.get_default_object(gm.generated_class())
gcdo.set_editor_property("default_pawn_class", drone.generated_class())
unreal.BlueprintEditorLibrary.compile_blueprint(gm)
EAL.save_loaded_asset(gm)

world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
world.get_world_settings().set_editor_property("default_game_mode", gm.generated_class())

# ---------------------------------------------------------------- camera rig
for a in EAS.get_all_level_actors():
    if "SimCam" in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)
sx, sy = SITE["site_m"][0] * 100, SITE["site_m"][1] * 100
gz = SITE["ground_cm"]


def look(frm, to):
    d = to - frm
    yaw = math.degrees(math.atan2(d.y, d.x))
    pitch = math.degrees(math.atan2(d.z, math.hypot(d.x, d.y)))
    return unreal.Rotator(roll=0, pitch=pitch, yaw=yaw)


site = unreal.Vector(sx, sy, gz + 200)
cams = {
    "overview": (unreal.Vector(sx - 5500, sy + 4200, gz + 3200), site),
    "wreck": (unreal.Vector(sx + 1200, sy - 2200, gz + 420), unreal.Vector(sx + 900, sy - 300, gz + 150)),
    "lake": (unreal.Vector(-15500, 14000, 650), site),
    "cargo": (unreal.Vector(sx - 2600, sy + 600, gz + 380), unreal.Vector(sx - 700, sy + 600, gz + 120)),
    "follow": (unreal.Vector(sx, sy - 800, gz + 400), site),
}
for name, (loc, tgt) in cams.items():
    c = EAS.spawn_actor_from_class(unreal.CameraActor, unreal.Vector(loc.x, loc.y, 500000))
    c.set_actor_location(loc, False, False)
    c.set_actor_rotation(look(loc, tgt), False)
    cc = c.get_editor_property("camera_component")
    cc.set_editor_property("field_of_view", 70.0 if name != "overview" else 60.0)
    cc.set_editor_property("constrain_aspect_ratio", False)
    c.get_editor_property("root_component").set_mobility(unreal.ComponentMobility.MOVABLE)
    c.set_actor_label(f"SimCam_{name}")
    c.set_folder_path("AlienPlanet/Simulation/Cameras")
    c.tags = [unreal.Name("SimCam"), unreal.Name(f"sim_cam:{name}")]
LES.save_current_level()
print("OBSERVER_OK", drone.get_path_name(), gm.get_path_name())
