"""test_clay.py: fine tune, output size, live changes over HTTP, jobs of removed models, picture prompts. CPU, lite.
The relief engine is tested in test_relief_picture.py.
Run: RELIEF_BACKEND=lite python test_clay.py"""
import functools
import json
import os

os.environ.setdefault("RELIEF_BACKEND", "lite")
os.environ["RELIEF_OUT_ROOT"], os.environ["RELIEF_LOG_FILE"] = "out/jobs", "out/server.log"      # not the app's own history and log
import cv2
import numpy as np
import trimesh
from PIL import Image

import pipeline
import relief_clay as rcl
from pipeline import ReliefParams, clay_retune, generate_relief

# a shaded dome with grooves on a black background
H, W = 240, 200
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
r = np.sqrt(((xx - 100) / 70) ** 2 + ((yy - 120) / 90) ** 2)
sil = r < 1.0
dome = np.sqrt(np.clip(1 - r ** 2, 0, 1))
gray = np.where(sil, np.clip(0.35 + 0.55 * dome + 0.08 * np.sin(xx / 4.0), 0.05, 1), 0.0)
rgb = (np.repeat(gray[..., None], 3, -1) * 255).astype(np.uint8)
os.makedirs("out", exist_ok=True)
Image.fromarray(rgb).save("out/clay_input.png")

# 1. fine tune: neutral = no-op; brightness lifts; highlights only move the top; peaks roll off softly; background stays 0
h = np.where(sil, 0.2 + 0.8 * dome, 0).astype(np.float32)
top_spread = lambda x: float(x[sil].max() - np.percentile(x[sil], 99.5))
assert np.array_equal(rcl.fine_tune(h, sil, **{k: 0 for k in rcl.FINE_TUNE_KEYS}), h)
lifted = rcl.fine_tune(h, sil, brightness=40)
assert lifted[sil].mean() > h[sil].mean() and np.all(lifted[~sil] == 0)
hi = rcl.fine_tune(h, sil, highlights=60)
low, high = sil & (h < 0.5), sil & (h > 0.8)
assert np.allclose(hi[low], h[low], atol=1e-6) and hi[high].mean() > h[high].mean()
mod = rcl.fine_tune(h, sil, intensity=30)          # realistic push: the summit keeps its slope
assert mod.max() <= 1.0 and top_spread(mod) > 0.1 * top_spread(h)
big = rcl.fine_tune(h, sil, intensity=100)         # extreme push: compressed, never reordered
assert big.max() <= 1.0 and np.all(np.diff(big[sil][np.argsort(h[sil])]) >= -1e-6)
print("1 fine tune ok")

# 2. a live change gives a small picture and the 3D data, the final one all files at the size of the picture
AS_READ = dict(deepen=0.0, clean_outline=False)      # same pixels as the picture, no bolder details: checked on its own below
ReliefParams = functools.partial(pipeline.ReliefParams, **AS_READ)
arts = generate_relief("out/clay_input.png", "out/clay", ReliefParams(), backend="lite")
assert list(arts) == ["relief3d", "shaded", "heightmap", "stl"]
live = clay_retune("out/clay_input.png", "out/clay", ReliefParams(ft_brightness=30), backend="lite")
assert set(live) == {"shaded", "relief3d"} and cv2.imread(live["shaded"]).shape[:2] == (H, W)
packed = np.asarray(Image.open(live["relief3d"]).convert("RGB")).astype(np.int32)
heights = packed[..., 0] * 256 + packed[..., 1]                              # R = high byte, G = low byte
assert max(packed.shape[:2]) == H and packed[..., 2].max() == 0 and heights.max() > 30000 and heights.min() == 0
fin = clay_retune("out/clay_input.png", "out/clay", ReliefParams(ft_contrast=30), backend="lite", final=True)
assert list(fin) == list(arts) and cv2.imread(fin["heightmap"], cv2.IMREAD_UNCHANGED).shape == (H, W)
print("2 live changes ok")

