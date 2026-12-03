"""(Runs inside Unreal) Import the procedural giant alien trees, set Nanite/collision and assign bark + leaf instances."""
import glob, os, unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
SRC = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated", "trees")
DST = "/Game/AlienPlanet/Trees"
MAT = "/Game/AlienPlanet/Materials"

tasks = []
for f in sorted(glob.glob(os.path.join(SRC, "*.glb"))):
    t = unreal.AssetImportTask(); t.filename = f; t.destination_path = DST
    t.automated = True; t.replace_existing = True; t.save = False
    tasks.append(t)
AT.import_asset_tasks(tasks)


def mi(name, parent, tex, vecs=None, scalars=None):
    path = f"{MAT}/Instances/Trees/{name}"
    m = EAL.load_asset(path) if EAL.does_asset_exist(path) else AT.create_asset(
        name, f"{MAT}/Instances/Trees", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(m, EAL.load_asset(parent))
    for k, v in tex.items():
        MEL.set_material_instance_texture_parameter_value(m, k, EAL.load_asset(v))
    for k, v in (vecs or {}).items():
        MEL.set_material_instance_vector_parameter_value(m, k, unreal.LinearColor(*v))
    for k, v in (scalars or {}).items():
        MEL.set_material_instance_scalar_parameter_value(m, k, v)
    MEL.update_material_instance(m); EAL.save_loaded_asset(m)
    return m


B = "/Game/AlienPlanet/Textures/bark_platanus"
bark = mi("MI_AP_TreeBark", f"{MAT}/M_AP_Scan",
          {"BaseColor": f"{B}/bark_platanus_diff_2k", "Normal": f"{B}/bark_platanus_nor_gl_2k", "Roughness": f"{B}/bark_platanus_arm_2k"},
          {"AlienTint": (0.95, 0.88, 0.92, 1)}, {"AlienHue": 0.35, "AlienSaturation": 0.7, "AlienBrightness": 0.62, "DustAmount": 0.0})
L = "/Game/AlienPlanet/Scans/quiver_tree_01/quiver_tree_01_2k/Textures"
leaf_tex = {"BaseColor": f"{L}/quiver_tree_01_leaf_diff", "Normal": f"{L}/quiver_tree_01_leaf_nor_gl",
            "Roughness": f"{L}/quiver_tree_01_leaf_rough"}
leaves = {
    "A": mi("MI_AP_TreeLeaf_Crimson", f"{MAT}/M_AP_FoliageOpaque", leaf_tex,
            {"AlienDark": (0.07, 0.005, 0.02, 1), "AlienLight": (0.58, 0.07, 0.16, 1), "SubsurfaceTint": (0.7, 0.1, 0.15, 1)},
            {"AlienAmount": 0.92, "WindStrength": 6.0, "WindHeight": 2200.0, "WindSpeed": 0.8}),
    "B": mi("MI_AP_TreeLeaf_Violet", f"{MAT}/M_AP_FoliageOpaque", leaf_tex,
            {"AlienDark": (0.04, 0.01, 0.07, 1), "AlienLight": (0.38, 0.14, 0.52, 1), "SubsurfaceTint": (0.45, 0.15, 0.55, 1)},
            {"AlienAmount": 0.92, "WindStrength": 6.0, "WindHeight": 2600.0, "WindSpeed": 0.75}),
    "C": mi("MI_AP_TreeLeaf_Teal", f"{MAT}/M_AP_FoliageOpaque", leaf_tex,
            {"AlienDark": (0.005, 0.04, 0.045, 1), "AlienLight": (0.10, 0.42, 0.40, 1), "SubsurfaceTint": (0.1, 0.5, 0.45, 1)},
            {"AlienAmount": 0.92, "WindStrength": 7.0, "WindHeight": 3200.0, "WindSpeed": 0.7}),
}
for p in EAL.list_assets(DST, recursive=True):
    sm = EAL.load_asset(p)
    if not isinstance(sm, unreal.StaticMesh):
        continue
    v = sm.get_name()[-1]
    ns = sm.get_editor_property("nanite_settings"); ns.enabled = True
    ns.shape_preservation = unreal.NaniteShapePreservation.PRESERVE_AREA
    sm.set_editor_property("nanite_settings", ns)
    sm.get_editor_property("body_setup").set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)
    for i, s in enumerate(sm.static_materials):
        n = (str(s.material_slot_name) + (s.material_interface.get_name() if s.material_interface else "")).lower()
        sm.set_material(i, leaves.get(v, leaves["A"]) if "leaf" in n else bark)
    EAL.save_loaded_asset(sm)
    print("TREE", sm.get_path_name(), sm.get_bounds().box_extent, [str(s.material_slot_name) for s in sm.static_materials])
