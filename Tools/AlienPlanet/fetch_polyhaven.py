"""Download CC0 assets from Poly Haven (https://polyhaven.com, CC0 1.0) for the alien planet level.
Models: glTF at the requested resolution with all included textures.
Textures: diffuse / normal (GL) / rough / AO / displacement maps.
Writes provenance.json next to the downloads.
"""
import json, os, sys, urllib.request, concurrent.futures as cf

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "SourceAssets", "PolyHaven")
ROOT = os.path.abspath(ROOT)
UA = {"User-Agent": "UE-AlienPlanet-AssetFetcher/1.0"}

MODELS = {
    # rocks / cliffs (scanned, high poly -> Nanite)
    "namaqualand_boulder_02": "2k", "namaqualand_boulder_03": "2k", "namaqualand_boulder_04": "2k",
    "namaqualand_boulder_05": "2k", "namaqualand_boulder_06": "2k", "namaqualand_cliff_01": "4k",
    "namaqualand_cliff_02": "4k", "namaqualand_rocks_01": "2k", "namaqualand_stones_01": "2k",
    "coastal_cliff_02": "4k", "coastal_cliff_04": "4k", "rock_face_01": "2k", "rock_face_02": "2k",
    "coast_rocks_05": "2k", "sand_rocks_small_01": "2k",
    # vegetation (scanned succulents / trees -> recoloured alien flora)
    "quiver_tree_01": "2k", "quiver_tree_02": "2k", "othonna_cerarioides": "2k",
    "cheiridopsis_succulent": "2k", "crystalline_iceplant": "2k", "didelta_spinosa": "2k",
    "leipoldtia_schultzei": "2k", "wild_rooibos_bush": "2k", "searsia_lucida": "2k",
    "dead_quiver_trunk": "2k", "dry_quiver_leaf": "2k", "flower_heliophila": "2k",
    # survival props for the crash-site simulation
    "medical_box": "2k", "metal_jerrycan": "2k", "plastic_jerrycan": "2k", "plastic_bottle_gallon": "2k",
    "russian_food_cans_01": "2k", "metal_toolbox": "2k", "adjustable_wrench": "2k", "cross_pein_hammer": "2k",
    "signal_flashlight": "2k", "portable_generator": "2k", "old_military_crate": "2k", "plastic_crate_01": "2k",
    "propane_tank": "2k", "modular_electric_cables": "2k", "vintage_radio_transceiver": "2k", "stone_fire_pit": "2k",
    "vintage_suitcase": "2k", "korean_fire_extinguisher_01": "2k", "sledgehammer_01": "2k",
    # survival kit: power, lighting, tools, food (lights / build / forage update)
    "flood_lights": "2k", "wooden_lantern_01": "2k", "power_box_01": "2k", "wooden_axe_03": "2k", "handsaw_wood": "2k",
    "rusted_spade_01": "2k", "pot_enamel_01": "2k", "long_life_food": "2k", "dry_branches_medium_01": "2k",
    "wooden_military_crate": "2k", "food_pears_asian_01": "2k",
}
TEXTURES = {
    "gravelly_sand": "4k", "cliff_side": "4k", "dry_riverbed_rock": "4k", "coast_sand_05": "2k",
    "damp_sand": "2k", "aerial_rocks_02": "4k", "dark_rock": "2k", "bark_platanus": "2k",
    "metal_plate_02": "2k", "rusty_painted_metal": "2k", "metal_grate_rusty": "2k", "rust_coarse_01": "2k",
}
TEX_MAPS = ["Diffuse", "nor_gl", "Rough", "AO", "Displacement", "arm"]


def get_json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def download(url, path):
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r, open(path + ".part", "wb") as f:
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            f.write(b)
    os.replace(path + ".part", path)
    return path


def jobs_for_model(aid, res):
    files = get_json(f"https://api.polyhaven.com/files/{aid}")
    g = files["gltf"].get(res) or files["gltf"]["2k"]
    entry = g["gltf"]
    out = [(entry["url"], os.path.join(ROOT, "models", aid, os.path.basename(entry["url"])))]
    for rel, inc in entry.get("include", {}).items():
        out.append((inc["url"], os.path.join(ROOT, "models", aid, rel)))
    return out


def jobs_for_texture(aid, res):
    files = get_json(f"https://api.polyhaven.com/files/{aid}")
    out = []
    for m in TEX_MAPS:
        if m in files:
            r = files[m].get(res) or files[m].get("2k")
            fmt = "png" if m in ("nor_gl", "Displacement") and "png" in r else "jpg"
            e = r.get(fmt) or r.get("png") or r.get("jpg")
            out.append((e["url"], os.path.join(ROOT, "textures", aid, os.path.basename(e["url"]))))
    return out


def main():
    jobs, prov = [], {}
    for aid, res in MODELS.items():
        jobs += jobs_for_model(aid, res)
        prov[aid] = {"type": "model", "res": res, "license": "CC0 1.0", "source": f"https://polyhaven.com/a/{aid}"}
    for aid, res in TEXTURES.items():
        jobs += jobs_for_texture(aid, res)
        prov[aid] = {"type": "texture", "res": res, "license": "CC0 1.0", "source": f"https://polyhaven.com/a/{aid}"}
    print("files:", len(jobs))
    with cf.ThreadPoolExecutor(8) as ex:
        for i, p in enumerate(ex.map(lambda j: download(*j), jobs)):
            pass
    os.makedirs(ROOT, exist_ok=True)
    json.dump(prov, open(os.path.join(ROOT, "provenance.json"), "w"), indent=2)
    total = sum(os.path.getsize(p) for _, p in jobs)
    print("done, MB:", round(total / 1e6, 1))


if __name__ == "__main__":
    main()
