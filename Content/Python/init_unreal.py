"""Editor startup: start the Meridian Drift survival-simulation bridge (idle until you press Play)."""
import os
import sys

import unreal

_bridge_dir = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()), "Tools", "SurvivalSim", "ue_bridge")
if _bridge_dir not in sys.path:
    sys.path.append(_bridge_dir)
try:
    import sim_bridge
    sim_bridge.start()
except Exception as e:
    unreal.log_warning(f"[SimBridge] not started: {e}")
