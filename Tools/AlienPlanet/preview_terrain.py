import numpy as np, os, struct, zlib
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "Generated", "terrain")
h = np.load(os.path.join(D, "height_play_2m.npy")).astype(np.float64)
gx = np.gradient(h, 2.0, axis=0); gy = np.gradient(h, 2.0, axis=1)
n = np.stack([-gx, -gy, np.ones_like(h)], -1); n /= np.linalg.norm(n, axis=-1, keepdims=True)
L = np.array([0.5, -0.5, 0.7]); L /= np.linalg.norm(L)
shade = np.clip((n * L).sum(-1), 0, 1)
hn = (h - h.min()) / (h.max() - h.min())
rgb = np.stack([shade * (0.4 + 0.6 * hn), shade * (0.45 + 0.4 * hn), shade * (0.5 + 0.2 * hn)], -1)
rgb[h < 0] = [0.1, 0.25, 0.4]
img = (np.clip(rgb, 0, 1) * 255).astype(np.uint8)
img = np.transpose(img, (1, 0, 2))[::-1]   # top = +X (north) after transpose? rows=Y; flip so north up below
img = np.transpose(img, (1, 0, 2))[::-1]
raw = b"".join(b"\0" + img[r].tobytes() for r in range(img.shape[0]))
def chunk(t, d): return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", img.shape[1], img.shape[0], 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
open(os.path.join(D, "preview_hillshade.png"), "wb").write(png)
print("ok", img.shape)