# 3. output size: a 2K/4K height map keeps the plate's mm size, the STL stays small unless asked
base = generate_relief("out/clay_input.png", "out/clay_o", ReliefParams(), backend="lite")
width = lambda path: np.ptp(trimesh.load(path).bounds[:, 0])
w0 = width(base["stl"])
for size, L in (("2k", 2048), ("4k", 4096)):
    a = generate_relief("out/clay_input.png", "out/clay_" + size, ReliefParams(out_size=size), backend="lite")
    hm = cv2.imread(a["heightmap"], cv2.IMREAD_UNCHANGED)
    assert max(hm.shape) == L and hm.dtype == np.uint16, hm.shape
    assert abs(width(a["stl"]) - w0) < 0.02 * w0 and os.path.getsize(a["stl"]) == os.path.getsize(base["stl"])
full = generate_relief("out/clay_input.png", "out/clay_full", ReliefParams(out_size="4k", stl_full=True), backend="lite")
sf = trimesh.load(full["stl"])
assert os.path.getsize(full["stl"]) > 20 * os.path.getsize(base["stl"]) and abs(np.ptp(sf.bounds[:, 0]) - w0) < 0.02 * w0
assert len(sf.vertices) <= pipeline.STL_MAX ** 2 * 3
print("3 output size ok")

# 4. over HTTP: run, live and final change, bad requests
from fastapi.testclient import TestClient

import server

c = TestClient(server.app)
retune = lambda job, final="0", **given: c.post("/api/relief/retune", data={"job": job, "params": json.dumps(given), "final": final})
rec = c.post("/api/features/relief/run", files={"file": ("clay.png", open("out/clay_input.png", "rb").read(), "image/png")},
             data={"params": json.dumps({"out_size": "2k", **AS_READ})}).json()
assert rec["meta"]["input_width"] == W and "2048" in rec["meta"]["dimensions"], rec["meta"]
r = retune(rec["job"], clay_smooth=0.9)
assert r.status_code == 200 and set(r.json()["artifacts"]) == {"shaded", "relief3d"}, r.text
assert c.get(r.json()["artifacts"]["shaded"]).status_code == 200
r = retune(rec["job"], "1", ft_brightness=20)
assert r.status_code == 200 and r.json()["meta"]["params"]["ft_brightness"] == 20, r.text
assert retune("../etc").status_code == 400 and retune("deadbeef0000").status_code == 404
print("4 routes ok")

# 5. results of models that are gone: still listed and served, never overwritten by another model
path = server.OUT_ROOT / rec["job"] / "job.json"
saved = path.read_text()
for gone in ({"mode": "clay", "clay_model": "v2l"}, {"mode": "clay", "clay_mix": 0.25}, {"mode": "photo", "depth_model": "sapiens"}):
    old = json.loads(saved)
    old["meta"]["params"] = gone
    path.write_text(json.dumps(old))
    before = (path.parent / "relief_heightmap.png").read_bytes()
    assert retune(rec["job"], "1", ft_brightness=50).status_code == 400
    assert (path.parent / "relief_heightmap.png").read_bytes() == before
    assert any(j["job"] == rec["job"] and j["input"] for j in c.get("/api/jobs").json())
old["meta"]["params"] = {"mode": "clay", "clay_model": "relief", "clay_tiles": "off"}       # our engine, settings of last week
path.write_text(json.dumps(old))
listed = next(j for j in c.get("/api/jobs").json() if j["job"] == rec["job"])["meta"]["params"]
assert listed["deepen"] == 0 and listed["clean_outline"] is False, "settings that came later are off in an old result"
r = retune(rec["job"], "1", ft_brightness=50)
assert r.status_code == 200 and r.json()["meta"]["params"]["deepen"] == 0 and r.json()["meta"]["params"]["clean_outline"] is False
assert c.post("/api/features/portrait/run").status_code == 404
print("5 old results ok")

# 6. picture prompts: ours first, always served; the local file is optional and validated
lst = c.get("/api/clay-prompts").json()
assert lst[0]["id"] == "v3-ornament" and lst[0]["source"] == "builtin" and "height" in lst[0]["text"]
assert all(p["source"] in ("builtin", "local") and isinstance(p["text"], str) for p in lst)
repair = next(p for p in lst if p.get("faults"))
assert repair["template"].count("{line}") == 1 and "{" not in repair["template"].replace("{line}", "")
assert all(f["line"].endswith(".") and "eep" in f["line"] for f in repair["faults"]), "every repair says what has to stay"
print("6 picture prompts ok")
print("ALL CLAY TESTS PASSED")
