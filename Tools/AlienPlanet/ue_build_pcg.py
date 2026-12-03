"""(Runs inside Unreal) Build the PCG biome graph for Lvl_AlienPlanet and spawn a PCG volume that generates it.

Per layer:  Get Texture Data (terrain mask, absolute world placement)
            -> Surface Sampler -> Density Noise (x random) -> Density Filter (probabilistic thinning)
            -> World Raycast (down, terrain actors tagged AP_Terrain only)
            -> Transform Points (scale / rotation / sink) -> Self Pruning (no overlaps) -> Static Mesh Spawner
Generation is started here and runs asynchronously in the editor; ue_pcg_status.py reports the result.
"""
import os, unreal

EAL = unreal.EditorAssetLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
MASKS = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated", "terrain")
PCG = "/Game/AlienPlanet/PCG"
GRAPH = f"{PCG}/PCG_AP_Biome"
HALF = 120000.0  # play-area half size, cm
TAG = "AP_Gen"


def V(x, y, z): return unreal.Vector(x, y, z)


# ------------------------------------------------------------------ masks
def import_masks():
    out = {}
    for k in ("lush", "shrub", "rock", "debris"):
        dst = f"{PCG}/Masks/T_Mask_{k}"
        if not EAL.does_asset_exist(dst):
            t = unreal.AssetImportTask()
            t.filename = os.path.join(MASKS, f"mask_{k}.png")
            t.destination_path = f"{PCG}/Masks"; t.destination_name = f"T_Mask_{k}"
            t.automated = True; t.replace_existing = True; t.save = False
            AT.import_asset_tasks([t])
        tex = EAL.load_asset(dst)
        tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_GRAYSCALE)
        tex.set_editor_property("srgb", False)
        tex.set_editor_property("mip_gen_settings", unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS)
        tex.set_editor_property("never_stream", True)
        EAL.save_loaded_asset(tex)
        out[k] = tex
    return out


# ------------------------------------------------------------------ meshes
def meshes(species, contains=None, exclude=None):
    res = []
    for p in EAL.list_assets(f"/Game/AlienPlanet/Scans/{species}", recursive=True):
        a = EAL.load_asset(p)
        if isinstance(a, unreal.StaticMesh):
            n = a.get_name().lower()
            if contains and not any(c in n for c in contains):
                continue
            if exclude and any(c in n for c in exclude):
                continue
            res.append(a)
    return res


def weighted(lst, w):
    return [(m, w) for m in lst]


