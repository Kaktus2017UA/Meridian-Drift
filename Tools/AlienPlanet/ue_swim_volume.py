"""(Runs inside Unreal) Swimmable lake: a water PhysicsVolume (box brush) from the lake bed to just below the waterline.
The surrounding land is above z=0, so only the lake itself is swimmable. Removes earlier fence / water-body attempts."""
import unreal

EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
LES = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
for a in EAS.get_all_level_actors():
    if a.get_actor_label().startswith(("Lake_SwimVolume", "Lake_PlayerFence", "Lake_WaterBody", "WaterZone")):
        EAS.destroy_actor(a)

cx, cy = 6000.0, 4000.0                       # lake centre (cm)
hx, hy = 210 * 100 * 1.25, 330 * 100 * 1.25   # half extents covering the wobbly contour
zt, zb = -5.0, -2000.0                        # top just below the surface, bottom below the deepest bed

# spawn well above terrain (spawning inside geometry is rejected), then move into place
v = EAS.spawn_actor_from_class(unreal.PhysicsVolume, unreal.Vector(cx, cy, 500000))
if v is None:
    raise RuntimeError("PhysicsVolume spawn failed")
o, e = v.get_actor_bounds(False)
print("default brush extent", e)
v.set_actor_scale3d(unreal.Vector(hx / max(e.x, 1), hy / max(e.y, 1), ((zt - zb) / 2) / max(e.z, 1)))
v.set_actor_location(unreal.Vector(cx, cy, (zt + zb) / 2), False, False)
v.set_actor_label("Lake_SwimVolume")
v.tags = [unreal.Name("AP_Gen")]
v.set_folder_path("AlienPlanet/Water")
v.set_editor_property("water_volume", True)
v.set_editor_property("fluid_friction", 0.3)
v.set_editor_property("terminal_velocity", 600.0)
v.set_editor_property("priority", 1)
o, e = v.get_actor_bounds(False)
print("SWIM_VOLUME", o, e)
LES.save_current_level()
