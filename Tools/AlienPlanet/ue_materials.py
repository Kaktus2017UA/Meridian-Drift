"""(Runs inside Unreal) Import terrain texture sets and build the AlienPlanet master materials + instances.

Masters (/Game/AlienPlanet/Materials):
  M_AP_Terrain   4-layer world-space terrain (ground, scree, shore, triplanar cliff) driven by vertex colours + slope
  M_AP_Scan      opaque scanned-asset master: alien recolour, world-space dust on top faces, per-instance variation
  M_AP_Foliage   masked two-sided foliage master: recolour, subsurface, gentle wind WPO
  M_AP_Water     single layer water with panning normals
"""
import os, glob, unreal

EAL = unreal.EditorAssetLibrary
MEL = unreal.MaterialEditingLibrary
AT = unreal.AssetToolsHelpers.get_asset_tools()
PROJ = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())
TEXSRC = os.path.join(PROJ, "SourceAssets", "PolyHaven", "textures")
TEXDST = "/Game/AlienPlanet/Textures"
MATDST = "/Game/AlienPlanet/Materials"
SHARED = unreal.SamplerSourceMode.SSM_WRAP_WORLD_GROUP_SETTINGS

# ------------------------------------------------------------------ textures
def import_texture_sets():
    out = {}
    tasks = []
    for d in sorted(os.listdir(TEXSRC)):
        for f in glob.glob(os.path.join(TEXSRC, d, "*")):
            base = os.path.splitext(os.path.basename(f))[0]
            if "_ao_" in base or "_rough_" in base:
                continue  # use packed ARM instead
            dest = f"{TEXDST}/{d}"
            if EAL.does_asset_exist(f"{dest}/{base}"):
                continue
            t = unreal.AssetImportTask()
            t.filename = f; t.destination_path = dest; t.automated = True; t.replace_existing = True; t.save = False
            tasks.append(t)
    if tasks:
        AT.import_asset_tasks(tasks)
    for p in EAL.list_assets(TEXDST, recursive=True):
        tex = EAL.load_asset(p)
        if not isinstance(tex, unreal.Texture2D):
            continue
        n = tex.get_name().lower()
        if "_nor_gl" in n:
            tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
            tex.set_editor_property("srgb", False)
            tex.set_editor_property("flip_green_channel", True)
        elif "_arm" in n:
            tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
            tex.set_editor_property("srgb", False)
        elif "_disp" in n:
            tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_GRAYSCALE)
            tex.set_editor_property("srgb", False)
        set_name = p.split("/")[4]
        kind = "diff" if "_diff" in n else "nor" if "_nor_gl" in n else "arm" if "_arm" in n else "disp" if "_disp" in n else n
        out.setdefault(set_name, {})[kind] = tex
    return out

