import bpy, os
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Generated", "moons")
os.makedirs(out, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_uv_sphere_add(segments=256, ring_count=128, radius=1.0)
ob = bpy.context.active_object
ob.name = "SM_MoonSphere"
bpy.ops.object.shade_smooth()
bpy.ops.export_scene.gltf(filepath=os.path.join(out, "SM_MoonSphere.glb"), export_format="GLB", use_selection=True, export_materials="PLACEHOLDER")
print("MOON_OK")
