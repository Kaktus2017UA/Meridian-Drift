"""(Runs inside Unreal) Mesh fixes, idempotent (asset metadata tag AP_Fixed):
  * terrain / wreck / trees: accurate collision (the Nanite fallback mesh IS the collision mesh),
  * scanned rocks and plants: pivot moved to the base centre, so scattering puts them where the point is,
  * boulders/cliffs/trees: per-triangle collision; shrubs: simple hull,
  * multi-part props merged into one mesh per catalogue item (floodlight, suitcase, crates, ...).
Choose parts with the environment variable AP_PARTS=terrain,scans,merge."""
import os

import unreal

EAL = unreal.EditorAssetLibrary
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
SMES = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
AU, TR, MQ, ED = unreal.GeometryScript_AssetUtils, unreal.GeometryScript_MeshTransforms, unreal.GeometryScript_MeshQueries, unreal.GeometryScript_MeshEdits
NAU, GM = unreal.GeometryScript_NewAssetUtils, unreal.GeometryScript_Materials
LV = unreal.GeometryScriptLODType
TAGN = "AP_Fixed"


def done(a):
    return EAL.get_metadata_tag(a, TAGN) == "1"


def solid(a):
    return EAL.get_metadata_tag(a, "AP_Solid") == "1"


def mark_solid(a):
    EAL.set_metadata_tag(a, "AP_Solid", "1")
    EAL.save_loaded_asset(a, False)


def mark(a):
    EAL.set_metadata_tag(a, TAGN, "1")
    EAL.save_loaded_asset(a, False)


def fallback(sm, pct):
    ns = sm.get_editor_property("nanite_settings")
    ns.fallback_target = unreal.NaniteFallbackTarget.PERCENT_TRIANGLES
    ns.fallback_percent_triangles = pct
    ns.generate_fallback = unreal.NaniteGenerateFallback.ENABLED
    SMES.set_nanite_settings(sm, ns, True)          # rebuilds; plain set_editor_property does not


def complex_col(sm):
    sm.get_editor_property("body_setup").set_editor_property("collision_trace_flag", unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE)


def meshes(folder):
    return [a for a in (EAL.load_asset(p) for p in EAL.list_assets(folder, recursive=True)) if isinstance(a, unreal.StaticMesh)]


def to_dyn(sm):
    dm = unreal.new_object(unreal.DynamicMesh)
    lod = unreal.GeometryScriptMeshReadLOD()
    lod.set_editor_property("lod_type", LV.SOURCE_MODEL)
    AU.copy_mesh_from_static_mesh(sm, dm, unreal.GeometryScriptCopyMeshFromAssetOptions(), lod)
    return dm


def write(dm, sm):
    o = unreal.GeometryScriptCopyMeshToAssetOptions()
    for k, v in (("enable_recompute_normals", False), ("enable_recompute_tangents", True), ("replace_materials", False), ("emit_transaction", False)):
        o.set_editor_property(k, v)
    lod = unreal.GeometryScriptMeshWriteLOD()
    lod.set_editor_property("lod_index", 0)
    AU.copy_mesh_to_static_mesh(dm, sm, o, lod)


def part_terrain():
    inner = {"T_near_1_2": 0.5}
    mid = ("T_near_1_1", "T_near_2_2", "T_near_2_1", "T_near_0_2", "T_near_1_3")
    for a in EAS.get_all_level_actors():
        lab = a.get_actor_label()
        if lab.startswith("T_near_"):
            sm = a.static_mesh_component.static_mesh
            if not solid(sm):
                fallback(sm, inner.get(lab, 0.2 if lab in mid else 0.08))
                mark_solid(sm)
            print("TERRAIN", lab, sm.get_num_triangles(0))
    for d, pct in (("/Game/AlienPlanet/Ship", 1.0), ("/Game/AlienPlanet/Trees", 0.3)):
        for sm in meshes(d):
            if not solid(sm):
                complex_col(sm)
                fallback(sm, pct)
                mark_solid(sm)
            print("SOLID", sm.get_name(), sm.get_num_triangles(0))


ROCK = ("namaqualand_boulder", "namaqualand_cliff", "rock_face", "coast_rocks", "coastal_cliff", "dead_quiver_trunk", "quiver_tree")
SHRUB = ("wild_rooibos", "didelta", "othonna", "searsia")


