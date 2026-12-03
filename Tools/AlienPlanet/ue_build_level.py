"""(Runs inside Unreal) Create / rebuild /Game/AlienPlanet/Maps/Lvl_AlienPlanet.
Idempotent: removes actors tagged 'AP_Gen' before respawning them. Does not touch Lvl_FirstPerson."""
import json, math, os, unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
GEN = os.path.join(PROJ, "Tools", "AlienPlanet", "Generated")
LEVEL = "/Game/AlienPlanet/Maps/Lvl_AlienPlanet"
SKY = "/Game/AlienPlanet/Sky"
TAG = "AP_Gen"
INFO = json.load(open(os.path.join(GEN, "terrain", "terrain_info.json")))
M = 100.0  # metres -> cm
WARN = []


def setp(obj, **kw):
    for k, v in kw.items():
        try:
            obj.set_editor_property(k, v)
        except Exception as e:  # keep going, report at the end
            WARN.append(f"{obj.get_class().get_name()}.{k}: {e}")


def spawn(cls, name, loc=(0, 0, 0), rot=(0, 0, 0), folder="AlienPlanet"):
    a = EAS.spawn_actor_from_class(cls, unreal.Vector(*loc), unreal.Rotator(roll=rot[2], pitch=rot[0], yaw=rot[1]))
    a.set_actor_label(name)
    a.tags = [unreal.Name(TAG)]
    a.set_folder_path(folder)
    return a


def mesh_actor(sm_path, name, loc=(0, 0, 0), rot=(0, 0, 0), scale=1.0, folder="AlienPlanet/Terrain", mat=None,
               collision=True, shadows=True):
    a = spawn(unreal.StaticMeshActor, name, loc, rot, folder)
    c = a.static_mesh_component
    c.set_static_mesh(EAL.load_asset(sm_path))
    a.set_actor_scale3d(unreal.Vector(scale, scale, scale))
    if mat:
        for i in range(c.get_num_materials()):
            c.set_material(i, mat)
    c.set_collision_profile_name("BlockAll" if collision else "NoCollision")
    setp(c, cast_shadow=shadows)
    return a


# ------------------------------------------------------------------ level
if EAL.does_asset_exist(LEVEL):
    LES.load_level(LEVEL)
else:
    LES.new_level(LEVEL)
for a in EAS.get_all_level_actors():
    if TAG in [str(t) for t in a.tags]:
        EAS.destroy_actor(a)

# ------------------------------------------------------------------ terrain + water
terrain_mi = EAL.load_asset("/Game/AlienPlanet/Materials/Instances/MI_AP_Terrain")
for i in range(INFO["tiles"]):
    for j in range(INFO["tiles"]):
        n = f"T_near_{i}_{j}"
        mesh_actor(f"/Game/AlienPlanet/Terrain/{n}/StaticMeshes/{n}", n, mat=terrain_mi)
