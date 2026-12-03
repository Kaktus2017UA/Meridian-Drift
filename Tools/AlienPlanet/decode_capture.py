"""Decode a CaptureViewport tool-result JSON into a PNG: python decode_capture.py <result.txt> <out.png>"""
import base64, io, json, sys
from PIL import Image
raw = open(sys.argv[1], encoding="utf-8").read()
try:
    d = json.loads(raw)
except json.JSONDecodeError:
    d = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
if isinstance(d, list):
    d = json.loads(d[0]["text"]) if "text" in d[0] else d[0]
rv = d.get("returnValue", d)
img_d = rv["image"]["data"] if "image" in rv else rv["data"]
img = Image.open(io.BytesIO(base64.b64decode(img_d)))
img.save(sys.argv[2])
print(sys.argv[2], img.size, "cam", rv.get("cameraLocation"), rv.get("cameraRotation"), "fov", rv.get("cameraFOV"))