# ------------------------------------------------------------------ graph helpers
class G:
    def __init__(self, path, setup):
        pkg, name = path.rsplit("/", 1)
        if EAL.does_asset_exist(path):
            # rebuild in place so existing material instances keep their parent
            self.m = EAL.load_asset(path)
            for e in list(MEL.get_material_expressions(self.m)):
                MEL.delete_material_expression(self.m, e)
            MEL.delete_all_material_expressions(self.m)
        else:
            self.m = AT.create_asset(name, pkg, unreal.Material, unreal.MaterialFactoryNew())
        setup(self.m)
        self.x = -2400; self.y = 0

    def node(self, cls, x=None, y=None, **props):
        e = MEL.create_material_expression(self.m, cls, x if x is not None else self.x, y if y is not None else self.y)
        self.y += 140
        for k, v in props.items():
            e.set_editor_property(k, v)
        return e

    def c(self, a, a_out, b, b_in):
        ok = MEL.connect_material_expressions(a, a_out, b, b_in)
        if not ok:
            raise RuntimeError(f"connect failed {a.get_name()}.{a_out} -> {b.get_name()}.{b_in}")

    def out(self, a, a_out, prop):
        if not MEL.connect_material_property(a, a_out, prop):
            raise RuntimeError(f"property connect failed {a.get_name()}.{a_out} -> {prop}")

    # convenience constructors
    def scalar(self, name, v, group="Alien"):
        return self.node(unreal.MaterialExpressionScalarParameter, parameter_name=name, default_value=v, group=group)

    def vec(self, name, rgba, group="Alien"):
        return self.node(unreal.MaterialExpressionVectorParameter, parameter_name=name,
                         default_value=unreal.LinearColor(*rgba), group=group)

    def tex(self, name, texture, stype, uv=None, group="Textures"):
        e = self.node(unreal.MaterialExpressionTextureSampleParameter2D, parameter_name=name, texture=texture,
                      sampler_type=stype, sampler_source=SHARED, group=group)
        if uv is not None:
            self.c(uv[0], uv[1], e, "UVs")
        return e

    def const(self, v):
        return self.node(unreal.MaterialExpressionConstant, r=v)

    def const3(self, rgb):
        return self.node(unreal.MaterialExpressionConstant3Vector, constant=unreal.LinearColor(rgb[0], rgb[1], rgb[2], 1))

    def op(self, cls, a, b, a_out="", b_out=""):
        e = self.node(cls)
        self.c(a, a_out, e, "A")
        if b is not None:
            self.c(b, b_out, e, "B")
        return e

    def mul(self, a, b, ao="", bo=""): return self.op(unreal.MaterialExpressionMultiply, a, b, ao, bo)
    def add(self, a, b, ao="", bo=""): return self.op(unreal.MaterialExpressionAdd, a, b, ao, bo)
    def sub(self, a, b, ao="", bo=""): return self.op(unreal.MaterialExpressionSubtract, a, b, ao, bo)
    def div(self, a, b, ao="", bo=""): return self.op(unreal.MaterialExpressionDivide, a, b, ao, bo)

    def lerp(self, a, b, alpha, ao="", bo="", alo=""):
        e = self.node(unreal.MaterialExpressionLinearInterpolate)
        self.c(a, ao, e, "A"); self.c(b, bo, e, "B"); self.c(alpha, alo, e, "Alpha")
        return e

    def sat(self, a, ao=""):
        e = self.node(unreal.MaterialExpressionSaturate); self.c(a, ao, e, ""); return e

    def mask(self, a, r=False, g=False, b=False, al=False, ao=""):
        e = self.node(unreal.MaterialExpressionComponentMask, r=r, g=g, b=b, a=al); self.c(a, ao, e, ""); return e

    def fn(self, path, inputs, outputs=None):
        e = self.node(unreal.MaterialExpressionMaterialFunctionCall)
        e.set_editor_property("material_function", EAL.load_asset(path))
        MEL.update_material_function(e.material_function) if False else None
        for k, (src, so) in inputs.items():
            self.c(src, so, e, k)
        return e

    def custom(self, code, inputs, out_type=unreal.CustomMaterialOutputType.CMOT_FLOAT3, desc="Custom"):
        e = self.node(unreal.MaterialExpressionCustom, code=code, output_type=out_type, description=desc)
        ins = []
        for name in inputs:
            ci = unreal.CustomInput(); ci.set_editor_property("input_name", name); ins.append(ci)
        e.set_editor_property("inputs", ins)
        return e

    def finish(self):
        MEL.layout_material_expressions(self.m)
        MEL.recompile_material(self.m)
        EAL.save_loaded_asset(self.m)
        return self.m


HUE_CODE = """
float3 k = float3(0.57735, 0.57735, 0.57735);
float c = cos(Hue), s = sin(Hue);
float3 r = Col * c + cross(k, Col) * s + k * dot(k, Col) * (1.0 - c);
float l = dot(r, float3(0.2126, 0.7152, 0.0722));
r = lerp(float3(l, l, l), r, Sat);
return max(r * Bright, 0.0);
"""

GRADIENT_CODE = """
float l = dot(Col, float3(0.2126, 0.7152, 0.0722));
float t = saturate(l / max(Range, 0.01));
t = t * t * (3.0 - 2.0 * t);
float3 gcol = lerp(Dark, Light, t);
// keep a little of the scan's own chroma variation
float3 chroma = Col / max(l, 0.002);
gcol *= lerp(float3(1, 1, 1), saturate(chroma), 0.15);
return lerp(Col, gcol, Amount);
"""


def alien_color(g, base, base_out, hue_default, sat_default, bright_default, tint):
    hue = g.scalar("AlienHue", hue_default); sat = g.scalar("AlienSaturation", sat_default)
    br = g.scalar("AlienBrightness", bright_default)
    cn = g.custom(HUE_CODE, ["Col", "Hue", "Sat", "Bright"], desc="AlienRecolour")
    g.c(base, base_out, cn, "Col"); g.c(hue, "", cn, "Hue"); g.c(sat, "", cn, "Sat"); g.c(br, "", cn, "Bright")
    t = g.vec("AlienTint", tint)
    return g.mul(cn, t, "", "")