LAYERS = [
    dict(name="Debris", mask="debris", ppm2=0.34, ext=12.0, noise=(0.0, 1.0), thresh=0.3,
         meshes=weighted(meshes("namaqualand_stones_01"), 4) + weighted(meshes("namaqualand_rocks_01"), 3),
         scale=(0.8, 3.2), rot=((-25, 0, -25), (25, 360, 25)), off=(-5.0, -2.0), prune=False,
         collision=False, cull=9000, wpo=False, shadow=True),
    dict(name="Scree", mask="rock", ppm2=0.09, ext=35.0, noise=(0.0, 1.0), thresh=0.3,
         meshes=weighted(meshes("namaqualand_rocks_01"), 4) + weighted(meshes("namaqualand_stones_01"), 2)
         + weighted(meshes("sand_rocks_small_01"), 1),
         scale=(1.0, 2.4), rot=((-20, 0, -20), (20, 360, 20)), off=(-13.0, -8.0), prune=True,
         collision=False, cull=16000, wpo=False, shadow=True),
    dict(name="LushFlora", mask="lush", ppm2=0.7, ext=24.0, noise=(0.0, 1.0), thresh=0.18,
         meshes=weighted(meshes("cheiridopsis_succulent"), 3) + weighted(meshes("crystalline_iceplant"), 3)
         + weighted(meshes("leipoldtia_schultzei"), 3) + weighted(meshes("flower_heliophila"), 2),
         scale=(1.0, 2.2), rot=((-6, 0, -6), (6, 360, 6)), off=(-6.0, -3.0), prune=True,
         collision=False, cull=22000, wpo=True, shadow=True),
    dict(name="GroundCover", mask="debris", ppm2=0.3, ext=22.0, noise=(0.0, 1.0), thresh=0.3,
         meshes=weighted(meshes("flower_heliophila"), 4) + weighted(meshes("crystalline_iceplant"), 2)
         + weighted(meshes("cheiridopsis_succulent"), 1) + weighted(meshes("leipoldtia_schultzei", contains=["small", "medium"]), 2),
         scale=(0.9, 2.0), rot=((-5, 0, -5), (5, 360, 5)), off=(-5.0, -3.0), prune=True,
         collision=False, cull=16000, wpo=True, shadow=True),
    dict(name="Shrubland", mask="shrub", ppm2=0.09, ext=60.0, noise=(0.0, 1.0), thresh=0.2,
         meshes=weighted(meshes("wild_rooibos_bush"), 3) + weighted(meshes("didelta_spinosa"), 3)
         + weighted(meshes("othonna_cerarioides"), 3) + weighted(meshes("searsia_lucida", exclude=["_a_", "_b_"]), 2)
         + weighted(meshes("flower_heliophila", contains=["large"]), 2),
         scale=(0.8, 1.6), rot=((-5, 0, -5), (5, 360, 5)), off=(-16.0, -10.0), prune=True,
         collision=True, cull=50000, wpo=True, shadow=True),
    dict(name="Groves", mask="shrub", ppm2=0.0035, ext=300.0, noise=(0.0, 1.0), thresh=0.2,
         meshes=weighted(meshes("quiver_tree_01"), 4) + weighted(meshes("quiver_tree_02"), 4)
         + weighted(meshes("searsia_lucida", contains=["_a_", "_b_"]), 2) + weighted(meshes("dead_quiver_trunk"), 1),
         scale=(1.0, 2.3), rot=((-3, 0, -3), (3, 360, 3)), off=(-15.0, -5.0), prune=True,
         collision=True, cull=0, wpo=True, shadow=True),
    dict(name="CliffDressing", mask="rock", ppm2=0.0016, ext=450.0, noise=(0.0, 1.0), thresh=0.55,
         meshes=weighted(meshes("rock_face_01"), 3) + weighted(meshes("rock_face_02"), 3)
         + weighted(meshes("namaqualand_cliff_01"), 2) + weighted(meshes("namaqualand_cliff_02"), 1),
         scale=(0.9, 2.2), rot=((-10, 0, -10), (10, 360, 10)), off=(-260.0, -120.0), prune=True,
         collision=True, cull=0, wpo=False, shadow=True),
    dict(name="GiantTrees", mask="shrub", ppm2=0.00035, ext=900.0, noise=(0.0, 1.0), thresh=0.25,
         meshes=[(EAL.load_asset(f"/Game/AlienPlanet/Trees/SM_AlienUmbrellaTree_{k}/StaticMeshes/SM_AlienUmbrellaTree_{k}"), w)
                 for k, w in (("A", 4), ("B", 4), ("C", 2))],
         scale=(0.75, 1.25), rot=((-3, 0, -3), (3, 360, 3)), off=(-60.0, -30.0), prune=True,
         collision=True, cull=0, wpo=True, shadow=True),
    dict(name="Boulders", mask="rock", ppm2=0.006, ext=200.0, noise=(0.0, 1.0), thresh=0.22,
         meshes=weighted(meshes("namaqualand_boulder_02"), 3) + weighted(meshes("namaqualand_boulder_03"), 3)
         + weighted(meshes("namaqualand_boulder_04"), 3) + weighted(meshes("namaqualand_boulder_05"), 2)
         + weighted(meshes("namaqualand_boulder_06"), 2) + weighted(meshes("coast_rocks_05"), 1)
         + weighted(meshes("rock_face_02"), 1),
         scale=(0.6, 2.4), rot=((-8, 0, -8), (8, 360, 8)), off=(-110.0, -45.0), prune=True,
         collision=True, cull=0, wpo=False, shadow=True),
]


def node(g, cls, **props):
    n, s = g.add_node_of_type(cls)
    for k, v in props.items():
        s.set_editor_property(k, v)
    return n, s


