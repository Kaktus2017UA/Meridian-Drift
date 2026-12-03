"""(Runs inside Unreal) Replace the glTF-importer materials on every scan with AlienPlanet instances.
Each species gets an alien palette (hue rotation in radians, saturation, brightness)."""
import unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
MAT = "/Game/AlienPlanet/Materials"
M_SCAN = EAL.load_asset(f"{MAT}/M_AP_Scan")
M_FOL = EAL.load_asset(f"{MAT}/M_AP_Foliage")
M_FOLO = EAL.load_asset(f"{MAT}/M_AP_FoliageOpaque")

# species -> (hue, saturation, brightness, subsurface tint)
# species -> (dark tone, light tone, subsurface tint), linear albedo
PALETTE = {
    "quiver_tree_01": ((0.06, 0.005, 0.02), (0.46, 0.07, 0.17), (0.6, 0.1, 0.2)),        # crimson crowns
    "quiver_tree_02": ((0.05, 0.005, 0.025), (0.42, 0.06, 0.20), (0.55, 0.1, 0.25)),
    "othonna_cerarioides": ((0.035, 0.01, 0.055), (0.30, 0.12, 0.40), (0.4, 0.15, 0.45)),  # dusky violet
    "cheiridopsis_succulent": ((0.01, 0.045, 0.045), (0.16, 0.42, 0.40), (0.1, 0.45, 0.45)),  # teal
    "crystalline_iceplant": ((0.01, 0.035, 0.075), (0.20, 0.40, 0.58), (0.1, 0.35, 0.6)),   # glassy cyan-blue
    "didelta_spinosa": ((0.06, 0.03, 0.005), (0.55, 0.32, 0.06), (0.6, 0.35, 0.1)),        # amber
    "leipoldtia_schultzei": ((0.06, 0.005, 0.05), (0.56, 0.12, 0.42), (0.6, 0.15, 0.45)),  # magenta
    "wild_rooibos_bush": ((0.05, 0.01, 0.005), (0.42, 0.10, 0.04), (0.55, 0.15, 0.08)),    # rust
    "searsia_lucida": ((0.03, 0.005, 0.05), (0.24, 0.06, 0.32), (0.35, 0.1, 0.4)),         # deep purple
    "flower_heliophila": ((0.06, 0.05, 0.08), (0.45, 0.38, 0.56), (0.45, 0.3, 0.55)),      # pale lilac
}
FOLIAGE_WORDS = ("leaf", "leaves", "flower", "petal", "succulent", "iceplant", "plant", "bush", "twig",
                 "branch", "spinosa", "othonna", "searsia", "heliophila", "leipoldtia", "rooibos", "cheiridopsis")
DUST = (0.24, 0.18, 0.15, 1)


def tex_params(mi):
    out = {}
    for p in mi.texture_parameter_values:
        if p.parameter_value:
            out[str(p.parameter_info.name)] = p.parameter_value
    alpha = 0.0
    for p in mi.scalar_parameter_values:
        if str(p.parameter_info.name) == "AlphaMode":
            alpha = p.parameter_value
    return out, alpha


count = 0
for path in EAL.list_assets("/Game/AlienPlanet/Scans", recursive=True):
    sm = EAL.load_asset(path)
    if not isinstance(sm, unreal.StaticMesh):
        continue
    species = sm.get_path_name().split("/")[4]
    mats = sm.static_materials
    for i, sl in enumerate(mats):
        src = sl.material_interface
        if src is None or not isinstance(src, unreal.MaterialInstance):
            continue
        if src.get_path_name().startswith(MAT):
            # already converted: recover the original textures/alpha from our own instance
            tp = {}
            for k_src, k_dst in (("BaseColor", "BaseColorTexture"), ("Normal", "NormalTexture"), ("Roughness", "MetallicRoughnessTexture")):
                v = MEL.get_material_instance_texture_parameter_value(src, k_src)
                if v:
                    tp[k_dst] = v
            alpha = 1.0 if src.parent and src.parent.get_name() == "M_AP_Foliage" else 0.0
            name = src.get_name()
        else:
            tp, alpha = tex_params(src)
            name = f"MI_{src.get_name()}"
        if "BaseColorTexture" not in tp:
            continue
        lname = (src.get_name() + " " + str(sl.material_slot_name)).lower()
        is_fol = species in PALETTE and (alpha > 0.5 or any(w in lname for w in FOLIAGE_WORDS))
        parent = (M_FOL if alpha > 0.5 else M_FOLO) if is_fol else M_SCAN
        folder = f"{MAT}/Instances/Scans"
        mpath = f"{folder}/{name}"
        mi = EAL.load_asset(mpath) if EAL.does_asset_exist(mpath) else AT.create_asset(
            name, folder, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(mi, parent)
        MEL.set_material_instance_texture_parameter_value(mi, "BaseColor", tp["BaseColorTexture"])
        if "NormalTexture" in tp:
            MEL.set_material_instance_texture_parameter_value(mi, "Normal", tp["NormalTexture"])
        if "MetallicRoughnessTexture" in tp:
            MEL.set_material_instance_texture_parameter_value(mi, "Roughness", tp["MetallicRoughnessTexture"])
        if is_fol:
            dark, light, sss = PALETTE[species]
            MEL.set_material_instance_vector_parameter_value(mi, "AlienDark", unreal.LinearColor(*dark, 1))
            MEL.set_material_instance_vector_parameter_value(mi, "AlienLight", unreal.LinearColor(*light, 1))
            MEL.set_material_instance_scalar_parameter_value(mi, "AlienAmount", 0.9)
            MEL.set_material_instance_vector_parameter_value(mi, "SubsurfaceTint", unreal.LinearColor(*sss, 1))
            ext = sm.get_bounds().box_extent
            MEL.set_material_instance_scalar_parameter_value(mi, "WindHeight", max(ext.z * 2.0, 20.0))
            MEL.set_material_instance_scalar_parameter_value(mi, "WindStrength", 0.6 + min(ext.z * 2.0, 300.0) / 100.0)
        else:
            # rocks / trunks: desaturate slightly, warm-violet basalt tint; trunks keep more colour
            trunk = species in PALETTE or "trunk" in lname or "quiver" in species
            MEL.set_material_instance_scalar_parameter_value(mi, "AlienHue", 0.12 if trunk else -0.08)
            MEL.set_material_instance_scalar_parameter_value(mi, "AlienSaturation", 0.9 if trunk else 0.75)
            MEL.set_material_instance_scalar_parameter_value(mi, "AlienBrightness", 0.85 if trunk else (0.34 if ("drone_rock" in name.lower() or "rock_face" in name.lower()) else 0.5))
            MEL.set_material_instance_vector_parameter_value(mi, "AlienTint", unreal.LinearColor(1.0, 0.9, 0.86, 1))
            MEL.set_material_instance_vector_parameter_value(mi, "DustColor", unreal.LinearColor(*DUST))
            MEL.set_material_instance_scalar_parameter_value(mi, "DustAmount", 0.0 if trunk else 0.45)
        MEL.update_material_instance(mi)
        EAL.save_loaded_asset(mi)
        sm.set_material(i, mi)
        count += 1
        print("ASSIGN", species, sm.get_name(), i, "->", parent.get_name(), name)
    EAL.save_loaded_asset(sm)
print("ASSIGNED", count)
