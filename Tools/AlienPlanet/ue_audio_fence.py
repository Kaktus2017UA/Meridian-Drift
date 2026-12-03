"""(Runs inside Unreal) Import procedural ambience + lake fence; place spatial ambient sounds. Idempotent (tag AP_Audio)."""
import math, os, unreal

EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
GEN = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated")
AUD = "/Game/AlienPlanet/Audio"
TAG = "AP_Audio"
M = 100.0

for a in EAS.get_all_level_actors():
    if TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)

# ---------------------------------------------------------------- import
tasks = []
for f in ("AMB_AlienWind_Loop", "AMB_LakeLapping_Loop", "AMB_AlienInsects_Loop"):
    if not EAL.does_asset_exist(f"{AUD}/{f}"):
        t = unreal.AssetImportTask(); t.filename = os.path.join(GEN, "audio", f + ".wav"); t.destination_path = AUD
        t.automated = True; t.replace_existing = True; t.save = False
        tasks.append(t)
fence_dir = "/Game/AlienPlanet/Terrain/lake_fence"
if not EAL.does_directory_exist(fence_dir) or not EAL.list_assets(fence_dir, recursive=True):
    t = unreal.AssetImportTask(); t.filename = os.path.join(GEN, "terrain", "lake_fence.glb")
    t.destination_path = "/Game/AlienPlanet/Terrain"; t.automated = True; t.replace_existing = True; t.save = False
    tasks.append(t)
if tasks:
    AT.import_asset_tasks(tasks)

waves = {}
for f in ("AMB_AlienWind_Loop", "AMB_LakeLapping_Loop", "AMB_AlienInsects_Loop"):
    w = EAL.load_asset(f"{AUD}/{f}")
    w.set_editor_property("looping", True)
    EAL.save_loaded_asset(w)
    waves[f] = w


def attenuation(name, inner, falloff):
    path = f"{AUD}/{name}"
    att = EAL.load_asset(path) if EAL.does_asset_exist(path) else AT.create_asset(name, AUD, unreal.SoundAttenuation, unreal.SoundAttenuationFactory())
    s = att.get_editor_property("attenuation")
    s.set_editor_property("attenuate", True)
    s.set_editor_property("spatialize", True)
    s.set_editor_property("attenuation_shape", unreal.AttenuationShape.SPHERE)
    s.set_editor_property("attenuation_shape_extents", unreal.Vector(inner, 0, 0))
    s.set_editor_property("falloff_distance", falloff)
    s.set_editor_property("distance_algorithm", unreal.AttenuationDistanceModel.NATURAL_SOUND)
    s.set_editor_property("attenuate_with_lpf", True)
    s.set_editor_property("lpf_radius_min", inner)
    s.set_editor_property("lpf_radius_max", inner + falloff)
    att.set_editor_property("attenuation", s)
    EAL.save_loaded_asset(att)
    return att


att_lap = attenuation("ATT_ShoreLapping", 600.0, 3500.0)
att_bug = attenuation("ATT_Insects", 400.0, 2600.0)


def ground(x, y):
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    for dx in (0, 0.4, -0.6):
        h = unreal.SystemLibrary.line_trace_single(world, unreal.Vector((x + dx) * M, y * M, 150000), unreal.Vector((x + dx) * M, y * M, -50000),
                                                   unreal.TraceTypeQuery.ECC_VISIBILITY, True, [], unreal.DrawDebugTrace.NONE, True)
        if h:
            return h.to_tuple()[4].z
    return 0.0


def ambient(name, wave, loc, vol, att=None, folder="AlienPlanet/Audio"):
    a = EAS.spawn_actor_from_class(unreal.AmbientSound, unreal.Vector(*loc))
    a.set_actor_label(name); a.tags = [unreal.Name(TAG)]; a.set_folder_path(folder)
    c = a.get_component_by_class(unreal.AudioComponent)
    c.set_sound(wave)
    c.set_editor_property("volume_multiplier", vol)
    if att:
        c.set_editor_property("attenuation_settings", att)
        c.set_editor_property("override_attenuation", False)
    else:
        c.set_editor_property("allow_spatialization", False)
    c.set_editor_property("auto_activate", True)
    return a


# wind bed: non-spatial, everywhere
ambient("AMB_Wind_Bed", waves["AMB_AlienWind_Loop"], (0, 0, 2000), 0.55)
# shore lapping ring just outside the waterline
LC, LR = (60.0, 40.0), (210.0, 330.0)
for k in range(10):
    a = 2 * math.pi * k / 10 + 0.2
    w = 1.0 + 0.10 * math.sin(3 * a + 0.7) + 0.06 * math.sin(5 * a + 2.1) + 0.04 * math.sin(9 * a)
    x = LC[0] + math.cos(a) * LR[0] * 1.01 * w; y = LC[1] + math.sin(a) * LR[1] * 1.01 * w
    ambient(f"AMB_Lapping_{k}", waves["AMB_LakeLapping_Loop"], (x * M, y * M, 40), 0.9, att_lap)
# insects in groves / lush shore patches
for k, (x, y) in enumerate(((-150, 0), (-120, 90), (160, 460), (-60, -250), (300, 120), (-300, 200), (20, -420), (380, -150))):
    ambient(f"AMB_Insects_{k}", waves["AMB_AlienInsects_Loop"], (x * M, y * M, ground(x, y) + 80), 0.7, att_bug)

# ---------------------------------------------------------------- lake fence: blocks only the player pawn, invisible
fmesh = None
for p in EAL.list_assets(fence_dir, recursive=True):
    o = EAL.load_asset(p)
    if isinstance(o, unreal.StaticMesh):
        fmesh = o
fmesh.get_editor_property("body_setup").set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
EAL.save_loaded_asset(fmesh)
fa = EAS.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(0, 0, 0))
fa.set_actor_label("Lake_PlayerFence"); fa.tags = [unreal.Name(TAG)]; fa.set_folder_path("AlienPlanet/Water")
fc = fa.static_mesh_component
fc.set_static_mesh(fmesh)
fc.set_editor_property("hidden_in_game", True)
fc.set_visibility(False)
fc.set_editor_property("cast_shadow", False)
fc.set_collision_enabled(unreal.CollisionEnabled.QUERY_ONLY)
fc.set_collision_object_type(unreal.CollisionChannel.ECC_WORLD_STATIC)
fc.set_collision_response_to_all_channels(unreal.CollisionResponseType.ECR_IGNORE)
fc.set_collision_response_to_channel(unreal.CollisionChannel.ECC_PAWN, unreal.CollisionResponseType.ECR_BLOCK)

LES.save_current_level()
print("AUDIO_FENCE_OK")