def common_flags(m):
    m.set_editor_property("used_with_nanite", True)
    m.set_editor_property("used_with_instanced_static_meshes", True)


# ------------------------------------------------------------------ M_AP_Scan
def build_scan(sample_tex):
    def setup(m):
        common_flags(m)
    g = G(f"{MATDST}/M_AP_Scan", setup)
    uv = g.node(unreal.MaterialExpressionTextureCoordinate)
    bc = g.tex("BaseColor", sample_tex["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (uv, ""))
    nm = g.tex("Normal", sample_tex["nor"], unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, (uv, ""))
    rg = g.tex("Roughness", sample_tex["rough"], unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, (uv, ""))
    col = alien_color(g, bc, "RGB", 0.0, 0.85, 0.9, (1.0, 0.93, 0.88, 1))
    # per-instance brightness variation (ISM/PCG) +-8 %
    pir = g.node(unreal.MaterialExpressionPerInstanceRandom)
    var = g.lerp(g.const(0.92), g.const(1.08), pir)
    col = g.mul(col, var)
    # world-space dust settling on upward faces (ties rocks into the terrain)
    wn = g.node(unreal.MaterialExpressionVertexNormalWS)
    up = g.mask(wn, b=True)
    dust_amt = g.scalar("DustAmount", 0.55)
    dust_sharp = g.scalar("DustSharpness", 4.0)
    upbias = g.sub(up, g.scalar("DustThreshold", 0.55))
    dmask = g.sat(g.mul(g.mul(upbias, dust_sharp), dust_amt))
    # break the dust edge with the albedo luminance
    lum = g.node(unreal.MaterialExpressionDesaturation); g.c(bc, "RGB", lum, "")
    dmask = g.sat(g.mul(dmask, g.add(g.mask(lum, r=True), g.const(0.4))))
    dust = g.vec("DustColor", (0.32, 0.20, 0.14, 1))
    col = g.lerp(col, dust, dmask)
    g.out(col, "", unreal.MaterialProperty.MP_BASE_COLOR)
    rough = g.mul(g.mask(rg, g=True), g.scalar("RoughnessScale", 1.0))
    rough = g.lerp(rough, g.const(0.95), dmask)
    g.out(g.sat(rough), "", unreal.MaterialProperty.MP_ROUGHNESS)
    nflat = g.const3((0, 0, 1))
    nstr = g.lerp(nm, nflat, g.mul(dmask, g.const(0.6)), "RGB")
    g.out(nstr, "", unreal.MaterialProperty.MP_NORMAL)
    g.out(g.const(0.5), "", unreal.MaterialProperty.MP_SPECULAR)
    return g.finish()


# ------------------------------------------------------------------ M_AP_Foliage
WIND_CODE = """
float t = Time * Speed;
float ph = dot(WP.xy, float2(0.0013, 0.0017));
float sway = sin(t + ph) * 0.6 + sin(t * 2.3 + ph * 1.7) * 0.25 + sin(t * 5.1 + ph * 3.1) * 0.08;
float h = saturate(LocalZ / max(Height, 1.0));
float w = sway * Strength * h * h;
return float3(w, w * 0.6, 0.0);
"""

def build_foliage(sample_tex, masked=True):
    def setup(m):
        common_flags(m)
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED if masked else unreal.BlendMode.BLEND_OPAQUE)
        m.set_editor_property("two_sided", True)
        m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_TWO_SIDED_FOLIAGE)
        m.set_editor_property("opacity_mask_clip_value", 0.3)
    g = G(f"{MATDST}/M_AP_Foliage" + ("" if masked else "Opaque"), setup)
    uv = g.node(unreal.MaterialExpressionTextureCoordinate)
    bc = g.tex("BaseColor", sample_tex["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (uv, ""))
    nm = g.tex("Normal", sample_tex["nor"], unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, (uv, ""))
    rg = g.tex("Roughness", sample_tex["rough"], unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_COLOR, (uv, ""))
    # alien palette: luminance-driven gradient map (dark tone -> light tone), keeps scanned detail
    gm = g.custom(GRADIENT_CODE, ["Col", "Dark", "Light", "Amount", "Range"], desc="AlienGradientMap")
    g.c(bc, "RGB", gm, "Col")
    g.c(g.vec("AlienDark", (0.05, 0.01, 0.04, 1)), "", gm, "Dark")
    g.c(g.vec("AlienLight", (0.45, 0.10, 0.30, 1)), "", gm, "Light")
    g.c(g.scalar("AlienAmount", 0.88), "", gm, "Amount")
    g.c(g.scalar("AlienRange", 0.32), "", gm, "Range")
    col = gm
    pir = g.node(unreal.MaterialExpressionPerInstanceRandom)
    hue_var = g.lerp(g.vec("VariationA", (1.0, 0.85, 0.9, 1)), g.vec("VariationB", (0.85, 0.95, 1.0, 1)), pir)
    col = g.mul(col, hue_var)
    g.out(col, "", unreal.MaterialProperty.MP_BASE_COLOR)
    g.out(g.sat(g.mul(g.mask(rg, g=True), g.scalar("RoughnessScale", 1.0))), "", unreal.MaterialProperty.MP_ROUGHNESS)
    g.out(nm, "RGB", unreal.MaterialProperty.MP_NORMAL)
    # opacity: alpha of the base colour (1 for opaque textures) with an override for fully opaque parts
    if masked:
        op = g.lerp(bc, g.const(1.0), g.scalar("ForceOpaque", 0.0, group="Foliage"), "A")
        g.out(op, "", unreal.MaterialProperty.MP_OPACITY_MASK)
    sss = g.mul(col, g.vec("SubsurfaceTint", (0.55, 0.25, 0.35, 1), group="Foliage"))
    g.out(sss, "", unreal.MaterialProperty.MP_SUBSURFACE_COLOR)
    # wind
    wp = g.node(unreal.MaterialExpressionWorldPosition)
    lp = g.node(unreal.MaterialExpressionLocalPosition)
    tm = g.node(unreal.MaterialExpressionTime)
    wc = g.custom(WIND_CODE, ["WP", "LocalZ", "Time", "Speed", "Strength", "Height"], desc="Wind")
    g.c(wp, "", wc, "WP"); g.c(g.mask(lp, b=True), "", wc, "LocalZ"); g.c(tm, "", wc, "Time")
    g.c(g.scalar("WindSpeed", 1.3, group="Wind"), "", wc, "Speed")
    g.c(g.scalar("WindStrength", 3.0, group="Wind"), "", wc, "Strength")
    g.c(g.scalar("WindHeight", 150.0, group="Wind"), "", wc, "Height")
    g.out(wc, "", unreal.MaterialProperty.MP_WORLD_POSITION_OFFSET)
    return g.finish()


# ------------------------------------------------------------------ M_AP_Terrain
HEIGHTBLEND = """
float a = saturate(((HB - HA) * Contrast) + (Mask * 2.0 - 1.0) * (1.0 + Contrast) * 0.5 + 0.5);
return a;
"""

def build_terrain(T):
    def setup(m):
        m.set_editor_property("used_with_nanite", True)
        m.set_editor_property("use_material_attributes", True)
        m.set_editor_property("enable_tessellation", True)
        ds = unreal.DisplacementScaling(); ds.set_editor_property("magnitude", 45.0); ds.set_editor_property("center", 0.5)
        m.set_editor_property("displacement_scaling", ds)
        fr = unreal.DisplacementFadeRange(); fr.set_editor_property("start_size_pixels", 4.0); fr.set_editor_property("end_size_pixels", 1.0)
        m.set_editor_property("displacement_fade_range", fr)
    g = G(f"{MATDST}/M_AP_Terrain", setup)
    wp = g.node(unreal.MaterialExpressionWorldPosition)
    wxy = g.mask(wp, r=True, g=True)

    def uvs(scale_name, scale):
        return g.div(wxy, g.scalar(scale_name, scale, group="Tiling"))

    def layer(prefix, tset, uv):
        d = g.tex(prefix + "_Albedo", tset["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (uv, ""), group=prefix)
        n = g.tex(prefix + "_Normal", tset["nor"], unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, (uv, ""), group=prefix)
        a = g.tex(prefix + "_ARM", tset["arm"], unreal.MaterialSamplerType.SAMPLERTYPE_MASKS, (uv, ""), group=prefix)
        h = g.tex(prefix + "_Height", tset["disp"], unreal.MaterialSamplerType.SAMPLERTYPE_LINEAR_GRAYSCALE, (uv, ""), group=prefix) if "disp" in tset else None
        tint = g.vec(prefix + "_Tint", {"Ground": (0.80, 0.70, 0.63, 1), "Scree": (0.70, 0.63, 0.61, 1),
                                         "Shore": (0.66, 0.64, 0.62, 1), "Rock": (0.60, 0.55, 0.56, 1)}[prefix], group=prefix)
        return {"c": g.mul(d, tint, "RGB"), "n": (n, "RGB"), "r": (a, "G"), "ao": (a, "R"), "h": (h, "R") if h else None}

    # anti-tiling: second, rotated & larger-scale sample of the ground albedo blended by macro noise
    G1 = layer("Ground", T["gravelly_sand"], uvs("GroundTile", 260.0))
    uv_far = g.div(wxy, g.scalar("GroundTileFar", 1170.0, group="Tiling"))
    gfar = g.tex("Ground_AlbedoFar", T["gravelly_sand"]["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (uv_far, ""), group="Ground")
    macro_uv = g.div(wxy, g.scalar("MacroTile", 14000.0, group="Tiling"))
    macro = g.tex("MacroVariation", T["aerial_rocks_02"]["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (macro_uv, ""), group="Macro")
    macro_l = g.node(unreal.MaterialExpressionDesaturation); g.c(macro, "RGB", macro_l, "")
    macro_s = g.mask(macro_l, r=True)
    ground_c = g.lerp(G1["c"], g.mul(gfar, g.vec("Ground_Tint2", (0.76, 0.66, 0.60, 1), group="Ground"), "RGB"), g.sat(g.mul(macro_s, g.const(1.4))))
    G1["c"] = ground_c

    S = layer("Scree", T["dry_riverbed_rock"], uvs("ScreeTile", 320.0))
    W = layer("Shore", T["coast_sand_05"], uvs("ShoreTile", 240.0))

    # cliff layer, triplanar via WorldAlignedTexture/WorldAlignedNormal
    rock_size = g.scalar("RockTile", 1500.0, group="Tiling")
    rock_size3 = g.node(unreal.MaterialExpressionAppendVector)
    g.c(g.node(unreal.MaterialExpressionAppendVector), "", rock_size3, "A") if False else None
    rs3 = g.custom("return float3(S,S,S);", ["S"], desc="Size3"); g.c(rock_size, "", rs3, "S")
    def texobj(name, tex, stype):
        return g.node(unreal.MaterialExpressionTextureObjectParameter, parameter_name=name, texture=tex, sampler_type=stype, group="Rock")
    rd_o = texobj("Rock_AlbedoTex", T["cliff_side"]["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR)
    rn_o = texobj("Rock_NormalTex", T["cliff_side"]["nor"], unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
    ra_o = texobj("Rock_ARMTex", T["cliff_side"]["arm"], unreal.MaterialSamplerType.SAMPLERTYPE_MASKS)
    WAT = "/Engine/Functions/Engine_MaterialFunctions01/Texturing/WorldAlignedTexture"
    WAN = "/Engine/Functions/Engine_MaterialFunctions01/Texturing/WorldAlignedNormal"
    rd = g.fn(WAT, {"TextureObject": (rd_o, ""), "TextureSize": (rs3, "")})
    ra = g.fn(WAT, {"TextureObject": (ra_o, ""), "TextureSize": (rs3, "")})
    rn = g.fn(WAN, {"TextureObject": (rn_o, ""), "TextureSize": (rs3, "")})
    rs3c = g.custom("return float3(S,S,S) * 3.3;", ["S"], desc="Size3C"); g.c(rock_size, "", rs3c, "S")
    rd2 = g.fn(WAT, {"TextureObject": (rd_o, ""), "TextureSize": (rs3c, "")})
    rn2 = g.fn(WAN, {"TextureObject": (rn_o, ""), "TextureSize": (rs3c, "")})
    macro2_uv = g.div(wxy, g.const(5300.0))
    macro2 = g.tex("MacroVariation2", T["aerial_rocks_02"]["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR, (macro2_uv, ""), group="Macro")
    rmix = g.sat(g.mul(g.sub(g.mask(macro2, g=True, ao="RGB"), g.const(0.3)), g.const(3.0)))
    rd = {"__lerp__": g.lerp(rd, rd2, rmix, "XYZ Texture", "XYZ Texture")}["__lerp__"]
    rn = g.lerp(rn, rn2, rmix, "XYZ Texture", "XYZ Texture")
    rtint = g.vec("Rock_Tint", (0.52, 0.48, 0.50, 1), group="Rock")
    rs3b = g.custom("return float3(S,S,S) * 2.7;", ["S"], desc="Size3B"); g.c(rock_size, "", rs3b, "S")
    bd_o = texobj("Rock2_AlbedoTex", T["dark_rock"]["diff"], unreal.MaterialSamplerType.SAMPLERTYPE_COLOR)
    bn_o = texobj("Rock2_NormalTex", T["dark_rock"]["nor"], unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL)
    bd = g.fn(WAT, {"TextureObject": (bd_o, ""), "TextureSize": (rs3b, "")})
    bn = g.fn(WAN, {"TextureObject": (bn_o, ""), "TextureSize": (rs3b, "")})
    r2 = g.sat(g.sub(g.mul(macro_s, g.scalar("Rock2Mix", 1.8, group="Rock")), g.const(0.45)))
    rc = g.lerp(g.mul(rd, rtint), g.mul(bd, g.vec("Rock2_Tint", (0.62, 0.56, 0.58, 1), group="Rock"), "XYZ Texture"), r2)
    rnrm = g.lerp(rn, bn, r2, "", "XYZ Texture")
    R = {"c": rc, "n": (rnrm, ""), "r": (g.mask(ra, g=True, ao="XYZ Texture"), ""),
         "ao": (g.mask(ra, r=True, ao="XYZ Texture"), "")}

    vc = g.node(unreal.MaterialExpressionVertexColor)
    wn = g.node(unreal.MaterialExpressionVertexNormalWS)
    slope = g.sat(g.mul(g.sub(g.scalar("RockSlopeStart", 0.82, group="Blend"), g.mask(wn, b=True)), g.scalar("RockSlopeSharp", 7.0, group="Blend")))
    rock_m = g.node(unreal.MaterialExpressionMax); g.c(slope, "", rock_m, "A"); g.c(vc, "G", rock_m, "B")

    def hblend(A, B, maskexpr, mo=""):
        hb = g.custom(HEIGHTBLEND, ["HA", "HB", "Mask", "Contrast"], out_type=unreal.CustomMaterialOutputType.CMOT_FLOAT1, desc="HeightBlend")
        g.c(*(A["h"] if A["h"] else (g.const(0.5), "")), hb, "HA")
        g.c(*(B["h"] if B["h"] else (g.const(0.5), "")), hb, "HB")
        g.c(maskexpr, mo, hb, "Mask"); g.c(g.scalar("HeightContrast", 6.0, group="Blend"), "", hb, "Contrast")
        return hb

    def mix(A, B, alpha):
        return {"c": g.lerp(A["c"], B["c"], alpha),
                "n": (g.lerp(A["n"][0], B["n"][0], alpha, A["n"][1], B["n"][1]), ""),
                "r": (g.lerp(A["r"][0], B["r"][0], alpha, A["r"][1], B["r"][1]), ""),
                "ao": (g.lerp(A["ao"][0], B["ao"][0], alpha, A["ao"][1], B["ao"][1]), ""),
                "h": B.get("h") or A.get("h")}

    a_scree = hblend(G1, S, vc, "B")
    L = mix(G1, S, a_scree)
    a_shore = hblend(L, W, vc, "R")
    L = mix(L, W, a_shore)
    L = mix(L, R, g.sat(rock_m))

    # wetness near the waterline: darker, glossier
    wet = g.sat(g.mul(g.mask(vc, r=True), g.scalar("Wetness", 0.85, group="Blend")))
    col = g.lerp(L["c"], g.mul(L["c"], g.const(0.55)), wet)
    rough = g.lerp(L["r"][0], g.const(0.18), wet, L["r"][1])
    # large-scale variation (vertex alpha) and macro photo luminance
    mv = g.lerp(g.const(0.82), g.const(1.12), g.lerp(vc, macro_s, g.const(0.5), "A"))
    col = g.mul(col, mv)
    desat = g.node(unreal.MaterialExpressionDesaturation)
    g.c(col, "", desat, "")
    g.c(g.scalar("TerrainDesaturate", 0.48, group="Alien"), "", desat, "Fraction")
    col = g.mul(desat, g.scalar("TerrainBrightness", 0.92, group="Alien"))
    # Nanite tessellation displacement: layer height maps on the ground, rock-albedo relief on cliffs
    hg = g.lerp(G1["h"][0], S["h"][0], a_scree, G1["h"][1], S["h"][1])
    hg = g.lerp(hg, W["h"][0], a_shore, "", W["h"][1])
    rl = g.node(unreal.MaterialExpressionDesaturation); g.c(rc, "", rl, "")
    rh = g.sat(g.mul(g.mask(rl, r=True), g.const(2.2)))
    disp = g.custom("float gd = (HG - 1.0) * Ground; float rd = RH - 0.5; return 0.5 + lerp(gd, rd, Rock);",
                    ["HG", "RH", "Rock", "Ground"], out_type=unreal.CustomMaterialOutputType.CMOT_FLOAT1, desc="Displacement")
    g.c(hg, "", disp, "HG"); g.c(rh, "", disp, "RH"); g.c(g.sat(rock_m), "", disp, "Rock")
    g.c(g.scalar("GroundDisplacementFraction", 0.16, group="Displacement"), "", disp, "Ground")
    ma = g.node(unreal.MaterialExpressionMakeMaterialAttributes)
    g.c(col, "", ma, "BaseColor")
    g.c(g.sat(rough), "", ma, "Roughness")
    g.c(L["n"][0], L["n"][1], ma, "Normal")
    g.c(L["ao"][0], L["ao"][1], ma, "AmbientOcclusion")
    g.c(g.const(0.5), "", ma, "Specular")
    g.c(disp, "", ma, "Displacement")
    g.out(ma, "", unreal.MaterialProperty.MP_MATERIAL_ATTRIBUTES)
    return g.finish()


# ------------------------------------------------------------------ M_AP_Water
def build_water():
    def setup(m):
        m.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_SINGLE_LAYER_WATER)
        m.set_editor_property("blend_mode", unreal.BlendMode.BLEND_OPAQUE)
        m.set_editor_property("tangent_space_normal", False)
    g = G(f"{MATDST}/M_AP_Water", setup)
    ntex = EAL.load_asset("/Water/Textures/Normals/T_Water_TilingNormal_Waves_02")
    wp = g.node(unreal.MaterialExpressionWorldPosition)
    wxy = g.mask(wp, r=True, g=True)
    tm = g.node(unreal.MaterialExpressionTime)

    def pan(scale, sx, sy):
        uv = g.div(wxy, g.const(scale))
        sp = g.custom("return UV + float2(SX, SY) * T;", ["UV", "SX", "SY", "T"], out_type=unreal.CustomMaterialOutputType.CMOT_FLOAT2, desc="Pan")
        g.c(uv, "", sp, "UV"); g.c(g.const(sx), "", sp, "SX"); g.c(g.const(sy), "", sp, "SY"); g.c(tm, "", sp, "T")
        return g.node(unreal.MaterialExpressionTextureSample, texture=ntex, sampler_type=unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL) if False else g.tex(f"WaveNormal_{int(scale)}", ntex, unreal.MaterialSamplerType.SAMPLERTYPE_NORMAL, (sp, ""), group="Waves")

    n1 = pan(1500.0, 0.010, 0.004); n2 = pan(530.0, -0.006, 0.013); n3 = pan(4300.0, 0.003, -0.002)
    blend = g.custom("float3 a=A*2-1; float3 b=B*2-1; float3 c=C*2-1; float3 n=normalize(float3(a.xy+b.xy*0.7+c.xy*0.8, a.z*b.z*c.z)); n.xy*=Str; return normalize(n);",
                     ["A", "B", "C", "Str"], desc="NormalBlend")
    # TextureSample normal outputs are already unpacked to [-1,1]; feed raw and fix code
    blend.set_editor_property("code", "float2 d=(A.xy*0.5+B.xy*0.3+C.xy*0.4)*Str; return normalize(float3(d, 1.0));")
    g.c(n1, "RGB", blend, "A"); g.c(n2, "RGB", blend, "B"); g.c(n3, "RGB", blend, "C")
    g.c(g.scalar("WaveStrength", 0.22, group="Waves"), "", blend, "Str")
    # Substrate single layer water BSDF -> Front Material
    bsdf = g.node(unreal.MaterialExpressionSubstrateSingleLayerWaterBSDF)
    g.c(blend, "", bsdf, "Normal")
    g.c(g.vec("WaterBaseColor", (0.0, 0.0, 0.0, 1), group="Water"), "", bsdf, "BaseColor")
    g.c(g.scalar("Roughness", 0.035, group="Water"), "", bsdf, "Roughness")
    g.c(g.const(0.5), "", bsdf, "Specular")
    g.c(g.const(0.0), "", bsdf, "Metallic")
    g.c(g.vec("WaterAlbedo", (0.05, 0.32, 0.30, 1), group="Water"), "", bsdf, "WaterAlbedo")
    g.c(g.vec("WaterExtinction", (0.42, 0.12, 0.10, 1), group="Water"), "", bsdf, "WaterExtinction")
    g.c(g.scalar("PhaseG", 0.25, group="Water"), "", bsdf, "WaterPhaseG")
    g.out(bsdf, "", unreal.MaterialProperty.MP_FRONT_MATERIAL)
    # the ray tracing hit shaders still read the legacy SLW output node, so provide it with matching coefficients
    so = g.node(unreal.MaterialExpressionSingleLayerWaterMaterialOutput)
    g.c(g.vec("Scattering", (0.012, 0.040, 0.034, 1), group="Water"), "", so, "ScatteringCoefficients")
    g.c(g.vec("Absorption", (0.38, 0.075, 0.055, 1), group="Water"), "", so, "AbsorptionCoefficients")
    g.c(g.const(0.25), "", so, "PhaseG")
    return g.finish()


def make_mi(name, parent, params):
    path = f"{MATDST}/Instances/{name}"
    if EAL.does_asset_exist(path):
        mi = EAL.load_asset(path)
    else:
        mi = AT.create_asset(name, f"{MATDST}/Instances", unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(mi, parent)
    for k, v in params.items():
        if isinstance(v, unreal.Texture):
            MEL.set_material_instance_texture_parameter_value(mi, k, v)
        elif isinstance(v, (tuple, list)):
            MEL.set_material_instance_vector_parameter_value(mi, k, unreal.LinearColor(*v))
        else:
            MEL.set_material_instance_scalar_parameter_value(mi, k, float(v))
    MEL.update_material_instance(mi)
    EAL.save_loaded_asset(mi)
    return mi


def main():
    T = import_texture_sets()
    print("TEXSETS", {k: sorted(v.keys()) for k, v in T.items()})
    rock_tex = {
        "diff": EAL.load_asset("/Game/AlienPlanet/Scans/namaqualand_boulder_02/namaqualand_boulder_02_2k/Textures/boulder_02_diff"),
        "nor": EAL.load_asset("/Game/AlienPlanet/Scans/namaqualand_boulder_02/namaqualand_boulder_02_2k/Textures/boulder_02_nor_gl"),
        "rough": EAL.load_asset("/Game/AlienPlanet/Scans/namaqualand_boulder_02/namaqualand_boulder_02_2k/Textures/boulder_02_rough")}
    leaf_tex = {
        "diff": EAL.load_asset("/Game/AlienPlanet/Scans/quiver_tree_01/quiver_tree_01_2k/Textures/quiver_tree_01_leaf_diff"),
        "nor": EAL.load_asset("/Game/AlienPlanet/Scans/quiver_tree_01/quiver_tree_01_2k/Textures/quiver_tree_01_leaf_nor_gl"),
        "rough": EAL.load_asset("/Game/AlienPlanet/Scans/quiver_tree_01/quiver_tree_01_2k/Textures/quiver_tree_01_leaf_rough")}
    ms = build_scan(rock_tex); print("BUILT", ms.get_path_name())
    mf = build_foliage(leaf_tex); print("BUILT", mf.get_path_name())
    mfo = build_foliage(leaf_tex, masked=False); print("BUILT", mfo.get_path_name())
    mt = build_terrain(T); print("BUILT", mt.get_path_name())
    mw = build_water(); print("BUILT", mw.get_path_name())
    make_mi("MI_AP_Terrain", mt, {"TerrainDesaturate": 0.58, "Ground_Tint": (0.74, 0.66, 0.62, 1),
                                   "Ground_Tint2": (0.70, 0.64, 0.62, 1), "Rock_Tint": (0.50, 0.45, 0.46, 1),
                                   "Rock2Mix": 9.0, "Rock2_Tint": (1.45, 1.15, 0.98, 1)})
    make_mi("MI_AP_Water", mw, {})

main()
