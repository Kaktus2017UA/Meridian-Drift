"""(Runs inside Unreal) Report PCG generation state, instance counts per mesh, and spatial checks."""
import unreal

EAS = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
vol = [a for a in EAS.get_all_level_actors() if a.get_actor_label() == "PCG_AP_Biome"][0]
pc = vol.get_component_by_class(unreal.PCGComponent)
print("GENERATING", pc.get_editor_property("generation_in_progress"), "GENERATED", pc.get_editor_property("generated"))

total = 0
by_mesh = {}
rock_w = rock_e = rock_n = 0
lush_x = lush_y = lush_n = 0
actors = [vol] + [a for a in EAS.get_all_level_actors() if a.get_attach_parent_actor() == vol]
for owner in actors:
    for c in owner.get_components_by_class(unreal.InstancedStaticMeshComponent):
        n = c.get_instance_count()
        total += n
        m = c.get_editor_property("static_mesh")
        name = m.get_name() if m else "?"
        by_mesh[name] = by_mesh.get(name, 0) + n
        step = max(1, n // 400)
        for i in range(0, n, step):
            t = c.get_instance_transform(i, True)
            p = t.translation
            if "boulder" in name:
                if -50000 < p.x < 50000:
                    if p.y < -30000: rock_w += 1
                    elif p.y > 30000: rock_e += 1
                if p.x > 60000: rock_n += 1
            if "iceplant" in name or "cheiridopsis" in name:
                lush_x += p.x; lush_y += p.y; lush_n += 1
print("TOTAL_INSTANCES", total)
for k in sorted(by_mesh, key=lambda k: -by_mesh[k])[:40]:
    print(f"  {by_mesh[k]:8d}  {k}")
print("BOULDER_SAMPLES west(-Y)", rock_w, "east(+Y)", rock_e, "north(+X>600m)", rock_n)
if lush_n:
    print("LUSH_CENTROID_M", round(lush_x / lush_n / 100), round(lush_y / lush_n / 100), "(lake centre 60, 40)")
