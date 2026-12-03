"""Run with Blender's Python (numpy). Generates:
  Generated/audio/*.wav   original procedural ambience loops (48 kHz, 16-bit)
  Generated/terrain/lake_fence.glb   invisible collision ring along the lake's shallow contour
"""
import os, struct, wave, json, math
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
AUD = os.path.join(HERE, "Generated", "audio"); os.makedirs(AUD, exist_ok=True)
SR = 48000
rng = np.random.default_rng(42)


def _unused_onepole_lp(x, fc):
    a = math.exp(-2 * math.pi * fc / SR)
    y = np.empty_like(x); acc = 0.0
    # vectorised via cumulative filter in chunks for speed
    for i in range(0, len(x), 4096):
        seg = x[i:i + 4096]
        out = np.empty_like(seg)
        for j, v in enumerate(seg):
            acc = (1 - a) * v + a * acc
            out[j] = acc
        y[i:i + 4096] = out
    return y


def lp_fft(x, fc, order=2):
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / SR)
    H = 1 / np.sqrt(1 + (f / fc) ** (2 * order))
    return np.fft.irfft(X * H, len(x))


def bp_fft(x, f0, q):
    X = np.fft.rfft(x); f = np.fft.rfftfreq(len(x), 1 / SR)
    bw = f0 / q
    H = np.exp(-0.5 * ((f - f0) / bw) ** 2)
    return np.fft.irfft(X * H, len(x))


def smooth_noise(n, rate_hz, seed):
    r = np.random.default_rng(seed)
    k = max(2, int(n / SR * rate_hz) + 2)
    pts = r.random(k)
    xs = np.linspace(0, k - 1, n)
    i = xs.astype(int); t = xs - i; t = t * t * (3 - 2 * t)
    i2 = np.minimum(i + 1, k - 1)
    return pts[i] * (1 - t) + pts[i2] * t


def loopify(x, fade_s=2.0):
    n = int(fade_s * SR)
    head, tail = x[:n].copy(), x[-n:].copy()
    w = np.linspace(0, 1, n)
    x = x[:-n].copy()
    x[:n] = head * w + tail * (1 - w)
    return x


