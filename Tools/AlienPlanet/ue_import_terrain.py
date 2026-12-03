"""(Runs inside Unreal) Import generated terrain/water glTFs, configure Nanite + collision, and finish Nanite on scans."""
import os, glob, unreal

PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SRC = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated", "terrain")
DST = "/Game/AlienPlanet/Terrain"
EAL = unreal.EditorAssetLibrary

# reimport in place (replace_existing) so level actors keep their mesh references
tasks = []
for f in sorted(glob.glob(os.path.join(SRC, "*.glb"))):
    t = unreal.AssetImportTask()
    t.filename = f
    t.destination_path = DST
    t.automated = True
    t.replace_existing = True
    t.save = False
    tasks.append(t)
unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)

for p in EAL.list_assets(DST, recursive=True):
    a = EAL.load_asset(p)
    if not isinstance(a, unreal.StaticMesh):
        continue
    name = a.get_name()
    ns = a.get_editor_property("nanite_settings")
    ns.enabled = name.startswith("T_")
    a.set_editor_property("nanite_settings", ns)
    bs = a.get_editor_property("body_setup")
    if bs:
        bs.set_editor_property("collision_trace_flag",
                               unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE if name.startswith("T_near") or name.startswith("water")
                               else unreal.CollisionTraceFlag.CTF_USE_SIMPLE_AS_COMPLEX)
    print("TERRAIN", a.get_path_name(), a.get_num_triangles(0), a.get_bounds().box_extent)

# Nanite on scans; foliage uses Preserve Area so thin leaves keep coverage when simplified
FOLIAGE = {"quiver_tree_01", "quiver_tree_02", "othonna_cerarioides", "cheiridopsis_succulent",
           "crystalline_iceplant", "didelta_spinosa", "leipoldtia_schultzei", "wild_rooibos_bush",
           "searsia_lucida", "dry_quiver_leaf", "flower_heliophila"}
for p in EAL.list_assets("/Game/AlienPlanet/Scans", recursive=True):
    a = EAL.load_asset(p)
    if not isinstance(a, unreal.StaticMesh):
        continue
    folder = a.get_path_name().split("/")[4]
    ns = a.get_editor_property("nanite_settings")
    ns.enabled = True
    if folder in FOLIAGE:
        ns.shape_preservation = unreal.NaniteShapePreservation.PRESERVE_AREA
    a.set_editor_property("nanite_settings", ns)
    print("SCAN", folder, a.get_name(), a.get_num_triangles(0), a.get_bounds().box_extent)

EAL.save_directory("/Game/AlienPlanet", only_if_is_dirty=True, recursive=True)
print("DONE")
