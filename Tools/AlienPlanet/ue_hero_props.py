"""(Runs inside Unreal) Art-directed hero placements: scanned cliff formations, boulder clusters and quiver-tree groves.
Positions are in metres (x north, y east); z comes from a downward trace onto the terrain tiles. Idempotent (tag AP_Hero)."""
import math, unreal

EAL = unreal.EditorAssetLibrary
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
TAG = "AP_Hero"
M = 100.0


def mesh(species, name_part=None):
    if species.startswith("TREE_"):
        k = species[-1]
        return EAL.load_asset(f"/Game/AlienPlanet/Trees/SM_AlienUmbrellaTree_{k}/StaticMeshes/SM_AlienUmbrellaTree_{k}")
    for p in EAL.list_assets(f"/Game/AlienPlanet/Scans/{species}", recursive=True):
        a = EAL.load_asset(p)
        if isinstance(a, unreal.StaticMesh) and (name_part is None or name_part in a.get_name()):
            return a
    raise RuntimeError(f"mesh not found {species} {name_part}")


def ground(x, y):
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    for dx, dy in ((0, 0), (0.37, 0.41), (-0.53, 0.29), (0.61, -0.47)):
        hit = unreal.SystemLibrary.line_trace_single(world, unreal.Vector((x + dx) * M, (y + dy) * M, 150000),
                                                     unreal.Vector((x + dx) * M, (y + dy) * M, -50000),
                                                     unreal.TraceTypeQuery.ECC_VISIBILITY, True, [], unreal.DrawDebugTrace.NONE, True)
        if hit:
            t = hit.to_tuple()
            return t[4].z, t[6]
    raise RuntimeError(f"no ground at {x},{y}")


for a in EAS.get_all_level_actors():
    if TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)

# (species, part, x, y, yaw, scale, sink fraction of height, pitch, roll, collision)
PLACE = [
    # foreground boulder cluster left of the start
    ("namaqualand_boulder_04", None, -160, -62, 35, 2.1, 0.18, 4, -3, True),
    ("namaqualand_boulder_03", None, -152, -55, 160, 1.4, 0.15, 0, 6, True),
    ("namaqualand_boulder_06", None, -166, -52, 80, 2.4, 0.1, 0, 0, True),
    ("namaqualand_boulder_05", None, -143, -70, 210, 2.6, 0.12, 5, 0, True),
    # quiver-tree grove to the right of the start
    ("quiver_tree_01", None, -150, -10, 20, 2.1, 0.02, 0, 2, True),
    ("quiver_tree_02", None, -138, 4, 140, 2.4, 0.02, 2, 0, True),
    ("quiver_tree_01", None, -160, 12, 260, 1.6, 0.02, -2, 0, True),
    ("quiver_tree_02", None, -170, 2, 75, 1.8, 0.02, 0, 0, True),
    ("dead_quiver_trunk", None, -156, 0, 10, 1.7, 0.03, 8, 4, True),
    ("searsia_lucida", "_a_", -132, 16, 45, 1.5, 0.02, 0, 0, False),
    ("searsia_lucida", "_b_", -168, -20, 190, 1.4, 0.02, 0, 0, False),
    # giant alien umbrella trees framing the start view (right, mid-left, far right on the shore)
    ("TREE_C", None, 300, -60, 120, 1.0, 0.01, 0, 0, True),
    ("TREE_B", None, 260, 280, 30, 1.15, 0.01, 0, 0, True),
    ("TREE_A", None, 250, -300, 200, 1.0, 0.01, 0, 0, True),
    # western rocky promontory reaching into the lake
    ("coastal_cliff_02", None, -95, -300, 115, 1.0, 0.35, 0, 0, True),
    ("namaqualand_cliff_01", None, -60, -335, 60, 1.6, 0.3, 0, 0, True),
    ("rock_face_01", None, -125, -255, 200, 1.6, 0.25, 0, 0, True),
    # escarpment foot: scanned cliff skirts aligned with the face
    ("coastal_cliff_04", None, 585, -260, 95, 1.0, 0.3, 0, 0, True),
    ("coastal_cliff_04", None, 610, 180, 80, 1.2, 0.3, 0, 0, True),
    ("namaqualand_cliff_02", None, 560, 40, 90, 2.0, 0.3, 0, 0, True),
    ("namaqualand_cliff_02", None, 575, -470, 100, 1.8, 0.3, 0, 0, True),
    # western spine outcrops
    ("namaqualand_cliff_02", None, -10, -540, 30, 1.7, 0.25, 0, 0, True),
    ("coastal_cliff_02", None, -260, -600, 40, 1.3, 0.3, 0, 0, True),
    # east shore boulders and grove
    ("namaqualand_boulder_02", None, 90, 430, 20, 2.5, 0.2, 0, 0, True),
    ("namaqualand_boulder_04", None, 120, 440, 300, 1.8, 0.18, 0, 0, True),
    ("quiver_tree_01", None, 150, 470, 90, 2.2, 0.02, 0, 0, True),
    ("quiver_tree_02", None, 175, 455, 200, 2.0, 0.02, 0, 0, True),
]

placed = 0
for sp, part, x, y, yaw, sc, sink, pitch, roll, col in PLACE:
    sm = mesh(sp, part)
    z, n = ground(x, y)
    ext = sm.get_bounds().box_extent
    zc = z - 2 * ext.z * sc * sink
    a = EAS.spawn_actor_from_class(unreal.StaticMeshActor, unreal.Vector(x * M, y * M, zc),
                                   unreal.Rotator(roll=roll, pitch=pitch, yaw=yaw))
    a.static_mesh_component.set_static_mesh(sm)
    a.set_actor_scale3d(unreal.Vector(sc, sc, sc))
    a.static_mesh_component.set_collision_profile_name("BlockAll" if col else "NoCollision")
    a.set_actor_label(f"Hero_{sp}_{placed}")
    a.tags = [unreal.Name(TAG)]
    a.set_folder_path("AlienPlanet/Hero")
    placed += 1
    if z < 50:
        print("WARN low ground", sp, x, y, round(z))

# sun: a little higher and less warm
for a in EAS.get_all_level_actors():
    if a.get_actor_label() == "Sun_KStar":
        a.set_actor_rotation(unreal.Rotator(roll=0, pitch=-22.0, yaw=52.0), False)
        c = a.get_component_by_class(unreal.DirectionalLightComponent)
        c.set_editor_property("temperature", 5600.0)

LES.save_current_level()
print("HERO_PLACED", placed)