def write_wav(path, chans, peak=0.7):
    data = np.stack(chans, 1) if len(chans) > 1 else chans[0][:, None]
    data = data / (np.abs(data).max() + 1e-9) * peak
    pcm = (data * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(data.shape[1]); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(pcm.tobytes())


# ---------------------------------------------------------------- wind (stereo, 40 s loop)
T = 42
n = SR * T
base = []
for ch in range(2):
    wn = rng.standard_normal(n)
    brown = np.cumsum(wn); brown -= lp_fft(brown, 0.5)  # remove drift
    body = lp_fft(brown, 420) * 0.002
    gust = 0.35 + 0.65 * smooth_noise(n, 0.18, 10 + ch) ** 1.6
    whistle = bp_fft(rng.standard_normal(n), 780 + 120 * ch, 9) * (smooth_noise(n, 0.07, 20 + ch) ** 3) * 0.6
    hiss = bp_fft(rng.standard_normal(n), 2600, 1.5) * 0.08
    base.append(loopify((body + hiss) * gust + whistle * gust))
write_wav(os.path.join(AUD, "AMB_AlienWind_Loop.wav"), base, 0.55)

# ---------------------------------------------------------------- lake lapping (mono, 24 s loop)
T = 26; n = SR * T
lap = np.zeros(n)
t = 0.0
while t < T - 1.5:
    dur = rng.uniform(0.35, 0.9); amp = rng.uniform(0.3, 1.0)
    i0 = int(t * SR); m = int(dur * SR)
    env = np.sin(np.linspace(0, np.pi, m)) ** 2 * np.exp(-np.linspace(0, 3, m))
    burst = lp_fft(rng.standard_normal(m), rng.uniform(500, 1400)) * env * amp
    lap[i0:i0 + m] += burst
    # small trailing trickle
    m2 = int(0.5 * SR)
    if i0 + m + m2 < n:
        lap[i0 + m:i0 + m + m2] += bp_fft(rng.standard_normal(m2), 3200, 2) * np.exp(-np.linspace(0, 6, m2)) * amp * 0.15
    t += rng.uniform(0.7, 2.1)
lap += lp_fft(rng.standard_normal(n), 220) * 0.15
write_wav(os.path.join(AUD, "AMB_LakeLapping_Loop.wav"), [loopify(lap, 1.0)], 0.6)

# ---------------------------------------------------------------- alien insect chirps (mono, 30 s loop)
T = 32; n = SR * T
ch = np.zeros(n)
t = 0.5
while t < T - 2:
    # a phrase of 3-9 rapid FM chirps
    k = rng.integers(3, 10); f0 = rng.uniform(2300, 4200); rate = rng.uniform(9, 17)
    for j in range(k):
        dur = rng.uniform(0.035, 0.07)
        m = int(dur * SR); tt = np.arange(m) / SR
        sweep = f0 * (1 + 0.35 * tt / dur) + 380 * np.sin(2 * np.pi * rng.uniform(60, 140) * tt)
        ph = 2 * np.pi * np.cumsum(sweep) / SR
        tone = np.sin(ph) + 0.35 * np.sin(2.01 * ph) + 0.12 * np.sin(3.03 * ph)
        env = np.sin(np.linspace(0, np.pi, m)) ** 1.5
        i0 = int((t + j / rate) * SR)
        if i0 + m < n:
            ch[i0:i0 + m] += tone * env * rng.uniform(0.4, 1.0)
    # occasional low resonant croak from something larger
    if rng.random() < 0.25:
        m = int(0.35 * SR); tt = np.arange(m) / SR
        croak = np.sin(2 * np.pi * (180 + 40 * np.sin(2 * np.pi * 7 * tt)) * tt) * (np.sin(2 * np.pi * 23 * tt) > 0) * np.exp(-tt * 6)
        i0 = int((t + 0.8) * SR)
        if i0 + m < n:
            ch[i0:i0 + m] += croak * 0.5
    t += rng.uniform(1.2, 4.5)
write_wav(os.path.join(AUD, "AMB_AlienInsects_Loop.wav"), [loopify(ch, 0.5)], 0.5)
print("AUDIO_OK", sorted(os.listdir(AUD)))

# ---------------------------------------------------------------- lake fence (invisible collision ring)
LAKE_C = (60.0, 40.0); LAKE_R = (210.0, 330.0)
ang = np.linspace(0, 2 * np.pi, 361)[:-1]
wob = 1.0 + 0.10 * np.sin(3 * ang + 0.7) + 0.06 * np.sin(5 * ang + 2.1) + 0.04 * np.sin(9 * ang)
r = 0.965
xs = LAKE_C[0] + np.cos(ang) * LAKE_R[0] * r * wob
ys = LAKE_C[1] + np.sin(ang) * LAKE_R[1] * r * wob
z0, z1 = -4.0, 6.0
pos = np.concatenate([np.stack([xs, ys, np.full_like(xs, z0)], 1), np.stack([xs, ys, np.full_like(xs, z1)], 1)])
N = len(ang)
idx = []
for i in range(N):
    a, b = i, (i + 1) % N
    idx += [(a, b, a + N), (b, b + N, a + N), (a, a + N, b), (b, a + N, b + N)]  # double-sided
idx = np.array(idx)
nrm = np.tile([0, 0, 1.0], (len(pos), 1))
uv = np.zeros((len(pos), 2)); col = np.full((len(pos), 4), 255, np.uint8)
# reuse the glTF writer from gen_terrain
src = open(os.path.join(HERE, "gen_terrain.py"), encoding="utf-8").read()
ns = {}
exec(src[src.index("def write_glb"):src.index("def grid_indices")], {"np": np, "json": json, "struct": struct, "os": os}, ns)
ns["write_glb"](os.path.join(HERE, "Generated", "terrain", "lake_fence.glb"), pos, nrm, uv, col, idx)
print("FENCE_OK", len(pos))