def build_graph(masks):
    if EAL.does_asset_exist(GRAPH):
        g = EAL.load_asset(GRAPH)
        for n in list(g.nodes):
            g.remove_node(n)
    else:
        g = AT.create_asset("PCG_AP_Biome", PCG, unreal.PCGGraph, unreal.PCGGraphFactory())
    # shared terrain surface: downward ray hits restricted to the terrain tiles
    rq = unreal.PCGWorldRayHitQueryParams()
    rq.set_editor_property("actor_tag_filter", unreal.PCGWorldQueryFilter.REQUIRE)
    rq.set_editor_property("actor_tags_list", "AP_Terrain")
    rq.set_editor_property("ignore_pcg_hits", True)
    rq.set_editor_property("trace_complex", True)
    n_hit, _ = node(g, unreal.PCGWorldRayHitSettings, query_params=rq)
    for li, L in enumerate(LAYERS):
        y = li * 400
        tx = unreal.Transform(location=V(0, 0, 0), rotation=unreal.Rotator(0, 0, 0), scale=V(HALF, -HALF, 1.0))  # PNG rows run +Y -> -Y
        n_tex, s_tex = node(g, unreal.PCGTextureSamplerSettings, texture=masks[L["mask"]], use_absolute_transform=True,
                            transform=tx, density_function=unreal.PCGTextureDensityFunction.MULTIPLY,
                            color_channel=unreal.PCGTextureColorChannel.RED)
        n_ss, _ = node(g, unreal.PCGSurfaceSamplerSettings, points_per_squared_meter=L["ppm2"],
                       point_extents=V(L["ext"], L["ext"], L["ext"]), looseness=1.0, apply_density_to_points=True,
                       seed=1000 + li)
        n_ix, s_ix = node(g, unreal.PCGSampleTextureSettings, texture_mapping_method=unreal.PCGTextureMappingMethod.PLANAR)
        try:
            s_ix.set_editor_property("density_merge_function", unreal.PCGDensityMergeOperation.MULTIPLY)
        except Exception as e:
            print("WARN density_merge", e)
        n_dn, s_dn = node(g, unreal.PCGDensityNoiseSettings, noise_min=L["noise"][0], noise_max=L["noise"][1])
        try:
            s_dn.set_editor_property("mode", unreal.PCGDensityNoiseMode.MULTIPLY)
        except Exception:
            pass
        n_df, _ = node(g, unreal.PCGDensityFilterSettings, lower_bound=L["thresh"], upper_bound=1.0)
        upright = L["name"] in ("LushFlora", "Shrubland", "Groves", "GroundCover", "GiantTrees")
        n_tp, _ = node(g, unreal.PCGTransformPointsSettings, uniform_scale=True,
                       scale_min=V(L["scale"][0], L["scale"][0], L["scale"][0]), scale_max=V(L["scale"][1], L["scale"][1], L["scale"][1]),
                       rotation_min=unreal.Rotator(roll=L["rot"][0][2], pitch=L["rot"][0][0], yaw=L["rot"][0][1]),
                       rotation_max=unreal.Rotator(roll=L["rot"][1][2], pitch=L["rot"][1][0], yaw=L["rot"][1][1]),
                       absolute_rotation=upright,
                       offset_min=V(0, 0, L["off"][0]), offset_max=V(0, 0, L["off"][1]), absolute_offset=True, seed=2000 + li)
        chain = [(n_hit, "Out", n_ss, "Surface"), (n_ss, "Out", n_ix, "Point"), (n_tex, "Out", n_ix, "BaseTexture"),
                 (n_ix, "Out", n_dn, "In"), (n_dn, "Out", n_df, "In"), (n_df, "Out", n_tp, "In")]
        n_rc = n_ix
        last = n_tp
        if L["prune"]:
            pp = unreal.PCGSelfPruningParameters()
            pp.set_editor_property("pruning_type", unreal.PCGSelfPruningType.LARGE_TO_SMALL)
            pp.set_editor_property("radius_similarity_factor", 0.25)
            pp.set_editor_property("randomized_pruning", True)
            n_pr, _ = node(g, unreal.PCGSelfPruningSettings, parameters=pp)
            chain.append((n_tp, "Out", n_pr, "In"))
            last = n_pr
        n_sp, s_sp = node(g, unreal.PCGStaticMeshSpawnerSettings)
        s_sp.set_editor_property("mesh_selector_type", unreal.PCGMeshSelectorWeighted)
        sel = s_sp.get_editor_property("mesh_selector_parameters")
        entries = []
        for mesh, w in L["meshes"]:
            e = unreal.PCGMeshSelectorWeightedEntry()
            d = e.get_editor_property("descriptor")
            d.set_editor_property("static_mesh", mesh)
            d.set_editor_property("cast_shadow", L["shadow"])
            d.set_editor_property("evaluate_world_position_offset", L["wpo"])
            # small clutter stays out of the ray tracing scene (Lumen HWRT TLAS) and distance fields
            small = L["name"] in ("Debris", "Scree", "LushFlora", "GroundCover")
            for prop, val in (("visible_in_ray_tracing", not small), ("affect_distance_field_lighting", not small),
                              ("affect_dynamic_indirect_lighting", not small)):
                try:
                    d.set_editor_property(prop, val)
                except Exception as ex:
                    print("WARN", prop, ex)
            if L["cull"]:
                d.set_editor_property("instance_end_cull_distance", L["cull"])
                d.set_editor_property("instance_start_cull_distance", int(L["cull"] * 0.8))
            bi = d.get_editor_property("body_instance")
            try:
                bi.set_editor_property("collision_profile_name", "BlockAll" if L["collision"] else "NoCollision")
            except Exception:
                bi.set_editor_property("collision_enabled", unreal.CollisionEnabled.QUERY_AND_PHYSICS if L["collision"] else unreal.CollisionEnabled.NO_COLLISION)
            d.set_editor_property("body_instance", bi)
            if L["wpo"]:
                try:
                    d.set_editor_property("world_position_offset_disable_distance", 4500 if small else 12000)
                except Exception as ex:
                    print("WARN wpo_disable", ex)
            e.set_editor_property("descriptor", d)
            e.set_editor_property("weight", w)
            entries.append(e)
        sel.set_editor_property("mesh_entries", entries)
        chain.append((last, "Out", n_sp, "In"))
        for a, ao, b, bi_ in chain:
            if not g.add_edge(a, ao, b, bi_):
                print("EDGE_FAIL", L["name"], ao, bi_)
        # tidy layout
        for k, (nd) in enumerate([n_tex, n_ss, n_dn, n_df, n_rc, n_tp] + ([last] if L["prune"] else []) + [n_sp]):
            try:
                nd.set_node_position(k * 320, y)
            except Exception:
                pass
        print("LAYER", L["name"], "meshes", len(L["meshes"]))
    EAL.save_loaded_asset(g)
    return g


