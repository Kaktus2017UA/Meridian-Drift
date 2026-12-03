"""(Runs inside Unreal) Import Poly Haven glTF scans into /Game/AlienPlanet/Scans and enable Nanite."""
import os, glob, unreal

PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SRC = os.path.join(PROJ, "SourceAssets", "PolyHaven", "models")
DST = "/Game/AlienPlanet/Scans"
FOLIAGE = {"quiver_tree_01", "quiver_tree_02", "othonna_cerarioides", "cheiridopsis_succulent",
           "crystalline_iceplant", "didelta_spinosa", "leipoldtia_schultzei", "wild_rooibos_bush",
           "searsia_lucida", "dry_quiver_leaf", "flower_heliophila", "dead_quiver_trunk"}

tasks = []
for d in sorted(os.listdir(SRC)):
    files = glob.glob(os.path.join(SRC, d, "*.gltf"))
    if not files:
        continue
    dest = f"{DST}/{d}"
    if unreal.EditorAssetLibrary.does_directory_exist(dest) and unreal.EditorAssetLibrary.list_assets(dest):
        continue
    t = unreal.AssetImportTask()
    t.filename = files[0]
    t.destination_path = dest
    t.automated = True
    t.save = False
    t.replace_existing = True
    tasks.append(t)

unreal.log(f"Importing {len(tasks)} scans")
unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks(tasks)

meshes = []
for p in unreal.EditorAssetLibrary.list_assets(DST, recursive=True):
    a = unreal.EditorAssetLibrary.load_asset(p)
    if isinstance(a, unreal.StaticMesh):
        meshes.append(a)
for sm in meshes:
    ns = sm.get_editor_property("nanite_settings")
    name = sm.get_name().lower()
    folder = sm.get_path_name().split("/")[4]
    changed = False
    if not ns.enabled:
        ns.enabled = True
        changed = True
    if folder in FOLIAGE:
        ns.preserve_area = True
    sm.set_editor_property("nanite_settings", ns)
    print("MESH", sm.get_path_name(), "tris", sm.get_num_triangles(0), "bounds", sm.get_bounds().box_extent)
unreal.EditorAssetLibrary.save_directory(DST, only_if_is_dirty=True, recursive=True)
print("IMPORTED_MESHES", len(meshes))