def part_scans():
    for sm in meshes("/Game/AlienPlanet/Scans"):
        folder = sm.get_path_name().split("/")[4]
        if folder.startswith(ROCK) and not solid(sm):
            complex_col(sm)
            fallback(sm, 0.25)
            mark_solid(sm)
            print("SOLID", sm.get_name(), sm.get_num_triangles(0))
        if done(sm):
            continue
        b = sm.get_bounding_box()
        sz = b.max.z - b.min.z
        if not folder.startswith("coastal_cliff"):
            dm = to_dyn(sm)
            res = MQ.get_all_vertex_positions(dm, False)
            vl = next(r for r in (res if isinstance(res, tuple) else (res,)) if isinstance(r, unreal.GeometryScriptVectorList))
            pts = unreal.GeometryScript_List.convert_vector_list_to_array(vl)
            plant = not folder.startswith(("namaqualand", "rock_", "coast", "sand_"))
            cut = b.min.z + (max(6.0, sz * 0.08) if plant else sz + 1)     # plants: centre of the stem base; rocks: whole
            low = [(p.x, p.y) for p in pts if p.z <= cut] or [(p.x, p.y) for p in pts]
            cx = (min(p[0] for p in low) + max(p[0] for p in low)) / 2
            cy = (min(p[1] for p in low) + max(p[1] for p in low)) / 2
            TR.translate_mesh(dm, unreal.Vector(-cx, -cy, 0))
            write(dm, sm)
            print("PIVOT", sm.get_name(), round(cx), round(cy), len(pts))
        if folder.startswith(SHRUB):
            SMES.remove_collisions(sm)
            SMES.add_simple_collisions(sm, unreal.ScriptCollisionShapeType.NDOP10_Z)
        mark(sm)


MERGE = {   # catalogue type -> (model folder, name filter)
    "floodlight": ("flood_lights", lambda n: "standing_double_c" in n),
    "suitcase": ("vintage_suitcase", lambda n: "suitcase_01" in n),
    "supply_crate": ("old_military_crate", lambda n: n.endswith("_a")),
    "equipment_crate": ("wooden_military_crate", lambda n: True),
    "power_cell": ("power_box_01", lambda n: True),
    "ration_can": ("russian_food_cans_01", lambda n: "can_" in n),
    "food_pack": ("long_life_food", lambda n: "milk" in n or "beans" in n or "tomatoes" in n),
    "cooking_pot": ("pot_enamel_01", lambda n: True),
    "firewood": ("dry_branches_medium_01", lambda n: True),
    "tree_pod": ("food_pears_asian_01", lambda n: True),
    "generator": ("portable_generator", lambda n: True),
    "flashlight": ("signal_flashlight", lambda n: True),
    "lantern": ("wooden_lantern_01", lambda n: True),
    "cables": ("modular_electric_cables", lambda n: "cable_turn" in n or "cable_double_s" in n or "plug_4x" in n),
}


def part_merge():
    for typ, (folder, test) in MERGE.items():
        path = f"/Game/AlienPlanet/Props/Merged/SM_Item_{typ}"
        if EAL.does_asset_exist(path):
            print("MERGED_EXISTS", typ)
            continue
        parts = [m for m in meshes(f"/Game/AlienPlanet/Props/{folder}_2k") if test(m.get_name())]
        dm = unreal.new_object(unreal.DynamicMesh)
        mats = []
        for m in parts:
            src = to_dyn(m)
            mm = [s.material_interface for s in m.static_materials]
            for i, x in enumerate(mm):
                if x not in mats:
                    mats.append(x)
                GM.remap_material_i_ds(src, i, mats.index(x) + 100)
            for i in range(len(mats)):
                GM.remap_material_i_ds(src, i + 100, i)
            ED.append_mesh(dm, src, unreal.Transform())
        bb = MQ.get_mesh_bounding_box(dm)
        TR.translate_mesh(dm, unreal.Vector(-(bb.min.x + bb.max.x) / 2, -(bb.min.y + bb.max.y) / 2, -bb.min.z))
        o = unreal.GeometryScriptCreateNewStaticMeshAssetOptions()
        o.set_editor_property("enable_recompute_normals", False)
        NAU.create_new_static_mesh_asset_from_mesh(dm, path, o)
        sm = EAL.load_asset(path)
        sl = []
        for i, x in enumerate(mats):
            s = unreal.StaticMaterial()
            s.set_editor_property("material_interface", x)
            s.set_editor_property("material_slot_name", f"m{i}")
            sl.append(s)
        sm.set_editor_property("static_materials", sl)
        ns = sm.get_editor_property("nanite_settings")
        ns.enabled = True
        sm.set_editor_property("nanite_settings", ns)
        SMES.remove_collisions(sm)
        SMES.add_simple_collisions(sm, unreal.ScriptCollisionShapeType.BOX)
        EAL.save_loaded_asset(sm, False)
        b = sm.get_bounding_box()
        print("MERGED", typ, len(parts), "parts", [round(v) for v in (b.max.x - b.min.x, b.max.y - b.min.y, b.max.z)], "mats", len(mats))


PARTS = os.environ.get("AP_PARTS", "terrain,scans,merge").split(",")
for part in PARTS:
    {"terrain": part_terrain, "scans": part_scans, "merge": part_merge}[part]()
print("FIX_OK", PARTS)