far_mi_path = "/Game/AlienPlanet/Materials/Instances/MI_AP_TerrainFar"
far_mi = EAL.load_asset(far_mi_path) if EAL.does_asset_exist(far_mi_path) else AT.create_asset(
    "MI_AP_TerrainFar", "/Game/AlienPlanet/Materials/Instances", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
MEL.set_material_instance_parent(far_mi, EAL.load_asset("/Game/AlienPlanet/Materials/M_AP_Terrain"))
# the 24 m horizon mesh under-represents slope, so rock starts at gentler angles and macro tiling is larger
MEL.set_material_instance_scalar_parameter_value(far_mi, "RockSlopeStart", 0.95)
MEL.set_material_instance_scalar_parameter_value(far_mi, "RockSlopeSharp", 5.0)
MEL.set_material_instance_scalar_parameter_value(far_mi, "RockTile", 2600.0)
MEL.set_material_instance_scalar_parameter_value(far_mi, "Rock2Mix", 60.0)
MEL.set_material_instance_scalar_parameter_value(far_mi, "MacroTile", 60000.0)
MEL.update_material_instance(far_mi); EAL.save_loaded_asset(far_mi)
mesh_actor("/Game/AlienPlanet/Terrain/T_far/StaticMeshes/T_far", "T_far", mat=far_mi, collision=False)
water = mesh_actor("/Game/AlienPlanet/Terrain/water_lake/StaticMeshes/water_lake", "Lake_Water",
                   loc=(0, 0, INFO["water_level"] * M), mat=EAL.load_asset("/Game/AlienPlanet/Materials/Instances/MI_AP_Water"),
                   folder="AlienPlanet/Water", collision=False, shadows=False)

# ------------------------------------------------------------------ sky & lighting
SUN_PITCH, SUN_YAW = -17.0, 52.0
sun = spawn(unreal.DirectionalLight, "Sun_KStar", (0, 0, 2000), (SUN_PITCH, SUN_YAW, 0), "AlienPlanet/Lighting")
sc = sun.get_component_by_class(unreal.DirectionalLightComponent)
sc.set_mobility(unreal.ComponentMobility.MOVABLE)
setp(sc, intensity=82000.0, use_temperature=True, temperature=5150.0, atmosphere_sun_light=True,
     atmosphere_sun_light_index=0, light_source_angle=0.9, light_source_soft_angle=0.0, cast_cloud_shadows=True,
     cast_shadows=True, cloud_shadow_strength=0.9, cloud_shadow_on_surface_strength=0.9,
     cast_shadows_on_clouds=True, per_pixel_atmosphere_transmittance=True)

atm = spawn(unreal.SkyAtmosphere, "SkyAtmosphere_Alien", (0, 0, 0), folder="AlienPlanet/Lighting")
ac = atm.get_component_by_class(unreal.SkyAtmosphereComponent)
# a denser, slightly teal-shifted Rayleigh atmosphere over a ~5,400 km radius planet with warm dust haze
setp(ac, bottom_radius=5400.0, atmosphere_height=75.0,
     rayleigh_scattering=unreal.LinearColor(0.115, 0.43, 0.80, 1.0), rayleigh_scattering_scale=0.0365,
     rayleigh_exponential_distribution=8.5, mie_scattering_scale=0.0058, mie_absorption_scale=0.0011,
     mie_anisotropy=0.82, mie_exponential_distribution=1.4,
     mie_scattering=unreal.LinearColor(0.62, 0.58, 0.52, 1.0),
     ground_albedo=unreal.Color(r=86, g=58, b=44, a=255), multi_scattering_factor=1.0,
     aerial_perspective_view_distance_scale=1.15, height_fog_contribution=0.6,
     transform_mode=unreal.SkyAtmosphereTransformMode.PLANET_TOP_AT_ABSOLUTE_WORLD_ORIGIN)

sky = spawn(unreal.SkyLight, "SkyLight_RealTime", (0, 0, 500), folder="AlienPlanet/Lighting")
skc = sky.get_component_by_class(unreal.SkyLightComponent)
skc.set_mobility(unreal.ComponentMobility.MOVABLE)
setp(skc, real_time_capture=True, source_type=unreal.SkyLightSourceType.SLS_CAPTURED_SCENE, intensity=1.45,
     lower_hemisphere_is_black=False, lower_hemisphere_color=unreal.LinearColor(0.09, 0.055, 0.04, 1.0))

# volumetric clouds with a project-local cloud material instance
cloud_mi_path = f"{SKY}/MI_AP_VolumetricCloud"
if not EAL.does_asset_exist(cloud_mi_path):
    src = "/Engine/EngineSky/VolumetricClouds/m_SimpleVolumetricCloud_Inst"
    EAL.duplicate_asset(src, cloud_mi_path)
cloud_mi = EAL.load_asset(cloud_mi_path)
cl = spawn(unreal.VolumetricCloud, "VolumetricCloud_Alien", folder="AlienPlanet/Lighting")
clc = cl.get_component_by_class(unreal.VolumetricCloudComponent)
setp(clc, layer_bottom_altitude=4.2, layer_height=7.5, material=cloud_mi, sky_light_cloud_bottom_occlusion=0.6,
     shadow_view_sample_count_scale=1.0, view_sample_count_scale=1.0, reflection_view_sample_count_scale=0.5)

fog = spawn(unreal.ExponentialHeightFog, "HeightFog_GroundMist", (0, 0, 0), folder="AlienPlanet/Lighting")
fc = fog.get_component_by_class(unreal.ExponentialHeightFogComponent)
second = unreal.ExponentialHeightFogData()
setp(second, fog_density=0.012, fog_height_falloff=0.6, fog_height_offset=0.0)
setp(fc, fog_density=0.0045, fog_height_falloff=0.12, second_fog_data=second, start_distance=1500.0,
     fog_inscattering_luminance=unreal.LinearColor(0.0, 0.0, 0.0, 1.0),
     enable_volumetric_fog=True, volumetric_fog_scattering_distribution=0.72,
     volumetric_fog_albedo=unreal.Color(r=235, g=226, b=214, a=255), volumetric_fog_extinction_scale=1.0,
     volumetric_fog_distance=9000.0, fog_max_opacity=1.0)

# local fog volumes: low mist pooling over the lake and in the western hollow
for k, (x, y, sxy, sz, dens) in enumerate(((60, 40, 420, 12, 0.35), (-150, -380, 220, 14, 0.18), (380, 260, 260, 10, 0.2))):
    lfv = spawn(unreal.LocalFogVolume, f"LocalFog_Mist_{k}", (x * M, y * M, 2 * M), folder="AlienPlanet/Lighting")
    lfv.set_actor_scale3d(unreal.Vector(sxy, sxy, sz))
    lc = lfv.get_component_by_class(unreal.LocalFogVolumeComponent)
    setp(lc, radial_fog_extinction=dens * 0.004, height_fog_extinction=dens * 0.05, height_fog_falloff=1500.0,
         height_fog_offset=0.0, fog_phase_g=0.4, fog_albedo=unreal.LinearColor(0.92, 0.9, 0.86, 1.0),
         fog_emissive=unreal.LinearColor(0, 0, 0, 1))

# ------------------------------------------------------------------ moons
def import_once(src, dest_dir):
    name = os.path.splitext(os.path.basename(src))[0]
    if not EAL.does_asset_exist(f"{dest_dir}/{name}") and not EAL.list_assets(f"{dest_dir}/{name}", recursive=True) if EAL.does_directory_exist(f"{dest_dir}/{name}") else not EAL.does_asset_exist(f"{dest_dir}/{name}"):
        t = unreal.AssetImportTask(); t.filename = src; t.destination_path = dest_dir; t.automated = True
        t.replace_existing = True; t.save = True
        AT.import_asset_tasks([t])

for tex in ("2k_moon.jpg", "2k_mercury.jpg"):
    if not EAL.does_asset_exist(f"{SKY}/Textures/{os.path.splitext(tex)[0]}"):
        t = unreal.AssetImportTask(); t.filename = os.path.join(PROJ, "SourceAssets", "SolarSystemScope", tex)
        t.destination_path = f"{SKY}/Textures"; t.automated = True; t.save = True
        AT.import_asset_tasks([t])
moon_mesh_path = None
for p in EAL.list_assets(f"{SKY}/MoonSphere", recursive=True) if EAL.does_directory_exist(f"{SKY}/MoonSphere") else []:
    if isinstance(EAL.load_asset(p), unreal.StaticMesh):
        moon_mesh_path = p
if not moon_mesh_path:
    t = unreal.AssetImportTask(); t.filename = os.path.join(GEN, "moons", "SM_MoonSphere.glb")
    t.destination_path = f"{SKY}/MoonSphere"; t.automated = True; t.save = True
    AT.import_asset_tasks([t])
    for p in EAL.list_assets(f"{SKY}/MoonSphere", recursive=True):
        if isinstance(EAL.load_asset(p), unreal.StaticMesh):
            moon_mesh_path = p

# moon master material (lit, so phases follow the sun)
mm_path = f"{SKY}/M_AP_Moon"
if EAL.does_asset_exist(mm_path):
    mm = EAL.load_asset(mm_path); MEL.delete_all_material_expressions(mm)
else:
    mm = AT.create_asset("M_AP_Moon", SKY, unreal.Material, unreal.MaterialFactoryNew())
tx = MEL.create_material_expression(mm, unreal.MaterialExpressionTextureSampleParameter2D, -800, 0)
setp(tx, parameter_name="Albedo", texture=EAL.load_asset(f"{SKY}/Textures/2k_moon"))
tint = MEL.create_material_expression(mm, unreal.MaterialExpressionVectorParameter, -800, 300)
setp(tint, parameter_name="Tint", default_value=unreal.LinearColor(1, 1, 1, 1))
mul = MEL.create_material_expression(mm, unreal.MaterialExpressionMultiply, -400, 0)
MEL.connect_material_expressions(tx, "RGB", mul, "A"); MEL.connect_material_expressions(tint, "", mul, "B")
MEL.connect_material_property(mul, "", unreal.MaterialProperty.MP_BASE_COLOR)
rgh = MEL.create_material_expression(mm, unreal.MaterialExpressionConstant, -400, 300); setp(rgh, r=1.0)
MEL.connect_material_property(rgh, "", unreal.MaterialProperty.MP_ROUGHNESS)
spc = MEL.create_material_expression(mm, unreal.MaterialExpressionConstant, -400, 400); setp(spc, r=0.1)
MEL.connect_material_property(spc, "", unreal.MaterialProperty.MP_SPECULAR)
MEL.recompile_material(mm); EAL.save_loaded_asset(mm)

def moon_mi(name, tex, tint):
    path = f"{SKY}/{name}"
    mi = EAL.load_asset(path) if EAL.does_asset_exist(path) else AT.create_asset(name, SKY, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(mi, mm)
    MEL.set_material_instance_texture_parameter_value(mi, "Albedo", EAL.load_asset(f"{SKY}/Textures/{tex}"))
    MEL.set_material_instance_vector_parameter_value(mi, "Tint", unreal.LinearColor(*tint))
    MEL.update_material_instance(mi); EAL.save_loaded_asset(mi)
    return mi

mi_a = moon_mi("MI_AP_Moon_Selene", "2k_moon", (1.25, 1.18, 1.1, 1))      # large pale moon
mi_b = moon_mi("MI_AP_Moon_Rhea", "2k_mercury", (1.35, 0.78, 0.55, 1))     # smaller rust-red moon

def place_moon(name, mi, dist_km, ang_deg, az_deg, el_deg, spin):
    r = dist_km * 1000 * M * math.tan(math.radians(ang_deg) / 2)
    d = dist_km * 1000 * M
    loc = (d * math.cos(math.radians(el_deg)) * math.cos(math.radians(az_deg)),
           d * math.cos(math.radians(el_deg)) * math.sin(math.radians(az_deg)),
           d * math.sin(math.radians(el_deg)))
    a = mesh_actor(moon_mesh_path, name, loc, (0, spin, 12), r / 100.0, "AlienPlanet/Sky", mi, collision=False, shadows=False)
    c = a.static_mesh_component
    setp(c, cast_shadow=False, affect_distance_field_lighting=False, affect_dynamically_indirect_lighting=False)
    return a

# both moons sit in the northern sky above the escarpment, visible from the start point
place_moon("Moon_Selene", mi_a, 380.0, 3.4, 18.0, 21.0, 140.0)
place_moon("Moon_Rhea", mi_b, 420.0, 1.35, -14.0, 33.0, 30.0)

# ------------------------------------------------------------------ post process
ppv = spawn(unreal.PostProcessVolume, "PPV_Global", folder="AlienPlanet/Lighting")
setp(ppv, unbound=True, priority=1.0)
s = ppv.settings
for k, v in dict(auto_exposure_method=unreal.AutoExposureMethod.AEM_HISTOGRAM, auto_exposure_min_brightness=10.5,
                 auto_exposure_max_brightness=15.0, auto_exposure_bias=0.3, auto_exposure_speed_up=2.5,
                 auto_exposure_speed_down=1.2, bloom_intensity=0.25, bloom_threshold=-1.0,
                 vignette_intensity=0.22, film_grain_intensity=0.03,
                 lumen_scene_detail=1.5, lumen_final_gather_quality=2.0, lumen_scene_lighting_quality=1.5,
                 lumen_reflection_quality=1.5, lumen_max_trace_distance=30000.0, lumen_scene_view_distance=40000.0,
                 lumen_surface_cache_resolution=1.0, white_temp=6300.0,
                 color_saturation=unreal.Vector4(1.04, 1.0, 0.98, 1.0),
                 color_contrast=unreal.Vector4(1.05, 1.05, 1.05, 1.0),
                 dynamic_global_illumination_method=unreal.DynamicGlobalIlluminationMethod.LUMEN,
                 reflection_method=unreal.ReflectionMethod.LUMEN).items():
    try:
        s.set_editor_property("override_" + k, True)
    except Exception:
        pass
    try:
        s.set_editor_property(k, v)
    except Exception as e:
        WARN.append(f"pp.{k}: {e}")
ppv.settings = s

# ------------------------------------------------------------------ player
def ground_z(x_cm, y_cm):
    world = unreal.EditorLevelLibrary.get_editor_world()
    hit = unreal.SystemLibrary.line_trace_single(world, unreal.Vector(x_cm, y_cm, 200000), unreal.Vector(x_cm, y_cm, -200000),
                                                 unreal.TraceTypeQuery.TRACE_TYPE_QUERY1, True, [], unreal.DrawDebugTrace.NONE, True)
    return hit.to_tuple()[4].z if hit else 0.0

START_XY = (-190.0 * M, -40.0 * M)
pst = spawn(unreal.PlayerStart, "PlayerStart_LakeShore", (START_XY[0], START_XY[1], ground_z(*START_XY) + 100), (0, 12, 0), "AlienPlanet/Gameplay")
print("PLAYER_START", pst.get_actor_location())
ws = unreal.EditorLevelLibrary.get_editor_world().get_world_settings()
setp(ws, default_game_mode=EAL.load_blueprint_class("/Game/FirstPerson/Blueprints/BP_FirstPersonGameMode"),
     kill_z=-60000.0)

LES.save_current_level()
print("LEVEL_OK", unreal.EditorLevelLibrary.get_editor_world().get_path_name())
print("WARNINGS", len(WARN))
for w in WARN:
    print("WARN", w)
