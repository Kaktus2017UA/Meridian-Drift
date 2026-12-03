"""Run a Python file (or inline code) inside the live Unreal Editor via PythonScriptPlugin remote execution.
Usage: python ue_run.py <script.py> | -c "<code>"
"""
import os, sys, time
# UE_ROOT = the engine install folder (the one that contains Engine), default: Epic Games Launcher location of UE 5.8
sys.path.insert(0, os.path.join(os.environ.get("UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8"),
                                r"Engine\Plugins\Experimental\PythonScriptPlugin\Content\Python"))
import remote_execution as re_

def main():
    if sys.argv[1] == "-c":
        code, mode = sys.argv[2], re_.MODE_EXEC_FILE
    else:
        code, mode = open(sys.argv[1], encoding="utf-8").read(), re_.MODE_EXEC_FILE
    cfg = re_.RemoteExecutionConfig()
    cfg.multicast_bind_address = "127.0.0.1"
    rex = re_.RemoteExecution(cfg)
    rex.start()
    try:
        for _ in range(50):
            if rex.remote_nodes: break
            time.sleep(0.1)
        if not rex.remote_nodes:
            print("NO_UNREAL_NODE"); sys.exit(2)
        rex.open_command_connection(rex.remote_nodes[0]["node_id"])
        res = rex.run_command(code, unattended=True, exec_mode=mode)
        for o in res.get("output", []):
            print(o.get("output", "").rstrip())
        print("SUCCESS" if res.get("success") else "FAILED: " + str(res.get("result")))
        sys.exit(0 if res.get("success") else 1)
    finally:
        rex.stop()

main()