def spawn_volume(g):
    for a in EAS.get_all_level_actors():
        if a.get_actor_label() == "PCG_AP_Biome":
            EAS.destroy_actor(a)
    v = EAS.spawn_actor_from_class(unreal.PCGVolume, V(0, 0, 10000))
    v.set_actor_label("PCG_AP_Biome")
    v.tags = [unreal.Name(TAG)]
    v.set_folder_path("AlienPlanet/PCG")
    v.set_actor_scale3d(V(HALF / 100.0, HALF / 100.0, 600.0))
    bc = v.get_component_by_class(unreal.BrushComponent)
    if bc:
        bc.set_visibility(False)
        bc.set_editor_property("hidden_in_game", True)
    pc = v.get_component_by_class(unreal.PCGComponent)
    pc.set_graph(g)
    pc.set_editor_property("generation_trigger", unreal.PCGComponentGenerationTrigger.GENERATE_ON_DEMAND)
    return v, pc


def tag_terrain():
    n = 0
    for a in EAS.get_all_level_actors():
        if a.get_actor_label().startswith("T_near_"):
            tags = [str(t) for t in a.tags]
            if "AP_Terrain" not in tags:
                a.tags = list(a.tags) + [unreal.Name("AP_Terrain")]
            n += 1
    return n


masks = import_masks()
print("TERRAIN_TAGGED", tag_terrain())
g = build_graph(masks)
v, pc = spawn_volume(g)
pc.generate(True)
print("PCG_STARTED", g.get_path_name())
